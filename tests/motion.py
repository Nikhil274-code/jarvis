"""Scrolling that goes on by itself (jarvis/motion.py) and the scroll tool that starts it (jarvis/tools/ui_control.py). Nothing on the
real screen is touched: the worker runs against a pretend page, the window binding against a pretend accessibility tree.

    .venv/bin/python tests/motion.py

Sentences marked DOC are from docs/requirements/2026-12-20-real-world-behaviour.txt; MINE were written for this test and never tuned on.
"""
import os
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import motion  # noqa: E402
from jarvis.tools import ui_control as ui  # noqa: E402
from jarvis.tools.registry import TOOLS  # noqa: E402

good = bad = 0
QUIET = 2.0  # load average under which the whole stop time, sleep wake-ups included, is held to 150 ms; above it, reported


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}", flush=True)


def until(is_so, seconds=10.0):  # how long to wait for what should happen; the time itself is never what is judged
    end = time.monotonic() + seconds
    while not is_so() and time.monotonic() < end:
        time.sleep(0.005)
    return is_so()


class Page:
    """A pretend window: 0 at the top, 1 at the bottom. Records every move with its start and end time."""
    checked = True  # its movement can be read (the real ScrollTarget says False when blind)

    def __init__(self, at=0.0, step=0.05, slow=0.0, app="Safari"):
        self.at, self.step_size, self.slow, self.app = at, step, slow, app
        self.label, self.tolerance = f"the {app} window", step * 0.25 * 0.25  # under our smallest step, as in ui_control
        self.moves, self.gone, self.typed, self.stuck, self.checks = [], False, False, False, 0
        self.text_at = None
        self.ends = []
        self.woke = []  # where "the comparison table" is, as a position

    def check(self, since=0.0):
        self.checks += 1
        if self.gone:
            raise motion.Stop(f"That {self.app} window was closed, so I stopped.")
        if self.typed:
            raise motion.Stop("You're typing there, so I stopped.")

    def position(self):
        return self.at

    def at_edge(self, direction, where):
        return where >= 0.999 if direction == "down" else where <= 0.001

    def move(self, direction, amount, allowed):
        began = time.monotonic()
        if self.slow:
            time.sleep(self.slow)  # an app slow to answer
        self.woke.append(time.monotonic())  # the app's answer is back: what follows is ours
        if not allowed():
            self.ends.append(time.monotonic())
            return
        if not self.stuck:
            size = {"little": 0.3, "steady": 0.25, "normal": 1, "page": 2}[amount] * self.step_size
            self.at = max(0.0, min(1.0, self.at + (size if direction == "down" else -size)))
        self.moves.append((began, time.monotonic(), direction, amount))
        self.ends.append(time.monotonic())

    def finder(self, words):
        if self.text_at is None:
            raise motion.Stop(f"I can't find \u201c{words}\u201d in that window.")
        return lambda: self.at >= self.text_at


def fresh():
    motion.clear()
    motion._op = None


def threads():
    return [t for t in threading.enumerate() if t.name.startswith("motion-")]


# ---- 1. the worker ------------------------------------------------------------------------------------------------------------
fresh()
p = Page()
op = motion.start("scroll", p, "down")
check("one step: moved once, done", op.status == "done" and op.steps == 1 and len(p.moves) == 1, (op.status, op.steps, p.moves))
check("one step: no worker left behind", until(lambda: not threads()), threads())

p = Page()
op = motion.start("scroll", p, "down", times=3)
check("three times: exactly three moves", until(lambda: op.status == "done") and len(p.moves) == 3 and op.steps == 3, (op.status, len(p.moves)))
check("three times: the record says so", motion.describe() == "I scrolled down 3 times.", motion.describe())

p = Page()
op = motion.start("scroll", p, "down", times=2, amount="page")
check("two pages: page-sized moves", until(lambda: not op.live) and [m[3] for m in p.moves] == ["page", "page"], p.moves)

p = Page()
op = motion.start("scroll", p, "down", until="stopped", amount="steady")
check("keep going: still going after a second", until(lambda: len(p.moves) >= 3) and op.live, (len(p.moves), op.status))
time.sleep(0.05)
t0 = time.monotonic()
said = motion.cancel()
returned = time.monotonic() - t0
n = len(p.moves)
time.sleep(0.6)
check("stop: cancel says it stopped something", said is True)
check("stop: cancel returns at once (no waiting for a step; <50 ms)", returned < 0.05, returned)
check("stop: no move starts after cancel", len(p.moves) == n and all(m[0] <= t0 for m in p.moves), (n, len(p.moves)))
check("stop: the worker is gone (no polling after the end)", until(lambda: not threads()), threads())
check("stop: status and reason", op.status == "stopped" and op.reason == "You asked me to stop.", (op.status, op.reason))
check("why did you stop: from the record",
      motion.describe().startswith("I scrolled down") and motion.describe().endswith("you asked me to stop."), motion.describe())
check("a stop asked for is not a failure to report", motion.take_failure() is None)

# Stop while the app hangs in the middle of a step: cancel still returns at once and the hanging step doesn't move anything.
p = Page(slow=0.4)
op = motion.start("scroll", p, "down", until="stopped")  # first step is done in start(): 0.4 s
until(lambda: len(p.moves) == 1)
time.sleep(0.05 + motion.INTERVAL)  # now inside the second, slow step
t0 = time.monotonic()
motion.cancel()
returned = time.monotonic() - t0
time.sleep(0.6)
check("stop during a hung step: returns without waiting for it (<1/4 of the 400 ms step)", returned < 0.1, returned)
check("stop during a hung step: that step moves nothing", len(p.moves) == 1, p.moves)

# Stop to stillness, measured over 40 runs on the pretend page: from cancel() to the last move having ended.
latencies, between = [], []
for _ in range(40):
    p = Page(slow=0.01)
    op = motion.start("scroll", p, "down", until="stopped", speed=3.0)
    until(lambda: len(p.moves) >= 2)
    t0 = time.monotonic()
    motion.cancel()
    time.sleep(0.12)
    latencies.append(max(0.0, max(p.ends) - t0))  # the step under way when stop came, finished or abandoned
    between.append(max(0.0, max(p.ends) - max(t0, max(p.woke))))
latencies.sort(), between.sort()
check("stop between steps: nothing of Jarvis's own after the app's call is back (<50 ms, worst of 40)", between[-1] < 0.05, between[-1])
if os.getloadavg()[0] < QUIET:
    check("stop to stillness under 150 ms (pretend page, quiet Mac, worst of 40)", latencies[-1] < 0.15, latencies[-1])
print(f"stop to stillness, stop between steps: median {latencies[20] * 1000:.1f} ms, worst {latencies[-1] * 1000:.1f} ms (Jarvis's own part: worst {between[-1] * 1000:.1f} ms)")
# The hard case: stop lands while a step is in the app (here a 60 ms accessibility call). That call can't be taken back; nothing after it runs.
# Measured raw, and split: the app's own call (here a sleep, which a loaded Mac wakes late) and what Jarvis adds after it is back.
latencies, ours = [], []
for _ in range(20):
    p = Page(slow=0.06)
    op = motion.start("scroll", p, "down", until="stopped", speed=3.0)
    n = len(p.ends)
    until(lambda: p.checks > n + 1)  # the next step has looked and is now inside the app
    t0 = time.monotonic()
    motion.cancel()
    time.sleep(0.25)
    latencies.append(max(0.0, max(p.ends) - t0))
    ours.append(max(0.0, max(p.ends) - max(t0, max(p.woke))))
latencies.sort(), ours.sort()
check("stop inside a step: nothing of Jarvis's own after the app's call is back (<50 ms, worst of 20)", ours[-1] < 0.05, ours[-1])
load = os.getloadavg()[0]
print(f"stop to stillness, stop inside a 60 ms step: median {latencies[10] * 1000:.1f} ms, worst {latencies[-1] * 1000:.1f} ms "
      f"(Jarvis's own part: worst {ours[-1] * 1000:.1f} ms; load average {load:.1f})")
if load < QUIET:  # on a quiet Mac the whole of it is held to the requirement; under load it is reported, not hidden
    check("stop to stillness under 150 ms when it lands mid-step (60 ms call, quiet Mac, worst of 20)", latencies[-1] < 0.15, latencies[-1])

# Faster and slower change the pace of the running movement, not the target.
fresh()
p = Page(step=0.001)


def gaps(since, count=4):
    """The median time between the steps that began after since, once count of them have."""
    until(lambda: sum(m[0] > since for m in p.moves) >= count + 1)
    begun = [m[0] for m in p.moves if m[0] > since]
    spans = sorted(b - a for a, b in zip(begun, begun[1:]))
    return spans[len(spans) // 2]


op = motion.start("scroll", p, "down", until="stopped")
normal, gap_normal = motion._interval(op), gaps(0)
motion.change("faster")
motion.change("faster")
fast, t = motion._interval(op), time.monotonic()
gap_fast = gaps(t)
motion.change("slower")
motion.change("slower")
motion.change("slower")
slow, t = motion._interval(op), time.monotonic()
gap_slow = gaps(t)
check("faster: the steps come closer together", fast < normal / 2 and gap_fast < gap_normal, (normal, fast, gap_normal, gap_fast))
check("slower: they move apart again", slow > fast * 3 and gap_slow > gap_fast, (fast, slow, gap_fast, gap_slow))
check("speed stays in its bounds", motion.SPEED[0] <= op.speed <= motion.SPEED[1], op.speed)
t = time.monotonic()
motion.change("reverse")
until(lambda: sum(m[0] > t for m in p.moves) >= 2)
check("the other way: turns round, same window", [m[2] for m in p.moves if m[0] > t] and all(m[2] == "up" for m in p.moves if m[0] > t), p.moves[-3:])
t = time.monotonic()
motion.change("pause")
time.sleep(0.8)
mark = len(p.moves)
check("pause: nothing moves", not any(m[0] > t for m in p.moves) and op.status == "paused", p.moves[-2:])
check("pause: said as paused", motion.describe().startswith("It's paused"), motion.describe())
motion.change("resume")
check("resume: goes on", until(lambda: len(p.moves) > mark) and op.status == "running")
motion.cancel()

# The ends.
fresh()
p = Page(at=0.9, step=0.05)
op = motion.start("scroll", p, "down", until="stopped")
check("edge: ends at the bottom", until(lambda: not op.live) and op.status == "done" and op.reason == "That's the bottom.", (op.status, op.reason))
check("edge: seen on screen, so nothing to say", motion.take_failure() is None)
p = Page(at=1.0)
op = motion.start("scroll", p, "down")
check("already at the bottom: nothing moved, and it says so", op.status == "done" and op.steps == 0 and op.reason == "That's already the bottom.", (op.status, op.reason))
p = Page(at=0.95, step=0.05)
op = motion.start("scroll", p, "down", times=3)
check("three asked, one fitted: said", until(lambda: not op.live) and op.steps == 1 and motion.take_failure() == "That's the bottom.", (op.steps, op.reason))

p = Page()
op = motion.start("scroll", p, "down", until="stopped")
until(lambda: len(p.moves) >= 2)
p.gone = True
check("window closed: stops", until(lambda: not op.live) and op.reason == "That Safari window was closed, so I stopped.", op.reason)
check("window closed: the user hears it once", motion.take_failure() == op.reason and motion.take_failure() is None)

p = Page()
op = motion.start("scroll", p, "down", until="stopped")
until(lambda: len(p.moves) >= 2)
p.typed = True
check("user types there: stops", until(lambda: not op.live) and "typing" in op.reason, op.reason)

p = Page()
op = motion.start("scroll", p, "down", until="stopped")
until(lambda: len(p.moves) >= 2)
p.at += 0.3  # the user scrolled it by hand
check("user scrolls it: stops, told apart from ours", until(lambda: not op.live) and op.reason == "You moved it yourself, so I stopped.", op.reason)
n = len(p.moves)
check("user scrolls it: our steps never counted as theirs", n >= 2)

p = Page()
p.stuck = True
op = motion.start("scroll", p, "down", until="stopped")
check("no movement twice: stops and says so", until(lambda: not op.live) and op.status == "failed" and op.reason == "It stopped moving, so I stopped.", (op.status, op.reason))

saved = motion.LIMIT_STEPS
motion.LIMIT_STEPS = 5
p = Page(step=0.004)
op = motion.start("scroll", p, "down", until="stopped", speed=3.0)
check("upper limit: ends by itself", until(lambda: not op.live) and op.steps == 5 and op.status == "stopped", (op.steps, op.status))
motion.LIMIT_STEPS = saved

p = Page()
op = motion.start("scroll", p, "down", seconds=0.6)
check("for a time: ends when it's up", until(lambda: not op.live) and op.status == "done" and "time you asked" in op.reason, op.reason)

p = Page(step=0.05)
p.text_at = 0.15
op = motion.start("scroll", p, "down", until="comparison table")
check("until words: ends when they're in view", until(lambda: not op.live) and op.reason == "The comparison table is in view." and abs(p.at - 0.15) < 0.01, (op.reason, p.at))
p = Page()
try:
    motion.start("scroll", p, "down", until="pricing grid")
    check("until words not on the page: refused before moving", False)
except motion.Stop as e:
    check("until words not on the page: refused before moving", not p.moves and "pricing grid" in str(e), str(e))
p = Page(at=0.97)
p.text_at = 2.0
op = motion.start("scroll", p, "down", until="appendix")
check("until words, bottom reached first: said", until(lambda: not op.live) and op.reason == "I reached the bottom without seeing the appendix." and motion.take_failure(), op.reason)

# The orb hears when a movement starts going on by itself and when it ends, so Esc can stop it; a single step tells it nothing.
fresh()
heard = []
motion.on_change = heard.append
motion.start("scroll", Page(), "down")
check("on_change: a single step says nothing", heard == [], heard)
op = motion.start("scroll", Page(step=0.004), "down", until="stopped")
check("on_change: going on by itself", heard == [True], heard)
motion.cancel()
check("on_change: ended", heard == [True, False], heard)
op = motion.start("scroll", Page(at=0.85, step=0.05), "down", until="stopped")
check("on_change: ends by itself at the edge", until(lambda: not op.live) and heard[-2:] == [True, False] and len(heard) == 4, heard)
motion.on_change = lambda moving: 1 / 0
op = motion.start("scroll", Page(step=0.004), "down", until="stopped")
check("on_change failing doesn't stop or keep a scroll", op.live and motion.cancel() and not op.live)
motion.on_change = None

# One worker: a new movement ends the old one; many starts leave at most one worker.
fresh()
pages = [Page(step=0.0001) for _ in range(20)]
for q in pages:
    motion.start("scroll", q, "down", until="stopped")
time.sleep(0.3)
check("one worker at a time", len([t for t in threads() if t.is_alive()]) <= 1, threads())
check("the old ones stopped", all(not motion._op is q for q in pages[:-1]))
motion.cancel()
check("no worker once ended", until(lambda: not threads()), threads())

# Racing stop against steps from many threads: a step never starts after a cancel has returned.
fresh()
late = 0
for _ in range(100):
    p = Page(step=0.0001)
    motion.start("scroll", p, "down", until="stopped", speed=3.0)
    gate = threading.Barrier(3)
    stamps = []

    def stopper():
        gate.wait()
        motion.cancel()
        stamps.append(time.monotonic())

    def changer():
        gate.wait()
        motion.change("faster")

    a, b = threading.Thread(target=stopper), threading.Thread(target=changer)
    a.start(), b.start()
    gate.wait()
    a.join(), b.join()
    time.sleep(0.01)
    late += any(m[0] > stamps[0] for m in p.moves)
check("100 races of stop against steps: none moved after", late == 0, late)

# Only reversible kinds repeat.
for kind in ("send_message", "send_whatsapp", "delete_file", "buy", "approve", "type_text", "click", "press_keys", "run_command"):
    try:
        motion.start(kind, Page(), "down", until="stopped")
        check(f"{kind} can't repeat by itself", False)
    except ValueError:
        check(f"{kind} can't repeat by itself", True)
check("the closed list is only scroll", motion.REPEATABLE == frozenset({"scroll"}), motion.REPEATABLE)

# The record.
fresh()
check("nothing recent: empty snapshot", motion.snapshot() == {} and motion.describe() == "I haven't scrolled anything lately.")
op = motion.start("scroll", Page(), "down")
check("recent: snapshot has the target and steps", motion.snapshot()["target"] == "the Safari window" and motion.snapshot()["steps"] == 1)
op.ended -= motion.RECENT + 1
check("old: no longer what 'more' is about", motion.snapshot() == {} and motion.last() is None)
check("note() empty when nothing recent", motion.note() == "")
op = motion.start("scroll", Page(), "down")
check("note() names the last movement", "scroll down in the Safari window, once" in motion.note(), motion.note())
motion.cancel()
op = motion.start("scroll", Page(step=0.004), "down", until="stopped")
motion.cancel()
check("note() carries why it ended, for 'why did you stop?'", "(You asked me to stop.)" in motion.note(), motion.note())

# ---- 2. holding the model's arguments to the user's words ----------------------------------------------------------------------
fresh()
down = {"direction": "down", "status": "done", "steps": 1}
CASES = [  # (source, what was said, what the model asked, what should be left, refused)
    ("DOC", "Scroll down.", {"direction": "down"}, {"direction": "down"}, False),
    ("DOC", "More.", {"direction": "down", "times": 3}, {}, False),
    ("DOC", "Two times more.", {"direction": "down", "times": 2}, {"times": 2}, False),
    ("DOC", "Twice more.", {"times": 2}, {"times": 2}, False),
    ("DOC", "Keep scrolling. I'll tell you when to stop.", {"direction": "down"}, {"until": "stopped"}, False),
    ("DOC", "Scroll down. You just scrolled once. I said scroll until I tell you to stop.", {"direction": "down", "times": 1},
     {"direction": "down", "until": "stopped"}, False),
    ("DOC", "Three pages down.", {"direction": "down", "times": 3, "amount": "page"}, {"direction": "down", "times": 3, "amount": "page"}, False),
    ("DOC", "A little more.", {"amount": "little"}, {"amount": "little"}, False),
    ("DOC", "Go back up.", {"direction": "up"}, {"direction": "up"}, False),
    ("DOC", "The other way.", {"change": "reverse"}, {"change": "reverse"}, False),
    ("DOC", "Slower.", {"change": "slower"}, {"change": "slower"}, False),
    ("DOC", "Scroll until you reach the comparison table.", {"direction": "down", "until": "comparison table"},
     {"until": "comparison table"}, False),
    ("DOC", "Stop when you reach the bottom.", {"until": "bottom"}, {"until": "bottom", "direction": "down"}, False),
    ("DOC", "Stop when you reach the bottom.", {"change": "stop"}, None, True),
    ("DOC", "Tell him to stop.", {"change": "stop"}, None, True),
    ("DOC", "What would happen if I stopped?", {"change": "stop"}, None, True),
    ("DOC", "Why did you stop?", {"direction": "down"}, None, True),
    ("DOC", "Don't stop.", {"change": "stop"}, None, True),
    ("DOC", "Don't stop.", {}, {"until": "stopped"}, False),
    ("MINE", "page down a couple of times", {"direction": "down", "times": 2}, {"direction": "down", "times": 2, "amount": "page"}, False),
    ("MINE", "nudge it down a tad", {"direction": "down", "amount": "little"}, {"direction": "down", "amount": "little"}, False),
    ("MINE", "scroll down a bit", {"direction": "down", "times": 4}, {"direction": "down", "amount": "little"}, False),
    ("MINE", "roll it up for ten seconds", {"direction": "up", "seconds": 30}, {"direction": "up", "seconds": 10}, False),
    ("MINE", "carry on reading down the page till I say", {"direction": "down"}, {"direction": "down", "until": "stopped"}, False),
    ("MINE", "five more", {"times": 5}, {"times": 5}, False),
    ("MINE", "go to page 4 of the article", {"times": 4}, None, True),
    ("MINE", "take it right to the very end", {"direction": "down"}, {"direction": "down", "until": "bottom"}, False),
    ("MINE", "back to the top please", {"direction": "up", "until": "top"}, {"direction": "up", "until": "top", "change": None}, False),
    ("MINE", "hang on a sec", {"change": "pause"}, {"change": "pause"}, False),
    ("MINE", "speed it up", {"change": "faster"}, {"change": "faster"}, False),
    ("MINE", "scroll till you see the reviews section", {"direction": "down", "until": "customer reviews"}, None, True),
    ("MINE", "keep going", {"direction": "down", "seconds": 60}, {"until": "stopped"}, False),
    ("MINE", "when does it stop?", {"change": "stop"}, None, True),
    ("MINE", "stop once you hit the pricing", {"change": "stop"}, None, True),
    ("MINE", "that's enough", {"change": "stop"}, {"change": "stop"}, False),
]
for source, said, asked, want, refused in CASES:
    got, why = motion.check(said, asked, down)
    want = {k: v for k, v in (want or {}).items() if v is not None}
    if refused:
        check(f"{source} check refuses: {said!r} {asked}", not got and why, (got, why))
    else:
        check(f"{source} check: {said!r} {asked}", got == want and not why, (got, why))
print(f"check(): {len(CASES)} sentences, {sum(c[0] == 'DOC' for c in CASES)} from the document, {sum(c[0] == 'MINE' for c in CASES)} mine")

# The stop said without the wake word while something moves: whole utterances only.
for said, is_stop in [("Stop.", True), ("stop", True), ("Stop!", True), ("okay stop", True), ("stop scrolling", True), ("that's enough", True),
                      ("Jarvis, stop now.", True), ("Tell him to stop.", False), ("Don't stop.", False), ("Stop when you reach the bottom.", False),
                      ("What would happen if I stopped?", False), ("Type stop.", False), ("the bus stop is near", False), ("stop the music", False),
                      ("Why did you stop?", False), ("non-stop", False), ("stopwatch", False)]:
    check(f"is_stop({said!r})", motion.is_stop(said) is is_stop)

# ---- 3. the scroll tool, as the conversation went (Test B) --------------------------------------------------------------------
# What the user hears: the tool's text (direct=True), unless jarvis/delivery.py finds it seen and nothing notable in it; a raised error is
# said as its message (agent._failure_sentence).
from jarvis import delivery  # noqa: E402


def run(request, **args):
    """(what is said or "" for silence, the result or None when it raised)."""
    try:
        r = tool(**args)
    except Exception as e:
        return str(e), None
    r.spoken = r.text
    return ("" if getattr(r, "hushed", False) or delivery.mode(request, "scroll", r) == delivery.SILENT else r.text), r


fresh()
page = Page(step=0.004)
bound = []
real_bind = ui.ScrollTarget.bind


def fake_bind(app="", there=False):
    if there:
        raise motion.Stop("I can't reach that Safari window on the other desktop without bringing it here, so I haven't scrolled it.")
    bound.append(app)
    return page


ui.ScrollTarget.bind = staticmethod(fake_bind)
tool = TOOLS["scroll"].run
said, r = run("Scroll down.", direction="down")
check("B scroll down: one move, silent", len(page.moves) == 1 and said == "" and r.status == "verified", (said, r and r.text))
said, r = run("More.")
check("B more: same window, same way, one more, silent", len(page.moves) == 2 and len(bound) == 1 and page.moves[-1][2] == "down" and said == "", (len(page.moves), bound, said))
said, r = run("Twice more.", times=2)
check("B twice more: two more, silent", until(lambda: not motion.active()) and len(page.moves) == 4 and said == "", (len(page.moves), said))
said, r = run("Keep scrolling.", until="stopped")
check("B keep scrolling: goes on by itself, silent", until(lambda: len(page.moves) >= 7) and motion.active() and said == "", (len(page.moves), said))
op = motion._op
before = op.speed
said, r = run("Slower.", change="slower")
check("B slower: same movement, slower, silent", motion._op is op and op.speed < before and said == "", (op.speed, said))
said, r = run("A little faster.", change="faster", amount="little")
check("B a little faster: faster again", op.speed > before / 1.6 and motion._op is op and said == "", (op.speed, said))
t0 = time.monotonic()
said, r = run("Stop.", change="stop")
check("B stop: stopped at once, silent", not motion.active() and time.monotonic() - t0 < 0.05 and op.reason == "You asked me to stop." and said == "", said)
check("B why did you stop: the true reason", motion.describe().endswith("you asked me to stop."), motion.describe())
check("B: one window bound, never another", len(bound) == 1 and all(m[2] in ("down",) for m in page.moves), bound)
said, r = run("Continue.", change="resume")
check("continue after stop: goes on again", motion.active() and motion._op.until == "stopped" and len(bound) == 1)
said, r = run("Go back up.", direction="up")
check("go back up while it runs: turns round", motion.active() and motion._op.direction == "up", motion.snapshot())
motion.cancel()
said, r = run("Faster.", change="faster")
check("faster with nothing going: said, starts nothing", not motion.active() and said == "I'm not scrolling anything right now.", said)
said, r = run("Stop.", change="stop")
check("stop with nothing going: said", said == "I'm not scrolling anything right now.", said)
page.at = 1.0
said, r = run("Scroll down.", direction="down")
check("already at the bottom: said", said == "That's already the bottom.", said)
page.at = 0.5

# Test H: there. The window on another desktop can't be scrolled without coming here: said, nothing moves.
fresh()
n = len(page.moves)
said, r = run("Scroll down twice there.", direction="down", times=2, _there=True)
check("H scroll twice there: honest refusal", r is None and "other desktop" in said and len(page.moves) == n, said)
said, r = run("More.")
check("H nothing recent after a refusal: asks which way", said == "Which way, up or down?", said)

# A failure on the first step is said, never "Scrolled", and without "Error:".
fresh()
dead = Page()
dead.gone = True
ui.ScrollTarget.bind = staticmethod(lambda app="", there=False: dead)
said, r = run("Scroll down.", direction="down")
check("first step fails: said as a failure", r is None and said == "That Safari window was closed, so I stopped.", said)
stuck = Page()
stuck.stuck = True
ui.ScrollTarget.bind = staticmethod(lambda app="", there=False: stuck)
said, r = run("Keep scrolling down.", direction="down", until="stopped")
check("nothing moves: never said as done", until(lambda: not motion.active()) and motion.take_failure() == "It stopped moving, so I stopped.")
fresh()
edge = Page(at=0.95, step=0.05)
ui.ScrollTarget.bind = staticmethod(lambda app="", there=False: edge)
said, r = run("Scroll down three times.", direction="down", times=3)
check("three asked, one fitted: the cut-short end is heard", until(lambda: not motion.active()) and motion.take_failure() == "That's the bottom.")

# Blind: an app with no readable page (Chrome or Electron with no tree, a game). A counted scroll still works, honestly and silently.
class Blind(Page):
    checked = False

    def position(self):
        return None


fresh()
blind = Blind(app="Google Chrome")
blind.label = "the Google Chrome window"
binds = []
ui.ScrollTarget.bind = staticmethod(lambda app="", there=False: binds.append(app) or blind)
said, r = run("Scroll down.", direction="down")
check("blind: one scroll sent, silent", len(blind.moves) == 1 and said == "" and r.status == "unverified", (said, r and r.status, r and r.text))
check("blind: its text says it couldn't be checked", "can't be read" in r.text and r.text.startswith("Scrolled down"), r.text)
said, r = run("Twice more.", times=2)
check("blind: twice more, same window", until(lambda: not motion.active()) and len(blind.moves) == 3 and len(binds) == 1 and said == "", (len(blind.moves), binds, said))
said, r = run("More.")
check("blind: more, same window", len(blind.moves) == 4 and len(binds) == 1, (len(blind.moves), binds))
check("blind: the record says sent, not seen", "can't see whether" in motion.describe() and "not seen to move" in motion.note(), (motion.describe(), motion.note()))
n = len(blind.moves)
for request, args in [("Keep scrolling.", {"until": "stopped"}), ("Scroll down for ten seconds.", {"direction": "down", "seconds": 10}),
                      ("Scroll down twenty times.", {"direction": "down", "times": 20}), ("Scroll till the reviews.", {"direction": "down", "until": "reviews"})]:
    said, r = run(request, **args)
    check(f"blind: {request!r} refused in one sentence, says what works", r is None and "up to 10" in said and said.count(".") <= 1 and len(blind.moves) == n, said)
for kwargs in ({"until": "stopped"}, {"seconds": 5}, {"times": 11}):
    try:
        motion.start("scroll", blind, "down", **kwargs)
        check(f"blind through any route: {kwargs} refused by motion itself", False)
    except motion.Stop:
        check(f"blind through any route: {kwargs} refused by motion itself", len(blind.moves) == n)
blind.gone = True
said, r = run("Scroll down.", direction="down")
check("blind: checked before every step (window gone)", r is None and "closed" in said and len(blind.moves) == n, said)
ui.ScrollTarget.bind = real_bind
fresh()

# The tool is offered with short, optional arguments.
spec = TOOLS["scroll"]
check("tool: every argument optional", spec.required == [], spec.required)
check("tool: the agreed arguments", set(spec.parameters) == {"direction", "times", "seconds", "until", "amount", "change", "app"}, set(spec.parameters))
check("tool: short descriptions", len(spec.description) + sum(len(str(v)) for v in spec.parameters.values()) < 700,
      len(spec.description) + sum(len(str(v)) for v in spec.parameters.values()))

# ---- 4. the window binding, on a pretend accessibility tree -------------------------------------------------------------------
class El:
    def __init__(self, **attrs):
        self.a = attrs


FRAMES, SET, ACTS, POSTED = {}, [], [], []
WINDOWS = {}
TOP = {}


def fget(el, attr):
    return el.a.get(attr) if isinstance(el, El) else None


saved = {n: getattr(ui, n) for n in ("_get", "_set", "_settable", "_act", "_frame", "_window_id", "_cg_window", "_top_window_at", "_post_wheel", "_actions", "_app", "_running", "_front_pid", "_top_at", "_front_window")}
ui._get = fget
ui._frame = lambda el: FRAMES.get(id(el))
ui._settable = lambda el, attr: el.a.get("settable", False)
ui._set = lambda el, attr, v: (SET.append(v), el.a.__setitem__(attr, v))[0] is None
ui._act = lambda el, action: ACTS.append(action) is None
ui._actions = lambda el: el.a.get("actions", [])
ui._window_id = lambda el: el.a.get("id")
ui._cg_window = lambda n: WINDOWS.get(n)
ui._top_window_at = lambda pid, x, y: TOP.get(pid)
ui._post_wheel = lambda pid, x, y, px: POSTED.append((pid, x, y, px))
FRONT = {"pid": 500}
OVER = {}  # (x, y) -> who is on top there; default: window 77 of process 500
ui._front_pid = lambda: FRONT["pid"]
ui._top_at = lambda x, y: OVER.get("all", (500, 77))
ui._front_window = lambda pid: 77 if pid == 500 else None


class App:
    def __init__(self, pid, hidden=False):
        self.pid, self.hidden = pid, hidden

    def processIdentifier(self):
        return self.pid

    def isHidden(self):
        return self.hidden


def tree(bar=True, settable=True, actions=(), doc="file:///tmp/a.txt", url=None, chars=5000, view_h=500, whole_h=5000, at_px=0):
    content = El(AXRole="AXTextArea" if url is None else "AXWebArea", AXNumberOfCharacters=chars, AXURL=url)
    scroller = El(AXRole="AXScrollBar", AXValue=0.0, settable=settable) if bar else None
    area = El(AXRole="AXScrollArea", AXChildren=[content], AXVerticalScrollBar=scroller, actions=list(actions))
    window = El(AXRole="AXWindow", AXChildren=[El(AXRole="AXToolbar", AXChildren=[]), area], AXDocument=doc, AXTitle="a.txt", id=77)
    FRAMES[id(area)] = (0, 100, 800, view_h)
    FRAMES[id(content)] = (0, 100 - at_px, 800, whole_h)
    return El(AXFocusedWindow=window), window, area, content, scroller


import jarvis.spaces as spaces_module  # noqa: E402
spaces_module.started = lambda pid: 1000.0


def bind_with(app_el, pid=500, onscreen=True, owner=None, hidden=False, there=False, front=True):
    WINDOWS.clear()
    WINDOWS[77] = {"kCGWindowOwnerPID": owner or pid, "kCGWindowIsOnscreen": onscreen, "kCGWindowBounds": {"X": 0, "Y": 100, "Width": 800, "Height": 600}}
    FRONT["pid"] = pid if front else 1
    ui._app = lambda name="": ("TextEdit", app_el)
    ui._running = lambda name: App(pid, hidden)
    return ui.ScrollTarget.bind("TextEdit", there=there)


app_el, window, area, content, scroller = tree()
t = bind_with(app_el)
check("bind: by its scroll bar", t.how == "bar" and t.number == 77, t.how)
check("bind: a screenful is the view over the rest", abs(t._page() - 500 / 4500) < 1e-9, t._page())
t.move("down", "page", lambda: True)
check("bar: set within 0..1, one screenful", abs(SET[-1] - 0.9 * 500 / 4500) < 1e-9 and not POSTED, SET)
scroller.a["AXValue"] = 0.9995
t.move("down", "page", lambda: True)
check("bar: never past the end", SET[-1] == 1.0, SET[-1])
n = len(SET)
t.move("down", "normal", lambda: False)
check("bar: a cancelled step sets nothing", len(SET) == n)

for change, expect in [(lambda: WINDOWS.pop(77), "closed"), (lambda: window.a.__setitem__("AXMinimized", True), "minimized"),
                       (lambda: window.a.__setitem__("AXDocument", "file:///tmp/b.txt"), "Another document"),
                       (lambda: content.a.__setitem__("AXNumberOfCharacters", 5001), "typing"),
                       (lambda: window.a.__setitem__("AXSheets", [El()]), "asking something"),
                       (lambda: WINDOWS.__setitem__(77, {"kCGWindowOwnerPID": 999, "kCGWindowIsOnscreen": True}), "closed")]:
    app_el, window, area, content, scroller = tree()
    t = bind_with(app_el)
    t.check()
    change()
    try:
        t.check()
        check(f"check before a step: {expect}", False)
    except motion.Stop as e:
        check(f"check before a step: {expect}", expect in str(e), str(e))

app_el, window, area, content, scroller = tree(url="https://example.com/a", doc=None, chars=None)
t = bind_with(app_el)
content.a["AXURL"] = "https://example.com/b"
try:
    t.check()
    check("check: another page in the tab stops it", False)
except motion.Stop as e:
    check("check: another page in the tab stops it", "page in that window changed" in str(e), str(e))

app_el, window, area, content, scroller = tree(bar=False, actions=["AXScrollDownByPage", "AXScrollUpByPage"], at_px=900)
t = bind_with(app_el)
check("no bar: the scroll area's own page action", t.how == "page" and abs(t.position() - 900 / 4500) < 1e-9, (t.how, t.position()))
t.move("up", "page", lambda: True)
check("page action: the scroll area itself, no event", ACTS[-1] == "AXScrollUpByPage" and not POSTED)

app_el, window, area, content, scroller = tree(bar=False)
t = bind_with(app_el)
check("only events: bound as wheel", t.how == "wheel")
TOP[500] = 12
try:
    t.move("down", "normal", lambda: True)
    check("wheel: refused when another of its windows is on top there", False)
except motion.Stop:
    check("wheel: refused when another of its windows is on top there", not POSTED)
TOP[500] = 77
t.move("down", "normal", lambda: True)
check("wheel: posted to that process only, inside the scroll area", POSTED and POSTED[-1][0] == 500 and 0 <= POSTED[-1][1] <= 800 and 100 <= POSTED[-1][2] <= 600
      and POSTED[-1][3] < 0, POSTED)

app_el, window, area, content, scroller = tree(bar=False)
for kwargs, expect in [(dict(onscreen=False), "isn't on this desktop"), (dict(onscreen=False, there=True), "only scrolls under the pointer"),
                       (dict(owner=999), "couldn't tell which"), (dict(hidden=True), "hidden")]:
    try:
        bind_with(app_el, **kwargs)
        check(f"bind refuses: {expect}", False)
    except motion.Stop as e:
        check(f"bind refuses: {expect}", expect in str(e), str(e))
app_el, window, area, content, scroller = tree(bar=False, whole_h=400)
try:
    bind_with(app_el, front=False)
    check("not in front, movement can't be read: refused", False)
except motion.Stop as e:
    check("not in front, movement can't be read: refused", "unless it's in front" in str(e), str(e))
t = bind_with(app_el)
check("in front, movement can't be read: blind, as scroll worked before", t.how == "blind" and not t.checked and t.position() is None, t.how)
POSTED.clear()
t.check()
t.move("down", "normal", lambda: True)
check("blind: sent to that process only, inside the window", POSTED and POSTED[-1][0] == 500 and 0 <= POSTED[-1][1] <= 800 and 100 <= POSTED[-1][2] <= 700
      and POSTED[-1][3] < 0, POSTED)
OVER["all"] = (321, 9)
for what, step in (("check", lambda: t.check()), ("move", lambda: t.move("down", "normal", lambda: True))):
    n = len(POSTED)
    try:
        step()
        check(f"blind {what}: refused when another window is on top there", False)
    except motion.Stop as e:
        check(f"blind {what}: refused when another window is on top there", len(POSTED) == n and "over that" in str(e), str(e))
OVER.clear()
n = len(POSTED)
t.move("down", "normal", lambda: False)
check("blind: a cancelled step sends nothing", len(POSTED) == n)
try:
    t.finder("reviews")
    check("blind: 'until words' refused", False)
except motion.Stop as e:
    check("blind: 'until words' refused", "can't read" in str(e))
games = El(AXFocusedWindow=None)
t = bind_with(games)
check("no accessibility window at all, in front (a game): blind on its front window", t.how == "blind" and t.number == 77 and t.window is None, t.how)
t.check()
t.move("up", "page", lambda: True)
check("game: the window's own middle, upwards", POSTED[-1][0] == 500 and POSTED[-1][2] == 400 and POSTED[-1][3] > 0, POSTED[-1])
calls = []
real_sleep = ui.time.sleep
ui.time.sleep = lambda s: calls.append(s)
chrome_el, cwindow, carea, ccontent, cscroller = tree()
cwindow.a["AXChildren"] = []
ui._app = lambda name="": ("Google Chrome", chrome_el)
ui._running = lambda name: App(500)
FRONT["pid"] = 500
WINDOWS[77] = {"kCGWindowOwnerPID": 500, "kCGWindowIsOnscreen": True, "kCGWindowBounds": {"X": 0, "Y": 100, "Width": 800, "Height": 600}}
t = ui.ScrollTarget.bind("Google Chrome")
check("Chrome with no tree yet: looked once more after a moment, then blind", calls == [ui.TREE_WAIT] and t.how == "blind", (calls, t.how))
ui.time.sleep = real_sleep

# The probe's way(): what bind() would pick if the app were in front, without scrolling or changing what is in front.
FRONT["pid"] = 1
POSTED.clear(), SET.clear(), ACTS.clear()
app_el, window, area, content, scroller = tree()
ui._app = lambda name="": ("TextEdit", app_el)
ui._running = lambda name: App(500)
front_before = ui._front_pid
check("way(): bar for a window with a scroll bar", ui.ScrollTarget.way("TextEdit") == "bar")
app_el, window, area, content, scroller = tree(bar=False, whole_h=400)
ui._app = lambda name="": ("TextEdit", app_el)
check("way(): blind where nothing can be read", ui.ScrollTarget.way("TextEdit") == "blind")
WINDOWS[77]["kCGWindowIsOnscreen"] = False
check("way(): the refusal, as said", ui.ScrollTarget.way("TextEdit").startswith("refused: That TextEdit window isn't on this desktop"))
check("way(): moves nothing, and leaves what is in front alone", not POSTED and not SET and not ACTS and ui._front_pid is front_before and ui._front_pid() == 1)
try:
    bind_with(El(AXFocusedWindow=None), there=True)
    check("there, window out of reach: honest", False)
except motion.Stop as e:
    check("there, window out of reach: honest", "other desktop" in str(e), str(e))
window.a["AXMinimized"] = True
try:
    bind_with(app_el)
    check("bind refuses a minimized window", False)
except motion.Stop as e:
    check("bind refuses a minimized window", "minimized" in str(e))

app_el, window, area, content, scroller = tree(url="https://example.com/a", doc=None, chars=None)
heading = El(AXRole="AXHeading", AXTitle="Comparison table")
content.a["AXChildren"] = [El(AXRole="AXStaticText", AXValue="Intro"), heading]
FRAMES[id(heading)] = (0, 1400, 600, 30)
t = bind_with(app_el)
seen = t.finder("comparison table")
check("until words: found off screen, not yet in view", seen() is False)
FRAMES[id(heading)] = (0, 300, 600, 30)
check("until words: in view once scrolled to", seen() is True)
try:
    t.finder("shipping costs")
    check("until words that aren't there: refused", False)
except motion.Stop as e:
    check("until words that aren't there: refused", "shipping costs" in str(e))

for n, f in saved.items():
    setattr(ui, n, f)

# The model's settings garbled (tmp/results/talks-stage4, 22 Dec 2026): the user's words still decide.
_running, _over = {"status": "running", "direction": "down", "until": "stopped", "remaining": None}, {"status": "done", "direction": "down", "remaining": 0}
for _said, _args, _recent, _want in (
        ("Twice more.", {"direction": "down, times:2"}, _over, {"times": 2}),
        ("Scroll down three times.", {"direction": "down"}, {}, {"direction": "down", "times": 3}),
        ("Slower.", {"direction": "down, change:"}, _running, {"change": "slower"}),
        ("A little faster.", {"direction": "down, change:"}, _running, {"change": "faster"}),
        ("Other way.", {"direction": "up"}, _running, {"change": "reverse"}),
        ("Other way.", {"direction": "up"}, _over, {"change": "reverse"}),
        ("More.", {"direction": "down"}, _over, {}),
        ("Slower.", {"direction": "down"}, _over, {}),
        ("Don't go slower.", {"direction": "down"}, _running, {}),
        ("Scroll to section 3.", {"direction": "down"}, {}, {"direction": "down"})):
    _got, _why = motion.check(_said, _args, _recent)
    check(f"what was said decides: {_said!r} with {_args} {'going' if _recent is _running else 'after' if _recent else 'from nothing'}", {k: v for k, v in _got.items() if v} == _want, (_got, _why))
print(f"\n{good} passed, {bad} failed")
sys.exit(1 if bad else 0)
