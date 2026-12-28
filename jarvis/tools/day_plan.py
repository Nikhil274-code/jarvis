"""Plan my evening: free time from the calendar, filled with what's due and the exams coming, in code so the times are
right (the user, 2026-12-14). "Plan my evening: finish the report, revise DSA" uses those instead. "Add that to my
calendar" then puts the blocks in, after one yes.
"""

import re
import time as timer
from datetime import date, datetime, time, timedelta

from jarvis.tools.registry import tool, ToolResult

BLOCK, BREAK = timedelta(minutes=50), timedelta(minutes=10)
MAX_BLOCKS = 5
DINNER = (time(20, 0), time(20, 45))  # kept free when the plan runs across it
WINDOWS = {"evening": (time(17, 0), time(23, 0)), "morning": (time(8, 0), time(12, 30)), "afternoon": (time(12, 30), time(18, 0)),
           "day": (time(9, 0), time(22, 0))}
KEEP_SECONDS = 900
_last: dict = {"blocks": [], "at": 0.0}


def window(when: str, now: datetime) -> tuple[datetime, datetime]:
    text = (when or "evening").lower()
    day = now.date() + timedelta(days=1 if "tomorrow" in text else 0)
    part = next((p for p in ("morning", "afternoon", "evening") if p in text), "evening" if "night" in text else "day" if "day" in text or "tomorrow" in text else "evening")
    start, end = (datetime.combine(day, t) for t in WINDOWS[part])
    if start < now:  # from the next five minutes on
        start = now.replace(second=0, microsecond=0) + timedelta(minutes=5 - now.minute % 5)
    return start, end


def gaps(start: datetime, end: datetime, busy: list[tuple[datetime, datetime]]) -> list[tuple[datetime, datetime]]:
    """The free stretches of at least one block."""
    out, at = [], start
    for a, b in sorted(busy):
        if a - at >= BLOCK:
            out.append((at, min(a, end)))
        at = max(at, b)
    if end - at >= BLOCK:
        out.append((at, end))
    return [(a, b) for a, b in out if b - a >= BLOCK]


def fill(free: list[tuple[datetime, datetime]], tasks: list[str]) -> list[tuple[datetime, str]]:
    """Blocks in order: each task once, then the first ones again (the most urgent get the most time)."""
    slots = []
    for a, b in free:
        while a + BLOCK <= b:
            slots.append(a)
            a += BLOCK + BREAK
    wanted = min(len(slots), MAX_BLOCKS, 2 * len(tasks))
    order = (tasks + tasks)[:wanted]
    order.sort(key=tasks.index)  # both blocks of one task together
    return list(zip(slots, order))


def split_tasks(text: str) -> list[str]:
    parts = re.split(r"\s*(?:,|;|\n|\band then\b|\bthen\b|\band\b(?= (?:do|finish|revise|study|write|read|work|complete|start|go|call|make|prepare|practi[cs]e|solve)\b))\s*", text or "")
    return [p.strip(" .-")[:60] for p in parts if len(p.strip(" .-")) > 2][:MAX_BLOCKS]


def _due_tasks(now: datetime) -> list[str]:
    from jarvis.tools import exams
    from jarvis.tools.planner import week_items
    found = [(exams._when(e), f"revise {e['subject']}") for e in exams.upcoming(5)]
    found += [(i["when"], i["what"].removesuffix(", due")) for i in week_items(4) if i["kind"] == "deadline" and i["when"] > now]
    return [what for _, what in sorted(found)][:MAX_BLOCKS]


def _busy(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    from jarvis import apple_data
    midnight = datetime.combine(start.date(), time(0, 0))
    return [(e["start"], e["end"]) for e in apple_data.events_between(midnight, end) if e["end"] > start]


def _clock(t: datetime) -> str:
    return f"{t:%-I:%M %p}".replace(":00 ", " ")


@tool("plan_day", "Plan the user's evening (or morning, afternoon, day, tomorrow) around their calendar: 'plan my evening', "
                  "'when should I do this tonight'. when: 'evening', 'tomorrow morning'... tasks: what to fit in, separated by "
                  "commas; empty to use their deadlines and exams.",
      {"when": {"type": "string"}, "tasks": {"type": "string"}}, [], direct=True)
def plan_day(when: str = "", tasks: str = "") -> str:
    _last.clear()
    _last.update(blocks=[], at=0.0, undo=[])
    now = datetime.now()
    start, end = window(when, now)
    label = "tomorrow" if start.date() > now.date() else "tonight" if start.hour >= 17 else "today"
    if end - start < BLOCK:
        return "There isn't enough of it left to plan. Want me to plan tomorrow instead?"
    wanted = split_tasks(tasks) or _due_tasks(now)
    if not wanted:
        return f"Nothing's due and no exams are close, so you're free {label}. Tell me what you want to get done and I'll fit it in."
    dinner = tuple(datetime.combine(start.date(), t) for t in DINNER)
    note = ""
    try:
        busy = _busy(start, end)
    except PermissionError:
        busy, note = [], " I couldn't see your calendar, so check it doesn't clash."
    blocks = fill(gaps(start, end, busy + [dinner]), wanted)
    if not blocks:
        return f"Your calendar has no free hour {label}."
    _last.update(blocks=blocks, at=timer.monotonic(), tasks=wanted, when=when)
    return describe_blocks(blocks, wanted, label, note)


def describe_blocks(blocks, wanted, label, note=""):
    lines, i = [], 0
    while i < len(blocks):  # two blocks of the same thing in a row are said once
        j = i
        while j + 1 < len(blocks) and blocks[j + 1][1] == blocks[i][1] and blocks[j + 1][0] - blocks[j][0] == BLOCK + BREAK:
            j += 1
        lines.append(f"{_clock(blocks[i][0])} to {_clock(blocks[j][0] + BLOCK)}, {blocks[i][1]}")
        i = j + 1
    left = [t for t in wanted if t not in {w for _, w in blocks}]
    more = f" No room for {', '.join(left)}." if left else ""
    return f"Here's {label}. {'. '.join(lines)}.{more}{note} Say add that plan to my calendar to keep it."


def edit_plan(s):
    """Rebuild a proposal against the latest calendar. Never edit saved events."""
    m = re.fullmatch(r"(?:move|shift|change) (?:the |my |that )?plan to (tomorrow(?: morning| afternoon| evening)?|tonight|this evening|this afternoon)|"
                     r"add (.+?) to (?:that|my|the) plan|(?:drop|remove) (.+?) from (?:that|my|the) plan|"
                     r"(undo (?:the |that |last )?plan change|discard (?:that|my|the) plan|review (?:that|my|the) plan)", s, re.I)
    if not m:
        return
    if not _last["blocks"] or timer.monotonic() - _last["at"] > KEEP_SECONDS:
        return "I don't have a recent plan to edit."
    if s.lower().startswith("discard"):
        _last["blocks"] = []
        return "Discarded the proposed plan."
    if s.lower().startswith("review"):
        return describe_blocks(_last["blocks"], _last["tasks"], _last["when"] or "the plan")
    if _last.get("saving"):
        return "Some blocks may be on the calendar. Please check them before making a new plan."
    when, tasks = _last["when"], _last["tasks"][:]
    history = _last["undo"][:]
    if m[1]:
        when = "evening" if m[1].lower() == "tonight" else m[1]
    elif m[2]:
        if len(tasks) >= MAX_BLOCKS:
            return "The plan is full. Remove a task first."
        tasks.append(m[2])
    elif m[3]:
        matches = [task for task in tasks if m[3].casefold() in task.casefold()]
        if len(matches) != 1:
            return "Name one specific task to remove."
        tasks.remove(matches[0])
        if not tasks:
            return "That's the only task. Say discard my plan to remove it."
    else:
        if not history:
            return "No earlier plan change."
        when, tasks = history.pop()
    if not m[4]:
        history.append((_last["when"], _last["tasks"]))
    previous = _last.copy()
    try:
        answer = plan_day(when, ", ".join(tasks))
        if _last["blocks"]:
            _last["undo"] = history[-8:]
            return answer
        return answer + " I've kept your previous plan."
    finally:
        if not _last["blocks"]:
            _last.update(previous)


def _question(a: dict) -> str:
    if not _last["blocks"] or timer.monotonic() - _last["at"] > KEEP_SECONDS:
        raise LookupError("There's no plan to add yet. Say plan my evening first.")
    n = len(_last["blocks"])
    return f"Add {n} block{'s' * (n != 1)} to your calendar, from {_clock(_last['blocks'][0][0])}?"


@tool("add_day_plan", "Put the plan just made by plan_day into the calendar: 'add that plan to my calendar'.", action=True, confirm=_question, direct=True)
def add_day_plan() -> ToolResult:
    from jarvis.tools import events
    _question({})
    from jarvis import apple_data
    _last["saving"] = True
    blocks = _last["blocks"]
    total = len(blocks)
    while blocks:
        at, what = blocks[0]
        title = what[:1].upper() + what[1:]
        try:
            current = apple_data.events_between(at - timedelta(days=1), at + BLOCK)
            if any(e["title"] == title and e["start"] == at and e["end"] == at + BLOCK for e in current):
                blocks.pop(0)
                continue
            if at < datetime.now() or any(e["start"] < at+BLOCK and e["end"] > at for e in current):
                raise LookupError("That time is no longer free.")
            events.add_event(title, f"{at:%Y-%m-%d}", f"{at:%H:%M}", int(BLOCK.total_seconds() // 60))
            if not any(e["title"] == title and e["start"] == at and e["end"] == at + BLOCK
                       for e in apple_data.events_between(at, at + BLOCK)):
                raise LookupError("Calendar hasn't confirmed the save.")
        except Exception as exc:
            print(f"[plan] {exc}")
            message = (f"Verified {total-len(blocks)} of {total} blocks. Check {_clock(at)}. "
                       "Say add that plan to my calendar to retry the remaining blocks.")
            return ToolResult(message, spoken=message, failed=True, status="partial" if total > len(blocks) else "blocked")
        blocks.pop(0)
    return ToolResult(f"Verified {total} blocks on your calendar.", status="verified")
