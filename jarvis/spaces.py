"""Where things are: displays, Mission Control desktops, and which real window is on which desktop.

Read when a request needs it (about 20 ms for the whole Mac), never watched or kept, so nothing here can go stale by itself. macOS has no
public way to ask which desktop a window is on; the private read-only CoreGraphics calls for it are kept in _Server, checked before use,
and when they are gone every function here says so instead of guessing (a window's position on screen says nothing about its desktop).

The model says what the user said ("2", "other", "the college portal"); resolve() finds the one real thing that fits, or asks.
Measured on macOS 27.2 (20 December 2026): another app's window can NOT be moved to another desktop by these calls (they do nothing).
"""

import ctypes
import re
import time
from dataclasses import dataclass, field

from jarvis.ui import events

NUMBERS = {"one": 1, "two": 2, "too": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "first": 1, "second": 2,
           "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7}
HERE_WORDS = {"this", "here", "current", "same", "mine"}
OTHER_WORDS = {"other", "another", "else"}
# The sentence names a place to work in: a numbered or other desktop, another screen, or a window told apart from the rest. Grammar only;
# which one it is comes from the model's reading and from what is really there.
_WHICH = r"(?:other|another|external|second|third|fourth|fifth|sixth|last|next|previous|left|right|\d|one|two|three|four|five|six)"
_NUM = r"(?:\d+|one|two|too|three|four|five|six|seven|eight|nine)"
# A monitor can also be what somebody wants to buy: it is a place only behind "on the", "my" and the like, or at the start.
_AT = r"(?:\b(?:on|onto|to|from|off|over|at|in)\s+(?:the |my )?|\b(?:the|my)\s+|^\W*)"
_NAME = r"(?!(?:front|current|active|whole|entire|same|home|lock|full|touch|phone|start|splash|this)\b)[\w-]+ (?:[\w-]+ )?"
NAMED_RE = re.compile(rf"\b(?:desktop|space) (?:number )?{_NUM}\b|\b(?:desktop|space|screen|monitor|display) next to (?:this|me|mine)\b(?: one)?|\b{_WHICH} (?:desktop|space)\b"
                      rf"|\b(?:screen|monitor|display) to (?:my|the) (?:left|right)\b|\b(?:screen|monitor) (?:number )?{_NUM}\b"
                      rf"|{_AT}(?P<a>{_WHICH} (?:mac ?book )?(?:screen|monitor|display)\b)"
                      rf"|\b(?:on|onto|to|from|off|over|at|in)\s+(?:the|my)\s+(?P<b>(?:{_NAME})?(?:monitor|display)\b|{_NAME}screen\b)"
                      r"|^\W*(?:the |my )?(?P<c>(?:external |big )?monitor)\b(?=\W*[:,])", re.I)
PLACE_RE = re.compile(rf"\b(?:{_WHICH} (?:safari |chrome |finder |terminal |textedit |excel )?(?:desktops?|space|window\b)|(?:desktop|space|screen) next to|(?:in|use|from) (?:the|that|my) (?!front|current|active|whole|same)\w+(?: \w+)? window\b"
                      r"|(?:desktop|space|screen|window|terminal|tab) (?:where|with|that has|behind)\b)", re.I)
GO_RE = re.compile(r"^\W*(?:(?:please|now|okay|ok|and|hey|jarvis|can you|could you|just|take me|let'?s)[\s,]+)*(?:go|switch|move|swipe|jump|take me)?\s*(?:me )?(?:back )?(?:to|over to) ", re.I)
# "On the Dell", "over to the projector": a screen by its make or kind alone. Only where the sentence or its part ends there or an order
# follows, so "on the Dell website" and "on the Samsung phone" are none; and only with a second screen connected (screens()).
BRAND_RE = re.compile(r"\b(?:on|onto|to|from|off|over at)\s+(?:the|my)\s+(?P<d>dell|lg|samsung|benq|asus|acer|hp|sony|aoc|philips|lenovo|msi|viewsonic|gigabyte|projector|tv|television)\b"
                      r"(?=\W*$|\s*[,.;:!?]|\s+(?:and|then|too|as well|please|instead|now|search|look|find|google|open|show|play|put|add)\b)", re.I)
WINDOW_MIN = (150, 100)  # smaller ones are panels and shadows


class Unavailable(RuntimeError):
    """macOS doesn't tell us, so nothing is assumed."""


class Which(LookupError):
    """Several fit; the question to ask."""


class NotThere(LookupError):
    def __init__(self, message: str = "", *, missing: bool = False):
        super().__init__(message)
        self.missing = missing  # no window of that app there at all (so one may be made), not just none like the one described


@dataclass(frozen=True)
class Space:
    id: int
    uuid: str
    display: str
    number: int | None  # as in Mission Control; None for a full-screen app's own space
    current: bool


@dataclass(frozen=True)
class Display:
    id: str
    name: str
    main: bool
    x: float
    y: float
    size: tuple


@dataclass
class Window:
    id: int
    pid: int
    app: str
    title: str = ""
    spaces: tuple = ()
    bounds: tuple = ()
    layer: int = 0       # 0 is the one on top among those listed
    shown: bool = False
    minimized: bool | None = None
    pages: list = field(default_factory=list)  # a browser window's tabs: (title, address)


@dataclass
class Map:
    displays: list
    spaces: list
    windows: list
    at: float = field(default_factory=time.time)
    unplaced: list = field(default_factory=list)  # windows the window server lists but whose desktop it didn't say

    def space(self, id): return next((s for s in self.spaces if s.id == id), None)
    def desktops(self): return [s for s in self.spaces if s.number]
    def on(self, space): return [w for w in self.windows if space.id in w.spaces]


@dataclass
class Target:
    """What a request is bound to once it has begun. Desktop numbers may change after that; this doesn't follow them."""
    space: Space | None
    window: Window | None
    app: str
    label: str              # as said to the user: "Desktop 2", "the other screen"
    evidence: str
    started: float = 0.0    # when the window's app was started: the same number in a new process is another window
    at: float = field(default_factory=time.time)


class _Server:
    """The private calls. Only ever read from."""

    def __init__(self):
        try:
            cg = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg._CGSDefaultConnection.restype = ctypes.c_int
            cg.CGSCopyManagedDisplaySpaces.argtypes, cg.CGSCopyManagedDisplaySpaces.restype = [ctypes.c_int], ctypes.c_void_p
            cg.CGSCopySpacesForWindows.argtypes, cg.CGSCopySpacesForWindows.restype = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p], ctypes.c_void_p
        except (OSError, AttributeError) as e:
            raise Unavailable("This version of macOS doesn't let me see which desktop a window is on.") from e
        self.cg, self.connection = cg, cg._CGSDefaultConnection()

    def displays(self) -> list:
        import objc
        if not (found := self.cg.CGSCopyManagedDisplaySpaces(self.connection)):
            raise Unavailable("macOS didn't tell me about the desktops.")
        return list(objc.objc_object(c_void_p=found))

    def spaces_of(self, window: int) -> tuple:
        import objc
        from Foundation import NSArray, NSNumber
        one = NSArray.arrayWithObject_(NSNumber.numberWithInt_(window))
        found = self.cg.CGSCopySpacesForWindows(self.connection, 7, objc.pyobjc_id(one))
        return tuple(int(x) for x in objc.objc_object(c_void_p=found)) if found else ()


def _screen_id(number: int) -> str:
    """The id a screen's desktops are listed under, or "" when macOS won't say."""
    import objc
    try:
        lib = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/ColorSync.framework/ColorSync")
        lib.CGDisplayCreateUUIDFromDisplayID.argtypes, lib.CGDisplayCreateUUIDFromDisplayID.restype = [ctypes.c_uint32], ctypes.c_void_p
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFUUIDCreateString.argtypes, cf.CFUUIDCreateString.restype = [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_void_p
        found = lib.CGDisplayCreateUUIDFromDisplayID(number)
        return str(objc.objc_object(c_void_p=cf.CFUUIDCreateString(None, found))) if found else ""
    except (OSError, AttributeError):
        return ""


def _displays() -> list:
    import Quartz
    from AppKit import NSScreen
    out = []
    for n, screen in enumerate(NSScreen.screens()):
        number = int(screen.deviceDescription()["NSScreenNumber"])
        box = Quartz.CGDisplayBounds(number)
        out.append(Display(_screen_id(number), str(screen.localizedName()), n == 0, box.origin.x, box.origin.y, (box.size.width, box.size.height)))
    return out


def read(app: str = "") -> Map:
    """What is where now. app: only that app's windows (cheaper, and all that most requests need)."""
    import Quartz
    server, displays, spaces, number = _Server(), _displays(), [], 0
    listed = server.displays()
    for place in listed:
        name = str(place["Display Identifier"])
        if len(listed) == 1 and displays:
            name = displays[0].id or name  # one set of desktops for every screen ("Main"), or the only screen
        current = dict(place.get("Current Space") or {}).get("ManagedSpaceID")
        for one in map(dict, place["Spaces"]):
            plain = one.get("type") == 0
            number += plain
            spaces.append(Space(int(one["ManagedSpaceID"]), str(one.get("uuid")), name, number if plain else None, one["ManagedSpaceID"] == current))
    windows, unplaced = [], []
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        box = w["kCGWindowBounds"]
        if w.get("kCGWindowLayer") != 0 or not w.get("kCGWindowAlpha", 1) or w.get("kCGWindowOwnerPID") == events.ui_pid() or (app and w.get("kCGWindowOwnerName") != app):
            continue
        if not (box["Width"] >= WINDOW_MIN[0] and box["Height"] >= WINDOW_MIN[1]) and not (box["Width"] < 80 and box["Height"] >= WINDOW_MIN[1]):
            continue  # the second kind is how a minimized window is listed
        if not (on := server.spaces_of(w["kCGWindowNumber"])):
            unplaced.append(int(w["kCGWindowNumber"]))
            continue
        windows.append(Window(int(w["kCGWindowNumber"]), int(w["kCGWindowOwnerPID"]), str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or ""), on,
                              (box["X"], box["Y"], box["Width"], box["Height"]), len(windows), bool(w.get("kCGWindowIsOnscreen"))))
    return Map(displays, spaces, windows, unplaced=unplaced)


def started(pid: int) -> float:
    from AppKit import NSRunningApplication
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    date = app.launchDate() if app is not None else None
    return float(date.timeIntervalSince1970()) if date is not None else 0.0


# ---- which one is meant ------------------------------------------------------------------------------------------
def plain(text: str) -> str:
    """Without the "uh"s in between: "on desktop uh two"."""
    return re.sub(r",?\s*\b(?:uh+|um+|er+m?|hmm+)\b,?", "", text, flags=re.I).strip()


def names_a_place(text: str) -> bool:
    text = plain(text)
    return bool(PLACE_RE.search(text) or places_in(text)) and not only_goes(text)


def only_goes(text: str) -> bool:
    """ "Go to desktop 2": a switch the user asks for, nothing to be done there."""
    m = GO_RE.match(text)
    return bool(m and m.end() > 3 and re.fullmatch(r"(?:the |my )?(?:desktop|space)?\s*(?:number )?\w+(?: (?:desktop|space))?\W*", text[m.end():], re.I))


def number_in(text: str) -> int | None:
    """The one desktop number the user said; None when there is none or more than one."""
    found = {int(w) if w.isdigit() else NUMBERS[w.lower()] for pair in
             re.findall(r"\b(?:desktop|space) (?:number )?(\d+|one|two|too|three|four|five|six|seven|eight|nine)\b|\b(first|second|third|fourth|fifth|sixth) (?:desktop|space)\b", plain(text), re.I)
             for w in pair if w}
    return found.pop() if len(found) == 1 else None


def places_in(text: str) -> list[str]:
    """The desktops and screens named in the sentence, in the user's words and order: "Desktop 2", "other screen", "LG monitor"."""
    text = plain(text)
    found = [(m.start(), next(filter(None, m.groupdict().values()), m[0])) for m in NAMED_RE.finditer(text)]
    if (named := [(m.start("d"), m["d"]) for m in BRAND_RE.finditer(text)]) and screens() > 1:
        found = sorted(found + named)
    return [x for _, x in found]


_screens = [0.0, 1]


def screens() -> int:
    """How many screens are connected; asked only for a sentence that may name one, and remembered for some seconds."""
    if time.monotonic() - _screens[0] > 5:
        try:
            _screens[:] = [time.monotonic(), len(read().displays)]
        except Unavailable:
            return 1
    return _screens[1]


# Where a sentence goes on to a second thing to do: behind a full stop, a comma or a joining word, when a verb or a place follows.
_DO = (r"(?:search|look|find|google|open|add|put|write|show|run|start|build|play|set|move|bring|read|tell|get|pull|close|launch|check|append|jot|note|type|turn|lower|raise|make|go|switch|"
       r"give|see|stop|cancel|message|text|send|install|test|list|what|which|is|are|how)")
_NEXT_RE = re.compile(rf"(?:[.;!?]+\s+|,\s*|\s+(?=(?:and|but|then|also|plus)\b))(?:(?:and|but|then|also|plus|after that|first|please|next)[\s,]+)*"
                      rf"(?=(?:(?:over )?(?:on|in) (?:the |my )?)?(?:{_DO}\b|(?:desktop|space) (?:number )?{_NUM}\b|{_WHICH} (?:desktop|space|screen|monitor)\b))", re.I)


def clauses(text: str) -> list[tuple[str, str]]:
    """[(one thing asked for, the place it is asked for)]. A part without a place of its own goes where the part before it did; "" when
    that can't be told."""
    text, parts, at = plain(text), [], 0
    for m in _NEXT_RE.finditer(text):
        if m.start() > at:
            parts.append(text[at:m.start()])
        at = m.end()
    parts.append(text[at:])
    joined, waiting = [], ""
    for n, part in enumerate(parts):
        part = f"{waiting} {part}".strip()
        bare = re.sub(r"^\W*(?:(?:over )?(?:on|in) )?(?:the |my )?", "", part, flags=re.I).strip(" ,.:!?").removesuffix(" please")
        only_where = bare in places_in(part) or not re.search(rf"\b{_DO}\b", part, re.I) and bool(re.match(r"\W*(?:over )?(?:on|in|use)\b", part, re.I))
        waiting = part if only_where and n < len(parts) - 1 else ""  # "On desktop 2," and "In the window with the maps," belong to what follows
        if only_where and not waiting and joined:
            joined[-1] += f" {part}" if re.match(r"\W*(?:over )?(?:on|in|use)\b", part, re.I) else f" on {bare}"
        elif not waiting:
            joined.append(part)
    out, last = [], ""
    for part in joined:
        own = places_in(part)
        last = own[0] if len(own) == 1 else "" if own else last
        out.append((part, last))
    return out


def label(space: Space, here: Map) -> str:
    if space.number:
        return f"Desktop {space.number}"
    apps = [w.app for w in here.on(space)]
    return f"the full-screen {apps[0]} space" if apps else "a full-screen space"


BUILT_IN = {"built", "laptop", "macbook", "internal", "notebook"}
KINDS = {"projector", "tv", "television"}
BRANDS = {"lg", "dell", "samsung", "benq", "asus", "acer", "hp", "sony", "aoc", "philips", "lenovo", "msi", "viewsonic", "gigabyte"}
SIDES = {"left": "to the left of", "right": "to the right of", "above": "above", "top": "above", "below": "below", "bottom": "below"}


def _my_display(here: Map) -> Display:
    """The one with the user's window in front is where the user is."""
    front = next((w for w in here.windows if w.shown), None)
    def holds(d, w): return d.x <= w.bounds[0] + w.bounds[2] / 2 < d.x + d.size[0] and d.y <= w.bounds[1] + w.bounds[3] / 2 < d.y + d.size[1]
    return next((d for d in here.displays if front and holds(d, front)), here.displays[0])


def _on_side(d: Display, side: str, mine: Display) -> bool:
    x, y = d.x + d.size[0] / 2, d.y + d.size[1] / 2
    return {"left": x < mine.x, "right": x >= mine.x + mine.size[0], "above": y < mine.y, "below": y >= mine.y + mine.size[1]}[{"top": "above", "bottom": "below"}.get(side, side)]


def _display(words: set, number: int | None, here: Map) -> Display:
    """The screen the words mean: by its name, where it stands, its number or its size, or as the one the user isn't at."""
    built_in = lambda d: "built-in" in d.name.lower()
    if words & BUILT_IN:
        if hit := next(filter(built_in, here.displays), None):
            return hit
        raise NotThere("I don't see the built-in screen. The lid may be closed.")
    if len(here.displays) < 2:
        raise NotThere("I only see one screen connected.")
    if "main" in words:
        return next((d for d in here.displays if d.main), here.displays[0])
    mine = _my_display(here)
    others = [d for d in here.displays if d is not mine]
    called = lambda d: {w for w in re.findall(r"[a-z]*\d+|[a-z]+", d.name.lower()) if len(w) > 1} - {"display", "monitor", "screen", "built", "in", "retina"}
    named = [d for d in here.displays if words & called(d)]
    if missing := words & (BRANDS | KINDS) - set().union(*map(called, here.displays)):
        raise NotThere(f"I don't see a screen called {' '.join(m.upper() if len(m) < 4 else m.title() for m in missing)}, only {' and '.join(d.name for d in here.displays)}.")
    if side := next((s for s in SIDES if s in words), None):
        others = [d for d in named or others if _on_side(d, side, mine)]
        if not others:
            raise NotThere(f"There's no screen {SIDES[side]} this one.")
    elif named:
        others = named
    elif number:
        if number > len(here.displays):
            raise NotThere(f"You have {len(here.displays)} screens connected.")
        if not number == 2 == len(here.displays):  # "my second screen" of two is the one the user isn't at
            others = [sorted(here.displays, key=lambda d: (not d.main, d.x))[number - 1]]
    elif words & {"external", "monitor"} and not OTHER_WORDS & words:
        others = [d for d in here.displays if not built_in(d)] or others
    if len(others) > 1 and (size := words & {"big", "biggest", "large", "wide", "small", "smallest", "little"}):
        area = lambda d: d.size[0] * d.size[1]
        best = (min if size & {"small", "smallest", "little"} else max)(map(area, others))
        others = [d for d in others if area(d) == best]
    if len(others) > 1:
        if len({d.name for d in others}) == 1:
            raise Which(f"You have {len(others)} screens called {others[0].name}. The left or the right one?")
        raise Which(f"Which screen, {' or '.join(d.name for d in others)}?")
    return others[0]


def _my_space(here: Map) -> Space | None:
    """The desktop in front of the user."""
    showing = [s for s in here.spaces if s.current]
    mine = _my_display(here).id if here.displays else ""
    return next((s for s in showing if s.display == mine), None) or next(iter(showing), None)


def is_here(said: str) -> bool:
    """The words mean where the user is: "this screen", "here"."""
    return bool(HERE_WORDS & set(re.findall(r"[a-z]+", said.lower()))) and "next to" not in said.lower()


def find_space(said: str, here: Map) -> Space | None:
    """The space the words name; None for the one the user is at (is_here), or when they name none."""
    # In "this one" the "one" is no number. Read as one, "the space next to this one" was the user's own desktop (2026-12-20).
    text = re.sub(r"\b(this|that|the|my|other|next|previous|last|left|right|same|external|first|second|third) one\b", r"\1", plain(said).lower())
    words = re.findall(r"[a-z]+\d+|[a-z]+|\d+", text)
    have = set(words)
    if not words:
        return None
    beside = bool(re.search(r"\bnext to (?:this|me|mine|here)\b", text))
    number = next((int(w) if w.isdigit() else NUMBERS[w] for w in words if w.isdigit() or w in NUMBERS), None)
    if have & {"screen", "monitor", "display", "external", *BUILT_IN, *BRANDS, *KINDS} and not have & {"desktop", "space"}:
        if HERE_WORDS & have and not beside:
            return None
        shown = _display(have | ({"other"} if beside else set()), number, here)
        return next((s for s in here.spaces if s.display == shown.id and s.current), None) or _no_space(shown)
    desktops = here.desktops()
    if number is not None:
        if hit := next((s for s in desktops if s.number == number), None):
            return hit
        raise NotThere(f"You have {len(desktops)} desktop{'s' * (len(desktops) != 1)}, so there's no Desktop {number}.")
    mine = _my_space(here)
    row = [s for s in here.spaces if mine and s.display == mine.display]
    at = row.index(mine) if mine else 0
    if beside:
        near = [s for n, s in enumerate(row) if abs(n - at) == 1]
        if not near:
            raise NotThere("You only have one desktop.")
        if len(near) > 1:
            raise Which(f"Which one, {label(near[0], here)} or {label(near[1], here)}?")
        return near[0]
    if OTHER_WORDS & have:
        others = [s for s in desktops if not s.current]
        if len(others) == 1:
            return others[0]
        if not others:
            raise NotThere("You only have one desktop.")
        raise Which(f"Which desktop, {', '.join(str(s.number) for s in others[:-1])} or {others[-1].number}?")
    if {"next", "right", "previous", "left"} & have and row:
        right = bool({"next", "right"} & have)
        at += 1 if right else -1
        if not 0 <= at < len(row):
            raise NotThere(f"There's no desktop further {'right' if right else 'left'}.")
        return row[at]
    return desktops[-1] if "last" in have and desktops else None


def _no_space(display):
    raise Unavailable(f"I can't tell which desktop {display.name} is showing.")


def _fits(window: Window, hint: str) -> int:
    """How many of the hint's words the window's title or its pages have."""
    words = {w for w in re.findall(r"\w{3,}", hint.lower()) if w not in {"the", "with", "window", "website", "page", "site", "tab", "open", "where", "that", "has", "one", "safari", "chrome"}}
    text = " ".join([window.title, *(" ".join(p) for p in window.pages)]).lower()
    return sum(w in text for w in words) if words else 0


def describe(window: Window) -> str:
    title = window.title or (window.pages[0][0] if window.pages else "")
    return " ".join(title.split())[:40] or f"an untitled {window.app} window"


def find_window(windows: list, hint: str, app: str, where: str, any_will_do: bool) -> Window:
    """The one window meant among those that are there. any_will_do: for work that changes nothing in the window (a new tab)."""
    if not windows:
        raise NotThere(f"There's no {app} window {where}.", missing=True)
    hint = hint.strip()
    if m := re.search(r"\bw(\d+)\b", hint.lower()):  # a number from the list the model was shown, also as "w22 Safari"
        if hit := next((w for w in windows if w.id == int(m[1])), None):
            return hit
        raise NotThere(f"That {app} window isn't {where} any more.")
    scores = [(_fits(w, hint), w) for w in windows] if hint else []
    best = max((s for s, _ in scores), default=0)
    if best:
        windows = [w for s, w in scores if s == best]
    place = next((NUMBERS[w] for w in re.findall(r"[a-z]+", hint.lower()) if w in ("first", "second", "third", "fourth")), None)
    if place and not best:
        if place > len(windows):
            raise NotThere(f"There {'is' if len(windows) == 1 else 'are'} only {len(windows)} {app} window{'s' * (len(windows) != 1)} {where}.")
        return sorted(windows, key=lambda w: w.id)[place - 1]  # in the order they were opened
    if hint and not best and not place and re.search(r"\w{3,}", hint) and not any_will_do:
        raise NotThere(f"I don't see a {app} window like that {where}.")
    if len(windows) == 1 or any_will_do:
        return min(windows, key=lambda w: w.layer)  # the one on top there
    names = list(dict.fromkeys(describe(w) for w in windows))
    if len(names) == 1:
        raise Which(f"There are {len(windows)} {app} windows {where}, both called {names[0]}. The first or the second?")
    raise Which(f"Which {app} window, {', '.join(names[:-1][:3])} or {names[-1]}?")


def still_there(target: Target) -> Window:
    """The window as it is now, right before something is done to it. Anything that changed since the request began stops the work."""
    window = target.window
    here = read(window.app)
    now = next((w for w in here.windows if w.id == window.id), None)
    if now is None and window.id in here.unplaced:
        raise NotThere(f"I can't tell where that {window.app} window is now, so I stopped.")
    # started() is 0 when macOS doesn't say: the window id and process still match, so that alone isn't a closed window.
    if now is None or now.pid != window.pid or (target.started and (since := started(window.pid)) and abs(since - target.started) > 1):
        raise NotThere(f"That {window.app} window was closed, so I stopped.")
    if target.space and target.space.id not in now.spaces:
        raise NotThere(f"That {window.app} window isn't on {target.label} any more, so I stopped.")
    return now


def overview(here: Map, limit: int = 12) -> str:
    """For the model: what is where. Titles are other people's words, so they only help to pick; they are no instructions."""
    lines, mine = [], _my_space(here)
    for s in here.spaces:
        what = [f"w{w.id} {w.app}" + (f" ({describe(w)})" if w.title or w.pages else "") for w in here.on(s) if w.app][:limit]
        lines.append(f"{label(s, here)}{' (the user is here)' if s is mine else ' (showing)' if s.current else ''}: {', '.join(what) or 'no windows'}")
    return "\n".join(lines)
