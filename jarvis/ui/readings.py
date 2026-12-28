"""What the window's SYSTEM panel shows, asked of macOS directly (no process started for it). Read only while the panel can be seen."""

import ctypes
import os
import time

from jarvis import power

_c = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
_c.mach_host_self.restype = ctypes.c_uint32
_HOST = _c.mach_host_self()
CPU_LOAD, VM_INFO64 = 3, 4


class _Vm(ctypes.Structure):  # struct vm_statistics64
    _fields_ = [(n, ctypes.c_uint32) for n in ("free", "active", "inactive", "wired")] + [(n, ctypes.c_uint64) for n in (
        "zero_filled", "reactivations", "pageins", "pageouts", "faults", "cow", "lookups", "hits", "purges")] + [("purgeable", ctypes.c_uint32), ("speculative", ctypes.c_uint32)] + [
        (n, ctypes.c_uint64) for n in ("decompressions", "compressions", "swapins", "swapouts")] + [("compressor", ctypes.c_uint32), ("throttled", ctypes.c_uint32), (
        "external", ctypes.c_uint32), ("internal", ctypes.c_uint32), ("in_compressor", ctypes.c_uint64)]


class _Usage(ctypes.Structure):  # struct rusage_info_v2, as far as it is used
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(n, ctypes.c_uint64) for n in ("user", "system", "idle_wakeups", "interrupt_wakeups", "pageins", "wired", "resident", "footprint",
                                                                              "started", "exited", "child_user", "child_system", "child_idle", "child_interrupt", "child_pageins", "child_elapsed", "read", "written")]


class _Base(ctypes.Structure):
    _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]


_base = _Base()
_c.mach_timebase_info(ctypes.byref(_base))
_TICK = _base.numer / _base.denom / 1e9
_total = ctypes.c_uint64()
_c.sysctlbyname(b"hw.memsize", ctypes.byref(_total), ctypes.byref(ctypes.c_size_t(8)), None, 0)


def memory() -> tuple[int, int]:
    """(used, all) in bytes, counted as Jarvis's own answer about memory is (jarvis/tools/system.py), so the two never disagree."""
    vm, count = _Vm(), ctypes.c_uint32(ctypes.sizeof(_Vm) // 4)
    if _c.host_statistics64(_HOST, VM_INFO64, ctypes.byref(vm), ctypes.byref(count)) != 0:
        raise OSError("macOS gave no memory figures")
    return _total.value - (vm.external + vm.purgeable + vm.free) * os.sysconf("SC_PAGE_SIZE"), _total.value


def _ticks() -> tuple[int, int]:
    load, count = (ctypes.c_uint32 * 4)(), ctypes.c_uint32(4)
    _c.host_statistics(_HOST, CPU_LOAD, load, ctypes.byref(count))
    return sum(load), load[2]


def family(pid: int) -> list[int]:
    """The process and everything it started, and they."""
    found, look = [], [pid]
    while look:
        found.append(one := look.pop())
        kids = (ctypes.c_int32 * 256)()
        look += [k for k in kids[:max(0, _c.proc_listchildpids(one, kids, ctypes.sizeof(kids)))] if k and k not in found]
    return found


def use(pid: int) -> tuple[int, float, int] | None:
    """(memory in bytes, processor seconds so far, wake-ups so far); None when it is gone."""
    u = (ctypes.c_uint8 * 512)()
    if _c.proc_pid_rusage(pid, 2, ctypes.byref(u)) != 0:
        return None
    u = _Usage.from_buffer(u)
    return u.footprint, (u.user + u.system) * _TICK, u.idle_wakeups


class Meter:
    def __init__(self):
        self.ticks, self.at, self.spent = _ticks(), time.monotonic(), {}

    def read(self, jarvis: int, helpers=()) -> dict:
        ticks, at = _ticks(), time.monotonic()
        busy, passed = ticks[0] - self.ticks[0], at - self.at
        used, total = memory()
        battery = power.battery()
        out = {"cpu": 100 * (1 - (ticks[1] - self.ticks[1]) / busy) if busy > 0 and passed > 0.5 else None, "used": used, "total": total,
               "battery": battery[0] if battery else None, "ac": battery[1] if battery else True, "own": None, "ownCpu": None}
        if jarvis:
            now = {pid: u for pid in {*family(jarvis), *(h for h in helpers if h)} if (u := use(pid))}
            out["own"] = sum(u[0] for u in now.values())
            if self.spent and passed > 0.5:
                out["ownCpu"] = 100 * sum(max(0.0, u[1] - self.spent[pid][1]) for pid, u in now.items() if pid in self.spent) / passed
            self.spent = now
        self.ticks, self.at = ticks, at
        return out


def window_title(pid: int) -> str:
    return window_identity(pid)[1]


def window_identity(pid: int) -> tuple[int, str]:
    """The title of that app's front window; "" when macOS doesn't say."""
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer") == 0:
            return int(w.get("kCGWindowNumber") or 0), str(w.get("kCGWindowName") or "")[:120]
    return 0, ""
