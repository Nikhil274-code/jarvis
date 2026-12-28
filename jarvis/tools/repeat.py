"""Repeating a key or a click: "keep pressing the space bar every second", "click every 2 seconds",
"press down arrow every half a second 20 times", "keep pressing space every second for 5 minutes". Runs on its own
until the time or count you gave, "stop pressing", or 30 minutes when you gave neither.

It presses into whatever app is in front, so it stops by itself if you switch to another app: spaces meant for
a game shouldn't end up in a chat. A click goes wherever the mouse pointer is at that moment.
"""

import re
import threading
import time

from jarvis import running as running_now
from jarvis.tools.registry import osascript, tool

MIN_EVERY = 0.1          # seconds between presses
MAX_MINUTES = 30         # with no time or count given, a forgotten repeat stops on its own
LONGEST_MINUTES = 8 * 60 # the most a time you give can be
SPOKEN_KEYS = {"double u": "w", "double you": "w", "control": "ctrl", "command": "cmd", "alt": "option",
               "esc": "escape", "full stop": "period", "dot": "period", "dash": "minus", "equal": "equals",
               "space bar": "space", "spacebar": "space", "space": "space", "enter": "return", "return": "return",
               "escape": "escape", "tab": "tab", "backspace": "delete", "delete": "delete",
               "up arrow": "up", "down arrow": "down", "left arrow": "left", "right arrow": "right",
               "arrow up": "up", "arrow down": "down", "arrow left": "left", "arrow right": "right",
               "up": "up", "down": "down", "left": "left", "right": "right", "page down": "pagedown",
               "page up": "pageup"}

_job: dict = {"stop": None, "what": "", "thread": None, "since": 0.0, "why": ""}  # one at a time, shared with hold.py
KNOWN_KEYS = set(SPOKEN_KEYS.values()) | {"escape", "esc", "home", "end", "forwarddelete", "backspace", "enter"}


def key_name(spoken: str) -> str:
    """"the space bar" -> "space", "command R" -> "cmd+r", "F" -> "f"."""
    s = re.sub(r"^(?:the|a|an)\s+|\s+(?:key|button|bar key)$", "", spoken.strip().lower())
    s = re.sub(r"\b(?:command|cmd)\s*(?:\+|plus)?\s*", "cmd+", s)
    s = re.sub(r"\b(?:shift)\s*(?:\+|plus)?\s*", "shift+", s)
    s = re.sub(r"\b(?:control|ctrl)\s*(?:\+|plus)?\s*", "ctrl+", s)
    s = re.sub(r"\b(?:option|alt)\s*(?:\+|plus)?\s*", "option+", s)
    *mods, last = s.split("+") if "+" in s else [s]
    last = SPOKEN_KEYS.get(last.strip(), last.strip())
    return "+".join([m.strip() for m in mods if m.strip()] + [last])


def _type(text: str):
    osascript('on run argv\ntell application "System Events" to keystroke (item 1 of argv)\nend run', text)


def _front_app() -> str:
    return osascript('tell application "System Events" to get name of first application process whose frontmost is true')


def _click_here():
    import Quartz
    where = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, kind, where, Quartz.kCGMouseButtonLeft))
        time.sleep(0.03)


def _run(press, what: str, every: float, times: int, stop: threading.Event, app: str, seconds: float,
         start: float):
    # The first press already happened in repeat_input. Presses keep to a fixed beat (start + n x every), so the
    # time a press takes isn't added to every gap.
    count, until = 1, start + seconds
    why = "stopped"
    if times and count >= times:
        stop.set()
        why = "finished"
    while not stop.wait(max(0.0, start + count * every - time.monotonic())):
        try:
            if _front_app() != app:
                why = f"stopped: you switched away from {app}"
                break
            if stop.is_set():  # asking macOS takes a moment
                break
            press()
        except Exception as e:
            why = f"stopped: {e}"
            break
        count += 1
        if times and count >= times:
            why = "finished"
            break
        if time.monotonic() + every > until:
            why = f"finished its {_duration(seconds)}"
            break
    print(f"[repeat] {what}: {why} after {count} presses")
    over(stop, f"pressing {what}", f"{why} after {count} presses")


@tool("repeat_input", "Keep pressing a key, or clicking where the mouse is, every few seconds until told to stop: "
                      "'keep pressing space every second', 'click every 2 seconds', 'press down 20 times every half "
                      "second'. key: a key like space, return, down, a, cmd+r; empty to click instead.",
      {"key": {"type": "string"}, "label": {"type": "string", "description": "a button to click by its words, "
                                                                        "e.g. Next; empty to click where the mouse is"},
       "every_seconds": {"type": "number"}, "times": {"type": "integer"},
       "for_seconds": {"type": "number", "description": "how long to keep going, e.g. 300 for 5 minutes; 0 if not said"}},
      [], action=True, confirm=lambda a: f"Keep pressing {a.get('key') or 'the mouse'}?", direct=True,
      needs_accessibility=True)
def repeat_input(key: str = "", every_seconds: float = 1.0, times: int = 0, for_seconds: float = 0,
                 label: str = "") -> str:
    from jarvis.tools import hold
    from jarvis.tools.apps import press_keys
    stop_repeating()
    every = max(MIN_EVERY, float(every_seconds or 1.0))
    times = max(0, int(times or 0))
    asked = float(for_seconds or 0)
    seconds = min(asked, LONGEST_MINUTES * 60) if asked > 0 else (0 if times else MAX_MINUTES * 60)
    if times and not asked:
        seconds = times * every + 5  # the count decides; the time only backs it up
    first = time.monotonic()
    if key and label and re.fullmatch(r"[\w.]{2,30}", label) and label.lower().startswith(key.lower()):
        key, label = label, ""  # the model split "keep pressing www" into key "w" and label "www": it's the word
    typing = ""
    if key:
        name = key_name(key)
        if name not in KNOWN_KEYS and "+" not in name and len(name) > 1:
            typing = key.strip()  # "keep pressing www": types the word each time, not a key called www
            _type(typing)
            press, what = (lambda: _type(typing)), typing
        else:
            # Down for a moment, so games notice it; System Events' instant press is for shortcuts and odd keys.
            press = (lambda: hold.tap([name])) if name in hold.CODES and name != "escape" else (lambda: press_keys(name))
            press()  # the first press now: a bad key name fails here, out loud, not silently later
            what = name
        label = ""
    elif label:
        from jarvis.tools.ui_control import click
        click(label)  # the first click now: a label that isn't there fails here, out loud

        def press():
            click(label)
        what = label
    else:
        _click_here()
        press, what = _click_here, "click"
    app = _front_app()
    stop = threading.Event()
    _job.update(stop=stop, what="click" if label else what, since=time.monotonic(), why="")
    thread = threading.Thread(target=_run, args=(press, what, every, times, stop, app, seconds, first), name="repeat",
                              daemon=True)
    _job["thread"] = thread
    thread.start()
    running_now.changed()
    pace = "every second" if every == 1 else f"every {every:g} seconds"
    doing = ("Clicking" if what == "click" else f"Clicking {label}" if label else f"Typing {what}" if typing
             else f"Pressing {what}")
    limit = f", {times} times" if times else f" for {_duration(seconds)}"
    return f"{doing} {pace}{limit}. Say stop to end it sooner."


def _duration(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:g} second{'s' * (seconds != 1)}"
    seconds = round(seconds)
    if seconds % 3600 == 0:
        return f"{seconds // 3600} hour{'s' * (seconds != 3600)}"
    if seconds >= 60 and seconds % 60 == 0:
        return f"{seconds // 60} minute{'s' * (seconds != 60)}"
    return f"{seconds} second{'s' * (seconds != 1)}"


@tool("stop_repeating", "Stop a key or click that's being repeated: 'stop pressing', 'stop clicking', 'stop that'.",
      {}, [], direct=True)
def stop_repeating() -> str:
    if _job["stop"] is None:
        return "Nothing's being pressed."
    name, thread = what(), _job["thread"]
    halt("You asked me to stop.")
    if thread is not None:
        thread.join(2)  # its keys are let go before anything new is pressed
    _job.update(stop=None, what="", thread=None)
    return f"Stopped {name}."


def what() -> str:
    said = _job["what"]
    return "clicking" if said == "click" else said if said.startswith(("holding ", "those")) else f"pressing {said}"


def since() -> float:
    return _job["since"]


def halt(why: str):
    """Ends it without waiting: the run lets go of its keys itself within a moment. Safe from any thread."""
    if (stop := _job["stop"]) is not None:
        _job["why"] = _job["why"] or why
        stop.set()


def over(stop: threading.Event, what: str, why: str):
    """A run has ended. One that was replaced meanwhile has nothing to report."""
    if _job["stop"] is stop:
        told = bool(_job["why"])
        why = _job["why"] or why
        _job.update(stop=None, what="")
        running_now.ended(what, why, told)


def running() -> bool:
    return (stop := _job["stop"]) is not None and not stop.is_set()
