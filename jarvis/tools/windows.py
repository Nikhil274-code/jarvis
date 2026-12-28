"""Move and resize the front window of an app. Uses the app's own AppleScript where it can (Safari, Chrome,
Finder, Terminal, Notes...), which needs no Accessibility; other apps go through System Events, which does."""

import difflib
import time

from jarvis.tools.registry import osascript, tool

MENU_BAR = 38  # points; covers the taller menu bar on notched screens
POSITIONS = ("left", "right", "full", "center", "thirds")
THIRDS = ("left third", "middle third", "right third")


def _running_app(name: str) -> str:
    """Match a spoken name ("Chrome") to a running app ("Google Chrome"). An unknown name passed to
    AppleScript would pop up a "Where is Chrome?" dialog, so this never guesses."""
    apps = osascript('tell application "System Events" to get name of every process '
                     'whose background only is false').split(", ")
    wanted = name.lower().removesuffix(".app").strip()
    from jarvis.tools.apps import SPOKEN_NAMES
    squash = lambda text: "".join(ch for ch in text.lower() if ch.isalnum())
    # A running app's process can be named differently from the app: Visual Studio Code runs as "Code".
    known_as = [a for a in apps if SPOKEN_NAMES.get(squash(a)) == SPOKEN_NAMES.get(squash(wanted), squash(wanted))]
    if len(known_as) == 1:
        return known_as[0]
    exact = [a for a in apps if a.lower() == wanted]
    partial = [a for a in apps if wanted in a.lower()]
    if exact or len(partial) == 1:
        return (exact or partial)[0]
    if partial:
        raise ValueError(f"{name!r} could be {', '.join(partial)}")
    # Speech-to-text slips such as "Crohn" for Chrome: compare against each app's name and its words.
    keys = {k: a for a in apps for k in [a.lower(), *a.lower().split()]}
    close = difflib.get_close_matches(wanted, keys, n=1, cutoff=0.5)
    if close:
        return keys[close[0]]
    raise ValueError(f"{name} isn't open")


def _screen() -> tuple[int, int]:
    _, _, w, h = (int(v) for v in osascript('tell application "Finder" to get bounds of window of desktop').split(", "))
    return w, h


def _question(app: str, position: str) -> str:
    # Ask about the app that will actually move, so a misheard name is caught at the yes/no.
    try:
        app = _running_app(app)
    except ValueError:
        pass  # arrange_window reports the problem after the answer
    if position in ("left", "right"):
        return f"Move {app} to the {position} half?"
    return f"Make {app} {'full size' if position == 'full' else 'centered'}?"


def _check_moved(app: str, bounds: tuple):
    """Reads the window back: Jarvis once said a window had moved when it hadn't."""
    got = [int(v) for v in osascript("on run argv\ntell application (item 1 of argv) to get bounds of front window\n"
                                     "end run", app).split(", ")]
    if abs(got[0] - bounds[0]) > 40 or abs(got[2] - bounds[2]) > 80:
        raise RuntimeError(f"{app}'s window didn't end up where I put it")


def _arrange_by_accessibility(app: str, bounds: tuple, position: str, why: Exception) -> str:
    """Apps without window scripting (Calculator, Reminders, WhatsApp) move through System Events, which needs
    Jarvis's Accessibility permission. Fixed-size windows (Calculator) only move; they keep their size."""
    left, top, right, bottom = bounds
    try:
        osascript("on run argv\ntell application \"System Events\" to tell process (item 1 of argv)\n"
                  "set position of front window to {(item 2 of argv) as integer, (item 3 of argv) as integer}\n"
                  "try\nset size of front window to {(item 4 of argv) as integer, (item 5 of argv) as integer}\nend try\n"
                  "end tell\nend run", app, str(left), str(top), str(right - left), str(bottom - top))
    except RuntimeError as e:
        if "-25211" in str(e) or "assistive" in str(e):
            raise RuntimeError(f"{app} can only be moved with Accessibility access for Jarvis, in System Settings, "
                               f"Privacy & Security") from e
        raise RuntimeError(f"{app} doesn't let me move its windows ({why}; {e})") from e
    return {"left": f"Moved {app} to the left.", "right": f"Moved {app} to the right.",
            "full": f"Made {app} as big as it goes.", "center": f"Centered {app}."}.get(position, f"Moved {app}.")


def _pair_question(a: dict) -> str:
    if a["position"] == "thirds":
        return f"Put {a['app']}, {a.get('other_app', '')} and {a.get('third_app', '')} side by side in thirds?"
    if a.get("other_app") and a["position"] in ("left", "right"):
        side = "right" if a["position"] == "left" else "left"
        return f"Put {a['app']} on the {a['position']} and {a['other_app']} on the {side}?"
    return _question(a["app"], a["position"])


@tool("arrange_window", "Move an app's front window to the left or right half, full screen size, or center. "
      "For two apps side by side, give the second as other_app: it takes the other half. For three apps, "
      "position thirds with other_app and third_app: left, middle and right thirds.",
      {"app": {"type": "string"}, "position": {"type": "string", "enum": list(POSITIONS)},
       "other_app": {"type": "string"}, "third_app": {"type": "string"}}, ["app", "position"],
      action=True, confirm=_pair_question, direct=True)
def arrange_window(app: str, position: str, other_app: str = "", third_app: str = "") -> str:
    if position == "thirds":
        apps = [a for a in (app, other_app, third_app) if a]
        if len(apps) != 3:
            raise ValueError("Thirds needs three apps: which three?")
        moved = [_running_app(a) for a in apps]  # all checked before any window moves
        for name, third in zip(moved, THIRDS):
            _arrange_one(name, third)
        return f"{moved[0]} on the left, {moved[1]} in the middle, {moved[2]} on the right."
    if other_app and position in ("left", "right"):
        first = _arrange_one(app, position)
        second = _arrange_one(other_app, "right" if position == "left" else "left")
        return f"{first} {second}"
    return _arrange_one(app, position)


def _arrange_one(app: str, position: str) -> str:
    if position not in POSITIONS + THIRDS:
        raise ValueError(f"Unknown position {position!r}; use one of {', '.join(POSITIONS)}")
    app = _running_app(app)
    w, h = _screen()
    top = MENU_BAR
    bounds = {"left": (0, top, w // 2, h), "right": (w // 2, top, w, h), "full": (0, top, w, h),
              "center": (w // 6, top + (h - top) // 8, w - w // 6, h - (h - top) // 8),
              "left third": (0, top, w // 3, h), "middle third": (w // 3, top, 2 * w // 3, h),
              "right third": (2 * w // 3, top, w, h)}[position]
    script = ("on run argv\ntell application (item 1 of argv) to set bounds of front window to "
              "{(item 2 of argv) as integer, (item 3 of argv) as integer, "
              "(item 4 of argv) as integer, (item 5 of argv) as integer}\nend run")
    from jarvis.tools.apps import installed_app
    try:
        scriptable_name = installed_app(app) == app
    except (LookupError, ValueError):
        scriptable_name = False
    if not scriptable_name:
        # A process named unlike its app ("Code"): "tell application" would pop up a "Where is Code?" dialog.
        return _arrange_by_accessibility(app, bounds, position, RuntimeError(f"{app} is a process name"))
    try:
        osascript(script, app, *(str(v) for v in bounds))
        _check_moved(app, bounds)
    except RuntimeError as e:
        if "-1719" not in str(e):
            return _arrange_by_accessibility(app, bounds, position, e)
        # Running with no window open (Chrome after its last window was closed): open one, as clicking
        # the Dock icon does, then move it.
        try:  # Chrome ignores "reopen" but takes "make new window"; Safari, Finder and Terminal take both
            osascript("on run argv\ntell application (item 1 of argv) to make new window\nend run", app)
        except RuntimeError:
            osascript("on run argv\ntell application (item 1 of argv) to reopen\nend run", app)
        time.sleep(0.8)
        try:
            osascript(script, app, *(str(v) for v in bounds))
        except RuntimeError as e2:
            raise RuntimeError(f"{app} has no window I can move ({e2})") from e2
    return {"left": f"Moved {app} to the left half.", "right": f"Moved {app} to the right half.",
            "full": f"Made {app} full size.", "center": f"Centered {app}."}.get(position, f"Moved {app}.")


# Desktops (Spaces). macOS has no public API for them: the list is read through CoreGraphics' private
# CGS calls (read-only, no permission needed) and switching presses Control+arrow, the default
# "Move left/right a space" shortcut, which needs Accessibility.
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
NEXT, PREVIOUS = ("right", "next"), ("left", "previous", "back")


def _spaces() -> tuple[list[dict], int]:
    """Spaces on the display in use, left to right, and the index of the current one."""
    import ctypes
    import objc
    cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
    cg._CGSDefaultConnection.restype = ctypes.c_int
    cg.CGSGetActiveSpace.argtypes, cg.CGSGetActiveSpace.restype = [ctypes.c_int], ctypes.c_uint64
    cg.CGSCopyManagedDisplaySpaces.argtypes, cg.CGSCopyManagedDisplaySpaces.restype = [ctypes.c_int], ctypes.c_void_p
    conn = cg._CGSDefaultConnection()
    active = cg.CGSGetActiveSpace(conn)
    displays = objc.objc_object(c_void_p=cg.CGSCopyManagedDisplaySpaces(conn))
    for display in displays:
        spaces = [dict(s) for s in display["Spaces"]]
        ids = [s["ManagedSpaceID"] for s in spaces]
        if active in ids:
            return spaces, ids.index(active)
    raise RuntimeError("I couldn't tell which desktop is showing")


def _target(to: str) -> tuple[int, str]:
    """(index among all spaces, spoken name) for "2", "two", "next" or "left"."""
    spaces, current = _spaces()
    word = to.strip().lower().removeprefix("desktop").strip()
    if word in NEXT or word in PREVIOUS:
        index = current + (1 if word in NEXT else -1)
        if not 0 <= index < len(spaces):
            raise LookupError(f"There's no desktop further {'right' if word in NEXT else 'left'}.")
        return index, f"the desktop to the {'right' if word in NEXT else 'left'}"
    number = int(word) if word.isdigit() else NUMBER_WORDS.get(word)
    if number is None:
        raise ValueError(f"{to!r} isn't a desktop number or left/right")
    # Mission Control numbers only real desktops; full-screen apps sit between them (type 4).
    desktops = [i for i, s in enumerate(spaces) if s.get("type") == 0]
    if not 1 <= number <= len(desktops):
        raise LookupError(f"You have {len(desktops)} desktop{'s' if len(desktops) != 1 else ''}, "
                          f"so there's no desktop {number}.")
    return desktops[number - 1], f"desktop {number}"


@tool("switch_desktop", "Switch to another desktop (Space): a number, or left / right.",
      {"to": {"type": "string", "description": "e.g. 2, left, right"}}, ["to"],
      action=True, confirm=lambda a: f"Switch to {_target(a['to'])[1]}?", direct=True, needs_accessibility=True)
def switch_desktop(to: str) -> str:
    import time
    index, name = _target(to)
    spaces, current = _spaces()
    if index == current:
        return f"You're already on {name}."
    key = "124" if index > current else "123"
    for _ in range(abs(index - current)):
        osascript(f'tell application "System Events" to key code {key} using {{control down}}')
        time.sleep(0.15)
    deadline = time.time() + 2
    while time.time() < deadline:
        if _spaces()[1] == index:
            return f"Switched to {name}."
        time.sleep(0.1)
    raise RuntimeError("the desktop didn't change. Check that Move left a space and Move right a space are on "
                       "in System Settings, Keyboard, Keyboard Shortcuts, Mission Control")
