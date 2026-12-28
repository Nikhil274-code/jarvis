"""Daily briefing: weather, today's calendar, reminders due today and watched prices, in a few spoken sentences.
Given once a day after the first request answered (jarvis/main.py), or whenever asked."""

from datetime import date, datetime

from jarvis.config import ROOT
from jarvis.tools.registry import osascript, tool

BRIEFED_FILE = ROOT / "data" / "briefed_on.txt"  # the date of the last automatic briefing


def _greeting(now: datetime) -> str:
    return "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"


def _reminders_due_today() -> list[str]:
    """Unfinished reminders due by the end of today, overdue included, as "title at 6 PM"."""
    from jarvis.tools.planner import _reminders_until
    items = []
    for due, name in _reminders_until(datetime.combine(date.today(), datetime.max.time())):
        if due.date() < date.today():
            items.append(f"{name} (overdue since {due:%-d %B})")
        else:
            items.append(f"{name} at {due:%-I:%M %p}")
    return items


@tool("daily_briefing", "A short summary of today: weather, calendar events, reminders due, watched prices and stocks. "
                        "For good morning, brief me, what's my day like.", direct=True)
def daily_briefing() -> str:
    from jarvis.tools.events import get_events
    from jarvis.tools.web import get_weather
    now = datetime.now()
    mark_given()  # asked for it: no automatic one on top today
    parts = [f"{_greeting(now)}."]
    # Each part is optional: no network, or no Calendar or Reminders access, must not cancel the rest.
    for label, fetch in (("weather", lambda: get_weather("", "today")),
                         ("calendar", lambda: get_events("today"))):
        try:
            parts.append(fetch())
        except Exception as e:
            print(f"[briefing] {label} failed: {e}")
    try:
        due = _reminders_due_today()
        if due:
            parts.append(f"Reminders due: {'; '.join(due[:5])}.")
    except Exception as e:
        print(f"[briefing] reminders failed: {e}")
    try:
        # Deadlines later this week (today's are in the reminders above).
        from jarvis.tools import planner
        coming = [i for i in planner.week_items(7) if i["kind"] == "deadline" and i["when"].date() > now.date()]
        if coming:
            parts.append("Coming up: " + "; ".join(f"{i['what'].removesuffix(', due')} on {i['when']:%A}"
                                                    for i in coming[:3]) + ".")
    except Exception as e:
        print(f"[briefing] deadlines failed: {e}")
    try:
        from jarvis.tools import exams
        if line := exams.briefing_part():
            parts.append(line)
    except Exception as e:
        print(f"[briefing] exams failed: {e}")
    try:
        from jarvis.tools import prices
        if line := prices.briefing_part():
            parts.append(line)
    except Exception as e:
        print(f"[briefing] prices failed: {e}")
    try:
        from jarvis.tools import stocks
        if line := stocks.briefing_part():
            parts.append(line)
    except Exception as e:
        print(f"[briefing] stocks failed: {e}")
    try:
        from jarvis import self_test
        if line := self_test.briefing_part():
            parts.append(line)
    except Exception as e:
        print(f"[briefing] self-test note failed: {e}")
    return " ".join(parts)


def due_today() -> bool:
    """True if today's automatic briefing hasn't been given yet."""
    try:
        return BRIEFED_FILE.read_text().strip() != date.today().isoformat()
    except FileNotFoundError:
        return True


def mark_given():
    BRIEFED_FILE.parent.mkdir(parents=True, exist_ok=True)
    BRIEFED_FILE.write_text(date.today().isoformat())
