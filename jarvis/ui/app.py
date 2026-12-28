"""The orb window (top-left, click-through, on every Space) and the menu-bar icon.

Started by Jarvis (jarvis/ui/events.py), which writes JSON lines to stdin: {"state": ...},
{"speaking": bool}, {"level": rms, "source": "mic"|"voice"}. Menu choices go back as JSON lines on
stdout: {"cmd": "mute"|"unmute"|"stop"|"quit"}. Logs go to stderr.
What macOS tells this process (another app in front, sleep, lock, charger, network) goes back too: jarvis/ui/mac_watch.py.
Esc while Jarvis is thinking or talking sends "stop" (from any app: a global key monitor, which works
because Jarvis has Accessibility). Stdin closing means Jarvis exited.

Preview without Jarvis:  uv run python -m jarvis.ui             (your chosen style)
                         uv run python -m jarvis.ui --compare   (all three side by side)
"""

import json
import re
import sys
import threading

import objc
from AppKit import (NSApp, NSApplication, NSFont, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered,
                    NSColor, NSEvent, NSEventMaskKeyDown, NSControlStateValueOff, NSControlStateValueOn, NSImage, NSMenu, NSMenuItem,
                    NSPanel, NSScreen, NSStatusBar, NSStatusWindowLevel, NSVariableStatusItemLength,
                    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary,
                    NSWindowCollectionBehaviorStationary, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel)
from Foundation import NSURL, NSMakeRect, NSObject
from PyObjCTools import AppHelper
from WebKit import WKWebView, WKWebViewConfiguration

from Quartz import CGEventGetIntegerValueField, kCGEventSourceUserData

from jarvis import synthetic
from jarvis.demo.play import TAG, Events, combo
from jarvis.config import CONFIG_PATH, ROOT, load_config

PAGE = ROOT / "jarvis" / "ui" / "orb.html"
STYLES = {"rings": "Holographic rings", "glass": "Liquid glass", "halo": "Waveform halo"}
STATUS_TEXT = {"asleep": "Asleep. Say “Jarvis”", "listening": "Listening…",
               "thinking": "Thinking…", "speaking": "Speaking…"}
ICONS = {"asleep": "waveform.circle", "awake": "waveform.circle.fill", "muted": "mic.slash.circle"}
MARGIN = 6  # points between the orb window and the menu bar / screen edge
ESC = 53  # key code
KEY_E, KEY_0 = 14, 29  # key codes: Cmd held, then E, then 0, answers the question on screen (jarvis/screen_answer.py)
CHORD_SECONDS = 1.5
ANSWER_CANCEL_SECONDS = 90  # reading and thinking take a while; Esc this soon after the hotkey can still cancel
COMMAND_FLAG = 1 << 20  # NSEventModifierFlagCommand
BOX_WIDTH, BOX_PAD, BOX_TOP = 560, 14, 8
LABEL_HEIGHT = 22  # room under each orb for its name, in the side-by-side preview


def _same_key(event, key) -> bool:
    return (event.keyCode(), event.modifierFlags() & Events.ALL) == key


def _from_player(event) -> bool:
    """A key the player pressed (jarvis/demo/play.py) is not the user reaching for the stop key."""
    e = event.CGEvent()
    return e is not None and CGEventGetIntegerValueField(e, kCGEventSourceUserData) == TAG


def log(text: str):
    print(f"[ui] {text}", file=sys.stderr, flush=True)


def send(cmd: str):
    print(json.dumps({"cmd": cmd}), flush=True)


def save_style(style: str):
    """Rewrites ui.orb_style in config.yaml so the choice survives a restart."""
    text = CONFIG_PATH.read_text()
    new, n = re.subn(r"^(  orb_style:\s*)\w+", rf"\g<1>{style}", text, flags=re.M)
    if n != 1:
        log(f"config.yaml has no ui.orb_style line; style {style!r} not saved")
        return
    CONFIG_PATH.write_text(new)


class Controller(NSObject, protocols=[objc.protocolNamed("WKNavigationDelegate")]):
    def initWithConfig_preview_compare_(self, cfg, preview, compare):
        self = objc.super(Controller, self).init()
        self.style = cfg.get("orb_style", "rings")
        if self.style not in STYLES:
            raise ValueError(f"ui.orb_style must be one of {', '.join(STYLES)}, not {self.style!r}")
        self.size = int(cfg.get("size", 180))
        self.preview, self.compare = preview or compare, compare
        # One orb normally; one per style, side by side, when comparing.
        self.orbs = []  # [{"web", "style", "ready", "pending"}]
        self.state, self.speaking, self.muted = "asleep", False, False
        self.moving = False  # a scroll going on by itself
        self.box, self.box_label, self.box_shown = None, None, 0
        self.outlines = None
        self.desk = None  # Jarvis's own window and the quick command (jarvis/ui/desk.py)
        self.sign, self.demo, self.player = None, "", None  # what the sign says is going on, and the process playing it
        if not (preview or compare) and cfg.get("window", True):
            from jarvis.ui.desk import Desk
            self.desk = Desk.alloc().initWithSend_controller_(lambda message: print(json.dumps(message), flush=True), self)
        for i, style in enumerate(STYLES if compare else [self.style]):
            self._build_window(i, style)
        self._build_menu()
        if not (preview or compare):
            self._watch_mac()
            self._watch_stop_key()
        if self.desk:
            self.desk.take_over()
        return self

    @objc.python_method
    def _watch_mac(self):
        from jarvis.permissions import accessibility_granted
        from jarvis.ui.mac_watch import MacWatch
        self.mac = MacWatch.alloc().initWithSend_(lambda message: print(json.dumps(message), flush=True))
        try:
            self.mac.start(keys=accessibility_granted())
        except Exception as e:  # not worth losing the orb over: Jarvis then looks for itself (jarvis/power.py)
            log(f"can't hear from macOS what goes on: {type(e).__name__}: {e}")

    @objc.python_method
    def _watch_stop_key(self):
        """Esc stops Jarvis, but only while it's thinking or talking: the rest of the time Esc is
        left to whatever app you're in. The monitors only observe keys; they never swallow one."""
        import time
        self.e_at = self.answer_at = 0.0
        self.stop_key = combo((load_config().get("demonstrations") or {}).get("stop_key", "escape"))

        def on_key(event):
            self.mac.touched()
            code = event.keyCode()
            if code == ESC and self.box is not None and self.box.isVisible():
                self.box.orderOut_(None)  # Esc also puts the answer box away
            if code == ESC and time.monotonic() - self.answer_at <= ANSWER_CANCEL_SECONDS:
                send("answer_cancel")  # takes back a multiple-choice click still waiting
            if self.desk and self.desk.owns(event.window()):
                return event  # Jarvis's own window has its own use for Esc
            if self.player and _same_key(event, self.stop_key) and not _from_player(event):
                self.end_player()
                return event
            if (code == ESC and not _from_player(event) and (self.speaking or self.moving or self.state in ("thinking", "speaking"))
                    and not synthetic.recent()):
                send("stop")
            if event.modifierFlags() & COMMAND_FLAG and not synthetic.recent():
                if code == KEY_E:
                    self.e_at = time.monotonic()
                elif code == KEY_0 and time.monotonic() - self.e_at <= CHORD_SECONDS:
                    self.e_at = 0.0
                    self.answer_at = time.monotonic()
                    send("answer_screen")
            return event
        self.key_monitors = [NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyDown, on_key),
                             NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSEventMaskKeyDown, on_key)]

    # -- window --------------------------------------------------------------------------
    @objc.python_method
    def _build_window(self, index: int, style: str):
        frame = NSScreen.mainScreen().visibleFrame()  # excludes the menu bar and the Dock
        height = self.size + (LABEL_HEIGHT if self.compare else 0)
        x = frame.origin.x + MARGIN + index * self.size
        y = frame.origin.y + frame.size.height - height - MARGIN
        rect = NSMakeRect(x, y, self.size, height)
        window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect, NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False)
        window.setOpaque_(False)
        window.setBackgroundColor_(NSColor.clearColor())
        window.setHasShadow_(False)
        window.setLevel_(NSStatusWindowLevel)
        window.setIgnoresMouseEvents_(True)  # clicks go to whatever is underneath
        window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                      | NSWindowCollectionBehaviorStationary
                                      | NSWindowCollectionBehaviorFullScreenAuxiliary)
        web = WKWebView.alloc().initWithFrame_configuration_(
            NSMakeRect(0, 0, self.size, height), WKWebViewConfiguration.alloc().init())
        web.setValue_forKey_(False, "drawsBackground")
        web.setNavigationDelegate_(self)
        window.setContentView_(web)
        url = NSURL.fileURLWithPath_(str(PAGE))
        web.loadFileURL_allowingReadAccessToURL_(url, url.URLByDeletingLastPathComponent())
        window.orderFrontRegardless()
        self.orbs.append({"window": window, "web": web, "style": style, "ready": False, "pending": []})

    def webView_didFinishNavigation_(self, web, navigation):
        orb = next(o for o in self.orbs if o["web"] is web)
        orb["ready"] = True
        self._eval(orb, f"jarvis.set({json.dumps({'style': orb['style']})})")
        if self.compare:
            self._eval(orb, f"jarvis.set({json.dumps({'label': STYLES[orb['style']]})})")
        for msg in orb["pending"]:
            self._eval(orb, f"jarvis.set({json.dumps(msg)})")
        orb["pending"].clear()
        # Start the demo only once every orb is loaded, so side-by-side orbs move in step.
        if self.preview and all(o["ready"] for o in self.orbs):
            self._eval_all("jarvis.demo(true)")

    def webView_didFailNavigation_withError_(self, web, navigation, error):
        log(f"orb page failed to load: {error}")

    @objc.python_method
    def _eval(self, orb: dict, script: str):
        orb["web"].evaluateJavaScript_completionHandler_(script, None)

    @objc.python_method
    def _eval_all(self, script: str):
        for orb in self.orbs:
            if orb["ready"]:
                self._eval(orb, script)

    @objc.python_method
    def js(self, msg: dict):
        for orb in self.orbs:
            if orb["ready"]:
                self._eval(orb, f"jarvis.set({json.dumps(msg)})")
            else:
                orb["pending"].append(msg)

    # -- menu bar ------------------------------------------------------------------------
    @objc.python_method
    def _build_menu(self):
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        self.status_line = menu.addItemWithTitle_action_keyEquivalent_("", None, "")
        self.status_line.setEnabled_(False)
        menu.addItem_(NSMenuItem.separatorItem())
        if self.desk:
            for title, action in (("Open Jarvis", "openWindow:"), ("Quick command", "openQuick:")):
                menu.addItemWithTitle_action_keyEquivalent_(title, action, "").setTarget_(self)
            menu.addItem_(NSMenuItem.separatorItem())
        self.stop_item = menu.addItemWithTitle_action_keyEquivalent_("Stop talking  (Esc)", "stopTalking:", "")
        self.stop_item.setTarget_(self)
        self.mute_item = menu.addItemWithTitle_action_keyEquivalent_("Pause listening", "toggleMute:", "")
        self.mute_item.setTarget_(self)
        style_menu = NSMenu.alloc().init()
        self.style_items = {}
        for key, title in STYLES.items():
            it = style_menu.addItemWithTitle_action_keyEquivalent_(title, "chooseStyle:", "")
            it.setTarget_(self)
            it.setRepresentedObject_(key)
            self.style_items[key] = it
        style_item = menu.addItemWithTitle_action_keyEquivalent_("Orb style", None, "")
        style_item.setSubmenu_(style_menu)
        demo = menu.addItemWithTitle_action_keyEquivalent_("Show the orb", "showDemo:", "")
        demo.setTarget_(self)
        menu.addItem_(NSMenuItem.separatorItem())
        quit_item = menu.addItemWithTitle_action_keyEquivalent_(
            "Quit preview" if self.preview else "Quit Jarvis", "quit:", "q")
        quit_item.setTarget_(self)
        self.item.setMenu_(menu)
        self._refresh_menu()

    @objc.python_method
    def _refresh_menu(self):
        shown = "speaking" if self.speaking else self.state
        self.status_line.setTitle_("Paused. Not listening" if self.muted else STATUS_TEXT[shown])
        self.mute_item.setTitle_("Resume listening" if self.muted else "Pause listening")
        self.stop_item.setEnabled_(self.speaking or self.state in ("thinking", "speaking"))
        for key, it in self.style_items.items():
            it.setState_(NSControlStateValueOn if key == self.style else NSControlStateValueOff)
        icon = "muted" if self.muted else ("asleep" if shown == "asleep" else "awake")
        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(ICONS[icon], "Jarvis")
        image.setTemplate_(True)  # follows the menu bar's light/dark appearance
        self.item.button().setImage_(image)

    def openWindow_(self, sender):
        self.desk.open("main")

    def openQuick_(self, sender):
        self.desk.open("quick")

    def stopTalking_(self, sender):
        send("stop")

    def toggleMute_(self, sender):
        self.muted = not self.muted
        send("mute" if self.muted else "unmute")
        self.js({"muted": self.muted})
        if self.desk:
            self.desk.show({"muted": self.muted})
        self._refresh_menu()

    def chooseStyle_(self, sender):
        self.style = sender.representedObject()
        save_style(self.style)
        if self.compare:  # every style is already on screen; this just records the pick
            self._refresh_menu()
            return
        self.js({"style": self.style})
        self._refresh_menu()
        if self.state == "asleep" and not self.speaking:
            self.showDemo_(None)  # let the new style be seen right away

    def showDemo_(self, sender):
        self._eval_all("jarvis.demo(false)")

    def quit_(self, sender):
        if self.preview:
            NSApp.terminate_(None)
        else:
            send("quit")  # Jarvis shuts down, which closes stdin and ends this process

    # -- messages from Jarvis --------------------------------------------------------------
    # -- the answer box --------------------------------------------------------------------
    @objc.python_method
    def _build_box(self):
        """A small dark box at the top middle of the screen. Like the orb it never takes focus and lets clicks
        through, so the window you're working in stays exactly as it is."""
        from AppKit import NSTextField, NSView
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, BOX_WIDTH, 60), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered, False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setLevel_(NSStatusWindowLevel)
        # Clicks on the box reach it (its close button); a non-activating panel takes them without taking focus
        # from the window you're in.
        panel.setIgnoresMouseEvents_(False)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                     | NSWindowCollectionBehaviorStationary
                                     | NSWindowCollectionBehaviorFullScreenAuxiliary)
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, BOX_WIDTH, 60))
        view.setWantsLayer_(True)
        view.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.08, 0.92).CGColor())
        view.layer().setCornerRadius_(12)
        label = NSTextField.wrappingLabelWithString_("")
        label.setFont_(NSFont.systemFontOfSize_(14))
        label.setTextColor_(NSColor.whiteColor())
        label.setSelectable_(False)
        view.addSubview_(label)
        from AppKit import NSButton, NSBezelStyleInline
        close = NSButton.buttonWithTitle_target_action_("✕", self, "closeAnswer:")
        close.setBordered_(False)
        close.setBezelStyle_(NSBezelStyleInline)
        close.setContentTintColor_(NSColor.colorWithWhite_alpha_(1.0, 0.75))
        close.setFont_(NSFont.systemFontOfSize_(13))
        view.addSubview_(close)
        panel.setContentView_(view)
        self.box, self.box_label, self.box_close = panel, label, close

    @objc.python_method
    def show_answer(self, text: str, seconds: float, code: bool = False):
        """A short answer in a small box; a long one gets a wider box and smaller text until all of it fits."""
        from AppKit import NSFont
        if self.box is None:
            self._build_box()
        label = self.box_label
        label.setStringValue_(text)
        full = NSScreen.mainScreen().visibleFrame()
        max_h = full.size.height * 0.85 - 2 * BOX_PAD
        widths = [w for w in (BOX_WIDTH, 760, 960, 1200) if w <= full.size.width - 40] or [BOX_WIDTH]
        width, height = widths[-1], max_h
        for size in (14, 13, 12, 11, 10, 9):
            label.setFont_(NSFont.monospacedSystemFontOfSize_weight_(size - 1, 0) if code else NSFont.systemFontOfSize_(size))
            fits = [(w, label.cell().cellSizeForBounds_(NSMakeRect(0, 0, w - 2 * BOX_PAD - 18, 100000)).height)
                    for w in widths]
            fits = [(w, h) for w, h in fits if h <= max_h]
            if fits:
                width, height = fits[0]
                break
        height = min(height, max_h)  # past 9 points the end is cut; that's over 150 lines of code
        inner = width - 2 * BOX_PAD - 18  # room for the close button
        label.setFrame_(NSMakeRect(BOX_PAD, BOX_PAD, inner, height))
        box_h = height + 2 * BOX_PAD
        self.box.setFrame_display_(NSMakeRect(full.origin.x + (full.size.width - width) / 2,
                                              full.origin.y + full.size.height - box_h - BOX_TOP,
                                              width, box_h), True)
        self.box.contentView().setFrame_(NSMakeRect(0, 0, width, box_h))
        self.box_close.setFrame_(NSMakeRect(width - 26, box_h - 24, 22, 20))  # top right, over the text's margin
        self.box.orderFrontRegardless()
        self.box_shown += 1
        shown = self.box_shown
        AppHelper.callLater(seconds, lambda: self.box_shown == shown and self.box.orderOut_(None))

    # -- the sign while watching or playing (jarvis/demo) ------------------------------------
    @objc.python_method
    def _build_sign(self):
        from AppKit import NSBezelStyleRounded, NSButton, NSTextField, NSView
        full = NSScreen.mainScreen().visibleFrame()
        width, height = 380, 34
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(full.origin.x + (full.size.width - width) / 2, full.origin.y + full.size.height - height - 6, width, height),
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setLevel_(NSStatusWindowLevel)
        panel.setBecomesKeyOnlyIfNeeded_(True)
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary | NSWindowCollectionBehaviorFullScreenAuxiliary)
        view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, height))
        view.setWantsLayer_(True)
        view.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.08, 0.92).CGColor())
        view.layer().setCornerRadius_(height / 2)
        dot = NSTextField.labelWithString_("\u25cf")
        dot.setFrame_(NSMakeRect(14, 7, 16, 20))
        label = NSTextField.labelWithString_("")
        label.setFrame_(NSMakeRect(34, 8, width - 124, 18))
        label.setTextColor_(NSColor.whiteColor())
        label.setFont_(NSFont.systemFontOfSize_(13))
        label.cell().setLineBreakMode_(4)  # NSLineBreakByTruncatingTail
        button = NSButton.buttonWithTitle_target_action_("Stop", self, "signPressed:")
        button.setBezelStyle_(NSBezelStyleRounded)
        button.setFrame_(NSMakeRect(width - 84, 4, 74, 26))
        for part in (dot, label, button):
            view.addSubview_(part)
        panel.setContentView_(view)
        self.sign, self.sign_dot, self.sign_label, self.sign_button = panel, dot, label, button

    @objc.python_method
    def show_sign(self, state: str, text: str, pid):
        if state == "note":  # a word on a change, in the sign's place when nothing else is going on there
            if self.demo not in ("watching", "playing", "paused"):
                self.show_sign("said", text, None)
                self.sign_button.setHidden_(True)
                AppHelper.callLater(3, lambda: self.demo == "said" and self.show_sign("", "", None))
            return
        self.demo, self.player = state, pid if state in ("playing", "paused") else None
        if not state:
            if self.sign is not None:
                self.sign.orderOut_(None)
            return
        if self.sign is None:
            self._build_sign()
        self.sign_button.setHidden_(False)
        self.sign_label.setStringValue_(text)
        self.sign_dot.setTextColor_({"watching": NSColor.systemRedColor(), "playing": NSColor.systemGreenColor()}.get(state, NSColor.systemYellowColor()))
        self.sign_button.setTitle_("Done" if state == "watching" else "Stop")
        self.sign.orderFrontRegardless()

    @objc.python_method
    def end_player(self):
        """Straight to the player, which lets go of every key by itself: this works while Jarvis is thinking, or stuck."""
        import os
        import signal
        pid, self.player = self.player, None
        if pid:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:  # over already
                pass
        send("demo_stop")

    def signPressed_(self, sender):
        if self.demo == "watching":
            send("demo_done")
        else:
            self.end_player()

    @objc.python_method
    def jarvis_ended(self):
        """Without a Jarvis there is nothing to show, except its window when that was open: it waits for the next one."""
        if not (self.desk and self.desk.left_alone()):
            NSApp.terminate_(None)
            return
        NSStatusBar.systemStatusBar().removeStatusItem_(self.item)
        for window in [orb["window"] for orb in self.orbs] + [self.box, self.sign]:
            if window is not None:
                window.orderOut_(None)

    def closeAnswer_(self, sender):
        self.box.orderOut_(None)

    @objc.python_method
    def handle(self, msg: dict):
        if self.desk:
            if "aside" in msg:
                self.desk.aside(msg["aside"], bool(msg.get("hide")))
                return
            if "aside_over" in msg:
                self.desk.aside_over(msg["aside_over"])
                return
            self.desk.show(msg.get("desk", msg))
        if "desk" in msg:
            return
        if "answer" in msg:
            self.show_answer(str(msg["answer"]), float(msg.get("seconds") or 20), bool(msg.get("code")))
            return
        if "demo" in msg:
            self.show_sign(msg["demo"], str(msg.get("text") or ""), msg.get("pid"))
            return
        if "outline" in msg:
            if self.outlines is None:
                from jarvis.ui.outlines import Outlines
                self.outlines = Outlines()
            self.outlines.show(msg["outline"])
            return
        if "moving" in msg:
            self.moving = bool(msg["moving"])
            return
        if "state" in msg:
            self.state = msg["state"]
        if "speaking" in msg:
            self.speaking = bool(msg["speaking"])
        self.js(msg)
        if "state" in msg or "speaking" in msg:
            self._refresh_menu()


def read_stdin(controller):
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            log(f"ignoring unreadable message: {line.rstrip()!r}")
            continue
        AppHelper.callAfter(controller.handle, msg)
    AppHelper.callAfter(controller.jarvis_ended)


def main(argv: list[str] | None = None):
    argv = sys.argv[1:] if argv is None else argv
    preview, compare = "--preview" in argv, "--compare" in argv
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon
    controller = Controller.alloc().initWithConfig_preview_compare_(load_config().get("ui", {}), preview, compare)
    if not (preview or compare):
        threading.Thread(target=read_stdin, args=(controller,), name="ui-stdin", daemon=True).start()
    AppHelper.runEventLoop(installInterrupt=preview or compare)


if __name__ == "__main__":
    main()
