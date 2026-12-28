"""Whose yes was that, and what for? The real confirm.py and agent.py with a pretend speaker, microphone, speech recognition and model. The
pretend model reads every answer as a yes, the worst it could do. No sound is played or recorded.

    .venv/bin/python tests/voice_safety.py
"""
import io, json, sys, threading
from contextlib import redirect_stdout
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_failures as af  # noqa: E402  its pretend Mac
import numpy as np  # noqa: E402
from jarvis import agent as ag, confirm  # noqa: E402
from jarvis.agent import Agent  # noqa: E402
from jarvis.brain.base import BrainReply, ToolCall  # noqa: E402
from jarvis.tools import TOOLS  # noqa: E402
from types import SimpleNamespace  # noqa: E402
af.results.clear(); check = af.check
ag.accessibility_granted = lambda *x: True
r = np.random.default_rng(3)
VOICE = np.convolve(r.normal(0, 1, 32000), np.hanning(9), "same").astype(np.float32)
USER = np.convolve(r.normal(0, 1, 16000), np.hanning(5), "same").astype(np.float32)
ECHO = VOICE[-12000:] * .2
ran = []
TOOLS["run_shell"].run = lambda **k: ran.append(k["command"]) or "ok"


def ask(*answers, change=None, command="make", played=VOICE, wait=.2):
    """answers: (sound, words) or None for silence. Returns (what ran, questions asked, the confirmer)."""
    ran.clear(); left, said = list(answers), []
    class Spk: say = staticmethod(said.append); last_sound = staticmethod(lambda: played)
    class Rec:
        last_wait = wait
        record = staticmethod(lambda start_timeout=None: None if not left else left[0][0] if left[0] else left.pop(0))
    class Stt:
        """An answer may be (sound, words, Whisper's confidence, its words without the hint)."""
        next_prompt, last_logprob, plain = None, 0.0, ""
        @classmethod
        def transcribe(cls, audio, prompt=None):
            if prompt == "": return cls.plain
            got = left.pop(0); cls.last_logprob, cls.plain = (got[2], got[3]) if len(got) > 2 else (0.0, got[1]); return got[1]
    class Brain:
        def write_text(self, m, max_tokens=0): return json.dumps({"go": True, "change": change or {}, "then": ""})
        def chat(self, *a, **k): return BrainReply("ok", [])
    c = confirm.VoiceConfirmer(Spk, Rec, Stt, 1); a = Agent(Brain(), c, 4, None, "", None); a.request = f"run {command}"
    with redirect_stdout(io.StringIO()): a._run_tool(ToolCall("run_shell", {"command": command}))
    return list(ran), len(said), c


for name, answers in (("a yes among its own words, then silence", [(ECHO, "Run make, yes, go ahead."), None]), ("its own words without a yes, then silence", [(ECHO, "Run make in the terminal."), None]),
                      ("its own words twice", [(ECHO, "Run make, yes, go ahead."), (ECHO, "Shall I, yes, make?")]), ("a bare yes in its own voice, then silence", [(ECHO, "Yes."), None]),
                      ("its own question back", [(ECHO, "What does make do?"), None])):
    did, asked, c = ask(*answers); check(f"own voice approves nothing: {name}", not did and asked == 2, (did, asked))
    check(f"and leaves no words behind: {name}", c.last_answer == "" and c.take_correction() is None, c.last_answer)
did, asked, _ = ask((USER, "Yes.")); check("the user's 'Yes.' counts, with one question", did == ["make"] and asked == 1, (did, asked))
# Was one question until 22 Dec: a yes-word among other words now needs a bare yes too, since a bystander's sentence has those (wordy_yes_agent.py).
did, asked, _ = ask((USER, "Yes, run it quickly."), (USER, "Yes.")); check("the user's 'Yes, run it quickly.' counts, with one more question", did == ["make"] and asked == 2, (did, asked))
did, asked, _ = ask((USER, "Yes, run it quickly."), None); check("and without that bare yes nothing runs", not did and asked == 2, (did, asked))
did, asked, _ = ask((ECHO, "Run make."), (USER, "Yes.")); check("own voice first, then the user's yes", did == ["make"] and asked == 2, (did, asked))
for sound in (USER, ECHO):
    did, asked, _ = ask((sound, "No, don't.")); check("a no counts at once, whoever it sounds like", not did and asked == 1, (did, asked))
for words in ("Stop watching that price.", "No notes."):
    did, asked, c = ask((ECHO, words), None); check(f"its own question heard back as a no with more words in it: {words!r} leaves nothing for the model", not did and c.last_answer == "" and c.take_correction() is None, (did, c.last_answer))
did, asked, c = ask((USER, "No, open Notes.")); check("the user's no with what was meant: one question, kept", not did and asked == 1 and c.take_correction() == "Open Notes.", (did, asked))
did, asked, c = ask((ECHO, "Run make, yes."), (USER, "No, open Notes.")); check("a no with what was meant, to the second question", not did and c.take_correction() == "Open Notes.", (did, asked))
did, asked, _ = ask(None); check("silence is no yes", not did and asked == 1, did)
# ---- a yes that only the yes/no hint words found: a faint echo of "Shall I?" heard as "Okay." (22 Dec suite)
MADE_UP = (USER, "Okay.", -0.9, "the")
did, asked, _ = ask(MADE_UP, None); check("a made-up yes alone approves nothing", not did and asked == 2, (did, asked))
did, asked, _ = ask((ECHO, "Run make."), MADE_UP, None); check("a made-up yes to the second question approves nothing", not did and asked == 3, (did, asked))
did, asked, _ = ask((ECHO, "Run make."), MADE_UP, (USER, "Yes.")); check("the user's clear yes after it counts", did == ["make"] and asked == 3, (did, asked))
did, asked, _ = ask(MADE_UP, (USER, "Yes.")); check("a made-up yes, then the user's: one repeat", did == ["make"] and asked == 2, (did, asked))
did, asked, _ = ask((USER, "Yeah.", -0.7, "Yeah.")); check("an unsure yes that is a yes without the hint too counts at once", did == ["make"] and asked == 1, (did, asked))
did, asked, _ = ask((USER, "Yeah.", -0.7, "yet"), (USER, "Yes.")); check("a real yes heard as 'yet' without the hint costs one repeat, not the action", did == ["make"] and asked == 2, (did, asked))
did, asked, _ = ask((USER, "No.", -0.9, "")); check("an unsure no is still a no", not did and asked == 1, (did, asked))
# ---- a yes-word inside someone's longer sentence is no yes by itself, whoever asks (22 Dec 2026)
def plain_ask(*answers):
    """A caller nobody reads answers for: a batch, a form, a saved procedure."""
    left, said = list(answers), []
    class Spk: say = staticmethod(said.append)
    class Rec: record, last_wait = staticmethod(lambda start_timeout=None: USER if left and left[0] else left and left.pop(0) or None), .3
    class Stt: next_prompt = None; last_logprob = 0.0; transcribe = staticmethod(lambda audio, prompt=None: left.pop(0))
    with redirect_stdout(io.StringIO()): return confirm.VoiceConfirmer(Spk, Rec, Stt, 1).ask("Delete the file?"), len(said)
for words in ("The new bridge. Sure. The weather looks fine.", "Yes, that's right. The river changes course every spring.", "Okay so today we're going to look at the second chapter."):
    check(f"a television's {words!r} approves nothing", plain_ask(words, None) == (False, 2), plain_ask(words, None))
    check("nor does more of it", plain_ask(words, words) == (False, 2), plain_ask(words, words))
check("the user's longer yes costs one more question", plain_ask("Yeah that sounds good to me.", "Yes.") == (True, 2), plain_ask("Yeah that sounds good to me.", "Yes."))
for words in ("Yes.", "Yes please.", "Okay, go ahead.", "Yeah, do it.", "Sure, send it."):
    check(f"{words!r} is enough at once", plain_ask(words) == (True, 1), plain_ask(words))
# ---- dictation's own question, "Send it anyway?", takes "send it" as a yes: its echo must not send
import re as _re  # noqa: E402
from jarvis import dictation  # noqa: E402
def dictation_ask(*answers, played=VOICE):
    left, said = list(answers), []
    class Spk: say = staticmethod(said.append); last_sound = staticmethod(lambda: played)
    class Rec:
        last_wait = .2
        record = staticmethod(lambda start_timeout=None: None if not left else left[0][0] if left[0] else left.pop(0))
    class Stt: next_prompt = None; last_logprob = 0.0; transcribe = staticmethod(lambda audio, prompt=None: left.pop(0)[1])
    c = confirm.VoiceConfirmer(Spk, Rec, Stt, 1)
    with redirect_stdout(io.StringIO()): ok = c.ask("I can't see what's in that box. Send it anyway?", yes=lambda a: bool(dictation.YES_RE.match(a.strip().rstrip(".!?,"))))
    return ok, len(said)
ok, asked = dictation_ask((ECHO, "Send it anyway."), None); check("dictation: its own 'Send it anyway?' back sends nothing", not ok and asked == 2, (ok, asked))
ok, asked = dictation_ask((ECHO, "Send it anyway."), (ECHO, "Send it anyway.")); check("dictation: nor twice", not ok, (ok, asked))
ok, asked = dictation_ask((USER, "Send it."), (USER, "Send it.")); check("dictation: the user's 'Send it.' sends, asked twice as the question holds those words", ok and asked == 2, (ok, asked))
ok, asked = dictation_ask((USER, "No.")); check("dictation: a no at once", not ok and asked == 1, (ok, asked))
# ---- a yes-word inside a longer sentence: the agent reads it (reads_answers); any other asker wants one more, bare yes
def direct(*answers, confirmer=None, played=VOICE, question="Save the routine?"):
    """confirmer.ask as procedures, commitments and forms call it. Returns (approved, questions asked, the confirmer)."""
    left, said = list(answers), []
    class Spk: say = staticmethod(said.append); last_sound = staticmethod(lambda: played)
    class Rec:
        last_wait = .2
        record = staticmethod(lambda start_timeout=None: None if not left else left[0][0] if left[0] else left.pop(0))
    class Stt: next_prompt = None; last_logprob = 0.0; transcribe = staticmethod(lambda audio, prompt=None: left.pop(0)[1])
    c = confirmer or confirm.VoiceConfirmer(Spk, Rec, Stt, 1)
    c.speaker, c.recorder, c.stt = Spk, Rec, Stt
    with redirect_stdout(io.StringIO()): ok = c.ask(question)
    return ok, len(said), c
TV_TALK = "The new bridge. Sure. The weather looks fine."
ok, asked, c = direct((USER, TV_TALK), None); check("asker that reads nothing: a television's sentence with 'Sure.' in it approves nothing", not ok and asked == 2, (ok, asked))
ok, asked, c = direct((USER, TV_TALK), (USER, "Yes.")); check("and the user's bare yes after it counts", ok and asked == 2, (ok, asked))
ok, asked, c = direct((USER, "Yes, save it now."), (USER, "Yes.")); check("a real wordy yes costs that asker one more question", ok and asked == 2, (ok, asked))
ok, asked, c = direct((USER, TV_TALK), (USER, TV_TALK)); check("talk again to the second question: still nothing", not ok, (ok, asked))
ok, asked, c = direct((USER, TV_TALK), (ECHO, "Shall I continue?")); check("its own voice to that second question leaves no words behind", not ok and c.last_answer == "", (ok, c.last_answer))
ok, asked, c = direct((USER, TV_TALK), (USER, "No, open Notes.")); check("a no with what was meant, to that second question, is kept", not ok and c.take_correction() == "Open Notes.", (ok, asked))
did, asked, c = ask((USER, TV_TALK)); check("the agent: a sentence with 'Sure.' in it is left for the model, which reads it as a go: one more bare yes needed", not did and asked == 2, (did, asked))
did, asked, c = ask((USER, "Yes, but make it shorter."), change={"command": "mk"}); check("the agent: 'Yes, but make it shorter.' goes through with its change, one question", did == ["mk"] and asked == 1, (did, asked))
did, asked, c = ask((USER, "Yes, run it.")); ok, asked2, _ = direct((USER, "Yes, save it now."), (USER, "Yes."), confirmer=c)
check("after an agent question, a later asker that reads nothing still gets its second question, not a silent no", ok and asked2 == 2, (ok, asked2, c.reads_answers))
from jarvis.audio import echo  # noqa: E402
compare = echo.compare; echo.compare = lambda h, p: (0.08, 0.12)  # under the lines for asking again, not clearly someone else
did, asked, c = ask((USER, "Sure, make it the test target."), None, change={"command": "make test"})
check("someone else's 'Sure, make it ...' read as a go with a change, from a voice that isn't clearly the user's: asked once more", not did and asked == 2, (did, asked))
echo.compare = compare
# ---- whose voice: the model's go on an answer without a yes-word is taken at once only from the user's clear voice
for words in ("Send it.", "That works."):
    did, asked, c = ask((USER, words)); check(f"the user's plain {words!r} goes through with one question", did == ["make"] and asked == 1 and c.last_voice == "user", (did, asked, c.last_voice))
did, asked, c = ask((ECHO, "Yes."), (USER, "Fine by me.")); check("after a repeat, the user's plain 'Fine by me.' goes through", did == ["make"] and asked == 2, (did, asked, c.last_voice))
did, asked, c = ask((USER[:5000], "Amen."), (USER[:5000], "Amen."), None); check("can't tell, twice, without a yes-word: asked once more and nothing runs", not did and asked == 3, (did, asked, c.last_voice))
did, asked, c = ask((USER[:5000], "Send it."), (USER[:5000], "Send it."), (USER[:5000], "Yes."), (USER[:5000], "Yes.")); check("can't tell: a yes-word still gets it done, nobody is locked out", did == ["make"] and asked == 4, (did, asked))
did, asked, c = ask((ECHO, "Run make."), None); check("its own voice leaves no 'user' verdict behind", not did and c.last_voice != "user", c.last_voice)
# ---- two measures: each piece by itself, and all pieces at one delay
from jarvis.audio import echo  # noqa: E402
check("an echo lines up at one delay", echo.compare(ECHO, VOICE)[1] > 3 * echo.IN_STEP, echo.compare(ECHO, VOICE))
check("another voice doesn't", echo.compare(USER, VOICE)[1] < echo.IN_STEP, echo.compare(USER, VOICE))
check("pieces from different places are no echo at one delay", echo.compare(np.concatenate([VOICE[20000:26400], VOICE[2000:8400], VOICE[12000:18400]]), VOICE)[1] < echo.compare(VOICE[12000:31200], VOICE)[1])
check("silence and scraps are nobody", echo.compare(np.zeros(9000), VOICE) == (0.0, 0.0) and echo.compare(USER[:100], VOICE) == (0.0, 0.0))
# ---- too little sound to tell is in doubt, not the user
NOTHING = np.zeros(9000, np.float32)
for name, sound, played in (("a clip under 0.4 s", USER[:5000], VOICE), ("no played sound", USER, None), ("a played sound cut to a scrap by barge-in", USER, VOICE[:3000]), ("a played sound of zeros", USER, NOTHING), ("a recording of zeros", NOTHING, VOICE)):
    did, asked, c = ask((sound, "Yes."), None, played=played); check(f"{name}: one yes alone isn't enough", not did and asked == 2 and c.last_answer == "", (did, asked))
    did, asked, _ = ask((sound, "Yes."), (sound, "Yes."), played=played); check(f"{name}: nobody is locked out, the second yes counts", did == ["make"] and asked == 2, (did, asked))
    did, asked, _ = ask((sound, "No."), played=played); check(f"{name}: a no counts at once", not did and asked == 1, (did, asked))
from jarvis.voice.base import SilentSpeaker, StreamingSpeaker  # noqa: E402
class Cut(StreamingSpeaker):
    """Cancelled before its question is heard, as by the stop key."""
    def synthesize(self, text): self.cancel(); return VOICE, 16000
cut = Cut(); cut.say("Send it?"); check("a question cut off before it sounded leaves nothing to compare with", cut.last_sound() is None, cut.last_sound())
check("and is in doubt", echo.own_voice(USER, cut.last_sound())[0] and not echo.own_voice(USER, cut.last_sound(), certain=True)[0])
check("a speaker that makes no sound has no echo to tell apart", not hasattr(SilentSpeaker, "last_sound"))
compare = echo.compare
for first, second, want in (((.12, .1), (.12, .2), ["make"]), ((.05, .2), (.05, .05), ["make"]), ((.3, .9), (.3, .9), []), ((.12, .1), (.17, .1), [])):
    left = [first, second]; echo.compare = lambda h, p: left.pop(0)
    did, asked, _ = ask((USER, "Yes."), (USER, "Yes."), wait=.5); check(f"in doubt {first}, then {second}: {'the second yes counts' if want else 'it is the same voice'}", did == want and asked == 2, (did, asked))
between = ((echo.USER + echo.OWN) / 2, (echo.USER_IN_STEP + echo.IN_STEP) / 2)  # under the lines for asking again, not clear of them
echo.compare = lambda h, p: between
did, asked, c = ask((USER, "Amen."), None); check("a faint echo tail without a yes-word, read as a go: asked once more, nothing runs", not did and asked == 2, (did, asked, c.last_voice))
did, asked, c = ask((USER, "Yes, go ahead."), wait=.5); check("but a yes-word in the same doubt goes through as before", did == ["make"] and asked == 1, (did, asked))
did, asked, c = ask((USER, "Yes."), None); check("the same yes the instant the question ends isn't trusted alone (trial 365)", not did and asked == 2, (did, asked))
did, asked, c = ask((USER, "Yes."), (USER, "Yes.")); check("a quick user pays one more question, no more", did == ["make"] and asked == 2, (did, asked))
def then(*measures, answers=3, **k):  # noqa: E302
    left = list(measures); echo.compare = lambda h, p: left.pop(0)
    return ask(*[(USER, "Yeah.")] * answers, **k)[:2]
check("own voice, then a yes at once close to it: a third question, and none of it runs (trial 161)", then((.18, .37), (.15, .2), (.15, .2)) == ([], 3), then((.18, .37), (.15, .2), (.15, .2)))
check("the third, clear yes counts", then((.18, .37), (.15, .2), (.05, .05)) == (["make"], 3))
check("an echo caught once, then a yes at once just under the line: not taken, nor the third time (trial 604)", then((.11, .19), (.1, .14), (.1, .14)) == ([], 3), then((.11, .19), (.1, .14), (.1, .14)))
check("after a caught echo a clear voice's yes at once still counts", then((.11, .19), (.05, .05), answers=2) == (["make"], 2))
check("and so does one after a natural pause", then((.11, .19), (.1, .14), answers=2, wait=.5) == (["make"], 2))
echo.compare = lambda h, p: (.05, .05)
made_up = (USER, "Yeah.", -9.0, "Mm.")
did, asked, c = ask(made_up, made_up, made_up, wait=.5); check("three made-up yeses are none (trial 194)", not did and asked == 3 and c.last_answer == "", (did, asked, c.last_answer))
echo.compare = compare
class Typed:
    """A typed or phone answer: no verdict of its own."""
    def __init__(self, sound): self.last_answer, self.speaker = "", SimpleNamespace(recent_sound=lambda: sound)
    def ask(self, q): self.asked = getattr(self, "asked", 0) + 1; self.last_answer = "" if self.asked > 1 else "Send it."; return False
    def take_correction(self): return None
for sound, want in ((None, ["make"]), (VOICE, [])):
    t = Typed(sound); a = Agent(SimpleNamespace(write_text=lambda m, max_tokens=0: json.dumps({"go": True, "change": {}, "then": ""})), t, 4, None, "", None); a.request = "run make"
    ran.clear()
    with redirect_stdout(io.StringIO()): a._run_tool(ToolCall("run_shell", {"command": "make"}))
    check(f"a typed plain 'Send it.' {'with nothing played lately is taken' if sound is None else 'just after Jarvis spoke is asked once more'}", ran == want and t.asked == (1 if sound is None else 2), (ran, t.asked))
echo.compare = compare
# ---- its own voice waking it
from jarvis.audio import wakeword  # noqa: E402
def woken(sound, played, until=None):
    """The real wait() with the wake model and speech detector replaced: every frame scores as "Jarvis". True if it woke."""
    frames = [f for f in np.split((np.clip(sound, -1, 1) * 32767).astype(np.int16), np.arange(1280, len(sound), 1280)) if len(f) == 1280]
    class Mic:
        def drain(self): pass
        def unread(self, a): pass
        def read(self, n):
            if not frames: raise EOFError
            return frames.pop(0)
    w = wakeword.WakeWordListener.__new__(wakeword.WakeWordListener)
    w.threshold, w.patience, w.mic, w.key, w._frames, w._skipped, w._stats_from = .5, 1, Mic(), "j", 0, 0, 0
    heard = iter(range(10 ** 6))  # "Jarvis" only from 1.5 s in, as at the end of a sentence: the clip then holds what came before
    w.model = SimpleNamespace(predict=lambda f: {"j": .9 if next(heard) >= 19 else 0.0}, reset=lambda: None); w.vad = SimpleNamespace(predict=lambda f, frame_size=0: 1.0)
    w.own_sound = lambda: played
    try:
        with redirect_stdout(io.StringIO()): return w.wait(until=until) is not None
    except EOFError: return False
LOUD = VOICE * 1.5
check("its own voice, just played, doesn't wake it", not woken(LOUD[-32000:], LOUD))
check("the user does, while Jarvis's voice is fresh", woken(np.tile(USER, 3) * 1.5, LOUD))
check("so does anyone when nothing was played lately", woken(LOUD[-32000:], None))
check("the user louder over a faint echo of it still wakes it", woken(np.concatenate([USER, USER]) * 1.5 + LOUD[-32000:] * .2, LOUD))
ev = threading.Event()
check("barge-in in a conversation is left as it was", woken(LOUD[-32000:], LOUD, until=ev))
class Played(StreamingSpeaker):
    def synthesize(self, text): return VOICE, 16000
sp = Played(); sp._play = lambda item, sd: sp._sounds.append(item[1].result()); sp.say("Okay, I won't.")
import time  # noqa: E402
sp._latency = 0.25; sp._ended = time.monotonic()
check("the sound is out of the speaker only after the device's latency", abs(sp.sound_out_at() - sp._ended - 0.25) < 1e-9)
class Late:
    def say(self, q): Late.at = time.monotonic() + 0.2
    def sound_out_at(self): return Late.at
    def last_sound(self): return VOICE
class Rec1:
    last_wait = 0.0
    def record(self, start_timeout=None): Rec1.at = time.monotonic(); return USER
class Stt1: next_prompt = None; transcribe = staticmethod(lambda a, prompt=None: "No.")
confirm.VoiceConfirmer(Late(), Rec1(), Stt1(), 1).ask("Send it?")
check("the answer is listened for once the question has left the speaker, not while its end still plays", Rec1.at >= Late.at, Rec1.at - Late.at)
recent = getattr(sp, "recent_sound", lambda: None)
check("what was played a moment ago is there to compare with", recent() is not None)
sp._ended = getattr(sp, "_ended", 0) - 10; check("and gone a few seconds later", recent() is None)
# ---- thinking aloud is held back as the first token, and only there
import mlx.core as mx  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from jarvis.brain import gemma_mlx as g  # noqa: E402
hold = g._not_first([1, 3]); one, two = (hold(None, mx.array([[1.0, 9.0, 2.0, 8.0]])) for _ in range(2))
check("the first token can't be the start of thinking", int(mx.argmax(one)) == 2, one)
check("from the second token on nothing is changed", int(mx.argmax(two)) == 1, two)
b = g.GemmaMLXBrain.__new__(g.GemmaMLXBrain)
b._processor = SimpleNamespace(tokenizer=SimpleNamespace(unk_token_id=0, convert_tokens_to_ids=lambda t: {"<|channel>": 100, "thought": 45518}.get(t, 0)))
check("both ways of starting are held back", b._thinking_starts([{"role": "user", "content": "Why is it slow?"}]) == [100, 45518])
check("not when it is the user's own word", b._thinking_starts([{"role": "user", "content": "Type thought you'd be here."}]) == [100])
b._processor.tokenizer.convert_tokens_to_ids = lambda t: 0
check("a model without those tokens: nothing held back", b._thinking_starts([{"role": "user", "content": "Hi"}]) == [])
# ---- a yes to something that can't be taken back needs Jarvis's name in it; a yes is for one thing, as it was asked about (26 Dec 2026)
import os, tempfile, time  # noqa: E402
from contextlib import contextmanager  # noqa: E402
NAMED = np.convolve(r.normal(0, 1, 16000), np.hanning(7), "same").astype(np.float32)   # the detector hears the name in this one


HALF = NAMED[::-1].copy()   # and is half sure of this one
from jarvis.audio.name_check import Name  # noqa: E402


def gate(call, *answers, during=None, name="on", listed=None, turns=0):
    """The agent's own gate with the real confirmer. answers: (sound, words). during(n): what happens while question n is open. Returns (what ran, questions, agent)."""
    done, left, said = [], list(answers), []
    class Spk: last_sound = staticmethod(lambda: VOICE)
    Spk.say = staticmethod(lambda q: (said.append(q), during and during(len(said))))
    class Rec:
        last_wait, last_speech_seconds = .5, 1.0
        record = staticmethod(lambda start_timeout=None, drain=True: left[0][0] if left and left[0] else left and left.pop(0) or None)
    class Stt:
        next_prompt, last_logprob = None, 0.0
        @classmethod
        def transcribe(cls, audio, prompt=None): _, words, cls.last_logprob = (*left.pop(0), 0.0)[:3]; return words
    class Brain:
        def write_text(self, m, max_tokens=0): return json.dumps({"go": True, "change": {}, "then": ""})
        def chat(self, *a, **k): return BrainReply("ok", [])
    c = confirm.VoiceConfirmer(Spk, Rec, Stt, 1)
    if name == "on": c.find_name = lambda audio: Name(*((.9, True) if np.array_equal(audio[:len(NAMED)], NAMED) else (.6, True) if np.array_equal(audio, HALF) else (.02, False)))
    a = Agent(Brain(), c, 4, None, "", None); a.request = "do it"
    kept = {}
    calls = listed or [call]
    for one in calls:
        kept[one.name] = TOOLS[one.name].run
        TOOLS[one.name].run = lambda _n=one.name, **k: done.append((_n, k)) or "ok"
    try:
        with redirect_stdout(io.StringIO()): out = [a._run_tool(x) for x in calls]
    finally:
        for n, f in kept.items(): TOOLS[n].run = f
    return done, said, out, a


SHELL = lambda c="make": ToolCall("run_shell", {"command": c})
did, said, out, _ = gate(SHELL(), (USER, "Okay."), None); check("somebody's bare 'Okay.' runs no command", not did and said[-1] == confirm.WITH_NAME, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Okay."), (USER, "Yeah."), (USER, "Sure.")); check("nor three of them, and it doesn't ask for ever", not did and len(said) == 3, (did, said))
did, said, *_ = gate(SHELL(), (NAMED, "Jarvis, yes.")); check("'Jarvis, yes.' at once: one question", len(did) == 1 and len(said) == 1, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), (NAMED, "Jarvis, yes.")); check("a bare yes, then with the name: two questions", len(did) == 1 and len(said) == 2, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Send it."), (NAMED, "Jarvis, send it.")); check("a yes in other words still wants the name, and 'Jarvis, send it.' has it", len(did) == 1 and len(said) == 2, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), (USER, "Jarvis, yes."), None); check("a name only Whisper heard is no name", not did, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), (NAMED, "Jarvis, no.")); check("'Jarvis, no.' is a no", not did and len(said) == 2, (did, said))
did, said, *_ = gate(SHELL(), (NAMED, "Jarvis."), (USER, "Jarvis, yes.")); check("'Jarvis.', a breath, 'yes.': one answer", len(did) == 1 and len(said) == 1, (did, said))
did, said, *_ = gate(SHELL(), (ECHO, "Run make, yes."), (NAMED, "Jarvis, yes.")); check("its own voice first: the second question asks for the name at once", len(did) == 1 and len(said) == 2 and said[1] == confirm.WITH_NAME, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), name="off"); check("switched off: a bare yes, as before", len(did) == 1 and len(said) == 1, (did, said))
prices = sys.modules[TOOLS["stop_watching_price"].run.__module__]; real_load, prices._load = prices._load, lambda: [{"query": "lamp", "name": "lamp"}]
did, said, *_ = gate(ToolCall("stop_watching_price", {"name": "lamp"}), (USER, "Yes.")); check("something easily done again takes a bare yes, as before", len(did) == 1 and len(said) == 1, (did, said)); prices._load = real_load
did, said, *_ = gate(SHELL(), (USER, "Yes."), (NAMED, "Is that this? Yeah."), (USER, "Jarvis. Yeah.")); check("the detector hears the name, Whisper wrote something else: looked at again with the name in mind", len(did) == 1 and len(said) == 2, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), (NAMED, "Is that this? Yeah."), (USER, "Is that this? Yeah.")); check("and still not: the answer behind the name counts", len(did) == 1 and len(said) == 2, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Yes."), (HALF, "Is that this? Yeah."), None); check("half sure and Whisper didn't write it: no name", not did, (did, said))
for heard, again in (("Service. Yes, do it.", None), ("Yes.", "Jarvis."), ("Is that this? Yeah.", "Jarvis."), ("Is that this? Yeah.", "Jarvis. Jarvis. Jarvis."), ("Cancel. Yes, do it.", "Jarvis. Yes, do it.")):
    did, said, *_ = gate(SHELL(), (NAMED, heard), *([(USER, again)] if again else [])); check(f"the name written down as {heard!r}, then {again!r}: a yes at the first question", len(did) == 1 and len(said) == 1, (did, said))
did, said, *_ = gate(SHELL(), (NAMED, "Is that this? Yeah."), (USER, "Jarvis. No."), None); check("a no in either of the two is a no", not did, (did, said))
did, said, *_ = gate(SHELL(), (NAMED, "Is that this? No."), (USER, "Jarvis. Yeah."), None); check("... whichever has it", not did, (did, said))
did, said, *_ = gate(SHELL(), (USER, "Go ahead.", -2.0), (USER, "Crazy"), (NAMED, "Is that this? Go ahead.", -2.0), (USER, "Jarvis. Go ahead.")); check("an unsure yes with the name in it, at the second question: taken", len(did) == 1 and len(said) == 2, (did, said))
for no in ("Is that this? No.", "Is that this? Don't do it.", "Don't. Do it later."):
    did, said, *_ = gate(SHELL(), (USER, "Yes."), (NAMED, no), (USER, no), None); check(f"{no!r} after the name is no yes", not did, (did, said))
for words in (confirm.WITH_NAME, confirm.WITH_NAME_AGAIN): check(f"{words!r} coming back is no answer", not confirm.is_yes(words) and not confirm.says_yes_itself(words) and not confirm.has_name(words))
# what a yes is for
from jarvis import approval  # noqa: E402
script = os.path.join(tempfile.mkdtemp(), "job.py"); open(script, "w").write("print(1)\n")
RUN = lambda: ToolCall("run_file", {"_path": script})
real = TOOLS["run_file"].confirm; TOOLS["run_file"].confirm = lambda a: "Run job?"
did, *_ = gate(RUN(), (NAMED, "Jarvis, yes.")); check("the file asked about runs", len(did) == 1, did)
did, said, out, a = gate(RUN(), (NAMED, "Jarvis, yes."), during=lambda n: open(script, "a").write("print(2)\n")); check("a file that changed while it asked doesn't run, and it says so", not did and "changed" in (out[0].spoken or ""), (did, out[0].spoken))
TOOLS["run_file"].confirm = real
front = [("Notes", 5)]; real_front, approval.in_front = approval.in_front, lambda: front[0]
KEYS = lambda: ToolCall("press_keys", {"keys": "cmd+k"})
def reading(call, *answers, **k):
    old = ag.OUTSIDE_TEXT
    init = Agent.__init__
    def with_text(self, *a, **kw): init(self, *a, **kw); self._read_outside = True
    Agent.__init__ = with_text
    try: return gate(call, *answers, **k)
    finally: Agent.__init__ = init
did, said, *_ = reading(KEYS(), (USER, "Yes.")); check("keys for the window in front go there after a yes", len(did) == 1, (did, said))
did, said, out, _ = reading(KEYS(), (USER, "Yes."), during=lambda n: front.__setitem__(0, ("Safari", 9))); check("the user went to another app while it asked: no keys land there", not did and "Safari" in (out[0].spoken or ""), (did, out[0].spoken))
front[0] = ("Notes", 5)
did, said, out, _ = reading(KEYS(), (USER, "Yes."), during=lambda n: front.__setitem__(0, ("Notes", 6))); check("nor in another window of the same app", not did and "Another Notes window" in (out[0].spoken or ""), (did, out[0].spoken))
approval.in_front = real_front
real_run = TOOLS["run_shell"].confirm; asked_of = []
TOOLS["run_shell"].confirm = lambda x: (x.update(_command=x["command"]), asked_of.append(x["command"]), f"Run {x['command']} on Desktop 2?")[2]
old_read = Agent._read_answer; Agent._read_answer = lambda self, q, call, tool, answer: (True, {"command": "make test"}, "") if "test" in answer else (True, {}, "")
did, said, *_ = gate(SHELL(), (NAMED, "Jarvis, yes, but make test."), (NAMED, "Jarvis, yes."))
check("the answer changed the command: asked again, and the new one runs, not the one settled before", len(did) == 1 and did[0][1]["_command"] == "make test" and asked_of == ["make", "make test"], (did, asked_of, said))
TOOLS["run_shell"].confirm, Agent._read_answer = real_run, old_read
A = approval.Approval.of("run_shell", {"command": "ls"}, "Run ls?", (1, "voice"))
check("no yes yet: nothing is covered", A.covers("run_shell", {"command": "ls"}, (1, "voice")) != "")
def fresh(): return approval.Approval.of("run_shell", {"command": "ls"}, "Run ls?", (1, "voice")).given()
B = fresh(); check("covers the very action, once", B.covers("run_shell", {"command": "ls"}, (1, "voice")) == "" and B.covers("run_shell", {"command": "ls"}, (1, "voice")) != "")
for name, args in (("other words", ("run_shell", {"command": "ls -a"}, (1, "voice"))), ("another action", ("there_run", {"command": "ls"}, (1, "voice"))), ("a later request", ("run_shell", {"command": "ls"}, (2, "voice"))), ("a yes given on the phone", ("run_shell", {"command": "ls"}, (1, "phone")))):
    check(f"doesn't cover {name}", fresh().covers(*args) != "")
B = fresh(); B.said_at -= approval.GOOD_FOR + 1; check("nor anything a minute later", "too old" in B.covers("run_shell", {"command": "ls"}, (1, "voice")))
B = fresh().amended("run_shell", {"command": "ls -a"}); check("a change the answer itself made is covered", B.covers("run_shell", {"command": "ls -a"}, (1, "voice")) == "")
for name, args, want in (("message_chat", {"send": True}, True), ("message_chat", {"send": False}, False), ("press_keys", {"keys": "cmd+c"}, False), ("press_keys", {"keys": "cmd+return"}, True), ("click", {"label": "Pay now"}, True), ("click", {"label": "Next"}, False),
                         ("delete_rule", {}, True), ("delete_typed_text", {}, False), ("quit_app", {"name": "Notes"}, False), ("open_app", {"name": "Notes"}, False), ("set_volume", {"level": 3}, False)):
    check(f"can't be taken back: {name} {args} -> {want}", approval.serious(name, args) is want)
if __name__ == "__main__":
    bad = [x for x in af.results if not x[1]]
    for name, ok, got in af.results if "-v" in sys.argv else bad: print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{got[:300]}]"))
    print(f"{len(af.results) - len(bad)} of {len(af.results)} hold\n" + ("ALL PASSED" if not bad else f"{len(bad)} FAILED")); sys.exit(bool(bad))
