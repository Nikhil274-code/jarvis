"""Jarvis watchdog: a phone alert (ntfy) when Jarvis crashes, stops, or freezes. Runs every 2 minutes from its
own launchd job (com.jarvis.watchdog), apart from Jarvis, since a crashed Jarvis can't report itself (the user,
2026-12-12). Standard library only, so a broken Jarvis install doesn't take the watchdog down with it.

Alerts once per event, and again when Jarvis is back. Create data/watchdog.off to silence it (e.g. while
stopping Jarvis on purpose); Jarvis's own restarts (exit by SIGTERM) don't count as crashes.
"""

import json
import os
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
STATE = DATA / "watchdog.json"
HEARTBEAT = DATA / "heartbeat"
LABEL = "com.jarvis.agent"
DOWN_FOR = 240         # seconds without a process before "stopped" (launchd restarts after 30 s)
FROZEN_FOR = 600       # seconds without a heartbeat, while the Mac has been awake this long, before "frozen"
DELIBERATE = {0, 15, -15, 9, -9}  # exited cleanly, or stopped by a restart or a kill


def send(message: str):
    import urllib.request  # a third of this script's time, for the rare run that has something to say
    topic = json.loads((DATA / "ntfy.json").read_text())["topic"]
    request = urllib.request.Request(f"https://ntfy.sh/{topic}", data=message.encode(), method="POST",
                                     headers={"Title": "Jarvis", "Priority": "high", "Tags": "warning"})
    urllib.request.urlopen(request, timeout=10).close()
    print(time.strftime("%H:%M:%S"), "sent:", message)


def jarvis() -> tuple[int | None, int | None]:
    """(PID or None, last exit status or None) from launchd."""
    out = subprocess.run(["launchctl", "list", LABEL], capture_output=True, text=True).stdout
    pid = re.search(r'"PID" = (\d+);', out)
    status = re.search(r'"LastExitStatus" = (-?\d+);', out)
    return (int(pid[1]) if pid else None), (int(status[1]) if status else None)


def awake_seconds() -> float:
    """Since the Mac last booted or woke: a stale heartbeat right after waking isn't a freeze."""
    latest = 0
    for key in ("kern.boottime", "kern.waketime"):
        out = subprocess.run(["sysctl", "-n", key], capture_output=True, text=True).stdout
        if m := re.search(r"sec = (\d+)", out):
            latest = max(latest, int(m[1]))
    return time.time() - latest if latest else float("inf")


def exit_code(status: int) -> int:
    return status >> 8 if status > 255 else status


def main():
    if (DATA / "watchdog.off").exists():
        return
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {}
    now = time.time()
    before = json.dumps(state)
    pid, status = jarvis()
    if pid is None:
        state.setdefault("down_since", now)
        if now - state["down_since"] >= DOWN_FOR and not state.get("alerted_down"):
            why = f" (it exited with code {exit_code(status)})" if status not in (None, 0) else ""
            send(f"Jarvis has stopped{why} and isn't coming back on its own.")
            state["alerted_down"] = True
    else:
        try:
            age = now - HEARTBEAT.stat().st_mtime
        except OSError:
            age = 0  # Jarvis hasn't written one yet
        frozen = age > FROZEN_FOR and awake_seconds() > FROZEN_FOR
        back = (state.get("alerted_down") or state.get("alerted_frozen")) and not frozen
        if back:
            send("Jarvis is running again.")
            state.pop("alerted_down", None)
            state.pop("alerted_frozen", None)
        if not back and state.get("last_pid") and pid != state["last_pid"] and status is not None \
                and status not in DELIBERATE and exit_code(status) not in DELIBERATE:
            send(f"Jarvis crashed (exit code {exit_code(status)}) and restarted itself.")
        state.pop("down_since", None)
        if frozen and not state.get("alerted_frozen"):
            send(f"Jarvis is running but frozen: no sign of life for {age // 60:.0f} minutes.")
            state["alerted_frozen"] = True
        state["last_pid"] = pid
    if json.dumps(state) != before:
        STATE.write_text(json.dumps(state, indent=1))


if __name__ == "__main__":
    main()
