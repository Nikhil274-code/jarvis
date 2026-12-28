"""What was shown, done again where things have changed. The real recorder and the real player against a pretend app that answers what is pressed: judged
is which of its buttons got pressed, how often and when, never how many events were sent. The clocks and threads are real; nothing real is pressed.

    .venv/bin/python -m tests.adaptive [find wait results stop chance pictures real]      (parts can run side by side)
"""
import json
import sys
import threading
import time

import numpy as np

from jarvis.demo import know, play, record, steps
from jarvis.demo.place import looks
from tests import demonstrations as D
from tests.demonstrations import SAFARI, App, Desk, El, Run, button, check, tree, until, win


class World(Desk):
    """An app that does something when it is clicked. on: label -> what happens; deaf: labels whose next clicks get lost, and how many."""
    def __init__(self, *kids, box=(100, 100, 800, 600), on=None, deaf=None, slow=0.0):
        super().__init__(win(1, box=box, tree=tree(*kids, size=box[2:])))
        self.on, self.deaf, self.slow, self.pressed, self.typed, self.at_ = on or {}, dict(deaf or {}), slow, [], "", []

    @property
    def kids(self): return self.trees[1].kids

    def put(self, *kids): self.kids[:] = kids
    def later(self, seconds, do):
        t = threading.Timer(seconds, do)
        t.daemon = True
        t.start()

    def _slowly(self, got):
        end = time.monotonic() + self.slow
        while self.slow and time.monotonic() < end:  # an ordinary sleep is put off by up to 100 ms while a game is in front, and it would be the test that is slow
            time.sleep(0)
        return got

    def role(self, el): return self._slowly(el.role)
    def label(self, el): return self._slowly(el.label)

    def at(self, pid, x, y):
        el = super().at(pid, x, y)
        up = el
        while up is not None:  # what is scrolled out of its view can't be hit
            if up.role == "AXScrollArea" and not (up.box[1] <= y - self.w[0]["box"][1] < up.box[1] + up.box[3]):
                return self.trees[1]
            up = up.up
        return el

    def show(self, el):
        self.link(self.trees[1])
        area = el
        while area.role != "AXScrollArea":
            area = area.up
        by = area.box[1] + area.box[3] / 2 - el.box[1]

        def shift(e):
            e.box = (e.box[0], e.box[1] + by, *e.box[2:])
            for k in e.kids:
                shift(k)
        for k in area.kids:
            shift(k)

    def click(self, x, y):
        el = self.at(100, x, y)
        while el is not None and el.role not in know.CONTROLS:
            el = el.up
        if el is None or not el.on:
            return self.pressed.append(None)
        self.pressed.append(el.label)
        self.at_.append(time.monotonic())
        if self.deaf.get(el.label, 0) > 0:
            self.deaf[el.label] -= 1
        elif do := self.on.get(el.label):
            do()


class Hands(App):
    """The app gets what the player sends."""
    def __init__(self, world): super().__init__(); self.world = world

    def post(self, e, x, y, keys, buttons):
        super().post(e, x, y, keys, buttons)
        if e["k"] == "up":
            self.world.click(x, y)
        elif e["k"] == "key":
            self.world.typed += e.get("s", "")


def watch(world, *did):
    """The user shows it, in real time: (seconds to wait, "label" to click or {"key": code, "s": text})."""
    r = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, world)
    threading.Thread(target=r._work, daemon=True).start()
    for wait, what in did:
        time.sleep(wait)
        now = time.monotonic()
        if isinstance(what, dict):
            r.give(record.Raw("key", now, code=what["key"], text=what.get("s", ""), pid=100))
            r.give(record.Raw("keyup", now + .02, code=what["key"], pid=100))
            until(lambda: not r.queue)
            time.sleep(.03)
            what.get("do", lambda: None)()
            continue
        el = next(e for e in every(world) if e.label == what and e.role in know.CONTROLS)
        x, y, w, h = world.frame(el)
        r.give(record.Raw("down", now, x + w / 2, y + h / 2, pid=100))
        until(lambda: any(e["k"] == "down" and e["t"] == now for e in r.events))
        r.give(record.Raw("up", time.monotonic(), x + w / 2, y + h / 2, pid=100))
        until(lambda: not r.queue)
        world.click(x + w / 2, y + h / 2)
    time.sleep(.45)
    return json.loads(json.dumps(r.result()))  # as it reaches the player, and the disk


def every(world):
    out, stack = [], [world.ax_window(100, 1)]
    while stack:
        out.append(stack.pop())
        stack += out[-1].kids
    return out


class Again(Run):
    def __init__(self, demo, world, **job):
        real, D.App = D.App, lambda: Hands(world)
        try:
            super().__init__(demo, world, **{"times": 1, **job})
            self.heard, tell = [], self.p.tell
            self.p.tell = lambda what: (self.heard.append((time.monotonic(), what)), tell(what))
        finally:
            D.App = real
        self.world = world

    def status(self):
        self.order("status")
        until(lambda: any("status" in t for t in self.told))
        return [t["status"] for t in self.told if "status" in t][-1]


def presses(demo): return [e for e in demo["events"] if e["k"] in ("down", "key")]
text = lambda s, x, y, w=120: El("AXStaticText", s, (x, y, w, 20))


# ---- finding it again -----------------------------------------------------------------------------------------------------
def test_find():
    group = lambda *kids: El("AXToolbar", "", (0, 0, 2000, 80), kids)
    bar = lambda second, id="": [group(button("Back", 100, 20), button(second, 200, 20, id=id), button("Export", 300, 20))]
    once = lambda demo, world, **job: Again(demo, world, patience=.4, **job)

    def goes(name, demo, world, want):
        r = once(demo, world)
        until(lambda: r.why or r.paused(), 6)
        check(name, world.pressed == want and (r.why == "times") == bool(want), (world.pressed, r.why, r.reason()))
        r.stop()
        return r.reason()
    save = watch(World(*bar("Save")), (0, "Save"))
    check("what is kept of a button: what it lies in and beside", save["events"][0]["a"]["near"] == ["back", "export"] and save["events"][0]["a"]["in"] == [["AXToolbar", ""]], save["events"][0]["a"])
    goes("the window moved", save, World(*bar("Save"), box=(400, 40, 800, 600)), ["Save"])
    goes("another size, the buttons spread out", save, World(group(button("Back", 300, 40), button("Save", 700, 40), button("Export", 900, 40)), box=(0, 0, 1400, 900)), ["Save"])
    goes("bigger: everything one and a half times as large", save, World(group(*[El("AXButton", k.label, tuple(1.5 * v for v in k.box)) for k in bar("Save")[0].kids]), box=(0, 0, 1200, 900)), ["Save"])
    goes("renamed a little, all else the same", save, World(*bar("Save changes")), ["Save changes"])
    why = goes("another button in its place, all else the same", save, World(*bar("Close")), [])
    check("and it says what is there now", "In its place there's Close" in why, why)
    goes("renamed so that it sends", save, World(*bar("Save and send")), [])
    goes("renamed a little, but among other buttons", save, World(group(button("Undo", 100, 20), button("Save as", 200, 20), button("Print", 300, 20))), [])
    known = watch(World(*bar("Next", id="go")), (0, "Next"))
    goes("another language, its identifier the same", known, World(*bar("Weiter", id="go")), ["Weiter"])
    why = goes("its identifier the same, but it finishes now", known, World(*bar("Finish", id="go")), [])
    check("and it says so", "says Finish now" in why, why)
    goes("its identifier the same, but it is the opposite now", known, World(*bar("Previous", id="go")), [])

    rows = lambda *names: [El("AXGroup", "", (0, 50 * i, 800, 40), [text(n, 10, 50 * i + 10), button("Delete", 600, 50 * i + 5)]) for i, n in enumerate(names, 1)]
    world = World(*rows("Alice", "Bob", "Cara"))
    el = world.kids[1].kids[1]
    rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, world)
    world.ax_window(100, 1)
    x, y, w, h = world.frame(el)
    rec.take(record.Raw("down", 1, x + 5, y + 5, pid=100))
    rec.take(record.Raw("up", 1.02, x + 5, y + 5, pid=100))
    bob = rec.result()

    def whose(world, x, y): return next((k.kids[0].label for k in world.kids if k.kids and k.box[1] <= y - 100 < k.box[1] + k.box[3]), None)
    for name, now, want in (("the rows in another order", ("Cara", "Dan", "Alice", "Bob"), ["Bob"]), ("the row is gone, another in its place", ("Alice", "Cara", "Dan"), [])):
        world, got = World(*rows(*now)), []
        click, world.click = world.click, lambda x, y, w=world: got.append(whose(w, x, y))
        r = once(bob, world)
        until(lambda: r.why or r.paused(), 6)
        check(f"Delete in Bob's row, {name}", got == want, (got, r.reason()))
        r.stop()

    tool = lambda *more: [El("AXToolbar", "", (0, 0, 800, 60), [button("Save", 100, 20)]), *more]
    demo = watch(World(*tool()), (0, "Save"))
    world = World(*tool(El("AXPopover", "", (200, 200, 300, 200), [button("Save", 300, 300)])))
    world.on["Save"] = lambda: None
    r = once(demo, world).end(5)
    check("a second Save came up elsewhere: the one in the toolbar", world.pressed == ["Save"] and r.app.got[0][3:5] == (240, 135), (r.app.got, r.reason()))
    why = goes("two of them and nothing to tell them by", watch(World(button("Save", 100, 20)), (0, "Save")), World(button("Save", 300, 20), button("Save", 500, 20)), [])
    check("and it says so", "more than one Save button" in why, why)

    long = lambda n: World(El("AXScrollArea", "", (0, 100, 800, 200), [button(f"Item {i}", 50, 110 + 40 * i) for i in range(12)]), button("Other", 50, 20), text("Foot", 50, 560))
    demo = watch(long(0), (0, "Item 2"))
    demo["events"][0]["a"]["label"] = "Item 9"  # shown when it was in view; it is further down now
    world = long(0)
    r = once(demo, world).end(5)
    area = world.kids[0]
    check("scrolled out of its own view, though inside the window: scrolled in and pressed", world.pressed == ["Item 9"] and 200 <= r.app.got[0][4] < 400, (world.pressed, r.app.got, r.reason()))
    check("and only its own view was scrolled", world.kids[1].box == (50, 20, 80, 30) and area.box == (0, 100, 800, 200), "")

    world = World(button("Next", 100, 100), button("Other", 300, 300))
    demo = watch(world, (0, "Next"))
    world = World(button("Next", 100, 500), button("Other", 300, 300))
    began = time.monotonic()
    y = lambda: 500 - 380 * min(1, (time.monotonic() - began) / .7)
    frame = world.frame
    at = world.at
    def slide(f): return lambda *a: (setattr(world.kids[0], "box", (100, y(), 80, 30)), f(*a))[1]
    world.frame, world.at = slide(frame), slide(at)
    r = Again(demo, world, patience=3).end(6)
    check("sliding in: pressed once, where it came to rest", world.pressed == ["Next"] and abs(r.app.got[0][4] - 235) < 2, (r.app.got, r.reason()))

    # The cursor.
    form = lambda: World(El("AXTextField", "Name", (100, 100, 200, 30)), El("AXTextField", "Email", (100, 200, 200, 30)), button("Add", 100, 300))
    world = form()
    world.on["Name"] = lambda: setattr(world, "focus", world.kids[0])
    demo = watch(world, (0, "Name"), (.3, {"key": 0, "s": "a"}), (.1, {"key": 11, "s": "b"}))
    check("where typing went is kept, once for a word", [e.get("f", {}).get("label") for e in presses(demo)] == [None, "Name", None], presses(demo))
    world = form()
    world.on["Name"] = lambda: world.later(.5, lambda: setattr(world, "focus", world.kids[0]))
    world.focus = world.kids[1]
    r = Again(demo, world, patience=2).end(6)
    check("the cursor comes late: nothing is typed into the field it was in", world.typed == "ab" and r.app.got[2][0] - r.app.got[1][0] > .45, (world.typed, r.reason()))
    world = form()
    world.focus = world.kids[1]
    r = once(demo, world)
    check("the cursor stays in another field: nothing is typed, and it says where it is", until(r.paused, 5) and world.typed == "" and "in the Email field, not in the Name field" in r.reason(), (world.typed, r.reason()))
    check("asked where it is stuck", r.status()["stuck"] == {"step": 1, "why": r.reason(), "looking for": "the Name field"}, r.status()["stuck"])
    r.stop()

    # A checkbox.
    tick = lambda v: World(El("AXCheckBox", "Gift wrap", (100, 100, 200, 30), value=v), button("Next", 100, 200))
    flips = lambda w: w.on.update({"Gift wrap": lambda: setattr(w.kids[0], "value", 1 - w.kids[0].value)}) or w
    demo = watch(flips(tick(0)), (0, "Gift wrap"), (.5, "Next"))
    world = flips(tick(1))
    r = Again(demo, world, patience=.5).end(5)
    check("already ticked: left ticked, and on with the next step", world.kids[0].value == 1 and world.pressed == ["Next"], (world.pressed, r.reason()))
    world = flips(tick(0))
    r = Again(demo, world, patience=.5, times=3).end(8)
    check("ticked by the playing itself, it is clicked again as was asked", world.pressed == ["Gift wrap", "Next"] * 3, (world.pressed, r.reason()))


# ---- waiting -----------------------------------------------------------------------------------------------------------------
def test_told_apart():
    """The same button several times: what stands around the one shown, and never what stands around its neighbour."""
    from jarvis.demo import place
    def group(label, x, y, *kids): return El("AXGroup", label, (x, y, 440, 140), list(kids))
    def text(t, x, y): return El("AXStaticText", t, (x, y, 100, 18))
    def day(name, y): return group("", 0, y, text(name, 20, y + 10), group("", 20, y + 40, text("Morning", 30, y + 50), button("Add", 300, y + 46)))
    from jarvis.demo import record
    def shown_at(w, x, y):
        w.ax_window(100, 1)
        rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, w)
        for kind, at in (("down", 1), ("up", 1.03)):
            rec.take(record.Raw(kind, at, 100 + x, 100 + y, pid=100))
        return rec.result()
    def found_at(demo, w):
        try:
            x, y = place.Place(demo, w).ready(presses(demo)[0])
            return round(x - 100), round(y - 100)
        except place.Wait:
            return None
    week = World(day("Mon", 0), day("Tue", 150), day("Wed", 300))
    demo = shown_at(week, 340, 211)
    check("the Add of Tuesday, when the days have moved on", found_at(demo, World(day("Tue", 0), day("Wed", 150), day("Thu", 300))) == (340, 61), found_at(demo, World(day("Tue", 0), day("Wed", 150), day("Thu", 300))))
    check("no Tuesday there: none is pressed", found_at(demo, World(day("Thu", 0), day("Fri", 150), day("Sat", 300))) is None, "")
    pane = lambda name, x, y: group(name, x, y, button("Apply", x + 20, y + 100))
    demo = shown_at(World(pane("Paper", 0, 0), pane("Colour", 450, 0)), 40, 115)
    check("two panels that changed places", found_at(demo, World(pane("Colour", 0, 0), pane("Paper", 450, 0))) == (490, 115), found_at(demo, World(pane("Colour", 0, 0), pane("Paper", 450, 0))))
    icon = lambda i, x, y: El("AXButton", "", (x, y, 24, 24), id=i)
    demo = shown_at(World(icon("bookmark", 700, 10)), 710, 20)
    check("another picture without a name is not it", found_at(demo, World(icon("share", 60, 500))) is None and found_at(demo, World(icon("bookmark", 60, 500))) == (70, 510), "")


def test_wait():
    front = lambda: (button("Search", 100, 100), button("Help", 300, 100))
    found = lambda: (button("Result", 100, 300), button("Help", 300, 100))

    def world(seconds, **k):
        w = World(*front(), **k)
        w.on["Search"] = lambda: (w.put(button("Help", 300, 100)), w.later(seconds, lambda: w.put(*found())))
        return w
    gap = lambda w: w.at_[1] - w.at_[0]
    ups = lambda demo: (lambda t: t[1] - t[0])([e["t"] for e in demo["events"] if e["k"] == "up"])  # the pretend app acts when the button is let go
    demo = watch(world(1.6), (0, "Search"), (2.2, "Result"))
    wait = presses(demo)[1].get("load")
    check("a wait for the app is known as one", wait and wait["own"] == 0 and 2 < wait["gap"] < 2.6, wait)
    w = world(.3)
    r = Again(demo, w).end()
    check("it is there sooner: on with it sooner", w.pressed == ["Search", "Result"] and gap(w) < 1.1, (w.pressed, gap(w)))
    fast = gap(w)
    w = world(3.5)
    r = Again(demo, w).end()
    check("it takes longer: pressed when it is there", w.pressed == ["Search", "Result"] and 3.45 < gap(w) < 4.3, (w.pressed, w.at_))
    print(f"  shown 2.2 s, loading 1.6 of them; loading 0.3 s: pressed after {fast:.2f} s, loading 3.5 s: after {gap(w):.2f} s")
    w = world(.3)
    r = Again(demo, w, exact=True).end()
    check("exactly as shown: the time shown", abs(gap(w) - ups(demo)) < .05, gap(w))
    old = json.loads(json.dumps(demo))
    for e in old["events"]:
        [e.pop(k, None) or e.get("a", {}).pop(k, None) for k in ("load", "did", "f", "in", "value")]
    w = world(.3)
    r = Again(old, w).end()
    check("a recording from before this: the time shown, at least", w.pressed == ["Search", "Result"] and gap(w) > 2.1, gap(w))
    from jarvis.demo import edits
    w = world(.3)
    r = Again(edits.apply(demo, "longer", [2], 1.0), w).end()
    check("told since to wait a second longer there: that second is waited", w.pressed == ["Search", "Result"] and 1.25 < gap(w) < 2.1, gap(w))

    demo = watch(world(.1), (0, "Search"), (2.0, "Result"))
    check("a wait of the user's own is known as one", "load" not in presses(demo)[1], presses(demo)[1].get("load"))
    w = world(.1)
    Again(demo, w).end()
    check("and keeps its length", abs(gap(w) - ups(demo)) < .08, gap(w))
    demo = watch(world(.6), (0, "Search"), (3.6, "Result"))
    own = (presses(demo)[1].get("load") or {}).get("own")
    check("loading first, then reading: the reading is the user's own", own and 2.2 < own < 2.8, own)
    w = world(1.5)
    Again(demo, w).end()
    check("which is kept, after it has loaded", 1.5 + own - .1 < gap(w) < 1.5 + own + .8, (gap(w), own))

    rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, w)
    rec.take(record.Raw("down", 1, 340, 215, pid=100))
    rec.take(record.Raw("up", 1.1, 340, 215, pid=100))
    dues = []
    for now in (1.2, 1.5, 2.2, 4, 8, 17, 99, 500):
        rec.look(now)
        dues.append(rec._due())
    check("while nothing is done it looks five times, and then no more", len(rec._looks) == 5 and dues[-1] is None, dues)
    rec.take(record.Raw("down", 600, 340, 215, pid=100))
    rec.take(record.Raw("up", 600.1, 340, 215, pid=100))
    w.w[0]["shown"] = False
    rec.look(601)
    check("nor when there is no window left", rec._due() is None, rec._due())

    # Not yet to be pressed, instead of not there.
    def form(seconds):
        w = World(button("Check", 100, 100), button("Continue", 100, 300, on=False))
        w.on["Check"] = lambda: (setattr(w.kids[1], "on", False), w.later(seconds, lambda: setattr(w.kids[1], "on", True)))
        return w
    demo = watch(form(1.2), (0, "Check"), (1.7, "Continue"))
    w = form(.2)
    Again(demo, w).end()
    check("greyed out while it was loading: pressed as soon as it can be", w.pressed == ["Check", "Continue"] and gap(w) < .9, (w.pressed, w.at_, presses(demo)[1].get("load")))
    w = form(3)
    r = Again(demo, w).end()
    check("greyed out for longer: waited for, never pressed in vain", w.pressed == ["Check", "Continue"], w.pressed)

    # Every page has the same button: the old one's must not be taken for the new one's.
    def pages(seconds):
        w, n = World(button("Next", 100, 100), text("page 1", 0, 0)), [1]
        def turn():
            n[0] += 1
            w.later(.15, lambda: w.put(text("wait", 0, 0)))
            w.later(seconds, lambda: w.put(button("Next", 100, 100), text(f"page {n[0]}", 0, 0)))
        w.on["Next"], w.n = turn, n
        w.seen = []
        click = w.click
        w.click = lambda x, y: (w.seen.append(next((k.label for k in w.kids if "page" in k.label), None)), click(x, y))
        return w
    demo = watch(pages(1.2), (0, "Next"), (1.8, "Next"), (1.8, "Next"))
    check("the same button on each page, gone in between", [bool(e.get("load")) for e in presses(demo)] == [False, True, True], [e.get("load") for e in presses(demo)])
    w = pages(.6)
    r = Again(demo, w).end()
    check("each page's own Next is pressed once, sooner than shown", w.seen == ["page 1", "page 2", "page 3"] and w.at_[2] - w.at_[0] < 2.8, (w.seen, w.at_))

    # The pointer's way is played, only the resting is cut.
    demo = watch(world(1.6), (0, "Search"), (2.2, "Result"))
    a, b = presses(demo)
    up = next(e for e in demo["events"] if e["k"] == "up")
    at = lambda t, x, y: {"t": t, "k": "move", "x": x, "y": y, "cx": x, "cy": y, "w": 0}
    demo["events"] = sorted(demo["events"] + [at(up["t"] + .01, 140, 115), at(b["t"] - .3, 140, 115), at(b["t"] - .02, 140, 315)], key=lambda e: e["t"])
    w = world(.3)
    r = Again(demo, w).end()
    moved = [g[4] for g in r.app.got if g[1] == "move"]
    check("the way of the pointer stays whole", len(moved) > 15 and max(b - a for a, b in zip(moved, moved[1:])) < 20 and gap(w) < 1.4, (len(moved), gap(w)))

    w = world(99)
    r = Again(demo, w, patience=.6)
    check("it never comes: paused, with what is missing", until(r.paused, 8) and w.pressed == ["Search"] and r.reason() == "The Result button hasn't appeared.", (w.pressed, r.reason()))
    s = r.status()["stuck"]
    check("where it is stuck, and on what", s == {"step": 1, "why": "The Result button hasn't appeared.", "looking for": "the Result button"}, s)
    w.put(*found())
    r.order("retry")
    r.end(5)
    check("it is there now, and try again: only that step", w.pressed == ["Search", "Result"] and r.why == "times", w.pressed)
    w = world(.2)
    w.on["Search"] = lambda: w.later(.2, lambda: setattr(w, "dialog", (9, "Restart to update?")))
    r = Again(demo, w, patience=3)
    check("a dialog nobody expected: paused, nothing more pressed", until(r.paused, 6) and w.pressed == ["Search"] and "Restart to update?" in r.reason(), (w.pressed, r.reason()))
    r.stop()
    v = world(.2)
    def saving():
        v.put(button("Help", 300, 100), El("AXSheet", "Saving…", (200, 200, 300, 100), [El("AXStaticText", "Saving…", (220, 220, 100, 20))]))
        v.dialog = (-1, "Saving…")
    v.on["Search"] = lambda: (saving(), v.later(.8, lambda: (setattr(v, "dialog", None), v.put(*found()))))
    q = Again(demo, v, patience=3).end()
    check("a sheet that only says it is saving is waited for", v.pressed == ["Search", "Result"] and q.why == "times", (v.pressed, q.reason()))


# ---- what came of it -----------------------------------------------------------------------------------------------------------
def test_results():
    def world(first="Open", **k):
        w = World(button(first, 100, 100), button("Other", 300, 100), button("Third", 500, 100), **k)
        w.on[first] = lambda: w.w[0].update(title="Second page")
        return w
    demo = watch(world(), (0, "Open"), (.5, "Other"))
    check("what came of a step is kept", presses(demo)[0].get("did", {}).get("title") == "Second page", presses(demo)[0].get("did"))
    w = world()
    r = Again(demo, w, times=2).end()
    check("it comes again: nothing is pressed twice", w.pressed == ["Open", "Other"] * 2, (w.pressed, r.reason()))
    w = world(deaf={"Open": 1})
    r = Again(demo, w, patience=.6).end()
    check("a click that got lost is made once more, before anything else", w.pressed == ["Open", "Open", "Other"] and r.why == "times", (w.pressed, r.reason()))
    w = world(deaf={"Open": 9})
    r = Again(demo, w, patience=.5)
    ok = until(r.paused, 6)
    time.sleep(.5)
    check("lost again: paused, not tried a third time", ok and w.pressed == ["Open", "Open"] and r.reason() == "Nothing happened after I clicked Open.", (w.pressed, r.reason()))
    s = r.status()["stuck"]
    check("stuck on that step, not on the next", s["step"] == 0 and s["why"] == r.reason() and s["done"], s)
    w.deaf.clear()
    r.order("retry")
    r.order("retry")
    r.end(5)
    check("told to try again: that step, then the rest", w.pressed == ["Open", "Open", "Open", "Other"], w.pressed)
    w = world(deaf={"Open": 9})
    r = Again(demo, w, patience=.4)
    until(r.paused, 6)
    r.order("skip")
    r.end(5)
    check("told to leave it: on with the next step, which isn't left out", w.pressed == ["Open", "Open", "Other"], w.pressed)
    for label in ("Send", "Submit", "Place order", "Delete", "Finish", "Save"):
        lost = watch(world(label), (0, label), (.5, "Other"))
        w = world(label, deaf={label: 9})
        r = Again(lost, w, patience=.4)
        ok = until(r.paused, 5)
        time.sleep(.3)
        check(f"{label} without a result: never pressed a second time", ok and w.pressed == [label] and "Nothing happened" in r.reason(), (w.pressed, r.reason()))
        r.stop()
    w = world()
    w.on["Open"] = lambda: w.kids.pop(0)
    demo2 = watch(w, (0, "Open"), (.5, "Other"))
    check("that it went away is a result too", presses(demo2)[0].get("did", {}).get("gone"), presses(demo2)[0].get("did"))
    w = world(deaf={"Open": 1})
    w.on["Open"] = lambda: w.kids.pop(0)
    r = Again(demo2, w, patience=.4).end()
    check("and is waited for", w.pressed == ["Open", "Open", "Other"], (w.pressed, r.reason()))

    # A key that sends.
    w = world()
    ret = watch(w, (0, "Third"), (.7, {"key": 36, "s": "\r", "do": lambda: w.w[0].update(title="Sent")}), (.6, "Other"))
    check("what return brought is kept", presses(ret)[1].get("did", {}).get("title") == "Sent", [e.get("did") for e in presses(ret)])
    w = world()
    r = Again(ret, w, patience=.4)
    ok = until(r.paused, 5)
    check("nothing came of return: not pressed again, nothing after it", ok and r.app.n("key") == 1 and w.pressed == ["Third"] and "pressed return" in r.reason(), (w.pressed, r.reason()))
    r.stop()
    single = watch(world(), (0, "Open"))
    w = world(deaf={"Open": 9})
    r = Again(single, w, patience=.3)
    check("the last step's result is looked for as well", until(r.paused, 5) and r.why is None, (r.why, w.pressed))
    r.order("resume")
    check("and going on ends it", r.end(3).why == "times", r.why)


# ---- stopping ------------------------------------------------------------------------------------------------------------------
def test_stop():
    demo = watch(World(button("Next", 100, 100), button("Other", 300, 100)), (0, "Next"))
    many = [button(f"B{i}", 10 + i % 9 * 80, 200 + i // 9 * 40) for i in range(60)]
    took, paused = [], []
    for k in range(8):
        w = World(*many, slow=.02)
        r = Again(demo, w)
        time.sleep(.3 + .07 * k)
        t = time.monotonic()
        r.stop()
        took.append(time.monotonic() - t)
        check("stopped during a look: nothing pressed", not r.app.got and not r.t.is_alive(), r.app.got)
        w = World(*many, slow=.02)
        r = Again(demo, w)
        time.sleep(.3 + .07 * k)
        t = time.monotonic()
        r.order("pause")
        until(r.paused, 3)
        paused.append(next(at for at, what in r.heard if "paused" in what) - t)
        r.stop()
    print(f"  each answer 20 ms: ended {max(took) * 1000:.0f} ms at most after a stop, paused {max(paused) * 1000:.0f} ms at most after a pause")
    check("a look is broken off within 50 ms", max(took) < .05 and max(paused) < .06, (took, paused))
    w = World(button("Other", 300, 100))
    r = Again(demo, w)
    time.sleep(.6)
    t = time.monotonic()
    r.stop()
    check("stopped while waiting: at once", time.monotonic() - t < .02 and not w.pressed, time.monotonic() - t)

    def search():
        w = World(button("Search", 100, 100), button("Help", 300, 100))
        w.on["Search"] = lambda: (w.put(button("Help", 300, 100)), w.later(1.2, lambda: w.put(button("Result", 100, 300), button("Help", 300, 100))))
        return w
    demo = watch(search(), (0, "Search"), (1.7, "Result"))
    w = search()
    r = Again(demo, w)
    until(lambda: w.pressed, 3)
    time.sleep(.4)
    r.stop()
    time.sleep(1.2)
    check("stopped while the app loads: what comes up then isn't pressed", w.pressed == ["Search"], w.pressed)
    w = search()
    r = Again(demo, w)
    until(lambda: w.pressed, 3)
    time.sleep(.3)
    r.order("pause")
    until(r.paused)
    w.w[0]["box"] = (300, 200, 800, 600)
    time.sleep(1.2)
    r.order("resume")
    r.end(5)
    check("paused while it loads and the window moved meanwhile: the right button, once", w.pressed == ["Search", "Result"], (w.pressed, r.reason()))
    w = World(button("Other", 300, 100))
    r = Again(demo_of("Next"), w, patience=.8)
    time.sleep(.4)
    r.order("pause")
    until(r.paused)
    time.sleep(1)
    r.order("resume")
    w.later(.2, lambda: w.put(button("Next", 100, 100)))
    r.end(3)
    check("the time it was paused doesn't count as waiting in vain", w.pressed == ["Next"] and r.why == "times", (w.pressed, r.reason()))
    w = World(button("Next", 100, 100), button("Other", 300, 100))
    twice = D.shown(("click", 0, 140, 115, demo_known(demo_of("Next"))), ("click", 1.5, 140, 115, demo_known(demo_of("Next"))))
    r = Again(twice, w)
    until(lambda: w.pressed, 3)
    until(lambda: r.p.now_at == 2 and r.p.now() > r.p.base + 1.3)
    r.order("pause")
    until(r.paused)
    w.w[0]["box"] = (300, 200, 800, 600)
    r.order("resume")
    r.end(5)
    check("paused right before a press, the window moved: pressed where it is now", w.pressed == ["Next", "Next"], (w.pressed, r.reason()))


def test_chance():
    """Thirty playings with a page that takes a random time and sometimes loses a click, while orders come at random moments (seeded)."""
    import random

    def page(rng=None):
        w = World(button("Search", 100, 100), button("Other", 300, 100))
        slow = lambda: rng.uniform(0, 1.2) if rng else .7
        w.on["Search"] = lambda: (w.put(button("Other", 300, 100)), w.later(slow(), lambda: w.put(button("Send", 100 + (rng.randint(0, 400) if rng else 0), 300), button("Other", 300, 100))))
        w.on["Send"] = lambda: (w.w[0].update(title="Sent"), w.put(button("Other", 300, 100), text("Done", 0, 0)))
        if rng:
            w.deaf = {"Search": rng.choice((0, 0, 1)), "Send": rng.choice((0, 0, 9))}
        return w
    demo = watch(page(), (0, "Search"), (1.1, "Send"), (.6, "Other"))

    def one(seed, out):
        rng = random.Random(seed)
        w = page(rng)
        lost = w.deaf["Send"]
        r = Again(demo, w, patience=.7)
        end = time.monotonic() + rng.uniform(.5, 7)
        while time.monotonic() < end and r.why is None:
            time.sleep(rng.uniform(.02, .4))
            r.order(rng.choice(("pause", "resume", "resume", "status", "speed")), x=rng.uniform(.5, 3))
        r.stop()
        n = len(w.pressed)
        time.sleep(.1)
        ok = w.pressed.count("Send") <= 1 and w.pressed.count("Search") <= 2 and None not in w.pressed and w.pressed == sorted(w.pressed, key=("Search", "Send", "Other").index) and r.app.balanced() and len(w.pressed) == n
        out.append((seed, ok and not r.t.is_alive(), w.pressed, lost, r.reason()))
    out = []
    for k in range(0, 30, 5):
        ts = [threading.Thread(target=one, args=(s, out)) for s in range(k, k + 5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
    check("whatever comes in between: never sent twice, never out of order, nothing else pressed, nothing held", all(o[1] for o in out) and len(out) == 30, [o for o in out if not o[1]])
    print(f"  30 playings: {sum('Send' in o[2] for o in out)} got as far as sending, {sum(o[2].count('Search') == 2 for o in out)} repeated a lost click")


def demo_of(label): return watch(World(button(label, 100, 100), button("Other", 300, 100)), (0, label))
def demo_known(demo): return presses(demo)[0]["a"]


# ---- by sight ------------------------------------------------------------------------------------------------------------------
def test_pictures():
    import cv2

    def icon(kind, k):
        """An icon as an app draws it, k times as large, light grey behind it."""
        s = 8
        n = round(24 * k)
        big = np.full((n * s, n * s), 235, np.uint8)
        p = lambda *v: tuple(round(x * k * s) for x in v)
        if kind == "gear":
            cv2.circle(big, p(12, 12), round(7 * k * s), 60, round(3 * k * s))
            for a in range(0, 360, 45):
                cv2.line(big, p(12 + 8 * np.cos(np.radians(a)), 12 + 8 * np.sin(np.radians(a))), p(12 + 11 * np.cos(np.radians(a)), 12 + 11 * np.sin(np.radians(a))), 60, round(3 * k * s))
        elif kind == "bin":
            cv2.rectangle(big, p(6, 7), p(18, 22), 60, round(2 * k * s))
            cv2.line(big, p(3, 5), p(21, 5), 60, round(2 * k * s))
            cv2.line(big, p(12, 10), p(12, 19), 60, round(2 * k * s))
        elif kind == "arrow":
            cv2.line(big, p(4, 12), p(20, 12), 60, round(2 * k * s))
            cv2.line(big, p(13, 5), p(20, 12), 60, round(2 * k * s))
            cv2.line(big, p(13, 19), p(20, 12), 60, round(2 * k * s))
        else:
            cv2.circle(big, p(10, 10), round(6 * k * s), 60, round(2 * k * s))
            cv2.line(big, p(15, 15), p(21, 21), 60, round(3 * k * s))
        return cv2.resize(big, (n, n), interpolation=cv2.INTER_AREA)

    def page(k, order, dark=False, noise=0):
        out = np.full((600, 900), 235, np.uint8)
        where = {}
        for i, kind in enumerate(order):
            x, y, im = round(80 + i * 90 * k), round(60 + 40 * k), icon(kind, k)
            out[y:y + im.shape[0], x:x + im.shape[1]] = im
            where[kind] = (x + im.shape[1] / 2, y + im.shape[0] / 2)
        for j in range(12):
            cv2.putText(out, "some other words on the page", (60, 250 + 28 * j), cv2.FONT_HERSHEY_SIMPLEX, .5 * k, 80, 1, cv2.LINE_AA)
        if noise:
            out = np.clip(out + np.random.default_rng(3).normal(0, noise, out.shape), 0, 255).astype(np.uint8)
        return (265 - out.astype(int)).clip(0, 255).astype(np.uint8) if dark else out, where
    kinds = ["gear", "bin", "arrow", "lens"]
    was, at = page(1, kinds)
    table, wrong = {}, 0
    for name, k, dark, noise in [("as it was", 1, False, 0), ("dark", 1, True, 0), ("a little noise", 1, False, 6), *[(f"{k:g} times", k, False, 0) for k in (.67, .75, .8, .9, .95, 1.05, 1.1, 1.25, 1.33, 1.5, 2)], ("dark and 1.25 times", 1.25, True, 0), ("gone", 1, False, 0)]:
        now, there = page(k, [x for x in kinds[::-1]], dark, noise)
        right = 0
        for kind in kinds:
            x, y = at[kind]
            patch = was[round(y - 20):round(y + 20), round(x - 36):round(x + 36)]
            if name == "gone":
                now, there = page(1, [x for x in kinds if x != kind])
            found = looks(now, patch)
            sure = found[0][0] >= .86 and found[0][0] - found[1][0] >= .05
            hit = sure and kind in there and abs(found[0][1] + 36 * found[0][3] - there[kind][0]) < 8 * k and abs(found[0][2] + 20 * found[0][3] - there[kind][1]) < 8 * k
            right += bool(hit) if name != "gone" else not sure
            wrong += sure and not hit
        table[name] = right
    print("  found by picture, of 4 icons:", ", ".join(f"{n} {v}" for n, v in table.items()))
    check("found as it was, with noise, dark, and at the usual zooms", all(table[n] == 4 for n in ("as it was", "dark", "a little noise", "0.9 times", "1.1 times", "1.25 times", "gone")), table)
    check("never another one", wrong == 0, wrong)


# ---- real buttons ------------------------------------------------------------------------------------------------------------------
def test_real():
    """Real AppKit controls in a window of this program's own, off every screen and never in front, read and pressed through the real accessibility interface."""
    import subprocess
    got = subprocess.run([sys.executable, "-c", REAL], capture_output=True, text=True, timeout=60)
    said = dict(l.split("\t", 1) for l in got.stdout.splitlines() if "\t" in l)
    for name, want in (("off every screen", "True"), ("scrolled", "True"), ("pressed", "['Item 30']"), ("told", "True"), ("changes", "True"), ("gone", "True"), ("quick", "True"), ("ended", "True")):
        check(f"real controls: {name}", said.get(name, "").split("|")[0].strip() == want, (said.get(name), got.stderr[-800:]))
    print("  " + "; ".join(f"{k}: {v}" for k, v in said.items()))


REAL = r'''
import os, sys, threading, time
import AppKit as A, objc
from Foundation import NSMakeRect, NSObject
from PyObjCTools import AppHelper
app = A.NSApplication.sharedApplication(); app.setActivationPolicy_(A.NSApplicationActivationPolicyProhibited)
pressed = []
class T(NSObject):
    def hit_(self, b): pressed.append(str(b.title()))
target = T.alloc().init()
# Without a title bar (AppKit moves one that has it back onto the screen, whatever it is told), and see-through as well.
w = A.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(-6000, -6000, 600, 400), 0, 2, False); w.setTitle_("Finder check"); w.setAlphaValue_(0); w.setIgnoresMouseEvents_(True)
class Flipped(A.NSView):
    def isFlipped(self): return True
area = A.NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 100, 400, 200)); area.setHasVerticalScroller_(True)
inside = Flipped.alloc().initWithFrame_(NSMakeRect(0, 0, 380, 1600)); keep = []
for i in range(40):
    b = A.NSButton.buttonWithTitle_target_action_(f"Item {i}", target, "hit:"); b.setFrame_(NSMakeRect(10, 40 * i, 120, 30)); inside.addSubview_(b); keep.append(b)
area.setDocumentView_(inside); w.contentView().addSubview_(area); w.orderBack_(None)
def main(f):
    done = threading.Event(); AppHelper.callAfter(lambda: (f(), done.set())); done.wait(5)
def say(name, *a): print(name, " | ".join(map(str, a)), sep="\t", flush=True)
def work():
    from jarvis.demo import know
    from jarvis.demo.place import Mac, Place, Wait
    from jarvis.demo.states import Eyes, Seen
    try:
        time.sleep(.6); mac = Mac(); pid = os.getpid()
        with mac.pool():
            win = mac.get(mac.app(pid), "AXWindows")[0]
            class Own(Mac):      # the window is on no screen, so the system's list is asked for it by number
                def ax_window(self, p, n): return win
                def windows(self, everywhere=False): return []
            own = Own(); eyes = Eyes(own)
            t = time.perf_counter(); seen = Seen(eyes, pid, 1, 0); took = time.perf_counter() - t
            say("quick", seen.whole and took < .12, f"{len(seen.elements)} elements in {took * 1000:.0f} ms")
            find = lambda n: next(e for e in seen.elements if mac.label(e) == n)
            el = find("Item 30"); box = mac.frame(el)
            place = object.__new__(Place); place.halted = lambda: False; place.mac = own; place.passive = False
            wb = mac.frame(win); now = {"box": wb}
            middle = lambda: (lambda b: (b[0] + b[2] / 2, b[1] + b[3] / 2))(mac.frame(el))
            before = place._in_view(now, el, *middle())
            place._show(el); time.sleep(.3); place.mac.fresh()
            say("off every screen", wb[0] < -5000)
            say("scrolled", not before and place._in_view(now, el, *middle()), f"scroll bar at {own.scrolled(own.parent(el)):.2f}")
            mac.AS.AXUIElementPerformAction(el, "AXPress"); time.sleep(.3)
            say("pressed", pressed)
            woke = []; quiet = own.stirs(pid, lambda: woke.append(time.monotonic()))
            say("told", quiet is not None)
            time.sleep(.2); t = time.monotonic()
            main(lambda: (w.setTitle_("Another page"), keep[30].removeFromSuperview())); time.sleep(.3)
            say("changes", bool(woke) and woke[0] - t < .1, f"heard after {(woke[0] - t) * 1000:.1f} ms" if woke else "")
            say("gone", not mac.role(el) and mac.frame(el) is None)
            n = threading.active_count(); quiet(); time.sleep(.3)
            say("ended", threading.active_count() == n - 1)
    except Exception:
        import traceback; traceback.print_exc()
    finally: AppHelper.callAfter(app.terminate_, None)
threading.Thread(target=work, daemon=True).start(); AppHelper.runEventLoop()
'''


if __name__ == "__main__":
    parts = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_")}
    for name in sys.argv[1:] or parts:
        began, was = time.monotonic(), D.good
        parts[name]()
        print(f"{name}: {D.good - was} right, {time.monotonic() - began:.0f} s", flush=True)
    print(f"{D.good} passed, {D.bad} failed")
    sys.exit(bool(D.bad))
