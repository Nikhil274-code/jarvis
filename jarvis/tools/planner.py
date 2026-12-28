"""The week ahead: "add this to my calendar" turns a plan on screen ("party at Advik's, Saturday 8 PM" in a WhatsApp
chat, a class change in an email) into a Calendar event after one yes, and "what's due this week?" lists saved
deadlines, reminders and calendar events together, most urgent first.

Dates and times are read by the same code as "add this deadline" (jarvis/tools/deadlines.py).
"""

import re
from datetime import date, datetime, time, timedelta

from jarvis.tools.registry import borrowed_app, osascript, tool

EVENT_MINUTES = 60
_found: dict = {}  # the event the yes question was about; the tool adds exactly that
# Words that make a bare "at 8" the evening.
EVENING = re.compile(r"\b(?:party|dinner|drinks|night|tonight|movie|show|concert|match|evening|celebration|birthday)\b", re.I)
RANGE_RE = re.compile(r"\b(?P<h1>[01]?\d)(?:[:.](?P<m1>[0-5]\d))?\s*(?P<a1>am|pm)?\s*(?:-|–|to|till|until)\s*"
                      r"(?P<h2>[01]?\d)(?:[:.](?P<m2>[0-5]\d))?\s*(?P<a2>am|pm)\b", re.I)
AT_TIME_RE = re.compile(r"(?:\bat|@|\bfrom|\bby)\s*(?P<h>[01]?\d)(?:[:.](?P<mi>[0-5]\d))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?\b"
                        r"|\b(?P<h2>[01]?\d)(?:[:.](?P<mi2>[0-5]\d))?\s*(?P<ap2>a\.?m\.?|p\.?m\.?)?", re.I)
DEADLINE_WORDS = re.compile(r"\b(?:due|deadline|submit|submission|last date)\b", re.I)


def _hour(h: int, ap: str, line: str) -> int:
    ap = ap.lower().replace(".", "")[:1]
    if ap == "p":
        return h % 12 + 12
    if ap == "a":
        return h % 12
    if h == 12 or h >= 13:
        return h
    if h <= 6 or EVENING.search(line):
        return h % 12 + 12  # "at 4", or "party at 8": afternoon or evening
    return h


def _event_time(line: str, near: int) -> tuple[time, int] | None:
    """(start, minutes) from the line, using the time closest to where the day is named. A message's own
    sent-time ("9:41 PM" at the end of a chat line) is further away than the time of the plan."""
    if m := RANGE_RE.search(line):
        h1, h2 = int(m["h1"]), int(m["h2"])
        start = time(_hour(h1, m["a1"] or m["a2"], line), int(m["m1"] or 0))
        end = time(_hour(h2, m["a2"], line), int(m["m2"] or 0))
        minutes = (datetime.combine(date.today(), end) - datetime.combine(date.today(), start)).seconds // 60
        return start, minutes or EVENT_MINUTES
    best = None
    for m in AT_TIME_RE.finditer(line):
        h, mi, ap = (m["h"], m["mi"], m["ap"]) if m["h"] else (m["h2"], m["mi2"], m["ap2"])
        if not (ap or mi or m["h"]):
            continue
        distance = abs(m.start() - near)
        if best is None or distance < best[0]:
            best = (distance, time(_hour(int(h), ap or "", line), int(mi or 0)))
    return (best[1], EVENT_MINUTES) if best else None


def _title(line: str) -> str:
    from jarvis.tools.deadlines import DATE_RE
    text = DATE_RE.sub(" ", RANGE_RE.sub(" ", line))  # the range first: "2-4 pm" also reads as a date
    text = AT_TIME_RE.sub(lambda m: m[0] if not (m["ap"] or m["mi"] or m["h"] or m["ap2"] or m["mi2"]) else " ", text)
    text = re.sub(r"\b(?:on|at|to|from|this|next)\s+(?=(?:on|at|to|in|from)\b|[,.!?]|$)", " ", text, flags=re.I)
    text = re.sub(r"\b(?:on|this|next|coming|from|till|until|by|is|it's|its)\s*(?=[,.!]|$)", " ", text, flags=re.I)
    text = re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", text)).strip(" ,.-–:!?")
    text = re.sub(r"\s+(?:on|at|this|next|from|to)$", "", text, flags=re.I)
    return text[:80]


def find_events(text: str, now: datetime | None = None) -> list[dict]:
    """[{"title", "start", "minutes"}] for lines that name a day and a time, in screen order."""
    from jarvis.tools.deadlines import DATE_RE, _date
    now = now or datetime.now()
    found = []
    lines = [" ".join(l.split()) for l in text.splitlines() if l.strip()]
    for i, line in enumerate(lines):
        m = DATE_RE.search(RANGE_RE.sub(lambda r: " " * len(r[0]), line))
        if not m or DEADLINE_WORDS.search(line) or not (day := _date(m, now.date())):
            continue  # deadlines are "add this deadline"
        timing = _event_time(line, m.start())
        if not timing:
            continue
        start = datetime.combine(day, timing[0])
        if start < now - timedelta(hours=1):
            continue
        title = _title(line)
        if len(title) < 4 and i > 0:  # "Saturday 8 PM" on its own line: the line before says what
            title = _title(lines[i - 1])
        found.append({"title": title if len(title) >= 4 else "Event", "start": start, "minutes": timing[1]})
    return found


def _spoken(when: datetime) -> str:
    from jarvis.tools.events import _clock, _day_name
    return f"{_day_name(when.date())} at {_clock(when)}"


def _event_question(a: dict) -> str:
    from jarvis.tools.deadlines import _window_text
    found = find_events(_window_text())
    if not found:
        raise LookupError("I can't see a day and time in the window in front. Open the message that has the plan.")
    pick = found[-1]  # the newest message in a chat is the lowest
    _found.clear()
    _found.update(pick)
    length = f", for {pick['minutes'] // 60} hours" if pick["minutes"] >= 120 else ""
    return f"Add {pick['title']} to your calendar {_spoken(pick['start'])}{length}?"


@tool("add_screen_event", "Add the plan in the message or page on screen to the calendar: 'party at Advik's, Saturday "
                          "8 PM'. For 'add this to my calendar', 'put this in my calendar', 'save this event'.",
      {}, [], action=True, confirm=_event_question, direct=True, needs_accessibility=True)
def add_screen_event() -> str:
    from jarvis import apple_data
    from jarvis.tools import events
    if not _found:
        _event_question({})
    title, start, minutes = _found["title"], _found["start"], _found["minutes"]
    if apple_data.in_app():
        apple_data.add_event(title, start, minutes)
    else:
        events.add_event(title, f"{start:%Y-%m-%d}", f"{start:%H:%M}", minutes)
    return f"Added {title} to your calendar {_spoken(start)}."


# ---- what's due -----------------------------------------------------------------------------------------

DUE_TITLE_RE = re.compile(r"^(?P<what>.+?) \(due (?P<when>[^)]+)\)$")


def _reminders_until(cutoff: datetime) -> list[tuple[datetime, str]]:
    """Unfinished Apple Reminders due before cutoff, overdue ones included."""
    from jarvis import apple_data
    if apple_data.reminders_allowed():
        return apple_data.reminders_until(cutoff)
    # Without Reminders access, scripting is the only way in; it starts the app, so close it again after.
    with borrowed_app("Reminders"):
        out = osascript('''on run argv
set cutoff to (current date) + (item 1 of argv as integer)
set found to {}
tell application "Reminders"
    repeat with r in (reminders whose completed is false)
        set d to due date of r
        if d is not missing value and d ≤ cutoff then set end of found to (name of r) & "|" & ((year of d) as text) & "-" & ((month of d as integer) as text) & "-" & ((day of d) as text) & " " & ((hours of d) as text) & ":" & ((minutes of d) as text)
    end repeat
end tell
set AppleScript's text item delimiters to linefeed
return found as text
end run''', str(int((cutoff - datetime.now()).total_seconds())), timeout=40)
    items = []
    for line in filter(None, out.splitlines()):
        name, _, when = line.rpartition("|")
        items.append((datetime.strptime(when, "%Y-%m-%d %H:%M"), name.strip()))
    return items


def _week_events(days: int) -> list[tuple[datetime, str, bool]]:
    from jarvis import apple_data
    from jarvis.tools import events
    found = []
    for n in range(days):
        d = date.today() + timedelta(days=n)
        rows = apple_data.day_events(d) if apple_data.in_app() else events._script_day_events(d)
        for allday, h, m, title in rows:
            found.append((datetime.combine(d, time(h, m)), title.strip() or "an untitled event", bool(allday)))
    return found


def week_items(days: int = 7) -> list[dict]:
    """Everything due or on in the next `days` days, soonest first: {"when", "what", "kind", "allday"}."""
    now = datetime.now()
    items, seen = [], set()
    for when, name in _reminders_until(now + timedelta(days=days)):
        # "add this deadline" made two reminders per deadline ("X (due Friday 11 December at 11:59 PM)"):
        # one line each, at the deadline itself.
        if m := DUE_TITLE_RE.match(name):
            what = m["what"]
            try:
                due = datetime.strptime(f"{m['when'].replace(' at ', ' ')} {now.year}", "%A %d %B %I:%M %p %Y")
            except ValueError:
                try:
                    due = datetime.strptime(f"{m['when'].replace(' at ', ' ')} {now.year}", "%A %d %B %I %p %Y")
                except ValueError:
                    due = when
            if due < now - timedelta(days=60):
                due = due.replace(year=due.year + 1)
            key = ("deadline", what.lower())
            if key in seen:
                continue
            seen.add(key)
            items.append({"when": due, "what": f"{what}, due", "kind": "deadline", "allday": False})
        else:
            items.append({"when": when, "what": name, "kind": "reminder", "allday": False})
    try:
        for when, title, allday in _week_events(days):
            items.append({"when": when, "what": title, "kind": "event", "allday": allday})
    except PermissionError as e:
        print(f"[planner] calendar: {e}")
    return sorted(items, key=lambda i: i["when"])


def _day_label(d: date) -> str:
    today = date.today()
    if d < today:
        return "Overdue"
    return {today: "Today", today + timedelta(days=1): "Tomorrow"}.get(d, f"{d:%A}" if (d - today).days < 7
                                                                          else f"{d:%A %-d %B}")


@tool("whats_due", "Everything due or on this week, soonest first: saved deadlines, reminders and calendar events. "
                   "For 'what's due this week', 'what do I have coming up', 'what's on my plate'. days: how far "
                   "ahead, default 7.",
      {"days": {"type": "integer"}}, [], direct=True)
def whats_due(days: int = 7) -> str:
    from jarvis.tools.events import _clock
    days = max(1, min(int(days or 7), 31))
    items = week_items(days)
    if not items:
        return f"Nothing is due or on your calendar in the next {days} days."
    groups: dict[str, list[str]] = {}
    for i in items:
        label = _day_label(i["when"].date())
        if label == "Overdue":
            say = f"{i['what']} (since {i['when']:%A})"
        elif i["allday"]:
            say = f"{i['what']}, all day"
        else:
            say = f"{i['what']} {_clock(i['when'])}" if i["kind"] == "deadline" else f"{i['what']} at {_clock(i['when'])}"
        groups.setdefault(label, []).append(say)
    parts = [f"{label}: {'; '.join(things[:5])}" + (f", and {len(things) - 5} more" if len(things) > 5 else "")
             for label, things in groups.items()]
    return ". ".join(parts) + "."
