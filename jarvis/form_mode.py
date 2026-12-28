"""Form mode: after one yes, everything you say is typed into the field your cursor is in, until
you say "done". Jarvis reads each entry back as it types it; "no" right after takes it out again.

Commands: next / back (move between fields), "<label> field" or "go to <label>" (jump to a field),
click / check / select <label>, clear, undo, new line (multi-line boxes only), type <words> (types
the words even if they sound like a command), submit, done. Submitting, or clicking anything that
sounds like it (send, pay, sign up...), asks again first.

What you dictate is not written to the log, the day log or the action log.
"""

import re
import threading
import time

from jarvis import landing
from jarvis.tools import ui_control
from jarvis.tools.apps import press_keys, send_text
from jarvis.tools.registry import osascript, tool

IDLE_SECONDS = 30  # silence this long ends form mode
READBACK_CHARS = 60
# Hint words for Whisper while dictating; the usual ones ("Open Calculator...") would leak in.
FORM_PROMPT = "Next. Back. Done. Submit. Clear. Undo. Email field. Name field. John Smith, john@gmail.com."

_requested = threading.Event()

_LEAD = r"^(?:(?:hey )?jarvis,? )?(?:okay,? |ok,? |now,? |and |please )*"
EXIT_RE = re.compile(_LEAD + r"(?:i'm |i am |we're |we are )?(?:done|finished|that's (?:all|it)|stop|exit|"
                     r"quit|finish|leave|cancel)(?: (?:the )?form(?: mode)?)?(?: now| please)?$", re.I)
NEXT_RE = re.compile(_LEAD + r"(?:next|tab|next field|next one|go to the next (?:field|one))(?: please)?$", re.I)
BACK_RE = re.compile(_LEAD + r"(?:back|go back|previous|previous field|last field)(?: please)?$", re.I)
UNDO_RE = re.compile(_LEAD + r"(?:no|nope|undo|undo that|wrong|that's wrong|delete that|scratch that|"
                     r"remove that|not that)(?: please)?$", re.I)
CLEAR_RE = re.compile(_LEAD + r"(?:clear|clear (?:it|this|that|the field|this field)|erase (?:it|this field))"
                      r"(?: please)?$", re.I)
NEWLINE_RE = re.compile(_LEAD + r"(?:new line|next line|new paragraph)$", re.I)
SUBMIT_RE = re.compile(_LEAD + r"(?:submit|send|send it|submit it|submit (?:the|this) form|send (?:the|this) form)"
                       r"(?: please)?$", re.I)
FIELD_RE = re.compile(_LEAD + r"(?:(?:go|move|jump|switch) to (?:the )?(?P<a>.+?)(?: field| box)?"
                      r"|(?:the )?(?P<b>.+?) (?:field|box))$", re.I)
CLICK_RE = re.compile(_LEAD + r"(?:click|press|tap|check|tick|uncheck|untick|select|choose|pick) (?:on )?(?:the )?(?P<t>.+)$",
                      re.I)
TYPE_RE = re.compile(_LEAD + r"(?:type|write|enter) (?P<t>.+)$", re.I)
HELP_RE = re.compile(_LEAD + r"(?:help|what can i say)\??$", re.I)
# Anything that sends or commits something gets its own yes, even inside form mode.
COMMITS_RE = re.compile(r"\b(submit|send|pay|buy|purchase|order|checkout|check out|sign up|register|"
                        r"confirm|delete|remove|apply|book|transfer|post|publish|continue|finish|save)\b", re.I)
SUBMIT_BUTTONS = ["submit", "send", "sign up", "register", "continue", "save", "next", "done"]
EMAIL_RE = re.compile(r"^(?P<user>[\w.+-]+(?: [\w.+-]+)*) at (?P<host>[\w-]+(?: dot [\w-]+)+)$", re.I)

HELP = ("Say what to type, or: next, back, the name of a field, click something, clear, undo, "
        "new line, submit, or done.")


def request():
    _requested.set()


def take_request() -> bool:
    """True once after start_form_mode ran: the caller should now run a FormSession."""
    if _requested.is_set():
        _requested.clear()
        return True
    return False


@tool("start_form_mode", "Help fill in a form: after one yes, type whatever the user dictates into "
                         "the focused field until they say done. For 'let's fill out a form'.",
      action=True, direct=True, needs_accessibility=True,
      confirm=lambda a: "Start form mode? Until you say done, I'll type what you say into the field your "
                        "cursor is in, and ask again before anything is submitted.")
def start_form_mode() -> str:
    request()
    return "Form mode on. Click into the first field, then tell me what to type. Say done when you're finished."


def _value(element) -> str:
    value = ui_control._get(element, "AXValue") if element is not None else None
    return value if isinstance(value, str) else ""


def _wait_for(check, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


def dictation(text: str) -> str:
    """Whisper's punctuation and spelling-out undone: "John Smith." -> "John Smith",
    "john dot smith at gmail dot com" -> "john.smith@gmail.com"."""
    text = text.strip()
    if text.endswith(".") and not text.endswith(".."):
        text = text[:-1]
    m = EMAIL_RE.match(text.replace(",", ""))
    if m:
        user = m["user"].replace(" dot ", ".").replace(" ", "")
        return f"{user}@{m['host'].replace(' dot ', '.')}".lower()
    if "@" in text and " " not in text.strip():
        return text.lower()
    return text


class FormSession:
    """hear() -> the next thing said (None after IDLE_SECONDS of silence); say(text) speaks without
    waiting; confirm(question) -> bool asks and waits for the answer."""

    def __init__(self, hear, say, confirm):
        self.hear, self.say, self.confirm = hear, say, confirm
        self.last_typed = ""  # what "undo" takes out; cleared by anything else
        self.entries: list[tuple] = []  # (box, what it held after typing): looked at again before submitting
        self.doubt = False  # a box that didn't show what was said: named in the question before submitting

    def run(self):
        print("[form] form mode on")
        while True:
            heard = self.hear()
            if heard is None:
                self.say("I haven't heard anything for a while, so I've left form mode.")
                break
            heard = heard.strip()
            if not heard:
                continue
            command = heard.rstrip(".!?").strip()
            if EXIT_RE.match(command):
                self.say("Done. I've left form mode.")
                break
            try:
                self.handle(command, heard)
            except LookupError as e:  # the field or button isn't there: say what is
                self.say(str(e))
            except Exception as e:
                print(f"[form] {type(e).__name__}: {e}")
                self.say("That didn't work. Try again, or say done.")
        print("[form] form mode off")

    def handle(self, command: str, heard: str):
        if HELP_RE.match(command):
            self.say(HELP)
        elif NEXT_RE.match(command):
            self._keys("tab")
        elif BACK_RE.match(command):
            self._keys("shift+tab")
        elif UNDO_RE.match(command):
            self.undo()
        elif CLEAR_RE.match(command):
            self._keys("cmd+a")
            self._keys("delete")
            self.entries = [e for e in self.entries if e[0] != ui_control.focused_element()]
            self.say("Cleared.")
        elif NEWLINE_RE.match(command):
            if ui_control._get(ui_control.focused_element(), "AXRole") != "AXTextArea":
                # Return in a one-line field usually submits the form.
                self.say("This box only takes one line.")
            else:
                self._keys("shift+return")  # a plain Return sends in a chat box
        elif SUBMIT_RE.match(command):
            self.submit()
        elif m := TYPE_RE.match(heard.strip()):
            self.type(dictation(m["t"]))
        elif m := CLICK_RE.match(command):
            self.click(m["t"])
        elif (m := FIELD_RE.match(command)) and len((m["a"] or m["b"]).split()) <= 4:
            label, _ = ui_control.focus_field(m["a"] or m["b"])
            self.last_typed = ""
            self.say(f"In {label}.")
        else:
            self.type(dictation(heard))

    def type(self, text: str):
        if not text:
            return
        field = ui_control.focused_element()
        if field is not None and ui_control.is_secure(field):
            self.say("That's a password field. Please type that one yourself.")
            return
        self.say(f"Typing: {text[:READBACK_CHARS]}")
        before = _value(field)
        send_text(text)
        # Keystrokes arrive after type_text returns. Moving on at once sent the end of an email
        # address into the next field, and a message into the password box.
        if not _wait_for(lambda: _value(field).endswith(text), 2 + len(text) * 0.05):
            print("[form] the field didn't show the typed text in time")
        self.last_typed, self.field, self.before = text, field, before
        print(f"[form] typed {len(text)} characters")  # never the text itself
        now = _value(field)
        self.entries = [e for e in self.entries if e[0] != field] + [(field, now)]
        if not landing.same(now[len(before):] if now.startswith(before) else now, text):
            self.doubt = True
            self.say("I couldn't check that box." if not now else "That box doesn't show exactly what you said. Have a look.")

    def undo(self):
        if not self.last_typed:
            self.say("There's nothing of mine to take out here.")
            return
        try:
            landing.take_out(self.last_typed, osascript)
        except LookupError as e:
            self.say(str(e))
            return
        _wait_for(lambda: _value(self.field) == self.before, 2 + len(self.last_typed) * 0.05)
        self.entries = [e for e in self.entries if e[0] != self.field]
        self.last_typed = ""
        self.say("Taken out.")

    def click(self, target: str):
        label = ui_control.find_label(target)
        if COMMITS_RE.search(label) or COMMITS_RE.search(target):
            if not self.confirm(f"Press {label}? That may send the form."):
                self.say("Okay, not pressed.")
                return
        ui_control.press(target)
        self.last_typed = ""
        self.say(f"Pressed {label}.")

    def submit(self):
        changed = any(now and now != _value(box) for box, now in self.entries)
        doubt = "Something in the form changed since you said it. " if changed else "I couldn't check every box. " if self.doubt else ""
        for name in SUBMIT_BUTTONS:
            try:
                label = ui_control.find_label(name)
            except LookupError:
                continue
            if self.confirm(doubt + f"Submit the form by pressing {label}?"):
                ui_control.press(name)
                self.say(f"Pressed {label}.")
            else:
                self.say("Okay, not submitted.")
            return
        if self.confirm(doubt + "I can't see a submit button. Press Return to send the form?"):
            self._keys("return")
            self.say("Pressed Return.")
        else:
            self.say("Okay, not submitted.")

    def _keys(self, keys: str):
        before = ui_control.focused_element() if "tab" in keys else None
        press_keys(keys)
        if before is not None:  # the next field must have the cursor before anything is typed
            _wait_for(lambda: ui_control.focused_element() != before, 1.5)
        self.last_typed = ""
