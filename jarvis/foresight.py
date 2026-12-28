"""Speaking up at the right time (the user, 2026-12-14): what's coming up, how free you are, what you're doing and the
battery, looked at together. "Statistics exam in 2 days, and you're free until 6" instead of separate reminders.

think() is plain code over plain data, so it can be checked without a calendar. jarvis/notices.py says the result at a
pause. It stays rare on purpose: at most PER_DAY a day, GAP apart, each thing once, and "don't tell me about that"
stops that kind for good.
"""

import json
import re
import time
from datetime import date, datetime, time as clock, timedelta

from jarvis.config import ROOT

PATH = ROOT / "data" / "foresight.json"
PER_DAY = 3
GAP = 90 * 60
MUTE_SECONDS = 600     # "don't tell me about that" is about a notice this recent
DRIFT_MINUTES = 40     # on a distracting site today before a close exam is mentioned
FREE_MINUTES = 60
LOW_FOR_MEETING = 35   # percent

MUTE_RE = re.compile(r"^\W*(?:(?:hey|ok|okay|please|jarvis)\W+)*(?:don'?t|do not|stop) (?:tell(?:ing)?|remind(?:ing)?|bother(?:ing)?|"
                     r"nag(?:ging)?|warn(?:ing)?) me (?:about|with|of) (?:that|this|these|those|such things|things like that|it)"
                     r"(?: (?:again|any ?more))?\W*$", re.I)
KINDS = {"tomorrow": "what's coming tomorrow", "drift": "exams and deadlines while you're on other things",
         "charge": "charging before a class or meeting", "busy": "busy weeks"}


def _clock(t: datetime) -> str:
    return f"{t:%-I:%M %p}".replace(":00 ", " ")


def _day(d: date, today: date) -> str:
    n = (d - today).days
    return "today" if n == 0 else "tomorrow" if n == 1 else f"in {n} days"


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def free_until(now: datetime, events: list[dict]) -> datetime | None:
    """When the free time you're in ends, or None in the middle of something. Nothing on: 11 pm."""
    if any(e["start"] <= now < e["end"] for e in events):
        return None
    end = datetime.combine(now.date(), clock(23, 0))
    return min([e["start"] for e in events if e["start"] > now] + [end])


def think(now: datetime, events: list[dict], due: list[dict], battery: tuple[int, bool] | None = None,
          distracted: tuple[str, int] | None = None, studying: bool = False) -> list[dict]:
    """What's worth saying now, most useful first: {"kind", "key", "text"}.
    events: {"title", "start", "end"}; due: {"what", "when", "exam"}, exams and deadlines;
    distracted: (site in front, minutes on it today)."""
    out, today = [], now.date()
    due = sorted((d for d in due if d["when"] > now), key=lambda d: d["when"])
    name = lambda d: f"{d['what']} exam" if d["exam"] else d["what"]  # noqa: E731

    soon = next((e for e in sorted(events, key=lambda e: e["start"]) if timedelta(0) < e["start"] - now <= timedelta(minutes=90)), None)
    if soon and battery and not battery[1] and battery[0] <= LOW_FOR_MEETING:
        out.append({"kind": "charge", "key": f"charge-{soon['title']}-{soon['start']:%m%d%H%M}",
                    "text": f"{soon['title']} is at {_clock(soon['start'])} and the Mac's at {battery[0]} percent. Worth charging now."})

    close = [d for d in due if d["when"] - now <= timedelta(hours=72)]
    free = free_until(now, events)
    if close and distracted and distracted[1] >= DRIFT_MINUTES and not studying and free and free - now >= timedelta(minutes=FREE_MINUTES):
        d = close[0]
        out.append({"kind": "drift", "key": f"drift-{d['what']}-{today}",
                    "text": f"{name(d)} {'is' if d['exam'] else 'is due'} {_day(d['when'].date(), today)}, and you've had {distracted[1]} minutes of "
                            f"{distracted[0]}. You're free until {_clock(free)}. Say start studying and I'll keep you off it."})

    if 18 <= now.hour < 22:
        morrow = today + timedelta(days=1)
        parts = [f"{name(d)} {'at' if d['exam'] else 'due by'} {_clock(d['when'])}" for d in due if d["when"].date() == morrow]
        early = [e for e in events if e["start"].date() == morrow and e["start"].hour < 11]
        if early and not any(early[0]["title"].lower() in p.lower() or p.split()[0].lower() in early[0]["title"].lower() for p in parts):
            parts.append(f"{early[0]['title']} at {_clock(early[0]['start'])}")
        if parts:
            work = any(d["when"].date() == morrow for d in due)
            tail = " Say plan my evening and I'll fit it in." if work and free and free - now >= timedelta(minutes=FREE_MINUTES) else ""
            out.append({"kind": "tomorrow", "key": f"tomorrow-{morrow}", "text": f"Tomorrow you have {_and(parts[:3])}.{tail}"})

    week = [d for d in due if d["when"] - now <= timedelta(days=5)]
    if len(week) >= 3 and 8 <= now.hour < 20:
        out.append({"kind": "busy", "key": f"busy-{week[0]['what']}-{week[0]['when'].date()}",
                    "text": f"Busy stretch: {_and([name(d) + ' ' + _day(d['when'].date(), today) for d in week[:4]])}. "
                            f"I'd start with {name(week[0])}."})
    return out


# ---- what was said, so it stays rare ---------------------------------------------------------------------

def _state() -> dict:
    try:
        return json.loads(PATH.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(state: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(state, indent=1, ensure_ascii=False))


def pick(found: list[dict], now: datetime) -> dict | None:
    """The one to say now, if any, noted as said."""
    state = _state()
    told = [t for t in state.get("told", []) if now.timestamp() - t["at"] < 14 * 86400]
    today = [t for t in told if datetime.fromtimestamp(t["at"]).date() == now.date()]
    if len(today) >= PER_DAY or any(now.timestamp() - t["at"] < GAP for t in told):
        return None
    keys = {t["key"] for t in told}
    best = next((f for f in found if f["key"] not in keys and f["kind"] not in state.get("muted", [])), None)
    if best:
        _save({**state, "told": told + [{"key": best["key"], "kind": best["kind"], "at": now.timestamp()}]})
    return best


def handle_command(text: str) -> str | None:
    """ "Don't tell me about that" just after a notice."""
    if not MUTE_RE.match(text):
        return None
    state = _state()
    last = (state.get("told") or [None])[-1]
    if not last or time.time() - last["at"] > MUTE_SECONDS:
        return None
    _save({**state, "muted": sorted({*state.get("muted", []), last["kind"]})})
    return f"Okay, I won't bring up {KINDS[last['kind']]} again."


def look(now: datetime) -> dict | None:
    """think() over the real calendar, reminders, exams, battery and the app in front."""
    from jarvis import apple_data, notices, study
    from jarvis.tools import activity, exams
    from jarvis.tools.planner import week_items
    if activity._away():
        return None
    events = apple_data.events_between(datetime.combine(now.date(), clock(0, 0)), now + timedelta(days=2))
    due = [{"what": e["subject"], "when": exams._when(e), "exam": True} for e in exams.upcoming(7)]
    due += [{"what": i["what"].removesuffix(", due"), "when": i["when"], "exam": False} for i in week_items(7) if i["kind"] == "deadline"]
    app = activity.front_app()
    site = activity._site(app) if app else ""
    where = study.distraction(app, site or "")
    minutes = notices._minutes_on(app if where == app else next(
        (s for s in notices.DISTRACTING_SITES if site and (site == s or site.endswith("." + s))), "")) if where else 0
    return pick(think(now, events, due, notices.battery(), (where, minutes) if where else None, study.active()), now)
