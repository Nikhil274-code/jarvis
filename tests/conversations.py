"""What Jarvis does and says over several turns, on every way a request can take: shortcut, model, plan, routine, follow-up.
The model plays a script, every tool that acts is a recorder, nothing real is touched and no model is loaded: this shows the code around
the model, not the model. The same talks with the real model: data/tests/talks.jsonl through scripts/replay.py.

    .venv/bin/python tests/conversations.py
"""
import io
import json
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jarvis.tools  # noqa: E402,F401
from jarvis import agent as ag, delivery, journal, objective, planner, settle, tasks, things, verify  # noqa: E402
from jarvis.brain.base import BrainReply, ToolCall as C  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from jarvis.tools import TOOLS, apps, routines, whatsapp  # noqa: E402
from jarvis.tools.registry import ToolResult  # noqa: E402

journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
good = bad = 0


def refuse(*a, **k):
    raise OSError("no real commands in this test")


subprocess.run = subprocess.Popen = refuse
INSTALLED = {"safari": "Safari", "notes": "Notes", "calculator": "Calculator", "textedit": "TextEdit", "texteditor": "TextEdit", "googlechrome": "Google Chrome", "chrome": "Google Chrome",
             "activitymonitor": "Activity Monitor", "music": "Music", "whatsapp": "WhatsApp", "preview": "Preview", "calendar": "Calendar", "messages": "Messages", "finder": "Finder"}


def find_app(name):
    key = "".join(ch for ch in name.lower() if ch.isalnum())
    if key not in INSTALLED:
        raise LookupError(f"I couldn't find an app called {name}. Could you say it again?")
    return INSTALLED[key]


apps._find_app = find_app
apps.installed_app = find_app
whatsapp.whatsapp_in_front = lambda: False
whatsapp.known_names = lambda: ["Kabir", "Mom", "Vivaan"]
whatsapp.likely_name = lambda name, said="": name
ag._whatsapp_note = lambda: ""
ag._screen_note = lambda said="": ("", False)
ag.accessibility_granted = lambda: True
verify.inspect_result = lambda name, args, text: ("verified", None)
SAYS = {"open_app": lambda a: f"Opened {find_app(a['name'])}.", "quit_app": lambda a: f"Closed {find_app(a['name'])}.", "browser_search": lambda a: f"Searching Google for {a['query']}.",
        "open_url": lambda a: f"Opened {a['url']}.", "set_volume": lambda a: "Volume set to 40%.", "arrange_window": lambda a: "Safari on the left.", "media_control": lambda a: "Paused.",
        "open_chat": lambda a: f"Opened your chat with {a['name']}. Tell me what to type.", "message_chat": lambda a: "Sent.", "set_timer": lambda a: "Timer set for 5 minutes.",
        "switch_desktop": lambda a: "Switched to Desktop 2.", "browser_new_tab": lambda a: "Opened a new tab.", "minimize": lambda a: "Done."}
did, broken = [], {}


def record(name):
    def run(**a):
        did.append((name, *[v for k, v in a.items() if not k.startswith("_") and v not in ("", None, False)]))
        if name in broken:
            if isinstance(broken[name], ToolResult):
                return broken[name]
            problem = broken[name](a) if callable(broken[name]) else broken[name]
            if problem:
                raise RuntimeError(problem)
        return SAYS.get(name, lambda a: "Done.")(a)
    return run


for name, tool in TOOLS.items():
    if tool.action or name in SAYS:
        tool.run = record(name)
        tool.prepare = None
        tool.confirm = (lambda n: lambda a: f"{n}?")(name)  # the real questions look at the real windows and desktops


class Confirm:
    def __init__(self, yes): self.asked, self.yes, self.last_answer = [], yes, "Yes." if yes else "No."
    def ask(self, q): self.asked.append(q); return self.yes


class Scripted:
    def __init__(self): self.script, self.chats = [], 0
    def write_text(self, messages, max_tokens=0):
        return "KEEP" if messages[0]["content"] == settle.SYSTEM else "NONE"
    def chat(self, messages, tools=None, images=None, on_text=None, force_tool=False):
        self.chats += 1
        step = self.script.pop(0) if self.script else "Okay."
        if isinstance(step, str):
            if on_text:
                on_text(step)
            return BrainReply(step, [])
        return BrainReply("", step)


def talk(*turns, yes=False, **faults):
    """[(what was said, what was done, questions asked, model calls)] for each (request, script of the model)."""
    things.clear(); tasks.TASKS.__init__(); objective.RECORD.clear(); broken.clear(); broken.update(faults)
    brain, rows = Scripted(), []
    a = ag.Agent(brain, Confirm(yes), 6, None, "", None)
    for said, *script in turns:
        brain.script, brain.chats, out = script, 0, []
        did.clear(); a.confirmer.asked.clear()
        log = io.StringIO()
        with redirect_stdout(log):
            a.handle(said, out.append)
        rows.append((" ".join(out), list(did), list(a.confirmer.asked), brain.chats, log.getvalue()))
    return rows


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {str(got)[:900]}")


def silent(name, row, want):
    check(f"{name}: done, and not a word", row[0] == "" and sorted(row[1]) == sorted(want), row)  # apps open side by side: any order


# ---- silence, on every route ---------------------------------------------------------------------------------------
silent("shortcut", talk(("Open Safari.",))[0], [("open_app", "Safari")])
silent("shortcut, several apps", talk(("Open Safari, Notes and Calculator.",))[0], [("open_app", "Safari"), ("open_app", "Notes"), ("open_app", "Calculator")])
row = talk(("Okay, open Safari then.", [C("open_app", {"name": "Safari"})], "Safari is open."))[0]
silent("the model's tool, with 'then' in the sentence", row, [("open_app", "Safari")])
check("and no second round of the model for it", row[3] <= 1, row[3])
silent("the model, two things, one call each", talk(("Get Safari up and pause the music.", [C("open_app", {"name": "Safari"})], [C("media_control", {"action": "pause"})], "Both are done."))[0],
       [("open_app", "Safari"), ("media_control", "pause")])
silent("the model, one call covers two parts: its closing words carry nothing", talk(("Bring up Safari and look for lamps in it.", [C("browser_search", {"query": "lamps"})], "I've searched for lamps in Safari."))[0], [("browser_search", "lamps")])
for name, args, said in (("set_volume", {"level": 40}, "Make it a bit louder."), ("arrange_window", {"app": "Safari", "position": "left"}, "Safari should sit on the left half."),
                         ("switch_desktop", {"to": "2"}, "Take me over to the second desktop."), ("browser_new_tab", {}, "I need one more tab."), ("open_url", {"url": "https://bbc.com"}, "Take me to bbc.com")):
    r = talk((said, [C(name, args)], "All done!"))[0]
    check(f"model: {name} is silent", r[0] == "" and len(r[1]) == 1, r)
plan = planner.Step
real_plan = ag.Agent._plan
ag.Agent._plan = lambda self, said: None if self._planning else [plan("close it", "Close Preview."), plan("open", "Open Notes.")]
ag.Agent._step_call = lambda self, request: None
silent("a plan of things you can see", talk(("Shut down the preview thing and afterwards give me my notes",))[0], [("quit_app", "Preview"), ("open_app", "Notes")])
r = talk(("Shut down the preview thing and afterwards give me my notes",), open_app="Notes won't start.")[0]
check("a plan that broke tells only what broke", "Notes won't start" in r[0] and "Closed" not in r[0] and "On it" not in r[0], r)
ag.Agent._plan = real_plan
steps_were = routines.steps, routines.find
broken.clear()
routines.steps, routines.find = lambda name, time="": [("open_app", {"name": "Safari"}), ("set_volume", {"level": 40})], lambda name: "focus"
check("a routine of things you can see says so to the policy", delivery.mode("focus mode", "run_routine", routines.run_routine("focus")) == delivery.SILENT)
broken["set_volume"] = "The volume can't be changed on this output."
r = routines.run_routine("focus"); broken.clear()
check("a routine with a step that failed is told", delivery.mode("focus mode", "run_routine", r) == delivery.PARTIAL and "couldn't" in r.spoken, r)
for steps, asks in (([("open_app", {"name": "Safari"}), ("set_volume", {"level": 40})], 0), ([("open_app", {"name": "Safari"}), ("message_chat", {"name": "Mom", "message": "home", "send": True})], 1), ([("clean_downloads", {})], 1)):
    routines.steps = lambda name, time="", steps=steps: steps
    ran = []
    TOOLS["run_routine"].run = lambda **a: ran.append(1) or "Focus is on."
    r = talk(("Put me in focus.", [C("run_routine", {"name": "focus"})]))[0]
    check(f"a routine asks when one of its steps would: {steps[-1][0]}", len(r[2]) == asks and len(ran) == 1 - asks, r)
routines.steps, routines.find = steps_were

silent("small words around an app command", talk(("Okay, open Notes then.",))[0], [("open_app", "Notes")])
r = talk(("Open Notes and tell me once it's open.",))[0]
check("how to report isn't a second thing to do", r[1] == [("open_app", "Notes")] and "Notes" in r[0] and r[3] == 0, r)

# ---- silence never hides anything --------------------------------------------------------------------------------
r = talk(("Open Safari.",), open_app="Safari didn't open.")[0]
check("a failure is told", "didn't open" in r[0], r)
r = talk(("Close Notes, Preview and Calculator.",), quit_app=lambda a: "Preview has an unsaved document." if a["name"] == "Preview" else None)[0]
check("one of three failed: only that one is told, the others are done", r[0].startswith("Preview has an unsaved document") and "Closed" not in r[0] and len(r[1]) == 3, r)
r = talk(("Close Notes, Preview and Calculator.",), quit_app=lambda a: f"{a['name']} has an unsaved document." if a["name"] != "Notes" else None)[0]
check("two of three failed: both are told", "Preview has" in r[0] and "Calculator has" in r[0], r)
SAYS["quit_app"], kept = (lambda a: f"{a['name']} wasn't open."), SAYS["quit_app"]
r = talk(("Close Notes.",))[0]; SAYS["quit_app"] = kept
check("nothing was open to close: said", "wasn't open" in r[0], r)
r = talk(("Open Safari and tell me when it's open.", [C("open_app", {"name": "Safari"})], "Safari is open."))[0]
check("asked to be told: told", "Safari" in r[0], r)
r = talk(("Set a timer for 5 minutes.",), ("Put five minutes on the clock for me", [C("set_timer", {"minutes": 5})]))
check("a timer can't be seen: said", all(x[0] for x in r), r)
r = talk(("Text Mom I'm on my way.",), yes=True)[0]
check("a message that went out is said", "Sent" in r[0], r)
r = talk(("Bring up Safari and look for lamps in it.", [C("open_app", {"name": "Safari"})], "I couldn't search for lamps."))[0]
check("the model says a part didn't work: said", "couldn't" in r[0], r)
r = talk(("Do you know if Safari is any good?", "Yes, it's quick and light."))[0]
check("a question gets its answer", "quick" in r[0], r)
for status, want in (("unconfirmed", delivery.SPOKEN), ("partial", delivery.PARTIAL), ("failed", delivery.FAILED), ("blocked", delivery.FAILED), ("declined", delivery.DECLINED)):
    res = ToolResult("Opened Safari.", status=status, declined=status == "declined", failed=status == "failed")
    check(f"status {status} is never silent", delivery.mode("Open Safari.", "open_app", res) == want)
check("words that weren't seen in the box are told", delivery.mode("type hello", "type_text", ToolResult("Typed it.", status="unverified")) == delivery.SPOKEN)
check("an unknown tool speaks", delivery.mode("do it", "brand_new_tool", ToolResult("Done.", status="verified")) == delivery.SPOKEN)
for n, t in TOOLS.items():
    if ag._must_ask(n) and n in delivery.OBSERVABLE:
        check(f"{n} asks first and yet is silent afterwards: meant?", n in ("join_meeting", "call_chat", "lock_screen", "end_call", "close_distraction"), n)

r = talk(("Safari should sit on the left half.", [C("arrange_window", {"app": "Safari", "position": "left"})], "All done!"), arrange_window="Safari has no open window.")[0]
check("a failed action is never closed with 'done'", "no open window" in r[0] and "done" not in r[0].lower(), r)
confirm_was = TOOLS["arrange_window"].confirm
TOOLS["arrange_window"].confirm = lambda a: (_ for _ in ()).throw(RuntimeError("Safari has no open window."))
r = talk(("Safari should sit on the left half.", [C("arrange_window", {"app": "Safari", "position": "left"})], "All done!"))[0]
check("nor one that failed before it was asked about", "no open window" in r[0] and "done" not in r[0].lower(), r)
TOOLS["arrange_window"].confirm = confirm_was

from jarvis import objective as ob  # noqa: E402
ob.RECORD.clear()
r = talk(("Open Notes.",), ("Open Notes.",), open_app="Notes is still starting.")
check("said once more in the same words, it is tried once more", [len(x[1]) for x in r] == [1, 1], r)
ob.RECORD.clear()

# ---- faults the real model showed on 22 Dec 2026 (tmp/results/talks-stage3) ------------------------------------------
from jarvis.tools.calc import lost  # noqa: E402
r = talk(("Stop.", [C("sleep_display", {})], "Nothing is running."))[0]
check("a bare stop never does something else instead", r[1] == [], r)
r = talk(("Stop.", [C("media_control", {"action": "pause"})]))[0]
check("but it may pause what plays", r[1] == [("media_control", "pause")], r)
r = talk(("Stop.", [C("media_control", {"action": "play"})], "Nothing is running."))[0]
check("and doesn't start it", r[1] == [], r)
r = talk(("Put the display to sleep.", [C("sleep_display", {})]))[0]
check("asked for by name, the display still sleeps", r[1] == [("sleep_display",)], r)
for said, claims in (("Scrolling down the page.", True), ("Okay, opening it now.", True), ("I'm scrolling up.", True), ("Nothing is open there.", False), ("Something went wrong.", False),
                     ("Scrolling is off in that app.", False), ("Morning, sir.", False), ("The page is empty.", False), ("Which window?", False)):
    check(f"{said!r} {'claims' if claims else 'claims no'} doing", bool(ag.CLAIMS_DOING_RE.match(said)) == claims)
for e, plain in ((AttributeError("'Page' object has no attribute 'checked'"), True), (TypeError("open_app() got an unexpected keyword argument 'x'"), True), (LookupError("Notes won't start."), False)):
    said = ag._failure_sentence("scroll", e)
    check(f"{str(e)!r} {'is never read out' if plain else 'is told as it is'}", ("attribute" not in said and "keyword" not in said) if plain else said == str(e), said)
sums = ag.Agent(Scripted(), Confirm(False), 6, None, "", None)
sums._written = ("30000.0", "(200000 * 15 / 100)", "200000 * 15 / 100")
check("a total from steps is held to its steps", lost("What's 15 percent of 2 lakh?", sums._sum_as_written("30000.0")) is None)
sums._written = ("39062.5", "(1000000 / 25.6)", "1000000 / 25.6")
check("steps that dropped a size are still caught", lost("One million divided by 25.6 thousand?", sums._sum_as_written("39062.5")) is not None)
r = talk(("Click the login button in the Safari window on desktop 2.", [C("there_cannot", {"what": "click login", "desktop": "Desktop 2", "app": "Safari"})]))[0]
check("why it can't be done there is said, not 'Stopped.'", "without bringing it in front" in r[0], r)
r = talk(("Send Mom hello and then pause the music.", [C("message_chat", {"name": "Mom", "message": "hello"}), C("media_control", {"action": "pause"})], "FAILED", "FAILED"), message_chat="WhatsApp didn't come to the front.", yes=True)[0]
check("a step skipped after a failure isn't read out, the failure is", "WhatsApp didn't come" in r[0] and "Stopped" not in r[0] and "Blocked" not in r[0], r)
objective.RECORD.clear()
d = objective.done("Search for pans on desktop 2.", "", "there_web", {"query": "pans"}, "returned", "The search for pans is open on Desktop 2.")
check("the record knows which desktop", "Desktop 2" in d.target and "Desktop 2" in objective.lines(), d)
check("an answer about the record itself isn't one", objective.account("Which desktop did you use?", lambda p: "I used several, but the record doesn't specify which.") is None)
check("one from it is", objective.account("Which desktop did you use?", lambda p: "I used Desktop 2.") == "I used Desktop 2.")
objective.RECORD.clear()
objective.done("Search for ink.", "", "browser_search", {"query": "ink"}, "returned", "Searching Google for ink.")
objective.done("Close Notes.", "", "quit_app", {"name": "Notes"}, "failed", "Notes has an unsaved document.")
said = objective.account("Why couldn't you do that?", lambda p: "The user asked why I couldn't close Notes.")
check("a question told back is no answer; the reason is", "unsaved document" in said, said)
check("what the user asked for first comes from the record too", objective.account("What did I search for first?", lambda p: "You searched for ink first.") == "You searched for ink first.")
check("a general question still isn't about the record", objective.account("Who is the CEO of Apple?", lambda p: "Tim") is None)
objective.RECORD.clear()
objective.RECORD.clear()
objective.done("Close Notes.", "", "quit_app", {"name": "Notes"}, "failed", "Notes has an unsaved document.")
said = objective.account("Why couldn't you do that?", lambda p: "I tried to close Notes."); check("a why is answered with the reason on record", "unsaved document" in said, said)
said = objective.account("Why couldn't you do that?", lambda p: "Notes has an unsaved document."); check("a right answer to it is left as it is", said == "Notes has an unsaved document.", said)
objective.RECORD.clear()
_a = ag.Agent(Scripted(), Confirm(False), 6, None, "", None)
_a.brain.write_text = lambda m, max_tokens=0: "refuse | none | none"
from jarvis import intent as _intent  # noqa: E402
_parse, _intent.parse = _intent.parse, lambda *a, **k: SimpleNamespace(act="refuse")
with redirect_stdout(io.StringIO()):
    got = {q: _a._words_will_do(q, "Turned off.") for q in ("Stop the music.", "Enough of this song.", "Don't stop the music.", "I don't need that.")}
_intent.parse = _parse
check("stopping a named thing is an order, saying no isn't", got == {"Stop the music.": False, "Enough of this song.": False, "Don't stop the music.": True, "I don't need that.": True}, got)
_ran, _real, _last = [], (TOOLS["scroll"].run, TOOLS["media_control"].run), ag.motion.last
TOOLS["scroll"].run, TOOLS["media_control"].run = lambda **k: _ran.append(("scroll", k.get("direction"))) or "ok", lambda **k: _ran.append(("media", k)) or "ok"
def after_scroll(said, moved=True):  # noqa: E302
    _ran.clear(); ag.motion.last = lambda: SimpleNamespace(direction="down", kind="scroll") if moved else None; _a.request = said
    with redirect_stdout(io.StringIO()): _a._run_tool(C("media_control", {"action": "previous"}))
    return [x[0] for x in _ran]
got = after_scroll("Go back up a little."), after_scroll("Turn the music down."), after_scroll("Go back up a little.", False)
TOOLS["scroll"].run, TOOLS["media_control"].run = _real; ag.motion.last = _last
check("'Go back up a little' after scrolling scrolls; music and no scrolling before stay with the player", got == (["scroll"], ["media"], ["media"]), got)
def steps(request, *lines):
    """What the calculator is given when the model writes these steps for the request."""
    a = ag.Agent(Scripted(), Confirm(False), 6, None, "", None)
    a.brain.write_text = lambda m, max_tokens=0: "\n".join(lines) if "small named steps" in m[-1]["content"] else "NONE"
    real, given = TOOLS["calculate"].run, []
    TOOLS["calculate"].run = lambda **k: (given.append(k["expression"]), real(**k))[1]
    objective.RECORD.clear()
    with redirect_stdout(io.StringIO()):
        a.handle(request)
    TOOLS["calculate"].run = real
    return given
given = steps("How much is 25.6 thousand times 4 minus 100?", "all = 25.6 * 4", "left = all - 100", "ANSWER: left | what is left | none")
from jarvis.tools.calc import evaluate  # noqa: E402
check("a size put back in a sum of two steps follows the steps, never their sum", len(given) == 1 and evaluate(given[0]) == 102300, given)
given = steps("What's 15 percent of 2 lakh?", "share = 200000 * 15 / 100", "ANSWER: share | 15 percent of 2 lakh | none")
check("a right sum of one step goes through once", len(given) == 1 and evaluate(given[0]) == 30000, given)
check("and so is a sum of the model's own", lost("One million divided by 25.6 thousand?", sums._sum_as_written("1000000/25.6")) is not None)

for said, told in (("Keep going down the page until I say so.", False), ("Scroll down until I say when.", False), ("Open Notes and say when it's up.", True), ("Open Notes and tell me.", True)):
    check(f"{said!r} {'asks' if told else 'does not ask'} for a word back", bool(delivery.TELL_ME_RE.search(said)) == told)

# ---- lists under one verb ----------------------------------------------------------------------------------------
r = talk(("Close Activity Monitor, Text Editor, and Chrome.",))[0]
silent("the sentence of 20 December", r, [("quit_app", "Activity Monitor"), ("quit_app", "TextEdit"), ("quit_app", "Google Chrome")])
r = talk(("Close Chrome and message Mom.",))[0]
check("a verb of its own keeps its meaning", [d[0] for d in r[1]] == ["quit_app", "open_chat"], r)
r = talk(("Get rid of Notes, Preview and Calculator.", [C("quit_app", {"name": "Notes"}), C("quit_app", {"name": "Preview"}), C("quit_app", {"name": "Calculator"})]))[0]
check("the model does the list", len(r[1]) == 3 and r[0] == "", r)
r = talk(("Please close Notes, Snagit and Calculator now.", [C("quit_app", {"name": "Notes"}), C("quit_app", {"name": "Calculator"})], "Closed both.", "I can't."))[0]
check("an item nobody called a tool for is named, not passed over", "Snagit" in r[0], r)

# ---- a name is no order ------------------------------------------------------------------------------------------
search = ("Search for AI benchmarks.",)
for heard in ("Kabir, Kabir.", "Vivaan.", "Um, Mom, Mom."):
    who = [w for w in ("Kabir", "Vivaan", "Mom") if w in heard][0]
    r = talk(search, (heard, [C("open_chat", {"name": who})]))[1]
    check(f"{heard!r} over a search opens nothing", not r[1] and r[0].startswith(f"What about {who}") and r[0].endswith("?"), r)
r = talk(search, ("Open my chat with Vivaan", [C("open_chat", {"name": "Vivaan"})]))[1]
silent("asked for in words, it opens", r, [("open_chat", "Vivaan")])
r = talk(("Kabir.", [C("open_chat", {"name": "Kabir"})]), ("Open his chat.", [C("open_chat", {"name": "Kabir"})]))[1]
check("and the answer to that question does", r[1] == [("open_chat", "Kabir")], r)
whatsapp.whatsapp_in_front = lambda: True
r = talk(("Kabir.", [C("open_chat", {"name": "Kabir"})]))[0]
check("with WhatsApp in front a name is enough", r[1] == [("open_chat", "Kabir")], r)
whatsapp.whatsapp_in_front = lambda: False

# ---- an answer that changes something, when it can't be told whose voice it was --------------------------------------
def answered(answer, change, voice, question="Set an alarm for 8?", then=""):
    """(taken as a yes, asked once more) for an answer the model reads as a go with a changed value."""
    a = ag.Agent(Scripted(), Confirm(False), 6, None, "", None)
    a.confirmer.last_voice = voice
    a.brain.write_text = lambda messages, max_tokens=0: json.dumps({"go": True, "change": change, "then": then})
    with redirect_stdout(io.StringIO()):
        read = a._read_answer(question, C("set_alarm", {"time": "08:00"}), TOOLS["set_alarm"], answer)
    return bool(read and read[0]), bool(a.confirmer.asked)


key = next(iter(TOOLS["set_alarm"].parameters))
check("its own question, misheard on the way back, is not a yes to the misheard time", answered("Set an alarm for 18", {key: "18:00"}, "unsure") == (False, True), answered("Set an alarm for 18", {key: "18:00"}, "unsure"))
check("nor with a second request made of its own words", answered("Set an alarm for 8", {}, "unsure", then="set an alarm for 8") == (False, True))
check("a real change goes straight through", answered("Make it nine thirty.", {key: "09:30"}, "unsure") == (True, False), answered("Make it nine thirty.", {key: "09:30"}, "unsure"))
check("and so does the user's voice, whatever the words", answered("Set an alarm for 9", {key: "09:00"}, "user") == (True, False))

# ---- "stop" while something goes on by itself: no name, no model, at once -------------------------------------------
import time  # noqa: E402
import numpy as np  # noqa: E402
from jarvis import main as jm, motion  # noqa: E402
from jarvis.audio.stt import Transcriber  # noqa: E402


class Page:
    """Something to scroll that never ends."""
    label, moved = "Safari", 0
    def __getattr__(self, name): return lambda *a, **k: None


class Mic:
    """Plays what is said; None: nobody speaks for one follow-up window."""
    last_speech_seconds, last_wait = 2.0, 0.0
    def __init__(self, said): self.said, self.windows = list(said), 0
    def record(self, start_timeout=None, drain=True):
        self.windows += 1
        self.now = self.said.pop(0) if self.said else None
        return None if self.now is None else np.zeros(16000, np.float32)


class Ears:
    last_logprob, last_no_speech, next_prompt = -0.2, 0.0, None
    def __init__(self, mic): self.mic = mic
    def transcribe(self, audio, prompt=None): return self.mic.now
    def plain_hints(self): return ""


class Mouth:
    def __init__(self): self.said = []
    def say(self, t): self.said.append(t)
    feed = say


class Mind:
    class awareness:
        clarify = staticmethod(lambda *a: False); hints = staticmethod(lambda h: h)
    def __init__(self): self.asked, self.notes, self.for_me = [], [], 0
    def note(self, a, b): self.notes.append((a, b))
    def is_for_me(self, t): self.for_me += 1; return False
    def is_request(self, t): return True
    def asked_last(self): return False


def listening(*said, going=True, windows_until_end=None):
    mic, mouth, mind = Mic(said), Mouth(), Mind()
    c = jm.Conversation({"follow_up_seconds": 1, "barge_in": False, "barge_in_threshold": 1, "daily_briefing": False}, None, mic, Ears(mic), mind, mouth)
    c.listen_after_wake = mic.record
    c.answer = lambda t: mind.asked.append(t)
    c.tell_finished_tasks = lambda: False
    c.take_correction = lambda: None
    mind.take_followup = lambda: None
    motion.clear()
    if going:
        motion._op = motion.Operation("scroll", Page(), "down", remaining=None)  # going, without its worker: only the listening is tested
    with redirect_stdout(io.StringIO()):
        c.run()
    return mic, mouth, mind


jm.chime = jm.save_heard = lambda *a: None
mic, mouth, mind = listening("Jarvis, keep scrolling.", None, None, None, "Stop.")
check("the window stays open while it scrolls, and stop needs no name", mind.asked == ["Keep scrolling."] and not motion.active() and mic.windows >= 5, (mind.asked, mic.windows))
check("without a word and without asking the model whether it was meant", mouth.said == [] and mind.for_me == 0 and len(mind.notes) == 1, (mouth.said, mind.for_me, mind.notes))
mic, mouth, mind = listening("Jarvis, keep scrolling.", "And so the minister said yesterday", "that nobody would", "ever again believe", "in the promises", "Okay, stop.")
check("a television in between neither stops it nor sends Jarvis to sleep", not motion.active() and len(mind.notes) == 1, (mind.notes, motion.active()))
mic, mouth, mind = listening("Jarvis, open Safari.", None, "Stop.", going=False)
check("with nothing going on the window closes as before", mic.windows == 2, mic.windows)
voice = np.sin(np.cumsum(np.random.default_rng(3).uniform(.05, .9, 32000))).astype(np.float32)
other = np.sin(np.cumsum(np.random.default_rng(9).uniform(.05, .9, 32000))).astype(np.float32)
for heard, wanted, name in (([voice * .3, other], 1, "after its own words come back it goes on listening for the user"), ([voice * .3, voice * .2], 0, "its own words twice are never a request"),
                            ([other], 1, "someone else's are")):
    mic, mouth = Mic([]), Mouth()
    c = jm.Conversation({"follow_up_seconds": 1, "barge_in": False, "barge_in_threshold": 1}, None, mic, Ears(mic), Mind(), mouth)
    mouth.recent_sound = lambda: voice
    sounds = list(heard); mic.record = lambda **k: sounds.pop(0) if sounds else None
    motion.clear()
    with redirect_stdout(io.StringIO()):
        got = c.hear_next()
    check(name, (got is not None and got is other) == bool(wanted), got is not None)

for said in ("Why did you stop?", "Don't stop.", "Tell him to stop.", "Stop when you reach the bottom.", "Type stop."):
    check(f"{said!r} is no order to stop", not motion.is_stop(said))
ears = Transcriber.__new__(Transcriber)
from concurrent.futures import Future  # noqa: E402
heard = Future()
ears.next_prompt, ears._submit = None, lambda audio, prompt: heard
ears.on_early = lambda words: motion.is_stop(words) and motion.cancel()
motion._op = motion.Operation("scroll", Page(), "down", remaining=None)
ears.speculate(np.zeros(16000, np.float32)); began = time.monotonic(); heard.set_result({"text": " Stop."})
check("the first pause is enough: over before the sentence counts as finished", not motion.active() and time.monotonic() - began < .5)
motion.clear()


# ---- "Remove that reminder." after the briefing (live, 23 Dec): there was no way to, and it looked for a timer
from jarvis import apple_data as _ad  # noqa: E402
from jarvis.tools import apps as _apps, timers as _timers  # noqa: E402
_saved, _ticked = (_ad.open_reminders, _ad.finish_reminder), []
LIST = ["Meeting for Project Review", "Leaving"]
_ad.open_reminders, _ad.finish_reminder = lambda cutoff=None: list(LIST), _ticked.append
got = _apps.finish_reminder(""); check("two reminders and none named: asks which, does nothing", got.status == "held" and got.spoken == "Which one: Meeting for Project Review or Leaving?" and not _ticked, got)
got = _apps.finish_reminder("the project review one"); check("one named by a word of it is marked done", _ticked == ["Meeting for Project Review"] and "Marked Meeting for Project Review" in got.text, (got, _ticked))
got = _apps.finish_reminder("dentist"); check("one that isn't there is told, nothing done", got.failed and len(_ticked) == 1, got)
LIST[:] = ["Leaving"]; got = _apps.finish_reminder("that reminder"); check("the only one there is", _ticked[-1] == "Leaving", got)
_ticked.clear(); got = _apps.finish_reminder("Mark the project review reminder as done."); check("the user's whole sentence names it too: the only other one isn't ticked", got.failed and not _ticked, (got, _ticked))
got = _apps.finish_reminder("Remove that reminder."); check("and a sentence that names none means the only one", _ticked == ["Leaving"], got)
_ticked.clear(); LIST[:] = ["Leaving", "Pay rent"]
if not any("reminder" in t.label.lower() for t in _timers._timers):
    got = _timers.cancel_timer("reminder"); check("the timer tool passes a reminder it hasn't got on, instead of 'no timer or alarm like that'", "Which one" in getattr(got, "text", got) and not _ticked, got)
_ad.open_reminders, _ad.finish_reminder = _saved
print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
