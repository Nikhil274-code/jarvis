"""Waiting for one thing to come up anywhere in one window, and pressing it once each time it does. Runs in the player's process (play.py) in the
place of its Player, with the same Hand, checks, stop key and watchdog; no model.

    Eyes on it, the cheapest that will do: the app's own account of its window when the thing has a name there (Names), else pictures of that one
    window, taken only while this runs and never kept (Pictures).
    One Track for each time it comes up. What was pressed isn't pressed again until it has really gone: a flicker, a panel sliding over it and
    a thing that moves on are the same one still; one that comes back to the same spot is a new one.
    Pressed only after two looks that agree, and one more at the newest picture right before. Anything less certain is counted and left alone.

    LEARNING (record.py) -> ARMED -> SEARCHING -> CANDIDATE_FOUND -> VALIDATING -> ACTION_DISPATCHED -> WAITING_FOR_DISAPPEARANCE -> SEARCHING ...
    and PAUSED, STOPPED, FAILED
"""

import time
from collections import deque
from contextlib import nullcontext

from jarvis.demo.place import Trouble, Wait
from jarvis.demo.play import HEALTH, PAUSED_MOST, Closed, End
from jarvis.demo.states import Halted

GONE = 0.15          # not seen for this long: gone. Shorter is a flicker
AFTER = 0.25         # so long after a press one more picture is taken: is it gone, does it move? Another in its place later is a new one then
AGAIN = 0.05         # and so long after a pressed thing isn't seen for the first time, which comes well within GONE: a flicker, or gone?
AGREE = 0.045        # two looks, or one and nothing changed since, at least this far apart
ASKS = 4             # pictures asked for to make sure of one thing, at most, besides the regular ones
QUIET = 1.2          # the system sends nothing while a window stays the same, and also when it has stopped looking: after this long, a picture is asked for
BLIND = 5.0          # nothing for this long, though asked: the pictures are begun anew
FRESH = 0.2          # a window that hasn't been heard of for longer isn't known to look like its last picture
STOOD = 0.3             # so long unchanged is standing still
DOUBTED = 0.35       # in sight this long and still not sure: that's one it isn't sure of
SHOWN = 0.4          # while it only points things out, a picture this often: the frames have to keep up with what they are round
CAME = 2.5           # so long after a press something may still come of it: two pictures
COVERED = 4.0        # what a panel slid over is waited for so long
MIDDLE = 100         # points
REACT = 0.012        # the pointer is there this long before it presses
HOLD = 0.035         # and presses this long
NAMES_EVERY = (0.08, 0.5)   # between two looks by name: after the app told of a change; when it tells nothing
LOST = 1.5           # no sign of the window's picture for so long: it is asked for anew
WHYS = {"gone": "it was gone before I could be sure", "doubt": "it looked a little different, so I left it", "way": "something lay over it", "late": "it was gone when I got there"}


class Track:
    def __init__(self, seen, t):
        self.seen, self.first, self.last = seen, t, t      # the newest look at it, when it came, when it was last there
        self.sure_since = t if seen.sure else None
        self.looks = int(seen.sure)
        self.pressed = 0.0                                 # when; 0: not yet
        self.verified = self.told = self.doubted = False
        self.asked, self.asks = 0.0, 0                     # when a picture to make sure was last asked for, and how often
        self.missing = 0.0                                 # since when it isn't seen
        self.covered = False
        self.why = ""
        self.v = (0.0, 0.0)                                # points a second
        self.pace = None                                   # how fast it goes, points a second; None: it was seen only once
        self.look = None                                   # what it looked like when pressed
        self.behind = None                                 # what was in its place before it came

    def where(self, t):
        """Where its middle is by now, when it goes on as it did."""
        x, y = self.seen.middle
        gone = min(max(0.0, t - self.last), 0.25)
        return x + self.v[0] * gone, y + self.v[1] * gone


class Pictures:
    """The thing by its looks."""

    def __init__(self, e, place, wake, source=None):
        from jarvis.demo import frames, sight
        self.sight = sight.Sight([sight.unpack(s) for s in e["see"]], [sight.unpack(s) for s in e.get("not", ())], bool(e.get("exact")))
        self.place, self.wake, self.source = place, wake, source or frames.of
        self.slot, self.read, self.size, self.frame, self.before = None, 0, None, None, None
        self.stood = 0.0   # until when the picture before the newest one was known to hold

    def open(self, window):
        self.close()
        self.size = window["box"][2:]
        self.slot = self.source(self.place.mac, window, self.wake)
        self.read, self.begun = 0, time.monotonic()

    def close(self):
        if self.slot is not None:
            self.slot.close()
        self.slot = None

    def fits(self, window):
        """The window may have another size by now."""
        if window["box"][2:] != self.size:
            self.size = window["box"][2:]
            self.slot.resize(self.size)

    @property
    def over(self):
        return self.slot.over or ("no pictures" if self.quiet() >= BLIND else "")

    def quiet(self) -> float:
        """How long nothing has been heard of the window."""
        return time.monotonic() - max(self.slot.alive, self.begun) if self.seldom else 0.0

    def new(self):
        """(what is seen, when) in a picture not looked at yet, else None."""
        frame = self.slot.newest()
        if frame is None or frame.n == self.read:
            return None
        self.read, self.before, self.frame = frame.n, self.frame, frame
        if self.before is not None:
            self.before.sharp = None   # large, and only the newest is judged by it
        self.stood = frame.stood
        return list(self.sight.look(frame.pixels, frame.sharp)), frame.t

    def window(self, x, y):
        """A point of the picture in points of the window: they are as large, but for a system that draws the window smaller for a while."""
        h, w = self.frame.pixels.shape[:2]
        return x * self.size[0] / w, y * self.size[1] / h

    def alive(self):
        """When the window was last known to look like the picture that was looked at."""
        frame = self.slot.newest()
        return 0.0 if frame is None or frame.n != self.read else self.slot.alive

    @property
    def seldom(self) -> bool:
        """Regular pictures come too far apart to press by: more are asked for around a press."""
        from jarvis.demo import frames
        return frames.FPS <= 5

    def soon(self):
        self.slot.soon()

    def rest(self, now, waiting):
        return now + (0.02 if waiting and not self.seldom else HEALTH)

    def again(self, track, now):
        """The spot to press, in points of the window, by the newest picture there is; None when it isn't surely there."""
        frame = self.slot.newest()
        if frame is None or now - self.slot.alive > FRESH:
            return None
        gone = max(0.0, frame.t - track.last)
        seen = track.seen
        if frame.n == self.read and gone == 0:
            got = seen   # that very picture has just been looked at
        else:
            guess = type(seen)(**{**seen.__dict__, "x": seen.x + track.v[0] * gone, "y": seen.y + track.v[1] * gone})
            got = self.sight.still(frame.pixels, guess, 10 if track.v == (0.0, 0.0) else 16, frame.sharp)
        if got is None or max(map(abs, track.v)) * (time.monotonic() - frame.t + REACT) > 0.5 * min(got.w, got.h):
            return None   # not there; or by now it may be somewhere else
        # Where it will be in a moment is a guess, a few points off: a small thing that moves is pressed in its middle, not near its edge.
        x, y = got.middle if track.v != (0.0, 0.0) and max(got.w, got.h) <= MIDDLE else self.sight.spot(got)
        ahead = time.monotonic() - frame.t + REACT if track.v != (0.0, 0.0) else 0.0
        return self.window(x + track.v[0] * ahead, y + track.v[1] * ahead)

    def took(self, seen):
        self.sight.took(seen)

    def piece(self, seen):
        x, y = max(0, int(seen.x)), max(0, int(seen.y))
        return self.frame.pixels[y:int(seen.y + seen.h) + 1, x:int(seen.x + seen.w) + 1].copy()

    def example(self, seen) -> dict:
        """It and a little around it, as a reference keeps its pictures."""
        from jarvis.demo import refs, sight
        sharp = self.frame.sharp
        dots = 1 if sharp is None else sight.SHARP
        picture = refs.Picture(self.frame.pixels if sharp is None else sharp, None, dots)
        return refs.cropped(picture, [int(round(v * dots)) for v in (seen.x, seen.y, seen.w, seen.h)], None, "is", "seen")

    def behind(self, seen):
        """What was in its place in the picture before, when that was something else and what lies around it was the same."""
        import cv2
        if self.before is None or self.before.pixels.shape != self.frame.pixels.shape or self._around(self.before.pixels, self.frame.pixels, seen) > 0.35:
            return None
        x, y = max(0, int(seen.x)), max(0, int(seen.y))
        was = self.before.pixels[y:int(seen.y + seen.h) + 1, x:int(seen.x + seen.w) + 1].copy()
        return was if float(cv2.absdiff(was, self.piece(seen)).mean()) > 6 else None

    @staticmethod
    def _around(one, other, seen) -> float:
        """How much of what lies around that place differs between two pictures, 0 to 1."""
        import cv2
        out = int(max(10, 0.3 * max(seen.w, seen.h)))
        x0, y0, x1, y1 = max(0, int(seen.x) - out), max(0, int(seen.y) - out), int(seen.x + seen.w) + out, int(seen.y + seen.h) + out
        apart = cv2.absdiff(one[y0:y1, x0:x1], other[y0:y1, x0:x1]).max(axis=2) > 8
        apart[max(0, int(seen.y) - y0 - 3):int(seen.y + seen.h) - y0 + 4, max(0, int(seen.x) - x0 - 3):int(seen.x + seen.w) - x0 + 4] = False
        around = apart.size - (int(seen.w) + 7) * (int(seen.h) + 7)
        return float(apart.sum()) / around if around > 0 else 0.0

    def bare(self, track) -> bool | None:
        """The place shows again what was there before it came. None: can't be told."""
        import cv2
        now = self.piece(track.seen)
        return None if track.behind is None or track.behind.shape != now.shape else float(cv2.absdiff(now, track.behind).mean()) < 4

    def changed(self, track) -> bool:
        """What was pressed looks different now, where it is."""
        import cv2
        now = self.piece(track.seen)
        return track.look is not None and (now.shape != track.look.shape or float(cv2.absdiff(now, track.look).mean()) > 6)

    def covered(self, seen) -> bool:
        """It went because something larger came over it: what lay around it changed in that moment too, and hadn't before. When nearly all of the
        window changed it is another scene, and nothing says that the thing is still behind it."""
        if self.before is None or self.before.pixels.shape != self.frame.pixels.shape or self._around(self.frame.pixels, self.before.pixels, seen) <= 0.35:
            return False
        import cv2
        return float((cv2.absdiff(self.frame.pixels[::4, ::4], self.before.pixels[::4, ::4]).max(axis=2) > 8).mean()) < 0.8


class Name:
    """What the app itself says of the thing. The same questions answered as by Seen."""
    sure, size, look = True, 1.0, 0

    def __init__(self, spot, w, h):
        self.spot, self.w, self.h = spot, w, h
        self.x, self.y = spot[0] - w / 2, spot[1] - h / 2

    @property
    def middle(self):
        return self.spot


class Names:
    """The thing by its name in the app: no picture is taken."""
    over, seldom = "", False

    def __init__(self, e, place, wake):
        self.e, self.place, self.wake = e, place, wake
        self.ears, self.stirred, self.at, self.seen, self.stood = None, True, 0.0, False, 0.0
        place.passive = True    # nothing is scrolled to it

    def open(self, window):
        self.close()
        if stirs := getattr(self.place.mac, "stirs", None):
            self.ears = stirs(window["pid"], self._stir)
        self.stirred = True

    def _stir(self):
        self.stirred = True
        self.wake()

    def close(self):
        if self.ears:
            self.ears()
        self.ears = None

    def fits(self, window):
        pass

    def window(self, x, y):
        return x, y

    def new(self):
        now = time.monotonic()
        if now - self.at < NAMES_EVERY[0] or not self.stirred and now - self.at < NAMES_EVERY[bool(self.ears)] * (0.4 if self.seen else 1):
            return None
        self.at, self.stirred = now, False
        spot = self._spot()
        self.seen = spot is not None
        return [Name(spot, self.e["a"]["w"], self.e["a"]["h"])] if spot else [], now

    def _spot(self):
        try:
            x, y = self.place.ready(self.e)
        except Wait:
            return None
        box = self.place.at[self.e["w"]]["box"]
        return x - box[0], y - box[1]

    def alive(self):
        return self.at

    def rest(self, now, waiting):
        return self.at + (NAMES_EVERY[0] if self.stirred or waiting else NAMES_EVERY[1] * (0.4 if self.seen else 1))

    def again(self, track, now):
        return self._spot()

    def soon(self): pass
    def took(self, seen): pass
    def piece(self, seen): return None
    def behind(self, seen): return None
    def bare(self, track): return None
    def changed(self, track): return False
    def covered(self, seen): return False


class Lookout:
    ended = "stopped"
    worst = moved = 0.0

    def __init__(self, job: dict, hand, place, waiter, tell, clock=time.monotonic, source=None):
        self.demo, self.hand, self.place, self.waiter, self.tell, self.now = job["demo"], hand, place, waiter, tell, clock
        self.e = next(e for e in self.demo["events"] if e["k"] == "down")
        self.up = next((e for e in self.demo["events"] if e["k"] == "up" and e.get("b") == self.e["b"]), self.e)
        self.does = job.get("each") or "click"     # click, tell (say so when it comes), count, show (only point it out)
        self.times, self.seconds, self.until = job.get("times"), job.get("seconds"), job.get("until")
        self.wait_first = bool(job.get("paused"))
        self.pool = getattr(getattr(place, "mac", None), "pool", nullcontext)
        self.orders: deque = deque()
        self.ask = 0.0      # when one more picture is to be taken; 0: none
        place.halted = lambda: hand.closed
        known = self.e.get("a") or {}
        self.eyes = Names(self.e, place, waiter.wake) if known.get("label") or known.get("id") else Pictures(self.e, place, waiter.wake, source)
        self.tracks: list[Track] = []
        self.found = self.tried = self.verified = self.missed = self.unsure = 0
        self.why = ""                       # why the last one that wasn't pressed wasn't
        self.lates: deque = deque(maxlen=5000)   # from its coming into sight to the press
        self.state, self.last, self.paused_for, self.done = "ARMED", False, 0.0, 0
        self.healthy = self.asked = self.nudged = 0.0
        self.agreed, self.warned, self.now_at = 0, False, 0
        self.start = self.now()
        self.pointed: list = []             # the frames that are on the screen now

    # -- orders --
    def order(self, o: dict):
        self.orders.append(o)
        self.waiter.wake()

    def _obey(self):
        while self.orders:
            o = self.orders.popleft()
            do = o["do"]
            if do == "stop":
                raise End(o.get("why") or "stopped")
            if do == "more":
                self.seconds, self.times = (self.seconds or self.played()) + o["seconds"], None
            elif do == "more_times":
                self.times, self.seconds = max(self.times or 0, self.counted) + o["times"], None
            elif do == "left":
                self.times = self.counted + o["times"] if o.get("times") else None
                self.seconds = self.played() + o["seconds"] if o.get("seconds") else None
            elif do == "total":
                self.times, self.seconds = o.get("times"), o.get("seconds")
            elif do == "until":
                self.until, self.times, self.seconds, self.agreed = o.get("until"), None, None, 0
            elif do == "last":
                self.last = True
                self.times = self.counted + 1
            elif do == "each":
                self.does = o["x"]
            elif do == "status":
                self.tell({"status": self.status()})
            elif do == "piece":     # "yes, that's the one", "not this one": what is pointed out, as pictures of it
                self.tell({"piece": [{"example": self.eyes.example(t.seen), "box": self._on_screen(t.seen), "sure": bool(t.seen.sure)} for t in self.tracks if not t.missing]})
            elif do == "skip":      # "not this one", "wait for the next": those in sight now are let be
                for t in self.tracks:
                    t.pressed = t.pressed or self.now()
                    t.verified = True
            elif do == "pause":
                self._pause(o.get("why") or "", bool(o.get("trouble")))

    @property
    def counted(self) -> int:
        """What "twenty times" counts: presses that something came of. Of a thing that never shows any sign of it, the presses."""
        return (self.found if self.does != "click" else self.verified if self.verified or self.tried < 3 else self.tried)

    def played(self) -> float:
        return self.now() - self.start - self.paused_for

    def status(self, _i=0) -> dict:
        left = max(0.0, self.seconds - self.played()) if self.seconds else None
        return {"watching": self.does, "state": self.state, "found": self.found, "tried": self.tried, "verified": self.verified, "missed": self.missed, "unsure": self.unsure, "why": self.why,
                "rounds": self.counted, "step": 0, "steps": 1, "played": round(max(0.0, self.played()), 1), "paused": round(self.paused_for, 1), "left": round(left, 1) if left is not None else None,
                "rounds_left": max(0, self.times - self.counted) if self.times else None, "speed": 1.0, "waiting": "", "until": self.until, "last": self.last, "sent": self.hand.held.sent,
                "checked": [0, 0], "stuck": None}

    def goes_on(self):
        return None

    def _pause(self, why: str, trouble: bool):
        self.hand.let_go()
        was, self.state, at = self.state, "PAUSED", self.now()
        self.eyes.close()
        self.tell({"paused": why, "trouble": trouble, "step": 0})
        on = False
        while not on:
            if not self.orders and not self.waiter.until(time.monotonic() + 1) and self.now() - at >= PAUSED_MOST:
                raise End("I'd been paused for fifteen minutes")
            self.hand.held.write()
            while self.orders and not on:
                o = self.orders.popleft()
                if o["do"] == "status":
                    gone = self.now() - at
                    self.paused_for += gone
                    self.tell({"status": self.status()})
                    self.paused_for -= gone
                elif o["do"] in ("resume", "retry", "skip"):
                    on = True
                elif o["do"] != "pause":
                    self.orders.appendleft(o)
                    self._obey()
        self.paused_for += self.now() - at
        self.place.at.clear()
        self.state = was
        for t in self.tracks:   # what hadn't been pressed is looked at anew; what had been is still that one if it is still there
            t.missing = 0.0
        self.tracks = [t for t in self.tracks if t.pressed]
        self._open()
        self.tell({"resumed": True})

    # -- the window --
    def _open(self):
        """That window in front, and eyes on it."""
        end, asked = self.now() + 3, False
        while True:
            self._obey()
            try:
                window = self.place.window(self.e["w"])
                if self.place.mac.front() == window["pid"]:
                    break
                if not asked:
                    self.place.mac.bring(window["pid"], window["id"])
                    asked = True
                why = f"I couldn't bring {window['app']} to the front."
            except (Wait, Trouble) as t:
                why = str(t)
            if self.now() > end:
                return self._pause(why, True)
            self.waiter.until(time.monotonic() + 0.05)
        from jarvis.demo.frames import Unseen
        try:
            self.eyes.open(window)
        except Unseen as e:
            raise End(f"I can't see that window: {e}") from e
        self.opened = self.now()

    def _mind(self) -> bool:
        """Is everything still as it must be? False: it was paused over it."""
        self.healthy = self.now()
        self.hand.held.write()
        try:
            self.place.health()
            self.place.mac.fresh()
            self.place.guard(self.e)
            self.eyes.fits(self.place.at[self.e["w"]])
        except (Trouble, Wait) as t:
            self._pause(str(t), True)
            return False
        if self.eyes.over:
            self._open()
        return True

    # -- running --
    def run(self) -> str:
        why = ""
        try:
            try:
                self.place.health()
            except Trouble as t:
                raise End(str(t)) from t
            if self.wait_first:
                self._pause("", False)
            else:
                self._open()
            self.start, self.paused_for = self.now(), 0.0
            self.state = "SEARCHING"
            self.tell({"playing": True})
            while True:
                with self.pool():
                    self._turn()
        except End as e:
            why = str(e)
        except (Closed, Halted):
            why = self.ended
        except (Trouble, Wait) as t:
            why = str(t)
        finally:
            self.hand.close()
            self.eyes.close()
            self.done = self.counted
            self.state = "STOPPED"
        return why

    def _turn(self):
        self._obey()
        if self.hand.closed:
            raise Closed
        now = self.now()
        if self.times and self.counted >= self.times:
            raise End("last" if self.last else "times")
        if self.seconds and self.played() >= self.seconds:
            raise End("time")
        if now - self.healthy >= HEALTH and not self._mind():
            return
        if self.until and now - self.asked >= HEALTH:
            self.asked = now
            self.agreed = self.agreed + 1 if self.place.met(self.until) else 0
            if self.agreed >= 2:
                raise End("until")
        if self.ask and now >= self.ask or self.eyes.seldom and self.eyes.quiet() >= QUIET and now - self.nudged >= QUIET:
            self.ask, self.nudged = 0.0, now
            self.eyes.soon()
        if (got := self.eyes.new()) is not None:
            self._see(*got)
            if self.does == "show":
                self._point()
                self.ask = self.now() + SHOWN
        now = self.now()
        self._age(now)
        ready = [t for t in self.tracks if not t.pressed and not t.missing and t.sure_since is not None and self._agrees(t)]
        if ready:
            self._act(min(ready, key=lambda t: t.first))
            return
        waiting = any(not t.pressed and not t.missing and t.sure_since is not None for t in self.tracks)
        self.state = "CANDIDATE_FOUND" if waiting else "WAITING_FOR_DISAPPEARANCE" if any(t.pressed for t in self.tracks) else "SEARCHING"
        rest = self.eyes.rest(now, waiting)
        for t in self.tracks:
            if t.missing:
                rest = min(rest, max(now + (HEALTH if self.eyes.seldom else 0.02), t.missing + (COVERED if t.covered else GONE)))
            elif t.pressed and not t.verified:
                rest = min(rest, t.pressed + CAME)
            elif not t.pressed and t.sure_since is None and not t.doubted:
                rest = min(rest, t.first + DOUBTED)
        if self.seconds:
            rest = min(rest, self.start + self.paused_for + self.seconds)
        rest = min(rest, self.healthy + HEALTH, self.ask or rest)
        if self.eyes.seldom:
            rest = min(rest, max(now + QUIET - self.eyes.quiet(), self.nudged + QUIET))
        if not self.orders:
            self.waiter.until(time.monotonic() + max(0.002, rest - self.now()))

    def _on_screen(self, seen) -> list:
        (x, y), (r, b) = self.eyes.window(seen.x, seen.y), self.eyes.window(seen.x + seen.w, seen.y + seen.h)
        left, top = self.place.at[self.e["w"]]["box"][:2]
        return [round(v, 1) for v in (left + x, top + y, r - x, b - y)]

    def _point(self):
        there = [[*self._on_screen(t.seen), bool(t.seen.sure)] for t in self.tracks if not t.missing]
        if there != self.pointed:
            self.pointed = there
            self.tell({"there": there})

    def _agrees(self, t: Track) -> bool:
        """Seen twice, or once and the window hasn't changed since."""
        if self.eyes.seldom:    # the next regular picture is too far off: one is asked for, so that what is pressed was there a moment ago
            known = max(t.last, self.eyes.alive())   # a window that hasn't changed since is as good as another look
            if (t.looks >= 2 or known - t.last >= AGREE) and self.now() - known <= FRESH:
                return True
            if known >= t.asked and t.asks < ASKS:    # not asked yet, or the answer came too soon or was old by the time it was looked at
                t.asked, t.asks = self.now(), t.asks + 1
                self.ask = self.now()
            return False
        return t.looks >= 2 and t.last - t.sure_since >= AGREE * 0.8 or self.eyes.alive() - t.sure_since >= AGREE

    def _see(self, seen: list, t: float):
        """The new picture's things, each put to the one it was before."""
        free = list(self.tracks)
        pairs = []
        for k in free:   # the window hadn't changed for a while after it was last seen: it stood still that long
            if not k.missing and self.eyes.stood > k.last:
                if self.eyes.stood - k.last >= STOOD:
                    k.pace, k.v = k.pace or 0.0, (0.0, 0.0)
                k.last = self.eyes.stood
        for s in seen:
            for k in free:
                x, y = k.where(t)
                far = max(abs(s.middle[0] - x), abs(s.middle[1] - y))
                dt = max(0.0, t - k.last)
                if k.missing and not k.covered and t - k.missing >= GONE:
                    continue    # that one had gone: this is another
                goes = 260.0 if k.pace is None else min(260.0, 1.5 * k.pace + 20)
                if far <= 0.5 * max(s.w, s.h) + (min(200.0, goes * dt) if k.covered else 0 if k.missing else min(130.0, goes * dt)):
                    pairs.append((far, id(k), k, s))
        put = {}
        for far, _, k, s in sorted(pairs, key=lambda p: p[:2]):
            if k in free and id(s) not in put:
                free.remove(k)
                put[id(s)] = k
        for s in seen:
            k = put.get(id(s))
            if k is None:
                self.tracks.append(new := Track(s, t))
                new.behind = self.eyes.behind(s)
                continue
            dt = t - k.last
            if dt > 0:
                (x0, y0), (x1, y1) = k.seen.middle, s.middle
                step = (x1 - x0, y1 - y0)
                k.v = (step[0] / dt, step[1] / dt) if max(map(abs, step)) > 1.5 and dt < 0.4 else (0.0, 0.0)
                k.pace = max(k.pace or 0.0, max(map(abs, step)) / dt)
            k.seen, k.last, k.missing, k.covered = s, t, 0.0, False
            if s.sure:
                k.looks += 1
                k.sure_since = k.sure_since if k.sure_since is not None else t
            else:
                k.sure_since, k.looks = None, 0
        for k in free:
            if not k.missing:
                k.missing = t
                if k.pressed and self.eyes.seldom:
                    self.ask = t + AGAIN
            if k.pressed:   # pressed, and something else is in its place now: it may only look pressed, or have something over it
                bare = self.eyes.bare(k)
                k.covered = bare is False and (k.covered or t - k.missing < GONE) or bare is None and (k.covered or k.missing == t and self.eyes.covered(k.seen))

    def _age(self, now):
        known = self.eyes.alive()   # up to when the window is known to look as it was last seen
        for t in list(self.tracks):
            if t.sure_since is not None and not t.told:
                t.told = True
                self.found += 1
                self.tell({"seen": self.found, "at": [round(v, 1) for v in self.eyes.window(*t.seen.middle)], "t": time.monotonic()})
            if t.pressed and not t.verified and (t.missing or self.eyes.changed(t)) and now - t.pressed <= CAME + GONE:
                t.verified = True
                self.verified += 1
                self.hand.held.rounds = self.counted
            if not t.pressed and t.sure_since is None and not t.doubted and not t.told and not t.missing and now - t.first >= DOUBTED:
                t.doubted, t.why = True, "doubt"
                self.unsure += 1
                self.why = WHYS["doubt"]
                self.tell({"unsure": self.unsure, "at": [round(v, 1) for v in self.eyes.window(*t.seen.middle)], "t": time.monotonic()})
            if t.missing and (known or now) - t.missing >= (COVERED if t.covered else GONE):
                self.tracks.remove(t)
                if t.told and not t.pressed and self.does == "click":
                    self.missed += 1
                    self.why = WHYS[t.why or "gone"]
        if self.does != "click":
            for t in self.tracks:
                if t.told and not t.pressed:
                    t.pressed, t.verified = now, True

    def _act(self, t: Track):
        self.state = "VALIDATING"
        try:
            self.place.mac.fresh()
            self.place.guard(self.e)
        except (Trouble, Wait) as w:
            return self._pause(str(w), True)
        window = self.place.at[self.e["w"]]
        self.eyes.fits(window)
        spot = self.eyes.again(t, self.now())
        if spot is None:
            t.sure_since, t.looks, t.why = None, 0, "late"   # looked at anew
            if (got := self.eyes.new()) is not None:
                self._see(*got)
            else:
                self.waiter.until(time.monotonic() + 0.02)
            return
        size = self.eyes.size if hasattr(self.eyes, "size") else window["box"][2:]
        if not (0 <= spot[0] < size[0] and 0 <= spot[1] < size[1]):
            t.sure_since, t.looks, t.why = None, 0, "way"
            return
        x, y = window["box"][0] + spot[0], window["box"][1] + spot[1]
        try:
            self.place._harmless(window, self.e.get("a"), x, y)
            self.place._clear(self.e, window, x, y)
        except Trouble as w:
            return self._pause(str(w), True)
        except Wait:
            t.sure_since, t.looks, t.why, self.why = None, 0, "way", WHYS["way"]
            self.waiter.until(time.monotonic() + 0.05)
            return
        if self.hand.closed or self.orders and self.orders[0]["do"] in ("stop", "pause"):
            return
        t.look = self.eyes.piece(t.seen)
        self.hand.do({"k": "move", "mx": 0, "my": 0}, x, y)
        self._nap(REACT)
        press = {k: v for k, v in self.e.items() if k in ("k", "b", "n")}
        self.hand.do(press, x, y)
        self.state, t.pressed = "ACTION_DISPATCHED", self.now()
        if self.eyes.seldom:
            self.ask = t.pressed + AFTER
        self.tried += 1
        self.lates.append(t.pressed - t.first)
        self.eyes.took(t.seen)
        self.tell({"pressed": self.tried, "at": [round(spot[0], 1), round(spot[1], 1)], "t": time.monotonic()})
        self._nap(HOLD)
        self.hand.do({**press, "k": "up"}, x, y)

    def _nap(self, seconds):
        """A moment in which only a stop counts: that closes the hand by itself."""
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if self.hand.closed:
                raise Closed
            if self.waiter.until(end) and left > 0.002:   # a picture came: it is looked at afterwards
                time.sleep(min(0.002, left))
        self.waiter.wake()
