"""Dictation: "start dictation" (or just "type ...") types everything you say into the text box in front,
sentence by sentence, until you say you're done: "send it" sends (Return), "that's all" / "it's done" / "stop
typing" / "stop dictation" just stops, also as the last sentence of a longer piece. For messages, emails and documents.

While dictating: "new line", "new paragraph", "scratch that" (takes out the last thing typed). A minute
of silence ends it. Jarvis stays quiet while you talk, so it doesn't hear itself. What you dictate is not
written to the log, the day log or the action log.
"""

import re
import threading

from jarvis import landing
from jarvis.tools.apps import LEFT, press_keys, type_text
from jarvis.tools.registry import osascript, tool

IDLE_SECONDS = 60
PROMPT_CHARS = 200  # the end of what's been typed, as Whisper's hint: it keeps names and style consistent
_requested = threading.Event()
active = threading.Event()  # set while a session runs: nothing unasked is said over it (jarvis/attention.py)

_FILLER = r"(?:(?:okay|ok|alright|all right|so|yeah|yes|right|um|uh|and|now|well|please),? )*"
_LEAD = r"^(?:(?:hey )?jarvis,? )?" + _FILLER
STOP_RE = re.compile(_LEAD + r"(?:(?:stop|end|finish|exit|quit|cancel|pause) (?:the )?dictati(?:on|ng)|dictation (?:over|off|done|finished))(?: now| please)?$"
                     r"|^(?:i'm |i am )?done dictating$", re.I)
NEWLINE_RE = re.compile(_LEAD + r"new line$", re.I)
PARAGRAPH_RE = re.compile(_LEAD + r"new paragraph$", re.I)
# "...and that's it, stop dictation, now open Chrome": said inside a longer sentence, it still stops. The
# words before it are typed; the words after it were never meant for the text box.
STOP_INSIDE_RE = re.compile(r"[\s,.]*\b(?:(?:hey )?jarvis,? )?(?:stop|end|finish|exit|quit|cancel) (?:the )?dictation\b.*$",
                            re.I | re.S)
# Typing mode ends when you say you're done. Said on its own (the whole pause-to-pause piece), these are commands;
# inside a longer sentence ("...and that's all I wanted to say") they're part of the message and get typed.
# Starting with "Jarvis" makes them commands anywhere (the user, 2026-12-12).
# "It's done" and "stop writing" were typed instead of ending it (the user, 2026-12-16).
_DONE_WORDS = (r"(?:that'?s all|that'?s it|that is all|that is it|that'?s about it|that'?ll be all|that'?ll do|"
               r"that'?s everything|that'?s the message|i'?m done|i am done|i'?m finished|i am finished|we'?re done|"
               r"it'?s done|it is done|all done|done|finished|over|stop|"
               r"(?:stop|done|finished|finish) (?:typing|writing)|end (?:the )?message|you can stop(?: (?:typing|writing))?"
               r"|close (?:it|typing|writing))")
_DONE_TAIL = r"(?: for now)?(?:,? (?:now|please|jarvis|thanks|thank you))*"
_SEND_WORDS = r"(?:(?:okay,? |ok,? |now,? |and )?send(?: it| the message| that| this| now| message)?(?: now| please)?)"
DONE_RE = re.compile(_LEAD + _DONE_WORDS + _DONE_TAIL + r"$", re.I)
# "See you at five. That's all.": said as its own last sentence (after . ! or ?), it ends typing; the sentence
# before it is typed. Inside a sentence ("...and that's all I wanted to say", "Tell him I'm done") it's typed.
DONE_LAST_RE = re.compile(r"(?<=[.!?])\s+" + _FILLER + _DONE_WORDS + _DONE_TAIL + r"[\s.!?]*$", re.I)
SEND_RE = re.compile(_LEAD + _SEND_WORDS + r"(?: jarvis)?$", re.I)
# "Jarvis, send it" / "Jarvis, that's all" inside a piece: what's before it is typed, then the command.
JARVIS_CMD_INSIDE_RE = re.compile(r"[\s,]*\b(?:hey )?jarvis,?\s+(?P<cmd>" + _SEND_WORDS + "|" + _DONE_WORDS + r")\b[\s\S]*$",
                                  re.I)
UNDO_RE = re.compile(_LEAD + r"(?:scratch that|delete that|undo that|remove that)$", re.I)


YES_RE = re.compile(_LEAD + r"(?:yes|yeah|yep|yup|sure|do it|go ahead|send it(?: anyway)?)(?:,? (?:send it|do it|go ahead|send|please|anyway))*$", re.I)
CARRY_ON_RE = re.compile(_LEAD + r"(?:carry on|keep going|continue|type (?:it )?here|go ahead|yes)(?: here| please)*$", re.I)
MOVED = "You've moved to another box, so I've stopped typing. Click back, or say carry on to type here."


def request():
    _requested.set()


def take_request() -> bool:
    if _requested.is_set():
        _requested.clear()
        return True
    return False


@tool("start_dictation", "Long dictation: type everything the user says into the text box in front until they say "
                         "stop dictation. For 'start dictation', 'take dictation', 'I'll dictate an email'.",
      {}, [], action=True, direct=True, needs_accessibility=True,
      confirm=lambda a: "Start dictation? I'll type what you say until you say stop dictation.")
def start_dictation() -> str:
    request()
    return "Dictation on. Go ahead; say stop dictation when you're done."


def _spacing(previous: str, text: str) -> str:
    """A space between sentences, none after a new line or before punctuation."""
    if not previous or previous.endswith(("\n", " ")) or text[:1] in ",.;:!?)":
        return text
    return " " + text


class DictationSession:
    """hear(prompt) -> the next thing said (None after IDLE_SECONDS of silence); say(text) speaks."""

    def __init__(self, hear, say, confirm=None):
        self.hear, self.say = hear, say
        self.confirm = confirm  # VoiceConfirmer.ask: tells Jarvis's own voice from an answer (jarvis/confirm.py)
        self.typed = ""       # everything typed this session: the hint for Whisper
        self.last = ""        # what "scratch that" takes out
        self.unsure = False   # some of it couldn't be read back: asked about before sending
        self.wrong = False    # some of it went in wrong: never sent by Jarvis
        self.place = None     # the box it began in
        self.held: list[str] = []  # said after the cursor moved to another box, not typed yet

    def run(self):
        active.set()
        try:
            self._run()
        finally:
            active.clear()

    def _run(self):
        from jarvis.tools import ui_control
        field = ui_control.focused_element()
        if field is not None and ui_control.is_secure(field):
            self.say("That's a password box. I won't dictate into it.")
            return
        self.place = landing.here()
        print("[dictation] on")
        chunks = 0
        while True:
            heard = self.hear(self.typed[-PROMPT_CHARS:])
            if heard is None:
                self.say("I haven't heard anything for a minute, so I've stopped dictation."
                         + (" The last thing you said isn't typed." if self.held else ""))
                break
            heard = heard.strip().replace("\u2019", "'")  # Whisper's curly apostrophe: "That\u2019s all"
            if not heard:
                continue
            command = heard.rstrip(".!?,").strip()
            if self.held and CARRY_ON_RE.match(command):
                self.place = landing.here()
                self.typed = self.last = ""  # another box: nothing of it is there
                heard, self.held = " ".join(self.held), []
                command = heard.rstrip(".!?,").strip()
            if STOP_RE.match(command):
                self.say("Dictation off.")
                break
            if SEND_RE.match(command):
                self._send()
                break
            if DONE_RE.match(command):
                self.say("Done.")
                break
            if m := DONE_LAST_RE.search(heard):
                self._type_before(heard[:m.start()])
                self.say("Done.")
                break
            if m := JARVIS_CMD_INSIDE_RE.search(heard):
                before = heard[:m.start()].strip()
                if before:
                    try:
                        text = _spacing(self.typed, before)
                        self._put(text)
                        self.typed += text
                        chunks += 1
                    except Exception as e:
                        print(f"[dictation] {type(e).__name__}: {e}")
                if re.match(r"(?:okay,? |ok,? |now,? |and )?send\b", m["cmd"], re.I):
                    self._send()
                else:
                    self.say("Done.")
                break
            if m := STOP_INSIDE_RE.search(heard):
                before = heard[:m.start()].strip()
                if before:
                    try:
                        text = _spacing(self.typed, before)
                        self._put(text)
                        self.typed += text
                        chunks += 1
                    except Exception as e:
                        print(f"[dictation] {type(e).__name__}: {e}")
                self.say("Dictation off.")
                break
            try:
                if NEWLINE_RE.match(command):
                    press_keys("shift+return")  # a plain Return sends in chat apps
                    self.typed += "\n"
                    self.last = ""
                elif PARAGRAPH_RE.match(command):
                    press_keys("shift+return")
                    press_keys("shift+return")
                    self.typed += "\n\n"
                    self.last = ""
                elif UNDO_RE.match(command):
                    self.undo()
                else:
                    if landing.moved(self.place):
                        if not self.held:
                            self.say(MOVED)
                        self.held.append(heard)
                        continue
                    heard, self.held = " ".join(self.held + [heard]), []
                    text = _spacing(self.typed, heard)
                    self._put(text)
                    self.typed += text
                    self.last = text
                    chunks += 1
            except Exception as e:
                print(f"[dictation] {type(e).__name__}: {e}")
                self.say("That didn't type. Click into the text box and keep going, or say stop dictation.")
        print(f"[dictation] off after {chunks} pieces, {len(self.typed)} characters")  # never the text

    def _put(self, text: str):
        """Types it. Where the box can't be read, says so once, then leaves the user to it."""
        if landing.moved(self.place):
            raise RuntimeError("the cursor is in another box")
        result = type_text(text)
        status = result.status
        if status == "partial":
            self.wrong = True
            self.say(result.text)
        elif status != "verified" and not self.unsure:
            self.unsure = True
            self.say("I can't read this box, so keep an eye on it.")

    def _type_before(self, before: str):
        """Types the words said before a closing command in the same breath."""
        before = before.strip()
        if not before:
            return
        try:
            text = _spacing(self.typed, before)
            self._put(text)
            self.typed += text
        except Exception as e:
            print(f"[dictation] {type(e).__name__}: {e}")

    def _send(self):
        """Return sends in WhatsApp, Claude, Slack and most chat boxes."""
        if not self.typed.strip():
            self.say("There's nothing typed to send.")
            return
        if self.held:
            self.say("What's in the box isn't all you said, so I haven't sent it.")
            return

        def ask(question: str) -> bool:
            if self.confirm is not None:  # its own "Send it anyway?" coming back matched YES_RE word for word (C, 22 Dec 2026)
                return self.confirm(question, yes=lambda a: bool(YES_RE.match(a.strip().rstrip(".!?,"))))
            self.say(question)
            return bool(YES_RE.match((self.hear("") or "").strip().rstrip(".!?,")))
        ok, why, expect = landing.clear_to_send(self.typed, self.place, ask)
        if not ok:
            self.say(why)
            return
        try:
            found = landing.press_return(self.typed, press_keys, expect=expect)
            self.say({"left": LEFT, "still": "I pressed Return, but it's still in the box."}.get(found, "Pressed Return. I can't see whether it went."))
        except LookupError as e:
            self.say(str(e))
        except Exception as e:
            print(f"[dictation] send failed: {type(e).__name__}: {e}")
            self.say("Couldn't send it.")

    def undo(self):
        if not self.last:
            self.say("There's nothing to take out.")
            return
        try:
            if landing.moved(self.place):
                raise LookupError(landing.NOT_THERE)
            landing.take_out(self.last, osascript)
        except LookupError as e:
            self.say(str(e))
            return
        self.typed = self.typed[:-len(self.last)]
        self.last = ""
