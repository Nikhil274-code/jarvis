"""Read and add Calendar events.

As Jarvis.app this uses EventKit (jarvis/apple_data.py): instant, and repeating events show on every
day. Run any other way, macOS refuses EventKit, so it scripts the Calendar app instead: slower (the
app opens in the background), and repeating events only show on their first day.
"""

import re
from datetime import date, datetime, time, timedelta

from jarvis import apple_data
from jarvis.tools.registry import borrowed_app, osascript, tool

# argv: year, month, day. Prints one event per line: allday<TAB>hour<TAB>minute<TAB>title
DAY_SCRIPT = """on run argv
set d0 to current date
set day of d0 to 1
set year of d0 to (item 1 of argv as integer)
set month of d0 to (item 2 of argv as integer)
set day of d0 to (item 3 of argv as integer)
set time of d0 to 0
set d1 to d0 + 1 * days
set out to ""
tell application "Calendar"
    repeat with c in calendars
        repeat with e in (every event of c whose start date < d1 and end date > d0)
            set sd to start date of e
            set out to out & (allday event of e) & tab & (hours of sd) & tab & (minutes of sd) & tab & (summary of e) & linefeed
        end repeat
    end repeat
end tell
return out
end run"""

# argv: title, year, month, day, hour, minute, minutes long
ADD_SCRIPT = """on run argv
set d0 to current date
set day of d0 to 1
set year of d0 to (item 2 of argv as integer)
set month of d0 to (item 3 of argv as integer)
set day of d0 to (item 4 of argv as integer)
set time of d0 to ((item 5 of argv as integer) * hours + (item 6 of argv as integer) * minutes)
tell application "Calendar"
    set cals to (every calendar whose writable is true)
    if cals is {} then error "There is no calendar I can add events to."
    tell (item 1 of cals) to make new event with properties {summary:(item 1 of argv), start date:d0, end date:(d0 + (item 7 of argv as integer) * minutes)}
end tell
end run"""


WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
DATE_FORMATS = ["%Y-%m-%d", "%B %d", "%d %B", "%b %d", "%d %b", "%B %d %Y", "%d %B %Y"]


def _parse_day(day: str) -> date:
    """today / tomorrow / a weekday (the next one) / 2026-12-25 / December 25 / 25 Dec."""
    today = date.today()
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", day.strip().lower().replace(",", ""))
    text = re.sub(r"^(on|this|next) ", "", text)
    named = {"today": today, "tomorrow": today + timedelta(days=1), "yesterday": today - timedelta(days=1),
             "christmas": date(today.year, 12, 25), "new year's day": date(today.year + 1, 1, 1)}
    if text in named:
        return named[text]
    if text in WEEKDAYS:
        return today + timedelta(days=(WEEKDAYS.index(text) - today.weekday()) % 7 or 7)
    for fmt in DATE_FORMATS:
        try:
            parsed = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if "%Y" not in fmt:  # no year said: the next time that date comes round
            parsed = parsed.replace(year=today.year)
            if parsed < today:
                parsed = parsed.replace(year=today.year + 1)
        return parsed
    raise ValueError(f"I couldn't understand the day {day!r}; say today, tomorrow, a weekday or a date.")


def _clock(dt: datetime) -> str:
    return dt.strftime("%-I:%M %p").replace(":00 ", " ")


def _day_name(d: date) -> str:
    return {date.today(): "today", date.today() + timedelta(days=1): "tomorrow"}.get(d, d.strftime("%A %B %-d"))


@tool("get_events", "Calendar events on a day: today, tomorrow, a weekday or a date like December 25.",
      {"day": {"type": "string"}}, direct=True)
def get_events(day: str = "today") -> str:
    d = _parse_day(day)
    if apple_data.in_app():
        events = [(allday, h, m, title.strip() or "an untitled event")
                  for allday, h, m, title in apple_data.day_events(d)]
    else:
        events = _script_day_events(d)
    events.sort(key=lambda e: (not e[0], e[1], e[2]))
    when = _day_name(d)
    if not events:
        return f"You have nothing on your calendar {when}."
    parts = [f"{title} all day" if allday else f"{title} at {_clock(datetime.combine(d, time(h, m)))}"
             for allday, h, m, title in events[:8]]
    more = f", and {len(events) - 8} more" if len(events) > 8 else ""
    count = "one event" if len(events) == 1 else f"{len(events)} events"
    return f"You have {count} {when}: {'; '.join(parts)}{more}."


def _script_day_events(d: date) -> list[tuple[bool, int, int, str]]:
    with borrowed_app("Calendar"):
        out = osascript(DAY_SCRIPT, str(d.year), str(d.month), str(d.day), timeout=30)
    events = []
    for line in out.splitlines():
        allday, hour, minute, title = (line.split("\t", 3) + ["", "", "", ""])[:4]
        events.append((allday == "true", int(hour or 0), int(minute or 0), title.strip() or "an untitled event"))
    return events


def _event_question(a: dict) -> str:
    start = datetime.combine(_parse_day(a["day"]), time.fromisoformat(a["time"]))
    return f"Add {a['title']} to your calendar {_day_name(start.date())} at {_clock(start)}?"


@tool("add_event", "Add a calendar event. time is HH:MM, 24-hour.",
      {"title": {"type": "string"}, "day": {"type": "string", "description": "today, tomorrow, weekday or date"},
       "time": {"type": "string"}, "minutes": {"type": "integer", "description": "length, default 60"}},
      ["title", "day", "time"], action=True, confirm=_event_question, direct=True)
def add_event(title: str, day: str, time: str, minutes: int = 60) -> str:
    from jarvis import journal
    from datetime import time as clock  # the parameter name hides the module-level import
    start = datetime.combine(_parse_day(day), clock.fromisoformat(time))
    journal.dispatching()
    if apple_data.in_app():
        apple_data.add_event(title, start, max(5, int(minutes)))
        return f"Added {title} to your calendar {_day_name(start.date())} at {_clock(start)}."
    with borrowed_app("Calendar"):
        osascript(ADD_SCRIPT, title, str(start.year), str(start.month), str(start.day), str(start.hour),
                  str(start.minute), str(max(5, int(minutes))), timeout=30)
    return f"Added {title} to your calendar {_day_name(start.date())} at {_clock(start)}."
