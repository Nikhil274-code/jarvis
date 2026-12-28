"""Measures what Jarvis costs the Mac, without sudo and without touching Jarvis: it only reads what macOS already counts.

    .venv/bin/python scripts/measure_energy.py run C --label before          # one scenario: 3 times 5 minutes
    .venv/bin/python scripts/measure_energy.py run A --seconds 120 --repeats 2
    .venv/bin/python scripts/measure_energy.py compare before:C after:C      # medians and spread, same scenario
    .venv/bin/python scripts/measure_energy.py compare after:A after:C       # what Jarvis adds to a quiet Mac

    .venv/bin/python scripts/measure_energy.py matched --label dec           # five situations by turns, on battery; resumable
    .venv/bin/python scripts/measure_energy.py matched --label dec --report  # what it has so far, with its uncertainty

Scenarios: A Jarvis closed, B listening paused, C listening and idle, D idle while music plays, H display asleep, I locked.
You set the scenario up yourself, as it asks; nothing is started, stopped, paused or changed for you.

Per process: processor time, wake-ups, energy as macOS counts it (ri_energy_nj), memory, disk. For the whole Mac: the average
power the battery controller reports each second (SystemLoad), the battery's charge, what keeps the Mac awake, other busy apps.
The per-process energy covers the processor only: the microphone, coreaudiod's share, the graphics chip, the screen and the
radio are in the whole-Mac figure alone, which also has every other app in it. So for A against C: close the other apps,
unplug, leave the brightness alone, and repeat. --powermetrics adds Apple's own tool, which asks for your password itself.
"""

import argparse
import ctypes
import json
import plistlib
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / "tmp" / "results" / "energy"
EVERY = 10          # seconds between looks at the screen, the lock and the power source
HEAVY = 5.0         # % of one core: another app this busy blurs the whole-Mac figures
SCENARIOS = {
    "A": ("Jarvis closed", "Quit Jarvis from its menu-bar icon (first `touch data/watchdog.off`, so your phone isn't alerted; remove it afterwards)."),
    "B": ("listening paused", "Choose “Pause listening” in Jarvis's menu."),
    "C": ("listening, idle", "Leave Jarvis asleep and don't talk to it. Wait two minutes after your last request, so the models are gone."),
    "D": ("idle with media playing", "Start music or a video, and leave Jarvis asleep."),
    "H": ("display asleep", "After Enter, let the display go to sleep (hot corner, or Ctrl+Shift+Eject)."),
    "I": ("locked", "After Enter, lock the screen (Ctrl+Cmd+Q)."),
}
WAIT_FIRST = {"H": 30, "I": 30}  # seconds to get there; the others need only the Enter key to settle


class _Usage(ctypes.Structure):
    """struct rusage_info_v6 (sys/resource.h)."""
    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [(name, ctypes.c_uint64) for name in (
        "user_time system_time pkg_idle_wkups interrupt_wkups pageins wired_size resident_size phys_footprint start exit "
        "child_user child_system child_idle child_interrupt child_pageins child_elapsed diskio_bytesread diskio_byteswritten "
        "qos_default qos_maintenance qos_background qos_utility qos_legacy qos_initiated qos_interactive billed_system "
        "serviced_system logical_writes max_footprint instructions cycles billed_energy serviced_energy interval_footprint "
        "runnable flags user_p system_p pinstructions pcycles energy_nj penergy_nj secure secure_p neural neural_max "
        "neural_interval conclave page_wait cache_hits").split()] + [("reserved", ctypes.c_uint64 * 6)]


_libproc = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)


def _ticks_to_ns() -> float:
    """Processor times come in the clock's own ticks: 125/3 ns on Apple Silicon."""
    class Base(ctypes.Structure):
        _fields_ = [("numer", ctypes.c_uint32), ("denom", ctypes.c_uint32)]
    base = Base()
    ctypes.CDLL("/usr/lib/libSystem.B.dylib").mach_timebase_info(ctypes.byref(base))
    return base.numer / base.denom


NS = _ticks_to_ns()


def usage(pid: int) -> dict | None:
    """What macOS has counted for this process so far; None when it is gone or belongs to someone else."""
    u = _Usage()
    if _libproc.proc_pid_rusage(pid, 6, ctypes.byref(u)) != 0:
        return None
    return {"cpu_ms": (u.user_time + u.system_time) * NS / 1e6, "idle_wakeups": u.pkg_idle_wkups, "interrupt_wakeups": u.interrupt_wkups,
            "energy_mj": u.energy_nj / 1e6, "footprint_mb": u.phys_footprint / 2**20,
            "disk_read_kb": u.diskio_bytesread / 1024, "disk_written_kb": u.diskio_byteswritten / 1024}


def _out(*command) -> str:
    return subprocess.run(command, capture_output=True, text=True, timeout=30).stdout


def processes() -> dict[int, tuple[int, float, str]]:
    """pid -> (parent, processor seconds so far, command), for every process: ps may see those of other users."""
    found = {}
    for line in _out("ps", "-Axo", "pid=,ppid=,time=,command=").splitlines():
        pid, parent, spent, command = line.split(None, 3)
        seconds = 0.0
        for part in spent.replace("-", ":").split(":"):
            seconds = seconds * 60 + float(part)
        found[int(pid)] = (int(parent), seconds, command)
    return found


def jarvis(now: dict) -> dict[int, str]:
    """Jarvis and the processes that work for it: pid -> what it is. The orb's WebKit helpers are started by launchd, so they are found
    by asking macOS who is responsible for them."""
    responsible = ctypes.CDLL("/usr/lib/libSystem.B.dylib").responsibility_get_pid_responsible_for_pid
    main = [p for p, (_, _, c) in now.items() if c.endswith("Jarvis.app/Contents/MacOS/Jarvis") or re.search(r"-m jarvis(?!\S)", c)]
    found = {p: "main" for p in main}
    found |= {p: c.split("/")[-1][:40] for p, (_, _, c) in now.items() if ".xpc/" in c and responsible(p) in main}
    while new := {p: c for p, (parent, _, c) in now.items() if parent in found and p not in found}:
        found |= {p: (m[1] if (m := re.search(r"-m jarvis\.(\S+.*)", c)) else c.split("/")[-1][:40]) for p, c in new.items()}
    return found


def power() -> dict:
    """The battery controller's own figures; {} on a Mac without a battery."""
    raw = subprocess.run(["ioreg", "-a", "-rn", "AppleSmartBattery"], capture_output=True, timeout=30).stdout
    if not raw:
        return {}
    b = plistlib.loads(raw)[0]
    t = b.get("PowerTelemetryData", {})  # its running totals are brought up to date about once a minute
    amps = b.get("InstantAmperage", 0)
    return {"source": "charger" if b.get("ExternalConnected") else "battery", "charge_mah": b.get("BatteryData", b).get("AppleRawCurrentCapacity"),
            "amperage_ma": amps - 2**64 if amps >= 2**63 else amps, "voltage_mv": b.get("Voltage"),
            "load_sum": t.get("AccumulatedSystemLoad"), "load_count": t.get("SystemLoadAccumulatorCount")}


def screen() -> tuple[bool, bool]:
    """(display asleep, locked)."""
    import Quartz
    session = Quartz.CGSessionCopyCurrentDictionary() or {}
    return bool(Quartz.CGDisplayIsAsleep(Quartz.CGMainDisplayID())), bool(session.get("CGSSessionScreenIsLocked"))


def assertions() -> list[str]:
    """What keeps the Mac or its display awake: "coreaudiod for 123: PreventUserIdleSystemSleep com.apple.audio..."."""
    found, lines = [], _out("pmset", "-g", "assertions").splitlines()
    for i, line in enumerate(lines):
        if m := re.match(r'\s+pid (\d+)\((.+?)\): \[\w+\] \S+ (\w+) named: "([^"]*)"', line):
            made_for = next((n[1] for n in (re.search(r"Created for PID: (\d+)", x) for x in lines[i + 1:i + 3]) if n), m[1])
            found.append(f"{m[2]} for {made_for}: {m[3]} {m[4][:70]}")
    return found


def network(pids: list[int]) -> dict:
    """Bytes in and out so far, of all these processes together."""
    if not pids:
        return {"in": 0, "out": 0}
    out = _out("nettop", "-P", "-L", "1", "-x", "-J", "bytes_in,bytes_out", *[x for p in pids for x in ("-p", str(p))])
    rows = [line.split(",") for line in out.splitlines()[1:] if line.count(",") >= 2]
    return {"in": sum(int(r[1] or 0) for r in rows), "out": sum(int(r[2] or 0) for r in rows)}


def once(seconds: float, metrics: Path | None = None) -> dict:
    """One stretch of measuring."""
    before = processes()
    ours = jarvis(before)
    sudo = subprocess.Popen(["sudo", "powermetrics", "-n", "1", "-i", str(int(seconds * 1000)), "--samplers", "cpu_power,tasks",
                             "--show-process-energy", "-u", str(metrics)]) if metrics else None
    net, first, asserted = network(list(ours)), power(), assertions()
    start = {p: usage(p) for p in ours}
    clock, wall = time.monotonic(), time.time()
    looks, sources, amps = [], {first.get("source", "no battery")}, []
    while (left := clock + seconds - time.monotonic()) > 0:
        time.sleep(min(left, EVERY))
        looks.append(screen())
        p = power()
        sources.add(p.get("source", "no battery"))
        amps.append(p.get("amperage_ma"))
    took = time.monotonic() - clock
    end = {p: usage(p) for p in ours}
    last, after, net_end = power(), processes(), network(list(ours))
    if sudo:
        sudo.wait()
    parts, gone = {}, []
    for p, name in ours.items():
        if not start[p] or not end[p]:
            gone.append(name)
            continue
        change = {k: end[p][k] - start[p][k] for k in start[p]}
        parts[f"{name} ({p})"] = {
            "cpu_percent": change["cpu_ms"] / took / 10, "idle_wakeups_per_s": change["idle_wakeups"] / took,
            "interrupt_wakeups_per_s": change["interrupt_wakeups"] / took, "energy_mw": change["energy_mj"] / took,
            "footprint_mb": end[p]["footprint_mb"], "disk_read_kb": change["disk_read_kb"], "disk_written_kb": change["disk_written_kb"]}
    others = sorted(((100 * (s - before[p][1]) / took, c) for p, (_, s, c) in after.items() if p in before and p not in ours), reverse=True)
    load = None
    if first.get("load_count") and (n := last["load_count"] - first["load_count"]) > 0:
        load = (last["load_sum"] - first["load_sum"]) / n
    total = {k: sum(x[k] for x in parts.values()) for k in ("cpu_percent", "idle_wakeups_per_s", "interrupt_wakeups_per_s", "energy_mw",
                                                           "footprint_mb", "disk_read_kb", "disk_written_kb")}
    return {"at": datetime.now().isoformat(timespec="seconds"), "seconds": round(took, 1), "slept_seconds": round(time.time() - wall - took, 1),
            "total": total, "processes": parts, "came_or_went": gone + [n for p, n in jarvis(after).items() if p not in ours],
            "others_cpu_percent": round(sum(c for c, _ in others), 1),
            "coreaudiod_cpu_percent": next((round(c, 2) for c, name in others if name.endswith("/coreaudiod")), None),
            "whole_mac_mw": load, "source": "/".join(sorted(sources)), "charge_mah": [first.get("charge_mah"), last.get("charge_mah")],
            "amperage_ma": statistics.median(amps) if amps and None not in amps else None, "voltage_mv": last.get("voltage_mv"),
            "network_bytes": {k: net_end[k] - net[k] for k in net}, "assertions": asserted,
            "display_asleep": sum(a for a, _ in looks) / max(1, len(looks)), "locked": sum(b for _, b in looks) / max(1, len(looks)),
            "busy_others": [f"{c:.0f}% {name.split('/')[-1][:50]}" for c, name in others if c >= HEAVY]}


def doubts(scenario: str, r: dict) -> list[str]:
    """Why this stretch isn't the scenario it says, or can't be trusted for the whole Mac."""
    found = []
    if (scenario == "A") == bool(r["processes"]):
        found.append("Jarvis was running" if r["processes"] else "Jarvis wasn't running")
    if r["came_or_went"]:
        found.append(f"a process of Jarvis started or ended meanwhile ({', '.join(r['came_or_went'])}): it wasn't idle")
    if scenario == "H" and r["display_asleep"] < 0.9 or scenario != "H" and scenario != "I" and 0 < r["display_asleep"]:
        found.append(f"the display slept for {r['display_asleep']:.0%} of it")
    if scenario == "I" and r["locked"] < 0.9 or scenario not in "HI" and r["locked"]:
        found.append(f"the Mac was locked for {r['locked']:.0%} of it")
    if r["slept_seconds"] > 5:
        found.append(f"the Mac slept for {r['slept_seconds']:.0f} s")
    if "/" in r["source"]:
        found.append("the charger was plugged in or out meanwhile")
    if r["busy_others"]:
        found.append("other busy apps blur the whole-Mac figures: " + ", ".join(r["busy_others"][:5]))
    return found


def run(args):
    name, how = SCENARIOS[args.scenario]
    out = Path(args.out) if args.out else FOLDER / f"{args.label}-{args.scenario}-{time.strftime('%Y%m%d-%H%M%S')}.json"
    if out.exists():
        raise SystemExit(f"{out} is there already; choose another --out.")
    print(f"Scenario {args.scenario}: {name}. {how}\n{args.repeats} times {args.seconds} s, {'plugged in' if power().get('source') == 'charger' else 'on battery'}.")
    result = {"label": args.label, "scenario": args.scenario, "name": name, "note": args.note, "rounds": []}
    out.parent.mkdir(parents=True, exist_ok=True)
    for i in range(args.repeats):
        if not args.no_wait and i == 0:
            input("Press Enter when it is so. ")
            time.sleep(WAIT_FIRST.get(args.scenario, 3))
        metrics = out.with_name(f"{out.stem}-powermetrics-{i + 1}.txt") if args.powermetrics else None
        r = once(args.seconds, metrics)
        r["doubts"] = doubts(args.scenario, r)
        result["rounds"].append(r)
        out.write_text(json.dumps(result, indent=1))  # after every round: a stopped run keeps what it has
        t = r["total"]
        whole = f"; whole Mac {r['whole_mac_mw'] / 1000:.2f} W" if r["whole_mac_mw"] else ""
        print(f"{i + 1}: Jarvis {t['cpu_percent']:.2f}% of a core, {t['idle_wakeups_per_s']:.1f} idle wake-ups a second, {t['energy_mw']:.1f} mW, "
              f"{t['footprint_mb']:.0f} MB{whole}")
        for d in r["doubts"]:
            print(f"   careful: {d}")
    print(f"Saved in {out}")


def _load(spec: str) -> list[dict]:
    """"before:C": every run with that label and scenario; or a file."""
    if spec.endswith(".json"):
        return [json.loads(Path(spec).read_text())]
    label, _, scenario = spec.rpartition(":")
    found = [json.loads(p.read_text()) for p in sorted(FOLDER.glob("*.json"))]
    found = [f for f in found if f["label"] == label and f["scenario"] == scenario]
    if not found:
        raise SystemExit(f"Nothing measured for {spec!r} in {FOLDER}.")
    return found


SHOWN = [("Jarvis: processor, % of a core", lambda r: r["total"]["cpu_percent"]), ("Jarvis: idle wake-ups a second", lambda r: r["total"]["idle_wakeups_per_s"]),
         ("Jarvis: interrupt wake-ups a second", lambda r: r["total"]["interrupt_wakeups_per_s"]), ("Jarvis: processor energy, mW", lambda r: r["total"]["energy_mw"]),
         ("Jarvis: memory, MB", lambda r: r["total"]["footprint_mb"]), ("Jarvis: written to disk, KB", lambda r: r["total"]["disk_written_kb"]),
         ("Jarvis: network, bytes", lambda r: sum(r["network_bytes"].values())), ("coreaudiod: processor, % of a core", lambda r: r["coreaudiod_cpu_percent"]),
         ("Whole Mac: power, mW", lambda r: r["whole_mac_mw"])]


def compare(args):
    a, b = _load(args.first), _load(args.second)
    one, two = ([r for f in side for r in f["rounds"]] for side in (a, b))
    if len(sources := {r["source"] for r in one + two}) > 1:
        raise SystemExit(f"Not comparable: measured on different power ({', '.join(sorted(sources))}). Measure both on battery, or both plugged in.")
    print(f"{args.first} ({len(one)} rounds) against {args.second} ({len(two)} rounds), power: {sources.pop()}. Median [lowest to highest].\n")
    for label, value in SHOWN:
        x, y = ([v for r in side if (v := value(r)) is not None] for side in (one, two))
        if not x or not y:
            continue
        show = lambda v: f"{statistics.median(v):9.2f} [{min(v):.2f} to {max(v):.2f}]"
        apart = max(x) < min(y) or max(y) < min(x)
        print(f"{label:38} {show(x):34} {show(y):34} {statistics.median(y) - statistics.median(x):+9.2f}{'' if apart else '   (within the spread: no difference shown)'}")
    if min(len(one), len(two)) < 3:
        print("\nFewer than 3 rounds on one side: too few to trust.")
    for spec, side in ((args.first, one), (args.second, two)):
        for d in sorted({d for r in side for d in r["doubts"]}):
            print(f"careful, {spec}: {d}")


# ---- five situations by turns, on battery ------------------------------------------------------------

BRIGHTNESS_APART = 0.02  # of 1: the screen draws more than everything Jarvis does
LOAD_MOST = 40.0         # % of one core for all other programs together
SITUATIONS = {
    "closed": "Quit Jarvis from its menu-bar icon (first `touch data/watchdog.off`, so that it isn't started again and your phone isn't alerted; remove that file at the end).",
    "idle": "Jarvis runs and listens, the room is quiet, nobody talks to it.",
    "speech": "Jarvis runs and listens, while a podcast or the radio plays from ANOTHER device, at the loudness of someone talking in the room.",
    "paused": "Choose “Pause listening” in Jarvis's menu.",
    "long": "Jarvis runs and listens. Leave the Mac alone, lid open, until this says it is done; the display goes dark by itself.",
}


class Mac:
    """What the matched run asks of the Mac and of you; tests put pretend readings in its place. Nothing here changes a setting, or Jarvis."""

    def ask(self, text: str) -> str:
        return input(text)

    def sleep(self, seconds: float):
        time.sleep(seconds)

    def awake(self, seconds: float):
        """Display and Mac stay on for so long, the same in every situation (without Jarvis the Mac would go to sleep in the middle)."""
        return subprocess.Popen(["caffeinate", "-di", "-t", str(int(seconds))])

    def measure(self, seconds: float) -> dict:
        return once(seconds)

    def state(self) -> dict:
        import Quartz
        dark, locked = screen()
        on = Quartz.CGGetActiveDisplayList(16, None, None)[1]
        lit = re.search(r'"rawBrightness"=\{[^}]*?"max"=(\d+),"value"=(\d+)', _out("ioreg", "-rc", "AppleARMBacklight"))  # the built-in display's
        low = re.search(r"lowpowermode\s+(\d)", _out("pmset", "-g"))
        return {"source": power().get("source", "no battery"), "jarvis": bool(jarvis(processes())), "microphone": microphone_on(),
                "brightness": round(int(lit[2]) / int(lit[1]), 3) if lit and any(map(Quartz.CGDisplayIsBuiltin, on)) else -1, "displays": len(on),
                "low_power": low[1] if low else "?", "dark": dark, "locked": locked,
                "untouched": Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType)}


def microphone_on() -> bool:
    """Whether any program has the default microphone running (kAudioDevicePropertyDeviceIsRunningSomewhere). Read from CoreAudio; opens nothing."""
    lib = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

    def read(of: int, what: bytes) -> int:
        address, value, size = (ctypes.c_uint32 * 3)(int.from_bytes(what, "big"), int.from_bytes(b"glob", "big"), 0), ctypes.c_uint32(), ctypes.c_uint32(4)
        if error := lib.AudioObjectGetPropertyData(of, address, 0, None, ctypes.byref(size), ctypes.byref(value)):
            raise OSError(f"CoreAudio doesn't say {what.decode()} (error {error})")
        return value.value
    return bool(read(read(1, b"dIn "), b"gone"))


def turns(rounds: int, situations: list[str]) -> list[list]:
    """Forwards, backwards, forwards...: a battery that runs down, or a Mac that warms up, falls on all of them alike."""
    return [[n, s] for n in range(rounds) for s in (situations if n % 2 == 0 else situations[::-1])]


def not_so(situation: str, now: dict, first: dict | None) -> list[str]:
    """What has to be put right before this situation can be measured. first: how the Mac was at the first measurement."""
    found = []
    if now["source"] != "battery":
        found.append("the Mac isn't running on its battery: unplug it")
    if now["jarvis"] != (situation != "closed"):
        found.append("Jarvis is running" if now["jarvis"] else "Jarvis isn't running: start it")
    if situation in ("closed", "paused") and now["microphone"]:
        found.append("the microphone is in use" + (": listening isn't paused" if situation == "paused" else " by another program"))
    if situation in ("idle", "speech", "long") and not now["microphone"]:
        found.append("the microphone is off: listening is paused, or Jarvis is deaf")
    if first:
        if abs(now["brightness"] - first["brightness"]) > BRIGHTNESS_APART:
            found.append(f"the brightness is {now['brightness']:.0%}, and was {first['brightness']:.0%}: set it back, and turn automatic brightness off")
        found += [f"{name} changed since the first measurement" for key, name in (("displays", "the number of displays"), ("low_power", "Low Power Mode"))
                  if now[key] != first[key]]
    return found


def spoiled(situation: str, before: dict, after: dict, r: dict, first: dict) -> list[str]:
    """Why a finished measurement can't be compared with the others."""
    found = []
    if r["source"] != "battery":
        found.append("the charger was in during it")
    if r["came_or_went"]:
        found.append("a process of Jarvis started or ended: it wasn't idle")
    if r["slept_seconds"] > 5:
        found.append(f"the Mac slept for {r['slept_seconds']:.0f} s")
    if r["others_cpu_percent"] > LOAD_MOST:
        found.append(f"other programs took {r['others_cpu_percent']:.0f}% of a core ({', '.join(r['busy_others'][:3])})")
    if situation == "long":
        if after["untouched"] < r["seconds"]:
            found.append("somebody used the Mac")
        if r["display_asleep"] < 0.9:
            found.append(f"the display was dark for only {r['display_asleep']:.0%} of it")
        after = {**after, "brightness": first["brightness"]}  # dark: it says nothing
    elif r["display_asleep"] or r["locked"]:
        found.append("the display slept, or the Mac was locked")
    return found + not_so(situation, after, first)


def code_sum() -> str:
    """Rounds of different versions of Jarvis mustn't be put together."""
    import hashlib
    total = hashlib.sha256()
    for p in sorted([*(ROOT / "jarvis").rglob("*.py"), ROOT / "config.yaml"]):
        total.update(str(p.relative_to(ROOT)).encode() + p.read_bytes())
    return total.hexdigest()


def matched(args, mac=None):
    mac = mac or Mac()
    path = Path(args.out) if args.out else FOLDER / f"matched-{args.label}.json"
    kept = json.loads(path.read_text()) if path.exists() else None
    if args.report:
        if not kept:
            raise SystemExit(f"Nothing measured yet in {path}.")
        return print(matched_report(kept))
    situations = args.only.split(",")
    if unknown := set(situations) - set(SITUATIONS):
        raise SystemExit(f"No such situation: {', '.join(sorted(unknown))}. There are {', '.join(SITUATIONS)}.")
    about = {"minutes": args.minutes, "turns": turns(args.rounds, situations), "code": code_sum()}
    if kept and (changed := [k for k in about if kept[k] != about[k]]):
        raise SystemExit(f"{path} was begun with other {' and '.join(changed)}; use another --label.")
    kept = kept or {"label": args.label, **about, "first": None, "done": [], "spoiled": []}
    if mac.state()["source"] != "battery":
        raise SystemExit("The Mac is plugged in. This measures the battery: unplug it and start again.")
    path.parent.mkdir(parents=True, exist_ok=True)

    def save():
        path.with_suffix(".tmp").write_text(json.dumps(kept, indent=1))
        path.with_suffix(".tmp").replace(path)
    left = [t for t in kept["turns"] if t not in [d["turn"] for d in kept["done"]]]
    print(f"{len(left)} measurements of {args.minutes} minutes to go, {len(left) * (args.minutes + args.settle / 60) / 60:.1f} hours. Stop with Ctrl+C whenever you "
          f"like: the same command goes on from there. Jarvis is never stopped or started for you.\nClose the other apps, turn automatic brightness off.")
    seconds = args.minutes * 60
    for turn in left:
        n, situation = turn
        print(f"\nRound {n + 1}, {situation}: {SITUATIONS[situation]}")
        while True:
            if mac.ask("Press Enter when it is so, or q to stop here. ").strip().lower() == "q":
                return print(f"Kept in {path}.\n\n{matched_report(kept)}")
            if wrong := not_so(situation, mac.state(), kept["first"]):
                print("Not yet: " + "; ".join(wrong) + ".")
                continue
            lamp = None if situation == "long" else mac.awake(args.settle + seconds + 30)
            try:
                mac.sleep(args.dark if situation == "long" else args.settle)  # the models go, the display goes dark
                before = mac.state()
                r = mac.measure(seconds)
                after = mac.state()
            finally:
                if lamp:
                    lamp.terminate()
            first = kept["first"] or before
            r = {"turn": turn, "before": before, "after": after, **r}
            if wrong := spoiled(situation, before, after, r, first):
                kept["spoiled"].append({**r, "why": wrong})
                save()
                print("This one doesn't count, once more: " + "; ".join(wrong) + ".")
                continue
            kept["first"] = first
            kept["done"].append(r)
            save()
            break
    print(f"\nAll done, in {path}.\n\n{matched_report(kept)}")


def discharge(r: dict) -> tuple[float, float] | None:
    """(mW out of the battery, give or take). The charge comes in whole mAh and is brought up to date about once a minute, so each
    end may be off by one step and by a minute of use."""
    (a, b), hours, volts = r["charge_mah"], r["seconds"] / 3600, (r["voltage_mv"] or 0) / 1000
    if a is None or b is None or not volts:
        return None
    return (a - b) * volts / hours, (1 + (a - b) / (hours * 60)) * volts / hours


# Student's t for 95 %, by rounds less one: with three rounds the range has to be this wide to be honest.
T95 = {1: 12.71, 2: 4.30, 3: 3.18, 4: 2.78, 5: 2.57, 6: 2.45, 7: 2.36, 8: 2.31, 9: 2.26}


def mean_range(values: list[float]) -> tuple[float, float | None]:
    """The mean, and how far off it may be (95 %); None from a single value."""
    n = len(values)
    return statistics.mean(values), T95.get(n - 1, 2.26) * statistics.stdev(values) / n ** 0.5 if n > 1 else None


def matched_report(kept: dict) -> str:
    by = {}
    for r in kept["done"]:
        by.setdefault(r["turn"][1], {})[r["turn"][0]] = r
    show = lambda v: "      -        " if not v else f"{statistics.mean(v):7.0f} [{min(v):.0f}-{max(v):.0f}]"
    lines = [f"{len(kept['done'])} of {len(kept['turns'])} measurements, {kept['minutes']} minutes each; {len(kept['spoiled'])} spoiled and left out (kept in the file).", "",
             "1. Processor, Jarvis alone (counted by macOS for its processes; without microphone, screen and radio)",
             "              rounds   s of processor an hour   processor energy, mW"]
    for s in (s for s in SITUATIONS if s in by):
        rs = by[s].values()
        lines.append(f"   {s:10} {len(rs):6}   {statistics.mean(r['total']['cpu_percent'] for r in rs) * 36:22.1f}   {statistics.mean(r['total']['energy_mw'] for r in rs):20.1f}")
    lines += ["", "2. The whole Mac, screen and every other program included, mW: mean [lowest-highest round]",
              "              the controller's average   out of the battery, by its charge   other programs, % of a core"]
    for s in (s for s in SITUATIONS if s in by):
        rs = by[s].values()
        out = [d for r in rs if (d := discharge(r))]
        lines.append(f"   {s:10} {show([r['whole_mac_mw'] for r in rs if r['whole_mac_mw']]):>24}   {show([d[0] for d in out]):>22}"
                     + (f" each ±{max(d[1] for d in out):.0f}" if out else "") + f"   {show([r['others_cpu_percent'] for r in rs])}")
    lines += ["", "3. What Jarvis adds to the whole Mac, mW: each situation less \"closed\" of the same round"]
    for s in ("idle", "speech", "paused"):
        apart = [r["whole_mac_mw"] - by["closed"][n]["whole_mac_mw"] for n, r in by.get(s, {}).items()
                 if n in by.get("closed", {}) and r["whole_mac_mw"] and by["closed"][n]["whole_mac_mw"]]
        if not apart:
            lines.append(f"   {s:10} not measured in the same round as \"closed\"")
            continue
        mean, off = mean_range(apart)
        lines.append(f"   {s:10} {mean:+7.0f} " + ("from one round: no telling how sure" if off is None else
                     f"±{off:.0f} (95 %, {len(apart)} rounds): " + ("a difference" if abs(mean) > off else "NO difference shown; it may be anything in that range")))
    lines += ["   \"long\" has no counterpart: without Jarvis the Mac would sleep there, with the display dark. Compare it with nothing above.",
              "   No battery hours follow from this: they depend on what else you do with the Mac."]
    if kept["first"] and kept["first"]["brightness"] < 0:
        lines.append("   No built-in display was on: the brightness couldn't be read and wasn't checked.")
    if kept["first"] and kept["first"]["displays"] > 1:
        lines.append("   More than one display: only the built-in one's brightness was checked.")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="what", required=True)
    r = sub.add_parser("run", help="measure one scenario")
    r.add_argument("scenario", choices=SCENARIOS)
    r.add_argument("--label", default="now", help="a name for this version of Jarvis: before, after...")
    r.add_argument("--seconds", type=int, default=300)
    r.add_argument("--repeats", type=int, default=3)
    r.add_argument("--note", default="", help="kept with the result")
    r.add_argument("--out", help="the file to write instead of one in tmp/results/energy")
    r.add_argument("--no-wait", action="store_true", help="start at once: the scenario is already so")
    r.add_argument("--powermetrics", action="store_true", help="also run Apple's powermetrics, which needs your password")
    c = sub.add_parser("compare", help="two results: label:scenario, or a file")
    c.add_argument("first")
    c.add_argument("second")
    m = sub.add_parser("matched", help="closed, idle, background speech, paused, long inactivity: by turns, on battery")
    m.add_argument("--label", default="now")
    m.add_argument("--rounds", type=int, default=4, help="an even number balances the order")
    m.add_argument("--minutes", type=float, default=10)
    m.add_argument("--settle", type=float, default=150, help="seconds before each measurement: the models are gone by then")
    m.add_argument("--dark", type=float, default=600, help="the same for \"long\"")
    m.add_argument("--only", default=",".join(SITUATIONS), help="fewer situations: closed,idle")
    m.add_argument("--report", action="store_true", help="only show what is there")
    m.add_argument("--out", help="the file to keep it in")
    args = parser.parse_args()
    {"run": run, "compare": compare, "matched": matched}[args.what](args)


if __name__ == "__main__":
    sys.exit(main())
