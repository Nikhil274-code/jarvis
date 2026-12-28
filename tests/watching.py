"""Watching for a thing and pressing it each time it comes up (jarvis/demo/lookout.py, sight.py). Nothing real is pressed or looked at: the window is
drawn here, a picture a second as the real stream sends them, and one more when it is asked for. The clocks, the detector, the ways of stopping and
the checks before a press are the real ones.

    .venv/bin/python tests/watching.py
"""
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cv2  # noqa: E402
import numpy as np  # noqa: E402

import tests.demonstrations as d  # noqa: E402
from jarvis.demo import frames, know, play, record, session, sight, steps  # noqa: E402
from jarvis.demo.lookout import FRESH, Lookout  # noqa: E402
from jarvis.demo.place import Place  # noqa: E402
from jarvis.demo.read import Wish  # noqa: E402
from tests.demonstrations import Desk, button, shown, tree, until, win  # noqa: E402

check, W, H = d.check, 640, 420


def twice(p): return cv2.resize(p, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)


def ground():
    p = np.zeros((H, W, 3), np.uint8)
    p[:] = (238, 236, 232)
    cv2.putText(p, "Some page", (30, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (90, 90, 90), 1, cv2.LINE_AA)
    return p


def gem(p, x, y, colour=(60, 60, 220), kind="gem"):
    """Its middle at x, y."""
    if kind == "gem":
        cv2.fillPoly(p, [np.array([(x - 22, y - 6), (x - 11, y - 20), (x + 11, y - 20), (x + 22, y - 6), (x, y + 22)])], colour, cv2.LINE_AA)
        cv2.line(p, (x - 22, y - 6), (x + 22, y - 6), (255, 255, 255), 2, cv2.LINE_AA)
    else:
        cv2.circle(p, (x, y), 21, colour, -1, cv2.LINE_AA)
    return p


def looks_of(x=200, y=200, **k):
    was, now = ground(), gem(ground(), x, y, **k)
    return sight.pack(sight.sharpen(sight.cut(now, x, y, [was]), twice(now), x, y, [twice(was)]))


class Film(frames.Slot):
    """As frames.Stream: a picture a second when something changed, else only a sign of life; one more when asked."""
    made = []

    def __init__(self, scene, wake, mute=False, dots=2):
        """mute: sends nothing unless asked, as the system does for a window it has stopped looking at. dots: to a point, of the screen."""
        super().__init__(wake)
        self.mute, self.dots = mute, dots
        self.scene, self.asked, self.closed, self.shots = scene, threading.Event(), False, 0
        Film.made.append(self)
        self.shoot()
        threading.Thread(target=self._go, daemon=True).start()

    def shoot(self):
        now, p = time.monotonic(), self.scene()
        self.shots += 1
        if self.frame is not None and np.array_equal(p, self.frame.pixels):
            self.same(now)
        else:
            self.put(p, now, twice(p) if self.dots == 2 else None)

    def _go(self):
        while not self.closed:
            if self.asked.wait(1 / frames.FPS):
                self.asked.clear()
                time.sleep(0.03)
            elif self.mute:
                continue
            if not self.closed:
                self.shoot()

    def soon(self):
        self.wanted = True
        self.asked.set()

    def resize(self, size): pass

    def close(self):
        self.closed = True
        self.asked.set()


class Run:
    """things: (comes at, or None for 0.6 s after the one before was pressed; goes at, or None for when it is pressed; x, y, how it is drawn)."""

    def __init__(self, *things, desk=None, begin=True, see=None, mute=False, dots=2, **job):
        self.things, self.desk, self.told, self.app = [list(t) for t in things], desk or Desk(win(1, box=(100, 100, W, H))), [], d.App()
        self.t0 = time.monotonic()
        self.films = []
        self.desk.frames = lambda window, wake: self.films.append(Film(self.scene, wake, mute, dots)) or self.films[-1]
        demo = shown(("click", 0, 200, 200), windows=[{"app": "Safari", "bundle": d.SAFARI, "title": "Page", "w": W, "h": H, "id": 1, "pid": 100}])
        demo["events"][0]["see"] = see or [looks_of()]
        self.held = play.Held(tempfile.mkstemp()[1], new=True)
        self.hand, self.waiter, post = play.Hand(self, self.held), play.Waiter(), self.app.post
        self.p = Lookout({"demo": demo, "each": "click", **job}, self.hand, Place(demo, self.desk), self.waiter, self.told.append)
        self.why, self.thread = None, threading.Thread(target=self._go, daemon=True)
        if begin:
            self.thread.start()

    def _go(self): self.why = self.p.run()
    def at(self): return time.monotonic() - self.t0

    def up(self):
        now = self.at()
        return [t for t in self.things if t[0] is not None and t[0] <= now and (t[1] is None or now < t[1])]

    def scene(self):
        p = ground()
        for _, _, x, y, *how in self.up():
            gem(p, x, y, **(how[0] if how else {}))
        return p

    def post(self, e, x, y, keys, buttons):
        self.app.post(e, x, y, keys, buttons)
        if e["k"] == "up":
            for t in self.up():
                if t[1] is None and abs(x - 100 - t[2]) < 24 and abs(y - 100 - t[3]) < 24:
                    t[1] = self.at()
                    if (i := self.things.index(t) + 1) < len(self.things) and self.things[i][0] is None:
                        self.things[i][0] = t[1] + 0.6

    def presses(self): return [(round(g[0] - self.t0, 2), g[3] - 100, g[4] - 100) for g in self.app.got if g[1] == "down"]
    def order(self, do, **k): self.p.order({"do": do, **k})
    def wait(self, seconds): time.sleep(max(0, seconds - self.at())); return self
    def reason(self): return next((t["paused"] for t in reversed(self.told) if "paused" in t), "")

    def stop(self):
        self.hand.close()
        self.order("stop")
        self.thread.join(3)
        return self


def near(press, x, y): return abs(press[1] - x) <= 5 and abs(press[2] - y) <= 5


# ---- one press for each time it comes up -----------------------------------------------------------------------------------
def test_each():
    r = Run((1.2, 3.3, 420, 300), (5.4, 7.5, 90, 120)).wait(8.5).stop()
    p = r.presses()
    check("pressed once each time, wherever it is", len(p) == 2 and near(p[0], 420, 300) and near(p[1], 90, 120), p)
    check("within the time it is there", all(a < b for a, b in zip([x[0] for x in p], (3.3, 7.5))), p)
    check("found, tried and verified are told apart", (r.p.found, r.p.tried, r.p.verified) == (2, 2, 2), r.p.status())
    check("nothing is held", r.app.balanced() and not r.held.buttons, r.app.got)


def test_silence():
    r = Run((2.2, 4.2, 420, 300), (6.6, 8.6, 90, 120), mute=True).wait(9.5).stop()
    p = r.presses()
    check("no picture comes by itself: it asks for them", len(p) == 2 and near(p[0], 420, 300) and near(p[1], 90, 120) and len(r.films) == 1, p)
    check("and not more than one a second, but for those around a press", r.films[0].shots <= 9.5 / 1.2 + 2 * 4 + 1, r.films[0].shots)


def test_same_spot():
    r = Run((1.2, None, 300, 200), (None, None, 300, 200), (6.2, 8.3, 300, 200), (9.4, 11.4, 300, 200)).wait(12).stop()
    p = r.presses()
    check("one that comes back to the same spot is a new one", len(p) == 4, p)


def test_stays():
    r = Run((1.2, None, 300, 200)).wait(1)
    r.things[0][1] = 7.0  # pressing does nothing to it
    r.wait(6.5).stop()
    check("one that stays is pressed once", len(r.presses()) == 1, r.presses())
    check("... and that nothing came of it is known", r.p.tried == 1 and r.p.verified == 0, r.p.status())


def test_flicker():
    r = Run((1.2, 2.55, 300, 200), (2.62, 5.5, 300, 200)).wait(6).stop()
    check("a flicker is no new one", len(r.presses()) == 1, r.presses())


def test_alike():
    r = Run((1.2, 4.0, 420, 300, {"colour": (60, 200, 60)}), (1.2, 4.0, 90, 120, {"kind": "dot"}), (4.6, 6.6, 250, 150)).wait(7.2).stop()
    p = r.presses()
    check("another colour and another shape are let be, the thing itself isn't", len(p) == 1 and near(p[0], 250, 150), p)


def test_two():
    r = Run((1.2, 4.4, 420, 300), (1.2, 4.4, 90, 120)).wait(5).stop()
    p = r.presses()
    check("two at once are pressed one after the other", len(p) == 2 and {near(x, 420, 300) for x in p} == {True, False}, p)


def test_gone():
    r = Run((1.2, 1.2, 300, 200))
    r.p.eyes.soon = lambda: (r.things.clear(), r.p.eyes.slot.soon())  # it goes in the moment in which it is looked at once more
    r.things[0][1] = 9
    r.wait(4.5).stop()
    check("gone before the press: no press", not r.presses(), r.presses())
    check("... and it is counted as missed", r.p.found == 1 and r.p.missed == 1 and "gone" in r.p.why, r.p.status())


# ---- how long, how often, what for ----------------------------------------------------------------------------------------
MANY = [(1.2 + 2.2 * i, None, 100 + 90 * (i % 5), 130 + 60 * (i % 3)) for i in range(5)]


def test_times():
    r = Run(*MANY, times=2)
    r.thread.join(12)
    check("so many times and no more", r.why == "times" and len(r.presses()) == 2 and r.p.done == 2, (r.why, r.presses()))
    check("nothing goes on after its end", all(f.closed for f in [r.p.eyes.slot] if f) and r.hand.closed, r.p.eyes.slot)


def test_seconds():
    r = Run(*MANY, seconds=3)
    r.thread.join(8)
    check("for so long", r.why == "time" and 2.9 < r.at() < 3.8, (r.why, r.at()))


def test_last():
    r = Run(*MANY)
    while r.p.counted < 1 and r.thread.is_alive():   # the first is over and done with, however busy the Mac is
        time.sleep(0.01)
    r.order("last")
    r.thread.join(9)
    check("one more and then it ends", r.why == "last" and len(r.presses()) == 2, (r.why, r.presses()))


def test_skip():
    r = Run((1.2, 4.5, 300, 200), (5.2, 7.2, 150, 300), begin=False)
    r.p.tell = lambda m: r.order("skip") if m.get("seen") == 1 else None   # said as soon as the first one is there
    r.thread.start()
    r.wait(7.6).stop()
    p = r.presses()
    check("this one is let be, the next one isn't", len(p) == 1 and near(p[0], 150, 300), p)


def test_only_tell():
    for does in ("tell", "count"):
        r = Run((1.2, 3.0, 300, 200), (4.6, 6.4, 100, 100), each=does).wait(7).stop()
        check(f"{does}: seen twice and never pressed", r.p.found == 2 and not r.app.got, (r.p.status(), r.app.got))


def test_status():
    r = Run((1.2, None, 300, 200), seconds=60).wait(3)
    r.order("status")
    until(lambda: any("status" in t for t in r.told), 2)
    s = next(t["status"] for t in r.told if "status" in t)
    r.stop()
    check("it says where it stands", s["found"] == 1 and s["verified"] == 1 and 55 < s["left"] < 59, s)


# ---- nothing is pressed that mustn't be ------------------------------------------------------------------------------------
def paused_by(name, does, undo=None, words=""):
    r = Run((3.2, 9, 300, 200)).wait(1.6)
    does(r)
    ok = until(lambda: r.reason() or r.why, 2.5)
    r.wait(5.2)
    check(f"{name}: it pauses and presses nothing", ok and not r.presses() and words.lower() in (r.reason() or r.why or "").lower(), (r.reason(), r.why, r.presses()))
    check(f"{name}: no pictures are taken meanwhile", r.p.eyes.slot is None, r.p.eyes.slot)
    if undo:
        undo(r)
        r.order("resume")
        until(r.presses, 3)
        check(f"{name}: goes on after resume", len(r.presses()) == 1, (r.reason(), r.presses()))
    r.stop()


def test_front():
    paused_by("another app in front", lambda r: setattr(r.desk, "f", 200), lambda r: None, "front")


def test_closed():
    paused_by("the window is closed", lambda r: r.desk.w.clear())


def test_locked():
    paused_by("the screen is locked", lambda r: setattr(r.desk, "lock_", True), lambda r: setattr(r.desk, "lock_", False), "locked")


def test_allowed():
    paused_by("the permission is gone", lambda r: setattr(r.desk, "allowed", False), None, "allowed")


def test_dialog():
    paused_by("the app asks something", lambda r: setattr(r.desk, "dialog", (77, "Sign in")), lambda r: setattr(r.desk, "dialog", None), "asking")


def test_touch():
    paused_by("the user takes over", lambda r: r.order("pause", why="you took over"), lambda r: None, "took over")


def test_moved():
    r = Run((3.2, 6, 300, 200)).wait(1.6)
    r.desk.w[0]["box"] = (150, 40, W, H)
    r.wait(5).stop()
    got = [g for g in r.app.got if g[1] == "down"]
    check("a window that was moved is pressed where it is now", len(got) == 1 and abs(got[0][3] - 450) < 6 and abs(got[0][4] - 240) < 6, got)


def test_over():
    r = Run((2.2, 6, 300, 200), desk=Desk(win(9, pid=300, app="Other", bundle="x.other", box=(330, 230, 200, 200)), win(1, box=(100, 100, W, H))))
    r.wait(5.5).stop()
    check("another app's window lies over it: not pressed", not r.app.got, (r.app.got, r.reason()))


def test_stop():
    for name, when in (("while nothing is there", 1.6), ("while it is there", 3.6)):
        r = Run((3.2, 9, 300, 200)).wait(when)
        n, t = len(r.presses()), time.monotonic()
        r.hand.close()
        r.order("stop")
        r.thread.join(2)
        took, slot = time.monotonic() - t, r.p.eyes.slot
        r.wait(when + 2.5)
        check(f"stopped {name}: at once, and nothing is pressed after it", took < 0.1 and len(r.presses()) == n and slot is None and r.app.balanced(), (took, n, r.presses()))
    pressing = threading.Event()
    r = Run((1.2, 9, 300, 200))
    real = r.post
    def post(e, *a):
        real(e, *a)
        if e["k"] == "down":
            pressing.set()
            r.hand.closed = True  # the stop key, in the middle of a press
    r.post = post
    pressing.wait(4)
    r.order("stop")
    r.thread.join(2)
    r.hand.let_go()
    check("stopped in the middle of a press: the button is let go", r.app.n("down") == 1 and r.app.balanced(), r.app.got)


def test_named():
    b = button("Claim", 300, 200)
    desk = Desk(win(1, box=(100, 100, W, H), tree=tree(size=(W, H))))
    demo = shown(("click", 0, 340, 215, {"role": "AXButton", "label": "Claim", "id": "", "dx": 40, "dy": 15, "w": 80, "h": 30}), windows=[{"app": "Safari", "bundle": d.SAFARI, "title": "Page", "w": W, "h": H, "id": 1, "pid": 100}])
    app, told = d.App(), []
    hand = play.Hand(app, play.Held(tempfile.mkstemp()[1], new=True))
    films = len(Film.made)
    p = Lookout({"demo": demo, "each": "click"}, hand, Place(demo, desk), play.Waiter(), told.append)
    t = threading.Thread(target=p.run, daemon=True)
    t.start()
    time.sleep(.6)
    for x, y in ((300, 200), (60, 330)):
        b.box = (x, y, 80, 30)
        desk.trees[1].kids = [b]
        time.sleep(1.2)
        desk.trees[1].kids = []
        time.sleep(1.2)
    hand.close(), p.order({"do": "stop"}), t.join(2)
    got = [(g[3] - 100, g[4] - 100) for g in app.got if g[1] == "down"]
    check("a button with a name is found by it, wherever it comes up", len(got) == 2 and abs(got[1][0] - 100) < 45 and abs(got[1][1] - 345) < 16, got)
    check("... without a picture taken", len([f for f in Film.made[films:] if f.scene.__self__.desk is desk]) == 0)


# ---- learning it, and what is said ----------------------------------------------------------------------------------------
def demo_of(*downs, bundle=d.SAFARI, app="Safari"):
    out = shown(*[("click", i, 200, 200) for i in range(len(downs))], windows=[{"app": app, "bundle": bundle, "title": "Page", "w": W, "h": H, "id": 1, "pid": 100}])
    for e, more in zip([e for e in out["events"] if e["k"] == "down"], downs):
        e.update(more)
    return out


def test_thing():
    a, b = looks_of(), looks_of(kind="dot", colour=(60, 200, 60))
    got, wrong = session._thing(demo_of({"see": [a]}, {"see": [looks_of(300, 240)]}))
    check("two showings of one thing are one", not wrong and [e["k"] for e in got["events"]] == ["down", "up"] and len(got["events"][0]["see"]) == 1, wrong)
    check("two different things: asked for one", "more than one" in session._thing(demo_of({"see": [a]}, {"see": [b]}))[1])
    check("nothing to know it by: asked again", "couldn't make out" in session._thing(demo_of({}))[1])
    known = {"role": "AXButton", "label": "Claim", "id": "", "dx": 1, "dy": 1, "w": 80, "h": 30}
    check("a name is enough", not session._thing(demo_of({"a": known}))[1])
    whole = {**known, "role": "AXGroup", "label": "Game", "w": W, "h": H}
    check("the name of the whole canvas is no name", know.drawn(whole, W, H) and "couldn't" in session._thing(demo_of({"a": whole}))[1] and "a" not in session._thing(demo_of({"a": whole, "see": [a]}))[0]["events"][0])


def sign(words, colour=(60, 160, 60)):
    was = ground()
    p = was.copy()
    cv2.rectangle(p, (150, 180), (330, 226), colour, -1)
    cv2.putText(p, words, (164, 212), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (255, 255, 255), 2, cv2.LINE_AA)
    return sight.pack(sight.cut(p, 240, 200, [was]))


def test_danger():
    said, asked = [], []

    class Me(session.Session):
        def play(self, demo, wish, agent, *a, **k):
            said.append(steps.dangers(demo))
            return "PLAYS"

    class Agent:
        from_phone = False
        confirmer = type("C", (), {"ask": staticmethod(lambda q: asked.append(q) or False)})()
    s, go = Me(), Wish(do="go", each="click")
    check("a drawn Buy button stays the user's", "stays yours" in s._begin(demo_of({"see": [sign("Buy now")]}), go, Agent()) and not said)
    s._begin(demo_of({"see": [sign("Send")]}), go, Agent())
    check("a drawn Send button needs a yes", said and said[0] and said[0][0][1] == "ask", said)
    from jarvis import permissions
    permissions.accessibility_granted = lambda: True
    yes = type("A", (), {"from_phone": False, "confirmer": type("C", (), {"ask": staticmethod(lambda q: True)})()})()
    check("... and a number: one yes isn't for ever", "how many times" in (session.Session()._begin(demo_of({"see": [sign("Send")]}), go, yes) or ""))
    check("only telling needs none", s._begin(demo_of({"see": [sign("Buy now")]}), Wish(do="go", each="tell"), Agent()) == "PLAYS")
    check("no clicking by itself in a game that bans it", "account" in s._begin(demo_of({"see": [looks_of()]}, bundle="com.roblox.RobloxPlayer", app="Roblox"), go, Agent()))
    typed = shown(("click", 0, 200, 200), ("key", 1, 46))
    check("typing can't be done each time", "only the click" in s._begin(typed, go, Agent()))


def test_answers():
    class R:
        job, why, failed, stopping = {"each": "click"}, "", "", 0
    say = lambda aspect, live=True, paused=False, **s: session.Session._status_each(R, {"watching": "click", "found": 0, "tried": 0, "verified": 0, "missed": 0, "unsure": 0, "why": "", "until": None, "left": None, "rounds_left": None, **s}, live, paused, aspect)
    check("found", say("found", found=7) == "It has come up 7 times." and "haven't seen" in say("found"))
    check("clicks and what came of them are told apart", say("count", found=5, tried=5, verified=3) == "I've clicked it 5 times, and saw something come of it 3 times.", say("count", found=5, tried=5, verified=3))
    check("missed: only what is known, and what can't be", say("missed").startswith("None that I know of") and "may not have seen" in say("missed", missed=2, unsure=1) and say("missed", missed=2, unsure=1).startswith("Twice"), say("missed", missed=2, unsure=1))
    check("why", "gone before" in say("why", why="it was gone before I could be sure"))
    check("left", say("left", left=300.0) == "About 5 minutes." and say("left", rounds_left=4) == "4 more.", say("left", left=300.0))


def test_record():
    for dots in (2, 1):
        here = f"(a screen with {dots} to a point)"
        r = Run((0.8, None, 300, 200), begin=False, dots=dots)
        r.desk.colours = lambda n: (r.scene(), twice(r.scene()) if dots == 2 else None)
        r.desk.picture = lambda n, box: None
        rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": d.SAFARI, "id": 1}, r.desk)
        threading.Thread(target=rec._work, daemon=True).start()
        rec._roll(1)
        r.wait(1.5)
        film = rec.film
        for k in ("down", "up"):
            rec.give(record.Raw(k, time.monotonic(), 400, 300, pid=100))
            time.sleep(.09)
        r.things[0][1] = r.at()
        r.wait(3.4)
        demo = rec.result()
        see = next(e for e in demo["events"] if e["k"] == "down").get("see")
        check(f"a click on something without a name keeps how it looks {here}", bool(see), demo["events"])
        one = sight.unpack(see[0]) if see else None
        check(f"... sharply too, where the screen is sharp {here}", one is not None and ("fine" in one) == (dots == 2))
        check(f"... cut out of what lies around it {here}", one is not None and 36 <= one["image"].shape[1] <= 60 and 36 <= one["image"].shape[0] <= 56, one and one["image"].shape)
        check(f"... and no picture is taken once it is over {here}", film.closed and rec.film is None)
        check(f"... and nothing else of the window is kept {here}", not demo["pictures"] and rec.showing.last is not None and all("shown" not in e for e in demo["events"]))
        for there in (2, 1) if see else ():
            run = Run((1.2, 3.2, 120, 320), see=see, dots=there).wait(3.6).stop()
            check(f"what was recorded is found again elsewhere {here}, on one with {there}", len(run.presses()) == 1 and near(run.presses()[0], 120, 320), run.presses())


def test_session():
    """What is said, through the real session and the real process of the player, which here presses nothing."""
    from jarvis import commitments, permissions
    from jarvis.demo import saved
    from tests.demonstrations import Agent
    home = Path(tempfile.mkdtemp())
    saved.FOLDER, commitments.DB, permissions.accessibility_granted = home / "routines", home / "a.sqlite3", lambda: True
    jobs, signs = [], []
    off = session.Session()
    off.demo, off.demo_at, off.wish = shown(("click", 0, 130, 115, {"role": "AXButton", "label": "Claim", "id": "", "dx": 1, "dy": 1, "w": 80, "h": 30})), time.monotonic(), Wish()
    session.watches = lambda: False
    check("while it is off it says so and starts nothing", off.command("Click this whenever it appears", Agent('{"do": "go", "each": "click"}')) == session.NOT_YET and off.replay is None)
    check("... before a showing too", off.command("Watch me, then click it whenever it comes up", Agent('{"do": "watch", "each": "click"}')) == session.NOT_YET and off.state() == "shown")
    session.watches = lambda: True

    class Dry(session.Replay):
        def __init__(self, job, *a, **k):
            jobs.append(job)
            super().__init__({**job, "dry": True}, *a, **k)
    real, session.Replay = session.Replay, Dry
    session.on_change = lambda *a: signs.append(a[:2])
    try:
        demo = shown(("click", 0, 130, 115, {"role": "AXButton", "label": "Claim", "id": "", "dx": 1, "dy": 1, "w": 80, "h": 30}))
        s = session.Session()
        s.demo, s.demo_at, s.wish = demo, time.monotonic(), Wish()
        said = s.command("Click this whenever it appears for ten minutes", Agent('{"do": "go", "each": "click", "seconds": 600}'))
        check("it begins, for the time said", s.replay is not None and jobs and jobs[-1]["each"] == "click" and jobs[-1]["seconds"] == 600 and not jobs[-1].get("times"), (said, jobs))
        check("... with the sign up", until(lambda: any("atching for it" in str(x) for x in signs), 4), signs)
        ask = lambda aspect: s.command("?", Agent(json.dumps({"do": "status", "aspect": aspect}))) or ""
        check("how many were found", until(lambda: "once" in ask("found"), 5), ask("found"))
        check("how much time is left", "10 minutes" in ask("left") or "9 minutes" in ask("left"), ask("left"))
        check("how many were missed: nothing made up", ask("missed").startswith("None that I know of"), ask("missed"))
        check("pause, resume: without a word", s.command("Pause.", Agent()) == "" and until(lambda: s.state() == "paused") and s.command("Resume.", Agent()) == "" and until(lambda: s.state() == "playing"), s.state())
        check("wait for the next one", s.command("Wait for the next appearance", Agent('{"do": "change", "until": "appears"}')) == "" and s.state() == "playing", s.state())
        check("stop after the next one", s.command("Stop after the next one", Agent('{"do": "last_round"}')) == "" and s.state() == "playing", s.state())
        s.command("Save this as claim watcher", Agent('{"do": "save", "name": "claim watcher"}', "Clicks Claim whenever it comes up."))
        t0 = time.monotonic()
        check("stop: at once, without a word or a model", s.command("Stop.", Agent()) == "" and s.replay.over.wait(3) and time.monotonic() - t0 < 0.5 and s.replay.told["held"] == 0, time.monotonic() - t0)
        check("... the sign goes away, and there is no trouble to speak of", until(lambda: signs[-1] == ("", ""), 2) and s.take_trouble() == "", signs[-1])
        kept = saved.exact("claim watcher")
        check("it can be kept, as a watching", kept and kept["how"].get("each") == "click", kept and kept["how"])
        s = session.Session()
        s.command("Run my claim watcher routine twenty times", Agent('{"do": "run", "name": "claim watcher", "times": 20}'))
        check("... and run again by its name", jobs[-1].get("each") == "click" and jobs[-1]["times"] == 20 and until(lambda: s.state() == "playing"), jobs[-1])
        s.stop()
        s.replay.over.wait(3)
    finally:
        session.Replay = real


def test_unseen():
    class NoLook:
        class Q:
            CGPreflightScreenCaptureAccess = staticmethod(lambda: False)
    try:
        frames.of(NoLook(), win(1), lambda: None)
        check("without the permission nothing is looked at", False)
    except frames.Unseen as e:
        check("without the permission it says so", "Screen Recording" in str(e))
    check("one picture a second, and one way of taking them", frames.FPS == 1 and not hasattr(frames, "Stills") and FRESH < 1)


if __name__ == "__main__":
    parts = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_")}
    some = [parts[a] for a in sys.argv[1:]] or list(parts.values())
    def run(f):
        try:
            f()
        except Exception as e:
            import traceback
            check(f.__name__, False, traceback.format_exc()[-900:])
    began = time.monotonic()
    for i in range(0, len(some), 3):   # most of the time they wait: three at a time
        now = [threading.Thread(target=run, args=(f,)) for f in some[i:i + 3]]
        [t.start() for t in now]
        [t.join() for t in now]
    print(f"watching: {d.good} passed, {d.bad} failed, {time.monotonic() - began:.0f} s")
    sys.exit(bool(d.bad))
