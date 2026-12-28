"""Jarvis speaking up on its own, at a moment that suits you: low battery, two meetings at the same time.

Each watcher posts a notice; one delivery loop says it only when no conversation is going on (never over a reply
or over you), never in quiet hours, and each notice only once. "Turn off notices" stops them all.
"""

import subprocess
import threading
import time
from datetime import datetime, timedelta

from jarvis import apple_data, attention, background, power, settings

SOUND = "/System/Library/Sounds/Tink.aiff"
QUIET_FROM, QUIET_TO = 23, 7       # hours: nothing is said from 11 pm to 7 am
BATTERY_LOW, BATTERY_VERY_LOW = 15, 5
CHECK_EVERY = 60                   # seconds between watcher checks; UNATTENDED while the display is off or locked
UNATTENDED = 600
SETTLED = 10                       # seconds after someone is back: right after a wake there is no network yet, and a briefing without weather
GATHER = 1.5                       # what is posted this close together is said together
LOOK_AGAIN = 3                     # what holds a notice back (a call, an open question, one a moment ago) ends without a word to us
LATER = {"quiet hours": 60, "nobody is at the Mac": 15}  # these last hours; coming back to a locked or dark Mac ends the wait at once
CLASH_AHEAD_HOURS = 12

_queue: list[tuple[str, str]] = []  # (key, text)
_posted: dict[str, float] = {}      # key -> when, to drop what is no longer news
_told: set[str] = set()
_lock = threading.Lock()
_waiting = power.Signal()


def post(key: str, text: str):
    """Queues a notice; a key already told (or waiting) is dropped, so a watcher can post every check."""
    with _lock:
        if key in _told or any(k == key for k, _ in _queue):
            return
        _queue.append((key, text))
        _posted[key] = time.monotonic()
    _waiting.set()
    print(f"[notices] waiting for a pause: {key.split('-')[0]}")  # never its words: they hold what is in the calendar


def quiet(now: datetime) -> bool:
    return now.hour >= QUIET_FROM or now.hour < QUIET_TO


def battery() -> tuple[int, bool] | None:
    """(percent, on the charger); None on a Mac without a battery."""
    return power.battery()


def check_battery(state: dict):
    got = battery()
    if got is None:
        return
    percent, charging = got
    if charging:
        state.pop("cycle", None)  # a new discharge, a new warning
        return
    cycle = state.setdefault("cycle", time.time())
    if percent <= BATTERY_VERY_LOW:
        post(f"battery-5-{cycle}", f"Battery's at {percent} percent. Plug in now or the Mac will sleep.")
    elif percent <= BATTERY_LOW:
        post(f"battery-15-{cycle}", f"Battery's down to {percent} percent, worth plugging in.")


def clashes(events: list[dict]) -> list[tuple[dict, dict]]:
    """Pairs of events that overlap in time."""
    ordered = sorted(events, key=lambda e: e["start"])
    out = []
    for i, a in enumerate(ordered):
        for b in ordered[i + 1:]:
            if b["start"] >= a.get("end", a["start"]):
                break
            out.append((a, b))
    return out


def check_calendar(now: datetime):
    try:
        events = apple_data.events_between(now, now + timedelta(hours=CLASH_AHEAD_HOURS))
    except PermissionError:
        return
    for a, b in clashes(events):
        when = b["start"].strftime("%-I:%M %p").replace(":00", "").lower()
        day = "" if a["start"].date() == now.date() else " tomorrow"
        post(f"clash-{a['id']}-{b['id']}-{a['start']:%Y%m%d}",
             f"Heads up: {a['title'] or 'one meeting'} and {b['title'] or 'another'} overlap at {when}{day}.")


# ---- speaking up unasked (the user, 2026-12-11) ---------------------------------------------------------

DISTRACTING_SITES = ("youtube.com", "instagram.com", "netflix.com", "x.com", "twitter.com", "reddit.com",
                     "primevideo.com", "hotstar.com", "facebook.com")
DISTRACTING_APPS = ("Instagram", "Discord", "TV", "Netflix")
SITE_NAMES = {"youtube": "YouTube", "x": "X", "primevideo": "Prime Video", "reddit": "Reddit"}
DEADLINE_AHEAD_HOURS = 24
MORNING_FROM, MORNING_UNTIL = 7, 14  # the first time you're at the Mac from 7 am, today's briefing; not at night
                                     # (it fired at 9:53 pm on its first day, 2026-12-11)


def _minutes_on(name: str) -> int:
    from jarvis.tools import activity
    with activity._lock:
        today = activity._today if activity._today_date == datetime.now().date() else {"apps": {}, "sites": {}}
        seconds = sum(v for k, v in {**today["apps"], **today["sites"]}.items()
                      if k == name or k.endswith("." + name) or k == name.removeprefix("www."))
    return int(seconds // 60)


def check_screen_time(now: datetime):
    """An hour on YouTube (or Instagram, Netflix...) today: said once per hour spent."""
    from jarvis import study
    if study.active():
        return  # the study guard asks about these itself
    for name in DISTRACTING_SITES + DISTRACTING_APPS:
        hours = _minutes_on(name) // 60
        if hours >= 1:
            label = SITE_NAMES.get(name.split(".")[0], name.split(".")[0].capitalize()) if "." in name else name
            spent = "an hour" if hours == 1 else f"{hours} hours"
            post(f"screen-{name}-{now.date()}-{hours}", f"You've been on {label} for {spent} today.")


def check_deadlines(now: datetime):
    """A saved deadline less than a day away (on top of its reminders the evening before and 2 hours before)."""
    from jarvis.tools.planner import week_items
    for item in week_items(2):
        left = item["when"] - now
        if item["kind"] == "deadline" and timedelta(0) < left <= timedelta(hours=DEADLINE_AHEAD_HOURS):
            hours = max(1, round(left.total_seconds() / 3600))
            what = item["what"].removesuffix(", due")
            post(f"deadline-{what}-{item['when']:%Y%m%d%H%M}",
                 f"{what} is due in {hours} hour{'s' * (hours != 1)}, at {item['when']:%-I:%M %p}.".replace(":00 ", " "))


def check_morning(now: datetime):
    """Today's briefing the first time you're at the Mac from 7 am, not after your first question."""
    from jarvis.tools import activity, briefing
    if not MORNING_FROM <= now.hour < MORNING_UNTIL or not settings.on("briefing") or not briefing.due_today() or activity._away():
        return
    text = briefing.daily_briefing()  # marks today's briefing as given
    post(f"briefing-{now.date()}", text)


def check_ahead(now: datetime):
    """Exams, deadlines, free time, the battery and what you're doing, looked at together (jarvis/foresight.py)."""
    from jarvis import foresight
    from jarvis import commitments
    if not quiet(now) and (suggestion := commitments.suggestion(now)):
        post(*suggestion)
        return
    if not quiet(now) and (found := foresight.look(now)):
        post(found["key"], found["text"])


def watch():
    state: dict = {"there": True}
    changed = power.Signal()
    power.on("battery", changed.set)
    power.on("woke", lambda: state.update(there=False))
    while True:
        changed.clear()
        if settings.on("notices"):
            now = datetime.now()
            checks = [lambda: check_battery(state)]
            # The rest is for someone at the Mac, and is looked at the moment they are back.
            if there := power.attended():
                if not state["there"]:
                    time.sleep(SETTLED)
                    now = datetime.now()
                checks += [lambda: check_calendar(now), lambda: check_screen_time(now), lambda: check_morning(now)]
            if there and time.time() - state.get("deadlines_at", 0) >= 600:  # reads Reminders; the AppleScript fallback is slow
                state["deadlines_at"] = time.time()
                checks += [lambda: check_deadlines(now), lambda: check_ahead(now)]
            state["there"] = there
            for check in checks:
                try:
                    check()
                except Exception as e:  # one broken watcher mustn't stop the others
                    print(f"[notices] a check failed: {e}")
        power.pause(CHECK_EVERY, unattended=UNATTENDED, signal=changed)


def _still_true(key: str) -> bool:
    from jarvis import commitments
    if key.startswith("brief-") and commitments.read("brief").get("revision") != key[6:]:
        return False
    if not commitments.delivered(key):
        return False
    if key.startswith("battery-") and (now_at := battery()) and now_at[1]:
        attention.log(key, (attention.NO_RESPONSE, "it has been plugged in since"))
        return False
    return True


TOGETHER = 3  # ordinary notices that piled up are said in one go, not one every two minutes


def turn(choices: list[tuple[str, tuple[str, str]]]) -> list[str]:
    """The keys to say now: an urgent one first and by itself, else the ordinary ones that waited, oldest first."""
    ready = [k for k, (what, _) in choices if what == attention.SPEAK_NOW]
    urgent = [k for k in ready if k.startswith(attention.URGENT)]
    return urgent[:1] or ready[:TOGETHER]


def deliver(busy: threading.Lock, say, note):
    """Says waiting notices while nobody is talking: busy is held for the whole of a conversation."""
    while True:
        time.sleep(GATHER)
        _waiting.clear()
        if not _queue:
            _waiting.wait()
            continue
        if not settings.on("notices") or power.asleep():
            _waiting.wait(power.to_next(60))
            continue
        now = attention.moment(quiet(datetime.now()))
        with _lock:
            choices = [(k, attention.decide(k, time.monotonic() - _posted.get(k, time.monotonic()), now)) for k, _ in _queue]
        for k, choice in choices:
            attention.log(k, choice)
        with _lock:
            for k, (what, _) in choices:
                if what == attention.NO_RESPONSE:
                    _told.add(k)
                    _queue[:] = [q for q in _queue if q[0] != k]
        for k, (what, _) in choices:
            if what == attention.SHOW_NOTIFICATION:
                with _lock:
                    shown = next((t for q, t in _queue if q == k), "")
                    _queue[:] = [q for q in _queue if q[0] != k]
                    _told.add(k)
                subprocess.run(["osascript", "-e", "on run argv", "-e", 'display notification (item 1 of argv) with title "Jarvis"', "-e", "end run", shown], check=False)
        ready = turn(choices)
        if not ready:
            _waiting.wait(min((LATER.get(why, LOOK_AGAIN) for _, (what, why) in choices if what == attention.DEFER), default=LOOK_AGAIN) - GATHER)
            continue
        if not busy.acquire(blocking=False):
            background.wait_free(busy)  # and then decide afresh: how the conversation ended counts
            continue
        try:
            with _lock:
                found = [q for q in _queue if q[0] in ready]
                _queue[:] = [q for q in _queue if q not in found]
                _told.update(k for k, _ in found)
            found = [(k, t) for k, t in found if _still_true(k)]
            if not found:
                continue
            text = " ".join(t for _, t in found)
            subprocess.run(["afplay", SOUND], check=False)
            if say(text) and len(found) == 1:  # cut off in the middle of several: no telling which one was unwanted
                attention.dismissed(found[0][0])
            attention.spoke()
            note(text)
        except Exception as e:
            print(f"[notices] couldn't deliver: {e}")
        finally:
            busy.release()


def start(busy: threading.Lock, say, note):
    if not apple_data.in_app():
        return
    threading.Thread(target=watch, name="notices-watch", daemon=True).start()
    threading.Thread(target=deliver, args=(busy, say, note), name="notices-say", daemon=True).start()
