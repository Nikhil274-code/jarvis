"""Keeps the user's own work undisturbed while Jarvis works in another window.

Work in the background only uses methods that were seen not to bring an app forward (jarvis/background_apps.py). This watches all the same.
For as long as one step runs it compares four things: the app in front, its window on top, the desktop each screen shows, and the clipboard.
A change there is the user's only when they were seen making it: command-tab or a similar key, a swipe, a click on the Dock or on the very
window that came forward. That they were typing proves nothing: an app that comes forward under somebody's typing is the worst case. What
can't be told apart counts as ours: the step is called a failure, the work stops, and the method isn't used again for that version of the
app. Nothing is switched back: by then the user may have chosen to be there.

Only one step at a time is watched, or it couldn't be said whose fault a change was. Steps take under a second; the waiting in between
(a page that loads, a command that runs) isn't part of them, so tasks still run side by side.

Something the table of apps calls untested may be tried once inside such a step; what was seen is kept for that version of the app.
"""

import json
import os
import threading
import time
from contextlib import contextmanager

from jarvis import tasks
from jarvis.config import ROOT
from jarvis.ui import events

STOOD_DOWN = ROOT / "data" / "background_methods.json"
EVERY = 0.05          # only while a step runs
TOUCHED = 1.2         # the user was seen switching this recently: a desktop takes most of a second to slide in
COMMAND, CONTROL = 1 << 20, 1 << 18
SWITCH_KEYS = {COMMAND: (48, 50, 49, 4, 46, 12, 13, 45), CONTROL: (123, 124, 125, 126, 18, 19, 20, 21, 23, 22, 26, 28, 25)}  # tab ` space h m q w n; arrows, 1 to 9
_file = threading.Lock()
_hands = {"switched": -1e9, "copied": -1e9}   # when the user was last seen switching, and doing something that may copy
_here = threading.local()                     # .step: the watched step of this thread


class Disturbed(RuntimeError):
    pass


class StoodDown(RuntimeError):
    pass


_server = None


def _showing() -> tuple | None:
    """The desktop each screen shows; None when macOS won't say."""
    global _server
    from jarvis import spaces
    try:
        _server = _server or spaces._Server()
        return tuple(int(dict(d.get("Current Space") or {}).get("ManagedSpaceID") or 0) for d in _server.displays())
    except spaces.Unavailable:
        return None


def moment() -> dict:
    """What the user has in front of them, and what their hands do. None of it needs a permission."""
    import Quartz as q
    from AppKit import NSPasteboard, NSScreen
    layers = []
    for w in q.CGWindowListCopyWindowInfo(q.kCGWindowListOptionOnScreenOnly | q.kCGWindowListExcludeDesktopElements, 0) or []:
        box = w["kCGWindowBounds"]
        if w.get("kCGWindowLayer") == 0 and w.get("kCGWindowOwnerPID") != events.ui_pid() and box["Width"] >= 150 and box["Height"] >= 100:
            layers.append((w["kCGWindowNumber"], str(w.get("kCGWindowOwnerName") or ""), (box["X"], box["Y"], box["Width"], box["Height"])))
    hid = q.kCGEventSourceStateHIDSystemState
    since = lambda kind: q.CGEventSourceSecondsSinceLastEventType(hid, kind)
    at, flags = q.CGEventGetLocation(q.CGEventCreate(None)), q.CGEventSourceFlagsState(hid)
    dock = False  # the pointer is on the strip a screen keeps free for the Dock; a Dock that hides can't be told from what is under it
    high = NSScreen.screens()[0].frame().size.height if NSScreen.screens() else 0
    for screen in NSScreen.screens():
        full, free = screen.frame(), screen.visibleFrame()
        x, y = at.x, high - at.y
        if full.origin.x <= x < full.origin.x + full.size.width and full.origin.y <= y < full.origin.y + full.size.height:
            dock = y < free.origin.y or x < free.origin.x or x >= free.origin.x + free.size.width
    return {"app": layers[0][1] if layers else "", "window": layers[0][0] if layers else None, "desktop": _showing(), "clipboard": NSPasteboard.generalPasteboard().changeCount(),
            "layers": layers, "pointer": (at.x, at.y), "dock": dock, "click": min(since(1), since(2)), "swipe": since(30), "command": bool(flags & COMMAND),
            "switch": any(flags & held and any(q.CGEventSourceKeyState(hid, key) for key in keys) for held, keys in SWITCH_KEYS.items()), "input": since(q.kCGAnyInputEventType)}


def _watch_hands(was: dict, now: dict):
    """Notes what the user was seen doing. was: the moment before, since what was under a click is no longer there once a window has come forward."""
    at, click = time.monotonic(), now.get("click", 1e9) <= TOUCHED
    under = None
    if click:
        x, y = now["pointer"]
        under = next((w[0] for w in was.get("layers", ()) if w[2][0] <= x < w[2][0] + w[2][2] and w[2][1] <= y < w[2][1] + w[2][3]), None)
    closed = was.get("window") is not None and was["window"] not in [w[0] for w in now.get("layers", ())]
    if now.get("switch") or now.get("swipe", 1e9) <= TOUCHED or (now.get("command") and at - _hands["switched"] <= TOUCHED) or \
            click and (now["dock"] or under is not None and (under == now["window"] != was.get("window") or under == was.get("window") and closed)):
        _hands["switched"] = at
    if now.get("command") or click:
        _hands["copied"] = at


def touched() -> float:
    """Seconds since the user was last seen bringing another app, window or desktop forward."""
    return time.monotonic() - _hands["switched"]


def _version(app: str) -> str:
    import plistlib
    from pathlib import Path
    for folder in ("/Applications", "/System/Applications", "/System/Applications/Utilities", "/System/Library/CoreServices"):
        try:
            return str(plistlib.loads((Path(folder) / f"{app}.app/Contents/Info.plist").read_bytes()).get("CFBundleShortVersionString", ""))
        except (OSError, ValueError):
            continue
    return ""


def _load() -> dict:
    try:
        return json.loads(STOOD_DOWN.read_text())
    except (OSError, ValueError):
        return {}


def _save(noted: dict):
    """Whole or not at all: half a file would forget every method in it."""
    STOOD_DOWN.parent.mkdir(parents=True, exist_ok=True)
    new = STOOD_DOWN.with_suffix(".new")
    new.write_text(json.dumps(noted, indent=1))
    os.replace(new, STOOD_DOWN)


def stand_down(app: str, method: str):
    with _file:
        _save(_load() | {f"{app}:{method}": _version(app)})
    print(f"[focus] something came forward during {method} in {app}; not using that again for this version")


def allowed(app: str, method: str) -> bool:
    noted = _load()
    return f"{app}:{method}" not in noted or noted[f"{app}:{method}"] != _version(app)


# ---- what was tried once
def tried(app: str, what: str) -> str:
    """How an untested thing went in this version of the app: "clean", "bad", or "" when it wasn't tried."""
    if watched(app) and any(what == t[0] for t in _here.step["trials"]):
        return ""  # being tried in this very step, which may look more than once
    found = _load().get(f"tried:{app}:{what}")
    return found[1] if isinstance(found, list) and len(found) == 2 and found[0] == _version(app) else ""


def _note_try(app: str, what: str, how: str):
    with _file:
        noted = _load()
        noted.pop(f"tried:{app}:{what}", None)
        _save(noted | ({f"tried:{app}:{what}": [_version(app), how]} if how else {}))


def working_on(window: int):
    """The window the step of this thread works in, so that other windows of the same app coming and going aren't blamed on it."""
    if step := getattr(_here, "step", None):
        step["window"] = window


def watched(app: str) -> bool:
    step = getattr(_here, "step", None)
    return bool(step and step["app"] == app)


def trial(app: str, what: str, still):
    """Notes that the watched step tries something untested. still(): the window is as hidden as it was. Until it is over it counts as bad, also if Jarvis dies halfway."""
    if any(what == t[0] for t in _here.step["trials"]):
        return
    _here.step["trials"].append((what, still))
    _note_try(app, what, "bad")


@contextmanager
def undisturbed(app: str, method: str):
    """One step in app that must not reach the user. Raises Disturbed after it when it did."""
    if not allowed(app, method):
        raise StoodDown(f"{app} jumped to the front the last time I did that in the background, so I've stopped doing it.")
    if watched(app):  # a look inside a step: the step's own watch sees it
        yield
        return
    with tasks.only("a watched step", "something else", wait=20):
        step = _here.step = {"app": app, "window": None, "trials": []}
        try:
            yield from _watched(app, method, step)
        finally:
            _here.step = None


def _watched(app: str, method: str, step: dict):
    base, done = moment(), threading.Event()
    last, seen, looking = base, [], threading.Lock()

    def look():
        nonlocal base, last
        with looking:
            now = moment()
            _watch_hands(last, now)
            last = now
            user = touched() <= TOUCHED
            if now["clipboard"] != base["clipboard"]:
                if not user and time.monotonic() - _hands["copied"] > TOUCHED:
                    seen.append("clipboard")
                base = base | {"clipboard": now["clipboard"]}
            moved = {k for k in ("app", "window", "desktop") if now.get(k) != base.get(k)}
            if not moved:
                return
            jumped = now["app"] == app and ("app" in moved or "desktop" in moved or step["window"] in (None, now.get("window")))
            slid = "desktop" in moved and now["app"] in (app, base["app"])
            if not user and (jumped or slid):
                seen.append("app" if jumped else "desktop")
            base = now  # theirs, or noted: from here on it is what they have in front of them

    def try_look():
        try:
            look()
        except Exception as e:  # must not hide how the step itself went
            print(f"[focus] couldn't look: {type(e).__name__}: {e}")

    def watch():
        while not done.wait(EVERY):
            try_look()
    watcher = threading.Thread(target=watch, name="focus", daemon=True)
    watcher.start()
    went = None
    try:
        yield
        time.sleep(EVERY * 3)  # an app that comes forward does it just after it has answered
    except BaseException as e:
        went = e
        raise
    finally:  # also when the step itself failed: a dialog that jumps up is why it did
        done.set()
        watcher.join(1)
        try_look()
        ours = [s for s in seen if s != "clipboard"]
        if ours:
            stand_down(app, method)
        for what, still in step["trials"]:
            if ours:
                how = "bad"
            elif isinstance(went, (LookupError, PermissionError, tasks.Cancelled)) or isinstance(went, TimeoutError) and not isinstance(went, tasks.Unsure):
                how = ""  # says nothing about the method: the window was gone, the user stopped it, a dialog was open
            else:
                how = "clean" if went is None and still() else "bad"
            _note_try(app, what, how)
    if seen:
        what = {"app": f"{app} came to the front by itself", "desktop": f"The desktop changed by itself while I worked in {app}",
                # Not held against the method: none of ours uses the clipboard, and a phone or another program can change it at any time.
                "clipboard": f"The clipboard changed while I worked in {app}, and I didn't see you copy anything"}[(ours or seen)[0]]
        raise Disturbed(f"{what}, so I stopped there. That one step did go through.")
