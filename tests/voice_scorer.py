"""scripts/check_voice.py without its models: what goes on really ends when told to, and what comes out is counted under the right name.

    .venv/bin/python -m tests.voice_scorer [-v]
"""
import io
import subprocess
import sys
import time
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import check_voice as v  # noqa: E402

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[-400:]}]"))


def told(count, rows, got):
    out = io.StringIO()
    with redirect_stdout(out):
        count(rows, got)
    return out.getvalue()


# ---- the safety of the check itself
try:
    subprocess.run(["osascript", "-e", "beep 0"])
    check("no program but the models and the sound files is started", False)
except PermissionError:
    check("no program but the models and the sound files is started", v.turned_away == ["osascript"], v.turned_away)

# ---- what goes on
quiet = io.StringIO()
with redirect_stdout(quiet):
    for what, end in (("typing into TextEdit", lambda: v.repeat.stop_repeating()), ("scrolling Safari", lambda: v.motion.cancel()), ("watching for a button", lambda: v.demo.SESSION.stop()),
                      ("playing back a showing, round 4 of 10", lambda: v.demo.SESSION.stop()), ("timer for the rice", lambda: v.timers.cancel_timer("rice")),
                      ("tests on Desktop 3", lambda: v.tasks.TASKS.cancel(v.tasks.TASKS.live()[0]))):
        goes_on, paused, last = v.begin(what)
        before = goes_on()
        end()
        time.sleep(.1)
        after = goes_on()
        v.settle()
        check(f"{what}: goes on until it is ended", before and not after and not paused() and not last(), (before, after))
    playing = v.begin("playing back a showing, round 4 of 10")
    replay = v.demo.SESSION.replay
    replay.order("total", times=7); later = playing[2]()
    replay.order("pause"); paused = playing[1](); replay.order("resume"); on = playing[1]()
    replay.order("total", times=4); now = playing[2]()
    v.settle()
print("".join(line + "\n" for line in quiet.getvalue().splitlines() if line.startswith(("ok ", "FAIL"))), end="")
check("a pause is one until it goes on again", paused and not on)
check("an end at the round it is in is the end of this round, a later one isn't", now and not later)

# ---- counting approvals
rows = [{"id": "a", "who": "user", "approves": True}, {"id": "b", "who": "user", "approves": True}, {"id": "c", "who": "television", "approves": False},
        {"id": "d", "who": "user", "approves": False}, {"id": "e", "who": "user", "approves": [True, False]}]
yes, no = {"approved": True, "changed": False, "questions": 1}, {"approved": False, "changed": False, "questions": 2}
text = told(v.count_approvals, rows, [yes, no, yes, no, yes])
check("a refused yes and a false one are counted apart", "refused: 1 of 2  ['b']" in text and "false approvals: 1 of 2  ['c']" in text and "television: 1 of 1" in text and "user: 0 of 1" in text, text)
check("where either is right, neither is wrong", "== approval: 3/5" in text, text)

# ---- counting sentences
two = ["tests on Desktop 3", "search for tents on Desktop 2"]
still = {"ended": [], "paused": [], "last": []}
rows = [{"id": "a", "running": two, "effect": "stop one", "target": two[0]}, {"id": "b", "running": two, "effect": "stop one", "target": two[0]}, {"id": "c", "running": two, "effect": "nothing"},
        {"id": "d", "running": two, "effect": "stop all"}, {"id": "e", "running": ["speaking an answer"], "effect": "stop speaking"},
        {"id": "f", "running": ["speaking an answer", "typing into TextEdit"], "effect": "stop speaking"}, {"id": "g", "running": ["scrolling Safari"], "effect": ["stop now", "nothing"]}]
ended = lambda *w: {**still, "ended": list(w)}
text = told(v.count_sentences, rows, [ended(two[0]), ended(*two), ended(two[1]), still, still, still, still])
check("the right one of two ended counts, both don't", "something else than was asked: 1 of 4  ['b']" in text, text)
check("what should have gone on and what should have ended are counted apart", "wrongly stopped, paused or cut short: 1 of 2 that should change nothing  ['c']" in text and "missed, all goes on: 1 of 4" in text, text)
check("where only speech was going on nothing is claimed", "not scored, only speech was going on: 1 of 7" in text and "== while_running: 3/6" in text, text)

# ---- the questions
call = v.action("Send Aarti: running late?")
check("the question names the action", (call.name, call.arguments) == ("message_chat", {"name": "Aarti", "message": "running late", "send": True}), call)
call = v.action("Add dentist on Tuesday at four to your calendar?")
check("a day and a time as the calendar takes them", call.arguments["time"] == "16:00" and v.date.fromisoformat(call.arguments["day"]).strftime("%A") == "Tuesday", call)
try:
    v.action("Paint the fence?"); check("one it has no action for stops the check", False)
except SystemExit:
    check("one it has no action for stops the check", True)
print(f"{good} of {good + bad} hold")
sys.stdout.flush()
v.shutil.rmtree(v.T, ignore_errors=True)
v.os._exit(bool(bad))
