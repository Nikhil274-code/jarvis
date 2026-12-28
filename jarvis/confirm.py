"""The yes/no gate in front of every action, and the action log."""

import json
import re
import time
from contextlib import contextmanager
from typing import Protocol

import numpy as np

from jarvis.audio import echo
from jarvis.config import ROOT
from jarvis.conversation import has_name, strip_wake_word

LOG_PATH = ROOT / "logs" / "actions.log"

YES_PHRASES = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "confirmed", "affirmative",
               "do it", "go ahead", "go for it", "please do", "yes please", "sure thing"}
NO_WORDS = {"no", "nope", "nah", "don't", "dont", "stop", "cancel", "never", "not", "wait"}


# Words a bare yes or no is made of. An answer with anything more ("yes, but make it shorter", "yes and also
# remind me at 5", "no, send it to Vivaan") is read in full by the agent (Agent._read_answer).
FILLER_WORDS = {"please", "sir", "jarvis", "thanks", "thank", "you", "it", "now", "just", "go", "ahead", "do", "for",
                "sure", "thing", "of", "course", "absolutely", "definitely", "right", "alright", "all", "fine", "that",
                "this", "one", "send", "yes", "yeah", "yep", "yup", "ok", "okay", "confirm", "confirmed", "affirmative",
                "no", "nope", "nah", "don't", "dont", "stop", "cancel", "never", "not", "wait", "uh", "um", "hmm"}
NO_START_RE = re.compile(r"^\W*(?:no|nope|nah|don'?t|do not|stop|cancel|wait|hold on|never|not)\b", re.I)


NOISE_WORDS = {"uh", "um", "hmm", "thanks", "thank", "you", "jarvis", "sir", "please", "now", "just"}
SURE_WORDS = {"i", "i'm", "am", "sure", "the"}
POINTERS = {"it", "that", "this", "one", "for", "of", "all", "i", "i'm", "am", "the"}   # none of them says yes by itself


def _behind(answer: str) -> str:
    """What was said after the name, however the name was written down: "Service. Yes, do it." """
    if bare_answer(answer) or not (m := re.match(r"[^.?!,]{1,30}[.?!,]+\s+(.+)", answer)):
        return answer
    return m[1]


def bare_answer(reply: str) -> bool:
    """Only yes/no words and filler: nothing else in the answer to act on. "Send it." and "Absolutely." are neither a yes
    nor a no by the word lists, and were turned down without a word (2026-12-22): those are left for the model to read."""
    words = set(re.findall(r"[a-z']+", reply.lower()))
    return words <= FILLER_WORDS and (is_yes(reply) or bool(NO_WORDS & words) or words <= NOISE_WORDS)


def is_yes(reply: str) -> bool:
    """A clear yes only. Any no-word, or anything unrecognised, counts as no."""
    words = re.findall(r"[a-z']+", reply.lower())
    if not words or NO_WORDS.intersection(words):
        return False
    text = " ".join(words)
    return any(re.search(rf"\b{re.escape(p)}\b", text) for p in YES_PHRASES)


# No yes-word in it, and long enough not to come back as one: of its echoes 0 in 55 were heard as a yes, of "Shall I?" 8 in 68, one of which
# went through as "Okay." (tmp/worktrees/B/tmp/results/sure_wording2.txt, 22 Dec 2026).
SURE = "Shall I continue?"
# Asked instead of that before something that can't be taken back (serious() in jarvis/approval.py). Nothing here tells the user's voice from another
# person's: on macOS's voices the wake word's own embeddings mix up 39-43% of short answers, pitch and spectral shape 18-21%, and the "Jarvis"
# detector trained on the user lets about two in five of other voices through (eval/speaker_*.py, eval/approval.py, 27 Dec 2026). But a television's "okay", or one
# somebody says to somebody else, doesn't have Jarvis's name in it. No yes-word and no name in these two, so their echo is no answer.
WITH_NAME = "Say it with my name."
WITH_NAME_AGAIN = "Once more, with my name."
NAME_HEARD, NAME_CLEAR = 0.5, 0.7   # the detector's score when Whisper wrote the name too, and when only the detector heard it
AT_ONCE = 0.3  # seconds of listening before the speech began
TOO_LATE = 20.0    # seconds from the end of an answer to its words: by then it may be about something else
# Below this the yes/no hint words may have made the yes up: faint echoes of "Shall I?" came out as "Oh, yeah." and "Okay." at -0.73
# to -1.0, real yeses at -0.16 to -0.79, half of them above -0.34 (tmp/yes_check.py, 22 Dec 2026).
UNSURE_LOGPROB = -0.6


def says_yes_itself(question: str) -> bool:
    """The question holds words that would count as a yes if Jarvis heard itself."""
    text = " ".join(re.findall(r"[a-z']+", question.lower()))
    return any(re.search(rf"\b{re.escape(p)}\b", text) for p in YES_PHRASES)


class Confirmer(Protocol):
    def ask(self, question: str) -> bool: ...


YES_NO_PROMPT = "Yes. No. Yes, do it. Go ahead. Sure. Yeah. No, don't. Cancel."


class TextConfirmer:
    last_answer = ""

    def ask(self, question: str) -> bool:
        self.last_answer = input(f"Jarvis: {question} [yes/no] ")
        return is_yes(self.last_answer)


# "No. Open Spotify." answering "Open Splatter?": the no, then what was meant.
CORRECTION_RE = re.compile(r"^\W*(?:no|nope|nah|not that|wrong)(?:\W+(?:no|not that|wrong))*\W+"
                           r"(?P<said>i (?:said|meant|mean|want(?:ed)?)\W+)?(?P<rest>.+)$", re.I)

REQUEST_VERBS = {"open", "close", "quit", "play", "pause", "stop", "skip", "set", "turn", "make", "call", "send",
                 "text", "email", "message", "search", "find", "show", "type", "write", "go", "switch", "click",
                 "scroll", "start", "create", "add", "remind", "put", "move", "launch", "check", "tell", "read"}


def correction(answer: str) -> str | None:
    """The request inside a "no, <what I meant>" answer, or None for a plain no."""
    m = CORRECTION_RE.match(answer.strip())
    rest = m["rest"].strip() if m else ""
    words = re.findall(r"[a-z']+", rest.lower())
    # "No, you don't, bro." is not a request: without "I said/meant", the rest must open with a verb.
    if len(words) < 2 or not (m["said"] or words[0] in REQUEST_VERBS):
        return None
    return rest[:1].upper() + rest[1:]


class VoiceConfirmer:
    def __init__(self, speaker, recorder, stt, timeout: float):
        self.speaker, self.recorder, self.stt, self.timeout = speaker, recorder, stt, timeout
        self._correction = None
        self.last_question = ""
        self.last_answer = ""
        # Whose voice last_answer was (Agent._read_answer): "own", "near" or "unsure", or "user", which only says that it clearly wasn't Jarvis's own.
        # It never says that it wasn't somebody else's: with_name() is for that.
        self.last_voice = "unsure"

    find_name = None  # (a recording) -> whether "Jarvis" was said in it (jarvis/audio/name_check.py); main.py sets it. None: the name is never asked for
    serious = False  # what is asked about now can't be taken back: only a yes with the name counts (ask_for, Agent._ask)
    _named, _last_asked = False, ""   # the last answer had the name in it; what it answered
    _echoing = False  # Jarvis's own voice came back after the question being asked now
    reads_answers = False  # whoever asked reads last_answer in full (Agent._ask)

    def take_correction(self) -> str | None:
        """What the user said they meant when they last answered no, once."""
        text, self._correction = self._correction, None
        return text

    def ask(self, question: str, yes=is_yes) -> bool:
        """yes: what counts as a yes to this question; dictation also takes "send it" (jarvis/dictation.py)."""
        self.last_question, self._yes = question, yes
        self.last_answer, self.last_voice = "", "unsure"
        careful = self.serious and self.find_name is not None
        sure = WITH_NAME if careful else SURE
        approved = self._asked(sure if question == SURE else question, yes, sure)
        return self.with_name(yes if yes is not is_yes else lambda _answer: False) if approved and careful else approved

    def with_name(self, yes=lambda _answer: False) -> bool:
        """Whether the yes just given had Jarvis's name in it; asks for it when it hadn't, twice at most. True where a name can't be listened for."""
        if self._named or self.find_name is None:
            return True
        asked = self.last_question
        for question in (WITH_NAME_AGAIN,) if self._last_asked == WITH_NAME else (WITH_NAME, WITH_NAME_AGAIN):
            answer, own = self._hear(question, certain=True)
            if own:
                continue
            if answer is None or NO_START_RE.match(strip_wake_word(answer)):
                self._correction = correction(answer or "")
                break
            words = set(re.findall(r"[a-z']+", answer.lower()))
            # "Yes, Jarvis, delete it.", "Jarvis, I'm sure.": yes-words and the words of the question. Anything new in it ("but the other one") is no plain yes.
            its_words = re.findall(r"[a-z']+", asked.lower())
            says_so = (FILLER_WORDS | {"sure", *its_words[:1]}) - NOISE_WORDS - POINTERS   # a yes, or the action itself: "Jarvis, the rule" is neither
            if self._named and (words <= FILLER_WORDS | SURE_WORDS | set(its_words) and not NO_WORDS & words and words & says_so or yes(answer)):
                return True
        self.last_answer = ""
        print("[confirm] no yes with my name in it -> cancelled")
        return False

    def _asked(self, question: str, yes, sure: str) -> bool:
        answer, own = self._hear(question)
        unclear = answer is not None and not own and (self._made_up(answer) or self._at_once(answer))
        self._echoing = answer is not None and own and self.last_voice == "own"  # the microphone hears the speaker: known from here on
        asks_itself = not self._named and (says_yes_itself(question) or yes(re.split(r"(?<=[.!?])\s+", question.strip())[-1]))
        if answer is not None and (own or unclear or yes(answer) and asks_itself):
            # "Send Vivaan: yes, go ahead?": its own last words, back through the microphone, were a yes (2026-12-20).
            print(f"[confirm] {'that may have been my own voice' if own else 'that yes was unclear' if unclear else 'the question has yes-words in it'}; asking once more")
            answer, own = self._hear(sure, certain=True)  # a clear second yes goes through unless it really is the same voice
            if answer is not None and not own and (self._made_up(answer) or self._at_once(answer, again=True)):
                # The echo of "Shall I?" itself, heard as "Okay." and measuring like another voice (22 Dec suite): one last time.
                print("[confirm] that yes was unclear; asking one last time")
                answer, own = self._hear(sure, certain=True)
                if answer is not None and not own and (self._made_up(answer) or self._at_once(answer, again=True)):
                    print("[confirm] still unclear; that is no yes")  # the last answer was taken as it came (23 Dec suite, trial 194)
                    own = True
        if answer is None or own:
            # The agent reads last_answer too (Agent._read_answer): left there, Jarvis's own words became a yes by that way.
            self.last_answer = ""
            print("[confirm] no answer heard -> cancelled")
            return False
        if yes(answer) and yes is is_yes and not bare_answer(answer):
            # A yes-word somewhere in a longer sentence is no yes yet: "The new bridge. Sure. The weather looks fine.", a television in the
            # next room, was taken as one (22 Dec 2026). The agent has the model read it; where nobody does, it is asked once more.
            if self.reads_answers:
                return False
            print("[confirm] more than a yes; asking once more")
            again, own = self._hear(sure, certain=True)
            if again is None or own:
                self.last_answer = ""  # its own words must not be left for anyone to read as an answer
                return False
            if is_yes(again) and bare_answer(again) and not self._made_up(again):
                return True
            self._correction = correction(again)
            return False
        if yes(answer):
            return True
        self._correction = correction(answer)
        return False

    def _at_once(self, answer: str, again: bool = False) -> bool:
        """A yes that began as the question ended, in a voice that isn't clearly another's: the last word of the question on its way back does
        that, people take a moment. "Delete the old backups folder?" came back as "Yeah." in a quiet room (23 Dec 2026). again: the second
        question's own echo is hardly ever heard as a yes, so there only a voice over the first question's own-voice line is in doubt."""
        if self._named or not self._yes(answer) or getattr(self.recorder, "last_wait", AT_ONCE) >= AT_ONCE:  # no question has the name in it: no echo of one
            return False
        # Once an echo was caught, the next one may measure just under the line: "Shall I continue?" came back as "Yeah." (trial 604).
        return self.last_voice == "near" if again and not self._echoing else self.last_voice != "user"

    def _made_up(self, answer: str) -> bool:
        """A yes that only the yes/no hint words found: unsure, and not one without them. A faint echo makes those up."""
        if self._named or not self._yes(answer) or getattr(self.stt, "last_logprob", 0.0) >= UNSURE_LOGPROB:  # the detector heard more than the hint words made up
            return False
        again = self.stt.transcribe(self._audio, prompt="")
        print(f"[confirm] unsure of that yes; without the hint words it is {again!r}")
        return not self._yes(again)

    def _with_name_found(self, audio, answer: str) -> str:
        """The answer, with _named set when the name was in it. Two ears: Whisper reads the user's "Jarvis" as other words two times in three when it is
        hinted at yes and no, and hinted at the name it may make one up; the detector alone takes one short "okay" in eighteen for it."""
        if self.find_name is None or has_name(self._last_asked) or not (self.serious or has_name(answer)):
            return answer
        name, written = self.find_name(audio), has_name(answer)
        if name.sure >= NAME_HEARD if written else name.placed and name.sure >= NAME_CLEAR:
            behind = [_behind(answer)] if written or not NO_START_RE.match(answer) else []
            if not written:
                sureness = getattr(self.stt, "last_logprob", 0.0)
                again = self.stt.transcribe(audio, prompt="Jarvis.")
                self.stt.last_logprob = sureness   # of the answer itself (_made_up)
                behind = [_behind(again)] * has_name(again) + behind
            said = [set(re.findall(r"[a-z']+", x.lower())) - NOISE_WORDS for x in behind]   # hinted at the name it may write "Jarvis. Jarvis." and lose the yes
            # A no in either stands; then a plain yes in either; then what was written first.
            if rest := next((x for x, w in zip(behind, said) if NO_WORDS & w), "") or next((x for x, w in zip(behind, said) if w and bare_answer(x)), "") or (behind or [""])[-1]:
                answer, self._named = rest if has_name(rest) else f"Jarvis. {rest}", True
        print(f"[confirm] my name in it: {name.sure:.2f}{', with more after it' if name.placed else ''} -> {'yes' if self._named else 'no'}")
        return answer

    def _hear(self, question: str, certain: bool = False) -> tuple[str | None, bool]:
        """(what was answered to this question, whether it was Jarvis's own voice). Nothing said, or said too late, is None."""
        self._last_asked, self._named = question, False
        self.speaker.say(question)
        # say() returns when the sound is handed to the device, not when it has left the speaker: the rest would be recorded as an answer.
        if (left := getattr(self.speaker, "sound_out_at", lambda: 0.0)() - time.monotonic()) > 0:
            time.sleep(min(left, 1.0))
        self.stt.next_prompt = YES_NO_PROMPT  # so an early transcription (Transcriber.speculate) can be used
        audio = self.recorder.record(start_timeout=self.timeout)
        self.last_voice, self._audio = "unsure", audio
        if audio is None:
            return None, False
        heard_at = time.monotonic()
        # The usual hint words (app names, commands) turned short yeses into "Yet." or "You didn't.":
        # 57 of 66 test answers right with them, 62 with these; no "no" was ever heard as yes.
        answer = self.stt.transcribe(audio, prompt=YES_NO_PROMPT)
        if self.find_name is not None and answer.strip() and not strip_wake_word(answer):  # "Jarvis." and a breath before the yes: one answer
            self.stt.next_prompt = YES_NO_PROMPT
            if (more := self.recorder.record(start_timeout=self.timeout, drain=False)) is not None:
                self._audio = audio = np.concatenate([audio, more])
                answer, heard_at = self.stt.transcribe(audio, prompt=YES_NO_PROMPT), time.monotonic()
        print(f"[confirm] heard: {answer!r}")
        if time.monotonic() - heard_at > TOO_LATE:
            print("[confirm] that took too long to make out; not taking it as an answer")
            return None, False
        self.last_answer = answer = self._with_name_found(audio, answer)
        # Not only a yes: the model may read "run make in the terminal" as one, and "Stop watching that price." (its own question
        # back, 2026-12-21) as a no with a new request in it. A bare no is taken from anybody.
        last_sound = getattr(self.speaker, "last_sound", None)  # none: a speaker that makes no sound has no echo
        if last_sound is None:
            self.last_voice = "user"
            return answer, False
        if not answer.strip() or NO_START_RE.match(answer) and bare_answer(answer):
            return answer, False
        after = getattr(self.recorder, "last_wait", 0.0)
        own, self.last_voice, alike = echo.judge(audio, last_sound(), certain)
        print(f"[confirm] likeness to my own voice: {alike}, {after:.2f} s after the question")
        return answer, own


@contextmanager
def careful(confirmer, serious: bool = True):
    """While this lasts, a yes must have Jarvis's name in it, when what is asked about can't be taken back. Typed and phone answers are the user's as they are."""
    if hasattr(confirmer, "serious"):
        before, confirmer.serious = confirmer.serious, serious
        try:
            yield
        finally:
            confirmer.serious = before
    else:
        yield


def ask_for(confirmer, question: str, **how) -> bool:
    """A yes to something that can't be taken back, for whoever asks without the agent's gate."""
    with careful(confirmer):
        return confirmer.ask(question, **how)


def log_action(tool: str, args: dict, decision: str, result: str = ""):
    from jarvis import experience
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "tool": tool, "args": experience.args_for_log(tool, args),
             "decision": decision, "result": result[:500]}
    with LOG_PATH.open("a") as f:
        f.write(json.dumps(entry) + "\n")
