"""What was meant is what happens: a clarification or a "nothing for me" of the model is not turned into an action by the code after it, and a plain order
doesn't wait for a reading. The model plays a script; nothing real is touched.

    .venv/bin/python -m tests.understanding
"""
import io
import re
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace as N

import jarvis.tools  # noqa: F401
from jarvis import agent as ag, conversation, journal, objective, router, stages
from jarvis.brain.base import BrainReply, ToolCall
from jarvis.demo import read, session
from scripts.check_unseen import ABOUT, FIVE

journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}")


class Scripted:
    """chat: the replies in turn, words or a list of calls. write_text: what it reads a sentence as."""
    def __init__(self, script=(), reads="NONE"): self.script, self.reads, self.asked, self.forced = list(script), reads, [], 0
    def write_text(self, messages, max_tokens=0):
        self.asked.append(messages[-1]["content"])
        return self.reads
    def chat(self, messages, tools=None, images=None, on_text=None, force_tool=False):
        self.forced += force_tool
        step = self.script.pop(0) if self.script else "Okay."
        return BrainReply(step, []) if isinstance(step, str) else BrainReply("", step)


def ask(said, script, reads="command | x | none", areas=("whatsapp",)):
    done = []
    a = ag.Agent(Scripted(script, reads), N(ask=lambda q: True, last_answer="yes"), 6, None, "", None)
    a._tools_for = lambda text: (setattr(a, "last_areas", list(areas)), ag.schemas()[:3])[1]
    a._execute = lambda call: (done.append(call), ag.ToolResult("Done.", spoken="Done."))[1]
    a._shortcut = lambda text: None
    a.awareness = N(command=lambda *x: None, context=lambda *x: "", observed=lambda *x: None, heard=lambda *x: None)
    out = []
    with redirect_stdout(io.StringIO()):
        a.handle(said, out.append)
    return " ".join(out).replace(", sir", ""), done   # "sir" is put in now and then, by chance


# -- the model asked, and was made to act all the same --
said, done = ask("Let her know the plans have changed.", ["Who should I tell?", [ToolCall("message_chat", {"name": "Nakul", "message": "The plans have changed."})]])
check("a person nobody named isn't messaged: its question stands", not done and said == "Who should I tell?", (said, done))
said, done = ask("Let Nakul know the plans have changed.", ["Should I send it?", [ToolCall("message_chat", {"name": "Nakul", "message": "The plans have changed."})]])
check("with everything said, a needless question is still turned into the action", len(done) == 1, (said, done))
said, done = ask("Get me the chart app.", ["Which app?", [ToolCall("open_app", {"name": "Spotify"})]], areas=("apps",))
check("nor is an app opened that nobody named", not done and said == "Which app?", (said, done))
said, done = ask("My sister sent me something funny.", ["That's nice.", [ToolCall("open_chat", {"name": "Sister"})]], reads="talk | x | none")
check("a remark stays a remark", not done and said, (said, done))


# -- a plain order doesn't wait for a reading, whatever is going on --
def player(live, state="playing"):
    now = time.monotonic()
    return N(live=live, state=state, task=None, job={"demo": FIVE, "each": ""}, shown=FIVE, wish=read.Wish(), about="what they showed", why="", started=now, ended=now, found=0, trouble="", stopping="", name="",
             ask=lambda: {"step": 2}, order=lambda *a, **k: None, broken_off=lambda: False)


def heard(said, state, reads='{"do": "none"}'):
    s, brain = session.Session(), Scripted(reads=reads)
    if state:
        s.demo, s.demo_at = FIVE, time.monotonic()
        s.replay = player(True, state) if state != "shown" else None
    with redirect_stdout(io.StringIO()):
        return s.command(said, N(brain=brain, from_phone=False, confirmer=N(ask=lambda q: True))), len(brain.asked), s


for said in ("Open Calculator.", "Close Notes.", "Close Safari and Notes.", "Scroll down a bit.", "Search for desk lamps.", "What's 18 percent of 2450?", "Text Mom that dinner is at nine.", "Pause the music.", "Save this page."):
    for state in ("", "shown", "playing", "paused"):
        reply, asked, _ = heard(said, state)
        check(f"{state or 'idle'}: {said!r} waits for no reading", reply is None and not asked, (reply, asked))
for said, state in (("Click it every five seconds.", "shown"), ("Try that again.", "shown"), ("Unpause it.", "paused"), ("What went wrong?", "playing"), ("Close it.", "shown"), ("Open Safari and do that again.", "shown"),
                    ("Search once more, the page is right now.", "paused"), ("Stop recording.", "watching")):
    s = session.Session()
    check(f"{state}: {said!r} may be about the showing, so it is read", not read.certain(said, state, FIVE) and (read.quick(said, state) or read.might(said, state, (), FIVE, "", True)))
_, _, s = heard("Open Calculator.", "shown")
s.asked = ("do it", read.Wish(do="go"), "amount", time.monotonic(), None)
with redirect_stdout(io.StringIO()):
    s.command("Open Calculator.", N(brain=Scripted(), from_phone=False))
check("a question of Jarvis's stays open past an order that isn't its answer", s.asked is not None)

# -- said without the name: who it is for and what it means is one question --
def followed(said, reads, state="playing"):
    a = ag.Agent(Scripted(reads=reads), N(ask=lambda q: True), 6, None, "", None)
    real, s = session.SESSION, session.Session()
    s.demo, s.demo_at, s.replay = FIVE, time.monotonic(), player(True, state) if state else None
    ordered = []
    if s.replay:
        s.replay.order = lambda do, **k: ordered.append(do)
    ag.demo_halts = s.halts
    with redirect_stdout(io.StringIO()):
        mine = a.is_for_me(said)
        asked = len(a.brain.asked)
        if mine and state:
            s.command(said, a)
    ag.demo_halts = session.halts
    return mine, asked, len(a.brain.asked) - asked, ordered


mine, first, then, ordered = followed("I really don't want this going on any longer.", '{"do": "stop"}')
check("while it plays, a stop in other words is for Jarvis and is read once", mine and first == 1 and then == 0 and ordered == ["stop"], (mine, first, then, ordered))
mine, first, then, ordered = followed("Lena, put your shoes on, we are late.", '{"do": "none"} BACKGROUND')
check("a word to someone else stays theirs", not mine and not ordered, (mine, ordered))
mine, first, then, ordered = followed("And now add a pinch of salt and twenty more grams of flour.", '{"do": "change", "times": 20, "extra": true} BACKGROUND')
check("nor does a voice from a film that reads like more rounds get past who it is for", not mine and not ordered, (mine, ordered))
check("the exact form of an ordinary order needs no question about who it is for", followed("Search YouTube for some quiet piano music.", "BACKGROUND", "")[:2] == (True, 0))
check("but one that sends something does", followed("Text Nakul that the meeting is off.", "BACKGROUND", "")[:2] == (False, 1))

# -- what the model read isn't turned into something else by the code after it, and nothing it left open becomes an action --
def read_as(said, state, *replies):
    left, asked = list(replies), []
    with redirect_stdout(io.StringIO()):
        wish = read.understand(said, state, ABOUT[state], [], lambda p: (asked.append(str(p)), left.pop(0) if left else "OTHER")[1], FIVE, 1 if state in ("playing", "paused") else None)
    return wish, asked


for said in ("Plough through, the inbox is overflowing.", "Dive in, my tea is getting cold."):
    wish, _ = read_as(said, "shown", '{"do": "go"}')
    check(f"a word to begin stays one, whatever else is named: {said!r}", wish.do == "go" and not wish.unclear, wish)
for said in ("Quit scribbling all over my page!", "Finish with this poking about."):
    wish, asked = read_as(said, "playing", '{"do": "none"}', "STOP")
    check(f"a stop the reading missed is asked about, whatever verb it begins with: {said!r}", wish.do == "stop" and len(asked) == 2, (wish, asked[1:]))
wish, _ = read_as("We might stop at the harbour on Sunday.", "playing", '{"do": "change", "until": "appears", "what": "harbour"}', "OTHER")
check("an ending nobody put as one, about some other thing, changes nothing", wish.do == "none", wish)
for state in ("shown", "playing", "paused"):
    wish, _ = read_as("My brother wants to paint his fence green.", state, '{"do": "none"}', "OTHER")
    check(f"none stays none ({state})", wish.do == "none", wish)
wish, _ = read_as("Off you go until the thing over there is sorted.", "shown", '{"do": "go", "until": "unclear"}')
check("an ending left open is asked about and not guessed", wish.do == "go" and wish.unclear == "end" and not wish.forever, wish)

wish, _ = read_as("Trim the time to a quarter of an hour.", "playing", '{"do": "change", "seconds": 900}', "CLICKS")
check("how long it goes on is no question about the time of day", (wish.do, wish.seconds) == ("change", 900), wish)
wish, asked = read_as("The names stand in the sheet called guests.", "shown", '{"do": "go", "source": "the sheet called guests"}', '{"op": "from", "steps": [1]}')
check("where the entries come from is no change to the steps", wish.source == "the sheet called guests" and not wish.edits, wish)
wish, _ = read_as("Have you followed all that? Right, enter the whole of column d.", "shown", '{"do": "go", "source": "column d"}', "column d")
check("an order after a question is an order", wish.do == "go" and wish.source == "column d", wish)
wish, _ = read_as("Tell me whenever it turns up, for half an hour, no more, and leave it alone.", "shown", '{"do": "go", "each": "tell", "seconds": 1800}', "half an hour", "SCREEN")
check("a length of time is no list of entries", wish.each == "tell" and not wish.source, wish)
wish, _ = read_as("I did that badly, I'd better demonstrate it one more time.", "shown", '{"do": "edit", "op": "redo"}', "NONE")
check("an offer to show it once more presses nothing", wish.do == "edit", wish)
wish, _ = read_as("Do it one time and don't hurry.", "shown", '{"do": "go", "times": 1, "speed": 0.5}')
check("a pace given in another field counts", wish.faster is not None and wish.faster < 1, wish)

# -- an exchange that goes on (live, 26 December): a correction, a short follow-up, the same thing asked for again, a transcript without words --
class Desk(Scripted):
    """Answers by what it is asked: the area, what a sentence is for, and in turn what it does."""
    def __init__(self, script, area="typing", act="command"):
        super().__init__(script)
        self.area, self.act = area, act
    def write_text(self, messages, **k):
        p = messages[-1]["content"]
        self.asked.append(p)
        return self.area if "areas" in str(messages[0]["content"])[:80] else f"{self.act} | that | none"


def desk(script, area="typing", act="command", results=()):
    ran, results = [], list(results)
    a = ag.Agent(Desk(script, area, act), N(ask=lambda q: True, last_answer="yes"), 6, None, "", None)
    a._run_tool = lambda call: (ran.append((call.name, dict(call.arguments))), results.pop(0) if results else ag.ToolResult("Done.", status="verified"))[1]
    a.awareness = N(command=lambda *x: None, context=lambda *x: "", observed=lambda *x: None, heard=lambda *x: None)
    a._plan = lambda text: None
    objective.RECORD.clear()
    return a, ran


def says(a, said):
    out = []
    with redirect_stdout(io.StringIO()):
        a.handle(said, out.append)
    return " ".join(out).replace(", sir", "")


TYPE = lambda text: [ToolCall("type_in_app", {"app": "TextEdit", "text": text})]
WIPE = [ToolCall("delete_typed_text", {"whole_box": True})]
CANT = lambda: ag.ToolResult("I can't see what is in that box.", status="failed")

a, ran = desk([TYPE("room 41"), "Sorry about that. I will put that right.", TYPE("room 14")])
says(a, "I need my room number in that box.")
a.brain.act = "correct"
said = says(a, "That's not the number, it should be 14.")
check("a correction it promises to carry out is carried out", [r[1]["text"] for r in ran] == ["room 41", "room 14"] and "will" not in said, (ran, said))
a, ran = desk([TYPE("room 41"), "Sorry, I'll fix that.", "I'll fix that."])
says(a, "I need my room number in that box.")
a.brain.act = "correct"
said = says(a, "That's not the number I gave you.")
check("and when it can't be, no promise is left standing", len(ran) == 1 and said and not re.search(r"I'll|I will", said), (ran, said))
a, ran = desk([TYPE("room 41"), "Okay, I won't."])
says(a, "I need my room number in that box.")
a.brain.act = "refuse"
said = says(a, "Don't type anything else in there.")
check("being told not to is no promise to act", len(ran) == 1 and not a.brain.forced, (ran, said))

for said, follow in (("I need my name in that box.", "Erase."), ("I need my name in that box.", "Delete."), ("I need my name in that box.", "Yes, do that now.")):
    a, ran = desk([TYPE("Robin"), "Okay."])
    says(a, said)
    a.brain.area = "chat"
    with redirect_stdout(io.StringIO()):
        a._tools_for(follow)
    check(f"a short follow-up stays with what it follows: {follow!r}", (a.last_areas == ["typing"]) == (follow != "Erase."), a.last_areas)   # "erase": no such tool there, so the model's word stands
check("nor is a bare order taken for trouble with the Mac or for another area's", all(router.continues(x, ["typing"], [y]) for x, y in (("Delete.", "trouble"), ("Delete it all.", "messages"))))
check("one that names another area's thing is that area's", not router.continues("Delete the snippet about rent.", ["files"], ["typing"]))
for follow, area in (("Thank you so much.", "chat"), ("Remember that for me.", "memory"), ("What time is it?", "chat"), ("Tell me something funny.", "chat")):
    a, ran = desk([TYPE("Robin")])
    says(a, "I need my name in that box.")
    a.brain.area = area
    with redirect_stdout(io.StringIO()):
        a._tools_for(follow)
    check(f"one of its own doesn't: {follow!r}", a.last_areas == [area], a.last_areas)

a, ran = desk([WIPE, WIPE, "I can't see it."], results=[CANT(), CANT()])
said = says(a, "Clear out that box for me.")
check("within one request a call that failed isn't made again", len(ran) == 1, ran)
check("and what is said is no note to the model", "Not run again" not in said and said, said)
a.brain.script = [WIPE]
says(a, "Delete everything in the box.")
check("asked for again by the user it gets a fresh try", len(ran) == 2, ran)
a.brain.script, a.brain.act = [WIPE, "I can't see it."], "correct"
a._run_tool = lambda call: (ran.append((call.name, {})), CANT())[1]
a.brain.script = [WIPE, WIPE, WIPE, "I can't see it."]
says(a, "Empty that text box.")
check("one, not several", len(ran) == 3, ran)

objective.RECORD.clear(); objective.done("Put 41 there.", "", "type_in_app", {"text": "41"}, "verified", "Done.", 1); objective.disown_last()
check("a call the user called wrong isn't repeated for the correction, and the correction is passed on", "it is 14" in (objective.failed_before("type_in_app", {"text": "41"}, "No, it is 14.", 2, True) or ""))
for heard_ in ("!", "...", " ?! "):
    check(f"a transcript without a word is nothing heard: {heard_!r}", conversation.is_noise(heard_, 0.0))
    a, ran = desk(["What is it?"])
    check("nor does it reach the model", says(a, heard_) == "" and not a.brain.asked and len(a.brain.script) == 1, a.brain.asked)
check("a word in any script or a number is no such thing", not conversation.is_noise("14", 0.0) and not conversation.is_noise("Été.", 0.0))

# -- the line about where the time went --
with redirect_stdout(io.StringIO()):
    check("outside a request nothing is measured", stages.end() == "" and stages.at("tool") == "")
    stages.begin(0.6)
    with stages.part("demonstration"):
        stages.question()
        with stages.part("tool"):
            time.sleep(.02)
    stages.sound()
    line = stages.end()
check("one line, with the questions asked and no words", line.startswith("[stages] ") and "endpoint 0.60" in line and "demonstration 0.00 (1 question)" in line and re.search(r"tool 0\.(?:0[2-9]|[1-9])", line), line)

if __name__ == "__main__":
    print(f"{good} of {good + bad} right")
    sys.exit(bool(bad))
