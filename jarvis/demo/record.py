"""Watching: what the user does with keys and mouse, only between "watch me" and "that's it", only in the app they are showing it in.

The system's listener (an event tap that can only listen) exists for that time and no longer. Its callback does nothing but put the event in a
bounded queue; a worker looks at what lies under a click. What belongs to another app is dropped, not kept aside. Private fields: the system
itself withholds keys while a password field has the cursor; a field whose name says password, code, PIN or card is left out here as well.
"""

import base64
import ctypes
import threading
import time
from collections import deque
from contextlib import nullcontext
from dataclasses import dataclass, replace

from jarvis.demo import steps as st
from jarvis.demo.know import TOGGLES, drawn, named
from jarvis.demo.place import FIELDS, PATCH, anchor
from jarvis.demo.states import AFTER, Eyes, Seen, did, load

EVENTS_MOST = 60000      # after that it ends by itself, and says so
MINUTES_MOST = 10
QUEUE = 20000
MOVE_EVERY = 1 / 125     # mouse positions closer together than this are joined
PICTURES_MOST = 80
KEYS_LOOK = 0.5          # seconds at least between two looks at the window while keys are pressed
MARGIN = 2               # points around a window that still belong to it
THINGS_MOST = 6          # so many clicks on something without a name are looked at in colour; more than that is no showing of one thing to watch for


@dataclass
class Raw:
    kind: str            # move down up scroll key keyup lost
    t: float             # seconds, on the clock of time.monotonic()
    x: float = 0.0
    y: float = 0.0
    code: int = 0
    button: int = 0
    clicks: int = 1
    mx: float = 0.0
    my: float = 0.0
    text: str = ""
    given: bool = False  # the text was put in by a program: the key itself types something else
    again: bool = False
    pid: int = 0         # where the system says it goes; 0 when it doesn't
    tag: int = 0
    secret: bool = False # a password field had the cursor


TEXT_MOST = 4096         # characters read from one key event
PUT = {"\n": 36, "\r": 36, "\t": 48, "\b": 51, "\x1b": 53}   # characters in a text put in by a program that are keys of their own
APART = 0.01             # seconds between the letters of such a text when it is played


def given(text: str, own: str, flags: int, after_dead=False) -> bool:
    """Whether a program put this text on the key event: a phrase, or a letter the key doesn't type. own: what the key types with nothing held. With shift only
    a letter can be told by that, with option nothing can, and after an accent key the next letter comes out changed by itself."""
    if not text or flags & 0x140000:   # a shortcut
        return False
    if len(text) > 1:
        return True
    if flags & 0x80000 or after_dead or text == own:
        return False
    return text.lower() != own.lower() if own.isalpha() or not flags & 0x30000 else False


def spread(events: list[dict]) -> list[dict]:
    """A phrase that came all at once is typed letter by letter; what follows it moves back."""
    late, last = 0.0, None
    for e in events:
        t = e["t"] + late
        if e["k"] in st.PRESS:
            if last is not None and t - last < APART:
                late, t = late + APART - (t - last), last + APART
            last = t if e.get("u") else None
        e["t"] = round(t, 5)
    return events


class Recorder:
    """target: {"pid", "app", "bundle", "id"} of the window in front when the user asked. several: they said it goes through more than one app."""

    def __init__(self, target: dict, mac, several=False, clock=time.monotonic, ended=None, looks=True):
        """looks: what is clicked and has no name is also learnt by its looks (sight.py), from pictures of the window; only watching for a thing needs that."""
        self.target, self.mac, self.several, self.clock, self.ended = target, mac, several, clock, ended
        self.windows, self.known = [], {}
        self.events: list[dict] = []
        self.queue: deque = deque(maxlen=QUEUE)
        self.came = threading.Event()
        self.over = threading.Event()
        self.began = clock()
        self.looks = looks
        self.away = self.lost = self.private = 0   # events not kept: in another app, more than could be taken in, private
        self.outside = False                       # the user is in another app now
        self.cx = self.cy = 0.0
        self.front = target["pid"]
        self.why = ""
        self._press: dict = {}                     # button -> window it went down in
        self._down: set = set()                    # keys that went down here and were kept
        self.open = True                           # nothing done yet: the app the user begins in is the one
        self.pictures: list[str] = []
        self._pictured: dict = {}
        self._window(target["id"])
        self.tap = self.loop = None
        self._dead = False                         # the key before may have been an accent waiting for its letter
        self._reel = threading.Lock()
        self.film = None                           # the window's pictures, one a second, in memory, for as long as a thing may still be shown by its looks
        self.showing, self._filmed, self._things = None, None, 0
        self._forget()

    def _forget(self):
        self._was = None                           # the last step whose result is still to be seen: (event, what it was done to, the look before it)
        self._looks: list[Seen] = []               # taken since the last step
        self._looked = self._quiet = None          # when the window was last looked at; when something was last done
        self._typing = self._scrolled = False

    # -- from the system --
    def start(self) -> bool:
        import Quartz as Q
        kinds = {Q.kCGEventMouseMoved: "move", Q.kCGEventLeftMouseDragged: "move", Q.kCGEventRightMouseDragged: "move", Q.kCGEventOtherMouseDragged: "move",
                 Q.kCGEventLeftMouseDown: "down", Q.kCGEventRightMouseDown: "down", Q.kCGEventOtherMouseDown: "down",
                 Q.kCGEventLeftMouseUp: "up", Q.kCGEventRightMouseUp: "up", Q.kCGEventOtherMouseUp: "up",
                 Q.kCGEventScrollWheel: "scroll", Q.kCGEventKeyDown: "key", Q.kCGEventKeyUp: "keyup", Q.kCGEventFlagsChanged: "flags"}
        F = Q.CGEventGetIntegerValueField
        secret = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon").IsSecureEventInputEnabled
        secret.restype = ctypes.c_bool
        SIDES = {56: 0x2, 60: 0x4, 59: 0x1, 62: 0x2000, 58: 0x20, 61: 0x40, 55: 0x8, 54: 0x10, 63: 0x800000}  # one bit per physical modifier key

        def seen(_proxy, kind, e, _info):
            what = kinds.get(kind)
            if what is None:
                if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput) and not self.over.is_set():
                    Q.CGEventTapEnable(self.tap, True)
                    self.give(Raw("lost", self.clock()))
                return e
            at = Q.CGEventGetLocation(e)
            raw = Raw(what, self._when(Q.CGEventGetTimestamp(e)), at.x, at.y, pid=F(e, Q.kCGEventTargetUnixProcessID), tag=F(e, Q.kCGEventSourceUserData))
            if what in ("key", "keyup", "flags"):
                raw.secret = secret()
                raw.code = 0 if raw.secret and what == "key" else F(e, Q.kCGKeyboardEventKeycode)
                if what == "flags":
                    if raw.code not in SIDES:  # caps lock: it can't be pressed for the user in a way that lasts
                        return e
                    raw.kind = "key" if Q.CGEventGetFlags(e) & SIDES[raw.code] else "keyup"
                elif what == "key" and not raw.secret:
                    _, raw.text = Q.CGEventKeyboardGetUnicodeString(e, TEXT_MOST, None, None)
                    raw.again = bool(F(e, Q.kCGKeyboardEventAutorepeat))
                    _, own = Q.CGEventKeyboardGetUnicodeString(Q.CGEventCreateKeyboardEvent(None, raw.code, True), 4, None, None)
                    flags = Q.CGEventGetFlags(e)
                    raw.given = not raw.again and given(raw.text, own, flags, self._dead)
                    self._dead = not raw.text or bool(flags & 0x80000)
            elif what == "scroll":
                raw.mx, raw.my = F(e, Q.kCGScrollWheelEventPointDeltaAxis2), F(e, Q.kCGScrollWheelEventPointDeltaAxis1)
            else:
                raw.button, raw.clicks = min(2, F(e, Q.kCGMouseEventButtonNumber)), max(1, F(e, Q.kCGMouseEventClickState))
                raw.mx, raw.my = F(e, Q.kCGMouseEventDeltaX), F(e, Q.kCGMouseEventDeltaY)
            self.give(raw)
            return e
        self.tap = Q.CGEventTapCreate(Q.kCGAnnotatedSessionEventTap, Q.kCGTailAppendEventTap, Q.kCGEventTapOptionListenOnly, sum(1 << k for k in kinds), seen, None)
        if self.tap is None:
            return False
        ready = threading.Event()

        def listen():
            self.loop = Q.CFRunLoopGetCurrent()
            Q.CFRunLoopAddSource(self.loop, Q.CFMachPortCreateRunLoopSource(None, self.tap, 0), Q.kCFRunLoopCommonModes)
            Q.CGEventTapEnable(self.tap, True)
            ready.set()
            Q.CFRunLoopRun()
        threading.Thread(target=listen, name="watching", daemon=True).start()
        threading.Thread(target=self._work, name="watching-looks", daemon=True).start()
        if self.looks:
            threading.Thread(target=self._roll, args=(self.target["id"],), name="watching-pictures", daemon=True).start()
        return ready.wait(2)

    # -- how a thing without a name looks: what is needed to find it again wherever it comes up (sight.py) --
    def _roll(self, number: int):
        """Pictures of that window from now on. It may take the system a moment, so not while anyone waits; without them it still works by name."""
        from jarvis.demo import frames, sight
        w = self.mac.window(number)
        if w is None or self.over.is_set():
            return
        try:
            film = frames.of(self.mac, w, self.came.set)
        except frames.Unseen as e:
            print(f"[demo] no pictures while watching: {e}")
            return
        film.window = number
        with self._reel:
            old, self.film, self.showing = self.film, film, self.showing or sight.Showing()
        if old is not None:
            old.close()
        if self.over.is_set():
            self._cut()

    def _cut(self):
        with self._reel:
            film, self.film = self.film, None
        if film is not None:
            film.close()

    def _film(self):
        """The newest picture, and what came of the clicks before it."""
        film, showing = self.film, self.showing
        if showing is None:
            return
        if film is not None and (frame := film.newest()) is not None and (film, frame.n) != self._filmed:
            self._filmed = (film, frame.n)
            showing.see(frame.pixels, frame.t, frame.sharp)
        showing.over(time.monotonic())
        if self._things >= THINGS_MOST and not showing.open:
            self._cut()

    def _thing(self, e: dict, raw: Raw, number: int):
        """A click on something without a name: how the window looks at that moment, cut down to the thing itself a moment later."""
        film = self.film
        if film is None or film.window != number or self._things >= THINGS_MOST or (shot := self.mac.colours(number)) is None:
            return
        self._things += 1
        self.showing.see(shot[0], raw.t, shot[1])
        self.showing.click(e["x"], e["y"], raw.t, e)
        film.soon()


    _unit = None

    def _when(self, stamp: int) -> float:
        """The moment the key or mouse was touched, not when we heard of it. Stamps are nanoseconds on some Macs and clock ticks on others."""
        now = self.clock()
        if self._unit is None:
            lib = ctypes.CDLL(None)
            info = (ctypes.c_uint32 * 2)()
            lib.mach_timebase_info(info)
            up = time.clock_gettime(time.CLOCK_UPTIME_RAW)
            self._unit = next((u for u in (1e-9, info[0] / info[1] * 1e-9) if abs(stamp * u - up) < 2), 0)
            self._shift = now - up
        at = stamp * self._unit + self._shift if self._unit else now
        return at if abs(at - now) < 2 else now

    def give(self, raw: Raw):
        if self.over.is_set():
            return
        if len(self.queue) == QUEUE:
            self.lost += 1
        self.queue.append(raw)
        self.came.set()

    def _work(self):
        while not self.over.is_set():
            self.came.wait(5 if (due := self._due()) is None else min(5, max(0.01, due - self.clock())))
            self.came.clear()
            with getattr(self.mac, "pool", nullcontext)():
                self._film()
                self.drain()
                self.look(self.clock())
            if self.clock() - self.began > MINUTES_MOST * 60:
                self.why = f"I watched for {MINUTES_MOST} minutes, which is the most I do"
            elif len(self.events) >= EVENTS_MOST:
                self.why = "that's as much as I can take in at once"
            if self.why:
                self.close()
                if self.ended:
                    self.ended(self.why)

    def drain(self):
        while self.queue:
            try:
                self.take(self.queue.popleft())
            except IndexError:
                return

    def close(self):
        self.over.set()
        self.came.set()
        if self.tap is not None:
            import Quartz as Q
            Q.CGEventTapEnable(self.tap, False)
            Q.CFMachPortInvalidate(self.tap)
            if self.loop is not None:
                Q.CFRunLoopStop(self.loop)
            self.tap = None
        self._cut()

    # -- how the app stands --
    def _due(self) -> float | None:
        """When to look next whether the app is done with the last step: a few times after each, and then no more."""
        if self._quiet is None or len(self._looks) >= len(AFTER) or self._press or self._down or self.outside:
            return None
        return self._quiet + AFTER[len(self._looks)]

    def look(self, now: float):
        if (due := self._due()) is None or now < due:
            return
        if (w := self._top(self.front)) is None:  # nothing left to look at
            self._quiet = None
        else:
            self._looks.append(Seen(Eyes(self.mac), self.front, w["id"], now))

    def _step(self, e: dict, number: int, element, seen):
        """A step begins: now it is known what came of the one before, and whether this one had to wait for that."""
        self._result(seen)
        last = next((o["t"] for o in reversed(self.events) if o["k"] not in ("move", "app")), None)
        if last is not None and all(s.pid == self.windows[e["w"]]["pid"] for s in self._looks) and (wait := load(self._looks, e, number, element, e["t"] - last)):
            e["load"] = wait
        self._was, self._looks, self._scrolled = (e, element, seen) if seen else None, [], False

    def _result(self, seen=None):
        after = seen or (self._looks[-1] if self._looks else None)
        if self._was is None or after is None or self._scrolled:
            return
        e, element, before = self._was
        if e["k"] == "key" and e["c"] not in st.RETURN | st.CMD | st.CTRL:  # letters do nothing that could be waited for
            return
        a = e.get("a") or {}
        value = (a.get("value"), self.mac.value(element) if a.get("role") in TOGGLES else None)
        if came := did(before, after, e, value):
            e["did"] = came

    # -- one event --
    def _window(self, number: int, dialog=False, now=None) -> int | None:
        if number in self.known:
            return self.known[number]
        w = now or self.mac.window(number)
        if w is None:
            return None
        self.windows.append({"app": w["app"], "bundle": self.mac.bundle(w["pid"]), "title": w["title"], "w": w["box"][2], "h": w["box"][3], "id": w["id"], "pid": w["pid"],
                             **({"dialog": True} if dialog else {})})
        self.known[number] = len(self.windows) - 1
        return self.known[number]

    def _begin_in(self, pid: int):
        """ "Watch me", and then they go to the app they mean. Until something is done, the watching goes along; after that it stays there."""
        if not self.open or self.several or pid in (0, None, self.target["pid"]):
            return
        w = next((w for w in self.mac.windows() if w["pid"] == pid and w["layer"] == 0 and w["box"][2] > 60 and w["box"][3] > 60), None)
        if w is None or self.mac.bundle(pid) in st.YOURS_APPS:
            return
        self.target = {"pid": pid, "app": w["app"], "bundle": self.mac.bundle(pid), "id": w["id"]}
        self.front, self.outside = pid, False
        self.windows, self.known, self.events, self._boxes = [], {}, [], {}
        if self.film is not None:
            threading.Thread(target=self._roll, args=(w["id"],), name="watching-pictures", daemon=True).start()
        self._forget()
        self._down.clear()
        self._window(w["id"], now=w)
        if self.moved_to:
            self.moved_to(w["app"])

    moved_to = None

    def _belongs(self, pid: int) -> bool:
        return pid == self.target["pid"] or self.several

    def _under(self, raw: Raw) -> dict | None:
        return next((w for w in self.mac.windows() if w["alpha"] > 0 and w["box"][0] - MARGIN <= raw.x < w["box"][0] + w["box"][2] + MARGIN and
                     w["box"][1] - MARGIN <= raw.y < w["box"][1] + w["box"][3] + MARGIN and (w["layer"] == 0 or w["pid"] == raw.pid)), None)

    def take(self, raw: Raw):
        from jarvis.demo.play import TAG
        if raw.kind == "lost":
            self.lost += 1
            return
        if raw.tag == TAG:  # what a replay does is never taken for the user showing something
            return
        if raw.kind != "move":
            self._quiet = raw.t
        (self._key if raw.kind in ("key", "keyup") else self._move if raw.kind == "move" else self._mouse)(raw)

    def _switch(self, pid: int, number: int, t: float):
        """The user went to another app: replayed as "that app in front", not as the keys or the Dock click that did it."""
        self.front = pid
        i = self._window(number)
        if i is None:
            return
        while self.events and self.events[-1]["k"] in ("key", "keyup") and (self.events[-1]["c"] in st.CMD or self.events[-1]["c"] == 48):
            self.events.pop()
        self.events.append({"t": t, "k": "app", "w": i})

    def _top(self, pid):
        return next((w for w in self.mac.windows() if w["pid"] == pid and w["layer"] == 0 and w["box"][2] > 60 and w["box"][3] > 60), None)

    def _main(self) -> int:
        """The window keys go to: the app's front one."""
        w = self._top(self.front)
        i = self._window(w["id"], now=w, dialog=self._dialog(w)) if w else None
        return i if i is not None else 0

    def _dialog(self, w) -> bool:
        asking = self.mac.asking(w["pid"])
        return bool(asking and asking[0] == w["id"])

    def _key(self, raw: Raw, put=""):
        """put: the letter a program put in, to be typed as that whatever the key."""
        if raw.given:
            for c in raw.text.replace("\r\n", "\n"):
                self._key(replace(raw, given=False, text="" if c in PUT else c, code=PUT.get(c, 0)), "" if c in PUT else c)
                self._key(replace(raw, given=False, kind="keyup", code=PUT.get(c, 0)))
            return
        pid = raw.pid or self.mac.front()
        self._begin_in(pid)
        if not self._belongs(pid):
            self.away, self.outside = self.away + 1, True
            return
        self.outside = False
        if pid != self.front and raw.kind == "key":
            top = self._top(pid)
            if top:
                self._switch(pid, top["id"], raw.t)
        if raw.kind == "keyup":
            if raw.code in self._down:  # of a key that was left out, not even the letting go is kept: it says which one it was
                self._down.discard(raw.code)
                self.events.append({"t": raw.t, "k": "keyup", "c": raw.code, "w": self._last_window()})
            return
        focus = None if raw.secret else self.mac.focused(pid)
        if raw.secret or self.mac.private(focus):
            self.private += 1
            if not (self.events and self.events[-1]["k"] == "you"):
                self.events.append({"t": raw.t, "k": "you", "w": self._main()})
            return
        e = {"t": raw.t, "k": "key", "c": raw.code, "s": raw.text if raw.code not in st.MODIFIERS else "", "w": self._last_window() if raw.again else self._main()}
        if put:
            e["u"] = put
        if raw.again and raw.code not in self._down:
            return
        if not raw.again:
            self._begins(e, focus)
        self._down.add(raw.code)
        self.events.append({**e, "r": 1} if raw.again else e)
        if raw.code not in st.MODIFIERS and not (raw.code == 48 and self._down & st.CMD):
            self.open = False

    def _begins(self, e: dict, focus):
        """Where typing begins, which field it goes into; and a look at the window where a key may have been waited with, or may bring something."""
        command = e["c"] in st.CMD | st.CTRL or self._down & (st.CMD | st.CTRL)
        last = next((o for o in reversed(self.events) if o["k"] != "move"), None)
        paused = last is None or last["k"] not in ("key", "keyup") or e["t"] - last["t"] > 0.6
        if not command and (e["s"].strip() or e["c"] in st.SHIFT) and not self._typing:
            self._typing = True
            if focus is not None and (role := self.mac.role(focus)) in FIELDS:
                e["f"] = {"role": role, "label": self.mac.label(focus)}
        elif command or e["c"] in st.RETURN or e["c"] == 48:
            self._typing = False
        if self._down & (st.CMD | st.CTRL):  # the rest of a shortcut
            return
        number, seen = self.windows[e["w"]]["id"], None
        if (paused or command or e["c"] in st.RETURN) and (self._looked is None or e["t"] - self._looked >= KEYS_LOOK):
            seen, self._looked = Seen(Eyes(self.mac), self.windows[e["w"]]["pid"], number, e["t"]), e["t"]
        self._step(e, number, focus, seen)

    def _last_window(self) -> int:
        return self.events[-1]["w"] if self.events else 0

    def _place(self, raw: Raw):
        """(window index, x, y in it, more) or None when it isn't in what is being shown."""
        w = self._under(raw)
        if w is not None and w["layer"] == 0 and self._belongs(w["pid"]):
            i = self._window(w["id"], now=w, dialog=self._dialog(w) if w["id"] not in self.known else False)
            return i, raw.x - w["box"][0], raw.y - w["box"][1], {}
        if w is not None and w["layer"] != 0 and self._belongs(w["pid"]):  # an open menu: told by where it lies over the window under it
            i = self._last_window()
            base = self.mac.window(self.windows[i]["id"])
            return (i, raw.x - base["box"][0], raw.y - base["box"][1], {"pop": 1}) if base else None
        if raw.y < 40 and (element := self.mac.at(self.front, raw.x, raw.y)) is not None and self.mac.role(element) in ("AXMenuBarItem", "AXMenuBar"):
            return self._last_window(), raw.x, raw.y, {"bar": 1}
        return None

    def _move(self, raw: Raw):
        self.cx, self.cy = self.cx + raw.mx, self.cy + raw.my
        last = self.events[-1] if self.events else None
        i = next(iter(self._press.values()), None)
        if i is None:
            i = last["w"] if last else 0
        box = self._box(i, raw.t)
        if box is None:
            return
        x, y = raw.x - box[0], raw.y - box[1]
        if not self._press and not (-MARGIN <= x <= box[2] + MARGIN and -MARGIN <= y <= box[3] + MARGIN):
            return  # outside the window nothing is kept, not even where the pointer goes
        e = {"t": raw.t, "k": "move", "x": x, "y": y, "cx": self.cx, "cy": self.cy, "w": i}
        if last and last["k"] == "move" and last["w"] == i and len(self.events) > 1 and self.events[-2]["k"] == "move" and raw.t - self.events[-2]["t"] < MOVE_EVERY:
            self.events[-1] = e
        else:
            self.events.append(e)

    _boxes: dict = {}

    def _box(self, i: int, t: float):
        """The window's place, asked for at most ten times a second: there can be a thousand mouse positions in one."""
        at, box = self._boxes.get(i, (-1e9, None))
        if abs(t - at) > 0.1:
            w = self.mac.window(self.windows[i]["id"])
            box = w["box"] if w else None
            self._boxes = {**self._boxes, i: (t, box)}
        return box

    def _mouse(self, raw: Raw):
        if raw.kind == "up":
            i = self._press.pop(raw.button, None)
            if i is None:  # it went down somewhere else
                return
            box = self._box(i, raw.t)
            if box is None:
                w = self.windows[i]
                box = (raw.x, raw.y, w["w"], w["h"])
            bar = next((e.get("bar") for e in reversed(self.events) if e["k"] == "down"), None)
            self.events.append({"t": raw.t, "k": "up", "b": raw.button, "n": raw.clicks, "x": raw.x if bar else raw.x - box[0], "y": raw.y if bar else raw.y - box[1], "w": i, **({"bar": 1} if bar else {})})
            return
        if raw.kind == "down" and (w := self._under(raw)) is not None and w["layer"] == 0:
            self._begin_in(w["pid"])
        found = self._place(raw)
        if found is None or found[0] is None:
            self.away, self.outside = self.away + 1, True
            return
        i, x, y, more = found
        self.outside = False
        pid = self.windows[i]["pid"]
        if pid != self.front and raw.kind == "down":
            self._switch(pid, self.windows[i]["id"], raw.t)
        if raw.kind == "scroll":
            if raw.mx or raw.my:
                self._scrolled = True
                self.events.append({"t": raw.t, "k": "scroll", "dx": raw.mx, "dy": raw.my, "x": x, "y": y, "w": i, **more})
            return
        self.open = False
        self._press[raw.button] = i
        e = {"t": raw.t, "k": "down", "b": raw.button, "n": raw.clicks, "x": x, "y": y, "w": i, **more}
        eyes, number, self._typing = Eyes(self.mac), self.windows[i]["id"], False
        seen = None if more else Seen(eyes, pid, number, raw.t)
        if known := anchor(eyes, pid, raw.x, raw.y, seen.elements if seen and seen.all else None):
            e["a"] = known
        if not (known and known["label"]) and not more:
            self._look(e, i)
        if not more and (not (known and known["label"]) or drawn(known, self.windows[i]["w"], self.windows[i]["h"])):
            self._thing(e, raw, number)
        self._looked = raw.t
        self._step(e, number, named(eyes, pid, raw.x, raw.y)[0], seen)
        self.events.append(e)

    def _look(self, e, i):
        """A small picture around a control without a name. Nothing else of the screen is kept. The same spot clicked again has its picture."""
        spot = (i, round(e["x"] / 4), round(e["y"] / 4))
        if spot in self._pictured:
            e.update(self._pictured[spot])
            return
        if len(self.pictures) >= PICTURES_MOST:
            return
        w = self.mac.window(self.windows[i]["id"])
        if w is None:
            return
        left, top = max(0, min(e["x"] - PATCH[0] / 2, w["box"][2] - PATCH[0])), max(0, min(e["y"] - PATCH[1] / 2, w["box"][3] - PATCH[1]))
        patch = self.mac.picture(w["id"], (w["box"][0] + left, w["box"][1] + top, *PATCH))
        if patch is not None and patch.std() > 6:  # a plain patch looks like any other
            self.pictures.append(base64.b64encode(patch.tobytes()).decode())
            self._pictured[spot] = {"v": len(self.pictures) - 1, "vw": patch.shape[1], "vx": e["x"] - left, "vy": e["y"] - top}
            e.update(self._pictured[spot])

    # -- the result --
    def result(self) -> dict:
        self.close()
        self.drain()
        if self.showing is not None:
            self.showing.over(time.monotonic(), now=True)
        self._result()
        events = spread(st.tidy(st.shrink(st.hide_cards(sorted(self.events, key=lambda e: e["t"])))))
        used = {e["w"] for e in events}
        keep = [i for i in range(len(self.windows)) if i in used or i == 0]
        new = {old: n for n, old in enumerate(keep)}
        return {"version": st.VERSION, "app": {"name": self.windows[0]["app"], "bundle": self.windows[0]["bundle"]}, "windows": [self.windows[i] for i in keep],
                "events": [{**e, "w": new[e["w"]]} for e in events], "pictures": self.pictures, "seconds": events[-1]["t"] if events else 0.0, "several": len({self.windows[i]["pid"] for i in keep}) > 1}
