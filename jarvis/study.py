"""Study mode: while it's on, opening YouTube, Instagram and the like gets "You're in study mode. Close YouTube?",
and the time spent away from them is counted as focus time (the user, 2026-12-11).

The activity watcher (jarvis/tools/activity.py) calls tick() every check with the front app and site. A distraction
queues the sentence "close YouTube" (jarvis/background.py), which asks before closing like any close does; the same
distraction isn't asked about again for ASK_AGAIN_SECONDS, so a "no" is respected.
"""

import json
import threading
import time
from datetime import datetime, timedelta

from jarvis import power
from jarvis.config import ROOT

STATE_FILE = ROOT / "data" / "study.json"
LOG_DIR = ROOT / "data" / "study"
ASK_AGAIN_SECONDS = 600
SITE_EVERY_SECONDS = 10  # sites are read this often while studying (60 s otherwise)

_lock = threading.Lock()
_asked: dict[str, float] = {}  # distraction -> monotonic time asked


def _load() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(state: dict):
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=1))


def active() -> bool:
    return bool(_load().get("on"))


def distraction(app: str, site: str) -> str:
    """The distraction's spoken name ("YouTube") if the app or site in front is one, else ""."""
    from jarvis.notices import DISTRACTING_APPS, DISTRACTING_SITES, SITE_NAMES
    if app in DISTRACTING_APPS:
        return app
    for s in DISTRACTING_SITES:
        if site == s or site.endswith("." + s):
            stem = s.split(".")[0]
            return SITE_NAMES.get(stem, stem.capitalize())
    return ""


def start(minutes: int = 0) -> str:
    with _lock:
        state = _load()
        if state.get("on"):
            left = ""
            if state.get("until"):
                mins = max(1, round((datetime.fromisoformat(state["until"]) - datetime.now()).total_seconds() / 60))
                left = f", with {_spoken(mins)} left"
            return f"Study mode is already on{left}."
        now = datetime.now()
        _save({"on": True, "started": now.isoformat(timespec="seconds"),
               "until": (now + timedelta(minutes=minutes)).isoformat(timespec="seconds") if minutes else None,
               "focus_seconds": 0.0, "distracted_seconds": 0.0, "distractions": []})
    _asked.clear()
    power.happened("look", pid=0)  # what is in front counts from now
    if minutes:
        return f"Study mode is on for {_spoken(minutes)}. I'll ask before you drift off to YouTube or Instagram."
    return "Study mode is on. I'll ask before you drift off to YouTube or Instagram. Say stop studying when you're done."


def stop() -> str:
    with _lock:
        state = _load()
        if not state.get("on"):
            return "Study mode isn't on."
        _save({"on": False})
    summary = _summary(state)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    day_file = LOG_DIR / f"{datetime.now().date()}.jsonl"
    with day_file.open("a") as f:
        f.write(json.dumps({"started": state["started"], "ended": datetime.now().isoformat(timespec="seconds"),
                            "focus_minutes": round(state.get("focus_seconds", 0) / 60),
                            "distractions": state.get("distractions", [])}) + "\n")
    return summary


def _spoken(minutes: int) -> str:
    hours, mins = divmod(int(minutes), 60)
    parts = ([f"{hours} hour{'s' * (hours != 1)}"] if hours else []) + \
            ([f"{mins} minute{'s' * (mins != 1)}"] if mins or not hours else [])
    return " ".join(parts)


def _summary(state: dict) -> str:
    focus = round(state.get("focus_seconds", 0) / 60)
    n = len(state.get("distractions", []))
    tail = "with no distractions" if not n else f"with {n} distraction{'s' * (n != 1)}"
    return f"Study mode is off. You studied {_spoken(focus)}, {tail}."


def tick(app: str, site: str, seconds: float, away: bool = False):
    """One activity check while studying: count the time, and ask about a distraction. Away from the Mac, only
    the end of the session is checked."""
    from jarvis import background, notices
    with _lock:
        state = _load()
        if not state.get("on"):
            return
        if state.get("until") and datetime.now() >= datetime.fromisoformat(state["until"]):
            ended = True
        elif away:
            return
        else:
            ended = False
            name = distraction(app, site)
            key = "distracted_seconds" if name else "focus_seconds"
            state[key] = state.get(key, 0.0) + seconds
            if name and time.monotonic() - _asked.get(name, -1e9) >= ASK_AGAIN_SECONDS:
                _asked[name] = time.monotonic()
                state.setdefault("distractions", []).append(name)
                ask = name
            else:
                ask = ""
            _save(state)
    if ended:
        text = stop().replace("Study mode is off.", "Study time's up.")
        notices.post(f"study-done-{state['started']}", text)
    elif ask:
        background.submit(f"close {ask}", "study mode")
