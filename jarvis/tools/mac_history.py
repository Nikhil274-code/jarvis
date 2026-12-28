"""What this Mac wrote down about earlier: the battery level over time, sleep, the charger, restarts and crashes. From the logs macOS keeps
anyway, read when asked; Jarvis records nothing itself. It can say when the battery fell and whether the Mac was awake, and it says
plainly that the app behind it isn't in there."""

import re
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.tools.registry import run_cmd, tool

REPORTS = (Path.home() / "Library/Logs/DiagnosticReports", Path("/Library/Logs/DiagnosticReports"))
LINE_RE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) [+-]\d{4} (.*)$")
CHARGE_RE = re.compile(r"Using (Batt|AC)\s*\(Charge:\s*(\d+)", re.I)


def window(when: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The stretch of time the words mean; the last day when they say nothing exact."""
    now, w = now or datetime.now(), when.lower()
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if m := re.search(r"(?:last|past) (\d+) hours?|(\d+) hours? ago", w):
        hours = int(m[1] or m[2])
        return now - timedelta(hours=hours + (1 if m[2] else 0)), now
    if re.search(r"overnight|last night|while i (?:slept|was (?:asleep|sleeping))", w):
        return day - timedelta(hours=4), min(now, day + timedelta(hours=9))
    if "yesterday" in w:
        day -= timedelta(days=1)
    elif not re.search(r"this (?:morning|afternoon|evening)|today|tonight|morning|afternoon|evening", w):
        return now - timedelta(days=1), now
    start, end = (5, 12) if "morning" in w else (12, 17) if "afternoon" in w else (17, 24) if "evening" in w or "tonight" in w else (0, 24)
    if day + timedelta(hours=start) >= now:  # "this morning", said after midnight
        day -= timedelta(days=1)
    return day + timedelta(hours=start), min(now, day + timedelta(hours=end))


def _clock(t: datetime) -> str:
    return f"{t:%-I:%M %p}" if t.date() == datetime.now().date() else f"{t:%A %-I:%M %p}"


def read_log(text: str, start: datetime, end: datetime) -> list[str]:
    """Sentences about the battery and sleep between the two times, from `pmset -g log`."""
    levels, asleep, since, plugged = [], timedelta(), None, []
    first, last = str(start)[:19], str(end)[:19]
    for line in text.splitlines():
        if not first <= line[:19] <= last or not (m := LINE_RE.match(line)):
            continue
        at = datetime.fromisoformat(m[1])
        if not start <= at <= end:
            continue
        if c := CHARGE_RE.search(m[2]):
            power = "charger" if c[1].lower() == "ac" else "battery"
            if levels and levels[-1][2] != power:
                plugged.append((at, power))
            levels.append((at, int(c[2]), power))
        if re.match(r"Sleep\b", m[2]) and "Entering Sleep" in m[2]:
            since = since or at
        elif re.match(r"Wake\b", m[2]) and since:
            asleep, since = asleep + (at - since), None
    if since:
        asleep += end - since
    if not levels:
        return ["The Mac has no battery record for that time"]
    said = [f"From {_clock(levels[0][0])} to {_clock(levels[-1][0])} the battery went from {levels[0][1]}% to {levels[-1][1]}%"]
    drops = [(b[0], a[1] - b[1], a[0]) for a, b in zip(levels, levels[1:]) if a[2] == b[2] == "battery" and a[1] > b[1]]
    if drops and (worst := max(drops, key=lambda d: d[1]))[1] >= 5:
        said.append(f"the largest fall was {worst[1]}% between {_clock(worst[2])} and {_clock(worst[0])}")
    if plugged:
        said.append("; ".join(f"{'charger in' if p == 'charger' else 'charger out'} at {_clock(t)}" for t, p in plugged[-3:]))
    said.append(f"it slept for {asleep.total_seconds() / 3600:.1f} hours of that" if asleep > timedelta(minutes=6) else "it was awake the whole time")
    return said


def _crashes(start: datetime, end: datetime) -> str:
    names = {}
    for folder in REPORTS:
        for p in folder.glob("*.ips") if folder.is_dir() else []:
            if start <= datetime.fromtimestamp(p.stat().st_mtime) <= end and not p.name.startswith(("ExcUserFault", "JetsamEvent", "proactive")):
                name = re.split(r"[-_]\d{4}-\d\d-\d\d", p.name)[0]
                names[name] = names.get(name, 0) + 1
    return "Crash reports: " + (", ".join(f"{n} {c} times" if c > 1 else n for n, c in names.items()) if names else "none")


def _restarts(start: datetime, end: datetime) -> str:
    found = []
    for line in run_cmd(["last", "reboot", "shutdown"]).splitlines():
        if m := re.match(r"(reboot|shutdown).*?\w{3} (\w{3}\s+\d+ \d\d:\d\d)", line):
            at = datetime.strptime(f"{datetime.now().year} " + " ".join(m[2].split()), "%Y %b %d %H:%M")
            at = at.replace(year=at.year - 1) if at > datetime.now() + timedelta(days=1) else at
            if start <= at <= end:
                found.append(f"{'started up' if m[1] == 'reboot' else 'shut down'} at {_clock(at)}")
    return "Restarts: " + (", ".join(reversed(found)) if found else "none")


@tool("mac_history", "What happened on this Mac earlier: how the battery level went, sleep, charger, restarts, crashes. For questions about a time that is over: "
                     "'why did the battery drop this morning', 'what drained it overnight', 'why did it restart last night'. when: the time in the user's words.",
      {"when": {"type": "string"}}, ["when"])
def mac_history(when: str) -> str:
    start, end = window(when)
    parts = []
    for take in (lambda: ", ".join(read_log(run_cmd(["pmset", "-g", "log"], timeout=20), start, end)), lambda: _restarts(start, end), lambda: _crashes(start, end)):
        try:
            parts.append(take())
        except Exception as e:
            print(f"[history] {type(e).__name__}: {e}")
            parts.append("One of the logs couldn't be read")
    return ". ".join(parts) + ". The Mac doesn't record which app used the power then, nor why it shut down or flickered."
