"""Grab this deadline: with a message or page in front that says "submission due Friday 11:59 PM", "add this
deadline" finds the date, and after one yes sets two Apple Reminders: 8 PM the evening before, and 2 hours
before it's due.

The window's text is read through Accessibility (WhatsApp, browsers and most apps share it), or off a
screenshot of the front window when an app doesn't. If several deadlines show, the lowest one wins: in a chat
that's the newest message. Dates are read in code, Indian style (12/1 is 12 January).
"""

import re
from datetime import date, datetime, time as clock, timedelta

from jarvis.tools.registry import tool

KEYWORDS = re.compile(r"\b(?:due|deadline|submit|submission|submissions|by|before|last date|closes?|ends?|till|until)\b", re.I)
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?"
_DAY = r"(?:[0-3]?\d)(?:st|nd|rd|th)?"
DATE_RE = re.compile(
    rf"\b(?P<rel>today|tonight|tomorrow|tmrw|tmr|day after tomorrow)\b"
    rf"|\b(?:(?P<next>next|this|coming) )?(?P<wd>{'|'.join(WEEKDAYS)}|mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)\b"
    rf"|\b(?P<d1>{_DAY}) (?:of )?(?P<m1>{_MONTH})(?:,? (?P<y1>20\d\d))?\b"
    rf"|\b(?P<m2>{_MONTH}) (?P<d2>{_DAY})(?:,? (?P<y2>20\d\d))?\b"
    rf"|\b(?P<d3>[0-3]?\d)[/.-](?P<m3>[01]?\d)(?:[/.-](?P<y3>(?:20)?\d\d))?\b", re.I)
TIME_RE = re.compile(r"\b(?P<h>[01]?\d|2[0-3])(?:[:.](?P<mi>[0-5]\d))? ?(?P<ap>a\.?m\.?|p\.?m\.?)?(?=\W|$)"
                     r"|\b(?P<word>midnight|noon|eod|end of (?:the )?day)\b", re.I)
SHORT_WEEKDAYS = {"mon": 0, "tue": 1, "tues": 1, "wed": 2, "thu": 3, "thur": 3, "thurs": 3, "fri": 4, "sat": 5, "sun": 6}
DEFAULT_TIME = clock(23, 59)  # "due Friday" with no time: the end of that day
EVENING_BEFORE = clock(20, 0)
HOURS_BEFORE = 2

_found: dict = {}  # the deadline the question was about; the tool sets those exact reminders


def _date(m, today: date) -> date | None:
    if m["rel"]:
        rel = m["rel"].lower()
        return today + timedelta(days={"today": 0, "tonight": 0, "day after tomorrow": 2}.get(rel, 1))
    if m["wd"]:
        wd = m["wd"].lower()
        n = WEEKDAYS.index(wd) if wd in WEEKDAYS else SHORT_WEEKDAYS[wd]
        ahead = (n - today.weekday()) % 7
        if m["next"] and m["next"].lower() == "next" and ahead == 0:
            ahead = 7
        return today + timedelta(days=ahead)
    if m["d1"] or m["d2"]:
        day = int(re.sub(r"\D", "", m["d1"] or m["d2"]))
        month = MONTHS[(m["m1"] or m["m2"])[:3].lower()]
        year = int(m["y1"] or m["y2"] or today.year)
    else:
        day, month = int(m["d3"]), int(m["m3"])
        year = int(m["y3"]) if m["y3"] else today.year
        year += 2000 if year < 100 else 0
    try:
        found = date(year, month, day)
    except ValueError:
        return None
    if not (m["y1"] or m["y2"] or m["y3"]) and found < today - timedelta(days=7):
        found = found.replace(year=found.year + 1)  # "5 Jan" said in December is next January
    return found


def _time(text: str) -> clock | None:
    for m in TIME_RE.finditer(text):
        if m["word"]:
            return clock(12, 0) if m["word"].lower() == "noon" else clock(23, 59)
        if not (m["ap"] or m["mi"]):
            continue  # a bare number ("Group 3") isn't a time
        h, mi = int(m["h"]), int(m["mi"] or 0)
        ap = (m["ap"] or "").lower().replace(".", "")
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        return clock(h, mi)
    return None


def find_deadlines(text: str, now: datetime | None = None) -> list[dict]:
    """[{"title", "due"}] for each line that says when something is due, in screen order."""
    now = now or datetime.now()
    lines = [" ".join(l.split()) for l in text.splitlines() if l.strip()]
    found = []
    for i, line in enumerate(lines):
        m = DATE_RE.search(line)
        if not m or not KEYWORDS.search(line):
            continue
        day = _date(m, now.date())
        if day is None:
            continue
        due = datetime.combine(day, _time(line) or DEFAULT_TIME)
        if due < now:
            continue
        # The line itself names the task, unless it's only the date ("Due: Friday 11:59 PM").
        rest = TIME_RE.sub("", KEYWORDS.sub("", DATE_RE.sub("", line)))
        title = (line if re.search(r"[A-Za-z]{3,}", rest) or i == 0 or DATE_RE.search(lines[i - 1])
                 else lines[i - 1])
        found.append({"title": title[:90].strip(), "due": due})
    return found


def _window_text() -> str:
    """The front window's text: through Accessibility, else read off a screenshot."""
    from jarvis.tools import ui_control
    try:
        _, app = ui_control._app()
        window = ui_control._get(app, "AXFocusedWindow") or ui_control._get(app, "AXMainWindow")
        parts, stack, seen = [], [window] if window is not None else [], 0
        while stack and seen < 6000:
            element = stack.pop()
            seen += 1
            for attribute in ("AXValue", "AXDescription", "AXTitle"):
                value = ui_control._get(element, attribute)
                if isinstance(value, str) and value.strip():
                    parts.append(value.strip())
                    break
            stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
        text = "\n".join(dict.fromkeys(parts))
    except Exception as e:
        print(f"[deadlines] couldn't read the window: {e}")
        text = ""
    if len(text) < 40:
        from jarvis.tools.meetings import _screen_text
        text = _screen_text()
    return text


def _spoken(when: datetime) -> str:
    today = date.today()
    day = ("today" if when.date() == today else "tomorrow" if when.date() == today + timedelta(days=1)
           else f"{when:%A %-d %B}")
    return f"{day} at {when:%-I:%M %p}".replace(":00 ", " ")


def _reminder_times(due: datetime, now: datetime) -> list[datetime]:
    evening = datetime.combine(due.date() - timedelta(days=1), EVENING_BEFORE)
    times = [t for t in (evening, due - timedelta(hours=HOURS_BEFORE)) if t > now]
    return times or [due]


def _question(a: dict) -> str:
    found = find_deadlines(_window_text())
    if not found:
        raise LookupError("I can't see a deadline in the window in front. Open the message or page that has it.")
    pick = found[-1]
    times = _reminder_times(pick["due"], datetime.now())
    _found.clear()
    _found.update(pick, times=times)
    when = " and ".join(_spoken(t) for t in times)
    return f"Add {pick['title']}, due {_spoken(pick['due'])}? I'll remind you {when}."


@tool("add_deadline", "Find the deadline in the message or page on screen ('due Friday 11:59 PM') and set "
                      "reminders for it: the evening before and 2 hours before. For 'add this deadline', 'remind me "
                      "of this deadline', 'save this due date'.",
      {}, [], action=True, confirm=_question, direct=True, needs_accessibility=True)
def add_deadline() -> str:
    from jarvis.tools.apps import set_reminder
    if not _found:
        _question({})
    title, due = _found["title"], _found["due"]
    for t in _found["times"]:
        # The date itself, not "tomorrow": the title is read out (and shown) on a later day than it's made.
        set_reminder(f"{title} (due {due:%A %-d %B at %-I:%M %p})".replace(":00 ", " "), t.strftime("%Y-%m-%d %H:%M"))
    n = len(_found["times"])
    return f"Done: {n} reminder{'s' * (n != 1)} for {title}."
