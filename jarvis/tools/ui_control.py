"""Click buttons, links and menu items in any app, and scroll, through the macOS Accessibility API.

Every app publishes its controls (buttons, checkboxes, links, menu items...) with their labels,
so "click Send" finds the control labelled Send in the front window, or in the menus, and presses
it without moving the mouse. Needs Accessibility for Jarvis; menus can be reached even while closed.
"""

import difflib
import re
import time

from jarvis.tools.registry import tool
from jarvis.ui import events

# Controls a voice command can press. Rows and cells cover sidebars and lists (Finder, Mail, Settings).
PRESSABLE = {"AXButton", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXLink",
             "AXMenuItem", "AXMenuBarItem", "AXDisclosureTriangle", "AXTab", "AXRow", "AXCell", "AXImage",
             "AXStaticText", "AXComboBox", "AXSwitch", "AXToggle"}
MAX_NODES = 4000  # a web page can publish tens of thousands; the first few thousand cover what's visible
MAX_DEPTH = 40
# Electron apps and Chrome publish their web content only when asked to.
MANUAL_AX_APPS = ("Google Chrome", "Slack", "Discord", "Visual Studio Code", "Notion", "Spotify", "WhatsApp")
# Chrome itself doesn't know Electron's AXManualAccessibility (the name isn't in Chrome 159 at all): it was asked in vain, its pages stayed
# closed, and a phone number box in front of the user "couldn't be found" (2026-12-26). It listens to this one.
CHROME = "Google Chrome"
CHROME_SWITCH = "AXEnhancedUserInterface"
NOT_IMPLEMENTED = -25208
PAGE_BUILD = 3.0  # seconds a page may take to appear after Chrome was first asked for it
_asked_at: dict[int, float] = {}  # Chrome's process -> when it was asked


def _ax():
    import ApplicationServices as AS
    return AS


def _get(element, attribute):
    err, value = _ax().AXUIElementCopyAttributeValue(element, attribute, None)
    return value if err == 0 else None


def _actions(element) -> list[str]:
    err, names = _ax().AXUIElementCopyActionNames(element, None)
    return list(names or []) if err == 0 else []


def _app(name: str = ""):
    """(display name, AX application element) for a named running app, or the one in front."""
    from AppKit import NSWorkspace
    workspace = NSWorkspace.sharedWorkspace()
    if name.strip():
        from jarvis.tools.windows import _running_app  # spoken-name matching ("Chrome", "Crohn")
        wanted = _running_app(name)
        app = next((a for a in workspace.runningApplications() if a.localizedName() == wanted), None)
        if app is None:
            raise LookupError(f"{name} isn't open.")
    else:
        app = _really_in_front() or workspace.frontmostApplication()
    AS = _ax()
    element = AS.AXUIElementCreateApplication(app.processIdentifier())
    AS.AXUIElementSetMessagingTimeout(element, 1.0)  # a hung app mustn't hang Jarvis
    if app.localizedName() == CHROME:
        _open_pages(app.processIdentifier(), element)
    elif app.localizedName() in MANUAL_AX_APPS:
        AS.AXUIElementSetAttributeValue(element, "AXManualAccessibility", True)
    return app.localizedName(), element


def _really_in_front():
    """The app the keys go to, asked of Accessibility. NSWorkspace can still name the app before for a moment: Jarvis read another app's
    window while Chrome was in front, and a phone number went into the "Team name" box (2026-12-27)."""
    from AppKit import NSRunningApplication
    AS = _ax()
    anywhere = AS.AXUIElementCreateSystemWide()
    AS.AXUIElementSetMessagingTimeout(anywhere, 1.0)
    front = _get(anywhere, "AXFocusedApplication")
    if front is None:
        return None
    err, pid = AS.AXUIElementGetPid(front, None)
    # The keys may be in Jarvis's own window, which is never what is meant: then the app behind it is.
    return NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) if err == 0 and pid != events.ui_pid() else None


def _open_pages(pid: int, element):
    """Asks Chrome to publish what is in its pages, once for each run of Chrome."""
    if pid in _asked_at:
        return
    err = _ax().AXUIElementSetAttributeValue(element, CHROME_SWITCH, True)
    if err == NOT_IMPLEMENTED:  # what Chrome 159 answers; whether its pages open all the same only the page can show
        print(f"[ui] Chrome answered {CHROME_SWITCH} with 'not implemented'; looking whether the page opens")
    elif err != 0:
        print(f"[ui] Chrome didn't take {CHROME_SWITCH} (error {err}): its pages may stay unreadable")
        return  # asked again next time
    _asked_at[pid] = time.monotonic()


def page_building(app_element) -> bool:
    """Whether Chrome was asked for its pages so lately that one may still be on its way."""
    err, pid = _ax().AXUIElementGetPid(app_element, None)
    return err == 0 and time.monotonic() - _asked_at.get(pid, float("-inf")) < PAGE_BUILD


def _label(element) -> str:
    for attribute in ("AXTitle", "AXDescription", "AXValue", "AXHelp"):
        value = _get(element, attribute)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:80]
    # A sidebar row or a link is often unlabelled itself, with its text in a child.
    for child in (_get(element, "AXChildren") or [])[:3]:
        if _get(child, "AXRole") == "AXStaticText":
            value = _get(child, "AXValue")
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:80]
    return ""


def _window_controls(app_element) -> list[tuple[str, str, object]]:
    """(label, role, element) of pressable controls in the app's front window, top to bottom."""
    window = _get(app_element, "AXFocusedWindow") or _get(app_element, "AXMainWindow")
    if window is None:
        windows = _get(app_element, "AXWindows") or []
        window = windows[0] if windows else None
    if window is None:
        return []
    found, stack, seen = [], [(window, 0)], 0
    while stack and seen < MAX_NODES:
        element, depth = stack.pop()
        seen += 1
        role = _get(element, "AXRole") or ""
        if role in PRESSABLE and "AXPress" in _actions(element):
            label = _label(element)
            if label:
                found.append((label, role, element))
        if depth < MAX_DEPTH:
            children = _get(element, "AXChildren") or []
            stack.extend((c, depth + 1) for c in reversed(children))
    return found


def _menu_items(app_element) -> list[tuple[str, str, object]]:
    """Every menu item as ("File > Save", role, element). Readable while the menus are closed."""
    bar = _get(app_element, "AXMenuBar")
    found = []

    def walk(element, path, depth):
        for child in _get(element, "AXChildren") or []:
            role = _get(child, "AXRole")
            title = _get(child, "AXTitle")
            if role in ("AXMenuBarItem", "AXMenuItem") and isinstance(title, str) and title.strip():
                label = f"{path} > {title}" if path else title
                if _get(child, "AXEnabled") is not False:
                    found.append((label, role, child))
                if depth < 3:
                    walk(child, label, depth + 1)
            elif role == "AXMenu" and depth < 4:
                walk(child, path, depth)

    if bar is not None:
        walk(bar, "", 0)
    return [f for f in found if f[2] is not None and not f[0].startswith("Apple")]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9> ]+", "", text.lower().replace("…", "").replace("...", "")).strip()


def _find(target: str, app: str = ""):
    """(app name, label, element) for the control the user named. Raises LookupError, with what
    is there, when nothing or several things match."""
    name, app_element = _app(app)
    wanted = _norm(re.sub(r"^(?:the )|(?: (?:button|link|tab|menu|menu item|option|checkbox))$", "",
                          target.strip(), flags=re.I))
    if not wanted:
        raise ValueError("Say what to click")
    window = _window_controls(app_element)
    menus = _menu_items(app_element)

    def matches(items, test):
        hits, labels = [], set()
        for label, role, element in items:
            n = _norm(label)
            # A menu path also matches on its last part: "Save" finds "File > Save".
            if test(n) or (">" in n and test(n.rsplit(">", 1)[1].strip())):
                if label not in labels:
                    labels.add(label)
                    hits.append((label, role, element))
        return hits

    tests = [lambda n: n == wanted,
             lambda n: n.startswith(wanted + " ") or n.endswith(" " + wanted),
             lambda n: re.search(rf"\b{re.escape(wanted)}\b", n) is not None]
    if ">" in wanted:  # a spoken menu path: "file > new window"
        tests = [lambda n: n.replace(" > ", ">") == wanted.replace(" > ", ">").replace(" ", "")
                 or n == wanted] + tests
    for test in tests:
        # Window controls win over menu items: "Send" means the button in front of you.
        for items in (window, menus):
            hits = matches(items, test)
            if len(hits) == 1:
                return name, hits[0][0], hits[0][2]
            if len(hits) > 1:
                options = ", ".join(h[0] for h in hits[:5])
                raise LookupError(f"I see more than one {target} in {name}: {options}. Which one?")
    # Speech-to-text slips ("sent" for Send): the closest label, if it's close.
    labels = {_norm(label): (label, element) for label, _, element in window + menus}
    close = difflib.get_close_matches(wanted, labels, n=1, cutoff=0.8)
    if close:
        label, element = labels[close[0]]
        return name, label, element
    some = ", ".join(dict.fromkeys(label for label, _, _ in window[:12])) or "nothing I can press"
    raise LookupError(f"I can't find {target} in {name}. In its window I see: {some}.")


@tool("list_controls", "List the buttons, links and menus Jarvis can click in an app (default: the app in front).",
      {"app": {"type": "string"}}, needs_accessibility=True)
def list_controls(app: str = "") -> str:
    name, app_element = _app(app)
    window = list(dict.fromkeys(label for label, _, _ in _window_controls(app_element)))
    menus = [label for label, role, _ in _menu_items(app_element) if role == "AXMenuBarItem"]
    text = f"In {name}'s front window: {', '.join(window[:80]) or 'no clickable controls'}."
    return text + (f" Menus: {', '.join(menus)}." if menus else "")


@tool("click", "Click a button, link, tab, checkbox or menu item by its label, e.g. Send, Reply, "
               "File > New Window. In the app in front unless an app is named.",
      {"target": {"type": "string"}, "app": {"type": "string"}}, ["target"],
      action=True, confirm=lambda a: _confirm_click(a), direct=True, needs_accessibility=True)
def click(target: str, app: str = "") -> str:
    try:
        name, label, element = _find(target, app)
    except LookupError as e:
        if "more than one" in str(e) or app:
            raise
        # Many apps (WhatsApp, Electron apps, games, web canvases) hide their buttons from Accessibility: the
        # words on screen are found by text recognition instead, and clicked like a person would.
        if spot := click_by_text(target):
            return spot
        raise
    err = _ax().AXUIElementPerformAction(element, "AXPress")
    if err != 0:
        raise RuntimeError(f"{name} didn't let me press {label} (error {err})")
    return f"Clicked {label}."


def click_by_text(target: str) -> str | None:
    """Clicks the words target on the main screen, read by text recognition; None if they aren't there."""
    from jarvis.tools import screen
    words = re.escape(" ".join(target.split()))
    before = _front_pid(), _front_window(_front_pid())
    spot = (screen.find_text_on_screen(rf"^\W*{words}\W*$")  # a line that is just the label: a button
            or screen.find_text_on_screen(rf"\b{words}\b"))
    if not spot:
        return None
    if (_front_pid(), _front_window(_front_pid())) != before:  # reading the screen takes about a second
        raise LookupError(f"Another window came to the front while I looked for {target}, so I didn't click.")
    screen.click_point(*spot)
    print(f"[click] found {target!r} on screen by text recognition")
    return f"Clicked {target}."


def _confirm_click(args: dict) -> str:
    try:
        name, label, _ = _find(args["target"], args.get("app", ""))
    except LookupError:
        return f"Click {args['target']}?"
    return f"Click {label} in {name}?"


# ---- scroll: bound to one window, moved through its own scroll bar where it has one (jarvis/motion.py runs the steps) ------------
# The old scroll posted a wheel event at the middle of the front window's frame: whatever lay there got it, and it never looked whether
# anything moved, so "keep scrolling" was one step said as done (2026-12-20 23:35). Now the window is bound once by its window number,
# looked at before every step, and moved by its scroll bar (AXValue) or the scroll area's own page action; a wheel event goes only to
# that app's process, only where that window is its top one, and counts only if the page was seen to move.
STEP = {"little": 0.12, "steady": 0.1, "normal": 0.4, "page": 0.9}  # of one screenful
DEFAULT_PAGE = 0.08     # a screenful as a share of the whole when the content's size isn't published
MAX_SEARCH = 4000
TREE_WAIT = 0.3         # Chrome and Electron build their tree a moment after it is asked for (AXManualAccessibility, in _app())


def _set(element, attribute, value) -> bool:
    return _ax().AXUIElementSetAttributeValue(element, attribute, value) == 0


def _settable(element, attribute) -> bool:
    err, ok = _ax().AXUIElementIsAttributeSettable(element, attribute, None)
    return err == 0 and bool(ok)


def _act(element, action) -> bool:
    return _ax().AXUIElementPerformAction(element, action) == 0


_GET_WINDOW = None


def _window_id(element) -> int | None:
    """The window server's number for an AX window: the same number spaces.read() and CGWindowList use."""
    global _GET_WINDOW
    if _GET_WINDOW is None:
        import objc
        found = {}
        bundle = objc.loadBundle("HIServices", {}, bundle_path="/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework")
        objc.loadBundleFunctions(bundle, found, [("_AXUIElementGetWindow", b"i^{__AXUIElement=}o^I")])
        _GET_WINDOW = found["_AXUIElementGetWindow"]
    err, number = _GET_WINDOW(element, None)
    return int(number) if err == 0 and number else None


def _cg_window(number: int) -> dict | None:
    import Quartz
    info = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, number) or []
    return dict(info[0]) if info else None


def _top_window_at(pid: int, x: float, y: float) -> int | None:
    """The window of that process drawn on top at (x, y), among those on screen."""
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer", 0) == 0 and \
                b.get("X", 0) <= x < b.get("X", 0) + b.get("Width", 0) and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0):
            return int(w["kCGWindowNumber"])
    return None


def _top_at(x: float, y: float) -> tuple[int, int] | None:
    """(process, window number) of the ordinary window drawn on top at (x, y), whoever it belongs to."""
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        b = w.get("kCGWindowBounds") or {}
        if w.get("kCGWindowLayer", 0) == 0 and b.get("X", 0) <= x < b.get("X", 0) + b.get("Width", 0) and b.get("Y", 0) <= y < b.get("Y", 0) + b.get("Height", 0):
            return int(w["kCGWindowOwnerPID"]), int(w["kCGWindowNumber"])
    return None


def _front_window(pid: int) -> int | None:
    """The process's front ordinary window on this desktop, for an app that publishes no window to Accessibility (a game, a custom view)."""
    import Quartz
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, 0) or []:
        if w.get("kCGWindowOwnerPID") == pid and w.get("kCGWindowLayer", 0) == 0:
            return int(w["kCGWindowNumber"])
    return None


def _front_pid() -> int | None:
    from AppKit import NSWorkspace
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.processIdentifier() if app is not None else None


def _post_wheel(pid: int, x: float, y: float, pixels: int):
    import Quartz
    event = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitPixel, 1, pixels)
    Quartz.CGEventSetLocation(event, Quartz.CGPointMake(x, y))
    Quartz.CGEventPostToPid(pid, event)  # that app only: never whatever lies under the point


def _frame(element) -> tuple[float, float, float, float] | None:
    AS = _ax()
    position, size = _get(element, "AXPosition"), _get(element, "AXSize")
    if position is None or size is None:
        return None
    ok, p = AS.AXValueGetValue(position, AS.kAXValueCGPointType, None)
    fine, s = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
    return (p.x, p.y, s.width, s.height) if ok and fine else None


def _children(element) -> list:
    return list(_get(element, "AXChildren") or [])


def _scroll_areas(window) -> list:
    """Scroll areas in the window, biggest first; not into one another (a page's own boxes are the page's business)."""
    found, stack, seen = [], [window], 0
    while stack and seen < MAX_SEARCH:
        element = stack.pop()
        seen += 1
        if _get(element, "AXRole") == "AXScrollArea":
            if (frame := _frame(element)) and frame[2] > 60 and frame[3] > 60:
                found.append((frame[2] * frame[3], element))
            continue
        stack.extend(_children(element))
    return [e for _, e in sorted(found, key=lambda f: -f[0])]


def _text_length(content) -> int | None:
    n = _get(content, "AXNumberOfCharacters")
    return int(n) if isinstance(n, int) else None


def _running(name: str):
    from AppKit import NSWorkspace
    return next((a for a in NSWorkspace.sharedWorkspace().runningApplications() if a.localizedName() == name), None)


class ScrollTarget:
    """One window's main scroll area, bound once. jarvis/motion.py asks: check, position, at_edge, move, finder."""

    def __init__(self, app, pid, started, window, number, area, how):
        self.app, self.pid, self.started, self.window, self.number, self.area, self.how = app, pid, started, window, number, area, how
        self.bar = _get(area, "AXVerticalScrollBar") if area is not None else None
        content = _children(area) if area is not None else []
        self.content = next((c for c in content if _get(c, "AXRole") in ("AXWebArea", "AXTextArea", "AXGroup", "AXList", "AXTable", "AXOutline")), content[0] if content else None)
        self.document = _get(window, "AXDocument") if window is not None else None
        self.url = _get(self.content, "AXURL") if self.content is not None else None
        self.title = _get(window, "AXTitle") if window is not None else None
        self.checked = how != "blind"  # blind: the scroll is sent to that window, and nothing says whether it moved
        self.typed = _text_length(self.content) if self.content is not None else None
        # Our smallest step is a tenth of a screenful: a smaller change is the app settling, a bigger one not made by us is the user's.
        self.tolerance = 0.25 * STEP["steady"] * self._page() if how != "wheel" else 0.5 * self._page() * STEP["normal"]
        self.label = f"the {app} window" + (f" \u201c{self.title}\u201d" if isinstance(self.title, str) and self.title else "")

    # -- binding --
    @classmethod
    def bind(cls, app: str = "", there: bool = False) -> "ScrollTarget":
        """The window to scroll and the way to do it: its scroll bar, its scroll area's page action, an event to its process checked by
        the page's position, or, for the app in front only, "blind": an event to that window whose effect can't be read (Chrome or
        Electron with no tree, games, custom views). Raises motion.Stop with the reason when none will do."""
        from jarvis import motion, spaces
        try:
            name, app_element = _app(app)
        except LookupError as e:
            raise motion.Stop(str(e)) from e
        running = _running(name)
        if running is None:
            raise motion.Stop(f"{name} isn't open.")
        if running.isHidden():
            raise motion.Stop(f"{name} is hidden, so there's nothing on screen to scroll.")
        pid = running.processIdentifier()
        in_front = not there and _front_pid() == pid
        window = _get(app_element, "AXFocusedWindow") or _get(app_element, "AXMainWindow")
        if window is None and not in_front:
            raise motion.Stop(f"{name} has no window here to scroll." if not there else
                              f"I can't reach that {name} window on the other desktop without bringing it here, so I haven't scrolled it.")
        if window is not None and _get(window, "AXMinimized"):
            raise motion.Stop(f"That {name} window is minimized.")
        number = _window_id(window) if window is not None else _front_window(pid)
        cg = _cg_window(number) if number else None
        if not cg or cg.get("kCGWindowOwnerPID") != pid:
            raise motion.Stop(f"I couldn't tell which {name} window to scroll, so I haven't.")
        if not cg.get("kCGWindowIsOnscreen") and not there:
            raise motion.Stop(f"That {name} window isn't on this desktop, so I haven't scrolled it.")
        areas = _scroll_areas(window) if window is not None else []
        if not areas and window is not None and name in MANUAL_AX_APPS:
            time.sleep(TREE_WAIT)  # asked for in _app() just now: the first look can come before the tree is built
            areas = _scroll_areas(window)
        started = spaces.started(pid)
        if areas:
            area = areas[0]
            bar = _get(area, "AXVerticalScrollBar")
            if bar is not None and _settable(bar, "AXValue"):
                how = "bar"
            elif "AXScrollDownByPage" in _actions(area):
                how = "page"
            elif cg.get("kCGWindowIsOnscreen"):
                how = "wheel"
            else:
                raise motion.Stop(f"{name} only scrolls under the pointer, and that window isn't on this desktop, so I haven't.")
            target = cls(name, pid, started, window, number, area, how)
            if target.position() is not None:
                return target
        if not in_front:
            raise motion.Stop(f"I can't see {name}'s page move unless it's in front, so I haven't scrolled it.")
        # What worked before this round, kept: a scroll sent to the window in front, now to that window's own process only.
        return cls(name, pid, started, window, number, None, "blind")

    @classmethod
    def way(cls, app: str) -> str:
        """For the live probe: how bind() would scroll that app if it were in front, or why it wouldn't. Moves nothing."""
        from jarvis import motion
        global _front_pid
        real = _front_pid
        try:
            pid = getattr(_running(app), "processIdentifier", lambda: None)()
            _front_pid = lambda: pid
            return cls.bind(app).how
        except motion.Stop as e:
            return f"refused: {e}"
        finally:
            _front_pid = real

    # -- before every step --
    def check(self, since: float = 0.0):
        from jarvis import motion, spaces
        cg = _cg_window(self.number)
        if cg is None or cg.get("kCGWindowOwnerPID") != self.pid or (self.started and (now := spaces.started(self.pid)) and abs(now - self.started) > 1):
            raise motion.Stop(f"That {self.app} window was closed, so I stopped.")
        if self.how == "blind":
            return self._check_blind(cg)
        if _get(self.window, "AXRole") is None:
            raise motion.Stop(f"{self.app} stopped answering, so I stopped.")
        if _get(self.window, "AXMinimized"):
            raise motion.Stop(f"That {self.app} window was minimized, so I stopped.")
        if self.how == "wheel" and not cg.get("kCGWindowIsOnscreen"):
            raise motion.Stop(f"That {self.app} window left this desktop, so I stopped.")
        if self.document is not None and _get(self.window, "AXDocument") != self.document:
            raise motion.Stop("Another document came up in that window, so I stopped.")
        if self.content is not None and self.url is not None and _get(self.content, "AXURL") != self.url:
            raise motion.Stop("The page in that window changed, so I stopped.")
        if self.document is None and self.url is None and _get(self.window, "AXTitle") != self.title:
            raise motion.Stop("What's in that window changed, so I stopped.")
        if _get(self.window, "AXSheets"):
            raise motion.Stop(f"{self.app} is asking something in that window, so I stopped.")
        if self.typed is not None and _text_length(self.content) != self.typed:
            raise motion.Stop("You're typing there, so I stopped.")

    def _check_blind(self, cg):
        from jarvis import motion
        if not cg.get("kCGWindowIsOnscreen") or self.window is not None and _get(self.window, "AXMinimized"):
            raise motion.Stop(f"That {self.app} window isn't on screen any more, so I stopped.")
        if self.window is not None and _get(self.window, "AXTitle") != self.title:
            raise motion.Stop("What's in that window changed, so I stopped.")
        x, y = self._spot(cg)
        if _top_at(x, y) != (self.pid, self.number):
            raise motion.Stop(f"Something else is over that {self.app} window now, so I stopped.")

    def _spot(self, cg=None) -> tuple[float, float]:
        """The middle of what is scrolled: the scroll area if there is one, else the window."""
        view = _frame(self.area) if self.area is not None else None
        if view is None:
            b = (cg or _cg_window(self.number) or {}).get("kCGWindowBounds") or {}
            view = (b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0))
        return view[0] + view[2] / 2, view[1] + view[3] / 2

    def _page(self) -> float:
        """One screenful as a share of the whole scroll range."""
        view, whole = _frame(self.area), _frame(self.content) if self.content is not None else None
        if view and whole and whole[3] > view[3] + 1:
            return min(1.0, view[3] / (whole[3] - view[3]))
        return DEFAULT_PAGE

    def position(self) -> float | None:
        """0 at the top, 1 at the bottom; None when it can't be read (blind)."""
        if self.area is None:
            return None
        if self.bar is not None and isinstance(value := _get(self.bar, "AXValue"), (int, float)):
            return float(value)
        view, whole = _frame(self.area), _frame(self.content) if self.content is not None else None
        if view and whole and whole[3] > view[3] + 1:
            return max(0.0, min(1.0, (view[1] - whole[1]) / (whole[3] - view[3])))
        return None

    def at_edge(self, direction: str, where: float) -> bool:
        return where >= 0.999 if direction == "down" else where <= 0.001

    def move(self, direction: str, amount: str, allowed):
        from jarvis import motion
        sign = 1 if direction == "down" else -1
        if self.how == "bar":
            now = self.position()
            if not allowed():
                return
            if not _set(self.bar, "AXValue", max(0.0, min(1.0, now + sign * STEP[amount] * self._page()))):
                raise motion.Stop(f"{self.app} wouldn't let me move that page, so I stopped.")
        elif self.how == "page":
            if not allowed():
                return
            if not _act(self.area, "AXScrollDownByPage" if sign > 0 else "AXScrollUpByPage"):
                raise motion.Stop(f"{self.app} wouldn't let me move that page, so I stopped.")
        elif self.how == "blind":
            cg = _cg_window(self.number) or {}
            x, y = self._spot(cg)
            if _top_at(x, y) != (self.pid, self.number):
                raise motion.Stop(f"Something else is over that {self.app} window now, so I stopped.")
            height = (_frame(self.area) or (0, 0, 0, (cg.get("kCGWindowBounds") or {}).get("Height", 600)))[3] if self.area is not None else \
                (cg.get("kCGWindowBounds") or {}).get("Height", 600)
            if not allowed():
                return
            _post_wheel(self.pid, x, y, -sign * max(1, round(height * STEP[amount])))
        else:
            view = _frame(self.area)
            if view is None:
                raise motion.Stop(f"That {self.app} window changed, so I stopped.")
            x, y = view[0] + view[2] / 2, view[1] + view[3] / 2
            if _top_window_at(self.pid, x, y) != self.number:
                raise motion.Stop(f"Another {self.app} window is over that one, so I stopped.")
            if not allowed():
                return
            _post_wheel(self.pid, x, y, -sign * max(1, round(view[3] * STEP[amount])))
            before, end = self.position(), time.monotonic() + 0.15
            while time.monotonic() < end and self.position() == before:  # the app takes the event in its own time; bounded
                time.sleep(0.02)

    # -- "until the comparison table" --
    def finder(self, words: str):
        """() -> True once the words are on screen in that scroll area. Stop when they aren't in it at all: no endless search."""
        from jarvis import motion
        if self.area is None:
            raise motion.Stop(f"I can't read {self.app}'s page, so I can't tell when \u201c{words}\u201d is in view.")
        wanted = _norm(words)
        found = self._find_text(wanted)
        if found is None:
            raise motion.Stop(f"I can't find \u201c{words}\u201d in that window.")
        return lambda: self._in_view(found)

    def _find_text(self, wanted: str):
        stack, seen = [self.area], 0
        while stack and seen < MAX_SEARCH:
            element = stack.pop()
            seen += 1
            role = _get(element, "AXRole")
            if role == "AXTextArea" and isinstance(value := _get(element, "AXValue"), str):
                at = _norm_index(value, wanted)
                if at is not None:
                    return (element, at, len(wanted))
                continue
            if role in ("AXStaticText", "AXHeading", "AXCell", "AXTable") and wanted in _norm(_label(element)):
                return (element, None, 0)
            stack.extend(reversed(_children(element)))
        return None

    def _in_view(self, found) -> bool:
        element, at, length = found
        if at is None:
            frame = _frame(element)
        else:
            AS = _ax()
            err, bounds = AS.AXUIElementCopyParameterizedAttributeValue(element, "AXBoundsForRange", AS.AXValueCreate(AS.kAXValueCFRangeType, (at, max(1, length))), None)
            ok, rect = AS.AXValueGetValue(bounds, AS.kAXValueCGRectType, None) if err == 0 and bounds is not None else (False, None)
            frame = (rect.origin.x, rect.origin.y, rect.size.width, rect.size.height) if ok else None
        view = _frame(self.area)
        return bool(frame and view and view[1] <= frame[1] and frame[1] + min(frame[3], 40) <= view[1] + view[3])


def _norm_index(text: str, wanted: str) -> int | None:
    at = text.lower().find(wanted)
    return at if at >= 0 else None


def _times_said(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n} times")


# What the tool returns is what is said (direct=True), and jarvis/delivery.py keeps it silent when it worked and can be seen, unless the
# words hold something notable (not, only, already, n't...). So: a plain "Scrolled ..." when it went as asked; a failure is raised, and
# said as its reason; something the user should hear carries those words.
@tool("scroll", "Scroll a window. Only fill in what the user said; nothing given repeats the last scroll.",
      {"direction": {"type": "string", "enum": ["up", "down"]},
       "times": {"type": "integer", "description": "how many times or pages"},
       "seconds": {"type": "number"},
       "until": {"type": "string", "description": "stopped (keep going), bottom, top, or the words to reach"},
       "amount": {"type": "string", "enum": ["little", "normal", "page"]},
       "change": {"type": "string", "enum": ["faster", "slower", "reverse", "pause", "resume", "stop"], "description": "to the scrolling going on"},
       "app": {"type": "string"}}, [],
      action=True, confirm=lambda a: f"Scroll {a.get('direction') or 'again'}?", direct=True, needs_accessibility=True)
def scroll(direction: str = "", times: int = 0, seconds: float = 0, until: str = "", amount: str = "", change: str = "", app: str = "",
           _there: bool = False):
    from jarvis import motion
    from jarvis.tools.registry import ToolResult
    last = motion.last()
    follow = not direction  # "more", "twice more", "keep going": about the window just scrolled; a said direction is about the one in front
    same_place = last is not None and (not app or _norm(app) in _norm(last.target.app))
    if motion.active() and same_place and not change and not (times or seconds or until):
        # Said while it goes on: "the other way" / "go back up" turns it round; "more" or "keep going" leaves it going.
        change = "reverse" if direction and direction != last.direction else "resume"
    if change and motion.active() and same_place:
        if change == "stop":
            motion.cancel()
            return ToolResult(f"Scrolled {last.direction} {_times_said(last.steps)}, then stopped as asked.", status="verified")
        motion.change(change)
        return ToolResult(f"Scrolled {change}." if change in ("faster", "slower") else
                          f"Scrolled {last.direction}, {'paused' if change == 'pause' else 'going on'}.", status="verified")
    recent = motion.snapshot() if same_place else {}
    if change in ("stop", "faster", "slower", "pause"):
        return ToolResult("I'm not scrolling anything right now.")
    if change == "reverse" and recent:
        direction = "up" if recent["direction"] == "down" else "down"
    if change == "resume" and recent:
        until, direction = until or ("stopped" if recent.get("until") or recent.get("remaining") is None else ""), direction or recent["direction"]
        times = times or (0 if until else 1)
    if not direction:
        if not recent:
            return ToolResult("Which way, up or down?")
        direction = recent["direction"]
        amount = amount or recent.get("amount", "normal")
    if direction not in ("up", "down"):
        return ToolResult("Which way, up or down?")
    amount = amount if amount in ("little", "normal", "page") else "normal"
    if until and not times and not seconds and amount == "normal":
        amount = "steady"
    times = max(0, int(times or 0))
    target = last.target if follow and recent and last is not None else ScrollTarget.bind(app, there=_there)  # motion.Stop is said as it is
    if not target.checked and (until or seconds or times > motion.BLIND_MOST):
        # Going on by itself needs to see the page move, to stop at the end and to notice the user taking over.
        raise motion.Stop(f"I can't see {target.app}'s page move, so I can't keep scrolling it by myself; "
                          f"I can scroll it a set number of times, up to {motion.BLIND_MOST}.")
    op = motion.start("scroll", target, direction, times=times, seconds=float(seconds or 0), until=until, amount=amount,
                      speed=last.speed if recent and last is not None and until else 1.0)
    if not op.live and not op.steps:
        op.told = True
        if op.status == "done":  # already at that edge: nothing moved, and nothing was wrong
            return ToolResult(op.reason)
        raise motion.Stop(op.reason)
    if not target.checked:
        # Sent to that window's process only, while it was the top window there; whether the page moved can't be read. The user sees it.
        result = ToolResult(f"Scrolled {direction}: sent {_times_said(times or 1)} to {target.label}; whether it moved can't be read there.",
                            status="unverified")
        result.hushed = True
        return result
    if op.live:
        end = {"stopped": "you say stop", "bottom": "the bottom", "top": "the top", "": "done"}.get(op.until, f"the {op.until} is in view")
        return ToolResult(f"Scrolled {direction}; it goes on by itself until {end}.", status="verified")
    op.told = True
    if op.status == "done" and not op.reason.startswith("That's the"):
        return ToolResult(f"Scrolled {direction} {_times_said(op.steps)}.", status="verified")
    return ToolResult(f"{op.reason} I scrolled {direction} {_times_said(op.steps)} of what you asked." if op.remaining else op.reason, status="partial")


# Form filling (jarvis/form_mode.py). Fields are found the same way as buttons, by their label.
TEXT_ROLES = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXSecureTextField"}


def _field_label(element) -> str:
    """A text field's own value is what's typed in it, so it's labelled by its title, placeholder,
    or the label element the page ties to it."""
    for attribute in ("AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp"):
        value = _get(element, attribute)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:80]
    title_element = _get(element, "AXTitleUIElement")
    if title_element is not None:
        for attribute in ("AXValue", "AXTitle", "AXDescription"):
            value = _get(title_element, attribute)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:80]
    return ""


def is_secure(element) -> bool:
    return "AXSecureTextField" in (_get(element, "AXRole"), _get(element, "AXSubrole"))


def text_fields(app: str = "") -> tuple[str, list[tuple[str, object]]]:
    """(app name, [(label, element)]) for the labelled text fields in the front window."""
    name, app_element = _app(app)
    fields, page = _scan_fields(app_element)
    while not page and page_building(app_element):
        time.sleep(0.2)
        fields, page = _scan_fields(app_element)
    if name == CHROME:
        print(f"[ui] Chrome's page {'can' if page else 'can not'} be read; {len(fields)} labelled boxes")
    return name, fields


def _scan_fields(app_element) -> tuple[list[tuple[str, object]], bool]:
    """(labelled text fields of the front window, whether a web page with something in it was among what was read)."""
    window = _get(app_element, "AXFocusedWindow") or _get(app_element, "AXMainWindow")
    fields, page, stack, seen = [], False, [(window, 0)] if window is not None else [], 0
    while stack and seen < MAX_NODES:
        element, depth = stack.pop()
        seen += 1
        role, subrole = _get(element, "AXRole"), _get(element, "AXSubrole")
        page = page or role == "AXWebArea" and bool(_get(element, "AXChildren"))
        if role in TEXT_ROLES or subrole == "AXSecureTextField":
            label = _field_label(element)
            if label:
                fields.append((label, element))
            continue
        if depth < MAX_DEPTH:
            stack.extend((c, depth + 1) for c in reversed(_get(element, "AXChildren") or []))
    return fields, page


def focus_field(label: str, app: str = "") -> tuple[str, object]:
    """Puts the cursor in the field whose label matches. Returns (its label, element)."""
    import time
    wanted = _norm(re.sub(r"^(?:the |my )|(?: (?:field|box|input))$", "", label.strip(), flags=re.I))

    def match(fields):
        labels = {}
        for field_label, element in fields:
            labels.setdefault(_norm(field_label), (field_label, element))
        hits = [v for n, v in labels.items() if n == wanted] or \
               [v for n, v in labels.items() if re.search(rf"\b{re.escape(wanted)}\b", n)]
        if not hits:
            close = difflib.get_close_matches(wanted, labels, n=1, cutoff=0.75)
            hits = [labels[close[0]]] if close else []
        return hits

    name, fields = text_fields(app)
    hits = match(fields)
    if not hits:
        # Safari builds a page's accessibility tree on the first request: at first only its
        # address bar showed, and the page's fields a moment later.
        time.sleep(0.5)
        name, fields = text_fields(app)
        hits = match(fields)
    if len(hits) != 1:
        some = ", ".join(lab for lab, _ in fields[:10]) or "no labelled fields"
        what = "more than one" if hits else "no"
        raise LookupError(f"I see {what} field called {label}. The fields are: {some}.")
    field_label, element = hits[0]
    err = _ax().AXUIElementSetAttributeValue(element, "AXFocused", True)
    if err != 0:
        raise RuntimeError(f"{name} didn't let me move to {field_label} (error {err})")
    return field_label, element


def focused_element(app: str = ""):
    """The element with keyboard focus in the app (default: the one in front), or None."""
    _, app_element = _app(app)
    return _get(app_element, "AXFocusedUIElement")


def press(target: str, app: str = "") -> str:
    """Presses a control by label with no question: the caller has already asked."""
    name, label, element = _find(target, app)
    err = _ax().AXUIElementPerformAction(element, "AXPress")
    if err != 0:
        raise RuntimeError(f"{name} didn't let me press {label} (error {err})")
    return label


def find_label(target: str, app: str = "") -> str:
    """The label of the control that press(target) would press."""
    return _find(target, app)[1]
