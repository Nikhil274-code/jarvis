"""Learning by being shown (jarvis/demo). Nothing real is pressed, watched or shown: the windows, buttons and permissions are a pretend Mac's, and what
the player presses is counted by a pretend app. The clocks, the threads, the player's process and its ways of stopping are the real ones.

    .venv/bin/python tests/demonstrations.py [record play place stop session process]      (parts can run side by side)
"""
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np  # noqa: E402

from jarvis.demo import play, read, record, saved, session, steps  # noqa: E402
from jarvis.demo.place import Place  # noqa: E402

good = bad = 0
SAFARI, NOTES, BANK = "com.apple.Safari", "com.apple.Notes", "com.apple.systempreferences"


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}", flush=True)


def until(is_so, seconds=8.0):
    end = time.monotonic() + seconds
    while not is_so() and time.monotonic() < end:
        time.sleep(0.003)
    return is_so()


class El:
    """A pretend control. box is in its window."""
    def __init__(self, role, label="", box=(0, 0, 0, 0), kids=(), on=True, secret=False, value=None, selected=False, id=""):
        self.role, self.label, self.box, self.kids, self.on, self.secret, self.value, self.selected, self.up, self.id = role, label, box, list(kids), on, secret, value, selected, None, id


class Desk:
    """The pretend Mac, with the same questions as place.Mac."""
    def __init__(self, *windows, front=100):
        self.w = [dict(w) for w in windows]
        self.f, self.lock_, self.allowed, self.dialog, self.focus, self.displays = front, False, True, None, None, ((1, 0, 0, 1470, 956),)
        self.trees = {w["id"]: w.pop("tree", None) for w in self.w}
        self.pictures, self.brought = {}, []

    def link(self, el, up=None):
        el.up = up
        for k in el.kids:
            self.link(k, el)

    def front(self): return self.f
    def windows(self, everywhere=False): return [dict(w) for w in self.w if w["shown"]]
    def window(self, n): return next((dict(w) for w in self.w if w["id"] == n), None)
    def bundle(self, pid): return next((w["bundle"] for w in self.w if w["pid"] == pid), "")
    def bring(self, pid, n): self.brought.append(pid); self.f = pid
    def screens(self): return self.displays
    def locked(self): return self.lock_
    def may_press(self): return self.allowed
    def asking(self, pid): return self.dialog
    def owner(self, x, y): return None
    def focused(self, pid): return self.focus
    def private(self, el): return el is not None and (el.secret or bool(steps.PRIVATE_RE.search(el.label)))
    def role(self, el): return el.role
    def label(self, el): return el.label
    def identifier(self, el): return el.id
    def text(self, el): return el.label if self.private(el) or not isinstance(el.value, str) else f"{el.label} {el.value}"
    def loading(self, el): return el.value if el.role == "AXWebArea" else None
    def scrolled(self, el): return el.value if el.role == "AXScrollArea" else None
    def enabled(self, el): return el.on
    def children(self, el): return el.kids
    def parent(self, el): return el.up
    def rows(self, el): return [k for k in el.kids if k.role == "AXRow"]
    def show(self, el): pass
    def chosen(self, el): return el.selected
    def progress(self, el): return el.value
    def value(self, el): return el.value if isinstance(el.value, int) else None
    def ax_window(self, pid, n):
        tree = self.trees.get(n)
        if tree:
            self.link(tree)
        return tree

    def _of(self, el):
        while el.up is not None:
            el = el.up
        return next(w for w in self.w if self.trees[w["id"]] is el)

    def frame(self, el):
        w = self._of(el)
        return (w["box"][0] + el.box[0], w["box"][1] + el.box[1], el.box[2], el.box[3])

    def at(self, pid, x, y):
        w = next((w for w in self.w if w["pid"] == pid and w["shown"] and w["box"][0] <= x < w["box"][0] + w["box"][2] and w["box"][1] <= y < w["box"][1] + w["box"][3]), None)
        el = self.ax_window(pid, w["id"]) if w else None
        while el:
            inside = next((k for k in reversed(el.kids) if k.box[0] <= x - w["box"][0] < k.box[0] + k.box[2] and k.box[1] <= y - w["box"][1] < k.box[1] + k.box[3]), None)
            if inside is None:
                return el
            el = inside

    def picture(self, n, box):
        w, whole = self.window(n), self.pictures.get(n)
        if whole is None:
            return None
        x, y = round(box[0] - w["box"][0]), round(box[1] - w["box"][1])
        return whole[y:y + round(box[3]), x:x + round(box[2])]


def win(id, pid=100, app="Safari", bundle=SAFARI, box=(100, 100, 800, 600), title="Page", layer=0, tree=None):
    return {"id": id, "pid": pid, "app": app, "bundle": bundle, "title": title, "layer": layer, "box": box, "shown": True, "alpha": 1, "tree": tree}


def tree(*kids, size=(800, 600)):
    return El("AXWindow", "Page", (0, 0, *size), kids)


def button(label, x, y, **k):
    return El("AXButton", label, (x, y, 80, 30), **k)


class App:
    """What an app would have received."""
    def __init__(self): self.got = []
    def post(self, e, x, y, keys, buttons): self.got.append((time.monotonic(), e["k"], e.get("c", e.get("b")), x, y, frozenset(keys), frozenset(buttons), e.get("n")))
    def n(self, kind): return sum(g[1] == kind for g in self.got)
    def balanced(self):
        down = set()
        for _, k, c, *_ in self.got:
            if k in ("key", "down"):
                down.add((k == "down", c))
            elif k in ("keyup", "up"):
                down.discard((k == "up", c))
        return not down


def shown(*events, windows=None, **more):
    """A demonstration from short notes: ("click", t, x, y), ("key", t, code), ("hold", t, code, seconds), ("down"/"up"/"move", ...)."""
    out = []
    for kind, t, *a in events:
        if kind == "click":
            x, y, *rest = a
            e = {"b": 0, "n": 1, "x": x, "y": y, "w": 0}
            out += [{**e, "t": t, "k": "down", **({"a": rest[0]} if rest else {})}, {**e, "t": t + 0.02, "k": "up"}]
        elif kind in ("key", "hold"):
            out += [{"t": t, "k": "key", "c": a[0], "s": steps.LETTERS.get(a[0], ""), "w": 0}, {"t": t + (a[1] if kind == "hold" else 0.02), "k": "keyup", "c": a[0], "w": 0}]
        elif kind == "move":
            out.append({"t": t, "k": "move", "x": a[0], "y": a[1], "cx": a[0], "cy": a[1], "w": 0})
        else:
            out.append({"t": t, "k": kind, "b": 0, "n": 1, "x": a[0], "y": a[1], "w": 0})
    out.sort(key=lambda e: e["t"])
    ws = windows or [{"app": "Safari", "bundle": SAFARI, "title": "Page", "w": 800, "h": 600, "id": 1, "pid": 100}]
    return {"version": 1, "app": {"name": ws[0]["app"], "bundle": ws[0]["bundle"]}, "windows": ws, "events": out, "seconds": out[-1]["t"], "pictures": [], **more}


class Run:
    """The real player, on a thread, against a pretend app and Mac."""
    def __init__(self, demo, desk=None, **job):
        self.desk, self.app, self.told = desk or Desk(win(1)), App(), []
        self.held = play.Held(tempfile.mkstemp()[1], new=True)
        self.theirs = set()
        self.hand = play.Hand(self.app, self.held, self.theirs)
        self.waiter = play.Waiter()
        self.place = Place(demo, self.desk, exact=job.pop("exact", False), each_row=job.pop("each_row", False), number=job.pop("window", None))
        self.p = play.Player({"demo": demo, **job}, self.hand, self.place, self.waiter, self.told.append)
        self.why, self.took = None, 0.0
        self.t = threading.Thread(target=self._go, daemon=True)
        self.began = time.monotonic()
        self.t.start()

    def _go(self):
        self.why = self.p.run()
        self.took = time.monotonic() - self.began

    def order(self, do, **k): self.p.order({"do": do, **k})
    def paused(self): return self.p.hand and bool(self.told) and "paused" in self.told[-1]
    def reason(self): return next((t["paused"] for t in reversed(self.told) if "paused" in t), "")

    def stop(self):
        self.hand.close()
        self.p.order({"do": "stop"})
        self.t.join(3)
        return self

    def end(self, seconds=15):
        self.t.join(seconds)
        return self


# ---- watching ----------------------------------------------------------------------------------------------------------
def test_record():
    clock = [0.0]
    raw = record.Raw

    def recorder(desk, several=False, pid=100, id=1):
        w = desk.window(id)
        r = record.Recorder({"pid": pid, "app": w["app"], "bundle": desk.bundle(pid), "id": id}, desk, several, clock=lambda: clock[0])
        return r

    def feed(r, *raws):
        for x in raws:
            r.take(x)

    def click(t, x, y, n=1, b=0, pid=100):
        return raw("down", t, x, y, button=b, clicks=n, pid=pid), raw("up", t + 0.03, x, y, button=b, clicks=n, pid=pid)

    def key(t, code, text="", pid=100, hold=0.03, **k):
        return raw("key", t, code=code, text=text, pid=pid, **k), raw("keyup", t + hold, code=code, pid=pid)
    page = tree(button("Next", 100, 100), button("Send", 300, 100), El("AXTextField", "One-time code", (100, 200, 200, 30)))
    two = lambda: Desk(win(1, tree=page), win(2, 200, "Notes", NOTES, (950, 100, 400, 400), "Note"))

    r = recorder(two())
    feed(r, *click(1.0, 230, 215), *click(2.0, 230, 215), *click(2.2, 230, 215, n=2), *click(3.0, 430, 215, b=1))
    d = r.result()
    kinds = [(s["do"], s.get("n"), s["e"]["b"]) for s in steps.steps(d["events"])]
    check("clicks, a double click and a right click are told apart", kinds == [("click", 1, 0), ("click", 2, 0), ("click", 1, 1)], kinds)
    first = d["events"][0]
    check("a click is kept relative to its window, with the button it was on", (first["x"], first["y"], first["a"]["label"]) == (130, 115, "Next"), first)
    check("time starts at the first thing done, and the times between stay", d["events"][0]["t"] == 0 and abs(d["events"][2]["t"] - 1.0) < 1e-6, [e["t"] for e in d["events"]])

    # A long curved mouse path at 1000 positions a second.
    r = recorder(two())
    truth = [(1 + i / 1000, 200 + 300 * np.sin(i / 400), 200 + 0.3 * i) for i in range(1000)]
    feed(r, *click(0.5, 230, 215))
    px, py = 230, 215
    for t, x, y in truth:
        r.take(raw("move", t, x, y, mx=x - px, my=y - py, pid=100))
        px, py = x, y
    feed(r, *click(2.1, px, py))
    d = r.result()
    path = [e for e in d["events"] if e["k"] == "move"]
    start = 0.5
    off = max(max(abs(np.interp(t - start, [e["t"] for e in path], [e["x"] for e in path]) - (x - 100)), abs(np.interp(t - start, [e["t"] for e in path], [e["y"] for e in path]) - (y - 100))) for t, x, y in truth)
    check("the mouse path shrinks a lot", len(path) < 60, len(path))
    check("and stays within 3 points of the real one at every moment", off < 3, off)
    print(f"  mouse path: {len(truth)} positions kept as {len(path)}, at most {off:.2f} points off")

    # Private things.
    desk = two()
    r = recorder(desk)
    feed(r, *key(1, 0, "a"))
    feed(r, *key(2, 1, "", secret=True), *key(2.1, 2, "", secret=True))
    desk.focus = page.kids[2]
    feed(r, *key(3, 18, "1"), *key(3.1, 19, "2"), *key(3.2, 20, "3"))
    desk.focus = None
    feed(r, *key(4, 11, "b"))
    d = r.result()
    codes = [e.get("c") for e in d["events"] if "c" in e]
    check("nothing typed in a password or code field is kept, not even which keys", codes == [0, 0, 11, 11], codes)
    check("but that something private belongs there is", [e["k"] for e in d["events"]].count("you") == 1 and "123" not in json.dumps(d), [e["k"] for e in d["events"]])
    r = recorder(two())
    for i, c in enumerate("4111111111111111"):
        feed(r, *key(1 + i / 10, {"4": 21, "1": 18}[c], c))
    check("a card number typed in a field with no name is taken out", [e["k"] for e in r.result()["events"]] == ["you"], "")

    # Other apps.
    r = recorder(two())
    feed(r, *click(1, 230, 215), *click(2, 1000, 200, pid=200), *key(3, 0, "a", pid=200), *click(4, 230, 215))
    d = r.result()
    check("what happens in another app is not kept", len(d["events"]) == 4 and len(d["windows"]) == 1 and r.away >= 2, (len(d["events"]), r.away))
    r = recorder(two())
    feed(r, *key(0.5, 55), *click(2, 1000, 200, pid=200), *click(3, 230, 215))
    check("the app the user begins in is the one, also when it isn't the one they said it in", r.result()["app"]["name"] == "Notes", r.target)
    r = recorder(two(), several=True)
    feed(r, *click(1, 230, 215), *key(1.5, 55, hold=0.4), *click(2, 1000, 200, pid=200), *click(3, 230, 215))
    d = r.result()
    check("with several apps asked for, going to another one is a step of its own", [e["k"] for e in d["events"]].count("app") == 2 and d["several"], [e["k"] for e in d["events"]])
    check("and the command key used to get there is not", not any(e.get("c") == 55 for e in d["events"]), "")

    # Its own events; keys together; still held.
    r = recorder(two())
    feed(r, raw("down", 1, 230, 215, tag=play.TAG, pid=100), raw("up", 1.1, 230, 215, tag=play.TAG, pid=100), raw("key", 1.2, code=0, text="a", tag=play.TAG, pid=100))
    check("what a replay does is never taken for a showing", not r.events, r.events)
    r = recorder(two())
    feed(r, raw("key", 1, code=13, text="w", pid=100), raw("key", 1.2, code=56, pid=100), raw("key", 1.5, code=13, text="W", again=True, pid=100), raw("keyup", 2, code=13, pid=100), raw("keyup", 2.2, code=56, pid=100))
    d = r.result()
    s = steps.steps(d["events"])
    check("keys held together stay one step with their times", len(s) == 1 and s[0]["do"] == "holdkeys" and abs(s[0]["seconds"] - 1.2) < 0.01, s)
    # From the system itself: a held key repeats, and that ended the watching with an error (2026-12-27).
    import Quartz as Q
    r, caught, real = recorder(two()), [], Q.CGEventTapCreate
    Q.CGEventTapCreate = lambda *a: caught.append(a[4])
    r.start()
    Q.CGEventTapCreate = real
    for down, again in ((True, 0), (True, 1), (True, 1), (False, 0)):
        e = Q.CGEventCreateKeyboardEvent(None, 1, down)
        Q.CGEventSetIntegerValueField(e, Q.kCGKeyboardEventAutorepeat, again)
        caught[0](None, Q.kCGEventKeyDown if down else Q.kCGEventKeyUp, e, None)
    check("a held key is taken in: down, its repeats, up", [(x.kind, x.again) for x in r.queue] == [("key", False), ("key", True), ("key", True), ("keyup", False)], list(r.queue))
    # In full screen the title bar is a window of its own in front of the real one.
    strip = win(9, box=(0, 33, 1470, 32), title="")
    r = recorder(Desk(strip, win(1, box=(0, 33, 1470, 923))))
    feed(r, *key(1, 1, "s", hold=2), *key(4, 0, "a"))
    d = r.result()
    check("keys belong to the real window, not to its title bar", len(d["windows"]) == 1 and {e["w"] for e in d["events"]} == {0}, d["windows"])
    r = Run(d, Desk(strip, win(1, box=(0, 33, 1470, 923))), times=2).end()
    keys = [(g[0], g[1], g[2]) for g in r.app.got]
    check("shown in full screen, played in full screen, held as long", r.why == "times" and len([k for k in keys if k[1] == "keyup"]) == 4 and abs(keys[1][0] - keys[0][0] - 2) < 0.05, (r.why, r.told[-1:], keys))
    r = recorder(two())
    feed(r, *click(1, 230, 215), raw("down", 2, 230, 215, pid=100))
    d = r.result()
    check("a button still down when the watching ends is let go in what is kept", [e["k"] for e in d["events"]] == ["down", "up", "down", "up"], [e["k"] for e in d["events"]])
    r = recorder(two())
    feed(r, raw("down", 1, 200, 200, pid=100), *[raw("move", 1 + i / 50, 200 + i * 5, 200, mx=5, pid=100) for i in range(1, 40)], raw("up", 2, 395, 200, pid=100))
    s = steps.steps(r.result()["events"])
    check("a drag is one step", [x["do"] for x in s] == ["drag"], s)
    r = recorder(two())
    r.start = lambda: True
    for i in range(record.QUEUE + 50):
        r.give(raw("move", i, 200, 200))
    check("a flood is bounded, and known to have lost something", len(r.queue) == record.QUEUE and r.lost == 50, r.lost)
    r = recorder(two())
    feed(r, *[x for i in range(100) for x in click(1 + i * 0.1, 230, 215)])
    check("a hundred clicks are a hundred clicks", sum(e["k"] == "down" for e in r.result()["events"]) == 100, "")
    desk = two()
    rng = np.random.default_rng(1)
    desk.trees[1], desk.pictures[1] = None, rng.integers(0, 255, (600, 800), dtype=np.uint8)
    r = recorder(desk)
    feed(r, *[x for i in range(50) for x in click(1 + i * 0.1, 400, 300)])
    d = r.result()
    check("a control without a name is kept as one small picture, however often it is clicked", len(d["pictures"]) == 1 and "v" in d["events"][0], len(d["pictures"]))


# ---- playing: how often, when, in what order ----------------------------------------------------------------------------
def test_play():
    r = Run(shown(*[("click", i * 0.05, 100 + i, 100) for i in range(100)]), times=1).end()
    check("100 clicks: 100 presses and 100 releases, in order", (r.app.n("down"), r.app.n("up"), r.why) == (100, 100, "times") and [g[3] for g in r.app.got if g[1] == "down"] == [200.0 + i for i in range(100)], (r.app.n("down"), r.why))
    at = [g[0] for g in r.app.got if g[1] == "down"]
    off = max(abs((b - at[0]) - i * 0.05) for i, b in enumerate(at))
    print(f"  100 clicks over 5 s: furthest any was from its moment {off * 1000:.2f} ms")
    check("each within 15 ms of its moment", off < 0.015, off)

    r = Run(shown(("click", 0, 100, 100), ("click", 0.1, 200, 100)), times=20).end()
    check("twenty rounds are exactly twenty", (r.p.done, r.app.n("down"), r.app.n("up")) == (20, 40, 40), (r.p.done, r.app.n("down")))
    r = Run(shown(("click", 0, 100, 100), ("key", 0.1, 0)), seconds=2).end()
    check("two seconds are two seconds", r.why == "time" and abs(r.took - 2) < 0.06 and r.app.balanced(), (r.why, r.took))
    r = Run(shown(("hold", 0, 13, 0.6)), times=3, gap=0).end()
    gaps = [b[0] - a[0] for a, b in zip([g for g in r.app.got if g[1] == "keyup"], [g for g in r.app.got if g[1] == "key"][1:])]
    check("no gap asked for: none between rounds", max(gaps) < 0.01, gaps)
    r = Run(shown(("key", 0, 0)), times=3, gap=0.3).end()
    downs = [g[0] for g in r.app.got if g[1] == "key"]
    check("a gap asked for is kept", all(abs(b - a - 0.32) < 0.02 for a, b in zip(downs, downs[1:])), downs)

    demo = shown(("key", 0, 55), ("key", 0.001, 8))
    demo["events"] = [{"t": 0, "k": "key", "c": 55, "s": "", "w": 0}, {"t": .05, "k": "key", "c": 8, "s": "c", "w": 0}, {"t": .1, "k": "keyup", "c": 8, "w": 0}, {"t": .15, "k": "keyup", "c": 55, "w": 0}]
    r = Run(demo, times=1).end()
    check("a shortcut: command is down while C is pressed", [(g[1], g[2], 55 in g[5]) for g in r.app.got] == [("key", 55, True), ("key", 8, True), ("keyup", 8, True), ("keyup", 55, False)], r.app.got)
    demo["events"] = [{"t": 0, "k": "key", "c": 13, "s": "w", "w": 0}, {"t": .1, "k": "key", "c": 49, "s": " ", "w": 0}, {"t": .2, "k": "key", "c": 2, "s": "d", "w": 0},
                      {"t": .4, "k": "keyup", "c": 49, "w": 0}, {"t": .5, "k": "keyup", "c": 13, "w": 0}, {"t": .6, "k": "keyup", "c": 2, "w": 0}]
    r = Run(demo, times=1).end()
    check("three keys down at once, let go in the order shown", max(len(g[5]) for g in r.app.got) == 3 and [g[2] for g in r.app.got if g[1] == "keyup"] == [49, 13, 2], r.app.got)
    r = Run(shown(("down", 0, 100, 100), ("move", .1, 100, 100), ("move", .5, 300, 200), ("up", .6, 300, 200)), times=1).end()
    moves = [g for g in r.app.got if g[1] == "move"]
    check("a drag glides with the button down, and ends where it ended", len(moves) > 25 and all(g[6] == {0} for g in moves) and r.app.got[-1][3:5] == (400, 300), (len(moves), r.app.got[-1]))
    r = Run(shown(*[("key", i * 0.012, i % 5) for i in range(200)]), times=1).end()
    check("200 keys, 80 a second: none missed, none twice", (r.app.n("key"), r.app.n("keyup")) == (200, 200), (r.app.n("key"), r.app.n("keyup")))

    # Speed while it runs: the place in the round is kept.
    r = Run(shown(*[("key", i * 0.1, 0) for i in range(30)]), times=1)
    until(lambda: r.app.n("key") >= 10)
    r.order("speed", x=2.0)
    r.end()
    downs = [g[0] for g in r.app.got if g[1] == "key"]
    before, after = np.diff(downs[:9]).mean(), np.diff(downs[13:]).mean()
    check("twice as fast from the next key on, nothing lost or repeated", len(downs) == 30 and abs(before - .1) < .01 and abs(after - .05) < .006, (len(downs), before, after))
    r = Run(shown(*[("key", i * 0.05, 0) for i in range(6)]), times=1, speed=0.5).end()
    check("half speed takes twice as long", abs((r.app.got[-1][0] - r.app.got[0][0]) - 0.54) < 0.03, r.app.got[-1][0] - r.app.got[0][0])
    r = Run(shown(("key", 0, 0), ("key", .1, 1)), times=100)
    until(lambda: r.p.done >= 3)
    r.order("left", times=10)
    r.end()
    check("only ten more times", 13 <= r.p.done <= 14 and r.app.balanced(), r.p.done)
    r = Run(shown(("key", 0, 0), ("key", .1, 1)), seconds=0.6)
    r.order("more", seconds=0.7)
    r.end()
    check("another while longer", abs(r.took - 1.3) < 0.06, r.took)
    r = Run(shown(("key", 0, 0), ("click", .5, 10, 10), ("key", 1.0, 1)), times=1)
    until(lambda: r.app.n("keyup") == 1)
    r.order("skip")
    r.end()
    check("skip this step: the click is left out, the rest isn't", r.app.n("down") == 0 and [g[2] for g in r.app.got if g[1] == "key"] == [0, 1], r.app.got)
    r = Run(shown(("key", 0, 0), ("key", .3, 1), ("key", .6, 2)), times=1)
    until(lambda: r.app.n("key") == 2)
    r.order("restart")
    r.end()
    check("start again: from the first step", [g[2] for g in r.app.got if g[1] == "key"] == [0, 1, 0, 1, 2], [g[2] for g in r.app.got if g[1] == "key"])

    # Something slow in between must not be followed by a burst.
    desk = Desk(win(1))
    r = Run(shown(*[("key", i * 0.05, 0) for i in range(20)]), desk, times=1)
    real, once = desk.focused, []
    desk.focused = lambda pid: (time.sleep(0.5), once.append(1), None)[2] if r.app.n("key") == 5 and not once else real(pid)
    r.end()
    downs = [g[0] for g in r.app.got if g[1] == "key"]
    check("after half a second of delay the keys keep their distance", len(downs) == 20 and min(np.diff(downs)) > 0.035, min(np.diff(downs)))
    check("the joint of a single click isn't a machine gun", steps.joint(shown(("click", 0, 1, 1))["events"]) == steps.JOINT, "")


# ---- where: windows, buttons that move, conditions ------------------------------------------------------------------------
def test_place():
    known = {"role": "AXButton", "label": "Next", "dx": 30, "dy": 15, "w": 80, "h": 30}
    demo = shown(("click", 0, 130, 115, known))
    where = lambda r: [g[3:5] for g in r.app.got if g[1] == "down"]
    r = Run(demo, Desk(win(1, tree=tree(button("Next", 100, 100)))), times=1).end()
    check("in its place: pressed there", where(r) == [(230, 215)], where(r))
    r = Run(demo, Desk(win(1, box=(300, 50, 800, 600), tree=tree(button("Next", 100, 100)))), times=1).end()
    check("the window moved: pressed there", where(r) == [(430, 165)], where(r))
    r = Run(demo, Desk(win(1, tree=tree(button("Delete", 100, 100), button("Next", 500, 400)))), times=1).end()
    check("the button moved, another took its place: the right one is pressed, and let go there", where(r) == [(630, 515)] and r.app.got[-1][3:5] == (630, 515), r.app.got)
    r = Run(demo, Desk(win(1, box=(100, 100, 1000, 700), tree=tree(button("Next", 700, 600), size=(1000, 700)))), times=1).end()
    check("the window has another size: found by its name", where(r) == [(830, 715)], where(r))
    r = Run(shown(("click", 0, 130, 115)), Desk(win(1, box=(100, 100, 1000, 700))), times=1)
    check("another size and nothing to recognise: it asks, and presses nothing", until(r.paused) and not where(r) and "another size" in r.reason(), r.reason())
    r.stop()

    page = tree()
    desk = Desk(win(1, tree=page))
    r = Run(demo, desk, times=1)
    time.sleep(0.7)
    check("a slow page: nothing is pressed meanwhile", not r.app.got, r.app.got)
    page.kids.append(button("Next", 100, 100, on=False))
    time.sleep(0.4)
    check("there but not to be pressed yet: still nothing", not r.app.got, r.app.got)
    page.kids[0].on = True
    r.end()
    check("then it is pressed once", len(where(r)) == 1 and r.why == "times", (where(r), r.why))
    r = Run(demo, Desk(win(1, tree=tree(button("Other", 100, 100)))), times=1, patience=0.4)
    check("it never comes: paused with the reason, nothing pressed", until(r.paused) and not r.app.got and "Next" in r.reason(), r.reason())
    r.stop()
    r = Run(demo, Desk(win(1, tree=tree(button("Next", 300, 100), button("Next", 500, 100)))), times=1, patience=0.3)
    check("two of them: no guess", until(r.paused) and not r.app.got and "more than one" in r.reason(), r.reason())
    r.stop()
    r = Run(shown(("click", 0, 130, 115)), Desk(win(1, tree=tree(button("Delete", 100, 100)))), times=1, exact=True)
    check("exactly the same spot, but a Delete button lies there now: not pressed", until(r.paused) and not r.app.got, r.reason())
    r.stop()

    r = Run(shown(("click", 0, 130, 115)), Desk(win(1, tree=tree(button("Delete", 100, 100)))), times=1)
    check("nor when what was clicked had no name", until(r.paused) and not r.app.got and "Delete" in r.reason(), r.reason())
    r.stop()

    # By sight.
    rng = np.random.default_rng(2)
    was, now = np.full((600, 800), 230, np.uint8), np.full((600, 800), 230, np.uint8)
    icon = rng.integers(0, 255, (24, 40), dtype=np.uint8)
    was[100:124, 100:140], now[400:424, 500:540] = icon, icon
    import base64
    patch = was[92:132, 84:156]
    demo2 = shown(("click", 0, 120, 112))
    demo2["pictures"] = [base64.b64encode(patch.tobytes()).decode()]
    demo2["events"][0].update(v=0, vw=72, vx=36, vy=20)
    desk = Desk(win(1))
    desk.pictures[1] = now
    r = Run(demo2, desk, times=1).end()
    check("a button without a name that moved is found by its picture", where(r) == [(620, 512)], (where(r), r.reason()))
    both = now.copy()
    both[100:124, 300:340] = icon
    desk = Desk(win(1))
    desk.pictures[1] = both
    r = Run(demo2, desk, times=1, patience=0.3)
    check("two that look the same: no guess", until(r.paused) and not r.app.got, r.reason())
    r.stop()
    desk = Desk(win(1))
    desk.pictures[1] = rng.integers(0, 255, (600, 800), dtype=np.uint8)
    r = Run(demo2, desk, times=1, patience=0.3)
    check("nothing that looks like it: nothing pressed", until(r.paused) and not r.app.got, r.reason())
    r.stop()

    # What must pause it.
    keys = shown(*[("key", i * 0.1, 0) for i in range(100)])

    def upset(name, change, words, demo=keys):
        desk = Desk(win(1), win(2, 200, "Notes", NOTES, (950, 100, 400, 400), "Note"))
        r = Run(demo, desk, times=5)
        until(lambda: len(r.app.got) >= 4)
        change(desk)
        ok = until(r.paused, 3)
        n = len(r.app.got)
        time.sleep(0.25)
        check(name, ok and len(r.app.got) == n and r.app.balanced() and words in r.reason(), (ok, len(r.app.got) - n, r.reason()))
        r.stop()
    upset("the user goes to another app", lambda d: setattr(d, "f", 200), "in front")
    upset("the app is gone", lambda d: d.w.pop(0), "closed")
    upset("the window leaves the screen", lambda d: d.w[0].update(shown=False), "on screen")
    upset("a dialog nobody expected", lambda d: setattr(d, "dialog", (9, "Save changes")), "Save changes")
    upset("the screen is locked", lambda d: setattr(d, "lock_", True), "locked")
    upset("the permission is taken away", lambda d: setattr(d, "allowed", False), "allowed")
    upset("a screen is unplugged", lambda d: setattr(d, "displays", ()), "screen")
    upset("the cursor lands in a password field", lambda d: setattr(d, "focus", El("AXTextField", "Password")), "password")
    hold = shown(("hold", 0, 13, 5))
    desk = Desk(win(1), win(2, 200, "Notes", NOTES))
    r = Run(hold, desk, times=1)
    until(lambda: r.app.n("key") == 1)
    desk.f, t = 200, time.monotonic()
    until(lambda: r.app.n("keyup") == 1)
    print(f"  switching apps while a key is held: let go after {(time.monotonic() - t) * 1000:.0f} ms")
    check("switching apps while a key is held lets it go at once", time.monotonic() - t < 0.4 and r.app.balanced(), time.monotonic() - t)
    r.stop()
    desk = Desk(win(1))
    r = Run(keys, desk, times=1)
    until(lambda: len(r.app.got) >= 4)
    r.p.awake -= 60  # a minute the Mac slept
    check("after the Mac slept it waits for the user", until(r.paused, 3) and "asleep" in r.reason(), r.reason())
    n = r.app.n("key")
    r.order("resume")
    check("and goes on when told", until(lambda: r.app.n("key") > n, 2), r.told[-2:])
    r.stop()

    # What the system hands out while a window is read has to be given back: a playing can go on for an hour.
    import objc
    import resource
    from Foundation import NSMutableData
    grew = {}
    for name in ("pool", "none"):
        page = tree(button("A", 0, 0), button("B", 0, 0), button("C", 0, 0))
        desk = Desk(win(1, tree=page))
        reads, role = [0], desk.role

        def handed(el, role=role, reads=reads):
            reads[0] += 1
            NSMutableData.dataWithLength_(3_000_000).mutableBytes()[:] = b"x" * 3_000_000
            return role(el)
        desk.role = handed
        if name == "pool":
            desk.pool = objc.autorelease_pool
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        Run(shown(("key", 0, 0), ("key", .4, 1)), desk, seconds=4, until={"kind": "appears", "what": "finished"}).end()
        grew[name] = ((resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / 1e6, reads[0])
    print(f"  reading a window that hands out 3 MB each time: grew {grew['pool'][0]:.0f} MB giving it back, {grew['none'][0]:.0f} MB without")
    check("reading a window over and over doesn't pile up memory", grew["pool"][0] < 40 < grew["none"][0] and grew["pool"][1] == grew["none"][1] >= 10, grew)

    # Several windows, conditions, rows.
    ws = [{"app": "Safari", "bundle": SAFARI, "title": "Page", "w": 800, "h": 600, "id": 1, "pid": 100}, {"app": "Notes", "bundle": NOTES, "title": "Note", "w": 400, "h": 400, "id": 2, "pid": 200}]
    d = shown(("click", 0, 10, 10), windows=ws)
    d["events"] += [{"t": .1, "k": "app", "w": 1}, {"t": .2, "k": "down", "b": 0, "n": 1, "x": 5, "y": 5, "w": 1}, {"t": .22, "k": "up", "b": 0, "n": 1, "x": 5, "y": 5, "w": 1}]
    desk = Desk(win(1), win(2, 200, "Notes", NOTES, (950, 100, 400, 400), "Note"))
    r = Run(d, desk, times=2).end()
    check("a demonstration through two apps goes through both, each time", where(r) == [(110, 110), (955, 105)] * 2, (where(r), r.reason()))
    for kind, before, after in (("appears", [button("A", 0, 0), button("B", 0, 0)], [button("Finished", 0, 0)]),
                                ("disappears", [button("Finished", 0, 0), button("B", 0, 0)], [button("A", 0, 0), button("C", 0, 0)]),
                                ("progress", [button("A", 0, 0), El("AXProgressIndicator", "", value=0.4)], [button("A", 0, 0), El("AXProgressIndicator", "", value=1.0)])):
        page = tree(*before)
        r = Run(shown(("key", 0, 0), ("key", .1, 1)), Desk(win(1, tree=page)), until={"kind": kind, "what": "finished"})
        time.sleep(0.8)
        going = r.why is None
        page.kids[:] = after + [button("Z", 0, 0)]
        r.end(4)
        check(f"until something {kind}: goes on, then ends", going and r.why == "until", (going, r.why, r.reason()))
    r = Run(shown(("key", 0, 0)), Desk(win(1)), until={"kind": "appears", "what": "finished"})
    check("until something it has no way to see: says so", until(r.paused, 3) and "doesn't tell me" in r.reason(), r.reason())
    r.stop()
    rows = [El("AXRow", f"r{i}", (0, 40 * i, 800, 40), [El("AXCell", f"r{i}", (0, 40 * i, 800, 40))]) for i in range(6)]
    page = tree(El("AXTable", "", (0, 0, 800, 600), rows))
    desk = Desk(win(1, tree=page))
    rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, desk)
    rec.take(record.Raw("down", 1, 150, 160, pid=100))
    rec.take(record.Raw("up", 1.02, 150, 160, pid=100))
    r = Run(rec.result(), desk, each_row=True).end(8)
    check("the next row each time, until there are none", [round((y - 100) // 40) for _, y in where(r)] == [1, 2, 3, 4, 5] and "no more rows" in r.why, (where(r), r.why))


# ---- stopping -----------------------------------------------------------------------------------------------------------
def test_stop():
    late = []
    for _ in range(15):
        r = Run(shown(("hold", 0, 13, 30)), times=1)
        until(lambda: r.app.n("key") == 1)
        t = time.monotonic()
        r.hand.close()
        r.p.order({"do": "stop"})
        late.append(r.app.got[-1][0] - t if r.app.got[-1][1] == "keyup" else 9)
        r.t.join(2)
        check("cancelled while a key is held: it is let go", r.app.balanced() and not r.held.keys and r.why, r.app.got)
    print(f"  stopping with a key held: let go within {max(late) * 1000:.2f} ms at worst")
    check("within 20 ms", max(late) < 0.02, late)
    r = Run(shown(("down", 0, 100, 100), ("move", .1, 100, 100), ("move", 9, 500, 100), ("up", 10, 500, 100)), times=1)
    until(lambda: r.app.n("move") > 20)
    r.stop()
    check("cancelled in the middle of a drag: the button is let go, nothing after it", r.app.got[-1][1] == "up" and r.app.balanced(), r.app.got[-1])
    n = len(r.app.got)
    time.sleep(0.2)
    check("and nothing comes later", len(r.app.got) == n, "")
    r = Run(shown(("hold", 0, 13, 30)), times=1)
    until(lambda: r.app.n("key") == 1)
    r.theirs.add(13)
    r.stop()
    check("a key the user holds down too is left to them", r.app.n("keyup") == 0 and not r.held.keys, r.app.got)
    slow = Desk(win(1))
    slow.asking = lambda pid: time.sleep(1.0)
    r = Run(shown(("hold", 0, 13, 30)), slow, times=1)
    until(lambda: r.app.n("key") == 1)
    time.sleep(0.15)  # now it hangs in the app
    t = time.monotonic()
    r.hand.close()
    check("while the app doesn't answer, a stop still lets go at once", time.monotonic() - t < 0.02 and r.app.balanced(), time.monotonic() - t)
    r.stop()

    # Pause and resume.
    r = Run(shown(("hold", 0, 13, 1.0), ("key", 1.2, 0)), times=1)
    until(lambda: r.app.n("key") == 1)
    time.sleep(0.3)
    r.order("pause")
    until(r.paused)
    check("a pause lets go", r.app.balanced(), r.app.got)
    time.sleep(0.5)
    r.order("resume")
    r.end()
    ws = [g for g in r.app.got if g[2] == 13]
    held = sum(b[0] - a[0] for a, b in zip(ws[::2], ws[1::2]))
    check("resumed, the key is held for the rest of its time", len(ws) == 4 and abs(held - 1.0) < 0.05 and r.app.n("key") == 3, (held, len(ws)))
    r = Run(shown(("down", 0, 100, 100), ("move", .1, 100, 100), ("move", 1, 300, 100), ("up", 1.1, 300, 100), ("click", 1.5, 50, 50)), times=1)
    until(lambda: r.app.n("move") > 20)
    r.order("pause")
    until(r.paused)
    r.order("resume")
    r.end()
    check("a pause in a drag doesn't press again in the middle: it goes on with the next step", r.app.n("down") == 2 and r.app.n("up") == 2, (r.app.n("down"), r.app.n("up")))
    r = Run(shown(*[("key", i * .1, 0) for i in range(5)]), seconds=1.0)
    time.sleep(0.4)
    r.order("pause")
    until(r.paused)
    time.sleep(0.8)
    r.order("resume")
    r.end()
    check("the time asked for doesn't run while paused", abs(r.took - r.p.paused_for - 1.0) < 0.03 and r.p.paused_for >= 0.75, (r.took, r.p.paused_for))

    # The user's own hands.
    events = []
    w = play.Watch(lambda why: events.append("stop"), lambda: events.append("pause"), "escape")
    w.since = -99  # long under way
    w.see("key", 53, 0, 0, play.TAG, 1.0)
    w.see("key", 0, 0, 0, play.TAG, 1.0)
    check("its own keys are neither the stop key nor the user", not events, events)
    w.see("key", 53, 0, 0, 0, 1.1)
    w.see("click", 0, 0, 0, 0, 1.2)
    w.see("move", 0, 0, 3, 0, 5.0)
    check("Esc stops, a click pauses, a bumped mouse does nothing", events == ["stop", "pause"], events)
    for i in range(6):
        w.see("move", 0, 0, 4, 0, 6 + i / 100)
    check("moving the mouse on purpose pauses", events[2:3] == ["pause"] and set(events[2:]) == {"pause"}, events)
    w = play.Watch(lambda why: events.append("combo"), lambda: None, "ctrl+option+period")
    w.see("key", 47, 0x40000, 0, 0, 1)
    w.see("key", 47, 0xC0000 | 0x101, 0, 0, 1)
    check("another stop key can be chosen", events.count("combo") == 1, events)

    # The events themselves, as the system would get them.
    import Quartz as Q
    ev = play.Events()
    F = Q.CGEventGetIntegerValueField
    e = ev.make({"k": "down", "b": 0, "n": 2}, 10, 20, set(), {0})
    check("a double click says so, and says whose it is", F(e, Q.kCGMouseEventClickState) == 2 and F(e, Q.kCGEventSourceUserData) == play.TAG and Q.CGEventGetType(e) == Q.kCGEventLeftMouseDown, "")
    e = ev.make({"k": "key", "c": 8}, 0, 0, {55, 8}, set())
    check("command C carries command", Q.CGEventGetFlags(e) & Q.kCGEventFlagMaskCommand and F(e, Q.kCGKeyboardEventKeycode) == 8, "")
    e = ev.make({"k": "move", "mx": 7, "my": -2}, 5, 5, set(), {1})
    check("moving with the right button down is a right drag, with how far it moved", Q.CGEventGetType(e) == Q.kCGEventRightMouseDragged and F(e, Q.kCGMouseEventDeltaX) == 7, "")
    check("a key's release carries no modifier of its own", not Q.CGEventGetFlags(ev.make({"k": "keyup", "c": 56}, 0, 0, set(), set())) & Q.kCGEventFlagMaskShift, "")


# ---- the player as a process ------------------------------------------------------------------------------------------------
def test_process():
    def start(demo, **job):
        file = tempfile.mkstemp()[1]
        p = subprocess.Popen([sys.executable, "-m", "jarvis.demo.play", file], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, cwd=Path(__file__).resolve().parent.parent)
        p.stdin.write(json.dumps({"demo": demo, "dry": True, **job}) + "\n")
        p.stdin.flush()
        return p, file

    def last(p):
        return json.loads(p.stdout.read().strip().splitlines()[-1])
    p, file = start(shown(("hold", 0, 13, 30)), times=1)
    def held():
        try:
            return play.Held(file).read()
        except ValueError:  # the player hasn't filled it yet
            return {"keys": None}
    check("the player's process holds the key, and says so where others can see", until(lambda: held()["keys"] == {13}), held())
    t = time.monotonic()
    p.send_signal(signal.SIGTERM)
    p.wait(3)
    check("told to stop from outside: ends by itself with nothing held", last(p)["held"] == 0 and held()["keys"] == set(), held())
    print(f"  SIGTERM to gone: {(time.monotonic() - t) * 1000:.0f} ms")
    p, file = start(shown(("hold", 0, 13, 30)), times=1)
    until(lambda: held()["keys"] == {13})
    p.stdin.close()  # Jarvis died
    p.wait(3)
    check("Jarvis gone: the player lets go and ends", held()["keys"] == set() and p.returncode == 0, (held(), p.returncode))
    p, file = start(shown(("hold", 0, 13, 30), ("click", 31, 5, 5)), times=1)
    until(lambda: held()["keys"] == {13})
    p.kill()
    p.wait(3)
    freed, real = [], play.Events
    play.Events = lambda: type("E", (), {"post": lambda self, e, *a: freed.append((e["k"], e.get("c")))})()
    try:
        left = play.let_go_for(file)
    finally:
        play.Events = real
    check("the player killed with a key down: the key is let go from outside", freed == [("keyup", 13)] and left == [13] and held()["keys"] == set(), (freed, left))

    # A stop while the machine is busy with something else, as when the model is thinking.
    busy = [subprocess.Popen([sys.executable, "-c", "import time\ne=time.time()+6\nwhile time.time()<e: sum(range(9999))"]) for _ in range(4)]
    took = []
    for _ in range(5):
        p, file = start(shown(("hold", 0, 13, 30)), times=1)
        until(lambda: held()["keys"] == {13})
        t = time.monotonic()
        p.stdin.write('{"do": "stop"}\n')
        p.stdin.flush()
        until(lambda: held()["keys"] == set())
        took.append(time.monotonic() - t)
        p.wait(3)
    for b in busy:
        b.wait()
    print(f"  stop with four busy processes beside it: {sorted(took)[2] * 1000:.0f} ms, {max(took) * 1000:.0f} at worst")
    check("a stop while the Mac is busy takes under 100 ms", max(took) < 0.1, took)


# ---- the sentences and what comes of them, with a model that plays a script --------------------------------------------------
class Brain:
    def __init__(self, *says): self.says, self.asked = list(says), []
    def write_text(self, messages, max_tokens=0):
        if "with one word" in messages[0]["content"]:  # the second look, which agrees here; the real model is scored in scripts/check_demonstrations.py
            return "DEMONSTRATE, REPEAT, ACT"
        self.asked.append(messages[0]["content"])
        return self.says.pop(0) if self.says else '{"do": "none"}'


class Yes:
    def __init__(self, yes=True): self.yes, self.asked = yes, []
    def ask(self, q): self.asked.append(q); return self.yes


class Agent:
    from_phone = False
    def __init__(self, *says, yes=True): self.brain, self.confirmer = Brain(*says), Yes(yes)


def test_meaning():
    """What the code does with a reading, whatever the model said: with a scripted one. The real model is scored in scripts/check_unseen.py."""
    from jarvis.demo import amounts, edits, ends, task
    from scripts.check_unseen import FIVE, order
    say = lambda kind, what="": lambda p: '{"ends": "%s", "what": "%s"}' % (kind, what)
    for said in ("until I tell you to stop", "until you hear me say stop", "till I ask you to finish", "unless I interrupt", "until you're told to stop"):
        got = ends.read(f"do this {said}", False, say("APPEARS", "stop"))
        check(f"{said}: theirs, even when the model says a thing appears", got.kind == ends.USER, got)
    check("the stop button appears: on the screen", ends.read("repeat until the Stop button appears", False, say("APPEARS", "Stop button")).data()["what"] == "Stop", "")
    check("a word that wasn't said is not waited for", ends.read("repeat until the green one appears", False, say("APPEARS", "Finished")).kind == ends.UNCLEAR, "")
    check("going away is never read as coming", ends.read("do it until Loading goes away", False, say("APPEARS", "Loading")).kind == ends.DISAPPEARS, "")
    check("nothing that can be seen: asked", ends.read("do it until it feels right", False, say("PERSON")).kind in (ends.UNCLEAR, ends.USER) and ends.read("do it until the mood changes", False, say("VAGUE")).kind == ends.UNCLEAR, "")
    check("an amount is all there is to it", ends.read("stop after ten minutes", True, say("AMOUNT")) is None, "")
    for said, want in (("10minutes", 600), ("10mins", 600), ("half an hour", 1800), ("a minute and a half", 90), ("one and a half minutes", 90), ("1 minute 30 seconds", 90), ("five, no, ten minutes", 600)):
        check(f"{said} is {want} s", amounts.read(said).seconds == want, amounts.read(said))
    check("an amount that can't be made out is asked about, not dropped", amounts.read("do it for some minutes").unread, "")

    pause = lambda d: [round(edits._pause(d, s), 1) for s in edits.listed(d)]
    new = edits.apply(FIVE, "remove", [2, 3])
    check("steps left out, the recording itself unchanged", order(new) == [1, 4, 5] and order(FIVE) == [1, 2, 3, 4, 5], order(new))
    check("longer at one step only", pause(edits.apply(FIVE, "longer", [5], 2)) == pause(FIVE)[:4] + [round(pause(FIVE)[4] + 2, 1)], "")
    check("the number they said wins over the model's", edits.read("leave out the second step", FIVE, None, lambda p: '{"op": "remove", "steps": [4]}')["steps"] == [2], "")

    s = session.Session()
    s.demo, s.demo_at, went = FIVE, time.monotonic(), []
    s.play = lambda demo, wish, agent, name="", rounds=0, paused=False: went.append(([e.get("o") for e in demo["events"][:0]] or [e["o"] for x in edits.listed(demo) for e in [demo["events"][x["from"]]] if "o" in e], wish, rounds)) or ""
    s.command("Leave out the last step", Agent('{"do": "edit"}', '{"op": "remove", "steps": [5]}'))
    check("a correction starts nothing", order(s.demo) == [1, 2, 3, 4] and not went, went)
    s.command("Put that back", Agent('{"do": "undo"}'))
    check("and can be taken back", order(s.demo) == [1, 2, 3, 4, 5], order(s.demo))
    s.command("Play it without the last step", Agent('{"do": "go"}', '{"op": "remove", "steps": [5]}'))
    check("said along with play it, it is for that once", went[-1][0] == [1, 2, 3, 4] and order(s.demo) == [1, 2, 3, 4, 5], went)
    went.clear()
    asked = s.command("Do that until the mood changes", Agent('{"do": "go"}', '{"ends": "VAGUE"}'))
    check("an ending that can't be seen is asked about first", "say stop" in asked and not went, asked)
    s.command("Until I say stop", Agent())
    check("and the answer starts it", went and went[-1][1].forever, went)

    cell = lambda k: {"role": "AXCell", "label": "", "dx": 5, "dy": 5, "w": 80, "h": 30, "row": k, "rows": 9, "rx": 40, "ry": 10}
    rows = lambda *ks: shown(*[x for i, k in enumerate(ks) for x in (("click", i * 3, 50, 40 * k, cell(k)), ("key", i * 3 + 1, 48))])
    s.demo, s.wish = rows(2), read.Wish()
    went.clear()
    asked = s.command("Do that five times", Agent('{"do": "go"}'))
    check("one row shown: next or same, asked once", "next row" in asked and not went, asked)
    s.command("The next one each time", Agent())
    check("answered: the next row each time", went and went[-1][1].rows is True and went[-1][1].times == 5, went)
    s.demo, s.wish = rows(2, 3), read.Wish()
    went.clear()
    try:
        got = task.rounds(s.demo)
        check("two rows shown one after the other: it was going down the rows", got["n"] == 2 and got["by"] == 1, got)
    finally:
        s.demo = None
    check("a pattern that isn't one is not claimed", task.rounds(rows(2, 5, 3)) is None, "")
    s.note = "There's no Safari window. I've paused."
    r = Run(shown(("key", 0, 0), ("key", .05, 1)), times=4, gap=0.02)
    until(lambda: len(r.app.got) > 1)
    r.order("gap", x=0.4)
    r.end(5)
    downs = [g[0] for g in r.app.got if g[1] == "key"]
    check("a longer wait between rounds, asked for while it plays, is waited", len(downs) == 8 and .38 < downs[6] - downs[5] < .47, [round(b - a, 3) for a, b in zip(downs, downs[1:])])
    r = Run(shown(("key", 0, 0), ("key", .1, 1)), times=2, gap=0.4, speed=2)
    r.end(5)
    downs = [g[0] for g in r.app.got if g[1] == "key"]
    check("a wait that was said is that long at double speed too", len(downs) == 4 and .38 < downs[2] - downs[1] < .47, [round(b - a, 3) for a, b in zip(downs, downs[1:])])
    # First-sight misses of 24 December that would have pressed or changed something nobody asked for. The model's answer is the wrong one it gave.
    def hears(said, state, *replies):
        left = list(replies)
        return read.understand(said, state, "", [], lambda p: left.pop(0) if len(left) > 1 else left[0], FIVE, 3 if state == "playing" else None)
    w = hears("so just to check, what are you going to do when I say go", "shown", '{"do": "go"}')
    check("a question starts nothing", w.do == "show", w)
    w = hears("copy the first line", "shown", '{"do": "go"}', "NOTHING", "object - STEPS")
    check("an order of its own starts nothing", w.do == "none", w)
    w = hears("okay so the first click I only did to open the form, you shouldn't do that one", "shown", '{"do": "go"}')
    check("a step that shouldn't be done: left out, and nothing starts", w.do == "edit" and w.edits[0] == {"op": "remove", "steps": [1]}, w)
    w = hears("let the whole thing last one hour overall", "playing", '{"do": "change", "pace": "up"}', '{"op": "longer", "steps": [3]}', "NOTHING")
    check("an hour changes how long, not how fast", (w.do, w.seconds, w.faster) == ("change", 3600, None), w)
    w = hears("don't start the next one", "playing", '{"do": "last_round"}', "AFTER")
    check("the next one is a round, not step one", w.do == "last_round" and not w.edits, w)
    for said in ("stop the bloody thing", "stop the damn mouse", "cancel the whole business", "stop messing with my document", "stop the flipping robot"):
        w = hears(said, "playing", '{"do": "stop"}', "device", "object - OTHER")
        check(f"a stop is obeyed whatever else is said: {said}", w.do == "stop", w)
    check("the end of a showing isn't lost over an odd word", hears("right I'm done with the demo", "watching", '{"do": "done"}', "WAIT").do == "done", "")
    check("a song isn't what was shown", hears("play that song again", "watching", '{"do": "go"}', "ACT").do == "none", "")
    check("the timer's stop isn't the playing's", hears("stop the kitchen timer", "playing", '{"do": "stop"}').do == "none", "")
    less = edits.apply(edits.tag(FIVE), "remove", [2])
    check("step four stays step four after another is left out", edits.numbers("step four", less) == [3], edits.numbers("step four", less))
    r = Run(shown(("key", 0, 0), ("key", .1, 1)), times=1, paused=True)
    ok = until(r.paused) and not time.sleep(.3) and not r.app.got
    r.order("resume")
    check("changed while paused: it stays paused until they say resume", ok and r.end(3).why == "times" and r.app.n("key") == 2, (ok, r.app.got))
    s.stop()
    check("after a stop nothing old is said", s.take_trouble() == "", "")


def test_session():
    from jarvis import commitments, permissions
    home = Path(tempfile.mkdtemp())
    saved.FOLDER, commitments.DB = home / "routines", home / "a.sqlite3"
    permissions.accessibility_granted = lambda: True
    jobs = []

    class Pretend(session.Replay):
        """The real process, playing without pressing anything."""
        def __init__(self, job, *a, **k):
            jobs.append(job)
            super().__init__({**job, "dry": True}, *a, **k)
    session.Replay = Pretend

    def fresh(demo=None, wish=None):
        s = session.Session()
        if demo:
            s.demo, s.demo_at, s.wish = demo, time.monotonic(), wish or read.Wish()
        return s
    quiet = shown(("click", 0, 130, 115, {"role": "AXButton", "label": "Next", "dx": 1, "dy": 1, "w": 80, "h": 30}), ("key", .2, 0), ("key", .4, 1))
    s = fresh(quiet)
    first = s.command("Do that three times", Agent('{"do": "go"}'))
    check("the first time ever it says how it is stopped", "pause" in first and "escape" in first, first)
    check("it plays as often as was said, with no model in between", s.replay.over.wait(8) and s.replay.told["rounds"] == 3, s.replay.told)
    a = Agent('{"do": "go"}')
    check("after that without a word", s.command("Again, do the same thing twice", a) == "" and s.replay.over.wait(8) and s.replay.told["rounds"] == 2 and len(a.brain.asked) == 1, s.replay.told)

    # "Try that again" when the step was made and nothing came of it.
    send = shown(("click", 0, 130, 115, {"role": "AXButton", "label": "Send", "dx": 1, "dy": 1, "w": 80, "h": 30}), ("click", 1, 330, 115, {"role": "AXButton", "label": "Next", "dx": 1, "dy": 1, "w": 80, "h": 30}))
    def held_up(demo, done, yes):
        s, a = fresh(demo), Agent('{"do": "retry"}', yes=yes)
        sent = []
        s.replay = type("R", (), {"live": True, "task": s.task, "job": {"demo": demo}, "ask": lambda self: {"stuck": {"step": 0, "why": "Nothing happened.", "looking for": "the button", **({"done": True} if done else {})}},
                                  "order": lambda self, do, **k: sent.append(do), "paused": True, "broken_off": lambda self: False, "ended": 0, "name": "", "shown": demo, "about": "that", "why": "Nothing happened.", "told": {}, "wish": read.Wish(), "guarded": False, "rounds": lambda self: 0})()
        s.state = lambda: "paused"
        s.command("Try that step again", a)
        return sent, len(a.confirmer.asked)
    check("sending once more is asked first, and a no is a no", held_up(send, True, False) == ([], 1), held_up(send, True, False))
    check("a yes sends it", held_up(send, True, True) == (["retry"], 1), held_up(send, True, True))
    check("not pressed yet: no question", held_up(send, False, False) == (["retry"], 0), held_up(send, False, False))
    check("a harmless step made again: no question", held_up(quiet, True, False) == (["retry"], 0), held_up(quiet, True, False))

    s = fresh(quiet)
    s.command("Keep doing this until I stop you", Agent('{"do": "go"}'))
    until(lambda: s.state() == "playing")
    a = Agent()
    check("pause and resume need no model", s.command("Pause.", a) == "" and until(lambda: s.state() == "paused") and s.command("Resume.", a) == "" and until(lambda: s.state() == "playing") and not a.brain.asked, s.state())
    s.command("Half speed", Agent('{"do": "change"}'))
    check("half speed is half", s.replay.job["speed"] == 0.5, s.replay.job["speed"])
    s.command("a bit faster", Agent('{"do": "change", "speed": 9}'))
    check("faster counts from the speed now, not from the model's number", abs(s.replay.job["speed"] - 0.56) < 0.01, s.replay.job["speed"])
    check("a sentence about something else is left to the rest of Jarvis", s.command("What's the weather in Delhi?", Agent('{"do": "none"}')) is None and s.state() == "playing", s.state())
    a, t = Agent(), time.monotonic()
    said = s.command("Stop.", a)
    s.replay.over.wait(3)
    check("stop: at once, without a word and without a model", said == "" and not a.brain.asked and s.replay.told["held"] == 0 and time.monotonic() - t < 0.5, (said, time.monotonic() - t))
    check("and being stopped is no trouble to speak of", s.take_trouble() == "", s.note)
    check("stop with nothing playing isn't taken from the music", s.command("Stop.", Agent()) is None, "")

    # The watchdog.
    s = fresh(quiet)
    session.SILENT_MOST = 1.0
    s.command("Keep repeating this forever", Agent('{"do": "go"}'))
    until(lambda: s.state() == "playing")
    until(lambda: s.replay.state == "playing")
    os.kill(s.replay.proc.pid, signal.SIGSTOP)  # it hangs
    t = time.monotonic()
    ended = s.replay.over.wait(6)
    print(f"  a player that hangs is ended after {time.monotonic() - t:.1f} s")
    check("a player that hangs is ended from outside, and the user hears of it", ended and until(lambda: "stopped" in s.note, 2), s.note)
    s = fresh(quiet)
    s.command("Keep repeating this forever", Agent('{"do": "go"}'))
    os.kill(s.replay.proc.pid, signal.SIGSTOP)  # before it has done anything at all
    ended = s.replay.over.wait(6)
    check("also one that hangs before it began", ended and until(lambda: "stopped" in s.note, 2), s.note)
    s.replay.proc.kill()
    session.SILENT_MOST = 5.0

    # What isn't simply repeated.
    lab = lambda label, bundle=SAFARI: shown(("click", 0, 130, 115, {"role": "AXButton", "label": label, "dx": 1, "dy": 1, "w": 80, "h": 30}),
                                             windows=[{"app": "X", "bundle": bundle, "title": "", "w": 800, "h": 600, "id": 1, "pid": 100}])
    for label, times, yes, plays in (("Send", 3, True, True), ("Send", 3, False, False), ("Send", 500, True, False), ("Send", None, True, False)):
        s, a, n = fresh(lab(label)), Agent('{"do": "go"}', yes=yes), len(jobs)
        reply = s.command(f"Do that {times} times" if times else "Keep doing this until I stop you", a)
        check(f"{label}, {times} times, answer {yes}: {'plays' if plays else 'does not'}", (len(jobs) > n) == plays and (not plays or "Send" in a.confirmer.asked[0] and "3 times" in a.confirmer.asked[0]), (reply, a.confirmer.asked))
        if plays:
            s.command("Another ten minutes", Agent('{"do": "change"}'))
            check("a yes for three times isn't one for ten minutes", s.replay.job["seconds"] is None, "")
            s.stop()
            s.replay.over.wait(3)
    s = fresh(lab("Pay now"))
    s.command("Do that twice", Agent('{"do": "go"}'))
    check("paying is never played: it waits for the user", until(lambda: s.state() == "paused") and "yours" in s.replay.why, s.replay.why)
    s.stop()
    s.replay.over.wait(3)
    ret = shown(("key", 0, 36), windows=[{"app": "Terminal", "bundle": "com.apple.Terminal", "title": "", "w": 1, "h": 1, "id": 1, "pid": 100}])
    check("return in a terminal or a chat asks first", [d for _, d, _ in steps.dangers(ret)] == ["ask"], steps.dangers(ret))
    check("a button without a name in a chat app asks too", [d for _, d, _ in steps.dangers(lab("", "net.whatsapp.WhatsApp"))] == ["ask"], "")
    a = Agent('{"do": "go"}')
    a.from_phone = True
    check("not from the phone", "at the Mac" in fresh(quiet).command("Repeat this 5 times", a), "")

    # Keeping, finding, changing.
    s = fresh(quiet, read.Wish(seconds=600))
    said = s.command("Save this as inventory update", Agent('{"do": "save", "name": "inventory update"}', "Goes to the next item and types two letters."))
    r = saved.exact("inventory update")
    check("saved under the name said, with its amount and what it does", said == "" and r["how"]["seconds"] == 600 and r["description"].startswith("Goes") and r["version"] == 1, said)
    check("only the user can read it", oct(next(saved.FOLDER.glob("*.json")).stat().st_mode)[-3:] == "600", "")
    s = fresh()
    s.command("Run my inventory update routine for 1 second", Agent('{"do": "run", "name": "inventory update"}'))
    check("run by name, with the time said now instead of the saved one", s.replay.over.wait(5) and jobs[-1]["seconds"] == 1.0 and until(lambda: saved.exact("inventory update")["runs"] == 1) and saved.exact("inventory update")["last_worked"], jobs[-1]["seconds"])
    a = Agent('{"do": "run"}', "1")
    s.command("Run the routine I taught you today", a)
    check("run by when it was taught: the model picks from the list", "taught today" in a.brain.asked[1] and s.state() in ("playing", "shown", ""), a.brain.asked[1])
    s.stop()
    s.replay.over.wait(3)
    check("one that isn't there is said not to be", "don't have" in fresh().command("Run the laundry routine", Agent('{"do": "run", "name": "laundry"}', "0")), "")
    said = fresh().command("Leave out the second step of the inventory update routine", Agent('{"do": "edit", "name": "inventory update"}', '{"op": "remove", "steps": [2]}'))
    r = saved.exact("inventory update")
    check("a step taken out: a new version, the old one kept", said == "" and r["version"] == 2 and [steps.words(x, r["demo"]) for x in steps.steps(r["demo"]["events"])] == ["click Next"] and len(r["older"]) == 1, (said, r["version"]))
    fresh().command("Leave out the first step of the inventory update routine", Agent('{"do": "edit", "name": "inventory update"}', '{"op": "remove", "steps": [1]}', yes=False))
    check("not without a yes", saved.exact("inventory update")["version"] == 2, "")
    three = shown(("click", 0, 130, 115, {"role": "AXButton", "label": "Next", "dx": 1, "dy": 1, "w": 80, "h": 30}), ("key", .5, 0), ("click", 1, 130, 115, {"role": "AXButton", "label": "Done", "dx": 1, "dy": 1, "w": 80, "h": 30}))
    new = session.cut(three, steps.steps(three["events"])[1], shown(("key", 0, 2), ("key", .3, 3)))
    said = [steps.words(x, new) for x in steps.steps(new["events"])]
    check("a step shown again takes the old one's place, the rest moves along", said == ["click Next", "type \u201cdf\u201d", "click Done"] and abs(new["seconds"] - 1.32) < 0.01, (said, new["seconds"]))
    from jarvis.ui import events
    boxes = []
    events.answer_box = lambda text, *a, **k: boxes.append(text)
    said = fresh().command("Show me what the inventory update routine does", Agent('{"do": "show", "name": "inventory update"}'))
    check("what it does, in words", "click Next" in said and "1. click Next" in boxes[0], said)
    fresh().command("Delete the inventory update routine", Agent('{"do": "delete", "name": "inventory update"}', yes=False))
    check("deleting needs a yes", saved.exact("inventory update"), "")
    fresh().command("Delete the inventory update routine", Agent('{"do": "delete", "name": "inventory update"}'))
    check("then it is gone", saved.exact("inventory update") is None, "")

    # Watching, through the session.
    desk = Desk(win(1, tree=tree(button("Next", 100, 100))))
    from jarvis.demo import place
    place.Mac = lambda: desk
    record.Recorder.start = lambda self: True
    signs = []
    session.on_change = lambda *a: signs.append(a[:2])
    s = fresh()
    a = Agent('{"do": "watch", "seconds": 99}')
    said = s.command("Watch what I do and repeat it for one second straight", a)
    check("watch me: one word, and the sign is up", said == "Watching." and s.state() == "watching" and s.open() and signs[-1] == ("watching", "Watching you in Safari"), (said, signs))
    for i in range(3):
        s.recorder.take(record.Raw("down", 5 + i * .2, 230, 215, pid=100))
        s.recorder.take(record.Raw("up", 5.02 + i * .2, 230, 215, pid=100))
    said = s.command("That's it. Start.", Agent('{"do": "go"}'))
    check("that's it, start: plays for the time said at the beginning, without a word", said == "" and s.replay.over.wait(6) and s.replay.told["over"] == "time" and abs(s.replay.job["seconds"] - 1) < 1e-9, (said, s.replay.told))
    s.command("Keep going until I say stop", Agent('{"do": "go", "forever": true}'))
    check("it plays on", until(lambda: s.state() == "playing"), s.state())
    s.command("I don't want you to do this any more", Agent('{"do": "drop"}'))
    check("forgetting it while it plays stops it", s.replay.over.wait(2) and s.replay.stopping and s.demo is None, (s.state(), s.replay.told))
    check("the sign goes away at the end", until(lambda: signs[-1] == ("", ""), 0.5), signs[-1])
    s = fresh()
    s.command("Watch me", Agent('{"do": "watch"}'))
    check("nothing done: it says so", "didn't see" in s.command("Done", Agent('{"do": "done"}')) and s.state() == "", "")
    desk.w[0]["bundle"] = BANK
    check("it doesn't watch in System Settings or a password app", "stays yours" in s.command("Watch me", Agent('{"do": "watch"}')) and s.recorder is None, "")


if __name__ == "__main__":
    parts = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_")}
    for name in sys.argv[1:] or parts:
        began, was = time.monotonic(), good
        parts[name]()
        print(f"{name}: {good - was} right, {time.monotonic() - began:.0f} s", flush=True)
    print(f"{good} passed, {bad} failed")
    sys.exit(bool(bad))
