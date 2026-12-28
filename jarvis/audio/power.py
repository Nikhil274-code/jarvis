"""Whether Jarvis's open microphone keeps the Mac awake, and holding it awake while Jarvis works.

An open audio stream makes macOS hold "PreventUserIdleSystemSleep" for the program that opened it. For a microphone
that is always open this means the Mac never goes to sleep by itself, whatever the user set in System Settings.
"""

import collections
import contextlib
import ctypes
import threading

_SYSTEM = 1  # kAudioObjectSystemObject


class _Address(ctypes.Structure):
    _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]


def _code(four: str) -> int:
    return int.from_bytes(four.encode(), "big")


_SLEEPING_IS_ALLOWED = _Address(_code("slep"), _code("glob"), 0)


def _core_audio():
    return ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")


def allow_sleep(allowed: bool = True) -> bool:
    """Tells CoreAudio that this program's streams needn't keep the Mac awake (kAudioHardwarePropertySleepingIsAllowed;
    it applies to this process only). Set before the stream is opened. Returns what CoreAudio then says is in force."""
    lib = _core_audio()
    value, size = ctypes.c_uint32(allowed), ctypes.c_uint32(4)
    address = ctypes.byref(_SLEEPING_IS_ALLOWED)
    if error := lib.AudioObjectSetPropertyData(_SYSTEM, address, 0, None, size, ctypes.byref(value)):
        raise OSError(f"CoreAudio wouldn't set whether sleep is allowed (error {error})")
    if error := lib.AudioObjectGetPropertyData(_SYSTEM, address, 0, None, ctypes.byref(size), ctypes.byref(value)):
        raise OSError(f"CoreAudio wouldn't say whether sleep is allowed (error {error})")
    return bool(value.value)


_IDLE_SLEEP_DISABLED = 1 << 20  # NSActivityIdleSystemSleepDisabled: the display may still go dark
_held: collections.Counter = collections.Counter()
_activity = None
_lock = threading.Lock()


def hold(reason: str):
    """Keep the Mac from going to sleep by itself until release(reason), while Jarvis works on something. Counted: every
    hold needs its release. The lid, the Apple menu and a flat battery still put it to sleep; macOS lets go by itself
    if Jarvis ends."""
    global _activity
    from Foundation import NSProcessInfo
    with _lock:
        if not _held:
            _activity = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(_IDLE_SLEEP_DISABLED,
                                                                                    f"Jarvis: {reason}")
        _held[reason] += 1


def release(reason: str):
    global _activity
    from Foundation import NSProcessInfo
    with _lock:
        if not _held[reason]:
            del _held[reason]
            raise ValueError(f"release({reason!r}) without a hold")
        _held[reason] -= 1
        if not _held[reason]:
            del _held[reason]
        if not _held:
            NSProcessInfo.processInfo().endActivity_(_activity)
            _activity = None


@contextlib.contextmanager
def awake(reason: str):
    """hold() and release() around a piece of work; also a decorator, for work that is a whole function."""
    hold(reason)
    try:
        yield
    finally:
        release(reason)


class WorkLock:
    """A threading.Lock that holds the Mac awake while somebody has it: Jarvis's one lock for handling a request."""

    def __init__(self, reason: str):
        self._lock, self._reason = threading.Lock(), reason

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if not self._lock.acquire(blocking, timeout):
            return False
        hold(self._reason)
        return True

    def release(self):
        release(self._reason)
        self._lock.release()

    def locked(self) -> bool:
        return self._lock.locked()

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_):
        self.release()
