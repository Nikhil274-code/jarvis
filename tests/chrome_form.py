"""The phone number box of 26 December 2026, 22:32: a form in Chrome that Jarvis couldn't see into. A pretend Chrome that opens its pages
only to the switch the real one knows, and only a moment after it was asked.

    .venv/bin/python tests/chrome_form.py
"""
import io
import re
import sys
import tempfile
import time
import types
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import AppKit  # noqa: E402
from jarvis import agent as agent_module, landing  # noqa: E402
from jarvis.agent import Agent  # noqa: E402
from jarvis.brain.base import ToolCall  # noqa: E402
from jarvis.tools import apps, profile, registry, ui_control, windows  # noqa: E402

results = []
NUMBER = "9876501234"


def check(name, ok, got=""):
    results.append(bool(ok))
    if not ok:
        print(f"WRONG {name}: {got}")


class El:
    def __init__(self, role, children=(), **attributes):
        self.a = {"AXRole": role, "AXChildren": list(children), **attributes}
        for c in children:
            c.a["AXParent"] = self


class Chrome:
    """delay: seconds from the switch to the page. takes: what becomes of typed text. stale: the box goes on reporting old text."""

    def __init__(self, *boxes, cursor=None, delay=0.0, name="Google Chrome", takes=lambda t: t, stale=False):
        self.boxes, self.cursor, self.delay, self.name, self.takes, self.stale = boxes, cursor, delay, name, takes, stale
        self.asked, self.at, self.typed, self.chosen, self.keys = [], None, [], False, []
        self.page = El("AXWebArea", boxes)
        self.bar = El("AXTextField", AXDescription="Address and search bar", AXValue="unstop.com")
        self.window = El("AXWindow", [self.bar, El("AXGroup", [self.page])])
        self.app = El("AXApplication", AXFocusedWindow=self.window)
        ui_control._asked_at.clear()
        landing.WAIT = 0.05
        apps._typed.update(app="", text="", place=None)
        profile._filled_boxes.clear(); profile._pending_email.clear()
        running = types.SimpleNamespace(localizedName=lambda: self.name, processIdentifier=lambda: 743)
        AppKit.NSRunningApplication = types.SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: running)
        AppKit.NSWorkspace = types.SimpleNamespace(sharedWorkspace=lambda: types.SimpleNamespace(frontmostApplication=lambda: running, runningApplications=lambda: [running]))
        ui_control._AS = None
        ui_control._ax = lambda: self
        for m in (apps, registry, windows):
            m.osascript = self.script
        apps.to_front = lambda app: app
        apps._front_app_name = lambda: self.name

    # -- what Accessibility answers --
    kAXValueCFRangeType = 4
    def open(self): return self.at is not None and time.monotonic() - self.at >= self.delay
    def AXUIElementCreateApplication(self, pid): return self.app
    def AXUIElementCreateSystemWide(self): return "anywhere"
    def AXUIElementSetMessagingTimeout(self, *a): return 0
    def AXUIElementGetPid(self, element, _): return 0, 743
    def AXUIElementCopyAttributeNames(self, element, _): return 0, (["ChromeAXNodeId"] if element in self.boxes else [])
    def AXUIElementIsAttributeSettable(self, *a): return 0, True
    def AXValueGetValue(self, value, kind, _): return (True, value) if value else (False, None)

    def AXUIElementSetAttributeValue(self, element, attribute, value):
        self.asked.append(attribute)
        if element is self.app:
            if attribute != "AXEnhancedUserInterface":
                return -25205
            self.at = self.at or time.monotonic()
            return -25208  # what the real one answered on 27 December 2026
        elif attribute == "AXFocused":
            self.cursor = element
        return 0

    def AXUIElementCopyAttributeValue(self, element, attribute, _):
        if element is None:
            return -1, None
        if attribute == "AXFocusedApplication":
            return 0, self.app
        if attribute == "AXFocusedUIElement":
            element = self.cursor
            return (0, element if element is self.bar or self.open() else self.window) if element else (-1, None)
        if element is self.page and attribute == "AXChildren" and not self.open():
            return 0, []
        value = element.a.get(attribute)
        return (0, value) if value is not None else (-1, None)

    # -- the keyboard --
    def script(self, script, *argv, timeout=15):
        if "name of first application process" in script or "name of every process" in script:
            return self.name
        box = self.cursor
        if 'keystroke "a"' in script:
            self.chosen = True
        elif "key code 51" in script:
            n = int(m[1]) if (m := re.search(r"repeat (\d+)", script)) else 1
            if not self.stale:
                box.a["AXValue"] = "" if self.chosen else box.a["AXValue"][:-n]
            self.chosen = False
        elif "keystroke (item 1 of argv)" in script:
            self.typed.append(argv[0])
            if not self.stale:
                box.a["AXValue"] += self.takes(argv[0])
        return ""


def field(label, value="", **more):
    return El("AXTextField", AXTitle=label, AXValue=value, **more)


def run(fn, *a, **k):
    with redirect_stdout(io.StringIO()) as log:
        try:
            out = fn(*a, **k)
        except Exception as e:
            out = e
    run.log = log.getvalue()
    return out


folder = Path(tempfile.mkdtemp())
profile.PROFILE_FILE = folder / "profile.json"
profile.PROFILE_FILE.write_text('{"phone": "%s", "email": "a@example.com", "github": ""}' % NUMBER)
agent_module.log_action = lambda *a, **k: None

# ---- seeing into Chrome
mac = Chrome(field("Mobile Number *"), delay=0.5)
name, found = run(ui_control.text_fields)
check("a page that takes half a second to appear is waited for", "Mobile Number *" in [n for n, _ in found], found)
check("Chrome is asked with the switch it knows, once", mac.asked == ["AXEnhancedUserInterface"], mac.asked)
run(ui_control.text_fields)
check("not asked again", len(mac.asked) == 1, mac.asked)
mac = Chrome(delay=0)
ui_control._asked_at[743] = time.monotonic() - 60
t = time.monotonic(); run(ui_control.text_fields)
check("a page without boxes costs no wait later on", time.monotonic() - t < 0.15)
mac = Chrome(name="Slack"); run(ui_control.text_fields)
check("Slack and the like are still asked their own way", mac.asked == ["AXManualAccessibility"] * 1, mac.asked)
mac = Chrome(name="Notes"); run(ui_control.text_fields)
check("other apps aren't asked at all", mac.asked == [], mac.asked)

box = field("Mobile Number *"); mac = Chrome(box, cursor=box, delay=0.4)
out = run(apps.type_text, "hello")
check("text typed in a Chrome page is seen to land", getattr(out, "status", "") == "verified", (out, run.log))

# ---- the form
box = field("Mobile Number *"); mac = Chrome(field("Team name"), box, delay=0.4)
out = run(profile.fill_my_details)
check("fill my details finds the box", box.a["AXValue"] == NUMBER and "phone number" in str(out), out)

box = field("Mobile Number *"); other = field("Team name"); mac = Chrome(other, box, cursor=other, delay=0.2)
out = run(profile.type_saved_detail, "phone")
check("the saved number goes in its own box, not where the cursor was", box.a["AXValue"] == NUMBER and other.a["AXValue"] == "" and out.status == "verified", out)
check("the number is in no result and no log", NUMBER not in str(out) + run.log, run.log)
out = run(profile.type_saved_detail, "phone")
check("asked again: not typed twice", box.a["AXValue"] == NUMBER, box.a["AXValue"])
box = field("Mobile Number *", "[Your Phone Number]"); mac = Chrome(box)
out = run(profile.type_saved_detail, "phone")
check("a box with something else in it is left alone and said", isinstance(out, LookupError) and not mac.typed, out)
a, b = field("Phone"), field("Alternate phone"); mac = Chrome(a, b)
check("two phone boxes: asks which", isinstance(run(profile.type_saved_detail, "phone"), LookupError) and not mac.typed)
mac = Chrome(a, b, cursor=b); run(profile.type_saved_detail, "phone")
check("two phone boxes: the one with the cursor", b.a["AXValue"] == NUMBER and a.a["AXValue"] == "")
plain = El("AXTextField", AXValue=""); mac = Chrome(plain, cursor=plain); run(profile.type_saved_detail, "phone")
check("a box without a name: where the cursor is", plain.a["AXValue"] == NUMBER)
mac = Chrome(field("Team name")); mac.cursor = mac.page
check("no such box, cursor in none: types nothing", isinstance(run(profile.type_saved_detail, "phone"), LookupError) and not mac.typed)
mac = Chrome(field("Team name")); mac.cursor = mac.bar
check("cursor in the address bar: types nothing", isinstance(run(profile.type_saved_detail, "phone"), LookupError) and not mac.typed, mac.typed)
mac = Chrome(name="Claude"); mac.cursor = None
out = run(profile.type_saved_detail, "phone")
check("no box to be seen at all: a private detail is never typed blind", isinstance(out, LookupError) and not mac.typed, (out, mac.typed))
box = field("Mobile Number *"); mac = Chrome(box, cursor=box); fronts = ["Google Chrome"]
apps._front_app_name = lambda: fronts.pop() if fronts else "Claude"
out = run(profile.type_saved_detail, "phone")
check("another app comes to the front meanwhile: nothing typed", isinstance(out, LookupError) and not mac.typed, (out, mac.typed))
team = field("Team name"); mac = Chrome(team, cursor=team)
out = run(profile.type_saved_detail, "phone")
check("the cursor in a box for something else: nothing typed there", isinstance(out, LookupError) and "Team name" in str(out) and not mac.typed, (out, mac.typed))
box, team = field("Mobile Number *"), field("Team name"); mac = Chrome(team, box, cursor=team)
stale = types.SimpleNamespace(localizedName=lambda: "Claude", processIdentifier=lambda: 1)
AppKit.NSWorkspace = types.SimpleNamespace(sharedWorkspace=lambda: types.SimpleNamespace(frontmostApplication=lambda: stale, runningApplications=lambda: [stale]))
run(profile.type_saved_detail, "phone")
check("macOS still names the app before: Chrome's boxes are read all the same", box.a["AXValue"] == NUMBER and team.a["AXValue"] == "", (box.a["AXValue"], team.a["AXValue"]))
secret = El("AXTextField", AXSubrole="AXSecureTextField", AXValue=""); mac = Chrome(secret, cursor=secret)
check("a password box: types nothing", isinstance(run(profile.type_saved_detail, "phone"), PermissionError) and not mac.typed)
mac = Chrome(field("GitHub")); out = run(profile.type_saved_detail, "github")
check("a detail that isn't saved: said, nothing typed", isinstance(out, LookupError) and "isn't in your profile" in str(out) and not mac.typed, out)

# ---- words standing in for a detail
for text, want in (("[Your Phone Number]", "phone"), ("<phone number>", "phone"), ("my phone number", "phone"), ("[your email here]", "email"), ("[Insert your email]", "email"),
                   ("the user's phone number", "phone"), ("my phone number is on the card", None), ("hello", None), (NUMBER, None), ("(name)", None),
                   ("my number one fan", None), ("[x]", None), ("", None)):
    check(f"stand-in {text!r}", profile.stand_in(text) == want, profile.stand_in(text))


class Yes:
    last_answer = "yes"
    def ask(self, q): return True


def jarvis(request):
    a = Agent(None, Yes(), 6, None, "", None)
    a.request = request
    return a


agent_module._whatsapp_chat_in_front = lambda: False
agent_module.accessibility_granted = lambda: True
box = field("Mobile Number *"); mac = Chrome(box, cursor=box)
out = run(jarvis("There's literally just type a text my phone number.")._run_tool, ToolCall("type_in_app", {"app": "Google Chrome", "text": "[Your Phone Number]"}))
check("the model's stand-in becomes the saved number", mac.typed == [NUMBER], (mac.typed, out, run.log))
check("and the log holds no number", NUMBER not in run.log, run.log)

needs = agent_module._needs_tool
said = "There's literally just type a text my phone number."
check("asked back for a saved detail: not taken as an answer", needs("What should I type?", ["typing"], said))
check("asked what to type when nothing is given: still fine", not needs("What should I type?", ["typing"], "Type something for me in this box."))
check("a detail that isn't saved may be asked for", not needs("What should I type?", ["typing"], "Just put a text my github."))

from jarvis import shortcuts
box = field("Mobile Number *"); mac = Chrome(box, cursor=box); run(profile.type_saved_detail, "phone")
for said, want in (("Clear the box.", "delete_typed_text"), ("Clear the phone box.", "clear_detail"), ("Remove the email.", "clear_detail")):
    call = shortcuts._form_edit(said)
    check(f"after a fill, {said!r}", (call.name if call else "delete_typed_text") == want, call)
call = run(shortcuts.match, "Clear the box.") if hasattr(shortcuts, "match") else None
if call is not None:
    check("clear the box empties the whole box", getattr(call, "name", "") == "delete_typed_text" and call.arguments.get("whole_box"), call)

# ---- never quiet about what couldn't be seen
box = field("Mobile Number *"); mac = Chrome(box, cursor=box, stale=True)
j = jarvis("Put that in Chrome.")
outs = [run(j._run_tool, ToolCall("type_text", {"text": NUMBER})) for _ in range(3)]
check("typed and not seen: said every time", all("couldn't confirm" in str(o.spoken) and not j._silent(o) for o in outs), [(o.spoken, j._silent(o)) for o in outs])
box = field("Mobile Number *"); mac = Chrome(box, cursor=box); j = jarvis("Put that in Chrome.")
outs = [run(j._run_tool, ToolCall("type_text", {"text": "abc"})) for _ in range(3)]
for o in outs: o.tool = "type_text"
check("typed and seen: still quiet", all(j._silent(o) for o in outs), [(o.status, o.spoken) for o in outs])

# ---- clear the box
box = field("Mobile Number *", "[Your Phone Number]98765"); mac = Chrome(box, cursor=box); apps._typed.update(app=mac.name, text="something else")
out = run(apps.delete_typed_text, whole_box=True)
check("clear the box: all of it, also after Jarvis typed", box.a["AXValue"] == "" and out.status == "verified", (box.a["AXValue"], out))
check("and what was typed is forgotten", apps._typed["text"] == "")
box = field("Notes", "my own words hello"); mac = Chrome(box, cursor=box); apps._typed.update(app=mac.name, text="not there")
out = run(apps.delete_typed_text)
check("delete what you typed: the user's words stay", box.a["AXValue"] == "my own words hello" and isinstance(out, LookupError), out)
box = El("AXTextArea", AXValue="x" * 900); mac = Chrome(box, cursor=box); apps._typed.update(app=mac.name, text="x")
check("a whole document is not wiped", isinstance(run(apps.delete_typed_text, whole_box=True), PermissionError) and len(box.a["AXValue"]) == 900)
box = field("Mobile", "123"); mac = Chrome(box, cursor=box, stale=True)
out = run(apps.delete_typed_text, whole_box=True)
check("a box that may show old text: not called cleared", getattr(out, "status", "") == "unverified", out)

box = field("Notes", "mine hello"); mac = Chrome(box, cursor=box); apps._typed.update(app=mac.name, text="hello")
box.a["AXSelectedTextRange"] = (10, 0)
out = run(apps.delete_typed_text)
check("delete what you typed: only that, and seen to be gone", box.a["AXValue"] == "mine " and getattr(out, "status", "") == "verified", (box.a["AXValue"], out))

# ---- where the tool may be used
check("one tool for the form and for one detail", "type_saved_detail" not in registry.TOOLS and "detail" in registry.TOOLS["fill_my_details"].parameters)
box = field("Mobile Number *"); mac = Chrome(box, field("Email")); out = run(jarvis("Fill my number in this.")._run_tool, ToolCall("fill_my_details", {"detail": "phone"}))
check("one detail asked for: only that one is filled", mac.typed == [NUMBER], (mac.typed, out))
box = field("Mobile Number *"); mac = Chrome(box, cursor=box); j = jarvis("fill my number"); j.from_phone = True
for call in (ToolCall("fill_my_details", {"detail": "phone"}), ToolCall("type_text", {"text": "[Your Phone Number]"})):
    run(j._run_tool, call)
check("one detail is not typed from the phone, like all typing", not mac.typed, mac.typed)
note = agent_module._form_note()
check("the model is told which details are saved, not what they are", "phone number" in note and "GitHub" not in note and NUMBER not in note and "@" not in note, note)

print(f"{sum(results)} of {len(results)} right")
sys.exit(sum(results) != len(results))
