"""'When X, do Y': rules the user sets by voice (the user, 2026-12-11).

A rule is a trigger and a sentence: "whenever I open VS Code" + "play some music". When the trigger happens, the
sentence is run as if the user had said it (jarvis/background.py), so every tool, shortcut and "ask first" rule
applies. Triggers: an app opening or closing, a time of day, the charger plugged or unplugged, the battery
dropping below a level, joining a Wi-Fi network.
"""

import json
import re
import subprocess
import threading
import time
from datetime import datetime

from jarvis import background, power
from jarvis.config import ROOT

RULES_FILE = ROOT / "data" / "rules.json"
KINDS = ("app_opened", "app_closed", "time", "charger", "battery_below", "wifi_joined")
CHECK_SECONDS = 3       # for apps, while someone is there to open and close them: macOS tells of an app starting, not of its last window closing
CHECK_SELDOM = 30       # for apps while nobody is
TIME_LATE_MINUTES = 30  # a time rule missed while the Mac slept still fires if this late, not later
FAILS_TO_PAUSE = 3
DAYS = {"every day": range(7), "daily": range(7), "weekdays": range(5), "weekends": (5, 6)}
# A rule's sentence may not make or remove rules: one rule spawning others has no end.
RULE_WORDS_RE = re.compile(r"\b(?:whenever|rules?|automation)\b|\bevery (?:day|morning|night|evening)\b", re.I)

_lock = threading.Lock()
_changed = power.Signal()  # the rules, the charger, the battery or the network


def load() -> list[dict]:
    try:
        return json.loads(RULES_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return []


def _save(rules: list[dict]):
    RULES_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = RULES_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(rules, indent=1, ensure_ascii=False))
    tmp.replace(RULES_FILE)
    _changed.set()


def _clock(text: str) -> str:
    from jarvis.tools.routines import _clock as clock
    return clock(text)


def normalize(kind: str, value: str) -> str:
    """The trigger's value in its stored form; ValueError naming what's wrong."""
    kind, value = kind.strip(), str(value).strip()
    if kind not in KINDS:
        raise ValueError(f"I can't watch for {kind!r}. I can watch for an app opening or closing, a time, the "
                         "charger, the battery or a Wi-Fi network.")
    if kind in ("app_opened", "app_closed"):
        from jarvis.tools.apps import installed_app
        return installed_app(value).replace("‎", "")
    if kind == "time":
        days = next((d for d in DAYS if value.lower().startswith(d)), "every day")
        return f"{days} {_clock(value.lower().removeprefix(days).strip(' at'))}"
    if kind == "charger":
        word = value.lower()
        if "un" in word or "out" in word or "remove" in word:
            return "unplugged"
        return "plugged"
    if kind == "battery_below":
        m = re.search(r"\d+", value)
        if not m or not 1 <= int(m[0]) <= 99:
            raise ValueError("Say a battery level between 1 and 99 percent.")
        return m[0]
    if not value:
        raise ValueError("Which Wi-Fi network?")
    return value


def describe(rule: dict) -> str:
    """ "whenever you open Visual Studio Code, play some music" """
    kind, value = rule["kind"], rule["value"]
    when = {"app_opened": f"whenever you open {value}",
            "app_closed": f"whenever you close {value}",
            "charger": f"whenever you {'plug in' if value == 'plugged' else 'unplug'} the charger",
            "battery_below": f"when the battery drops below {value} percent",
            "wifi_joined": f"whenever you join the {value} Wi-Fi"}.get(kind)
    if kind == "time":
        days, hhmm = value.rsplit(" ", 1)
        spoken = datetime.strptime(hhmm, "%H:%M").strftime("%-I:%M %p").replace(":00 ", " ")
        when = f"{days} at {spoken}"
    return f"{when}, {rule['do'].rstrip('.')}"


def add(kind: str, value: str, do: str) -> dict:
    do = do.strip().rstrip(".")
    if not do:
        raise ValueError("What should I do then?")
    if RULE_WORDS_RE.search(do):
        raise ValueError("A rule can't set up or remove other rules. Tell me one thing to do.")
    rule = {"id": int(time.time() * 1000), "kind": kind, "value": normalize(kind, value), "do": do,
            "made": datetime.now().strftime("%Y-%m-%d %H:%M"), "fails": 0, "paused": False}
    with _lock:
        rules = load()
        if any(r["kind"] == rule["kind"] and r["value"] == rule["value"] and r["do"].lower() == do.lower()
               for r in rules):
            raise ValueError("You already have that rule.")
        _save(rules + [rule])
    return rule


def find(which: str) -> list[dict]:
    """Rules the user's words name ("the VS Code rule", "the 9 pm one"): most words in common."""
    words = set(re.findall(r"[a-z0-9]+", which.lower())) - {"the", "my", "rule", "one", "that", "a", "an"}
    scored = []
    for r in load():
        have = set(re.findall(r"[a-z0-9]+", describe(r).lower() + " " + r["value"].lower()))
        if hit := len(words & have):
            scored.append((hit, r))
    if not scored:
        return []
    best = max(h for h, _ in scored)
    return [r for h, r in scored if h == best]


def remove(rule_id: int):
    with _lock:
        _save([r for r in load() if r["id"] != rule_id])


def _update(rule_id: int, **changes):
    with _lock:
        rules = load()
        for r in rules:
            if r["id"] == rule_id:
                r.update(changes)
        _save(rules)


def fire(rule: dict):
    if rule.get("paused"):
        return
    print(f"[rules] fired: {describe(rule)}")
    _update(rule["id"], last_fired=datetime.now().strftime("%Y-%m-%d %H:%M"))
    do = rule["do"]
    from jarvis.shortcuts import ALERT_ME_RE
    if (m := ALERT_ME_RE.match(do)) and not m["msg"]:
        # "when the battery drops below 10, call me": the alert says what happened.
        when = describe(rule).rsplit(", ", 1)[0].replace("whenever you", "you").replace("when ", "")
        when = re.sub(r"^you (open|close|plug in|unplug|join)\b",
                      lambda m: "you " + {"open": "opened", "close": "closed", "plug in": "plugged in",
                                          "unplug": "unplugged", "join": "joined"}[m[1]], when)
        do = f"alert me saying {when[0].upper() + when[1:]}."
    background.submit(do, f"rule {rule['id']}")


def failed(rule_id: int):
    """A rule's request failed: after FAILS_TO_PAUSE in a row it's paused and said once."""
    for r in load():
        if r["id"] == rule_id:
            fails = r.get("fails", 0) + 1
            _update(rule_id, fails=fails, paused=fails >= FAILS_TO_PAUSE)
            if fails >= FAILS_TO_PAUSE:
                from jarvis import notices
                notices.post(f"rule-paused-{rule_id}", f"I've paused the rule {describe(r)}: it failed "
                                                       f"{fails} times in a row.")


def succeeded(rule_id: int):
    _update(rule_id, fails=0)


# ---- watching ----------------------------------------------------------------------------------------

def _apps_with_windows() -> set[str]:
    """Apps with a window, on any desktop: read fresh each time (NSWorkspace's list is stale in this thread)."""
    import Quartz
    windows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []
    return {str(w["kCGWindowOwnerName"]).replace("‎", "").strip() for w in windows
            if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerName")
            and (w.get("kCGWindowBounds") or {}).get("Height", 0) > 100}


def _same_app(rule_app: str, owner: str) -> bool:
    from jarvis.tools.apps import PROCESS_APP_NAMES
    return PROCESS_APP_NAMES.get(owner, owner) == rule_app


def wifi_name() -> str:
    out = subprocess.run(["ipconfig", "getsummary", "en0"], capture_output=True, text=True, timeout=5).stdout
    m = re.search(r"^\s*SSID : (.+)$", out, re.M)
    return m[1].strip() if m else ""


def _check(state: dict):
    rules = [r for r in load() if not r.get("paused")]
    if not rules:
        return
    now = datetime.now()
    kinds = {r["kind"] for r in rules}

    if kinds & {"app_opened", "app_closed"}:
        apps = _apps_with_windows()
        before = state.get("apps")
        state["apps"] = apps
        if before is not None:  # not on the first check: every open app would count as just opened
            opened, closed = apps - before, before - apps
            for r in rules:
                if r["kind"] == "app_opened" and any(_same_app(r["value"], a) for a in opened):
                    fire(r)
                elif r["kind"] == "app_closed" and any(_same_app(r["value"], a) for a in closed):
                    fire(r)

    for r in (r for r in rules if r["kind"] == "time"):
        days, hhmm = r["value"].rsplit(" ", 1)
        due = datetime.combine(now.date(), datetime.strptime(hhmm, "%H:%M").time())
        key = f"{r['id']}-{now.date()}"
        if now.weekday() in DAYS.get(days, range(7)) and 0 <= (now - due).total_seconds() <= TIME_LATE_MINUTES * 60 \
                and key not in state.setdefault("time_fired", set()):
            state["time_fired"].add(key)
            fire(r)

    if kinds & {"charger", "battery_below"}:
        from jarvis.notices import battery
        got = battery()
        if got is not None:
            percent, charging = got
            was = state.get("charging")
            state["charging"] = charging
            if charging:
                state["battery_fired"] = set()  # a new discharge, new warnings
            for r in rules:
                if r["kind"] == "charger" and was is not None and was != charging \
                        and (r["value"] == "plugged") == charging:
                    fire(r)
                elif r["kind"] == "battery_below" and not charging and percent < int(r["value"]) \
                        and r["id"] not in state.setdefault("battery_fired", set()):
                    state["battery_fired"].add(r["id"])
                    fire(r)

    if "wifi_joined" in kinds:
        name = wifi_name()
        was = state.get("wifi", name)
        state["wifi"] = name
        if name and name != was:
            for r in rules:
                if r["kind"] == "wifi_joined" and r["value"].lower() == name.lower():
                    fire(r)


def _next_check(rules: list[dict], now: datetime) -> float | None:
    """Seconds until the rules have to be looked at again, unless something they wait for is reported sooner; None without any."""
    kinds = {r["kind"] for r in rules if not r.get("paused")}
    if not kinds:
        return None
    if kinds & {"app_opened", "app_closed"}:
        from jarvis.tools import activity
        return power.to_next(CHECK_SECONDS if power.attended() and not activity._away() else CHECK_SELDOM)
    waits = [power.to_next(60)]  # the clock may be set, and a Wi-Fi joined next to a cable isn't reported
    for r in rules:
        if r["kind"] == "time" and not r.get("paused"):
            due = datetime.combine(now.date(), datetime.strptime(r["value"].rsplit(" ", 1)[1], "%H:%M").time())
            if due > now:
                waits.append((due - now).total_seconds() + 0.1)
    return min(waits)


def start():
    power.on("battery", _changed.set)
    power.on("network", lambda up: _changed.set())

    def loop():
        state: dict = {}
        while True:
            _changed.clear()
            wait = CHECK_SECONDS
            try:
                _check(state)
                wait = _next_check(load(), datetime.now())
            except Exception as e:  # one bad check mustn't end the watcher
                print(f"[rules] check failed: {e}")
            _changed.wait(wait)

    threading.Thread(target=loop, name="rules", daemon=True).start()
