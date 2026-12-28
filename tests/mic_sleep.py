"""The microphone across sleep, dark wakes and pauses (jarvis/audio/mic.py), on a pretend microphone and a pretend clock that stands still while the
Mac sleeps, as time.monotonic() does. Nothing is recorded, no device is opened; a few seconds.

    .venv/bin/python tests/mic_sleep.py [-v]
"""
import io
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import power as mac  # noqa: E402
from jarvis.audio import mic as mic_module  # noqa: E402
from jarvis.audio.mic import BLOCK, Mic  # noqa: E402

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:300]}]"), file=sys.__stdout__)


class Over(Exception):
    pass


class World:
    """The Mac: a clock, a microphone's hardware, sleep. plan: [(after this many seconds awake, what happens)]. All in one thread; while read()
    waits, the time goes on. hardware: "sound", "zeros", "none"; an opened stream gives audio only if it was opened while `opens_well`."""

    def __init__(self, plan=(), end=300.0, device=None):
        self.t, self.wall, self.hardware, self.end = 1000.0, 5000.0, "sound", end + 1000
        self.plan = sorted(((1000 + at, n, act) for n, (at, act) in enumerate(plan)), reverse=True)
        self.opened, self.fresh, self.streams, self.heard_at, self.opens_well, self.waited = [], 0, [], [], True, []
        self.said, self.looked, self.missing = io.StringIO(), 0, False
        mac._handlers.clear(); mac._slept = None
        mac.time = mic_module.time = SimpleNamespace(monotonic=lambda: self.t, time=lambda: self.wall, sleep=self.advance)
        mac.attended = lambda: self.hardware == "sound" and not self.dark
        self.dark = False
        mic_module.sd = self
        self.mic = Mic({"audio": {"allow_sleep": False, "input_device": device}})
        self.mic._ready = self
        self.told, self.need = False, None

    # ---- in place of sounddevice
    PortAudioError = type("PortAudioError", (Exception,), {})

    def query_devices(self, device, kind):
        if self.missing:
            raise ValueError(f"No input device matching {device!r}") if device else self.PortAudioError("Error querying device -1")
        return {"default_samplerate": 48000.0, "default_low_input_latency": 2057 / 48000}

    def _terminate(self): self.fresh += 1
    def _initialize(self): pass

    def InputStream(self, callback, **k):  # noqa: N802
        self.opened.append(round(self.t - 1000, 1))
        s = SimpleNamespace(callback=callback, live=self.opens_well, start=lambda: None)
        s.stop = s.abort = s.close = lambda: s in self.streams and self.streams.remove(s)
        self.streams.append(s)
        return s

    # ---- in place of the condition read() waits on
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def notify_all(self): self.told = True

    def wait(self, timeout=None):
        self.waited.append(timeout)
        until, self.told = self.t + (timeout if timeout is not None else 1e9), False
        while self.t < until and not self.told:
            self.advance(.03)
        return self.told

    def advance(self, seconds):
        until = self.t + seconds
        while self.t < until - 1e-9:
            self.t, self.wall = self.t + .03, self.wall + .03
            while self.plan and self.plan[-1][0] <= self.t:
                self.plan.pop()[2](self)
            for s in list(self.streams):
                if s.live and self.hardware != "none":
                    s.callback(np.full((BLOCK, 1), int(self.hardware == "sound"), np.int16), BLOCK, None, None)
            if self.t > self.end:
                raise Over

    def run(self):
        """Listens as the wake word does, noting when it got audio with sound in it."""
        with redirect_stdout(self.said):
            try:
                self.mic.start()
                mac.on("woke", lambda: self.mic.paused.is_set() or self.mic.revive())  # as main.py does, there in a thread
                while True:
                    if self.mic.read(1280).any():
                        self.heard_at.append(self.t - 1000)
            except Over:
                pass
        return self

    def deaf(self, a, b):
        """The longest stretch without sound between a and b."""
        at = [a, *(h for h in self.heard_at if a <= h <= b), b]
        return max(y - x for x, y in zip(at, at[1:]))


# ---- what happens to it
def lid_closes(w): w.hardware = "none"; mac.happened("sleeping")
def dark_wake(minutes=10):
    def go(w): w.wall += 60 * minutes; w.dark = True  # the clock stood still; nobody tells a program about this one
    return go
def dies(w): [setattr(s, "live", False) for s in w.streams]
def wakes(w): w.wall += 420; w.dark, w.hardware = False, "sound"; mac.happened("woke")
def wakes_dead(w): dies(w); wakes(w)


# The evening of 26 December: asleep 21:54:57, dark wake 22:04:57 for 16 s with two openings in it, awake 22:12:23.
w = World([(100, lid_closes), (105, dark_wake()), (121, wakes)], end=160).run()
check("a dark wake of 16 s opens nothing", w.opened == [0.0], w.opened)
check("awake again, it hears within 2 s", w.deaf(121, 160) < 2, w.deaf(121, 160))
w = World([(100, lid_closes), (105, dark_wake()), (121, wakes_dead)], end=160).run()
check("a stream that sleep killed is opened again once, at the wake", len(w.opened) == 2 and 121 <= w.opened[1] <= 123, w.opened)
check("and heard within 3 s", w.deaf(121, 160) < 3, w.deaf(121, 160))
night = [(100, lid_closes)] + [(105 + 16 * i, dark_wake(30)) for i in range(16)] + [(105 + 16 * 16, wakes_dead)]
w = World(night, end=420).run()
check("a night of 16 dark wakes opens nothing before the morning", len(w.opened) == 2 and w.opened[1] >= 361, w.opened)
check("and the patience used up in the night is not carried into the day", w.deaf(361, 420) < 3, w.deaf(361, 420))

# the first opening after a wake gives nothing (coreaudiod still busy): the next one mustn't wait a minute
def slow_audio(w): w.opens_well = False; wakes_dead(w)
def audio_back(w): w.opens_well = True
w = World([(100, lid_closes), *((105 + 16 * i, dark_wake()) for i in range(8)), (240, slow_audio), (244, audio_back)], end=330).run()
check("a first opening that gives nothing is followed by another within 12 s", w.deaf(240, 330) < 12, (w.deaf(240, 330), w.opened))

# nobody says "woke" (the orb died in the night): the Mac being awake at a stretch, or someone at it, is enough
def silent_wake(w): w.wall += 420; w.dark, w.hardware = False, "sound"; dies(w)
w = World([(100, lid_closes), (105, dark_wake()), (121, silent_wake)], end=400).run()
check("a wake nobody tells of, someone at the Mac: heard within 12 s", w.deaf(121, 400) < 12, w.deaf(121, 400))
def silent_dark(w): silent_wake(w); w.dark = True
w = World([(100, lid_closes), (105, dark_wake()), (121, silent_dark)], end=600).run()
check("and with nobody at it: within 3 minutes, not never", w.deaf(121, 600) < 180, w.deaf(121, 600))
w = World([(100, dies)], end=200).run()
check("a stream that dies in the middle of the day is back within 6 s", w.deaf(95, 200) < 6 and len(w.opened) == 2, (w.deaf(95, 200), w.opened))

# ---- paused, and opened again dead
def pause(w): w.mic.pause()
def resume_dead(w): w.opens_well = False; w.mic.resume(); w.opens_well = True
w = World([(50, pause), (150, resume_dead)], end=260).run()
check("a pause opens nothing", not [o for o in w.opened if 0 < o < 149], w.opened)
check("resumed on a stream that gives nothing: opened again, not deaf for ever", w.deaf(150, 260) < 8, (w.deaf(150, 260), w.opened))

# ---- blocks that arrive, with nothing in them
def zeros(w): w.hardware = "zeros"
def cured(w): w.__dict__.update(hardware="sound")
class Mute(World):
    """Gives exact zeros until the stream is opened anew."""
    def InputStream(self, callback, **k):  # noqa: N802
        self.hardware = "sound"
        return super().InputStream(callback, **k)
w = Mute([(100, zeros)], end=200).run()
check("exact zeros, which no live microphone gives: opened again within 20 s", w.deaf(100, 200) < 20 and len(w.opened) == 2, (w.deaf(100, 200), w.opened))
w = World([(100, zeros)], end=4000).run()
check("a microphone that is muted by hand: two tries, said once, then left alone", len(w.opened) == 3 and w.said.getvalue().count("still only silence") == 1, (w.opened, w.said.getvalue()))
w = World([(100, zeros), (400, cured), (500, zeros), (700, cured)], end=900).run()
check("heard at once when the mute is lifted, and muted again it isn't tried again", w.deaf(400, 500) < 1 and w.deaf(700, 900) < 1 and len(w.opened) == 3, w.opened)
w = World([(100, zeros), (400, cured), (500, lid_closes), (520, wakes), (560, zeros)], end=700).run()
check("after a wake it is", len(w.opened) == 5, w.opened)
w = World([x for i in range(60) for x in ((100 + 25 * i, zeros), (120 + 25 * i, cured))], end=1700).run()
check("a microphone that hands over zeros whenever the room is quiet: two tries in all, not two each time", len(w.opened) == 3, w.opened)
w = Mute([(100, lid_closes), (105, dark_wake()), (121, lambda w: (wakes(w), zeros(w)))], end=200)
w.run(); check("silence after a wake counts as no audio", w.deaf(121, 200) < 20, w.deaf(121, 200))

# ---- the microphone named in the settings is unplugged for a while
def unplugged(w): dies(w); w.missing = True
def plugged(w): w.missing = False
w = World([(100, unplugged), (200, plugged)], end=330, device="Desk Mic").run()
check("a named microphone that is gone: it keeps trying, and hears when it is back", w.deaf(200, 330) < 65 and w.heard_at[-1] > 320, (w.deaf(200, 330), w.opened, w.said.getvalue()[-200:]))
check("and says why", "still no microphone" in w.said.getvalue(), w.said.getvalue()[-200:])
w = World([(100, unplugged), (200, plugged)], end=330).run()
check("the same without a name", w.deaf(200, 330) < 65 and w.heard_at[-1] > 320, w.deaf(200, 330))

# ---- a wake's revive() and read()'s own check at the same moment, in real threads
mac._handlers.clear()
mac._slept, mac.time = None, time
opened, mic_module.time = [], time
def stream(callback, **k):
    opened.append(callback); alive = len(opened) > 1; over = threading.Event()
    def run():
        while not over.wait(.01): alive and callback(np.ones((BLOCK, 1), np.int16), BLOCK, None, None)
    return SimpleNamespace(start=threading.Thread(target=run, daemon=True).start, stop=over.set, abort=over.set, close=over.set)
fresh = []
mic_module.sd = SimpleNamespace(PortAudioError=World.PortAudioError, InputStream=stream, query_devices=lambda *a: {"default_samplerate": 48000.0, "default_low_input_latency": .04},
                                _terminate=lambda: fresh.append(1), _initialize=lambda: None)
real_dead, mic_module.DEAD_SECONDS = mic_module.DEAD_SECONDS, .4
with redirect_stdout(io.StringIO()):
    mic = Mic({"audio": {}}); mic.start(); mic._arrived = mic._opened + .001
    waking = threading.Thread(target=mic.revive, args=(.6,)); waking.start()
    got = mic.read(1280); waking.join(); time.sleep(.2); mic.stop()
check("both notice the dead stream: it is opened again once, not twice", len(got) == 1280 and len(opened) == 2, len(opened))
mic_module.DEAD_SECONDS = real_dead

print(f"{good} of {good + bad} hold\n" + ("ALL PASSED" if not bad else f"{bad} FAILED"))
sys.exit(bool(bad))
