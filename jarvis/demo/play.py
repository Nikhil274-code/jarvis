"""The player: carries out a demonstration in a process of its own, with no model and nothing of Jarvis in it.

    python -m jarvis.demo.play STATE_FILE       (started by session.py; the job is the first line on stdin, orders are the lines after it)

Why a process: a slow model, a stuck Jarvis or a crash there can't delay a stop, and a fault here can't take Jarvis along. Three ways end it
at once, none waiting for another: an order on stdin (its end too: Jarvis is gone), SIGTERM (the stop control and the watchdog), and the stop
key, seen here directly. Each closes the Hand first: from then on nothing can be pressed and everything held is let go.

Time: every event has a deadline on one clock, so small delays don't add up. When something really took longer (a page loading), the plan moves
back by that much instead of firing what was missed in a burst. Waiting is a kernel timer marked critical: ordinary ones are put off by up to
100 ms when the Mac saves power or a game is in front (measured 2026-12-24: 98 ms against 0.04), and nothing here spins.
"""

import ctypes
import json
import mmap
import os
import select
import signal
import struct
import sys
import threading
import time
from collections import deque
from contextlib import nullcontext
from pathlib import Path

from jarvis.demo import steps as st
from jarvis.demo.know import ENDS_RE
from jarvis.demo.place import Already, Finished, Mac, Place, Trouble, Wait
from jarvis.demo.states import Halted

TAG = 0x4A5256          # on every event sent from here, so neither the recorder nor anyone watching takes it for the user's
LATE = 0.03             # later than this, the plan moves instead of catching up
LEAD = 0.25             # how long before a press its place is looked up, so the looking costs no time
PATIENCE = 10.0         # how long a missing button is waited for
MAYBE = 1.0             # and one that was there only sometimes
PATIENCE_MOST = 60.0    # for something that already took long when it was shown
LOOK = 0.15             # between two looks, at least
LOOK_MOST = (0.3, 0.6)  # and at most: when the app doesn't tell of changes, when it does
SETTLED = 0.06          # something that has just come up or moved must lie still this long before it is pressed
AGAIN = 0.03            # how long before a press it is looked whether it still lies there
STILL = 0.25            # the mouse at rest this long on its way to a button: there the user was waiting
HELD_LOOK = 0.1         # while something is held, how often the window is checked
HEALTH = 0.5
PATH = 1 / 90           # between two mouse positions on the way
SPEED = (0.1, 10.0)
NUDGE = 12              # points the user's mouse may drift (a bumped desk) before it counts as taking over
SETTLING = 1.5          # seconds at the start in which the hand may still be leaving the mouse
PAUSED_MOST = 900       # a pause this long ends it

# ---- what is held, where any process can see it ----------------------------------------------------------------------
STATE = struct.Struct("<4sidqqdd16sB")   # mark, pid, last sign of life, rounds, events sent, pointer x y, a bit per key, mouse buttons
MARK = b"JDM1"


class Held:
    """In a small file mapped into memory: whoever finds the player dead reads here what to let go of."""

    def __init__(self, path, new=False):
        self.path = Path(path)
        if new:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            os.ftruncate(fd, STATE.size)
        else:
            fd = os.open(self.path, os.O_RDWR)
        self.map = mmap.mmap(fd, STATE.size)
        os.close(fd)
        self.keys, self.buttons, self.rounds, self.sent, self.x, self.y = set(), set(), 0, 0, 0.0, 0.0
        if new:
            self.write()

    def write(self):
        bits = bytearray(16)
        for c in self.keys:
            bits[c >> 3 & 15] |= 1 << (c & 7)
        self.map[:] = STATE.pack(MARK, os.getpid(), time.monotonic(), self.rounds, self.sent, self.x, self.y, bytes(bits), sum(1 << b for b in self.buttons))

    def read(self) -> dict:
        mark, pid, alive, rounds, sent, x, y, bits, buttons = STATE.unpack(self.map[:])
        return {"ok": mark == MARK, "pid": pid, "alive": alive, "rounds": rounds, "sent": sent, "x": x, "y": y,
                "keys": {i for i in range(128) if bits[i >> 3] >> (i & 7) & 1}, "buttons": {b for b in range(8) if buttons >> b & 1}}


# ---- pressing ----------------------------------------------------------------------------------------------------------
class Events:
    """The real thing: events into the system, as from a keyboard and a mouse."""
    FLAGS = ((st.SHIFT, 0x20000), (st.CTRL, 0x40000), (st.OPTION, 0x80000), (st.CMD, 0x100000), (st.FN, 0x800000))
    ALL = 0x1E0000

    def __init__(self):
        import Quartz as Q
        self.Q = Q
        self.down = {0: Q.kCGEventLeftMouseDown, 1: Q.kCGEventRightMouseDown}
        self.up = {0: Q.kCGEventLeftMouseUp, 1: Q.kCGEventRightMouseUp}
        self.drag = {0: Q.kCGEventLeftMouseDragged, 1: Q.kCGEventRightMouseDragged}

    def make(self, e: dict, x: float, y: float, keys: set, buttons: set):
        Q, k = self.Q, e["k"]
        flags = sum(flag for codes, flag in self.FLAGS if keys & codes)
        if k in ("key", "keyup"):
            event = Q.CGEventCreateKeyboardEvent(None, e["c"], k == "key")
            Q.CGEventSetFlags(event, (Q.CGEventGetFlags(event) & ~self.ALL) | flags)
            if e.get("u"):  # a character of a value: typed as it is, whatever the keyboard's layout
                Q.CGEventKeyboardSetUnicodeString(event, len(e["u"].encode("utf-16-le")) // 2, e["u"])
            if e.get("r"):
                Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
        elif k == "scroll":
            event = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitPixel, 2, int(e.get("dy", 0)), int(e.get("dx", 0)))
            Q.CGEventSetLocation(event, (x, y))
            Q.CGEventSetFlags(event, flags)
        else:
            b = min(buttons) if k == "move" and buttons else e.get("b", 0)
            kind = (self.drag.get(b, Q.kCGEventOtherMouseDragged) if buttons else Q.kCGEventMouseMoved) if k == "move" else \
                self.down.get(b, Q.kCGEventOtherMouseDown) if k == "down" else self.up.get(b, Q.kCGEventOtherMouseUp)
            event = Q.CGEventCreateMouseEvent(None, kind, (x, y), b)
            Q.CGEventSetFlags(event, flags)
            if k == "move":
                Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaX, round(e.get("mx", 0)))
                Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventDeltaY, round(e.get("my", 0)))
            else:
                Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, e.get("n", 1))
        Q.CGEventSetIntegerValueField(event, Q.kCGEventSourceUserData, TAG)
        return event

    def post(self, e, x, y, keys, buttons):
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, self.make(e, x, y, keys, buttons))


class Closed(Exception):
    pass


class Hand:
    """The only way anything gets pressed. Knows what it holds; once closed it presses nothing more."""

    def __init__(self, out, held: Held, theirs=None):
        self.out, self.held, self.theirs = out, held, theirs if theirs is not None else set()  # theirs: keys the user holds down themselves
        self.lock, self.closed = threading.RLock(), False

    def do(self, e: dict, x=None, y=None):
        with self.lock:
            if self.closed:
                raise Closed
            h = self.held
            if x is not None:
                h.x, h.y = x, y
            if e["k"] == "key":  # noted before it is sent: a crash in between lets go of a key that isn't down, never the reverse
                h.keys.add(e["c"])
            elif e["k"] == "down":
                h.buttons.add(e["b"])
            h.write()
            after_keys, after_buttons = h.keys - {e["c"]} if e["k"] == "keyup" else h.keys, h.buttons
            if e["k"] == "keyup" and e["c"] in self.theirs:
                pass  # the user is holding that very key: their own release will be the one the app sees
            else:
                self.out.post(e, h.x, h.y, after_keys, after_buttons)
            if e["k"] == "keyup":
                h.keys.discard(e["c"])
            elif e["k"] == "up":
                h.buttons.discard(e["b"])
            h.sent += 1
            h.write()

    def let_go(self):
        with self.lock:
            was, self.closed = self.closed, False
            try:
                for b in list(self.held.buttons):
                    self.do({"k": "up", "b": b})
                for c in sorted(self.held.keys, key=lambda c: c in st.MODIFIERS):  # the letter before its command key
                    self.do({"k": "keyup", "c": c})
            finally:
                self.closed = was

    def close(self):
        with self.lock:
            self.closed = True
            self.let_go()


def let_go_for(path) -> list:
    """For a player that died: lets go of what its file says it held. Returns what that was."""
    try:
        held = Held(path)
    except (OSError, ValueError):  # gone, or never got as far as filling it
        return []
    now = held.read()
    if not now["ok"] or not (now["keys"] or now["buttons"]):
        return []
    held.keys, held.buttons, held.x, held.y = set(now["keys"]), set(now["buttons"]), now["x"], now["y"]
    Hand(Events(), held).let_go()
    return sorted(now["keys"]) + [f"b{b}" for b in now["buttons"]]


# ---- waiting -------------------------------------------------------------------------------------------------------------
class Waiter:
    """Sleeps until a moment or until an order comes, whichever is first."""

    def __init__(self):
        self.r, self.w = os.pipe()
        os.set_blocking(self.w, False)
        self.q = select.kqueue()
        self.q.control([select.kevent(self.r, select.KQ_FILTER_READ, select.KQ_EV_ADD)], 0)

    def wake(self):
        try:
            os.write(self.w, b"x")
        except BlockingIOError:  # already full of wake-ups
            pass

    def until(self, moment: float) -> bool:
        """True when woken before the moment."""
        left = moment - time.monotonic()
        if left <= 0:
            return False
        timer = select.kevent(1, select.KQ_FILTER_TIMER, select.KQ_EV_ADD | select.KQ_EV_ONESHOT, 0x20 | 0x04, max(1, int(left * 1e9)))  # NOTE_CRITICAL | NOTE_NSECONDS
        for got in self.q.control([timer], 2, None):
            if got.filter == select.KQ_FILTER_READ:
                os.read(self.r, 4096)
                return True
        return False


# ---- playing -------------------------------------------------------------------------------------------------------------
class End(Exception):
    pass


class Jump(Exception):
    def __init__(self, at):
        self.at = at


class Player:
    """orders: a deque other threads put dicts in, waking the waiter. tell(dict): what Jarvis should know."""

    last = False            # this round is the last one
    waiting = ""            # what it is waiting for now
    now_at = 0              # the event it is at
    agreed = 0              # looks in a row that found the condition met
    look_took = peek_took = 0.0
    looking = False         # in a look that an order may break off
    ended = "stopped"       # why, when a look or a press finds the hand closed
    stuck = None            # {"step", "why", "looking for"} while it can't go on; "done" when that step was made and its result is missing
    ears = None             # stops the app's telling of changes
    stirred = False         # something changed in the app since the last look
    owed = None             # (event, how things stood before it): a step whose result hasn't been seen yet

    def __init__(self, job: dict, hand: Hand, place: Place, waiter: Waiter, tell, clock=time.monotonic):
        self.demo, self.hand, self.place, self.waiter, self.tell, self.now = job["demo"], hand, place, waiter, tell, clock
        self.events = self._path(self.demo["events"])
        self.length = self.events[-1]["t"] if self.events else 0
        self.speed = min(max(float(job.get("speed") or 1), SPEED[0]), SPEED[1])
        self.pause_said = job.get("gap")
        self._gap()
        self.times, self.seconds, self.until = job.get("times"), job.get("seconds"), job.get("until")
        self.wait_first = bool(job.get("paused"))
        self.pool = getattr(getattr(place, "mac", None), "pool", nullcontext)
        self.apps = any(e["k"] == "app" for e in self.events)
        self.patience = job.get("patience")
        place.halted = lambda: hand.closed or self.looking and bool(self.orders)
        self.orders: deque = deque()
        shown = self.demo["events"]
        ask = {id(shown[int(i)]): why for i, why in (job.get("yours") or {}).items()}   # first event of a step the user does themselves -> why
        self.pauses = {i: ask[id(e)] for i, e in enumerate(self.events) if id(e) in ask}
        self.piece = {}                         # event -> (start, end) of the piece it is in
        for a, b in st.spans(self.events):
            self.piece.update(dict.fromkeys(range(a, b), (a, b)))
        self.begin = {}                         # event -> which step
        self.steps = st.steps(shown)
        starts = {id(shown[s["from"]]) for s in self.steps}
        n = -1
        for i, e in enumerate(self.events):
            if id(e.get("_of", e)) in starts and e is e.get("_of", e):
                n += 1
            self.begin[i] = max(n, 0)
        self.shown, self.fill, self.by, self.at = shown, job.get("fill") or {}, int(job.get("by", 1)), int(job.get("at") or 0)
        self.entered: set = {int(i) for i in self.fill.get("had") or []}   # this round's values that are in already
        self.begun, self.checked = bool(self.entered), [0, 0]              # and over all rounds: read back and right, not to be read back
        self.loads = {} if place.exact else self._loads()   # event before which the user was waiting for the app -> (the step waited with, seconds they waited of their own accord)
        self.leads = {}                         # the press after which that wait comes -> the step
        for j in {j for j, _ in self.loads.values()}:
            self.leads[next(i for i in range(j - 1, -1, -1) if self.events[i]["k"] in st.PRESS)] = j
        self.unready: set = set()               # steps seen not to be possible yet since the one before
        self.done = self.moved = 0      # rounds finished; seconds the plan was moved back
        self.worst = 0.0                # the latest any event was sent
        self.lates: deque = deque(maxlen=20000)
        self.looked = self.healthy = self.asked_until = 0.0
        self.waited = None
        self.last_cum = None
        self.awake = time.clock_gettime(time.CLOCK_MONOTONIC) - time.clock_gettime(time.CLOCK_UPTIME_RAW)

    @staticmethod
    def _path(events: list[dict]) -> list[dict]:
        """The shrunk mouse path filled in again, so the pointer glides as it did."""
        out = []
        for e in events:
            p = out[-1] if out else None
            if e["k"] == "move" and p and p["k"] == "move" and p["w"] == e["w"] and (n := int((e["t"] - p["t"]) / PATH)) > 1 and (
                    abs(e["x"] - p["x"]) + abs(e["y"] - p["y"]) + abs(e["cx"] - p["cx"]) + abs(e["cy"] - p["cy"])) > 2:
                n = min(n, 400)
                for i in range(1, n):
                    out.append({**e, "_of": e, **{f: p[f] + (e[f] - p[f]) * i / n for f in ("t", "x", "y", "cx", "cy")}})
            out.append(e)
        return out

    def _loads(self) -> dict:
        out, last = {}, None
        for j, e in enumerate(self.events):
            if e["k"] == "move":
                continue
            if last is not None and (wait := e.get("load")) and e["k"] in st.PRESS:
                own = wait["own"] + max(0.0, e["t"] - self.events[last]["t"] - wait["gap"])  # "wait longer there" was said since
                out.update({i: (j, own) for i in range(last + 1, j + 1) if self.events[i]["t"] - self.events[i - 1]["t"] > STILL})
            last = j
        return out

    # -- orders --
    def order(self, o: dict):
        self.orders.append(o)
        self.waiter.wake()

    def _obey(self, i: int, one=False):
        """What was asked meanwhile. Raises when that changes where it goes on."""
        while self.orders:
            o = self.orders.popleft()
            do = o["do"]
            if do == "stop":
                raise End(o.get("why") or "stopped")
            if do == "speed":
                self._speed(o["x"])
            elif do == "gap":
                self.pause_said = o["x"]
                self._gap()
            elif do == "more":
                self.seconds = max(0.0, (self.seconds or 0) if self.seconds else self.played()) + o["seconds"]
                self.times = None
            elif do == "more_times":
                self.times, self.seconds = max(self.times or 0, self.done) + o["times"], None
            elif do == "left":  # that much from now on, whatever was planned
                self.times = self.done + o["times"] if o.get("times") else None
                self.seconds = max(0.0, self.played()) + o["seconds"] if o.get("seconds") else None
            elif do == "total":
                self.times, self.seconds = o.get("times"), o.get("seconds")
                if self.times and self.done >= self.times:
                    raise End("times")
            elif do == "until":
                self.until, self.times, self.seconds, self.agreed = o.get("until"), None, None, 0
            elif do == "last":
                self.last = True
            elif do == "status":
                self.tell({"status": self.status(i)})
            elif do == "skip":
                raise Jump(self._next(i))
            elif do == "next_round":
                raise Jump(len(self.events))
            elif do == "retry":  # said when it is stuck; while it plays, or is still trying, a step done must not be done twice
                pass
            elif do == "restart":
                self.start, self.paused_for, self.done, self.place.round = self.now(), 0.0, 0, self.first_round
                raise Jump(0)
            elif do == "pause":
                self._pause(i, o.get("why") or "", bool(o.get("trouble")))
            if one:
                return

    def status(self, i: int) -> dict:
        """Where it stands, from what was really done."""
        length = (self.length + self.gap) / self.speed
        played = max(0.0, self.played())
        left = self._left()
        rounds = max(0, self.times - self.done) if self.times else None
        # What is left of a counted playing is reckoned from the rounds as they are laid out, less the part of this one that is over.
        inside = min(max(0.0, self.now() - self.base), length)
        return {"rounds": self.done, "step": self.begin.get(min(i, len(self.events) - 1), 0), "steps": max(self.begin.values(), default=0) + 1, "played": round(played, 1), "paused": round(self.paused_for, 1),
                "left": round(left, 1) if left is not None else round(rounds * length - inside, 1) if rounds else None, "rounds_left": rounds, "speed": self.speed,
                "waiting": self.waiting, "until": self.until, "last": self.last, "sent": self.hand.held.sent, "checked": self.checked, "stuck": self.stuck}

    def _next(self, i: int) -> int:
        return next((j for j in range(i + 1, len(self.events)) if self.begin[j] > self.begin.get(i, 0)), len(self.events))

    def _first(self, step: int) -> int:
        return next(j for j in range(len(self.events)) if self.begin[j] == step)

    def _gap(self):
        """The wait between rounds, in the time of the demonstration: a wait that was said ("three seconds") is that long at any speed."""
        gap = max(0.0, st.joint(self.demo["events"]) if self.pause_said is None else float(self.pause_said) * self.speed)
        self.gap = max(gap, 0.02 - self.length)  # fifty rounds a second is the most: past that an app only falls behind

    def _speed(self, x):
        x = min(max(float(x), SPEED[0]), SPEED[1])
        at = (self.now() - self.base) * self.speed   # where in the demonstration we are
        self.speed = x
        self.base = self.now() - at / x
        self._gap()

    def played(self) -> float:
        return self.now() - self.start - self.paused_for

    def _pause(self, i: int, why: str, trouble: bool, yours=False, of=None):
        """Lets go of everything and waits. A mouse button let go can't be pressed again as if nothing happened, so that piece counts as done;
        a key held down is pressed again and held for the rest of its time. of: the event it is about, when that isn't the one it is at."""
        at_step, again = self.begin.get(i if of is None else of, 0), False
        self.stuck = {"step": at_step, "why": why, "looking for": self.place.about(self.events[min(i, len(self.events) - 1) if of is None else of]), **({} if of is None else {"done": True})} if trouble else None
        keys, mouse = set(self.hand.held.keys), bool(self.hand.held.buttons)
        self.hand.let_go()
        at = self.now()
        self.tell({"paused": why, "trouble": trouble, "step": at_step})
        while True:
            # Orders that came along with the pause used up their wake-up already: a "stop" among them would lie there for a second.
            if not self.orders and not self.waiter.until(min(at + PAUSED_MOST, time.monotonic() + 1)) and self.now() - at >= PAUSED_MOST:
                raise End("I'd been paused for fifteen minutes")
            self.hand.held.write()  # a sign of life for the watchdog
            on = False
            while self.orders:
                o = self.orders.popleft()
                if o["do"] == "status":
                    gone = self.now() - at  # as if the pause ended now, for the answer only
                    self.paused_for += gone
                    self.base += gone
                    self.tell({"status": self.status(i)})
                    self.paused_for -= gone
                    self.base -= gone
                elif o["do"] in ("resume", "retry") or o["do"] == "skip" and of is not None:  # the step it is about was done: leaving it be is going on
                    on, again = True, o["do"] == "retry"
                elif o["do"] in ("skip", "restart", "next_round"):
                    self.orders.appendleft(o)
                    on = True
                    break
                elif o["do"] == "stop":
                    raise End(o.get("why") or "stopped")
                elif o["do"] != "pause":
                    self.orders.appendleft(o)
                    self._obey(i, one=True)
            if on:
                break
        gone = self.now() - at
        self.base += gone
        self.paused_for += gone
        self.place.at.clear()  # looked up again: windows may have come and gone
        self.stuck = self.owed = None
        self.tell({"resumed": True})
        self._front(i)
        if self.orders:
            self._obey(i)
        if again:
            raise Jump(self._first(at_step))
        if yours:
            raise Jump(self._next(i))
        if mouse:
            raise Jump(self.piece.get(i, (0, i + 1))[1])
        for c in sorted(keys, key=lambda c: c not in st.MODIFIERS):
            self.hand.do({"k": "key", "c": c})

    # -- time --
    def _left(self) -> float | None:
        return None if not self.seconds else self.seconds - self.played()

    def _wait(self, i: int, moment: float):
        """Until the moment, minding orders, the time limit and what is held."""
        while True:
            self._obey(i)
            now = self.now()
            if (left := self._left()) is not None and left <= 0:
                if not self.begun:
                    raise End("time")
                self.last, self.seconds, left = True, None, None  # a row that was begun is finished first
            moment_now = moment() if callable(moment) else moment
            if now - self.healthy >= HEALTH and moment_now - now > 0.002 or now - self.healthy >= 2 * HEALTH:
                self._mind(i, moment_now - now)  # steps close together leave no other moment for it
                continue
            if now >= moment_now:
                return
            look = moment_now
            if left is not None:
                look = min(look, now + left)
            if self.hand.held.keys or self.hand.held.buttons:
                look = min(look, now + HELD_LOOK)
            look = min(look, now + HEALTH)
            self.waiter.until(look)
            if self.now() < moment_now:
                self._mind(i, moment_now - self.now())

    # -- looking --
    def _look(self, i: int, ask, *a):
        """One look. A stop or any other order breaks it off between two questions to the app, however slowly that answers."""
        while True:
            self.looking = True
            try:
                with self.pool():
                    return ask(*a)
            except Halted:
                pass
            finally:
                self.looking = False
            if self.hand.closed:
                raise Closed
            self._obey(i)

    def _stir(self):
        if not self.stirred:
            self.stirred = True
            self.waiter.wake()

    def _rest(self, i: int, e: dict, took: float, n: int):
        """Until the app says that something changed, or a while that grows; never so short that looking becomes all it does."""
        if self.ears is None and (w := self.place.at.get(e["w"])) and (stirs := getattr(self.place.mac, "stirs", None)):
            self.ears = stirs(w["pid"], self._stir) or False
        least = max(LOOK, 4 * took)
        most = max(least, min(LOOK * 1.5 ** n, LOOK_MOST[bool(self.ears)]))
        at = self.now()
        self.stirred = False
        self._wait(i, lambda: at + (least if self.stirred else most))

    def _deaf(self):
        if self.ears:
            self.ears()
        self.ears = None

    def _ran(self) -> float:
        """A clock that stands still while it is paused."""
        return self.now() - self.paused_for

    def _patience(self, i: int) -> float:
        """How long step i may take to become possible: as long as was said, else ten seconds, or three times what it took when it was shown."""
        if self.patience is not None:
            return float(self.patience)
        return min(PATIENCE_MOST, max(PATIENCE, 3 * (self.events[i].get("load") or {}).get("gap", 0)))

    def _mind(self, i: int, spare: float = 1.0):
        """The looks taken while waiting: cheap, and never on every event."""
        now = self.now()
        self.hand.held.write()
        try:
            if now - self.healthy >= HEALTH:
                self.healthy = now
                asleep = time.clock_gettime(time.CLOCK_MONOTONIC) - time.clock_gettime(time.CLOCK_UPTIME_RAW)
                if asleep - self.awake > 1:
                    self.awake = asleep
                    raise Trouble("The Mac was asleep.")
                self._look(i, self.place.health)
            if (self.hand.held.keys or self.hand.held.buttons) and now - self.looked >= HELD_LOOK * 0.9:
                self.looked = now
                self._look(i, self.place.guard, self.events[min(i, len(self.events) - 1)])
            # Reading a whole window can take a while: it is done where the plan leaves room, and the longer it takes the less often.
            if self.until and now - self.asked_until >= max(HEALTH, 8 * self.look_took) and spare > max(0.05, 1.5 * self.look_took):
                self.asked_until = now
                met = self._look(i, self.place.met, self.until)
                self.look_took = self.now() - now
                self.agreed = self.agreed + 1 if met else 0
                if self.agreed >= int(self.until.get("looks", 2)):  # a flicker isn't it
                    raise End("until")
        except (Trouble, Wait) as t:
            self._pause(i, str(t), True)

    def _place(self, i: int):
        """Where event i goes, waiting for it to be there. The waiting moves the plan; the looking itself, done ahead of time, doesn't."""
        first, e, before, n = self._ran(), self.events[i], None, 0
        try:
            while True:
                began = self.now()
                try:
                    spot = self._look(i, self.place.ready, e)
                    if spot is None or not (self.waited or self.place.found[2]) or before and max(abs(spot[0] - before[0]), abs(spot[1] - before[1])) <= 1:
                        self.waiting, self.stuck = "", None
                        return spot
                    # It has just come up, or it lies somewhere else: it may still be on its way.
                    before, why = spot, f"I'm waiting for {self.place.about(e)} to stop moving."
                    if self._ran() - first < self._patience(i):
                        self._wait(i, self.now() + SETTLED)
                        continue
                except Finished as f:
                    raise End(f"finished: {f}") from f
                except Already:
                    raise Jump(self._next(i)) from None
                except Trouble as t:
                    self._pause(i, str(t), True)
                    first, before, n = self._ran(), None, 0
                    continue
                except Wait as w:
                    before, why = None, str(w)
                    if (g := e.get("opt")) and self._ran() - first >= MAYBE and e is next(x for x in self.events if x.get("opt") == g and x["k"] == "down"):
                        raise Jump(next((j for j in range(i, len(self.events)) if self.events[j].get("opt") != g), len(self.events))) from None  # not there this time
                if self._ran() - first >= self._patience(i):
                    self._pause(i, why, True)
                    first, before, n = self._ran(), None, 0
                    continue
                self.waiting = self.waited = why
                if self._ran() - first > 1:
                    self.stuck = {"step": self.begin.get(i, 0), "why": why, "looking for": self.place.about(e)}
                self._rest(i, e, self.now() - began, n)
                n += 1
        finally:
            self._deaf()

    def _peek(self, i: int, j: int):
        """Where step j could be done, if that is possible by now; None otherwise. Changes nothing, not even what is scrolled into view."""
        found, self.place.passive, began = self.place.found, True, self.now()
        try:
            if self.owed is None or self._look(i, self.place.came, self.events[self.owed[0]], self.owed[1]):
                return self._look(i, self.place.ready, self.events[j]) or True
        except (Wait, Trouble, Finished):
            pass
        except Already:
            return True
        finally:
            self.place.found, self.place.passive, self.peek_took = found, False, self.now() - began
        self.unready.add(j)
        return None

    def _sooner(self, i: int, j: int, own: float):
        """The user was waiting here for the app and not of their own accord: as soon as step j can be done the wait is over. Only when it was seen
        that it couldn't be before: the button of the page that is just going away looks the same as the one of the page that is coming."""
        e, n, before = self.events[i], 0, None
        end = min(e["t"], self.events[j]["t"] - own)          # where in the demonstration this wait ends at the latest
        at = lambda: (self.now() - self.base) * self.speed    # where in it we are
        most = self._ran() + max(0.0, end - at()) / self.speed + (self._patience(j) if own else 0)
        try:
            while self._ran() < most and (own and j in self.unready or at() < end - LEAD * self.speed):
                began = self.now()
                spot = self._peek(i, j)
                if spot and spot == before and j in self.unready:
                    self.base -= (end - at()) / self.speed  # back again when the app took longer than it did then: what the user waited of their own accord is still to come
                    return
                before = spot
                if spot and j in self.unready:
                    self._wait(i, self.now() + SETTLED)
                else:
                    self._rest(i, self.events[j], self.now() - began, n)
                    n += 1
        finally:
            self._deaf()

    # -- what came of a step --
    def _came(self, i: int):
        """The last step had a result when it was shown. Nothing else is done before that is there. A click that did nothing at all is made once
        more, if nothing can come of doing it twice; else the user hears what is missing."""
        (d, was), self.owed = self.owed, None
        e, first, n, repeated, longer = self.events[d], self._ran(), 0, False, False
        said, patience = self._said(d), self._patience(i)
        try:
            while not self._look(i, self.place.came, e, was):
                why = f"Nothing happened after I {said}."
                try:
                    self._look(i, self.place.guard, e)
                    if self._ran() - first >= patience:
                        if not longer and self._look(i, self.place.loading, e):
                            first, longer = self._ran(), True
                        elif not repeated and self._may_repeat(d) and self._look(i, self.place.as_it_was, e, was):
                            self._press_again(i, d)
                            first, n, repeated = self._ran(), 0, True
                        else:
                            why = f"{self.demo['windows'][e['w']]['app']} is still loading after I {said}." if longer and self._look(i, self.place.loading, e) else why
                            return self._pause(i, why, True, of=d)
                except Trouble as t:
                    if self._ran() - first >= patience or not self._look(i, self.place.only_tells, e):  # "Saving..." goes away by itself
                        return self._pause(i, str(t), True, of=d)
                except Wait:  # the button isn't as it was: so something did happen, though not what should have
                    return self._pause(i, f"I {said}, and what should have come of it didn't.", True, of=d)
                self.waiting = why
                if self._ran() - first > 1:
                    self.stuck = {"step": self.begin.get(d, 0), "why": why, "looking for": f"what comes after I {said}", "done": True}
                self._rest(i, e, 0.0, n)
                n += 1
            self.waiting, self.stuck = "", None
        finally:
            self._deaf()

    def _said(self, i: int) -> str:
        """ "clicked Next"."""
        first, _, rest = st.words(self.steps[self.begin[i]], self.demo).partition(" ")
        return f"{ {'click': 'clicked', 'press': 'pressed', 'hold': 'held', 'drag': 'dragged', 'type': 'typed'}.get(first, first)} {rest}".replace("double click", "double clicked").replace("right click", "right clicked")

    def _may_repeat(self, i: int) -> bool:
        """One plain click on a button by name, that doesn't send, buy, delete, finish or switch anything."""
        s, known = self.steps[self.begin[i]], self.events[i].get("a") or {}
        return s["do"] == "click" and s["n"] == 1 and s["e"]["b"] == 0 and not s["mods"] and known.get("role") in ("AXButton", "AXLink", "AXTab") and bool(known.get("label")) and \
            not st.danger(s, self.demo) and not ENDS_RE.search(known["label"])

    def _press_again(self, i: int, d: int):
        e = self.events[d]
        up = next(x for x in self.events[d:] if x["k"] == "up")
        spot = self._look(i, self.place.ready, e)
        self.hand.do(e, *spot)
        self._wait(i, self.now() + (up["t"] - e["t"]) / self.speed)
        self.hand.do(up, *spot)

    # -- the rounds --
    def _front(self, i):
        """The right window in front, when it isn't: at the start, after a pause, and where the user went to another app when showing it."""
        e = self.events[min(i, len(self.events) - 1)]
        end = self.now() + 3
        asked = False
        while True:
            try:
                now = self.place.window(e["w"])
                if self.place.mac.front() == now["pid"]:
                    return
                if not asked:
                    self.place.mac.bring(now["pid"], now["id"])
                    asked = True
                why = f"I couldn't bring {now['app']} to the front."
            except (Wait, Trouble) as t:
                why = str(t)
            if self.now() > end:
                self._pause(i, why, True)
                return
            self._wait(i, self.now() + 0.05)

    first_round = 0

    def run(self) -> str:
        self.first_round = self.place.round
        self.start = self.base = self.now()
        self.paused_for = 0.0
        why = ""
        try:
            try:
                self.place.health()
            except Trouble as t:
                raise End(str(t)) from t
            if self.wait_first:
                self._pause(0, "", False)
            self._front(0)
            self.start = self.base = self.now()  # the time asked for starts with the first thing done
            self.paused_for = 0.0
            i = next((i for i, e in enumerate(self.events) if e is self.shown[self.at]), 0) if self.at else 0
            self.base -= self.events[i]["t"] / self.speed if i else 0
            self.tell({"playing": True})
            while True:
                try:
                    self._round(i)
                except Jump as j:
                    self.hand.let_go()
                    self.owed = self.stuck = None
                    self.waiting = ""
                    i = j.at
                    if i < len(self.events):
                        self.base = self.now() - self.events[i]["t"] / self.speed
                        continue
                    self.base = self.now() - self.length / self.speed
                i, self.pressed = 0, -1
                self._row_over()
                self.done += 1
                self.place.round += self.by
                self.hand.held.rounds = self.done
                if self.last or self.times and self.done >= self.times:
                    raise End("last" if self.last else "times")
                if self.until:
                    try:
                        self._between()
                    except Jump:  # skip or start again, said between two rounds: the next one begins either way
                        pass
                self.base += (self.length + self.gap) / self.speed
                if self.apps:
                    self._front(0)
        except End as e:
            why = str(e)
        except (Closed, Halted):
            why = self.ended
        except (Trouble, Wait) as t:
            why = str(t)
        finally:
            self.hand.close()
            if self.pressed >= 0 and self.goes_on() is None:  # it ended after the last thing of a round: that round is done
                self._row_over()
                self.done += 1
                self.now_at, self.pressed = 0, -1
            if self.begun:
                self._mark("stop", i=self.goes_on())
        return why

    def goes_on(self) -> int | None:
        """Where it would go on: the event (as shown) of the first thing not done yet, None when only moving is left. A piece that was begun counts as
        done, a value doesn't."""
        i = min(self.now_at, len(self.events) - 1)
        a, b = self.piece.get(i, (i, i + 1))
        if self.pressed == a:
            a = b
        if all(e["k"] == "move" for e in self.events[a:]):
            return None
        return next((n for e in self.events[a:] for n, s in enumerate(self.shown) if s is e.get("_of", e)), 0)

    # -- each round its own values --
    def _values(self):
        rounds = self.fill["rounds"]
        if self.done >= len(rounds):
            raise End("finished: that was the last one")
        for i, v in rounds[self.done].items():
            e = self.shown[int(i)]
            if isinstance(v, dict):
                e["a"] = {**e["a"], **v}
            else:
                e["s"] = v

    def _mark(self, what: str, **more):
        """In the ledger, at once: whatever happens next, what was entered is known."""
        from jarvis.demo import data
        if self.fill.get("ledger"):
            data.mark(Path(self.fill["ledger"]), s=what, **self.fill["rows"][self.done], **more)

    def _row_over(self):
        if self.fill:
            wanted = {int(i) for i, v in self.fill["rounds"][self.done].items() if not isinstance(v, dict)}
            self._mark("done" if wanted <= self.entered else "left")
        self.entered, self.begun = set(), False

    def _fill(self, i: int):
        """Types this round's value, and looks whether that is what the field says then."""
        from jarvis.demo import data
        e, mac = self.events[i], self.place.mac
        if self.shown.index(e) in self.entered:  # tried again after the user put it right: typed once more it would stand there twice
            return
        if self.owed:
            self._came(i)
        self._place(i)  # the right window in front, and no password field
        if not self.begun:
            self.begun = True
            self._mark("begun")
        field = mac.focused(self.place.at[e["w"]]["pid"])
        before = data.reads(mac, field)
        for n, c in enumerate(e["s"]):
            if n:
                self._wait(i, self.now() + e["pace"] / self.speed)
                self._place(i)
            self.hand.do({"k": "key", "c": 0, "u": c})
            self.hand.do({"k": "keyup", "c": 0, "u": c})
        end = self.now() + 1
        while (right := self._stands(e, field, before)) is False and self.now() < end:
            self._wait(i, self.now() + LOOK)
        self.entered.add(self.shown.index(e))
        if right is False:
            self._pause(i, f"What stands there now isn't the {e['name']} I typed. Put it right and say continue.", True)
        self.checked[right is None] += 1
        self._mark("in", i=self.shown.index(e))
        self.base = self.now() - e["t"] / self.speed

    def _stands(self, e, field, before) -> bool | None:
        """None: the field doesn't say what is in it."""
        from jarvis.demo import data
        mac = self.place.mac
        with self.pool():
            now = mac.focused(self.place.at[e["w"]]["pid"])
            after = data.reads(mac, now)
        if not e["s"] or after is None or now == field and before is None:
            return None
        return data.landed(before if now == field else "", after, e["s"])  # a cell opens a field of its own for what is typed in it

    def _between(self):
        """Between two rounds the condition is always looked at, and when it seems met, once more a moment later."""
        for _ in range(int(self.until.get("looks", 2)) if self.until else 0):
            self.asked_until, before = 0.0, self.agreed
            self._mind(len(self.events) - 1)
            if not self.until or self.agreed <= before:
                return
            began = self.now()
            self._wait(len(self.events) - 1, began + LOOK)
            self.base += self.now() - began

    def _round(self, first: int):
        self.last_cum, self.pressed = None, -1
        if not first:
            self.entered = set()
        if self.fill:
            self._values()
        for i in range(first, len(self.events)):
            with self.pool():
                self._event(i)
        if self.owed and (self.last or self.times and self.done + 1 >= self.times):  # nothing comes after it that would look
            self._came(len(self.events) - 1)

    def _event(self, i: int):
        e = self.events[i]
        self.now_at = i
        due = lambda: self.base + e["t"] / self.speed
        if e["k"] == "you" or i in self.pauses:
            self._wait(i, due)
            self._pause(i, self.pauses.get(i) or "The next part is private, so that's yours to fill in.", True, yours=True)
        spot, free = None, not (self.hand.held.keys or self.hand.held.buttons)
        if i in self.loads and free:
            self._sooner(i, *self.loads[i])
        if e["k"] in ("down", "scroll") or e["k"] == "key" and not e.get("r"):
            self.waited = None
            if free:
                self._wait(i, lambda: due() - LEAD)
                if self.owed and self.owed[0] < i and self.begin[self.owed[0]] == self.begin[i]:  # the second half of a double click waits for nothing
                    self.owed = None
                if self.owed:
                    self._came(i)
            spot, was = self._place(i), self.paused_for
            if (j := self.leads.get(i)) is not None:
                self.unready.discard(j)
                if due() - self.now() > max(0.1, 2 * self.peek_took):
                    owed, self.owed = self.owed, None
                    self._peek(i, j)
                    self.owed = owed
            if self.waited is None and due() - self.now() > 0.05:
                self._wait(i, lambda: due() - AGAIN)
                if not self._look(i, self.place.still):
                    self.waited = "moved"
                    spot, was = self._place(i), self.paused_for
                self._wait(i, due)
                try:  # it was looked up ahead: is it still so?
                    self._look(i, self.place.guard, e)
                except (Trouble, Wait) as t:
                    self._pause(i, str(t), True)
                    spot, was = self._place(i), self.paused_for
        elif e["k"] in ("app", "fill"):
            self._wait(i, due)
            (self._front if e["k"] == "app" else self._fill)(i)
            return
        self._wait(i, due)
        if spot is not None and self.paused_for != was:  # paused since it was looked up: the window may be anywhere now
            spot = self._place(i)
        late = self.now() - due()
        if late > LATE:
            self.base += late
            self.moved += late
        else:
            self.worst = max(self.worst, late)
            self.lates.append(late)
        if e["k"] == "move":
            cx, cy = self.last_cum or (e["cx"], e["cy"])
            self.last_cum = (e["cx"], e["cy"])
            self.hand.do({**e, "mx": e["cx"] - cx, "my": e["cy"] - cy}, *self.place.spot(e))
        elif e["k"] == "up":
            self.hand.do(e, *(self._release(e)))
        else:
            self.pressed = self.piece[i][0]
            if e.get("did") and not self.place.exact:
                self.owed = i, self.place.before(e)
            self.hand.do(e, *(spot or ()))
            if e["k"] == "down":
                x, y = self.place.spot(e)
                self.off = (spot[0] - x, spot[1] - y)

    pressed = -1            # the last piece in which something was pressed
    off = (0.0, 0.0)  # how far a button had moved from where it was shown: its release goes with it

    def _release(self, e):
        x, y = self.place.spot(e)
        return x + self.off[0], y + self.off[1]


# ---- the user's own hands ------------------------------------------------------------------------------------------------
def combo(text: str) -> tuple[int, int]:
    """ "ctrl+option+period" -> (key code, modifier flags)."""
    codes = {**{v: k for k, v in st.LETTERS.items()}, "escape": 53, "esc": 53, "period": 47, "space": 49, "delete": 51, "return": 36, "f1": 122, "f5": 96, "f12": 111}
    flags = {"shift": 0x20000, "ctrl": 0x40000, "control": 0x40000, "option": 0x80000, "alt": 0x80000, "cmd": 0x100000, "command": 0x100000}
    *mods, key = [p.strip().lower() for p in text.split("+")]
    if key not in codes or any(m not in flags for m in mods):
        raise ValueError(f"demonstrations.stop_key: I don't know the key {text!r}")
    return codes[key], sum(flags[m] for m in mods)


class Watch:
    """Sees the user's own keys and mouse while something is played: for the stop key, and to stand back when they take over. Only that something
    was pressed is used; which key it was is compared with the stop key and forgotten."""

    def __init__(self, stop, took_over, key="escape", way="pause"):
        self.stop, self.took_over, self.way = stop, took_over, way
        self.key, self.flags = combo(key)
        self.theirs: set = set()
        self.last, self.drift, self.since = 0.0, 0.0, time.monotonic()

    def see(self, kind: str, code: int, flags: int, moved: float, tag: int, now: float):
        if tag == TAG:
            return
        if kind == "key":
            if code == self.key and flags & Events.ALL == self.flags:
                return self.stop("the stop key")
            self.theirs.add(code)
        elif kind == "keyup":
            self.theirs.discard(code)
            return
        elif kind == "move":
            self.drift = (0 if now - self.last > 0.4 else self.drift) + moved
            self.last = now
            if self.drift < NUDGE or now - self.since < SETTLING:
                return
        elif kind == "up":
            return
        if self.way == "pause":
            self.drift = 0
            self.took_over()

    def start(self) -> bool:
        import Quartz as Q
        kinds = {Q.kCGEventKeyDown: "key", Q.kCGEventKeyUp: "keyup", Q.kCGEventMouseMoved: "move", Q.kCGEventLeftMouseDragged: "move", Q.kCGEventRightMouseDragged: "move",
                 Q.kCGEventLeftMouseDown: "click", Q.kCGEventRightMouseDown: "click", Q.kCGEventOtherMouseDown: "click", Q.kCGEventScrollWheel: "click", Q.kCGEventFlagsChanged: "flags"}
        F = lambda e, f: Q.CGEventGetIntegerValueField(e, f)

        def seen(_proxy, kind, e, _info):
            if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                Q.CGEventTapEnable(self.tap, True)
            elif what := kinds.get(kind):
                code, flags = F(e, Q.kCGKeyboardEventKeycode), Q.CGEventGetFlags(e)
                if what == "flags":
                    what = "key" if any(code in codes and flags & flag for codes, flag in Events.FLAGS) else "keyup"
                self.see(what, code, flags, abs(F(e, Q.kCGMouseEventDeltaX)) + abs(F(e, Q.kCGMouseEventDeltaY)) if what == "move" else 0, F(e, Q.kCGEventSourceUserData), time.monotonic())
            return e
        self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap, Q.kCGEventTapOptionListenOnly, sum(1 << k for k in kinds), seen, None)
        if self.tap is None:
            return False
        self.theirs.update(c for c in range(128) if Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, c))  # held before anything was played

        def loop():
            source = Q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
            Q.CFRunLoopAddSource(Q.CFRunLoopGetCurrent(), source, Q.kCFRunLoopCommonModes)
            Q.CGEventTapEnable(self.tap, True)
            Q.CFRunLoopRun()
        threading.Thread(target=loop, name="hands", daemon=True).start()
        return True


class Nowhere:
    """For measuring: everything runs, nothing is pressed."""

    def post(self, *a):
        pass


def main(state_file: str):
    signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM, signal.SIGINT})  # taken by its own thread, which no slow app can hold up
    told = threading.Lock()

    def tell(what: dict):
        with told:
            try:
                sys.stdout.write(json.dumps(what) + "\n")
                sys.stdout.flush()
            except OSError:  # Jarvis is gone; the end of stdin stops us
                pass
    job = json.loads(sys.stdin.readline())
    waiter, held = Waiter(), Held(state_file, new=True)
    if job.get("dry"):
        from jarvis.demo.dry import Still
        out, mac = Nowhere(), Still(job["demo"])
    else:
        out, mac = Events(), Mac()
    watch = Watch(None, None, job.get("stop_key") or "escape", job.get("on_touch") or "pause")
    hand = Hand(out, held, watch.theirs)
    place = Place(job["demo"], mac, exact=bool(job.get("exact")), each_row=bool(job.get("each_row")), number=job.get("window"))
    if job.get("each"):   # not over and over: each time it comes up
        from jarvis.demo.lookout import Lookout
        player = Lookout(job, hand, place, waiter, tell)
    else:
        player = Player(job, hand, place, waiter, tell)
        place.round = int(job.get("round") or 0) * player.by

    def stop(why):
        player.ended = why
        hand.close()
        player.order({"do": "stop", "why": why})
    watch.stop, watch.took_over = stop, lambda: player.order({"do": "pause", "why": "you took over"})

    def orders():
        for line in sys.stdin:
            o = json.loads(line)
            if o["do"] == "stop":
                stop(o.get("why") or "stopped")
            else:
                player.order(o)
        stop("Jarvis is gone")

    def signals():
        signal.sigwait({signal.SIGTERM, signal.SIGINT})
        stop("told to stop")
    for work in (orders, signals):
        threading.Thread(target=work, name=work.__name__, daemon=True).start()
    if not job.get("dry") and not watch.start():
        tell({"over": "I'm not allowed to see the keyboard, so I couldn't notice you stopping me. That's Accessibility, in System Settings.", "rounds": 0, "failed": True})
        return
    began = time.monotonic()
    why = player.run()
    late = sorted(player.lates)
    import resource
    use = resource.getrusage(resource.RUSAGE_SELF)
    tell({"over": why, "at": player.goes_on() or 0, "status": player.status(player.now_at), "rounds": player.done, "sent": held.sent, "seconds": round(time.monotonic() - began, 3), "held": len(held.keys) + len(held.buttons),
          "late_ms": round(late[len(late) // 2] * 1000, 3) if late else 0, "late_95_ms": round(late[int(len(late) * .95)] * 1000, 3) if late else 0,
          "late_most_ms": round(player.worst * 1000, 3), "moved_ms": round(player.moved * 1000, 1), "cpu": round(use.ru_utime + use.ru_stime, 3), "mb": round(use.ru_maxrss / 1e6, 1)})


if __name__ == "__main__":
    from jarvis.demo import play   # lookout.py knows this file by that name, and there may be only one of it
    play.main(sys.argv[1])
