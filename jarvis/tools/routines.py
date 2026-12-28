"""One phrase, several actions, one yes: "work mode" opens VS Code and Chrome and plays music;
"good night" pauses the music, sets your alarm if you name a time, and turns the screen off.

Routines live in config.yaml under `routines:`, so they can be changed without touching code. Each step is
a tool and its arguments; "{time}" in an argument is the time said with the phrase ("good night, wake me at
7"), and a step that needs it is left out when no time was said. Jarvis reads the steps out in one
question; after the yes it runs them in order, without asking about each.
"""

import re

from jarvis.config import load_config
from jarvis.tools.registry import TOOLS, ToolResult, tool

# What each step does, for the one question ("open VS Code and Chrome, and play music?").
STEP_WORDS = {
    "open_app": lambda a: f"open {a['name']}",
    "quit_app": lambda a: f"quit {a['name']}",
    "media_control": lambda a: {"play": "play music", "pause": "pause the music"}.get(a["action"], f"{a['action']} the music"),
    "set_volume": lambda a: f"set the volume to {a['level']} percent",
    "set_brightness": lambda a: f"set the brightness to {a['level']} percent",
    "set_alarm": lambda a: f"set an alarm for {_spoken_clock(a['time'])}",
    "sleep_display": lambda a: "turn the screen off",
    "toggle_dark_mode": lambda a: "switch dark mode",
    "open_url": lambda a: f"open {a['url']}",
    "switch_desktop": lambda a: f"switch to desktop {a['to']}",
}


def _spoken_clock(hhmm: str) -> str:
    """ "07:00" -> "7 AM", "18:45" -> "6:45 PM"."""
    from datetime import datetime
    return datetime.strptime(hhmm, "%H:%M").strftime("%-I:%M %p").replace(":00 ", " ")


def load() -> dict[str, dict]:
    routines = load_config().get("routines") or {}
    if not isinstance(routines, dict):
        raise ValueError("routines in config.yaml must be a mapping of name to steps")
    from jarvis import habits
    return {**habits.learned(), **routines}  # ones learned from habits (jarvis/habits.py); config.yaml wins


def _offer_question(a: dict) -> str:
    from jarvis import habits
    if not habits.pending():
        raise LookupError("I have no routine to offer right now.")
    return habits.offer_text(habits.pending())


@tool("save_learned_routine", "Internal: saves the routine Jarvis offered from a habit it noticed.",
      action=True, confirm=_offer_question, direct=True)
def save_learned_routine() -> str:
    from jarvis import habits
    habit = habits.pending()
    if not habit:
        raise LookupError("I have no routine to offer right now.")
    name = habits.save(habit)
    habits._pending = None
    return f"Done. Say {name} and I'll open them all."


def _norm(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def find(name: str) -> str:
    routines, wanted = load(), _norm(name)
    for key, routine in routines.items():
        if wanted == _norm(key) or wanted in [_norm(p) for p in routine.get("say", [])]:
            return key
    raise LookupError(f"I don't have a routine called {name}. I have: {', '.join(routines)}.")


def _clock(time: str) -> str:
    """ "7" / "7 am" / "07:30" / "6:45 pm" -> "07:00" / "07:00" / "07:30" / "18:45"."""
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?\s*", time.lower())
    if not m:
        raise ValueError(f"I couldn't understand the time {time!r}.")
    hour, minute = int(m[1]), int(m[2] or 0)
    if m[3] and m[3].startswith("p") and hour < 12:
        hour += 12
    if m[3] and m[3].startswith("a") and hour == 12:
        hour = 0
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError(f"{time} isn't a time of day.")
    return f"{hour:02d}:{minute:02d}"


def steps(name: str, time: str = "") -> list[tuple[str, dict]]:
    """The routine's steps with {time} filled in; steps needing a time that wasn't said are dropped."""
    out = []
    for step in load()[find(name)].get("steps", []):
        (tool_name, args), = step.items()
        args = dict(args or {})
        if any(v == "{time}" for v in args.values()):
            if not time.strip():
                continue
            args = {k: _clock(time) if v == "{time}" else v for k, v in args.items()}
        if tool_name not in TOOLS:
            raise LookupError(f"The {name} routine has a step I don't know: {tool_name}.")
        out.append((tool_name, args))
    return out


def _list(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def _question(a: dict) -> str:
    plan = steps(a["name"], a.get("time", ""))
    if not plan:
        raise LookupError(f"The {a['name']} routine has no steps.")
    said = [STEP_WORDS[t](args) if t in STEP_WORDS else t.replace("_", " ") for t, args in plan]
    return f"{find(a['name']).capitalize()}: {_list(said)}?"


@tool("run_routine", "Run one of the user's routines: several actions from one phrase, e.g. 'work mode', "
                     "'good night'. time: a wake-up time if the user said one (good night, wake me at 7).",
      {"name": {"type": "string"}, "time": {"type": "string"}}, ["name"],
      action=True, confirm=_question, direct=True)
def run_routine(name: str, time: str = "") -> ToolResult:
    from jarvis import delivery
    done, failed, seen = [], [], True
    for tool_name, args in steps(name, time):
        tool_ = TOOLS[tool_name]
        try:
            result = tool_.run(**args)
            from jarvis import verify
            if isinstance(result, ToolResult) and result.status in {"declined", "failed", "partial", "blocked"}:
                raise RuntimeError(result.text)
            if problem := verify.check(tool_name, args, result.text if isinstance(result, ToolResult) else str(result)):
                raise RuntimeError(problem)
            done.append(result.text if isinstance(result, ToolResult) else str(result))
            seen = seen and tool_name in delivery.OBSERVABLE
        except Exception as e:  # one step failing mustn't stop the rest; say which one
            print(f"[routine] {tool_name} failed: {e}")
            failed.append(STEP_WORDS[tool_name](args) if tool_name in STEP_WORDS else tool_name)
    text = f"{find(name).capitalize()} is on." if not failed else \
        f"Done, except I couldn't {_list(failed)}."
    result = ToolResult(text + (" " + " ".join(done) if not failed else ""), spoken=text, failed=bool(failed),
                        status=("partial" if done else "failed") if failed else "unverified")
    result.observable = seen  # all of it can be seen: nothing to announce (jarvis/delivery.py)
    return result
