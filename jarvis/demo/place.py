"""Where a demonstrated step belongs now: its window, the button that may have moved, and whether a condition holds.

Mac is the only part that touches the system (tests put a pretend one in its place). Place decides, and never guesses: Wait means "not there
yet, look again shortly", Trouble means "stop and say why". Coordinates are points, so a Retina screen or another resolution changes nothing.
This runs in the player's own small process, so it takes nothing from jarvis.tools, which would load all of Jarvis there.
"""

import re
import time

from jarvis.demo import know, steps
from jarvis.demo.know import called, named
from jarvis.demo.states import Eyes, Halted

NODES = 3000             # most elements looked through for a button that moved
WALK = 1.5               # seconds that looking may take
FIELDS = {"AXTextField", "AXTextArea", "AXComboBox", "AXSearchField", "AXSecureTextField"}
LIKE = 0.86              # a picture of a control this alike is that control...
CLEAR = 0.05             # ...when the next best place is at least this much worse
PATCH = (72, 40)         # points around a click kept as its picture, only for controls with no name
SCALES = (1.1, 0.9, 1.25, 0.8, 1.5, 0.67)   # a page zoomed or a font made bigger: tried only when nothing is found as it was
SIZES_EVERY = 2.0        # seconds between two looks in all those sizes: one takes half a second of processor time in a large window
SAME_SIZE = 3            # points
INSIDE_MOST = 300        # things in a scrolled view that are measured to know how long it is
TELLS = ("AXCreated", "AXUIElementDestroyed", "AXWindowCreated", "AXFocusedWindowChanged", "AXFocusedUIElementChanged", "AXTitleChanged", "AXValueChanged", "AXLayoutChanged", "AXLoadComplete", "AXRowCountChanged")


class Wait(Exception):
    """Not there yet. The message is what is said when it never comes."""


class Trouble(Exception):
    """Not safe to go on."""


class Finished(Exception):
    """What it was to go on until has come."""


class Already(Exception):
    """The step isn't needed: what it was to bring about is so."""


class Mac:
    MANY = ("AXRole", "AXTitle", "AXDescription", "AXPlaceholderValue", "AXHelp", "AXTitleUIElement", "AXEnabled", "AXChildren")

    def __init__(self):
        import ApplicationServices as AS
        import Quartz as Q
        self.AS, self.Q = AS, Q
        self._apps, self._number, self._bundles = {}, None, {}

    @staticmethod
    def pool():
        """What the system hands out in it is given back at its end. Nothing else does that in a thread without an event loop: reading Notes twice a
        second took the player to 340 MB in 12 seconds (2026-12-24)."""
        import objc
        return objc.autorelease_pool()

    # -- accessibility --
    def get(self, element, attribute):
        err, value = self.AS.AXUIElementCopyAttributeValue(element, attribute, None)
        return value if err == 0 else None

    def app(self, pid):
        if pid not in self._apps:
            self._apps[pid] = element = self.AS.AXUIElementCreateApplication(pid)
            self.AS.AXUIElementSetMessagingTimeout(element, 0.25)  # a hung app must not hang the player
            self.AS.AXUIElementSetAttributeValue(element, "AXManualAccessibility", True)  # Chrome and Electron name their buttons only when asked to
        return self._apps[pid]

    def frame(self, element):
        p, s = self.get(element, "AXPosition"), self.get(element, "AXSize")
        if p is None or s is None:
            return None
        ok, p = self.AS.AXValueGetValue(p, self.AS.kAXValueCGPointType, None)
        fine, s = self.AS.AXValueGetValue(s, self.AS.kAXValueCGSizeType, None)
        return (p.x, p.y, s.width, s.height) if ok and fine else None

    def several(self, element, children: bool) -> dict | None:
        """Its role, label, whether it can be used and, when asked for (a list can have thousands), what is in it: one question to the app instead of nine."""
        many = self.MANY if children else self.MANY[:-1]
        err, values = self.AS.AXUIElementCopyMultipleAttributeValues(element, many, 0, None)
        if err != 0 or len(values) != len(many):
            return None
        got = {k: None if isinstance(v, self.AS.AXValueRef) else v for k, v in zip(many, values)}  # an error comes as an AXValue
        return {"role": got["AXRole"] or "", "label": self.label(element, got), "enabled": got["AXEnabled"] is not False, **({"children": list(got["AXChildren"] or [])} if children else {})}

    def label(self, element, got=None) -> str:
        ask = lambda attribute: got[attribute] if got and attribute in got else self.get(element, attribute)
        role = ask("AXRole")
        for attribute in ("AXTitle", "AXDescription", *(() if role in FIELDS else ("AXValue",)), "AXPlaceholderValue", "AXHelp"):  # never what is typed in a field
            value = ask(attribute)
            if isinstance(value, str) and value.strip():
                return " ".join(value.split())[:80]
        if (title := ask("AXTitleUIElement")) is not None:
            value = self.get(title, "AXValue") or self.get(title, "AXTitle")
            if isinstance(value, str):
                return " ".join(value.split())[:80]
        return ""

    def role(self, element) -> str:
        return self.get(element, "AXRole") or ""

    def identifier(self, element) -> str:
        value = self.get(element, "AXIdentifier") or self.get(element, "AXDOMIdentifier")
        return value if isinstance(value, str) else ""

    def text(self, element) -> str:
        """What can be read in it, for "until it says ...": also what a field holds, unless that is private. It is compared and forgotten."""
        value = None if self.private(element) else self.get(element, "AXValue")
        return f"{self.label(element)} {value}" if isinstance(value, str) else self.label(element)

    def loading(self, element):
        """True or False for a page or a busy sign, None for anything else."""
        role = self.role(element)
        if role == "AXWebArea":
            if (loaded := self.get(element, "AXLoaded")) is not None:
                return not loaded
            return bool(self.get(element, "AXElementBusy"))
        return True if role == "AXBusyIndicator" else None

    def scrolled(self, element):
        """How far down a scrolled view is, 0 to 1; None when it has no scroll bar."""
        bar = self.get(element, "AXVerticalScrollBar")
        value = self.get(bar, "AXValue") if bar is not None else None
        return float(value) if isinstance(value, (int, float)) else None

    def enabled(self, element) -> bool:
        return self.get(element, "AXEnabled") is not False

    def children(self, element) -> list:
        return list(self.get(element, "AXChildren") or [])

    def parent(self, element):
        return self.get(element, "AXParent")

    def at(self, pid, x, y):
        err, element = self.AS.AXUIElementCopyElementAtPosition(self.app(pid), x, y, None)
        return element if err == 0 else None

    def owner(self, x, y):
        """The process a click there would reach, by the system's own account; None when it doesn't say."""
        whole = self.AS.AXUIElementCreateSystemWide()
        self.AS.AXUIElementSetMessagingTimeout(whole, 0.25)
        err, element = self.AS.AXUIElementCopyElementAtPosition(whole, x, y, None)
        if err != 0 or element is None:
            return None
        err, pid = self.AS.AXUIElementGetPid(element, None)
        return pid if err == 0 else None

    def rows(self, table) -> list:
        return list(self.get(table, "AXRows") or [])

    def show(self, element):
        """Scrolled into view, in its own scrolled view only: by the app itself, else by that view's scroll bar (AppKit's own views)."""
        if self.AS.AXUIElementPerformAction(element, "AXScrollToVisible") == 0:
            return
        area = element
        while area is not None and self.role(area) != "AXScrollArea":
            area = self.parent(area)
        bar = self.get(area, "AXVerticalScrollBar") if area is not None else None
        inside = [b for e in list(self.get(area, "AXContents") or [])[:INSIDE_MOST] if (b := self.frame(e))] if bar is not None else []
        if not inside or None in (view := self.frame(area), box := self.frame(element)):
            return
        top, bottom = min(b[1] for b in inside), max(b[1] + b[3] for b in inside)
        if (most := bottom - top - view[3]) > 0:
            self.AS.AXUIElementSetAttributeValue(bar, "AXValue", min(1.0, max(0.0, (box[1] + box[3] / 2 - top - view[3] / 2) / most)))

    def value(self, element):
        """Whether a checkbox is on: 0, 1, or 2 for neither."""
        value = self.get(element, "AXValue")
        return int(value) if isinstance(value, (int, float)) else None

    def stirs(self, pid, wake):
        """Calls wake whenever something changes in that app, until what is returned is called. None when the app doesn't tell."""
        import threading

        import objc
        AS, Q = self.AS, self.Q
        told = objc.callbackFor(AS.AXObserverCreate)(lambda *_: wake())
        err, observer = AS.AXObserverCreate(pid, told, None)
        if err != 0 or not any([AS.AXObserverAddNotification(observer, self.app(pid), name, None) == 0 for name in TELLS]):
            return None
        over, loops = threading.Event(), []

        def listen():
            loops.append(Q.CFRunLoopGetCurrent())
            Q.CFRunLoopAddSource(loops[0], AS.AXObserverGetRunLoopSource(observer), Q.kCFRunLoopDefaultMode)
            while not over.is_set():
                Q.CFRunLoopRunInMode(Q.kCFRunLoopDefaultMode, 2, False)
            told  # must live as long as the observer does

        def enough():
            over.set()
            if loops:
                Q.CFRunLoopStop(loops[0])
        threading.Thread(target=listen, name="stirs", daemon=True).start()
        return enough

    def chosen(self, element) -> bool:
        return bool(self.get(element, "AXSelected"))

    def progress(self, element):
        value, most = self.get(element, "AXValue"), self.get(element, "AXMaxValue")
        return float(value) / float(most or 1) if isinstance(value, (int, float)) else None

    def focused(self, pid):
        return self.get(self.app(pid), "AXFocusedUIElement")

    def private(self, element) -> bool:
        if element is None:
            return False
        if "AXSecureTextField" in (self.get(element, "AXRole"), self.get(element, "AXSubrole")):
            return True
        return self.role(element) in FIELDS and bool(steps.PRIVATE_RE.search(self.label(element)))

    def _window_number(self, element):
        if self._number is None:
            import objc
            found = {}
            bundle = objc.loadBundle("HIServices", {}, bundle_path="/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework")
            objc.loadBundleFunctions(bundle, found, [("_AXUIElementGetWindow", b"i^{__AXUIElement=}o^I")])
            self._number = found["_AXUIElementGetWindow"]
        err, number = self._number(element, None)
        return int(number) if err == 0 and number else None

    def ax_window(self, pid, number):
        return next((w for w in self.get(self.app(pid), "AXWindows") or [] if self._window_number(w) == number), None)

    def asking(self, pid):
        """(window number, title) when the app has a dialog or a sheet in front."""
        window = self.get(self.app(pid), "AXFocusedWindow")
        if window is None:
            return None
        if self.get(window, "AXSheets") or self.role(window) == "AXSheet":
            return -1, self.label(window)
        if self.get(window, "AXSubrole") in ("AXDialog", "AXSystemDialog") or self.get(window, "AXModal"):
            return self._window_number(window), self.label(window)
        return None

    # -- windows --
    def front(self):
        """The process whose window takes the keys. Asked of the system itself: NSWorkspace's answer goes stale in a process with no event loop."""
        whole = self.AS.AXUIElementCreateSystemWide()
        self.AS.AXUIElementSetMessagingTimeout(whole, 0.25)
        app = self.get(whole, "AXFocusedApplication")
        if app is not None:
            err, pid = self.AS.AXUIElementGetPid(app, None)
            if err == 0:
                return pid
        top = next((w for w in self.windows() if w["layer"] == 0), None)  # some apps publish nothing: the ordinary window on top
        return top["pid"] if top else None

    @staticmethod
    def _plain(w) -> dict:
        b = w.get("kCGWindowBounds") or {}
        return {"id": int(w["kCGWindowNumber"]), "pid": int(w.get("kCGWindowOwnerPID", 0)), "app": str(w.get("kCGWindowOwnerName") or ""), "title": str(w.get("kCGWindowName") or ""),
                "layer": int(w.get("kCGWindowLayer", 0)), "box": (b.get("X", 0), b.get("Y", 0), b.get("Width", 0), b.get("Height", 0)),
                "shown": bool(w.get("kCGWindowIsOnscreen")), "alpha": float(w.get("kCGWindowAlpha", 1))}

    def windows(self, everywhere=False) -> list[dict]:
        """From the front one back."""
        Q = self.Q
        which = Q.kCGWindowListOptionAll if everywhere else Q.kCGWindowListOptionOnScreenOnly
        # An app in full screen keeps its title bar as an unseen window in front of the real one: keys shown in Roblox were noted as typed there (2026-12-27).
        return [self._plain(w) for w in Q.CGWindowListCopyWindowInfo(which | Q.kCGWindowListExcludeDesktopElements, 0) or [] if w.get("kCGWindowAlpha", 1) > 0]

    def window(self, number):
        Q = self.Q
        found = Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionIncludingWindow, number) or []
        return self._plain(found[0]) if found else None

    def bundle(self, pid) -> str:
        if pid not in self._bundles:
            from AppKit import NSRunningApplication
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            self._bundles[pid] = str(app.bundleIdentifier() or "") if app else ""
        return self._bundles[pid]

    def bring(self, pid, number):
        """That window in front, because the user asked for something that needs it there."""
        from AppKit import NSRunningApplication
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.activateWithOptions_(2)  # NSApplicationActivateIgnoringOtherApps
        if (window := self.ax_window(pid, number)) is not None:
            self.AS.AXUIElementPerformAction(window, "AXRaise")

    def picture(self, number, box):
        """That part of that one window as grey points (one per point, so a sharper screen makes no difference); None without the permission."""
        import numpy as np
        shot = self._shot(number, self.Q.CGRectMake(*box))
        return None if shot is None else shot.mean(axis=2).astype(np.uint8)

    def colours(self, number):
        """All of that one window, blue, green and red: one dot to a point, and with frames.SHARP if its screen has them. For the moment of a click,
        never over and over (frames.py says why)."""
        import cv2

        from jarvis.demo.frames import SHARP, halved
        shot, w = self._shot(number, self.Q.CGRectNull, self.Q.kCGWindowImageBestResolution), self.window(number)
        if shot is None or w is None:
            return None
        size = (int(w["box"][2]), int(w["box"][3]))
        if shot.shape[1::-1] == size:
            return shot.copy(), None
        big = (size[0] * SHARP, size[1] * SHARP)
        sharp = shot.copy() if shot.shape[1::-1] == big else cv2.resize(shot, big, interpolation=cv2.INTER_LINEAR)
        return halved(sharp), sharp

    def _shot(self, number, box, dots=None):
        import numpy as np
        Q = self.Q
        if not Q.CGPreflightScreenCaptureAccess():  # first: asking for a picture without it can bring up the system's question
            return None
        image = Q.CGWindowListCreateImage(box, Q.kCGWindowListOptionIncludingWindow, number, Q.kCGWindowImageBoundsIgnoreFraming | (Q.kCGWindowImageNominalResolution if dots is None else dots))
        if image is None:
            return None
        w, h, row = Q.CGImageGetWidth(image), Q.CGImageGetHeight(image), Q.CGImageGetBytesPerRow(image)
        if not w or not h or Q.CGImageGetBitsPerPixel(image) != 32:
            return None
        data = np.frombuffer(Q.CGDataProviderCopyData(Q.CGImageGetDataProvider(image)), dtype=np.uint8)
        return data[:h * row].reshape(h, row)[:, :w * 4].reshape(h, w, 4)[:, :, :3]

    # -- the Mac itself --
    def may_press(self) -> bool:
        return bool(self.Q.CGPreflightPostEventAccess())

    def locked(self) -> bool:
        session = self.Q.CGSessionCopyCurrentDictionary()
        return not session or bool(session.get("CGSSessionScreenIsLocked")) or not session.get("kCGSSessionOnConsoleKey", True)

    def screens(self) -> tuple:
        Q = self.Q
        err, ids, n = Q.CGGetActiveDisplayList(16, None, None)
        return tuple((i, *(lambda b: (b.origin.x, b.origin.y, b.size.width, b.size.height))(Q.CGDisplayBounds(i))) for i in (ids or [])[:n])


def anchor(mac, pid, x, y, elements=None) -> dict | None:
    """What to recognise the thing clicked by, next time. elements: all that is in its window, None when that isn't known."""
    element, role, label = named(mac, pid, x, y)
    if element is None or (box := mac.frame(element)) is None:
        return None
    out = {"role": role, "label": label, "dx": x - box[0], "dy": y - box[1], "w": box[2], "h": box[3]}
    up = element
    for _ in range(8):  # in a table: which row
        if up is None:
            break
        if mac.role(up) == "AXRow":
            table = mac.parent(up)
            rows = mac.rows(table) if table is not None else []
            if up in rows:
                spot = mac.frame(up)
                out.update(row=rows.index(up), rows=len(rows), rx=x - spot[0], ry=y - spot[1])
                if name := know.steady(mac.identifier(table)) or mac.label(table):
                    out["table"] = name
            break
        up = mac.parent(up)
    if role in know.SURFACES:
        return out if "row" in out else None
    out.update(know.mark(mac, element, role, label, know.alike(mac, elements, out) if elements is not None else None))
    if not mac.enabled(element):
        out["off"] = True  # the app says so of a button that works: next time that isn't waited for
    if role in know.TOGGLES and (value := mac.value(element)) is not None:
        out["value"] = value
    return out


def looks(picture, patch, halted=lambda: False, sizes=True) -> list[tuple[float, int, int, float]]:
    """The two best places for the patch in the picture: (how alike, x, y, how much bigger). First as it was; then light on dark instead of dark on
    light; then in other sizes."""
    if len(found := _like(picture, patch)) < 2 or found[0][0] >= LIKE:
        return [(*f, 1.0) for f in found]
    if (other := _like(picture, 255 - patch))[0][0] >= LIKE:
        return [(*f, 1.0) for f in other]
    if not sizes:
        return [(*f, 1.0) for f in found]
    import cv2
    every = []
    for k in SCALES:
        if halted():
            raise Halted
        every += [(*f, k) for f in _like(picture, cv2.resize(patch, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR))]
    best = max(every, default=(*found[0], 1.0))
    h, w = patch.shape
    middle = lambda f: (f[1] + w * f[3] / 2, f[2] + h * f[3] / 2)
    rest = [f for f in every if abs(middle(f)[0] - middle(best)[0]) > w / 2 or abs(middle(f)[1] - middle(best)[1]) > h / 2]  # the same one in another size isn't a second one
    return [best, max(rest, default=(-1.0, 0, 0, 1.0))]


def _like(picture, patch) -> list[tuple[float, int, int]]:
    import cv2  # only when a control without a name has to be found by sight
    if picture is None or picture.shape[0] < patch.shape[0] or picture.shape[1] < patch.shape[1]:
        return []
    score = cv2.matchTemplate(picture, patch, cv2.TM_CCOEFF_NORMED)
    out = []
    for _ in range(2):
        _, best, _, (x, y) = cv2.minMaxLoc(score)
        out.append((float(best), x, y))
        h, w = patch.shape[0] // 2, patch.shape[1] // 2
        score[max(0, y - h):y + h + 1, max(0, x - w):x + w + 1] = -1
    return out


class Place:
    def __init__(self, demo: dict, mac, *, exact=False, each_row=False, number=None):
        self.halted = lambda: False   # the player's: a stop or another order came, so a look is broken off
        self.demo, self.mac, self.exact, self.each_row = demo, mac, exact, each_row
        self.at = {}            # index of a demonstrated window -> the window it is now
        self.first = number     # the window the user picked, instead of the one it was shown in
        self.round = 0
        self._asked = (0.0, None)
        self._seen_progress = False
        self._sure = {}         # which control a name was found to be, and when: a click ten times a second isn't looked up each time
        self.found = (None, None, False)   # what the last look found: the element, its frame, and whether it lies elsewhere than shown or than last time
        self._sized = 0.0       # when a picture was last looked for in other sizes, in vain
        self.passive = False    # looking only: nothing is scrolled
        self._lay = {}          # where in its window each one was last found
        self.pressed = set()    # what was clicked in this playing
        self.screens = mac.screens()

    @property
    def mac(self):
        return self._mac

    @mac.setter
    def mac(self, mac):
        self._mac = Eyes(mac, lambda: self.halted())

    # -- windows --
    def window(self, i: int) -> dict:
        """That window as it is now. Trouble when it is gone or can't be told from others."""
        shown = self.demo["windows"][i]
        if i in self.at:
            now = self.mac.window(self.at[i]["id"])
            if now is None or now["pid"] != self.at[i]["pid"]:
                raise Trouble(f"That {shown['app']} window was closed.")
            if not now["shown"]:
                raise Trouble(f"That {shown['app']} window isn't on screen any more.")
            self.at[i] = now
            return now
        there = [w for w in self.mac.windows() if w["layer"] == 0 and w["box"][2] > 60 and w["box"][3] > 60 and w["id"] not in [a["id"] for a in self.at.values()]]
        mine = [w for w in there if self.mac.bundle(w["pid"]) == shown["bundle"] and w["app"] == shown["app"]] if shown["bundle"] else [w for w in there if w["app"] == shown["app"]]
        found = [w for w in mine if w["id"] == self.first] if i == 0 and self.first else [w for w in mine if (w["id"], w["pid"]) == (shown.get("id"), shown.get("pid"))]
        if not found and not (i == 0 and self.first):
            found = [w for w in mine if w["title"] and w["title"] == shown.get("title")]
            if not found and len(mine) == 1 and i == 0:
                found = mine
        if len(found) != 1:
            if not mine:
                raise Wait(f"There's no {shown['app']} window on screen.")
            raise Wait(f"I can't tell which {shown['app']} window you mean." if len(found) > 1 or i == 0 else f"The {shown['app']} window that came up when you showed me isn't there.")
        self.at[i] = found[0]
        return found[0]

    def bring(self):
        w = self.window(0)
        self.mac.bring(w["pid"], w["id"])

    def spot(self, e: dict) -> tuple[float, float]:
        """Where a mouse position lies now, in the whole desktop's points."""
        if e.get("bar"):
            return e["x"], e["y"]
        shown, now = self.demo["windows"][e["w"]], self.window(e["w"]) if e["w"] not in self.at else self.at[e["w"]]
        x, y, w, h = now["box"]
        sx, sy = (1, 1) if self._same_size(shown, now) else (w / shown["w"], h / shown["h"])
        return x + e["x"] * sx, y + e["y"] * sy

    @staticmethod
    def _same_size(shown, now) -> bool:
        return abs(shown["w"] - now["box"][2]) <= SAME_SIZE and abs(shown["h"] - now["box"][3]) <= SAME_SIZE

    # -- before anything is pressed --
    def health(self):
        if self.mac.locked():
            raise Trouble("The screen is locked.")
        if not self.mac.may_press():
            raise Trouble("I'm not allowed to press keys or click any more. That's Accessibility, in System Settings.")
        if self.mac.screens() != self.screens:
            self.screens = self.mac.screens()
            raise Trouble("A screen was connected or taken away.")

    def guard(self, e: dict):
        """The cheap look right before a press, and while something is held."""
        shown, now = self.demo["windows"][e["w"]], self.window(e["w"])
        if self.mac.front() != now["pid"]:
            raise Trouble(f"{shown['app']} isn't in front any more.")
        at, asking = self._asked
        if time.monotonic() - at > 0.1:
            asking = self.mac.asking(now["pid"])
            self._asked = (time.monotonic(), asking)
        if asking and asking[0] not in [w["id"] for w in self.at.values()] and not self._expected(asking):
            raise Trouble(f"{shown['app']} is asking something{': ' + asking[1] if asking[1] else ''}.")

    def only_tells(self, e) -> bool:
        """What came up over the window has nothing in it to press or fill in ("Saving…"): it goes away by itself."""
        now = self.at.get(e["w"])
        if not now or self.mac.front() != now["pid"]:
            return False
        if not self.mac.asking(now["pid"]):
            return True  # gone since
        sheets = [el for el in self.walk(now) if self.mac.role(el) == "AXSheet"]
        return bool(sheets) and not any(self._inside(s) for s in sheets)

    def _inside(self, sheet) -> bool:
        stack = list(self.mac.children(sheet))
        while stack:
            el = stack.pop()
            if self.mac.role(el) in know.CONTROLS:
                return True
            stack.extend(self.mac.children(el))
        return False

    def _expected(self, asking) -> bool:
        """A dialog that came up during the demonstration too."""
        return any(w.get("dialog") and (w.get("title") or "") == (asking[1] or "") for w in self.demo["windows"])

    def ready(self, e: dict) -> tuple[float, float] | None:
        """Where to press now (None for a key). Wait: not there yet."""
        self.mac.fresh()
        self.found = (None, None, False)
        try:
            self.guard(e)
        except Trouble as t:
            if self.demo["windows"][e["w"]].get("dialog") and e["w"] not in self.at:
                raise Wait(str(t)) from t
            if self.only_tells(e):
                raise Wait(str(t)) from t
            raise
        now = self.at[e["w"]]
        if e["k"] in ("key", "keyup", "fill"):
            if self.mac.private(self.mac.focused(now["pid"])):
                raise Trouble("The cursor is in a password or code field.")
            if e.get("f") and not self.exact:
                self._cursor(now, e["f"])
            return None
        if e["k"] == "scroll":
            x, y = self.spot(e)
            return self._clear(e, now, x, y)
        shown, known = self.demo["windows"][e["w"]], e.get("a")
        x, y = self.spot(e)
        if self.each_row and known and "row" in known:
            return self._clear(e, now, *self._row(now, known))
        if e.get("did", {}).get("value") is not None and not self.exact:
            self._needed(now, e, x, y)
        same = self._same_size(shown, now) or e.get("bar")
        if self.exact and same:
            self._harmless(now, known, x, y)
            return self._clear(e, now, x, y)
        if known and (known["label"] or known.get("id")):
            return self._clear(e, now, *self._named(now, known, x, y))
        if known and "near" in known and not self._still(now, known, x, y):  # no name, but it isn't lying there any more
            if "v" not in e:
                return self._clear(e, now, *self._named(now, known, x, y))
            x, y = self._seen(now, e, x, y, False)
        elif "v" in e:
            x, y = self._seen(now, e, x, y, same)
        elif not same:
            raise Trouble(f"The {shown['app']} window has another size now, and I can't recognise what you clicked there.")
        elif known and not self._still(now, known, x, y):
            raise Wait("What you clicked isn't there any more.")
        self._harmless(now, known, x, y)
        return self._clear(e, now, x, y)

    def _harmless(self, now, known, x, y):
        """Found by its place or its looks only: then nothing that sends, deletes or pays may lie there."""
        _, _, label = named(self.mac, now["pid"], x, y)
        if label and (steps.ASK_RE.search(label) or steps.YOURS_RE.search(label)) and label != (known or {}).get("label"):
            raise Trouble(f"There's a {label} button there now, and that isn't what you showed me.")

    def _still(self, now, known, x, y) -> bool:
        """The same kind of thing, as big, lies under that point as it did."""
        element, role, label = named(self.mac, now["pid"], x, y)
        box = self.mac.frame(element) if element is not None else None
        return bool(box) and role == known["role"] and label == known["label"] and abs(box[2] - known["w"]) <= SAME_SIZE and abs(box[3] - known["h"]) <= SAME_SIZE and \
            abs(x - box[0] - known["dx"]) <= SAME_SIZE and abs(y - box[1] - known["dy"]) <= SAME_SIZE and (know.fits(self.mac, element, known) or self._as_before(now, known, element))

    def _as_before(self, now, known, element) -> bool:
        """One of several with nothing at all to tell them by, in its old place: right when there are as many as then, in the same order."""
        if known.get("own") != [] or known.get("near"):
            return False
        same = know.alike(self.mac, list(self.walk(now)), known)
        return len(same) == known["twins"] and same[known["nth"]] == element

    def _clear(self, e, now, x, y):
        """Nothing else lies over it."""
        if e.get("bar"):
            return x, y
        top = next((w for w in self.mac.windows() if w["alpha"] > 0 and w["box"][0] <= x < w["box"][0] + w["box"][2] and w["box"][1] <= y < w["box"][1] + w["box"][3]
                    and (w["layer"] == 0 or w["pid"] == now["pid"])), None)
        if e.get("pop"):
            if not top or top["pid"] != now["pid"] or top["layer"] == 0:
                raise Wait("The menu you used didn't open.")
        elif not top or top["id"] != now["id"] or self.mac.owner(x, y) not in (None, now["pid"]):  # the second catches a notification lying there
            raise Wait(f"Something else is over that spot in {now['app']}.")
        return x, y

    def _named(self, now, known, x, y):
        element, role, label = named(self.mac, now["pid"], x, y)
        name, at = called(known), (x, y)
        single = known.get("twins") in (None, 1)
        here = element is not None and role == known["role"] and label == known["label"] and (bool(label) or know.steady(self.mac.identifier(element)) == known.get("id"))
        sure = self._sure.get(id(known))
        if not (here and single and sure and sure[0] == element and time.monotonic() - sure[1] < 1):
            # In its old place there can be another one of the same name: what stands around it is looked at too.
            if not (here and known.get("own") != [] and know.fits(self.mac, element, known)):
                try:
                    element = know.which(self.mac, list(self.walk(now)), known)
                except know.Not as n:
                    raise Wait(str(n).replace("hasn't appeared", "isn't there any more") if sure else str(n)) from n
            self._sure[id(known)] = (element, time.monotonic())
        box = self.mac.frame(element)
        if not box or not box[2] or not box[3]:
            raise Wait(f"I can't find {name}.")
        x = box[0] + known["dx"] * (box[2] / known["w"] if known["w"] and abs(box[2] - known["w"]) > SAME_SIZE else 1)
        y = box[1] + known["dy"] * (box[3] / known["h"] if known["h"] and abs(box[3] - known["h"]) > SAME_SIZE else 1)
        if not self.mac.enabled(element) and not known.get("off"):
            raise Wait(f"{name[0].upper() + name[1:]} is there but can't be pressed yet.")
        if role not in ("AXMenuItem", "AXMenuBarItem") and not self._in_view(now, element, x, y):
            self._show(element)
            raise Wait(f"{name[0].upper() + name[1:]} isn't in view.")
        if not self._reaches(now, element, x, y):
            raise Wait(f"Something lies over {name}.")
        lies = (x - now["box"][0], y - now["box"][1])
        elsewhere = max(abs(x - at[0]), abs(y - at[1])) > SAME_SIZE and self._lay.get(id(known)) != lies
        self._lay[id(known)], self.found = lies, (element, box, elsewhere)
        return x, y

    def still(self) -> bool:
        """What was found is where it was found: it isn't sliding in, and nothing pushed it away since."""
        element, box, _ = self.found
        if element is None:
            return True
        self.mac.fresh()
        now = self.mac.frame(element)
        return now is not None and max(abs(a - b) for a, b in zip(now, box)) <= 1

    def _in_view(self, now, element, x, y) -> bool:
        """Inside the window, and inside every scrolled view it lies in."""
        views, up = [now["box"]], self.mac.parent(element)
        while up is not None and (role := self.mac.role(up)) not in ("AXWindow", "AXApplication", ""):
            if role == "AXScrollArea" and (box := self.mac.frame(up)) and box[2] and box[3]:
                views.append(box)
            up = self.mac.parent(up)
        return all(vx <= x < vx + w and vy <= y < vy + h for vx, vy, w, h in views)

    def _show(self, element):
        if not self.passive:
            self.mac.show(element)

    def _cursor(self, now, want):
        """The typing goes where it went. Only a cursor that is certainly somewhere else holds it up: an app that says nothing of it doesn't."""
        focus = self.mac.focused(now["pid"])
        if focus is None:
            return
        role, label = self.mac.role(focus), self.mac.label(focus)
        name = f"the {want['label']} field" if want["label"] else "a text field"
        if role not in FIELDS:
            raise Wait(f"The cursor isn't in {name}.")
        if want["label"] and know.plain(label) != know.plain(want["label"]) and any(self.mac.role(e) in FIELDS and know.plain(self.mac.label(e)) == know.plain(want["label"]) for e in self.walk(now)):
            raise Wait(f"The cursor is in {f'the {label} field' if label else 'another field'}, not in {name}.")

    def _needed(self, now, e, x, y):
        """A checkbox that is already as the click left it would be undone by another click. Unless it was us: then clicking it again is what was asked."""
        known = e["a"]
        element, role, label = named(self.mac, now["pid"], x, y)
        if (role, label) != (known["role"], known["label"]) or not know.fits(self.mac, element, known):
            try:
                element = know.which(self.mac, list(self.walk(now)), known)
            except know.Not:
                return  # the usual way says why
        if element not in self.pressed and known.get("value") != e["did"]["value"] == self.mac.value(element):
            raise Already

    # -- what came of a step --
    def before(self, e: dict) -> dict:
        """How things stand right before a step whose result will be looked for."""
        now, (element, _, _) = self.at.get(e["w"]) or self.window(e["w"]), self.found
        if element is not None:
            self.pressed.add(element)
        return {"window": now["id"], "pid": now["pid"], "title": now["title"], "windows": self._windows(now["pid"]), "element": element,
                "value": self.mac.value(element) if element is not None and "value" in e["did"] else None}

    def _windows(self, pid) -> dict:
        return {w["id"]: w["title"] for w in self.mac.windows() if w["pid"] == pid and w["layer"] == 0 and w["box"][2] > 60}

    def came(self, e: dict, was: dict) -> bool:
        """The step had a result of the kind it had when it was shown. What only changed inside the window ("new") can't be held to that: it may well be
        other words this time."""
        self.mac.fresh()
        did, windows = e["did"], self._windows(was["pid"])
        if not {"window", "closed", "title", "value", "gone"} & set(did) or was["window"] not in windows:
            return True
        if any(i not in was["windows"] for i in windows) or "window" in did and (self.mac.asking(was["pid"]) or did["window"] and did["window"] in windows.values()):
            return True
        title = know.plain(windows[was["window"]])
        if "title" in did and (title != know.plain(was["title"]) or title == know.plain(did["title"])):
            return True
        element = was["element"]
        if "value" in did and element is not None and self.mac.value(element) not in (was["value"], None) or "value" in did and element is not None and self.mac.value(element) == did["value"]:
            return True
        if "gone" in did:
            return element is None or not self.mac.role(element) or not know.alike(self.mac, list(self.walk(self.window(e["w"]))), e["a"])
        return False

    def as_it_was(self, e: dict, was: dict) -> bool:
        """Nothing at all came of a click: the same windows with the same names, the button still there to be pressed."""
        self.mac.fresh()
        now = self._windows(was["pid"])
        return now == was["windows"] and was["element"] is not None and self.ready(e) is not None and self.found[0] == was["element"]

    def loading(self, e: dict) -> bool:
        self.mac.fresh()
        return any(self.mac.loading(el) for el in self.walk(self.window(e["w"])))

    def about(self, e: dict) -> str:
        """What is being looked for at this step, in words."""
        if known := e.get("a"):
            return called(known)
        if (f := e.get("f")) and f["label"]:
            return f"the {f['label']} field"
        return f"the {self.demo['windows'][e['w']]['app']} window"

    def _reaches(self, now, element, x, y) -> bool:
        """A click there gets to that control, and not to something in the same window lying over it."""
        hit = self.mac.at(now["pid"], x, y)
        if hit is None:
            return True
        for a, b in ((hit, element), (element, hit)):
            for _ in range(10):
                if a is None:
                    break
                if a == b:
                    return True
                a = self.mac.parent(a)
        return False

    def _seen(self, now, e, x, y, same):
        import base64

        import numpy as np
        patch = np.frombuffer(base64.b64decode(self.demo["pictures"][e["v"]]), dtype=np.uint8).reshape(-1, e["vw"])
        picture = self.mac.picture(now["id"], now["box"])
        if picture is None:
            if same:
                return x, y
            raise Trouble("I can't see that window, so I can't tell where to click.")
        sizes = time.monotonic() - self._sized > SIZES_EVERY
        found = looks(picture, patch, self.halted, sizes)
        if sizes and (not found or found[0][0] < LIKE):
            self._sized = time.monotonic()
        ox, oy = e["vx"], e["vy"]  # where in the picture the click was
        if not found or found[0][0] < LIKE:
            raise Wait("What you clicked doesn't look the same any more.")
        if found[0][0] - found[1][0] < CLEAR:
            # Several alike (the keys of a keypad): only the one still in its place will do.
            here = next((f for f in found if same and abs(now["box"][0] + f[1] + ox - x) <= SAME_SIZE and abs(now["box"][1] + f[2] + oy - y) <= SAME_SIZE), None)
            if here is None:
                raise Wait("There's more than one thing that looks like what you clicked.")
            return x, y
        return now["box"][0] + found[0][1] + ox * found[0][3], now["box"][1] + found[0][2] + oy * found[0][3]

    def _row(self, now, known):
        tables = [t for t in self.find(now, lambda r, _: r in ("AXTable", "AXOutline", "AXList")) if self.mac.rows(t)]
        if known.get("table"):
            tables = [t for t in tables if known["table"] in (know.steady(self.mac.identifier(t)), self.mac.label(t))] or tables
        if not tables:
            raise Wait("I can't find the rows.")
        if len(tables) > 1:
            raise Wait("There are several lists, and I can't tell which one you mean.")
        rows, want = self.mac.rows(tables[0]), known["row"] + self.round
        if not 0 <= want < len(rows):
            raise Finished("There are no more rows.")
        box = self.mac.frame(rows[want])
        if not box or not all(self._in_view(now, rows[want], box[0] + known["rx"], y) for y in (box[1], box[1] + box[3] - 1)):
            self._show(rows[want])
            raise Wait("The next row isn't in view.")
        return box[0] + known["rx"], box[1] + known["ry"]

    def walk(self, now):
        root = self.mac.ax_window(now["pid"], now["id"])
        stack, seen, end = [root] if root is not None else [], 0, time.monotonic() + WALK
        while stack and seen < NODES:
            if time.monotonic() > end:
                raise Wait(f"{now['app']} is slow to answer.")
            element = stack.pop()
            seen += 1
            yield element
            stack.extend(reversed(self.mac.children(element)))

    def find(self, now, fits) -> list:
        return [el for el in self.walk(now) if fits(self.mac.role(el), self.mac.label(el))]

    # -- "until ..." --
    KINDS_BEFORE = {"progress": "complete", "rows": "content", "window": "appears"}   # as the first version of a saved routine calls them

    def met(self, until: dict) -> bool:
        kind, what = self.KINDS_BEFORE.get(until["kind"], until["kind"]), (until.get("what") or "").lower()
        words = re.compile(rf"(?<!\w){re.escape(what)}(?!\w)", re.I)
        if kind == "app" and until.get("change") in ("opens", "closes"):
            there = any(words.search(w["app"]) or words.search(w["title"]) for w in self.mac.windows() if w["layer"] == 0)
            return there == (until["change"] == "opens")
        if kind == "appears" and any(words.search(w["title"]) for w in self.mac.windows() if w["layer"] == 0 and w["id"] not in [a["id"] for a in self.at.values()] and w["pid"] in [a["pid"] for a in self.at.values()]):
            return True
        now = self.window(0)
        everything = [(el, self.mac.role(el)) for el in self.walk(now)]
        if len(everything) < 3:
            raise Trouble(f"{now['app']} doesn't tell me what's in its window, so I can't see when that happens.")
        if kind == "app":
            busy = [b for el, _ in everything if (b := self.mac.loading(el)) is not None]
            self._seen_progress = self._seen_progress or bool(busy)
            if not self._seen_progress:
                raise Trouble(f"{now['app']} doesn't tell me when it's loading, so I can't see when it's done.")
            return not any(busy)
        if kind == "complete":
            bars = [self.mac.progress(el) for el, r in everything if r in ("AXProgressIndicator", "AXBusyIndicator")]
            self._seen_progress = self._seen_progress or bool(bars)
            return self._seen_progress and all(b is not None and b >= 0.999 for b in bars) or any(re.search(r"(?<![\d.])100 ?%", self.mac.label(el)) for el, r in everything if r == "AXStaticText")
        if kind == "content":
            if self.each_row:
                return False  # running out of rows ends it (_row)
            rows = next((self.mac.rows(el) for el, r in everything if r in ("AXTable", "AXOutline", "AXList") and self.mac.rows(el)), None)
            if rows is not None and any(self.mac.chosen(r) for r in rows):
                return self.mac.chosen(rows[-1])
            far = [f for el, r in everything if r == "AXScrollArea" and (f := self.mac.scrolled(el)) is not None]
            if not far:
                raise Trouble("I can't see where the end is in that window.")
            return max(far) >= 0.999
        there = [el for el, _ in everything if words.search(self.mac.text(el) if kind == "text" else self.mac.label(el))]
        if kind == "enabled":
            return any(self.mac.enabled(el) for el in there)
        return bool(there) == (kind in ("appears", "text"))
