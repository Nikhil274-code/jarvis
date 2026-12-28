"""Show Jarvis a picture of a thing: a small floating panel that takes pictures in (dropped, pasted, from a file, or selected on the frozen
screen), lets you select exactly what matters in them, and hands that back. Its own process, only while it is open:

    python -m jarvis.ui.show_me FOLDER

FOLDER is private and temporary; every picture taken in is written there as PNG and nowhere else. JSON lines, boxes in pixels of the file:
    in   {"open": "panel"|"paste"|"select"|"freeze"|"file", "name": "", "examples": [example...], "kind": "is"|"not", "kept": n}   first, or again
         {"tested": {"sure": n, "unsure": n, "text": "..."}}   {"note": "..."}   {"save": "name"}   {"press": "test"}   {"close": true}
    out  {"done": {"name": "...", "examples": [example...]}}   {"test": {"examples": [example...]}}   {"cancelled": true}
An example: {"file", "box": [x, y, w, h] or null, "point": [x, y] or null, "kind": "is"|"not", "dots": 2.0 or null, "from"}.
The end of stdin closes it. The arithmetic is in show_me_geometry.py, the drawing in show_me_views.py, the frozen screen in show_me_freeze.py.
"""

import json
import os
import subprocess
import sys
import threading
import traceback
from pathlib import Path

import objc
from AppKit import (NSAccessibilityAnnouncementKey, NSAccessibilityAnnouncementRequestedNotification,
                    NSAccessibilityPostNotificationWithUserInfo, NSApp, NSAppearance, NSApplication, NSApplicationActivationPolicyAccessory,
                    NSBackingStoreBuffered, NSColor, NSControlSizeRegular, NSControlSizeSmall, NSDragOperationCopy, NSDragOperationNone,
                    NSEvent, NSEventModifierFlagCommand, NSFloatingWindowLevel, NSFont, NSMakeRect, NSModalResponseOK, NSOpenPanel, NSPanel, NSPasteboard,
                    NSPasteboardTypePNG, NSPasteboardTypeTIFF, NSPasteboardURLReadingFileURLsOnlyKey, NSScreen, NSScrollView, NSText,
                    NSTextField, NSTextFieldRoundedBezel, NSView, NSWindowAnimationBehaviorNone, NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless, NSWindowStyleMaskNonactivatingPanel)
from Foundation import NSURL, NSObject
from PyObjCTools import AppHelper

from jarvis.ui import show_me_freeze as freezing
from jarvis.ui import show_me_geometry as g
from jarvis.ui.show_me_views import Kinds, PanelButton, PictureView, TargetView, Thumb, image_of

WIDTH, HEIGHT, PAD = 420, 520, 16
THUMB, GAP = 52, 6
VANISH = 0.15  # seconds for the panel to be gone from the screen before the picture is taken
# The best copy first: an app that offers a picture in several kinds offers TIFF as the plain one.
IMAGE_TYPES = [NSPasteboardTypePNG, "public.heic", "public.jpeg", "org.webmproject.webp", "com.compuserve.gif", NSPasteboardTypeTIFF]
FILE_TYPES = ["public.png", "public.jpeg", "public.heic", "org.webmproject.webp", "public.tiff", "com.compuserve.gif"]
SELECT = "Click the thing, or draw a box around it. Without a box, the whole picture counts."
ADJUST = "Drag the edges, or use the arrow keys, with Shift to resize. Return when it's right."
SPOT = "Click the spot to press."
ONE_MORE = "Drop, paste or select the next picture."
ANOTHER = "Drop, paste or select the new picture. The old one stays until then."
NO_EDGES = "I can't tell where that ends. Draw a box around it."
TONES = {"plain": (1, 1, 1, 0.75), "good": (0.45, 0.90, 0.58, 1), "bad": (1.0, 0.76, 0.38, 1)}


def refs():
    from jarvis.demo import refs  # brings in the recognition: not needed to put the panel up or to freeze the screen
    return refs


def log(text: str):
    print(f"[show me] {text}", file=sys.stderr, flush=True)


def write_line(message: dict):
    print(json.dumps(message), flush=True)


def leave():
    sys.stdout.flush()
    os._exit(0)  # SystemExit raised inside an AppKit callback is caught and logged, not obeyed


def pictures_on(board) -> list:
    """What a pasteboard holds, as refs.open_image takes it. Files first: Finder puts a file's icon beside it as a picture."""
    files = board.readObjectsForClasses_options_([NSURL], {NSPasteboardURLReadingFileURLsOnlyKey: True})
    if files:
        return [str(u.path()) for u in files]
    kind = board.availableTypeFromArray_(IMAGE_TYPES)
    return [bytes(board.dataForType_(kind))] if kind else []


def choose_files() -> list:
    panel = NSOpenPanel.openPanel()
    panel.setAllowsMultipleSelection_(True)
    panel.setAllowedContentTypes_([objc.lookUpClass("UTType").typeWithIdentifier_(t) for t in FILE_TYPES])
    panel.setMessage_("Choose a picture of what Jarvis should look for")
    NSApp().activateIgnoringOtherApps_(True)
    return [str(u.path()) for u in panel.URLs()] if panel.runModal() == NSModalResponseOK else []


class KeyPanel(NSPanel):
    def canBecomeKeyWindow(self):  # a borderless panel can't take keys without this
        return True

    def performKeyEquivalent_(self, event):
        return self.owner.command_key(event) or objc.super(KeyPanel, self).performKeyEquivalent_(event)

    def cancelOperation_(self, sender):  # Esc, wherever the keyboard is
        self.owner.cancel_(sender)


class Root(NSView):
    """The panel's dark ground; pictures can be dropped anywhere on it."""

    def isFlipped(self):
        return True

    def draggingEntered_(self, info):
        takes = bool(info.draggingPasteboard().availableTypeFromArray_(["public.file-url", *IMAGE_TYPES]))
        self.owner.dropping(takes)
        return NSDragOperationCopy if takes else NSDragOperationNone

    def draggingExited_(self, info):
        self.owner.dropping(False)

    def performDragOperation_(self, info):
        self.owner.dropping(False)
        return self.owner.take_in(pictures_on(info.draggingPasteboard()), "drop")


class Panel(NSObject):
    """send: takes a message for Jarvis. The rest is what touches the real Mac, so that a test can put something else there."""

    @objc.python_method
    def start(self, folder, send=write_line, leave=leave, take=freezing.screencapture, displays=freezing.displays, choose=choose_files,
              board=NSPasteboard.generalPasteboard, may_look=None, show=True):
        from jarvis.permissions import screen_recording_granted
        self.folder, self.send, self.leave, self.take, self.displays = Path(folder), send, leave, take, displays
        self.choose, self.board, self.may_look, self.show = choose, board, may_look or screen_recording_granted, show
        self.entries = []  # {"example", "image", "size", "picture": as refs opened it, "mine": its file was written here, "accepted"}
        self.now = None  # the one being worked on; None while there is room for a new one
        self.replacing = None
        self.kind, self.kept = "is", 0  # what a new example is at first; how many Jarvis has that aren't shown here
        self.testing, self.count, self.frozen = False, 0, None
        self.shown = False  # it has been on screen: cancelling a selection then goes back to it
        self.build()
        return self

    # -- how it looks ----------------------------------------------------------------------
    @objc.python_method
    def build(self):
        panel = KeyPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH, HEIGHT), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel, NSBackingStoreBuffered, False)
        panel.owner = self
        panel.setReleasedWhenClosed_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(True)
        panel.setLevel_(NSFloatingWindowLevel)
        panel.setHidesOnDeactivate_(False)
        panel.setMovableByWindowBackground_(True)
        panel.setAnimationBehavior_(NSWindowAnimationBehaviorNone)  # gone at once, so it isn't half there in the picture of the screen
        panel.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary)
        panel.setTitle_("Show Jarvis")  # not drawn; VoiceOver says it
        root = Root.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))
        root.owner = self
        root.setWantsLayer_(True)
        root.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.08, 0.92).CGColor())
        root.layer().setCornerRadius_(12)
        root.registerForDraggedTypes_(["public.file-url", *IMAGE_TYPES])
        panel.setContentView_(root)
        self.panel, self.root = panel, root
        inner = WIDTH - 2 * PAD

        self.text("Show Jarvis what to look for", (PAD, 12, inner, 20), 14, 1.0, 0.3)
        x = PAD
        self.sources = []
        for title, action, width, says in (("Paste", "paste:", 62, "Paste a picture from the clipboard"),
                                           ("Choose file…", "chooseFile:", 100, "Choose a picture file"),
                                           ("Select on screen", "selectScreen:", 120, "Hold the screen as it is now, then select something on it")):
            self.sources.append(self.button(title, action, (x, 40, width, 26), says))
            x += width
        self.picture = PictureView.alloc().initWithFrame_screen_(NSMakeRect(PAD, 76, inner, 212), False)
        self.picture.changed, self.picture.clicked = self.box_changed, self.picture_clicked
        self.picture.accepted, self.picture.cancelled = self.accept_box, self.escape
        root.addSubview_(self.picture)
        self.message = NSTextField.wrappingLabelWithString_("")
        self.message.setFrame_(NSMakeRect(PAD, 294, inner, 32))
        self.message.setFont_(NSFont.systemFontOfSize_(12))
        self.message.setSelectable_(False)
        self.message.cell().setTruncatesLastVisibleLine_(True)
        root.addSubview_(self.message)

        self.target = TargetView.alloc().initWithFrame_(NSMakeRect(PAD, 334, 64, 64))
        root.addSubview_(self.target)
        left = PAD + 64 + 10
        self.kinds = Kinds.segmentedControlWithLabels_trackingMode_target_action_(
            ["This is it", "Ignore this"], 0, self, "chooseKind:")
        self.kinds.setFrame_(NSMakeRect(left, 335, 164, 26))
        self.kinds.setAccessibilityLabel_("What this example is")
        root.addSubview_(self.kinds)
        self.replace = self.button("Replace", "replace:", (left + 168, 335, 74, 26), "Replace this example with another picture")
        self.remove = self.button("Remove", "remove:", (left + 242, 335, 72, 26), "Remove this example")
        self.spot = self.button("Mark where to press", "markSpot:", (left, 370, 164, 26), "Mark the spot to press; without one it is the middle")
        self.whole = self.button("Whole picture", "wholePicture:", (left + 168, 370, 146, 26), "Take the box away: the whole picture counts")

        self.strip = NSScrollView.alloc().initWithFrame_(NSMakeRect(PAD, 410, inner, THUMB))
        self.strip.setDrawsBackground_(False)
        self.strip.setHasHorizontalScroller_(False)
        self.strip.setAccessibilityLabel_("Examples")
        self.thumbs = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, inner, THUMB))
        self.strip.setDocumentView_(self.thumbs)
        root.addSubview_(self.strip)

        self.name = NSTextField.alloc().initWithFrame_(NSMakeRect(PAD, 477, 160, 24))
        self.name.setBezelStyle_(NSTextFieldRoundedBezel)
        self.name.setPlaceholderString_("Name it")
        self.name.setFont_(NSFont.systemFontOfSize_(13))
        self.name.setAccessibilityLabel_("Name")
        self.name.setTarget_(self)
        self.name.setAction_("save:")  # Return in the name saves; leaving the field does not
        self.name.cell().setSendsActionOnEndEditing_(False)
        self.name.cell().setScrollable_(True)
        self.name.setDelegate_(self)
        root.addSubview_(self.name)
        self.cancel_button = self.button("Cancel", "cancel:", (180, 476, 76, 26), "Close without saving", False)
        self.test = self.button("Test", "test:", (256, 476, 70, 26), "Try to find it on the screen now", False)
        self.save_button = self.button("Save", "save:", (326, 476, 80, 26), "Save these examples", False)
        self.save_button.setBezelColor_(NSColor.controlAccentColor())
        self.refresh()

    @objc.python_method
    def text(self, string, frame, size, alpha, weight):
        label = NSTextField.labelWithString_(string)
        label.setFrame_(NSMakeRect(*frame))
        label.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
        label.setTextColor_(NSColor.colorWithWhite_alpha_(1, alpha))
        self.root.addSubview_(label)
        return label

    @objc.python_method
    def button(self, title, action, frame, says, small=True):
        button = PanelButton.buttonWithTitle_target_action_(title, self, action)
        button.setFrame_(NSMakeRect(*frame))
        button.setControlSize_(NSControlSizeSmall if small else NSControlSizeRegular)
        button.setFont_(NSFont.systemFontOfSize_(11 if small else 12))
        button.setAccessibilityLabel_(title.rstrip("…"))
        button.setAccessibilityHelp_(says)
        button.setToolTip_(says)
        self.root.addSubview_(button)
        return button

    @objc.python_method
    def say(self, text, tone="plain"):
        self.message.setStringValue_(text)
        self.message.setToolTip_(text)  # all of it, should it be longer than the two lines there is room for
        *rgb, alpha = TONES[tone]
        self.message.setTextColor_(NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, alpha))
        if tone != "plain":  # heard only with VoiceOver on
            NSAccessibilityPostNotificationWithUserInfo(self.panel, NSAccessibilityAnnouncementRequestedNotification,
                                                        {NSAccessibilityAnnouncementKey: text})

    @objc.python_method
    def guide(self):
        """What to do next, when there is nothing more pressing to say."""
        if self.now is None:
            self.say(ANOTHER if self.replacing is not None else ONE_MORE if self.entries else "")
        else:
            self.say(SPOT if self.picture.marking else ADJUST if self.picture.box else SELECT)

    @objc.python_method
    def refresh(self):
        entry = self.entry()
        for view in (self.replace, self.remove, self.spot, self.whole, self.kinds):
            view.setEnabled_(entry is not None)
        example = entry["example"] if entry else {}
        self.kinds.setSelectedSegment_(1 if example.get("kind") == "not" else 0)
        self.spot.setTitle_("Click the spot…" if self.picture.marking else "Press the middle" if example.get("point") else "Mark where to press")
        self.spot.setAccessibilityLabel_(self.spot.title())
        self.whole.setEnabled_(bool(example.get("box")))
        enough = bool(self.entries) if self.kept else any(e["example"]["kind"] == "is" for e in self.entries)
        self.save_button.setEnabled_(enough)
        self.test.setEnabled_(enough and not self.testing)
        self.picture.hint = "Drop a picture here, or press ⌘V"
        if entry:
            self.target.show(entry["image"], entry["size"], example["box"], example["point"])
        else:
            self.target.show(None, (1, 1), None, None)
        self.refresh_strip()

    @objc.python_method
    def refresh_strip(self):
        thumbs, wanted = list(self.thumbs.subviews()), len(self.entries) + 1
        for extra in thumbs[wanted:]:
            extra.removeFromSuperview()
        for i in range(len(thumbs), wanted):
            thumb = Thumb.alloc().initWithFrame_(NSMakeRect(i * (THUMB + GAP), 0, THUMB, THUMB))
            thumb.setTag_(i)
            thumb.setTarget_(self)
            thumb.setAction_("chooseExample:")
            self.thumbs.addSubview_(thumb)
        self.thumbs.setFrame_(NSMakeRect(0, 0, max(wanted * (THUMB + GAP) - GAP, WIDTH - 2 * PAD), THUMB))
        for i, thumb in enumerate(self.thumbs.subviews()):
            if i < len(self.entries):
                entry = self.entries[i]
                example, chosen = entry["example"], i in (self.now, self.replacing)
                thumb.show(entry["image"], entry["size"], example["box"], example["kind"], chosen)
                says = f"Example {i + 1}, {'ignore this' if example['kind'] == 'not' else 'this is it'}{', selected' if chosen else ''}"
            else:
                thumb.show(None, (1, 1), None, "is", self.now is None and self.replacing is None)
                says = "Add an example"
            thumb.setAccessibilityLabel_(says)
            thumb.setToolTip_(says)

    @objc.python_method
    def entry(self):
        return None if self.now is None else self.entries[self.now]

    @objc.python_method
    def choose_entry(self, i):
        """Works on this example; None: makes room for a new picture."""
        self.now = i
        if i is None:
            self.picture.show(None, (1, 1))
        else:
            self.replacing = None
            entry = self.entries[i]
            self.picture.show(entry["image"], entry["size"], entry["example"]["box"], entry["example"]["point"], entry["example"]["kind"])
        self.refresh()
        self.guide()
        thumb = self.thumbs.subviews()[len(self.entries) if i is None else i]
        self.thumbs.scrollRectToVisible_(thumb.frame())

    @objc.python_method
    def present(self):
        self.shown = True
        if not self.show or self.panel.isVisible():
            return
        pointer, screens = NSEvent.mouseLocation(), NSScreen.screens()
        frames = [(f.origin.x, f.origin.y, f.size.width, f.size.height) for f in (s.frame() for s in screens)]
        room = screens[g.display_at((pointer.x, pointer.y), frames)].visibleFrame()
        self.panel.setFrameOrigin_((room.origin.x + (room.size.width - WIDTH) / 2, room.origin.y + (room.size.height - HEIGHT) / 2))
        self.panel.recalculateKeyViewLoop()
        self.panel.makeKeyAndOrderFront_(None)
        self.panel.makeFirstResponder_(self.picture)
        NSApp().activateIgnoringOtherApps_(True)

    # -- pictures coming in ----------------------------------------------------------------
    @objc.python_method
    def take_in(self, sources, how) -> bool:
        """Every one that can be used becomes an example. Whether any did."""
        self.present()
        trouble, took = "", False
        for source in sources:
            try:
                picture = refs().open_image(source)
            except refs().BadImage as e:
                trouble = str(e)
                continue
            except OSError as e:
                trouble = f"I can't read that file: {e.strerror or e}."
                continue
            self.add(picture, self.write(picture), None, picture.dots, how)
            took = True
        if trouble:
            self.say(trouble, "bad")
        return took

    @objc.python_method
    def new_file(self) -> Path:
        while True:
            self.count += 1
            path = self.folder / f"{self.count}.png"
            if not path.exists():
                return path

    @objc.python_method
    def write(self, picture) -> Path:
        path = self.new_file()
        freezing.save_picture(picture, path)
        return path

    @objc.python_method
    def add(self, picture, path, box, dots, how):
        example = {"file": str(path), "box": box, "point": None, "kind": self.kind, "dots": dots, "from": how}
        entry = self.load(example, picture, mine=True)
        if self.replacing is None:
            self.entries.append(entry)
            self.choose_entry(len(self.entries) - 1)
        else:
            i, old = self.replacing, self.entries[self.replacing]
            example["kind"] = old["example"]["kind"]
            self.entries[i] = entry
            self.forget(old)
            self.choose_entry(i)
        self.altered()

    @objc.python_method
    def load(self, example, picture=None, mine=False):
        cg = freezing.decode(example["file"])
        size = freezing.size_of(cg)
        return {"example": example, "image": image_of(cg, size), "size": size, "picture": picture, "mine": mine,
                "accepted": (example["box"], example["point"])}

    @objc.python_method
    def forget(self, entry):
        if entry["mine"]:  # a file that came with "open" belongs to a saved reference: that is for Jarvis to delete
            Path(entry["example"]["file"]).unlink(missing_ok=True)

    @objc.python_method
    def dropping(self, on):
        self.picture.dropping = on
        self.picture.setNeedsDisplay_(True)

    def paste_(self, sender):
        found = pictures_on(self.board())
        if found:
            self.take_in(found, "paste")
        else:
            self.present()
            self.say("There's no picture on the clipboard.", "bad")

    def chooseFile_(self, sender):
        self.take_in(self.choose(), "file")

    # -- the frozen screen -----------------------------------------------------------------
    def selectScreen_(self, sender):
        self.grab("select")

    @objc.python_method
    def grab(self, how):
        if self.panel.isVisible():
            self.panel.orderOut_(None)
            AppHelper.callLater(VANISH, self.shoot, how)
        else:
            self.shoot(how)

    @objc.python_method
    def shoot(self, how):
        if self.frozen is not None:
            return
        trouble = ""
        if not self.may_look():
            trouble = "I can't see the screen. Turn on Screen Recording for Jarvis in System Settings, Privacy & Security."
        else:
            try:
                shots = freezing.freeze(self.folder, self.displays(), self.take)
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                log(f"freezing the screen failed: {type(e).__name__}: {e}")
                trouble = "I couldn't take a picture of the screen."
        if trouble:
            self.present()
            self.say(trouble, "bad")
            return
        self.frozen = freezing.Frozen(shots, lambda shot, box: self.selected(shot, box, how), self.not_selected, self.suggest_on_screen)
        if self.show:
            self.frozen.show()

    @objc.python_method
    def suggest_on_screen(self, shot, pixel):
        try:
            if "picture" not in shot:
                shot["picture"] = refs().open_image(shot["png"], shot["dots"])
            return self.suggestion(shot["picture"], pixel)
        except refs().BadImage as e:
            return str(e)

    @objc.python_method
    def suggestion(self, picture, pixel):
        h, w = picture.pixels.shape[:2]
        found = refs().suggest(picture, min(int(pixel[0]), w - 1), min(int(pixel[1]), h - 1))
        return found and tuple(int(v) for v in found)

    @objc.python_method
    def selected(self, shot, box, how):
        self.frozen = None
        part, within = g.cut(box, round(g.MARGIN * shot["dots"]), shot["size"])
        path = self.new_file()
        freezing.save_part(shot["cg"], part, path)
        self.present()
        self.add(None, path, list(within), shot["dots"], how)

    @objc.python_method
    def not_selected(self):
        self.frozen = None
        if self.entries or self.shown:
            self.present()
        else:  # opened only to select something, and that was cancelled
            self.cancel_(None)

    # -- selecting in the panel ------------------------------------------------------------
    @objc.python_method
    def box_changed(self):
        example, view = self.entry()["example"], self.picture
        example["box"], example["point"] = view.box and list(view.box), view.point and list(view.point)
        self.altered()
        self.refresh()
        self.guide()

    @objc.python_method
    def picture_clicked(self, pixel):
        entry = self.entry()
        try:
            if entry["picture"] is None:
                entry["picture"] = refs().open_image(entry["example"]["file"], entry["example"]["dots"])
            found = self.suggestion(entry["picture"], pixel)
        except refs().BadImage as e:
            self.say(str(e), "bad")
            return
        if found:
            self.picture.put(found, suggested=True)
        else:
            self.say(NO_EDGES, "bad")

    @objc.python_method
    def accept_box(self):
        entry = self.entry()
        if entry is None:
            return
        self.picture.suggested = False
        entry["accepted"] = entry["example"]["box"], entry["example"]["point"]
        self.picture.refresh()
        self.panel.makeFirstResponder_(self.name)

    @objc.python_method
    def escape(self):
        """Takes back what was changed since the last Return; with nothing to take back, closes."""
        entry, view = self.entry(), self.picture
        if entry and view.marking:
            view.marking = False
            self.refresh()
            self.guide()
        elif entry and (entry["example"]["box"], entry["example"]["point"]) != entry["accepted"]:
            box, point = entry["accepted"]
            view.point = None
            view.put(box and tuple(box))
            if point:
                view.mark(point)
        else:
            self.cancel_(None)

    def markSpot_(self, sender):
        if self.entry()["example"]["point"]:
            self.picture.point = None
            self.picture.refresh()
            self.box_changed()
            return
        self.picture.marking = not self.picture.marking
        self.refresh()
        self.guide()

    def wholePicture_(self, sender):
        self.picture.put(None)

    # -- the examples ----------------------------------------------------------------------
    def chooseExample_(self, sender):
        i = sender.tag()
        if i == len(self.entries):
            self.replacing, i = None, None
        self.choose_entry(i)

    def chooseKind_(self, sender):
        self.entry()["example"]["kind"] = self.picture.kind = "not" if sender.selectedSegment() == 1 else "is"
        self.picture.refresh()
        self.altered()
        self.refresh()
        self.guide()

    def replace_(self, sender):
        self.replacing = self.now
        self.choose_entry(None)

    def remove_(self, sender):
        self.forget(self.entries.pop(self.now))
        self.testing = False
        self.choose_entry(min(self.now, len(self.entries) - 1) if self.entries else None)

    # -- to and from Jarvis ----------------------------------------------------------------
    @objc.python_method
    def altered(self):
        """An answer still to come would be about something else than what is here now."""
        self.testing = False
        self.refresh()

    @objc.python_method
    def examples(self):
        return [e["example"] for e in self.entries]

    def test_(self, sender):
        self.testing = True
        self.send({"test": {"examples": self.examples()}})
        self.refresh()
        self.say("Looking for it…")

    def save_(self, sender):
        if not self.save_button.isEnabled():
            self.say("Show me at least one example of the thing itself first.", "bad")
            return
        self.send({"done": {"name": str(self.name.stringValue()).strip(), "examples": self.examples()}})
        self.leave()

    def cancel_(self, sender):
        self.throw_away()
        self.send({"cancelled": True})
        self.leave()

    @objc.python_method
    def throw_away(self):
        for entry in self.entries:
            self.forget(entry)

    @objc.python_method
    def handle(self, message: dict):
        if "open" in message:
            self.open(message)
        elif "tested" in message:
            if self.testing:
                self.testing = False
                self.refresh()
                self.say(str(message["tested"]["text"]), "good" if message["tested"].get("sure") else "bad")
        elif "note" in message:
            self.testing = False
            self.refresh()
            self.say(str(message["note"]), "bad")
        elif "save" in message:
            self.name.setStringValue_(message["save"])
            self.save_(None)
        elif "press" in message:
            if self.test.isEnabled():
                self.test_(None)
        elif "close" in message:
            self.close()
        else:
            log(f"ignoring a message I don't know: {', '.join(message)}")

    @objc.python_method
    def close(self):
        self.throw_away()
        self.leave()

    @objc.python_method
    def open(self, message):
        how = message["open"]
        self.kind, self.kept = message.get("kind") or "is", message.get("kept", self.kept)
        if message.get("name"):
            self.name.setStringValue_(message["name"])
        gone = False
        for example in message.get("examples") or []:
            try:
                self.entries.append(self.load(dict(example)))
            except OSError as e:
                log(str(e))
                gone = True
        if self.entries:
            self.choose_entry(0)
        if gone:
            self.say("One of the pictures I had is gone.", "bad")
        if how == "paste":
            self.paste_(None)
        elif how in ("select", "freeze"):
            self.grab(how)
        else:
            self.present()
            if how == "file":
                self.chooseFile_(None)

    # -- the keys --------------------------------------------------------------------------
    @objc.python_method
    def command_key(self, event) -> bool:
        """There is no menu bar here, so what its Edit menu would do is done by hand."""
        key, writing = str(event.charactersIgnoringModifiers()).lower(), isinstance(self.panel.firstResponder(), NSText)
        if not key or not event.modifierFlags() & NSEventModifierFlagCommand:
            return False
        if key == "v" and not (writing and not pictures_on(self.board())):
            self.paste_(None)
        elif writing and key in "vxcaz":
            NSApp().sendAction_to_from_({"v": "paste:", "x": "cut:", "c": "copy:", "a": "selectAll:", "z": "undo:"}[key], None, self.panel)
        elif key == "w":
            self.cancel_(None)
        elif key in "=+-":
            self.picture.enlarge(1 / 1.5 if key == "-" else 1.5)
        elif key == "0":
            self.picture.enlarge(0)
        else:
            return False
        return True

    def control_textView_doCommandBySelector_(self, control, view, selector):
        if selector in ("cancelOperation:", b"cancelOperation:"):  # Esc while typing the name
            self.cancel_(None)
            return True
        return False


def read_stdin(panel):
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            log(f"ignoring an unreadable message of {len(line)} characters")
            continue
        AppHelper.callAfter(panel.handle, message)
    AppHelper.callAfter(panel.close)  # Jarvis is gone, or done with this


def broke():
    """An error nobody expected: end, and let Jarvis see it. macOS's own question about it would be hidden behind a frozen screen."""
    traceback.print_exc()
    sys.stderr.flush()
    os._exit(1)


def main(argv: list[str]):
    if len(argv) != 1 or not Path(argv[0]).is_dir():
        sys.exit("usage: python -m jarvis.ui.show_me FOLDER")
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)  # no Dock icon
    panel = Panel.alloc().init().start(argv[0])
    threading.Thread(target=read_stdin, args=(panel,), name="show-me-stdin", daemon=True).start()
    AppHelper.runEventLoop(unexpectedErrorAlert=broke)


if __name__ == "__main__":
    main(sys.argv[1:])
