"""Submitting a form is an action: done once, never tried again by itself, and said to be unsure when the press wasn't confirmed. And "stop typing"
ends keys that press themselves without the model. Everything is pretend: python -m tests.submitting"""
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jarvis.tools  # noqa: E402,F401
from jarvis import agent as ag, confirm, journal, running  # noqa: E402
from jarvis.brain.base import BrainReply, ToolCall  # noqa: E402
from jarvis.tools import repeat, ui_control  # noqa: E402
from jarvis.tools.registry import TOOLS  # noqa: E402

tmp = Path(tempfile.mkdtemp())
journal.DB, confirm.LOG_PATH = tmp / "journal.sqlite3", tmp / "actions.log"
ag.log_action = lambda *a, **k: logged.append(a[0])
ag.accessibility_granted = lambda *x: True
good = bad = 0
pressed, logged, asked = [], [], []


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:200]}]"))


class Confirmer:
    last_answer = ""
    def __init__(self, yes): self.yes = yes
    def ask(self, question, **how):
        asked.append(question)
        return self.yes


class Brain:
    def write_text(self, *a, **k): return "NONE"
    def chat(self, *a, **k): return BrainReply("", [])


def press(error=0, outside=False, yes=False, find=None):
    """What submitting comes to when the press answers with this error."""
    pressed.clear(); logged.clear(); asked.clear()
    ui_control._find = find or (lambda label: ("Page", label, "button"))
    ui_control._ax = lambda: type("AX", (), {"AXUIElementPerformAction": staticmethod(lambda el, what: pressed.append(el) or error)})
    a = ag.Agent(Brain(), Confirmer(yes), 6, None, "", None)
    a.request, a._read_outside = "submit it", outside
    with redirect_stdout(io.StringIO()):
        return a._run_tool(ToolCall("submit_form", {}))


r = press(); check("said by the user: pressed once, no question, logged", len(pressed) == 1 and not asked and not r.failed and logged == ["submit_form"], (pressed, asked, logged, r))
r = press(-25204); check("an unconfirmed press isn't called submitted, and isn't pressed again", len(pressed) == 1 and r.status == "unconfirmed" and "couldn't see" in (r.spoken or r.text) and "Submitted" not in (r.spoken or ""), (pressed, r))


def slow(label):
    pressed.append(label)
    raise TimeoutError("timed out")


r = press(find=slow); check("a page that times out isn't tried again", len(pressed) == 1 and r.failed, (pressed, r))
r = press(outside=True); check("after reading a page: asked first, and a no stops it", asked and not pressed and r.declined, (asked, pressed, r))
r = press(outside=True, yes=True); check("after reading a page: a yes presses once", len(asked) == 1 and len(pressed) == 1, (asked, pressed, r))

going = [True]
repeat.running = lambda: going[0]
for words in ("Stop typing.", "Jarvis, stop typing please.", "stop pressing", "Stop."):
    check(f"ends what presses by itself: {words}", running.stop_said(words), words)
going[0], running._last = False, ("", "", 0.0)
check("with nothing going on it is no stop for keys", not running.stop_said("Stop typing."))
going[0] = True
for words in ("Don't stop typing.", "Why did you stop typing?", "Stop typing when it says done."):
    check(f"no stop: {words}", not running.stop_said(words), words)
print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
