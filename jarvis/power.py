"""What the Mac is doing, told instead of asked for: asleep or awake, locked, another app in front, on the charger, online.

Jarvis's loops used to wake the processor every one to five seconds each to look at such things. macOS tells whoever has an event loop,
and in Jarvis that is the orb's process (jarvis/ui/mac_watch.py), which passes it on here. So a loop now waits on a Signal, and is woken
by the thing it waits for. What macOS says only ends a wait: the loop then looks for itself, so a message that comes twice, late or never
does no harm. Without the orb's process one loop here looks every POLL_SECONDS and says the same things (_poll).

Events: sleeping, woke, display_off, display_on, locked, unlocked, look (something was typed, clicked or brought forward: worth a look at
the front window and the clipboard; pid: the app coming forward, or 0), battery, network (up: True or False).
"""

import ctypes
import threading
import time
import weakref

POLL_SECONDS = 2       # without the orb's process
READY_SECONDS = 30     # it has this long to say it is watching
DARK_SECONDS = 120.0   # awake at a stretch for this long after "sleeping": the Mac is back and the "woke" got lost. Dark wakes take 15 to 60 s
BACK = ("woke", "display_on", "unlocked")  # someone is back, or a clock stood still: every wait ends and every loop looks again

_handlers: dict[str, list] = {}
_signals: "weakref.WeakSet[Signal]" = weakref.WeakSet()
_watching = threading.Event()   # the orb's process tells us
_keys = False                   # and sees keys being pressed (it needs Accessibility for that)
_online: bool | None = None     # None: not known
_slept: tuple[float, float] | None = None  # told "sleeping" and not yet "woke": (clock, wall clock less clock)
_poller: threading.Thread | None = None
_lock = threading.Lock()


class Signal:
    """An Event for loops that sleep until there is work. wait() also ends when the Mac wakes up or someone comes back to it, since the
    clock behind a timeout stands still during sleep. So it may return without anything set: look, and wait again."""

    def __init__(self):
        self._cond = threading.Condition()
        self._set = False
        with _lock:
            _signals.add(self)

    def set(self):
        with self._cond:
            self._set = True
            self._cond.notify_all()

    def clear(self):
        with self._cond:
            self._set = False

    def is_set(self) -> bool:
        return self._set

    def wait(self, timeout: float | None = None) -> bool:
        with self._cond:
            if not self._set:
                self._cond.wait(timeout)
            return self._set

    def nudge(self):
        with self._cond:
            self._cond.notify_all()


def on(event: str, handler):
    """Run handler(**about) when it happens, on the thread that reads the orb's messages: it must be quick."""
    _handlers.setdefault(event, []).append(handler)


def happened(event: str, **about):
    global _online, _slept
    if event == "network":
        _online = about["up"]
    elif event == "sleeping":
        _slept = (now := time.monotonic()), time.time() - now
    elif event == "woke":
        _slept = None
    if event in ("sleeping", "woke", "network"):
        print(f"[power] {event}" + (f": {'up' if about['up'] else 'down'}" if event == "network" else ""))
    for handler in _handlers.get(event, ()):
        try:
            handler(**about)
        except Exception as e:  # one listener's trouble mustn't keep the news from the others
            print(f"[power] {event} failed somewhere: {type(e).__name__}: {e}")
    if event in BACK:
        with _lock:
            waiting = list(_signals)
        for signal in waiting:
            signal.nudge()


def online() -> bool | None:
    """Whether there is a network at all; None when nobody said."""
    return _online


def sees_input() -> bool:
    """"look" comes by itself after a key or a click. Otherwise whoever needs it has to look every few seconds."""
    return _keys or _poller is not None


def attended() -> bool:
    """The display is on and unlocked, so someone may be there. Read afresh: a message that got lost must not leave Jarvis thinking it is alone."""
    import Quartz
    session = Quartz.CGSessionCopyCurrentDictionary() or {}
    return not (Quartz.CGDisplayIsAsleep(Quartz.CGMainDisplayID()) or session.get("CGSSessionScreenIsLocked"))


def asleep() -> bool:
    """In a dark wake: macOS is up for some seconds for its own upkeep, display off. Programs run on and aren't told, but the microphone
    gives nothing and nobody hears or sees a thing. Only known when the orb's process told of the sleep."""
    global _slept
    if (slept := _slept) is None:
        return False
    now = time.monotonic()
    if time.time() - now - slept[1] > 1:  # the clock stood still since: asleep in between, and this is another dark wake
        slept = _slept = now, time.time() - now
    if now - slept[0] > DARK_SECONDS or attended():
        _slept = None
    return _slept is not None


def to_next(seconds: float) -> float:
    """Seconds until the next multiple of `seconds`: loops that wait for the same beat wake the processor once, together."""
    left = seconds - time.monotonic() % seconds
    return left if left > seconds / 10 else left + seconds


_pause = Signal()


def pause(seconds: float, unattended: float | None = None, signal: Signal | None = None):
    """time.sleep for a loop that has to look now and then: on a common beat, over at once when someone is back.
    unattended: the beat while nobody can be there."""
    every = seconds if unattended is None or attended() else unattended
    (signal or _pause).wait(to_next(every))


# ---- the battery --------------------------------------------------------------------------------------

def battery() -> tuple[int, bool] | None:
    """(percent, on the charger); None on a Mac without a battery. Asked of macOS directly: pmset is a process of its own each time."""
    import objc
    io = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    io.IOPSCopyPowerSourcesInfo.restype = io.IOPSCopyPowerSourcesList.restype = io.IOPSGetPowerSourceDescription.restype = ctypes.c_void_p
    io.IOPSCopyPowerSourcesList.argtypes = [ctypes.c_void_p]
    io.IOPSGetPowerSourceDescription.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    release = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease
    release.argtypes = [ctypes.c_void_p]
    with objc.autorelease_pool():
        info = io.IOPSCopyPowerSourcesInfo()
        if not info:
            return None
        sources = io.IOPSCopyPowerSourcesList(info)
        try:
            for source in objc.objc_object(c_void_p=sources) if sources else ():
                about = objc.objc_object(c_void_p=io.IOPSGetPowerSourceDescription(info, objc.pyobjc_id(source)))
                if about["Type"] == "InternalBattery":
                    return round(100 * about["Current Capacity"] / about["Max Capacity"]), about["Power Source State"] == "AC Power"
            return None
        finally:
            if sources:
                release(sources)
            release(info)


# ---- where the news comes from ------------------------------------------------------------------------

def from_orb(message: dict):
    """A line from the orb's process: {"mac": event, ...}."""
    global _keys
    about = dict(message)
    event = about.pop("mac")
    if event == "ready":
        _keys = bool(about["keys"])
        _watching.set()
        print(f"[power] told by macOS from now on{'' if _keys else '; without Accessibility the front app is looked at every few seconds'}")
    else:
        happened(event, **about)


def start(has_orb: bool):
    """Voice and text mode, once the orb's process was started (or not)."""
    if not has_orb:
        _start_polling("there is no orb")
        return

    def check():
        if not _watching.wait(READY_SECONDS):
            _start_polling(f"the orb hasn't said anything in {READY_SECONDS} s")
    threading.Thread(target=check, name="power-ready", daemon=True).start()


def orb_gone():
    global _keys, _online
    _keys, _online = False, None
    _start_polling("the orb is gone")


def _start_polling(why: str):
    global _poller
    with _lock:
        if _poller is not None:
            return
        _poller = threading.Thread(target=_poll, name="power-poll", daemon=True)
    print(f"[power] looking every {POLL_SECONDS} s myself: {why}")
    _poller.start()


def _poll():
    was, power = attended(), battery()
    clock, wall = time.monotonic(), time.time()
    while True:
        time.sleep(POLL_SECONDS)
        try:
            ran, went = time.monotonic() - clock, time.time() - wall
            clock, wall = clock + ran, wall + went
            now, level = attended(), battery()
            if went - ran > POLL_SECONDS:  # the wall clock ran on while the other stood still
                happened("woke")
            if now != was:
                happened("unlocked" if now else "locked")
            if level != power:
                happened("battery")
            was, power = now, level
            if now:
                happened("look", pid=0)
        except Exception as e:  # one bad look mustn't end it
            print(f"[power] look failed: {type(e).__name__}: {e}")
