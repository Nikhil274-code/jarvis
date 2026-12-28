"""Timers, alarms and timed reminders: when one goes off Jarvis chimes and says so, whether or not anyone has
spoken to it lately ("It's 7:10 PM. Turn off the gas."). Reminders with a time are also added to Apple
Reminders (jarvis/tools/apps.py); this is the spoken half. They don't change anything on
the Mac, so they need no yes. Saved in data/timers.json, so a restart or crash doesn't lose them;
one that came due while Jarvis was off is announced as missed when it starts again."""

import json
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from jarvis import power
from jarvis.config import ROOT
from jarvis.tools.registry import tool

ALARM_SOUND = "/System/Library/Sounds/Glass.aiff"
SAVE_FILE = ROOT / "data" / "timers.json"
_speaker = None


@dataclass
class Timer:
    label: str
    due: datetime
    cancelled: power.Signal
    text: str = ""  # alarms and reminders: what to say when it goes off ("Turn off the gas")


_timers: list[Timer] = []
_lock = threading.Lock()
_file_lock = threading.Lock()
WAIT_STEP = 60      # seconds between checks of the wall clock, which may be set; waking up ends the wait by itself
LATE_SECONDS = 120  # later than this (the Mac was asleep): said as missed, not as "It's 7:10"  # two going off in the same second both save; one shared .tmp file at a time


def configure(speaker):
    """Sets who announces timers, and restarts the ones saved before the last exit."""
    global _speaker
    _speaker = speaker
    try:
        saved = json.loads(SAVE_FILE.read_text())
    except FileNotFoundError:
        return
    except ValueError as e:  # a damaged file mustn't stop Jarvis starting; say so in the log
        print(f"[timer] couldn't read {SAVE_FILE}: {e}")
        return
    now, missed = datetime.now(), []
    for t in saved:
        due = datetime.fromisoformat(t["due"])
        if due > now:
            _start(t["label"], due, t.get("text", ""))
        else:
            missed.append((t["label"], due, t.get("text", "")))
    _save()
    if missed:
        names = " and ".join(f"at {due:%-I:%M %p}: {_sentence(text)}" if text else
                             f"your {label} went off at {due:%-I:%M %p}" for label, due, text in missed)
        threading.Thread(target=_announce, args=(f"While I was off, {names}.",), daemon=True).start()


def _save():
    SAVE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SAVE_FILE.with_suffix(".tmp")
    with _file_lock:  # the list is read inside it, so the last file written is always the latest list
        with _lock:
            data = [{"label": t.label, "due": t.due.isoformat(), "text": t.text} for t in _timers]
        tmp.write_text(json.dumps(data))
        tmp.replace(SAVE_FILE)  # never a half-written file, even on a crash


def _announce(text: str):
    for _ in range(2):
        subprocess.run(["afplay", ALARM_SOUND], check=False)
    if _speaker is None:
        print(f"[timer] {text}")
    else:
        _speaker.say(text)


def _describe(seconds: float) -> str:
    seconds = round(seconds)
    if seconds >= 3600:  # "8 hours and 26 minutes", not down to the second
        seconds = round(seconds / 60) * 60
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    parts = [f"{n} {unit}{'' if n == 1 else 's'}" for n, unit in ((h, "hour"), (m, "minute"), (s, "second")) if n]
    return " and ".join(parts) or "0 seconds"


def _sentence(text: str) -> str:
    text = text.strip().rstrip(".!")
    return text[:1].upper() + text[1:]


def _start(label: str, due: datetime, text: str = "") -> Timer:
    t = Timer(label, due, power.Signal(), text)

    def ring():
        # In short steps against the wall clock: a single long wait runs on a clock that stops while the Mac
        # sleeps, so a 7:10 PM reminder would come as late as the lid was closed.
        while (left := (due - datetime.now()).total_seconds()) > 0:
            if t.cancelled.wait(min(left, power.to_next(WAIT_STEP))):
                return
        while power.asleep():  # said into a dark wake it would be gone, and nobody would have heard it
            if t.cancelled.wait(power.to_next(WAIT_STEP)):
                return
        if t.cancelled.is_set():
            return
        late = (datetime.now() - due).total_seconds() > LATE_SECONDS
        with _lock:
            if t in _timers:
                _timers.remove(t)
        try:
            _save()
        except OSError as e:  # saying it matters more than the file; the log shows why it wasn't saved
            print(f"[timer] couldn't save {SAVE_FILE}: {e}")
        if text:
            when = f"From {due:%-I:%M %p}, while the Mac was asleep" if late else f"It's {due:%-I:%M %p}"
            _announce(f"{when}. {_sentence(text)}.")  # late after sleep: don't claim it's 7:10 when it's 8
        elif label == "alarm":
            _announce(f"It's {due:%-I:%M %p}. Your alarm." if not late else
                      f"Your {due:%-I:%M %p} alarm went off while the Mac was asleep.")
        else:
            _announce(f"Your {label} is done.")

    with _lock:
        _timers.append(t)
    threading.Thread(target=ring, name=f"timer-{label}", daemon=True).start()
    return t


@tool("set_timer", "Start a countdown timer.",
      {"minutes": {"type": "number"}, "seconds": {"type": "number"},
       "label": {"type": "string", "description": "e.g. pasta"}}, direct=True)
def set_timer(minutes: float = 0, seconds: float = 0, label: str = "") -> str:
    total = float(minutes) * 60 + float(seconds)
    if total <= 0:
        raise ValueError("Timer length must be more than zero")
    # "5 minute timer", not "5 minutes timer"
    plain = _describe(total).replace("hours", "hour").replace("minutes", "minute").replace("seconds", "second")
    name = f"{label} timer" if label else f"{plain} timer"
    _start(name, datetime.now() + timedelta(seconds=total))
    _save()
    return f"Timer set for {_describe(total)}."


@tool("set_alarm", "Set an alarm at a clock time; it rings at the next time the clock shows it.",
      {"time": {"type": "string", "description": "24-hour HH:MM, e.g. 07:00"}, "label": {"type": "string"}}, ["time"],
      direct=True)
def set_alarm(time: str, label: str = "") -> str:
    try:
        hh, mm = (int(x) for x in time.strip().split(":"))
        due = datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError as e:
        raise ValueError(f"Alarm time must be HH:MM in 24-hour form, got {time!r}") from e
    if due <= datetime.now():
        due += timedelta(days=1)
    _start(f"{label} alarm" if label else "alarm", due, label)
    _save()
    day = "today" if due.date() == datetime.now().date() else "tomorrow"
    return f"Alarm set for {due:%-I:%M %p} {day}."


@tool("list_timers", "Timers, alarms and timed reminders still to go off.", direct=True)
def list_timers() -> str:
    with _lock:
        active = sorted(_timers, key=lambda t: t.due)
    if not active:
        return "You have no timers or alarms."
    now = datetime.now()
    return " ".join(f"{_sentence(t.text)} at {t.due:%-I:%M %p}{'' if t.due.date() == now.date() else ' tomorrow'}."
                    if t.text else f"Your {t.label} has {_describe((t.due - now).total_seconds())} left."
                    for t in active)


def add_reminder(title: str, due: datetime):
    """The spoken half of a timed reminder: at that time Jarvis chimes and says it."""
    _start(f"{title} reminder", due, title)
    _save()


CLOCK_RE = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(?:([ap])\.?m\b\.?|o'?clock\b)?", re.I)


def _rings_at(due: datetime, said) -> bool:
    hour, minute, half = int(said[1]), int(said[2] or 0), (said[3] or "").lower()
    if (due.hour % 12, due.minute) != (hour % 12, minute):
        return False
    return due.hour == hour if hour > 12 else not half or (due.hour >= 12) == (half == "p")


@tool("cancel_timer", "Cancel a timer, alarm or timed spoken reminder (one from the Reminders app: finish_reminder): label is its name, its time ('7 am'), or the word timer, alarm or reminder. \"all\" cancels everything.",
      {"label": {"type": "string"}}, direct=True)
def cancel_timer(label: str = "") -> str:
    lowered = label.lower().split()
    everything = any(w in ("all", "everything") for w in lowered)
    # The model passes things like "my timer" or "alarms": reduce them to match words.
    words = [w.rstrip("s") for w in lowered if w not in ("all", "everything", "my", "the")]
    clock = CLOCK_RE.search(label)
    other = [w.rstrip("s") for w in CLOCK_RE.sub(" ", label).lower().split() if w not in ("all", "everything", "my", "the", "at", "for")]
    with _lock:
        hits = [t for t in _timers if all(w in t.label.lower() for w in words)]
        if not hits and clock:  # "my 7 am alarm": an alarm is called "alarm", its time is only in when it rings
            hits = [t for t in _timers if _rings_at(t.due, clock) and all(w in t.label.lower() for w in other)]
        if len(hits) > 1 and not everything and not words:
            # "Cancel the timer" with no label: the one timer running, not alarms and reminders too
            # (it asked "which?" with one timer, a 6 am alarm and a reminder set, 2026-12-11).
            only_timers = [t for t in hits if "timer" in t.label.lower()]
            if len(only_timers) == 1:
                hits = only_timers
        if len(hits) > 1 and not everything:
            names = " and ".join(f"your {t.label}" for t in sorted(hits, key=lambda t: t.due))
            return f"You have {names}. Which one, or all of them?"
        for t in hits:
            t.cancelled.set()
            _timers.remove(t)
    if not hits and "reminder" in words:
        from jarvis.tools.apps import finish_reminder
        return finish_reminder(" ".join(w for w in lowered if not w.startswith("reminder")))
    if not hits:
        return "There was no timer or alarm like that."
    _save()
    return f"Cancelled {len(hits)} timers and alarms." if len(hits) > 1 else f"Cancelled your {hits[0].label}."
