"""Spotting habits: apps you open together at about the same time on several days become an offer — "You open VS
Code, Chrome and Spotify most evenings around 8. Want me to make that a routine called coding mode?" (the user,
2026-12-11).

The activity watcher logs each app's start of use (in front after OPEN_GAP_MINUTES unused) to
data/activity/opens-YYYY-MM-DD.jsonl. Once a day find() looks back LOOK_BACK_DAYS for a group of 2-4 apps
started within WINDOW_MINUTES of each other on at least MIN_DAYS days at a similar hour. A group is offered once,
ever; a yes saves it to data/routines.json, which routines.load() reads alongside config.yaml.
"""

import itertools
import json
import statistics
import threading
import time
from datetime import date, datetime, timedelta

from jarvis.config import ROOT

ACTIVITY_DIR = ROOT / "data" / "activity"
LEARNED_FILE = ROOT / "data" / "routines.json"
OFFERED_FILE = ROOT / "data" / "habits_offered.json"
OPEN_GAP_MINUTES = 30
WINDOW_MINUTES = 10
MIN_DAYS = 3
LOOK_BACK_DAYS = 7
SAME_HOUR_MINUTES = 60
OFFER_FROM_HOUR = 10
NOT_HABITS = {"Finder", "Jarvis", "System Settings", "loginwindow", "Claude", "Terminal", "Activity Monitor"}
OFFER_SENTENCE = "offer the habit routine"

_lock = threading.Lock()
_last_front: dict[str, float] = {}  # app -> monotonic time last seen in front
_pending: dict | None = None        # the offer being asked about


# ---- logging starts of use ----------------------------------------------------------------------------

def seen(app: str, now: datetime | None = None):
    """The activity watcher's every check: logs the app if it's starting a new use."""
    if not app or app in NOT_HABITS:
        return
    t = time.monotonic()
    with _lock:
        last = _last_front.get(app)
        _last_front[app] = t
    if last is not None and t - last < OPEN_GAP_MINUTES * 60:
        return
    now = now or datetime.now()
    ACTIVITY_DIR.mkdir(parents=True, exist_ok=True)
    with (ACTIVITY_DIR / f"opens-{now.date()}.jsonl").open("a") as f:
        f.write(json.dumps({"at": now.strftime("%H:%M"), "app": app}) + "\n")


def _opens(day: date) -> list[tuple[int, str]]:
    try:
        lines = (ACTIVITY_DIR / f"opens-{day}.jsonl").read_text().splitlines()
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        try:
            row = json.loads(line)
            h, m = map(int, row["at"].split(":"))
            out.append((h * 60 + m, row["app"]))
        except (ValueError, KeyError):
            continue
    return sorted(out)


# ---- finding a habit ----------------------------------------------------------------------------------

def _groups_on(day: date) -> dict[frozenset, int]:
    """Groups of 2-4 apps started within WINDOW_MINUTES on that day, each with the minute it began."""
    opens, found = _opens(day), {}
    for i, (start, _) in enumerate(opens):
        apps = []
        for minute, app in opens[i:]:
            if minute - start > WINDOW_MINUTES:
                break
            if app not in apps:
                apps.append(app)
        for size in range(2, min(4, len(apps)) + 1):
            for combo in itertools.combinations(apps[:5], size):
                found.setdefault(frozenset(combo), start)
    return found


def _offered() -> list[list[str]]:
    try:
        return json.loads(OFFERED_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return []


def _covered(group: frozenset) -> bool:
    from jarvis.tools import routines
    from jarvis.tools.apps import PROCESS_APP_NAMES
    names = {PROCESS_APP_NAMES.get(a, a) for a in group}
    try:
        all_routines = routines.load()
    except Exception:
        all_routines = {}
    for routine in all_routines.values():
        opened = {args.get("name") for step in routine.get("steps", []) for t, args in step.items()
                  if t == "open_app" and args}
        if names <= opened:
            return True
    return any(set(group) <= set(o) for o in _offered())  # part of a group already offered counts too


def find(today: date | None = None) -> dict | None:
    """The best habit not yet offered: {"apps": [...], "minute": typical start, "days": n}, or None."""
    today = today or date.today()
    seen_on: dict[frozenset, list[int]] = {}
    for back in range(1, LOOK_BACK_DAYS + 1):
        for group, minute in _groups_on(today - timedelta(days=back)).items():
            seen_on.setdefault(group, []).append(minute)
    best = None
    for group, minutes in seen_on.items():
        typical = statistics.median(minutes)
        close = [m for m in minutes if abs(m - typical) <= SAME_HOUR_MINUTES]
        if len(close) < MIN_DAYS or _covered(group):
            continue
        score = (len(close), len(group))
        if best is None or score > best[0]:
            best = (score, group, int(statistics.median(close)))
    if not best:
        return None
    (days, _), group, minute = best
    first = {}
    for back in range(1, LOOK_BACK_DAYS + 1):
        for m, app in _opens(today - timedelta(days=back)):
            if app in group:
                first.setdefault(app, []).append(m)
    order = sorted(group, key=lambda a: statistics.median(first.get(a, [0])))
    return {"apps": order, "minute": minute, "days": days}


def _spoken_app(app: str) -> str:
    from jarvis.tools.apps import PROCESS_APP_NAMES
    name = PROCESS_APP_NAMES.get(app, app)
    return {"Visual Studio Code": "VS Code", "Google Chrome": "Chrome"}.get(name, name)


def routine_name(apps: list[str]) -> str:
    spoken = [_spoken_app(a) for a in apps]
    return "coding mode" if "VS Code" in spoken else f"{spoken[0].lower()} mode"


def offer_text(habit: dict) -> str:
    apps = [_spoken_app(a) for a in habit["apps"]]
    listed = apps[0] if len(apps) == 1 else ", ".join(apps[:-1]) + " and " + apps[-1]
    rounded = round(habit["minute"] / 30) * 30  # "around 8", not "around 8:07"
    hour = rounded // 60 % 24
    part = "mornings" if hour < 12 else "afternoons" if hour < 17 else "evenings" if hour < 21 else "nights"
    clock = datetime(2000, 1, 1, hour, rounded % 60).strftime("%-I:%M").replace(":00", "")
    return (f"You open {listed} most {part} around {clock}. Want me to make that a routine called "
            f"{routine_name(habit['apps'])}, so saying it opens them all?")


# ---- offering and saving -------------------------------------------------------------------------------

def pending() -> dict | None:
    return _pending


def offer(habit: dict):
    """Queues the offer; it's marked offered now, so a no (or no answer) never brings it back."""
    global _pending
    _pending = habit
    with _lock:
        offered = _offered() + [habit["apps"]]
        OFFERED_FILE.parent.mkdir(parents=True, exist_ok=True)
        OFFERED_FILE.write_text(json.dumps(offered, indent=1))
    from jarvis import background
    background.submit(OFFER_SENTENCE, "habit")


def learned() -> dict:
    try:
        return json.loads(LEARNED_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def save(habit: dict) -> str:
    from jarvis.tools.apps import PROCESS_APP_NAMES
    name = routine_name(habit["apps"])
    routines = learned()
    if name in routines:
        name = f"{name} {len(routines) + 1}"
    routines[name] = {"say": [name, f"start {name}"],
                      "steps": [{"open_app": {"name": PROCESS_APP_NAMES.get(a, a)}} for a in habit["apps"]]}
    LEARNED_FILE.parent.mkdir(parents=True, exist_ok=True)
    LEARNED_FILE.write_text(json.dumps(routines, indent=1))
    return name


def start():
    def loop():
        while True:
            time.sleep(3600)
            try:
                now = datetime.now()
                done = ROOT / "data" / "habits_checked.txt"
                if not OFFER_FROM_HOUR <= now.hour < 21 or (done.exists() and done.read_text() == str(now.date())):
                    continue
                done.write_text(str(now.date()))
                if habit := find():
                    print(f"[habits] found: {habit}")
                    offer(habit)
            except Exception as e:  # one bad check mustn't end the watcher
                print(f"[habits] check failed: {e}")

    threading.Thread(target=loop, name="habits", daemon=True).start()
