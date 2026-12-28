"""Holding keys down, mostly for games: "hold W for 10 seconds", "hold shift and W", "hold left click",
"hold W for 2 seconds, press E once, then same", "keep W held and press space every 2 seconds". What was said becomes
steps in jarvis/key_phrases.py, or by the model.

Sends real key-down and key-up events by key code, as a finger on the key would: System Events' keystrokes go
down and up at once, which many games never notice. Everything held is let go when the time is up, on "stop",
on Esc, when you switch to another app, or after 30 minutes when no time was given.
"""

import atexit
import re
import threading
import time

import Quartz as Q

from jarvis import running
from jarvis.tools import repeat as rep
from jarvis.tools.registry import tool

TAP = 0.06           # seconds a tapped key stays down: long enough for a game drawing 30 frames a second
GAP = 0.1            # between two presses or holds, so a game sees them apart
REPEAT_AFTER, REPEAT_EVERY = 0.4, 0.05  # a held key repeats like a real keyboard's
APP_CHECK = 0.5
CODES = {"a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12, "w": 13,
         "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26,
         "8": 28, "0": 29, "o": 31, "u": 32, "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
         "return": 36, "tab": 48, "space": 49, "delete": 51, "left": 123, "right": 124, "down": 125, "up": 126,
         "pageup": 116, "pagedown": 121, "escape": 53, "comma": 43, "period": 47, "slash": 44, "minus": 27, "equals": 24,
         "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
         "f11": 103, "f12": 111}
MODS = {"shift": (56, Q.kCGEventFlagMaskShift), "ctrl": (59, Q.kCGEventFlagMaskControl),
        "option": (58, Q.kCGEventFlagMaskAlternate), "cmd": (55, Q.kCGEventFlagMaskCommand)}
MOUSE = {"left click": (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, Q.kCGMouseButtonLeft),
         "right click": (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, Q.kCGMouseButtonRight)}
ALL_MODS = sum(flag for _, flag in MODS.values())
ESC = 53
_down: list[str] = []  # held right now, in the order pressed
_own_esc = 0.0         # when Jarvis itself last pressed Esc, which mustn't stop the sequence
last: dict = {}        # the last sequence, for "do that again"; cleared when anything else is done


def known(key: str) -> bool:
    return key in CODES or key in MODS or key in MOUSE


def _post_key(key: str, down: bool, again: bool = False):
    code = MODS[key][0] if key in MODS else CODES[key]
    event = Q.CGEventCreateKeyboardEvent(None, code, down)
    held = sum(MODS[k][1] for k in _down if k in MODS)
    Q.CGEventSetFlags(event, (Q.CGEventGetFlags(event) & ~ALL_MODS) | held)
    if again:
        Q.CGEventSetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat, 1)
    Q.CGEventPost(Q.kCGHIDEventTap, event)


def _post(key: str, down: bool):
    if key in MOUSE:
        press, release, button = MOUSE[key]
        where = Q.CGEventGetLocation(Q.CGEventCreate(None))
        Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(None, press if down else release, where, button))
    else:
        _post_key(key, down)


def _press(keys: list[str]):
    for key in sorted(keys, key=lambda k: k not in MODS):  # shift before W
        if key not in _down:
            _down.append(key)
            _post(key, True)


def _release(keys: list[str]):
    for key in reversed(keys):
        if key in _down:
            _down.remove(key)
            _post(key, False)


def release_all():
    while _down:
        _post(_down.pop(), False)


atexit.register(release_all)  # quitting Jarvis mid-hold mustn't leave a key stuck


def tap(keys: list[str], wait=time.sleep):
    """One press. Keys already held for a longer step stay held, unless they're the one pressed."""
    global _own_esc
    if "escape" in keys:
        from jarvis import synthetic
        synthetic.mark()
        _own_esc = time.monotonic()
    held = [k for k in keys if k in _down]
    if keys[-1] in held:
        _release([keys[-1]])
        wait(TAP)
    fresh = [k for k in keys if k not in held]
    _press(keys)
    try:
        wait(TAP)
    finally:
        _release(fresh)


def parse_keys(spoken: str) -> list[str]:
    """ "shift+w" -> ["shift", "w"]; a key that can't be held is an error, said out loud."""
    keys = [rep.key_name(k).rstrip("+") if k.strip().lower() not in MOUSE else k.strip().lower()
            for k in spoken.split("+") if k.strip()]
    if not keys or (bad := [k for k in keys if not known(k)]):
        raise ValueError(f"I can't hold {' and '.join(bad) if keys else 'that'}.")
    return list(dict.fromkeys(keys))


STEP_RE = re.compile(r"(?P<keys>.+?)(?: (?P<how>down|up|hold)| (?P<secs>\d[\d.]*)(?: ?s(?:ec(?:ond)?s?)?)?|"
                     r"(?: every (?P<every>\d[\d.]*))?(?: x ?(?P<times>\d+)| for (?P<lasting>\d[\d.]*))?)$")


def parse_steps(text: str) -> list[dict]:
    """ "w 2, e x3, wait 1, shift down, up" -> what to do, in order."""
    out = []
    for step in filter(None, (s.strip().lower() for s in re.split(r"[,;]|\bthen\b", text))):
        step = re.sub(r"^(?:hold|press|tap) ", "", step)
        if m := re.fullmatch(r"wait (\d[\d.]*)(?: ?s\w*)?", step):
            out.append({"do": "wait", "secs": float(m[1])})
        elif step in ("release", "release all"):
            out.append({"do": "up", "keys": []})
        else:
            m = STEP_RE.match(step)
            keys = parse_keys(m["keys"])
            if m["how"]:
                out.append({"do": "up" if m["how"] == "up" else "down", "keys": keys})
            elif m["secs"]:
                out.append({"do": "hold", "keys": keys, "secs": float(m["secs"])})
            else:
                out.append({"do": "tap", "keys": keys, "every": float(m["every"] or 0), "times": int(m["times"] or 0),
                            "lasting": float(m["lasting"] or 0)})
    if not any(s.get("keys") for s in out):
        raise ValueError("Tell me which key.")
    return out


class _End(Exception):
    pass


def _run(steps: list[dict], rounds: int, limit: float, period: float, app: str, stop: threading.Event, what: str):
    why = "finished"
    done, switched = threading.Event(), threading.Event()
    began = time.monotonic()
    again = [0.0]  # when the held key repeats next

    def watch_app():  # its own thread: asking macOS can be slow under a heavy game, and a hold must end on time
        while not done.wait(APP_CHECK):
            try:
                if rep._front_app() != app:
                    switched.set()
                    return
            except Exception as e:
                print(f"[hold] couldn't check the front app: {e}")

    def wait_until(end: float):
        while True:
            now = time.monotonic()
            if stop.is_set():
                raise _End("told to stop")
            if switched.is_set():
                raise _End(f"stopped: you switched away from {app}")
            if now - _own_esc > 0.5 and Q.CGEventSourceKeyState(Q.kCGEventSourceStateHIDSystemState, ESC):
                raise _End("stopped with Esc")
            if now - began >= limit:
                raise _End("finished its time")
            if now >= end:
                return
            held = next((k for k in reversed(_down) if k in CODES), None)
            if held and now >= again[0]:
                _post_key(held, True, again=True)
                again[0] = now + REPEAT_EVERY
            stop.wait(min(0.02, end - now))

    def wait(seconds: float):
        wait_until(time.monotonic() + seconds)

    def down(keys):
        _press(keys)
        again[0] = time.monotonic() + REPEAT_AFTER

    def tap_step(step: dict):
        every, start, n = step["every"], time.monotonic(), 0
        while True:
            again[0] = time.monotonic() + REPEAT_AFTER
            tap(step["keys"], wait)
            n += 1
            if step["times"] and n >= step["times"] or not (step["times"] or every):
                if every:
                    wait_until(start + n * every)
                return
            if step["lasting"] and n * every >= step["lasting"] - 0.001:
                wait_until(start + step["lasting"])
                return
            wait_until(start + n * every) if every else wait(GAP)

    threading.Thread(target=watch_app, name="hold-app", daemon=True).start()
    try:
        round_ = 0
        while not rounds or round_ < rounds:
            if round_:
                wait_until(began + round_ * period) if period else None
            before = "hold" if round_ else ""
            for step in steps:
                do = step["do"]
                if do in ("hold", "tap") and before in ("hold", "tap"):
                    wait(GAP)
                if do == "wait":
                    wait(step["secs"])
                elif do == "down":
                    down(step["keys"])
                elif do == "up":
                    _release(step["keys"] or list(_down))
                elif do == "hold":
                    mine = [k for k in step["keys"] if k not in _down]
                    down(step["keys"])
                    wait(step["secs"])
                    _release(mine)
                else:
                    tap_step(step)
                before = do
            round_ += 1
            if steps[-1]["do"] == "down" and rounds == 1:
                wait(limit)  # "hold W": until told to stop
            elif not rounds or round_ < rounds:
                wait(0.01)   # a loop with nothing to wait for still notices "stop"
    except _End as e:
        why = str(e)
    except Exception as e:
        why = f"stopped: {e}"
    finally:
        release_all()
        done.set()
        print(f"[hold] {what}: {why}")
        rep.over(stop, rep.what(), why)


@tool("hold_keys", "Hold keys down, or play a sequence of holds, presses and waits, e.g. in a game: 'hold W for 10 "
                   "seconds', 'hold W 2 seconds, press E, same again 5 times', 'hold W while pressing space every 2 seconds'. "
                   "Only to press one key again and again: repeat_input.",
      {"steps": {"type": "string", "description": "in order, separated by commas. 'w 2' holds w 2 seconds; 'e' presses e; "
                 "'e x3' 3 times; 'e every 2 for 10' every 2 s for 10 s; 'wait 1'; 'w down' keeps w held during the next "
                 "steps until 'w up'; 'release' lets go of everything. Together: 'shift+w 5'. Keys: letters, numbers, space, shift, ctrl, up, left click..."},
       "repeat": {"type": "integer", "description": "rounds of all the steps in total, default 1; 0 = until told to stop"},
       "for_seconds": {"type": "number", "description": "stop after this long in total; 0 if not said"},
       "every_seconds": {"type": "number", "description": "start a round this often; 0 if not said"}},
      ["steps"], action=True, confirm=lambda a: f"Press {a['steps']}?", direct=True, needs_accessibility=True)
def hold_keys(steps: str, repeat: int = 1, for_seconds: float = 0, every_seconds: float = 0) -> str:
    plan = parse_steps(steps)
    asked = float(for_seconds or 0)
    rounds = max(0, int(1 if repeat is None else repeat))
    if asked > 0 and rounds == 1 and len(plan) > 1:
        rounds = 0  # a total time for a sequence means: keep going round until then
    planned = sum(s.get("secs", 0) + s.get("lasting", 0) + s.get("every", 0) * s.get("times", 0) for s in plan)
    longest = rep.LONGEST_MINUTES * 60
    limit = min(asked, longest) if asked > 0 else (
        longest if rounds and planned * rounds > rep.MAX_MINUTES * 60 else rep.MAX_MINUTES * 60)
    rep.stop_repeating()
    app, stop = rep._front_app(), threading.Event()
    what = f"holding {' and '.join(plan[0]['keys'])}" if len(plan) == 1 and plan[0]["do"] in ("hold", "down") else "those keys"
    last.clear()
    last.update(steps=steps, repeat=rounds, for_seconds=asked, every_seconds=float(every_seconds or 0))
    thread = threading.Thread(target=_run, args=(plan, rounds, limit, float(every_seconds or 0), app, stop,
                                                 f"{steps}{f' x{rounds or chr(8734)}' if rounds != 1 else ''}"), name="hold", daemon=True)
    rep._job.update(stop=stop, what=what, thread=thread, since=time.monotonic(), why="")
    thread.start()
    running.changed()
    return "On it. Say stop to end it sooner."
