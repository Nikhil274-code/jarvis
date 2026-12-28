"""Exams and spaced revision reminders (the user, 2026-12-11): "my Statistics exam is on 20 December" or a calendar
event called "DSA Quiz" becomes an exam; Jarvis then says "Statistics exam in 3 days. Revise it today." at 6 pm a
week, 3 days and 1 day before, and at 8 am on the day. The reminders are ordinary spoken reminders
(jarvis/tools/timers.py), so they survive a restart and show in "what timers do I have".
"""

import json
import re
import threading
import time
from datetime import date, datetime, timedelta

from jarvis.config import ROOT
from jarvis.tools.registry import tool

EXAMS_FILE = ROOT / "data" / "exams.json"
EXAM_WORDS_RE = re.compile(r"\b(?:exams?|tests?|quiz(?:zes)?|mid-?sems?|end-?sems?|midterms?|finals?|vivas?|"
                           r"mid-?term|end-?term)\b", re.I)
DEFAULT_TIME = "09:00"
BEFORE_DAYS = (7, 3, 1)
EVENING, MORNING = "18:00", "08:00"
CALENDAR_DAYS = 60

_lock = threading.Lock()


def load() -> list[dict]:
    try:
        return json.loads(EXAMS_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return []


def _save(exams: list[dict]):
    EXAMS_FILE.parent.mkdir(parents=True, exist_ok=True)
    EXAMS_FILE.write_text(json.dumps(sorted(exams, key=lambda e: e["at"]), indent=1, ensure_ascii=False))


def _subject(title: str) -> str:
    """ "DSA Quiz" -> "DSA", "Statistics end-sem exam" -> "Statistics"."""
    left = EXAM_WORDS_RE.sub(" ", title)
    left = re.sub(r"\b(?:my|the|for|of|in|on)\b", " ", left, flags=re.I)
    return " ".join(left.split()).strip(" -:,") or title.strip()


def _when(e: dict) -> datetime:
    return datetime.strptime(e["at"], "%Y-%m-%d %H:%M")


def _spoken_day(d: date) -> str:
    today = date.today()
    return {today: "today", today + timedelta(days=1): "tomorrow"}.get(d, d.strftime("%A %B %-d"))


def _reminder_texts(e: dict) -> list[tuple[datetime, str]]:
    """(when, words) for each revision reminder still in the future."""
    at, subject, out = _when(e), e["subject"], []
    for days in BEFORE_DAYS:
        due = datetime.combine(at.date() - timedelta(days=days), datetime.strptime(EVENING, "%H:%M").time())
        when = "tomorrow" if days == 1 else f"in {days} days"
        out.append((due, f"{subject} exam {when}. Time to revise"))
    morning = datetime.combine(at.date(), datetime.strptime(MORNING, "%H:%M").time())
    if morning < at - timedelta(minutes=30):
        out.append((morning, f"{subject} exam today at {at:%-I:%M %p}. Good luck".replace(":00 ", " ")))
    return [(due, text) for due, text in out if due > datetime.now()]


def _schedule(e: dict) -> int:
    from jarvis.tools import timers
    made = _reminder_texts(e)
    for due, text in made:
        timers.add_reminder(text, due)
    return len(made)


def _unschedule(subject: str) -> int:
    from jarvis.tools import timers
    with timers._lock:
        hits = [t for t in timers._timers if (t.text or "").startswith(f"{subject} exam ")]
        for t in hits:
            t.cancelled.set()
            timers._timers.remove(t)
    if hits:
        timers._save()
    return len(hits)


def add(subject: str, at: datetime, source: str) -> tuple[dict, int] | None:
    """Saves an exam and its reminders; None if that subject already has an exam that day."""
    exam = {"subject": subject, "at": at.strftime("%Y-%m-%d %H:%M"), "source": source}
    with _lock:
        exams = load()
        if any(e["subject"].lower() == subject.lower() and e["at"][:10] == exam["at"][:10] for e in exams):
            return None
        _save(exams + [exam])
    return exam, _schedule(exam)


def upcoming(days: int = 400) -> list[dict]:
    now = datetime.now()
    return [e for e in load() if not e.get("removed") and now <= _when(e) <= now + timedelta(days=days)]


def _clock(text: str) -> str:
    from jarvis.tools.routines import _clock as clock
    return clock(text)


# ---- the calendar ---------------------------------------------------------------------------------------

# In calendar titles "test" is too loose ("Jarvis test" became an exam, 2026-12-11): only these count there.
CALENDAR_EXAM_RE = re.compile(r"\b(?:exams?|quiz(?:zes)?|mid-?sems?|end-?sems?|midterms?|vivas?|mid-?term|end-?term)\b", re.I)


def sweep_calendar() -> list[str]:
    """Exams in the calendar's next CALENDAR_DAYS days not yet saved; returns the new ones' subjects."""
    from jarvis.tools import planner
    found = []
    for start, title, all_day in planner._week_events(CALENDAR_DAYS):
        if not CALENDAR_EXAM_RE.search(title):
            continue
        at = start if not all_day else datetime.combine(start.date(), datetime.strptime(DEFAULT_TIME, "%H:%M").time())
        if added := add(_subject(title), at, "calendar"):
            found.append(added[0]["subject"])
    return found


def start():
    def loop():
        done = ""
        while True:
            today = str(date.today())
            if done != today:
                try:
                    new = sweep_calendar()
                    if new:
                        print(f"[exams] from the calendar: {', '.join(new)}")
                    done = today
                except Exception as e:  # the calendar unreadable this time: try again next hour
                    print(f"[exams] calendar sweep failed: {e}")
            time.sleep(3600)

    threading.Thread(target=loop, name="exams", daemon=True).start()


def briefing_part() -> str:
    soon = [e for e in upcoming(3)]
    if not soon:
        return ""
    return "Exams soon: " + "; ".join(f"{e['subject']} {_spoken_day(_when(e).date())}" for e in soon) + "."


# ---- tools ----------------------------------------------------------------------------------------------

@tool("add_exam", "Save an exam so Jarvis reminds the user to revise: a week, 3 days and 1 day before, and on the "
                  "morning. 'my Statistics exam is on 20 December', 'DSA quiz next Monday at 10'. subject: the "
                  "subject only ('Statistics'); day: as said ('20 December', 'monday', '2026-12-20'); time: as said "
                  "('10 am'), empty if not said.",
      {"subject": {"type": "string"}, "day": {"type": "string"}, "time": {"type": "string"}}, ["subject", "day"],
      direct=True)
def add_exam(subject: str, day: str, time: str = "") -> str:
    from jarvis.tools.events import _parse_day
    subject = _subject(subject)
    d = _parse_day(day)
    at = datetime.combine(d, datetime.strptime(_clock(time) if time.strip() else DEFAULT_TIME, "%H:%M").time())
    if at < datetime.now():
        raise ValueError(f"{_spoken_day(d).capitalize()} has already gone by.")
    added = add(subject, at, "said")
    if not added:
        return f"You already have a {subject} exam on {_spoken_day(d)}."
    _, reminders = added
    clock = f" at {at:%-I:%M %p}".replace(":00 ", " ") if time.strip() else ""
    when = f"{subject} exam {_spoken_day(d)}{clock}"
    if not reminders:
        return f"Saved your {when}. It's too close for revision reminders."
    return f"Saved your {when}. I'll remind you to revise {reminders} time{'s' * (reminders != 1)} before it."


@tool("list_exams", "The user's upcoming exams: 'when are my exams', 'what exams do I have'.", direct=True)
def list_exams() -> str:
    exams = upcoming()
    if not exams:
        return "You have no exams saved. Say, for example, my Statistics exam is on 20 December."
    return "Your exams: " + "; ".join(f"{e['subject']} {_spoken_day(_when(e).date())}" for e in exams) + "."


@tool("what_to_revise", "What to revise today: exams in the next week, nearest first. 'what should I revise', "
                        "'what should I study today'.", direct=True)
def what_to_revise() -> str:
    soon = upcoming(7)
    if not soon:
        later = upcoming()
        if later:
            e = later[0]
            return f"Nothing is urgent. Your next exam is {e['subject']} on {_spoken_day(_when(e).date())}."
        return "You have no exams saved, so nothing is urgent."
    parts = []
    for e in soon:
        days = (_when(e).date() - date.today()).days
        parts.append(f"{e['subject']}, " + ("today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"))
    return "Revise " + parts[0] + (". Then " + "; ".join(parts[1:]) if len(parts) > 1 else "") + "."


def _remove_question(a: dict) -> str:
    subject = a.get("subject", "")
    hits = [e for e in upcoming() if _subject(subject).lower() in e["subject"].lower()]
    if not hits:
        raise LookupError(f"I don't have a {subject} exam saved.")
    e = hits[0]
    return f"Remove your {e['subject']} exam on {_spoken_day(_when(e).date())} and its revision reminders?"


@tool("remove_exam", "Remove a saved exam and its revision reminders: 'remove the Statistics exam'. subject: the "
                     "subject.",
      {"subject": {"type": "string"}}, ["subject"], action=True, confirm=_remove_question, direct=True)
def remove_exam(subject: str) -> str:
    wanted = _subject(subject).lower()
    with _lock:
        exams = load()
        hits = [e for e in exams if not e.get("removed") and wanted in e["subject"].lower()]
        if not hits:
            raise LookupError(f"I don't have a {subject} exam saved.")
        e = hits[0]
        e["removed"] = True  # kept, so the calendar sweep doesn't bring it back
        _save(exams)
    cancelled = _unschedule(e["subject"])
    return f"Removed your {e['subject']} exam and {cancelled} revision reminder{'s' * (cancelled != 1)}."
