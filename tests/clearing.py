"""Clearing a text box, and taking out only what Jarvis typed, in a pretend box. python tests/clearing.py
From the live use of 26 December 2026: after three typings that couldn't be confirmed, "remove everything in there" was refused.
Emptying the box and looking at it afterwards is the Chrome form round's work (tmp/r7): without that merged, 9 of these fail."""

import io
import sys
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1])); sys.path.insert(0, str(Path(__file__).resolve().parent))
with redirect_stdout(io.StringIO()):
    from audit_failures import Mac
    from jarvis import agent as ag, landing, shortcuts
    from jarvis.brain.base import ToolCall
    from jarvis.tools import TOOLS, apps, ui_control

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print("FAIL", name, " ", got)


class Box(Mac):
    """Several boxes in one app, select all, a page that shows old text, a box that keeps its text."""

    def __init__(self, value="", role="AXTextArea", secure=False, stuck=False, slow=0, sure=False, **how):
        super().__init__(value=value, front=how.pop("front", "Google Chrome"), **how)
        self.role, self.secure, self.stuck, self.slow, self.sure, self.all, self.reads, self.cleared, self.others = role, secure, stuck, slow, sure, False, 0, False, {}

    def go(self, box):
        self.others[self.box] = self.value; self.box = box; self.value = self.others.get(box, "")

    def script(self, script, *argv, timeout=15):
        if 'keystroke "a" using command down' in script:
            self.all = True
            if "key code 51" not in script:
                return ""
        if self.all and "key code 51" in script:
            self.all, self.cleared = False, True
            if not self.stuck: self.old, self.value = self.value, ""
            return ""
        return super().script(script, *argv, timeout=timeout)

    def shown(self):
        if self.cleared and self.slow > 0: self.slow -= 1; return self.old
        return self.value

    def install(self):
        super().install()
        landing._reliable = lambda e: self.sure
        landing._read = lambda e: (self.shown(), len(self.shown()), 0) if self.readable else (None, None, 0)
        ui_control.is_secure = lambda e: self.secure
        ui_control._get = lambda e, a: {"AXRole": self.role, "AXValue": self.shown() if self.readable else None}.get(a)
        return self


def run(f, *a, **k):
    with redirect_stdout(io.StringIO()):
        try: r = f(*a, **k)
        except Exception as e: return "error", str(e)
    return (getattr(r, "status", "returned"), getattr(r, "text", r))


clear = lambda: run(apps.delete_typed_text, whole_box=True)
own = lambda: run(apps.delete_typed_text)

# ---- the live failure: typed again and again, never confirmed, the box holds something else than the three together
mac = Box().install(); mac.takes = lambda t: "" if len(mac.typed) < 3 else t
for _ in range(3): run(apps.type_text, "alpha beta")
got = clear(); check("three typings that couldn't be confirmed, then all of it: empty", mac.value == "" and mac.cleared and got[0] == "verified", (got, mac.value))
check("and nothing of Jarvis's is remembered there", apps._typed["text"] == "", apps._typed["text"])
mac = Box(value="mine. ").install(); run(apps.type_text, "alpha"); got = clear(); check("the user's words and Jarvis's: all of it when all is asked", mac.value == "" and got[0] == "verified", (got, mac.value))
mac = Box(value="mine").install(); got = clear(); check("nothing typed by Jarvis: cleared as before", mac.value == "" and got[0] == "verified", (got, mac.value))
mac = Box().install(); run(apps.type_text, "alpha"); clear(); mac.value = "mine "; run(apps.type_text, "beta"); own(); check("after clearing, only what was typed since is Jarvis's", mac.value == "mine ", mac.value)

# ---- the guards, also when Jarvis typed there
for name, how in (("a password box", dict(value="secret", secure=True)), ("a box that can't be read", dict(value="mine", readable=False)), ("a whole document", dict(value="x" * 501))):
    mac = Box(**how).install(); apps._typed.update(app="Google Chrome", text="alpha", place=landing.here()); before = mac.value
    got = clear(); check(f"{name}: left alone", mac.value == before and not mac.cleared and not mac.all and got[0] == "error", got)
mac = Box(value="mine").install(); apps._typed.update(app="Google Chrome", text="alpha"); ui_control.focused_element = lambda app="": None; landing._focused = lambda: None
got = clear(); check("no box: nothing pressed", not mac.cleared and got[0] == "error" and "no text box" in got[1], got)

# ---- the box is looked at afterwards
mac = Box(value="mine", stuck=True, sure=True).install(); got = clear(); check("still full in a box that tells the truth: a failure, said", got[0] == "error" and mac.value == "mine", got)
mac = Box(value="mine", stuck=True).install(); got = clear(); check("still full in a page that may show old text: said, not claimed", got[0] == "unverified", got)
mac = Box(value="mine", slow=3).install(); landing.WAIT = 1.0; got = clear(); check("empty a moment later: seen", got[0] == "verified", got)
mac = Box(value="mine").install(); real = mac.script
def blind(*a, **k): out = real(*a, **k); mac.readable = not mac.cleared; return out
apps.osascript = blind; got = clear(); check("can't be read afterwards: said", got[0] == "unverified", got)

# ---- without whole_box: only Jarvis's own words
mac = Box(value="mine ").install(); run(apps.type_text, "alpha"); got = own(); check("only what Jarvis typed", mac.value == "mine " and got[0] != "error", (got, mac.value))
mac = Box(value="mine ").install(); run(apps.type_text, "alpha"); mac.value += " more"; got = own(); check("the user wrote on: nothing deleted, and how to clear it is said", mac.value == "mine alpha more" and got[0] == "error" and "clear the box" in got[1], (got, mac.value))
mac = Box(value="mine").install(); got = own(); check("nothing of Jarvis's: nothing deleted", mac.value == "mine" and got[0] == "error", got)
mac = Box().install(); run(apps.type_text, "alpha"); mac.go("box 2"); run(apps.type_text, "beta"); got = own(); check("typed in two boxes of one app: this one's words go", mac.value == "" and mac.others["box 1"] == "alpha", (got, mac.value))
mac = Box().install(); run(apps.type_text, "alpha"); mac.go("box 2"); mac.value = "my own alpha"; got = own(); check("the same words by the user in another box stay", mac.value == "my own alpha" and got[0] == "error", (got, mac.value))
mac = Box().install(); run(apps.type_text, "alpha "); run(apps.type_text, "beta"); own(); check("two typings in one box: both go", mac.value == "", mac.value)

# ---- the ways to it that don't come from the model's own arguments
def asked(text):
    with redirect_stdout(io.StringIO()): call = shortcuts.match(text)
    return call and call.name == "delete_typed_text" and bool(call.arguments.get("whole_box"))
mac = Box(value="mine ").install(); run(apps.type_text, "alpha")
for text, want in (("Clear the box.", True), ("Empty the text box.", True), ("Delete the whole thing.", True), ("Clear the text.", True), ("Delete what you typed.", False), ("Delete the text.", False), ("Remove the words.", False)):
    check(f"{text} after Jarvis typed here: {'everything' if want else 'its own words'}", asked(text) is want, asked(text))
mac.go("box 3"); mac.value = "mine"; check("Delete the text. in a box Jarvis didn't type in: the box, as before", asked("Delete the text.") is True)

ag.accessibility_granted = lambda *x: True
class Yes:
    last_answer = ""
    def ask(self, q, **k): return True
def through_agent(request, name="clear_chat_message", **args):
    a = ag.Agent(None, Yes(), 6, None, "", None); a.request = request
    return run(a._run_tool, ToolCall(name, args))
for request, left in (("get rid of the stuff that you typed in there", "mine "), ("get everything in this box out of here", "")):
    mac = Box(value="mine ").install(); run(apps.type_text, "alpha"); got = through_agent(request)
    check(f"the model takes WhatsApp's tool for {request!r}: {left!r} is left", mac.value == left, (got, mac.value))

# "Delete that." right after typing: the model asked for the whole box (27 December, in the known requests)
for request, left in (("Delete that.", "mine "), ("No, take that out again.", "mine "), ("Remove everything in there.", ""), ("Empty it.", ""), ("Wipe that field.", "")):
    mac = Box(value="mine ").install(); run(apps.type_text, "alpha"); got = through_agent(request, "delete_typed_text", whole_box=True)
    check(f"the model wants the whole box for {request!r}: {left!r} is left", mac.value == left, (got, mac.value))

print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
