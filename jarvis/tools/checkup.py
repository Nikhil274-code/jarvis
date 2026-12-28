"""Evidence for "why is my Mac ...?": one read-only look at power, load, heat, memory, disk and network, whatever the complaint.
It gives readings and says what they can't show. The reasoning over them is the model's (jarvis/objective.py)."""

import time
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from jarvis.tools.registry import run_cmd, tool


def _busy() -> str:
    """Second sample of top: the first is since each process began."""
    rows: dict[str, list[float]] = {}
    for line in run_cmd(["top", "-l", "2", "-s", "1", "-n", "25", "-o", "power", "-stats", "command,cpu,power"], timeout=12).split("COMMAND")[-1].splitlines()[1:]:
        if m := re.match(r"(.+?)\s+([\d.]+)\s+([\d.]+)\s*$", line):
            name = m[1].strip()
            if name == "top":
                continue
            name = "web pages (Safari and apps that show web pages)" if name.startswith("com.apple.WebKit") else name
            row = rows.setdefault(name, [0, 0])
            row[0] += float(m[2])
            row[1] += float(m[3])
    top = sorted(rows.items(), key=lambda r: -r[1][1])[:5]
    return "Using the most energy this second (score, and processor percent): " + ", ".join(f"{n} {p:.0f} ({c:.0f}%)" for n, (c, p) in top)


def _power() -> str:
    text = run_cmd(["ioreg", "-rn", "AppleSmartBattery"])
    value = lambda key: int(m[1]) if (m := re.search(rf'^\s*\|?\s*"{key}" = (\d+)', text, re.M)) else None
    level = re.search(r"(\d+)%;\s*([^;]+);(?:\s*(\d+:\d+))?", run_cmd(["pmset", "-g", "batt"]))
    if not level:
        return "Battery: none"
    amps, volts = value("InstantAmperage"), value("Voltage")
    amps = amps - 2 ** 64 if amps and amps > 2 ** 63 else amps
    flow = f", {'drawing' if amps < 0 else 'taking in'} {abs(amps) * volts / 1e6:.1f} watts" if amps and volts else ""
    worn = f", {value('CycleCount')} charge cycles" if value("CycleCount") is not None else ""
    return f"Battery: {level[1]}%, {level[2].strip()}{flow}{worn}" + (f", {level[3]} to go" if level[3] and level[3] != "0:00" else "")


def _memory() -> str:
    pressure = {"1": "normal", "2": "high", "4": "critical"}.get(run_cmd(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"]).strip(), "unknown")
    swap = re.search(r"used = ([\d.]+)M", run_cmd(["sysctl", "-n", "vm.swapusage"]))
    return f"Memory pressure: {pressure}" + (f", {float(swap[1]) / 1024:.1f} gigabytes moved to disk" if swap else "")


def _heat() -> str:
    limit = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", text := run_cmd(["pmset", "-g", "therm"]))
    return f"Heat: processor held to {limit[1]}% speed" if limit and limit[1] != "100" else "Heat: no slowing down recorded" if "No thermal warning" in text or limit else "Heat: not known"


def _disk() -> str:
    d = shutil.disk_usage("/")
    return f"Disk: {d.free / 1e9:.0f} of {d.total / 1e9:.0f} gigabytes free"


def _network() -> str:
    gate = re.search(r"gateway: (\S+)", run_cmd(["route", "-n", "get", "default"]))
    if not gate:
        return "Network: not connected"

    def ping(host):
        try:
            out = run_cmd(["ping", "-c", "3", "-i", "0.2", "-t", "2", host], timeout=5)
        except Exception:
            return "no answer"
        m = re.search(r"([\d.]+)% packet loss[\s\S]*?= [\d.]+/([\d.]+)/", out)
        return f"{float(m[2]):.0f} ms, {float(m[1]):.0f}% lost" if m else "no answer"
    return f"Network: router {ping(gate[1])}; internet {ping('1.1.1.1')}"


def _since() -> str:
    boot = int(re.search(r"sec = (\d+)", run_cmd(["sysctl", "-n", "kern.boottime"]))[1])
    hours = (datetime.now() - datetime.fromtimestamp(boot)).total_seconds() / 3600
    return f"On since: {hours / 24:.0f} days ago" if hours > 48 else f"On since: {hours:.0f} hours ago"


_early: list = []      # (when, Future) of a reading begun before it was asked for
FRESH_SECONDS = 4.0


# "Why is it hot?" may be about this Mac, "why is the sky blue?" can't be.
ABOUT_MAC_RE = re.compile(r"\b(?:my|mac|macbook|laptop|computer|machine|screen|fan|battery|internet|wi-?fi|it|this|that|everything)\b", re.I)


def ahead():
    """Starts the reading (it takes over a second) while the model is still working out what a "why" question is for. Only ever read."""
    if not _early or _early[0][1].done():
        pool = ThreadPoolExecutor(1)
        _early[:] = [(time.monotonic(), pool.submit(_readings))]
        pool.shutdown(wait=False)


@tool("mac_checkup", "Look for the cause of a problem with this Mac: battery draining, slow, hot, freezing, loud, Wi-Fi or internet bad, "
                     "storage full, an app misbehaving. One reading of power use per app, battery flow, memory, heat, disk and network. For "
                     "any 'why is my Mac / battery / internet ...' question; not for a plain 'battery level?'.")
def mac_checkup() -> str:
    if _early and time.monotonic() - _early[0][0] < FRESH_SECONDS:
        return _early.pop()[1].result()
    return _readings()


def _readings() -> str:
    parts = (_busy, _power, _memory, _heat, _disk, _network, _since)

    def take(part):
        try:
            return part()
        except Exception as e:
            print(f"[checkup] {part.__name__}: {type(e).__name__}: {e}")
            return f"{part.__name__.strip('_').capitalize()}: couldn't be read"
    with ThreadPoolExecutor(len(parts)) as pool:
        found = list(pool.map(take, parts))
    return (". ".join(found) + ". These are readings of this moment only: they can show what is heavy now, not what drained or slowed the Mac "
            "earlier, and nothing here was watched over time.")
