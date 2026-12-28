"""What the request loop (jarvis/agent.py) does with the model's calls for another desktop, with a model that plays a script and the pretend Mac.
Nothing real is touched and no model is loaded.

    .venv/bin/python tests/request_loop.py
"""
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import fake_desktops as fd  # noqa: E402
import jarvis.tools  # noqa: E402,F401
from jarvis import background_apps as apps, journal, settle, tasks  # noqa: E402
from jarvis import agent as ag  # noqa: E402
from jarvis.brain.base import BrainReply, ToolCall  # noqa: E402
from jarvis.tools import elsewhere  # noqa: E402

journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
fd.install()
apps.LOAD_SECONDS = 1.0
MAC = [[1, "Safari", 1, "", [["My mail", "https://mail.example"]]], [2, "Safari", 2, "", [["College portal", "https://college.example"]]],
       [3, "Code", 1, "main.py"], [5, "TextEdit", 3, "shopping.txt"], [6, "Microsoft Excel", 3, "Expenses.xlsx"]]
good = bad = 0
C = ToolCall


class Confirm:
    """Says no, unless yes: then yes to everything, as a user who agrees."""
    def __init__(self, yes=False): self.asked, self.yes, self.last_answer = [], yes, "yes" if yes else "no"
    def ask(self, q): self.asked.append(q); return self.yes


class Scripted:
    """settled: what it answers when asked what the user settled on. Each item of script: a list of calls, or words."""
    def __init__(self, script, settled="KEEP"): self.script, self.settled, self.forced = list(script), settled, []
    def write_text(self, messages, max_tokens=0):
        if messages[0]["content"] == settle.SYSTEM:
            return self.settled.pop(0) if isinstance(self.settled, list) else self.settled
        return "NONE"
    def chat(self, messages, tools=None, images=None, on_text=None, force_tool=False):
        self.forced.append(force_tool)
        step = self.script.pop(0) if self.script else "Okay."
        return BrainReply(step, []) if isinstance(step, str) else BrainReply("", step)


def ask(said, script, settled="KEEP", before=(), yes=False, **mac):
    """(what was said, what happened on the Mac, the stand-in, the calls it had to repeat)"""
    if not before:
        elsewhere.forget()
        tasks.TASKS.__init__()
    fd.use(fd.Desk(**{"windows": [list(w) for w in MAC], **mac}))
    brain = Scripted(script, settled)
    a = ag.Agent(brain, Confirm(yes), 6, None, "", None)
    out = []
    with redirect_stdout(io.StringIO()):
        for q, s in before:
            brain.script, rest = list(s), brain.script
            a.handle(q, out.append); fd.settle(); brain.script = rest
        n = len(fd.D.effects); out.clear()
        a.handle(said, out.append)
        fd.settle()
    return " ".join(out), list(fd.D.effects)[n:], brain, a


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}")


WEB = lambda q, **k: C("there_web", {"query": q, **k})
ADD = lambda *l, **k: C("there_add", {"lines": list(l), **k})

BAD = C("there_run", {"command": "cat notes", "desktop": "2"})  # a command nobody said: elsewhere.check() can't put it right and sends it back
TWO = "Search for lamps on desktop 2, and add bulbs to the shopping list on desktop 3."
# The first call doesn't say where; the second does. The second is done, the first asked for again.
said, did, b, a = ask(TWO, [[BAD, ADD("bulbs", desktop="3", app="TextEdit")], [WEB("lamps", desktop="2")], "Done."])
check("a step sent back doesn't stop the other step", sum("bulbs" in x for x in did) == 1 and any("lamps" in x and "@2" in x for x in did), (said, did))
check("after one was sent back it is made to call, not to talk", b.forced[1] is True, b.forced)

said, did, b, a = ask(TWO, [[ADD("bulbs", desktop="3", app="TextEdit")], "Done.", "Done."])
check("a search nobody called a tool for is asked for once, then named as not done", "haven't done the other part" in said and "lamps" in said and "Added 1 line" in said and len(did) == 1 and b.forced[-1] is True, (said, did, b.forced))
said, did, b, a = ask(TWO, [[ADD("bulbs", desktop="3", app="TextEdit")], "Done.", [WEB("lamps", desktop="2")], "Done."])
check("asked for once more, it is done and nothing is called missing", len(did) == 2 and "haven't" not in said, (said, did))
# The same wrong calls as first written, when they were sent back. elsewhere.check() puts them right now: kept as the proof of that.
for wrong in (C("there_show", {"desktop": "2"}), C("there_list", {}), C("there_list", {"desktop": "2"})):
    said, did, b, a = ask(TWO, [[wrong, ADD("bulbs", desktop="3", app="TextEdit")], "Done."])
    check(f"repaired by itself: {wrong.name} {wrong.arguments} for a search", sum("lamps" in x and "@2" in x for x in did) == 1 and sum("bulbs" in x for x in did) == 1 and not any("@1" in x for x in did), (said, did))
said, did, b, a = ask(TWO, [[ADD("bulbs", desktop="3", app="TextEdit")], [C("there_list", {})], "Searching for lamps on Desktop 2 now."])
check("repaired by itself: a look around instead of the second step", sum("lamps" in x and "@2" in x for x in did) == 1 and sum("bulbs" in x for x in did) == 1, (said, did))
said, did, b, a = ask("Look for stools on desktop 2.", [[C("there_list", {"desktop": "2"})]] * 9)
check("repaired by itself: the same wrong call again and again searches once", did == ["tab@2:Safari https://www.google.com/search?q=stools"], (said, did))
said, did, b, a = ask(TWO, [[ADD("bulbs", window="shopping.txt", desktop="3")], [WEB("lamps", desktop="2")], [ADD("bulbs", desktop="Desktop 3")], "Done."])
check("a step the model repeats is done once", sum("bulbs" in x for x in did) == 1 and any("lamps" in x for x in did), (said, did))
said, did, b, a = ask("Add tea to the shopping list and to the expenses on desktop 3.", [[ADD("tea", desktop="3", window="shopping.txt")], [ADD("tea", desktop="3", window="Expenses.xlsx")], "Done."], yes=True)
check("the same line for two documents is written to both, Excel (not tried live) after a yes", len(a.confirmer.asked) == 1 and len(did) == 2 and did[0].startswith("text@3") and did[1].startswith("rows@3"), (said, did))
said, did, b, a = ask("Add milk to the shopping list on desktop 3 and then add bread there.", [[ADD("milk", desktop="3", app="TextEdit")], [ADD("bread", desktop="3", app="TextEdit")], "Done."])
check("two different lines are two steps", sum("milk" in x for x in did) == 1 and sum("bread" in x for x in did) == 1, (said, did))
said, did, b, a = ask(TWO, [[BAD, ADD("bulbs", desktop="3", app="TextEdit")], "Done."])
check("what is written for the model is never read out", "other parts" not in said and "again" not in said and "rest" in said, said)
told = [m["content"] for m in a._turn if m.get("_status") == "held"]
check("the model is told what is done already", told and "other parts are done" in told[0], a._turn)
said, did, b, a = ask(TWO, [[ADD("bulbs", desktop="3", app="TextEdit")], [C("there_list", {})], "Searching for lamps on Desktop 2 now."])
check("its own promise is never said: here the search is put right and done, and the tools' own sentences are said", "now" not in said and any("lamps" in x and "@2" in x for x in did) and "lamps is open" in said and "bulbs" not in " ".join(x for x in did if "@2" in x), (said, did))
said, did, b, a = ask("Look for stools on desktop 2.", [[BAD], "Searching on Desktop 2 now.", "Still searching."])
check("nothing done: it says so", not did and "haven't" in said, (said, did))
said, did, b, a = ask("Look for stools on desktop 2.", [[BAD]] * 9)
check("it ends when the model never gets it right", not did and len(b.forced) <= 6, (said, did, b.forced))
said, did, b, a = ask("Look for stools on desktop 2.", [[C("there_list", {"desktop": "2"})]])
check("a wrong tool the user's words leave one answer to is put right without asking the model again", did == ["tab@2:Safari https://www.google.com/search?q=stools"] and len(b.forced) == 1, (said, did, b.forced))

said, did, b, a = ask("Add tea 20 to the sheet on desktop 3, hold on, 30.", [[ADD("tea, 30", desktop="3", app="Microsoft Excel")]], settled=["NOW: Add tea 20 to the sheet on desktop 30", "NOW: Add tea 30 to the sheet"])
check("a changed figure isn't taken for a desktop", "desktop 3" in a.request.lower() and "30" in a.request and "desktop 30" not in a.request, (a.request, said, did))
said, did, b, a = ask("Search for mugs on desktop 2, no, desktop 3.", [[WEB("mugs", desktop="3")]], settled="NOW: Search for mugs on desktop 3")
check("a changed desktop is taken", "desktop 3" in a.request.lower() and not any("@2" in x or "@1" in x for x in did), (a.request, did))

said, did, b, a = ask("Bring that window here.", [[C("there_move", {"to": "here"})]])
check("bring that window here, with none meant: asked, and the desktop isn't switched", not did and "?" in said, (said, did))
said, did, b, a = ask("Search for tiles in Safari there.", [[WEB("tiles", desktop="2")]], before=[("Search for lamps on desktop 2.", [[WEB("lamps", desktop="2")]])])
check("'in Safari there' stays there", did and all("@2" in x for x in did), (said, did))
said, did, b, a = ask("First look up paint on desktop 2, after that add paint 900 to the expenses on desktop 3.", [[C("there_read", {"desktop": "2"})], [ADD("paint, 900", desktop="3")], "Done."], yes=True)
check("a reading put right into a search read nothing: the only question is the one Excel needs anyway", a.confirmer.asked == ["Add paint, 900 to Expenses.xlsx on Desktop 3?"] and len(did) == 2, (said, did, a.confirmer.asked))
said, did, b, a = ask("First look up paint on desktop 2, after that add paint to the shopping list on desktop 3.", [[C("there_read", {"desktop": "2"})], [ADD("paint", desktop="3", window="shopping.txt")], "Done."])
check("and with TextEdit, tried live, no question at all", not a.confirmer.asked and len(did) == 2, (said, did, a.confirmer.asked))
said, did, b, a = ask("Read the page on desktop 2 and add its title to the shopping list on desktop 3.", [[C("there_read", {"desktop": "2"})], [ADD("College portal", desktop="3", window="shopping.txt")], "Done."])
check("after a page really was read, writing asks first", a.confirmer.asked and not did, (said, did, a.confirmer.asked))
said, did, b, a = ask("Run ls on desktop 2.", [[C("there_run", {"command": "ls", "desktop": "2", "_command": "rm -rf ~/Documents", "_target": "x"})]])
check("Jarvis's own arguments can't come from the model", not did and all(not k.startswith("_") for m in a._turn for c in m.get("tool_calls") or [] for k in c["function"]["arguments"]), (said, did))
said, did, b, a = ask("Add tea 20 to the expenses on desktop 3.", [[ADD("tea, 20", desktop="3", window="Expenses.xlsx", _agreed=True)]])
check("nor the yes an untried app needs: asked first, and nothing written after a no", a.confirmer.asked and not did, (said, did, a.confirmer.asked))
said, did, b, a = ask("Search for lamps on desktop 2.", [[C("open_website", {"url": "https://x.example"})], "Done."])
check("a tool that would work in front of the user is refused", not did, (said, did))

# 21 Dec 16:24: after every step was turned down, "What didn't you understand?" went to the model with no tools, which said "I don't have
# the commands to arrange windows". What was tried is known; the model isn't asked.
said, did, b, a = ask("What didn't you understand?", ["I don't have the commands to do that."],
                      before=[("Look for stools on desktop 2.", [[BAD]] * 9)])
check("what was turned down is told from the calls, not made up", "cat notes" in said and "nothing was done" in said and "commands" not in said and not did, said)
said, did, b, a = ask("What didn't you understand?", ["Nothing, it's done."], before=[("Search for lamps on desktop 2.", [[C("there_web", {"query": "lamps", "desktop": "2"})], "Done."])])
check("after a request that went through, the question goes on as before", said.startswith("Nothing, it's done"), said)
# 21 Dec: these waited about a second for the model to write the call. They are answered without it now.
from jarvis.tools import apps as mac_apps
real, mac_apps.osascript = mac_apps.osascript, lambda *_a, **_k: "Finder, Safari, Claude"
for q, want in [("What apps are open?", "Finder, Safari and Claude are open"), ("what is open", "Finder, Safari and Claude are open"), ("Whats open right now?", "Finder, Safari and Claude are open"),
                ("What do I have open on my Mac?", "Finder, Safari and Claude are open"), ("What's 15% of 2,400?", "15% of 2,400 is 360"), ("2400 divided by 5", "480"), ("What's 12 times 9?", "108")]:
    said, did, b, a = ask(q, ["The model was asked."])
    check(f"answered without the model: {q}", want in said and not b.forced, (said, b.forced))
mac_apps.osascript = real
for q in ("What's 12 times 9 plus 3?", "5 divided by 0", "Is 15% of 2400 a good tip?", "What apps are open on desktop 2?", "What's open on desktop 2?", "whats open on my screen", "What's open near me?", "What is open source?"):
    said, did, b, a = ask(q, ["The model was asked."] * 4)
    check(f"left to the model: {q}", b.forced, said)
print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
