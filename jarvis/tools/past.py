"""Memory across days: "what did we work out about the EV last week?" searches every day log
(data/days/*.jsonl), not just today's, which the model already sees.

The search is plain word matching in code: instant, and nothing is sent anywhere. The best few
exchanges go back to the model, which answers from them.
"""

import json
import re
from datetime import date, datetime, timedelta

from jarvis.day_log import DEFAULT_DIR
from jarvis.tools.registry import tool

MAX_HITS = 6
HIT_CHARS = 300
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
# Words every exchange has; matching on them would rank by length, not by topic.
FILLER = set("""a an the and or but so to of in on at for with about from by is are was were be been it its it's
this that these those i i'm me my we our you your he she they them his her what what's which who how when where why
do does did done can could would will should shall may might just also very really like okay ok yes no not please
jarvis tell said say ask asked talk talked talking told know remember last week yesterday day days ago earlier before
again then there here have has had get got let let's one thing things
first last latest previous next second third earlier later once""".split())  # where in the talk, not what it was about: "what did I search for first?"


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in FILLER and len(w) > 1}


def _matches(query: set[str], have: set[str]) -> int:
    """Query words found, counting "charging" for "charge" and "kilometers" for "kilometer"."""
    return sum(1 for q in query if q in have or (len(q) >= 4 and any(h.startswith(q[:5]) for h in have)))


def _days_wanted(when: str) -> tuple[date, date] | None:
    """(first, last) day to search, or None for any day. Only looks back: "Friday" is the last one."""
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", when.strip().lower().replace(",", ""))
    text = re.sub(r"^(on|last|this|the) ", "", text) if text not in ("last week", "last month") else text
    today = date.today()
    if not text or text in ("any", "anytime", "ever", "before"):
        return None
    if text == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if text in ("day before yesterday", "the day before yesterday"):
        return today - timedelta(days=2), today - timedelta(days=2)
    if text in ("last week", "week", "past week", "this week"):
        return today - timedelta(days=7), today
    if text in ("last month", "month", "past month"):
        return today - timedelta(days=31), today
    if m := re.fullmatch(r"(\d+|a|one|two|three|four|five|six|seven) (day|week)s? ago", text):
        n = {"a": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}.get(m[1]) or int(m[1])
        back = n * (7 if m[2] == "week" else 1)
        day = today - timedelta(days=back)
        return (day - timedelta(days=3), day + timedelta(days=3)) if m[2] == "week" else (day, day)
    if text in WEEKDAYS:
        day = today - timedelta(days=(today.weekday() - WEEKDAYS.index(text)) % 7 or 7)
        return day, day
    for fmt in ("%Y-%m-%d", "%B %d", "%d %B", "%b %d", "%d %b", "%B %d %Y", "%d %B %Y"):
        try:
            day = datetime.strptime(text, fmt).date()
        except ValueError:
            continue
        if "%Y" not in fmt:
            day = day.replace(year=today.year)
            if day > today:
                day = day.replace(year=today.year - 1)
        return day, day
    return None  # a phrase this doesn't know: search every day rather than none


def _entries(folder=DEFAULT_DIR):
    for path in sorted(folder.glob("*.jsonl")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if (e.get("you") or "").strip():
                yield day, e


def _day_label(day: date) -> str:
    delta = (date.today() - day).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    return f"{day:%A %-d %B}"


def _cut(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= HIT_CHARS else text[:HIT_CHARS - 1].rstrip() + "…"


def search(about: str, when: str = "", folder=DEFAULT_DIR) -> list[tuple[date, dict]]:
    query, span = _words(about), _days_wanted(when)
    scored = []
    for n, (day, e) in enumerate(_entries(folder)):
        if span and not span[0] <= day <= span[1]:
            continue
        have = _words(f"{e.get('you', '')} {e.get('jarvis', '')}")
        score = _matches(query, have) if query else 1
        if score:
            scored.append((score, n, day, e))
    # Most words matched first; among equals, the most recent.
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    best = sorted(scored[:MAX_HITS], key=lambda s: s[1])  # back in the order they were said
    return [(day, e) for _, _, day, e in best]


@tool("search_past", "Look up what the user and Jarvis said to each other on earlier days (never what another person said or wrote: that is catch_up_chat), e.g. 'what did we work out about "
                     "the EV last week', 'which flights did you find yesterday', 'what did I tell you about Lodha'. "
                     "about: the topic in a few words. when: yesterday, last week, a weekday, a date, or empty.",
      {"about": {"type": "string"}, "when": {"type": "string"}}, [])
def search_past(about: str = "", when: str = "") -> str:
    hits = search(about, when)
    if not hits:
        span = f" {when.strip()}" if when.strip() else ""
        return f"Nothing{f' about {about}' if about.strip() else ''} came up in our earlier conversations{span}."
    lines = [f"{_day_label(day)} at {e.get('time', '?')}: the user said \"{_cut(e['you'])}\"; "
             f"Jarvis answered \"{_cut(e.get('jarvis', ''))}\"" for day, e in hits]
    return ("Earlier conversations about " + about + " (answer from these; say which day):\n" + "\n".join(lines))
