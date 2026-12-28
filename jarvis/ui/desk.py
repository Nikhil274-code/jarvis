"""Jarvis's own window and the quick command (a hotkey, one line to type in), in the orb's process. The page is jarvis/ui/face; what is typed
goes to Jarvis (jarvis/console.py) through the same pipe as the menu's choices.

Both are panels that take the keyboard without making this process the active app: the app the user was in stays in front, for the user and
for every tool that asks macOS what is in front. While Jarvis presses keys or photographs the screen they let go of the keyboard, or can't
be seen (events.clear_way), so nothing Jarvis types lands in its own box and it never reads itself.

Nothing is drawn or measured while a window can't be seen. A page unused for UNLOAD_SECONDS is thrown away, and its memory with it.
"""

import base64
import ctypes
import json
import os
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

import objc
from AppKit import (NSApp, NSBackingStoreBuffered, NSBitmapImageRep, NSColor, NSEvent, NSEventTypeLeftMouseDown, NSImage, NSMenu, NSMenuItem, NSOpenPanel, NSPanel,
                    NSPasteboard, NSRunningApplication, NSScreen, NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSWindowCollectionBehaviorIgnoresCycle, NSWindowCollectionBehaviorMoveToActiveSpace, NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel,
                    NSWindowStyleMaskResizable, NSWorkspace)
from Foundation import NSURL, NSDateFormatter, NSLocale, NSMakeRect, NSMakeSize, NSNotificationCenter, NSObject, NSTimer
from PyObjCTools import AppHelper
from WebKit import WKUserScript, WKWebView, WKWebViewConfiguration

from jarvis import power
from jarvis.config import ROOT
from jarvis.ui import hotkey, readings

PAGE = ROOT / "jarvis" / "ui" / "face" / "index.html"
FOLDER = ROOT / "data" / "console"
SETTINGS, LEFT_BEHIND = FOLDER / "settings.json", FOLDER / "window.json"
HANDOVER = "com.jarvis.assistant.handover"  # a pasteboard of its own: in memory only, so what was typed and said never reaches the disk
UNLOAD_SECONDS = 600
ORPHAN_SECONDS = 900      # a window left without a Jarvis waits this long for the next one
READ_SECONDS = 2.0
TURNS = 300
SIZE, LEAST = (1280, 800), (860, 600)
QUICK_WIDTH = 684
NORMAL, FLOATING, OVER_ALL, OVER_MENU_BAR = 0, 3, 25, 25
VISIBLE = 1 << 1          # NSWindowOcclusionStateVisible
IMAGES, FILES = ["png", "jpg", "jpeg", "heic", "webp", "gif", "tiff", "bmp"], None
DEFAULTS = {"mode": "hybrid", "aloud": False, "top": False, "calm": False, "shortcut": ""}


def _write(path: Path, what: dict):
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    new = path.with_suffix(".new")
    new.write_text(json.dumps(what))
    os.chmod(new, 0o600)
    os.replace(new, path)


def _read(path: Path) -> dict:
    try:
        found = json.loads(path.read_text())
        return found if isinstance(found, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        print(f"[desk] {path.name} can't be read ({e}); starting without it", file=sys.stderr, flush=True)
        return {}


class Page(WKWebView):
    handle_files = None

    def draggingEntered_(self, info):
        if info.draggingPasteboard().availableTypeFromArray_(["public.file-url"]):
            return 1  # NSDragOperationCopy
        return objc.super(Page, self).draggingEntered_(info)

    def draggingUpdated_(self, info):
        if info.draggingPasteboard().availableTypeFromArray_(["public.file-url"]):
            return 1
        return objc.super(Page, self).draggingUpdated_(info)

    def performDragOperation_(self, info):
        board = info.draggingPasteboard()
        if board.availableTypeFromArray_(["public.file-url"]):
            # Native pasteboard URLs only. JavaScript never chooses a pathname.
            urls = board.readObjectsForClasses_options_([NSURL], {"NSPasteboardURLReadingFileURLsOnlyKey": True})
            if not self.handle_files or not urls:
                return False
            self.handle_files([Path(str(url.path())) for url in urls if url.isFileURL()])
            return True
        return objc.super(Page, self).performDragOperation_(info)

    def acceptsFirstMouse_(self, event):  # a press counts at once, also while the keyboard is elsewhere
        return True


class Panel(NSPanel):
    desk = None
    pressed = None

    def canBecomeKeyWindow(self):
        return not (self.desk and self.desk.asides)

    def canBecomeMainWindow(self):
        return False

    def sendEvent_(self, event):
        if event.type() == NSEventTypeLeftMouseDown:
            self.pressed = event  # a drag is asked for by the page, a moment after it (Desk._drag)
        objc.super(Panel, self).sendEvent_(event)

    def constrainFrameRect_toScreen_(self, rect, screen):
        return rect if self.desk and self.desk.filling else objc.super(Panel, self).constrainFrameRect_toScreen_(rect, screen)


class Desk(NSObject):
    def initWithSend_controller_(self, send, controller):
        """send(message): one line to Jarvis. controller: the orb's, for the menu's own switches."""
        self = objc.super(Desk, self).init()
        self._send, self.controller = send, controller
        self.settings = {**DEFAULTS, **_read(SETTINGS)}
        self.panels: dict[str, Panel] = {}
        self.pages: dict[str, Page] = {}
        self.ready: set[str] = set()
        self.shown: set[str] = set()      # on some screen, and not covered
        self.asides: dict[int, bool] = {}
        self.key_before, self.front_before = None, 0
        self.filling = None               # the frame to go back to after filling the screen
        self.turns: deque = deque(maxlen=TURNS)
        self.known = {"online": False}    # the newest of each thing the page shows, for a page that opens later
        self.running = None
        self.files: dict[str, dict] = {}
        self.drafts = {}
        self.pinned = {}
        self.blocked_keys = set()
        self.uses = {"main": 0, "quick": 0}
        self.timer, self.meter = None, readings.Meter()
        self.orphan = False
        self.key = None
        for old in FOLDER.glob("attached-*") if FOLDER.is_dir() else ():
            old.unlink(missing_ok=True)
        self._edit_menu()
        NSWorkspace.sharedWorkspace().notificationCenter().addObserver_selector_name_object_(self, "frontChanged:", "NSWorkspaceDidActivateApplicationNotification", None)
        self._register(self.settings["shortcut"])
        return self

    # -- windows ------------------------------------------------------------------------------------------------
    @objc.python_method
    def _build(self, name: str):
        quick = name == "quick"
        display = NSScreen.mainScreen()
        if display is None:
            raise RuntimeError("No display is available to open Jarvis.")
        screen = display.visibleFrame()
        if name not in self.panels:
            width, height = (QUICK_WIDTH, 130) if quick else (min(SIZE[0], screen.size.width - 40), min(SIZE[1], screen.size.height - 30))
            style = NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel | (0 if quick else NSWindowStyleMaskResizable)
            panel = Panel.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(screen.origin.x + (screen.size.width - width) / 2, screen.origin.y + (screen.size.height - height) / 2, width, height), style, NSBackingStoreBuffered, False)
            panel.desk = self
            panel.setTitle_("Jarvis")
            panel.setReleasedWhenClosed_(False)
            panel.setHidesOnDeactivate_(False)
            panel.setAnimationBehavior_(2)  # none
            if quick:
                panel.setOpaque_(False)
                panel.setBackgroundColor_(NSColor.clearColor())
                panel.setHasShadow_(False)
                panel.setLevel_(OVER_ALL)
                panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary | NSWindowCollectionBehaviorIgnoresCycle)
            else:
                panel.setBackgroundColor_(NSColor.colorWithSRGBRed_green_blue_alpha_(7 / 255, 5 / 255, 4 / 255, 1))
                panel.setHasShadow_(True)
                panel.setMinSize_(NSMakeSize(*LEAST))
                panel.setLevel_(FLOATING if self.settings["top"] else NORMAL)
                panel.setCollectionBehavior_(NSWindowCollectionBehaviorMoveToActiveSpace)
                if (f := self.settings.get("frame")) and self._on_a_screen(f):
                    panel.setFrame_display_(NSMakeRect(*f), False)
            NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(self, "covered:", "NSWindowDidChangeOcclusionStateNotification", panel)
            self.panels[name] = panel
        if name not in self.pages:
            config = WKWebViewConfiguration.alloc().init()
            config.userContentController().addScriptMessageHandler_name_(self, "jarvis")
            config.userContentController().addUserScript_(WKUserScript.alloc().initWithSource_injectionTime_forMainFrameOnly_(
                f"document.documentElement.dataset.view = {json.dumps(name)}", 0, True))
            page = Page.alloc().initWithFrame_configuration_(self.panels[name].contentView().bounds(), config)
            page.setAutoresizingMask_(18)
            page.handle_files = lambda paths: self._drop(name, paths)
            page.registerForDraggedTypes_(list(page.registeredDraggedTypes()) + ["public.file-url"])
            if quick:
                page.setValue_forKey_(False, "drawsBackground")
            page.setNavigationDelegate_(self)
            self.panels[name].setContentView_(page)
            url = NSURL.fileURLWithPath_(str(PAGE))
            page.loadFileURL_allowingReadAccessToURL_(url, url.URLByDeletingLastPathComponent())
            self.pages[name] = page

    @staticmethod
    def _on_a_screen(f) -> bool:
        return any(s.visibleFrame().origin.x - 40 <= f[0] and f[0] + f[2] <= s.visibleFrame().origin.x + s.visibleFrame().size.width + 40
                   and s.visibleFrame().origin.y - 40 <= f[1] and f[1] + f[3] <= s.visibleFrame().origin.y + s.visibleFrame().size.height + 40 for s in NSScreen.screens())

    @objc.python_method
    def open(self, name: str = "main"):
        if self.asides:
            return  # never retake the keyboard during synthetic input
        if self.pinned.pop(name, None):  # opened again over a kept draft: it is about what is in front now
            self.on_edit(name, {"active": True})
        self._build(name)
        self.uses[name] += 1
        panel = self.panels[name]
        if name == "quick":
            full = NSScreen.mainScreen().visibleFrame()
            size = panel.frame().size
            panel.setFrame_display_(NSMakeRect(full.origin.x + (full.size.width - size.width) / 2, full.origin.y + full.size.height * 0.80 - size.height, size.width, size.height), False)
            self._page("quick", {"reset": True})
        elif not self.filling:
            f = panel.frame()
            if not self._on_a_screen((f.origin.x, f.origin.y, f.size.width, f.size.height)):
                full = NSScreen.mainScreen().visibleFrame()
                width, height = min(f.size.width, full.size.width), min(f.size.height, full.size.height)
                panel.setFrame_display_(NSMakeRect(full.origin.x + (full.size.width-width)/2, full.origin.y + (full.size.height-height)/2, width, height), False)
        panel.setAlphaValue_(1)
        panel.makeKeyAndOrderFront_(None)
        panel.orderFrontRegardless()
        panel.makeKeyWindow()
        panel.makeFirstResponder_(self.pages[name])
        self._tell_up()
        self._target()
        if name in self.ready:
            self._see(name)
            self._run(name, "face.focus()")
        uses = self.uses[name]
        def check():
            if uses != self.uses[name] or not panel.isVisible() or self.asides:
                return
            if not panel.isKeyWindow():
                self._page(name, {"toast": "Click the command field before typing. Another app has the keyboard."})
        AppHelper.callLater(.15, check)

    @objc.python_method
    def close(self, name: str):
        if (panel := self.panels.get(name)) is None or not panel.isVisible():
            return
        if name == "main":
            self._unfill()
            self._keep_frame()
        if name in self.ready:
            def save(text, error):
                if not error and isinstance(text, str):
                    self.drafts[name] = text
            self.pages[name].evaluateJavaScript_completionHandler_("face.draft()", save)
        panel.orderOut_(None)
        self._see(name)
        self._tell_up()
        if self.orphan and name == "main":
            NSApp.terminate_(None)
        self.uses[name] += 1
        uses = self.uses[name]
        AppHelper.callLater(UNLOAD_SECONDS, lambda: self.uses[name] == uses and self._unload(name))

    @objc.python_method
    def toggle_quick(self):
        if (panel := self.panels.get("quick")) is not None and panel.isVisible():
            self.close("quick")
        else:
            self.open("quick")

    @objc.python_method
    def owns(self, window) -> bool:
        return window is not None and any(window is p for p in self.panels.values())

    @objc.python_method
    def _unload(self, name: str):
        page = self.pages.pop(name, None)
        if page is None:
            return
        self.ready.discard(name)
        page.configuration().userContentController().removeAllScriptMessageHandlers()
        page.handle_files = None
        page.setNavigationDelegate_(None)
        # Retain a content view with valid bounds for the next page construction.
        from AppKit import NSView
        self.panels[name].setContentView_(NSView.alloc().initWithFrame_(page.bounds()))
        page.removeFromSuperview()

    @objc.python_method
    def _tell_up(self):
        self._send({"cmd": "window", "up": any(p.isVisible() for p in self.panels.values())})

    @objc.python_method
    def _keep_frame(self):
        f = self.panels["main"].frame()
        self._keep(frame=[f.origin.x, f.origin.y, f.size.width, f.size.height])

    @objc.python_method
    def _keep(self, **what):
        self.settings.update(what)
        _write(SETTINGS, self.settings)

    def covered_(self, note):
        for name, panel in self.panels.items():
            if panel is note.object():
                self._see(name)

    @objc.python_method
    def _see(self, name: str):
        """Starts or stops everything that only matters while the window can be seen."""
        panel = self.panels[name]
        seen = bool(panel.isVisible() and panel.occlusionState() & VISIBLE and panel.alphaValue() > 0)
        if name not in self.ready:
            return
        if seen != (name in self.shown):
            (self.shown.add if seen else self.shown.discard)(name)
            self._run(name, "face.show()" if seen else "face.hide()")
        measuring = "main" in self.shown
        if measuring and self.timer is None:
            self.meter = readings.Meter()
            self.timer = NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(READ_SECONDS, self, "measure:", None, True)
            self.timer.setTolerance_(0.4)
            self.measure_(None)
        elif not measuring and self.timer is not None:
            self.timer.invalidate()
            self.timer = None

    def measure_(self, timer):
        jarvis = 0 if self.orphan else os.getppid()
        self._page("main", {"stats": self.meter.read(jarvis, [_pid(p, key) for p in self.pages.values() for key in ("_webProcessIdentifier", "_gpuProcessIdentifier")])})
        if not self.orphan:
            self._target()
            self._jarvis("status")

    # -- the page ------------------------------------------------------------------------------------------------
    @objc.python_method
    def _run(self, name: str, script: str):
        if name in self.ready:
            self.pages[name].evaluateJavaScript_completionHandler_(script, None)

    @objc.python_method
    def _page(self, name: str | None, message: dict):
        for one in ([name] if name else list(self.pages)):
            self._run(one, f"face.on({json.dumps(message)})")

    @objc.python_method
    def show(self, message: dict):
        """Something Jarvis or the orb's own process has to say. Levels go only to a page that is being looked at."""
        if any(key in message for key in ("personal", "flights", "automation")):
            if "main" in self.shown and not self.orphan:
                self._page("main", message)
            return
        if "level" in message:
            for name in self.shown:
                self._run(name, f"face.on({json.dumps(message)})")
            return
        if turn := message.get("turn"):
            self.turns.append(turn)
        for key in ("hello", "state", "speaking", "muted", "doing", "queued", "ask", "trouble", "moving", "status"):
            if key in message:
                self.known[key] = message[key]
        if "demo" in message:
            self.known.update(demo=message["demo"], text=message.get("text"))
        if hello := message.get("hello"):
            self.known["online"] = message["online"] = True
            hello["hour12"] = "a" in str(NSDateFormatter.dateFormatFromTemplate_options_locale_("j", 0, NSLocale.currentLocale()))
            self._mode()
            # Explicit one-time launch request. Normal logins stay in the menu bar.
            request = FOLDER / "open-once"
            try:
                requested = request.lstat()
                request.unlink()
            except FileNotFoundError:
                pass
            except OSError as error:
                print(f"[desk] couldn't consume launch request: {error}", file=sys.stderr, flush=True)
            else:
                if requested.st_uid == os.getuid() and 0 <= time.time() - requested.st_mtime < 90:
                    self.open("main")
        self._page(None, message)
        if request := message.get("request"):
            self._request(request)

    @objc.python_method
    def _request(self, request: dict):
        if request["phase"] == "running":
            self.running = request
        elif request["phase"] != "queued" and self.running and self.running["id"] == request["id"]:
            self.running = None
            quick = self.panels.get("quick")
            if request["id"] == self.quick_request and quick is not None and quick.isVisible() and request["phase"] == "done" and request.get("silent"):
                uses = self.uses["quick"]
                AppHelper.callLater(0.7, lambda: self.uses["quick"] == uses and self.quick_request == request["id"] and not self.running and self.close("quick"))  # long enough to see what was done

    quick_request = None

    def userContentController_didReceiveScriptMessage_(self, controller, message):
        said = message.body()
        name = next((n for n, p in self.pages.items() if p is message.webView()), None)
        if name is None or not message.frameInfo().isMainFrame():
            return
        said = json.loads(json.dumps(said, default=lambda o: dict(o) if hasattr(o, "keys") else list(o)))
        handler = getattr(self, f"on_{said.get('do')}", None)
        if handler is None:
            print(f"[desk] the page asked for something unknown: {said.get('do')!r}", file=sys.stderr, flush=True)
        else:
            handler(name, said)

    def webView_decidePolicyForNavigationAction_decisionHandler_(self, web, action, decide):
        url = action.request().URL()
        decide(1 if url and url.isFileURL() and str(url.path()) == str(PAGE) else 0)

    def webViewWebContentProcessDidTerminate_(self, web):
        for name, page in list(self.pages.items()):
            if page is web:
                print(f"[desk] the {name} page's process ended; loading it again", file=sys.stderr, flush=True)
                self.ready.discard(name)
                self.shown.discard(name)
                page.reload()

    @objc.python_method
    def _jarvis(self, do: str, **more):
        if self.orphan:
            self._page(None, {"toast": "Jarvis isn't running, so nothing was done."})
        else:
            self._send({"cmd": "desk", "do": do, **more})

    @objc.python_method
    def on_ready(self, name, m):
        self.ready.add(name)
        self._page(name, {**self.known, "settings": self._shown_settings(), **({"replay": list(self.turns)} if name == "main" else {})})
        if self.running:
            self._page(name, {"request": self.running})
        self._chips(name)
        if draft := self.drafts.pop(name, ""):
            self._page(name, {"draft": draft})
        self._target()
        self._see(name)
        if name == "main" and self.panels[name].isVisible():
            print(f"[desk] main ready, visible, online={self.known.get('online', False)}", file=sys.stderr, flush=True)

    @objc.python_method
    def on_log(self, name, m):
        print(f"[desk] {m.get('text')}", file=sys.stderr, flush=True)

    @objc.python_method
    def on_edit(self, name, m):
        if not m.get("active"):
            self.pinned.pop(name, None)
        elif name not in self.pinned:
            app = self._front()
            pid = app.processIdentifier() if app else 0
            self.pinned[name] = (pid, readings.window_identity(pid)[0] if pid else 0)

    @objc.python_method
    def on_submit(self, name, m):
        ids = m.get("files") or []
        files = [self.files.get(i) for i in ids]
        if self.orphan or len(set(ids)) != len(ids) or any(not f or f["owner"] != name or not _unchanged(f) for f in files):
            self._page(name, {"draft": m["text"], "toast": "Nothing was sent. Recheck the connection and attachments."})
            self._chips(name)
            return
        app = self._front()
        pid = app.processIdentifier() if app else 0
        target = (pid, readings.window_identity(pid)[0] if pid else 0)
        if self.pinned.get(name, target) != target:
            self.pinned[name] = target
            self._target()
            self._page(name, {"draft": m["text"], "toast": "The active window changed. Check the target before submitting again."})
            self._chips(name)
            return
        self.pinned.pop(name, None)
        if name == "quick":
            self.quick_request = m["id"]
        self._jarvis("submit", id=m["id"], text=m["text"], front_pid=pid, front_window=target[1],
                     files=[{k: f[k] for k in ("path", "kind", "name", "ours")} for f in files])
        for i in ids:
            self.files.pop(i, None)
        self.drafts.pop(name, None)

    @objc.python_method
    def _pass_on(self, name, m):
        self._jarvis(**{k: v for k, v in m.items()})
    on_personal = on_stop = on_halt = on_answer = on_cancel_task = on_read = on_automation = on_demo = _pass_on

    @objc.python_method
    def on_clear(self, name, m):
        self.turns.clear()
        self._jarvis("clear", forget=bool(m.get("forget")))

    @objc.python_method
    def on_mute(self, name, m):
        if self.settings["mode"] == "text" and not m["on"]:
            self._keep(mode="hybrid")  # hands-free on is what tells the two apart
            self._mode()
        self._mute(bool(m["on"]))

    @objc.python_method
    def _mute(self, on: bool):
        if not self.orphan and self.controller.muted != on:
            self.controller.toggleMute_(None)

    @objc.python_method
    def on_quit(self, name, m):
        NSApp.terminate_(None) if self.orphan else self._send({"cmd": "quit"})

    @objc.python_method
    def on_escape(self, name, m):
        if name == "quick":
            self.close("quick")
        elif self.filling:
            self._unfill()

    @objc.python_method
    def on_height(self, name, m):
        if name == "quick":
            f = self.panels["quick"].frame()
            visible = (self.panels[name].screen() or NSScreen.mainScreen()).visibleFrame()
            h = max(70, min(700, f.origin.y + f.size.height - visible.origin.y, float(m["h"])))
            self.panels["quick"].setFrame_display_(NSMakeRect(f.origin.x, f.origin.y + f.size.height - h, f.size.width, h), True)

    @objc.python_method
    def on_drag(self, name, m):
        if (panel := self.panels[name]).pressed is not None and not self.filling and NSEvent.pressedMouseButtons() & 1:
            panel.performWindowDragWithEvent_(panel.pressed)

    @objc.python_method
    def on_window(self, name, m):
        what = m.get("what")
        if what in ("close", "hide"):
            self.close(name)
        elif what == "compact":
            self.close("main")
            self.open("quick")
        elif what == "full":
            self._unfill() if self.filling else self._fill()

    @objc.python_method
    def _fill(self):
        """The whole screen, on the same desktop: a desktop of its own would hide the app that is being asked about."""
        panel = self.panels["main"]
        f, s = panel.frame(), (panel.screen() or NSScreen.mainScreen()).frame()
        self.filling = f
        panel.setLevel_(OVER_MENU_BAR)
        panel.setFrame_display_(s, True)

    @objc.python_method
    def _unfill(self):
        if self.filling:
            before, self.filling = self.filling, None
            self.panels["main"].setLevel_(FLOATING if self.settings["top"] else NORMAL)
            self.panels["main"].setFrame_display_(before, True)

    # -- settings --------------------------------------------------------------------------------------------------
    @objc.python_method
    def _shown_settings(self) -> dict:
        used = self.key.about if self.key else None
        return {**{k: self.settings[k] for k in DEFAULTS}, "shortcut": used, "shortcuts": [{"key": k, "label": label, "taken": "Unavailable" if k in self.blocked_keys else taken} for k, label, taken in hotkey.choices(used)],
                "aloud": self._aloud(), "hint": f"{hotkey.SIGNS[used]} FROM ANYWHERE" if used else ""}

    @objc.python_method
    def _aloud(self) -> bool:
        return {"voice": True, "text": False}.get(self.settings["mode"], bool(self.settings["aloud"]))

    @objc.python_method
    def _mode(self):
        """Voice: typed answers are spoken too. Text: no microphone and no voice. Hybrid: each answered the way it was asked, unless the speaker is on."""
        self._jarvis("aloud", on=self._aloud())
        self._mute(self.settings["mode"] == "text")

    @objc.python_method
    def on_set(self, name, m):
        key, value = m["key"], m["value"]
        if key == "shortcut":
            if not self._register(value):
                self._page(name, {"toast": "macOS wouldn't give Jarvis that shortcut: another app holds it."})
        elif key == "mode" and value in ("voice", "text", "hybrid"):
            self._keep(mode=value, aloud=False)
            self._mode()
        elif key == "aloud":
            if self.settings["mode"] != "hybrid":  # asked for by hand: that is what hybrid is
                keep = self.settings["mode"]
                self._keep(mode="hybrid")
                if keep == "text":
                    self._mute(False)
            self._keep(aloud=bool(value))
            self._jarvis("aloud", on=self._aloud())
        elif key in ("top", "calm"):
            self._keep(**{key: bool(value)})
            if key == "top" and "main" in self.panels and not self.filling:
                self.panels["main"].setLevel_(FLOATING if value else NORMAL)
        self._page(None, {"settings": self._shown_settings()})

    @objc.python_method
    def _register(self, wanted: str) -> bool:
        """The shortcut asked for; with none chosen yet, the first that nothing else is known to use."""
        before = self.key
        available = [k for k, _, taken in hotkey.choices(before.about if before else None) if not taken]
        if wanted and wanted not in available:
            return False
        for about in [wanted] if wanted else available:
            if before and before.about == about:
                return True
            if key := hotkey.register(about, lambda: AppHelper.callAfter(self.toggle_quick)):
                if before:
                    before.release()
                self.blocked_keys.discard(about)
                self.key = key
                if wanted:
                    self._keep(shortcut=about)
                return True
            self.blocked_keys.add(about)
        if not before:
            print("[desk] no shortcut for the quick command is free; the menu opens it", file=sys.stderr, flush=True)
        return False

    @staticmethod
    def _edit_menu():
        """Without a menu that holds them, Command-C, V, X, A and Z do nothing in the box. It is never seen: this process has no menu bar."""
        if NSApp.mainMenu() is not None:
            return
        bar, holder, edit = NSMenu.alloc().init(), NSMenuItem.alloc().init(), NSMenu.alloc().initWithTitle_("Edit")
        for title, action, key in (("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")):
            edit.addItemWithTitle_action_keyEquivalent_(title, action, key)
        holder.setSubmenu_(edit)
        bar.addItem_(holder)
        NSApp.setMainMenu_(bar)

    # -- the app behind the window ------------------------------------------------------------------------------------
    @objc.python_method
    def _front(self):
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        return app if app is not None and app.processIdentifier() != os.getpid() else None

    def frontChanged_(self, note):
        if any(p.isVisible() for p in self.panels.values()):
            self._target()

    @objc.python_method
    def _target(self):
        app = self._front()
        pid = app.processIdentifier() if app else 0
        win, title = readings.window_identity(pid) if pid else (0, "")
        for name in self.pages:
            changed = self.pinned.get(name, (pid, win)) != (pid, win)
            self._page(name, {"target": {"app": str(app.localizedName()) if app else "", "title": title,
                                         "changed": changed, "available": bool(pid and win)}})

    @objc.python_method
    def aside(self, n: int, hide: bool):
        """Out of the way of Jarvis's hands or eyes, until aside_over(n)."""
        first = not self.asides
        if first:
            app = self._front()
            self.key_before = next((p for p in self.panels.values() if p.isKeyWindow()), None)
            self.front_before = app.processIdentifier() if app else 0
        self.asides[n] = hide
        up = [p for p in self.panels.values() if p.isVisible()]
        if first and self.key_before is not None:
            self.key_before.orderOut_(None)       # the only way a window lets go of the keyboard at once
            if not hide:
                self.key_before.orderFrontRegardless()
        if hide:
            for panel in up:
                panel.setAlphaValue_(0)
                panel.setIgnoresMouseEvents_(True)
        for name in self.panels:
            self._see(name)
        def acknowledge():
            if n in self.asides and not any(p.isKeyWindow() for p in self.panels.values()):
                self._send({"cmd": "aside", "n": n})
        if n >= 0:
            AppHelper.callLater(.06 if hide else .02, acknowledge)

    @objc.python_method
    def aside_over(self, n: int):
        if n not in self.asides:
            return
        self.asides.pop(n)
        if any(self.asides.values()):
            return
        for panel in self.panels.values():
            if panel.alphaValue() == 0:
                panel.setAlphaValue_(1)
                panel.setIgnoresMouseEvents_(False)
                if panel is self.key_before:
                    panel.orderFrontRegardless()
        for name in self.panels:
            self._see(name)
        if self.asides:
            return
        key, self.key_before = self.key_before, None
        app = self._front()
        # Only when the same app is still in front: whoever went elsewhere meanwhile, or was taken there by the request, keeps the keyboard there.
        if key is not None and key.isVisible() and app is not None and app.processIdentifier() == self.front_before:
            key.makeKeyWindow()
            for name, panel in self.panels.items():
                if panel is key:
                    panel.makeFirstResponder_(self.pages.get(name))
                    self._run(name, "face.focus()")

    # -- attachments ----------------------------------------------------------------------------------------------------
    @objc.python_method
    def on_attach(self, name, m):
        source = m.get("from")
        if source in ("image", "file"):
            self._choose(name, source)
        elif source == "clipboard":
            self._from_clipboard(name)
        elif source == "region":
            self._from_screen(name)

    @objc.python_method
    def on_detach(self, name, m):
        if (f := self.files.get(m.get("id"))) and f["owner"] == name:
            self.files.pop(m["id"])
            if f["ours"]:
                Path(f["path"]).unlink(missing_ok=True)

    @objc.python_method
    def _chips(self, name):
        self._page(name, {"files": [{k: f[k] for k in ("id", "kind", "name", "thumb")} for f in self.files.values() if f["owner"] == name]})

    @objc.python_method
    def _drop(self, name, paths):
        for path in paths[:4]:
            self._add(name, path, "image" if path.suffix.lower().lstrip(".") in IMAGES else "file", path.name, False)
        if len(paths) > 4:
            self._page(name, {"toast": "Only the first four files were considered."})

    @objc.python_method
    def _add(self, name: str, path: Path, kind: str, title: str, ours: bool):
        owned = [f for f in self.files.values() if f["owner"] == name]
        if len(owned) >= 4 or kind == "image" and any(f["kind"] == "image" for f in owned):
            self._page(name, {"toast": "One image and up to four files at a time."})
            if ours:
                path.unlink(missing_ok=True)
            return
        try:
            stamp = _stamp(path)
            if not path.is_file() or path.is_symlink() or stamp[2] > 24 * 1024 * 1024:
                raise ValueError("Please choose a regular file up to 24 MB.")
            if kind == "image" and (thumb := _thumbnail(path)) is None:
                raise ValueError("That file can't be opened as an image.")
        except (OSError, ValueError) as e:
            self._page(name, {"toast": str(e)})
            if ours:
                path.unlink(missing_ok=True)
            return
        fid = os.urandom(6).hex()
        self.files[fid] = {"id": fid, "owner": name, "stamp": stamp, "path": str(path), "kind": kind, "name": title, "ours": ours, "thumb": thumb if kind == "image" else ""}
        self._chips(name)

    @objc.python_method
    def _choose(self, name: str, kind: str):
        before = self._front()
        chooser = NSOpenPanel.openPanel()
        chooser.setCanChooseDirectories_(False)
        chooser.setMessage_("An image to ask about" if kind == "image" else "A file to ask about")
        if kind == "image":
            chooser.setAllowedFileTypes_(IMAGES)
        chooser.setLevel_(OVER_ALL + 1)
        NSApp.activateIgnoringOtherApps_(True)

        def chosen(answer):
            if answer == 1:
                path = Path(str(chooser.URL().path()))
                self._add(name, path, "image" if path.suffix.lower().lstrip(".") in IMAGES else "file", path.name, ours=False)
            if before is not None and not before.isTerminated() and self._front() is None:
                before.activateWithOptions_(0)  # choosing made this process the active one: the app behind is what is meant again
            def restore():
                if not self.asides and self.panels[name].isVisible() and self._front() == before:
                    self.panels[name].makeKeyWindow()
                    self.panels[name].makeFirstResponder_(self.pages[name])
                    self._run(name, "face.focus()")
            AppHelper.callLater(.15, restore)
        chooser.beginWithCompletionHandler_(chosen)

    @objc.python_method
    def _new_file(self) -> Path:
        FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
        return FOLDER / f"attached-{os.urandom(6).hex()}.png"

    @objc.python_method
    def _from_clipboard(self, name: str):
        image = NSImage.alloc().initWithPasteboard_(NSPasteboard.generalPasteboard())
        if image is None or not image.isValid():
            self._page(name, {"toast": "There is no image on the clipboard."})
            return
        path = self._new_file()
        NSBitmapImageRep.imageRepWithData_(image.TIFFRepresentation()).representationUsingType_properties_(4, None).writeToFile_atomically_(str(path), True)
        os.chmod(path, 0o600)
        self._add(name, path, "image", "Pasted image", ours=True)

    @objc.python_method
    def _from_screen(self, name: str):
        path, n = self._new_file(), -1
        if n in self.asides:
            return
        self.aside(n, True)

        def pick():
            time.sleep(0.15)
            subprocess.run(["screencapture", "-i", "-x", "-t", "png", str(path)])

            def back():
                self.aside_over(n)
                if path.exists():
                    os.chmod(path, 0o600)
                    self._add(name, path, "image", "Screen region", ours=True)
            AppHelper.callAfter(back)
        threading.Thread(target=pick, name="desk-region", daemon=True).start()

    # -- a Jarvis that ended, and the next one ------------------------------------------------------------------------------
    @objc.python_method
    def left_alone(self) -> bool:
        """Jarvis ended without closing this process (a crash, a restart). With the window open it stays, says so, and hands over to the next
        Jarvis's window. Nothing that was asked is asked again."""
        panel = self.panels.get("main")
        if panel is None or not panel.isVisible():
            return False
        self.orphan = True
        if self.key:
            self.key.release()
            self.key = None
        self.close("quick")
        f = panel.frame()
        _write(LEFT_BEHIND, {"pid": os.getpid(), "frame": [f.origin.x, f.origin.y, f.size.width, f.size.height]})
        if self.running:
            self.show({"turn": {"act": True, "bad": True, "text": "Jarvis stopped before finishing this. It was not sent again.", "id": self.running["id"]}, "request": {"id": self.running["id"], "phase": "failed"}})
        self.asides.clear()
        panel.setAlphaValue_(1)
        panel.setIgnoresMouseEvents_(False)
        self.show({"state": "asleep", "speaking": False, "ask": None, "doing": "", "demo": "", "status": {"loaded": False, "latency": None, "tasks": []}})
        self.known["online"] = False
        self._page(None, {"online": False})
        signal.signal(signal.SIGUSR1, lambda *_: AppHelper.callAfter(self._hand_over))
        AppHelper.callLater(ORPHAN_SECONDS, lambda: NSApp.terminate_(None))
        return True

    @objc.python_method
    def _hand_over(self):
        def put(draft, _error):
            board = NSPasteboard.pasteboardWithName_(HANDOVER)
            board.clearContents()
            board.setString_forType_(json.dumps({"turns": list(self.turns), "draft": draft or ""}), "public.utf8-plain-text")
            NSApp.terminate_(None)
        self.pages["main"].evaluateJavaScript_completionHandler_("face.draft()", put) if "main" in self.ready else put("", None)

    @objc.python_method
    def take_over(self):
        """Opens where the window of the Jarvis before was left open."""
        left = _read(LEFT_BEHIND)
        LEFT_BEHIND.unlink(missing_ok=True)
        pid = left.get("pid")
        if not isinstance(pid, int) or "jarvis.ui.app" not in subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout:
            return
        self.settings["frame"] = left.get("frame")
        os.kill(pid, signal.SIGUSR1)

        def take(tries=20):
            if NSRunningApplication.runningApplicationWithProcessIdentifier_(pid) is not None and tries:
                AppHelper.callLater(0.1, lambda: take(tries - 1))
                return
            board = NSPasteboard.pasteboardWithName_(HANDOVER)
            text = board.stringForType_("public.utf8-plain-text")
            board.clearContents()
            if text:
                kept = json.loads(str(text))
                self.turns.extendleft(reversed(kept["turns"]))
                self.drafts["main"] = kept["draft"]
            self.open("main")
        take()


def _stamp(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _unchanged(file):
    try:
        path = Path(file["path"])
        return path.is_file() and not path.is_symlink() and file["stamp"] == _stamp(path)
    except OSError:
        return False


def _pid(page, key: str) -> int:
    try:
        return int(page.valueForKey_(key) or 0)
    except Exception:  # not in this version of WebKit: that helper's share is then left out
        return 0


def _thumbnail(path: Path) -> str | None:
    from Quartz import CGImageSourceCreateThumbnailAtIndex, CGImageSourceCreateWithURL
    source = CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(path)), None)
    small = source and CGImageSourceCreateThumbnailAtIndex(source, 0, {"kCGImageSourceCreateThumbnailFromImageAlways": True, "kCGImageSourceThumbnailMaxPixelSize": 96,
                                                                      "kCGImageSourceCreateThumbnailWithTransform": True})
    if not small:
        return None
    png = NSBitmapImageRep.alloc().initWithCGImage_(small).representationUsingType_properties_(4, None)
    return "data:image/png;base64," + base64.b64encode(bytes(png)).decode()
