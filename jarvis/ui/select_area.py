"""Circle to ask: shows a frozen screenshot over the whole main screen, lightly dimmed, and lets you draw
any shape around something with the mouse or trackpad. Inside your shape stays sharp; that part is
what Jarvis looks at. (A blurred background was tried: you couldn't see what to mark.) Prints what you drew, as fractions of the screen (origin top left), then exits:

    python -m jarvis.ui.select_area screenshot.png
    -> {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.1, "points": [[0.1, 0.25], ...]}

"points" is the outline when you drew around something, or null when you only underlined or
scribbled across it (then the box around your stroke is used).
Exit code 1: cancelled with Esc. Exit code 2: nothing drawn within TIMEOUT_SECONDS.
Run by jarvis/tools/screen.py as its own process, because AppKit windows need a main thread.
"""

import json
import os
import sys

import objc
from AppKit import (NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered,
                    NSBezierPath, NSColor, NSCursor, NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                    NSGraphicsContext, NSImage, NSLineCapStyleRound, NSLineJoinStyleRound, NSScreen,
                    NSScreenSaverWindowLevel, NSView, NSWindow, NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless)
from Foundation import NSAttributedString, NSMakePoint, NSMakeRect, NSObject, NSTimer
from PyObjCTools import AppHelper

TIMEOUT_SECONDS = 30
MIN_SIZE = 12  # points; a tap or a tiny wiggle isn't a selection
# An outline encloses something when its area is at least this share of the box around it; less is
# a line or a scribble (an underline has almost no area).
ENCLOSED_SHARE = 0.2
MIN_OUTLINE = 30  # points; an outline narrower or flatter than this is a line
LINE_REACH = 90  # points; the box around a line is grown to at least this, mostly upward
MAX_POINTS = 300  # sent back; a long drag records thousands
DIM = 0.25  # black over the frozen screen outside your selection; still easy to read
HINT = "Draw around anything  ·  Esc to cancel"
ESC = 53


def area(points) -> float:
    """Shoelace area of the outline, closed back to its start."""
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]))) / 2


class KeyWindow(NSWindow):
    def canBecomeKeyWindow(self):  # a borderless window can't take keys (Esc) without this
        return True


class DrawView(NSView):
    def initWithFrame_image_(self, frame, image):
        self = objc.super(DrawView, self).initWithFrame_(frame)
        self.image = image
        self.points = []
        return self

    def acceptsFirstResponder(self):
        return True

    def resetCursorRects(self):
        self.addCursorRect_cursor_(self.bounds(), NSCursor.crosshairCursor())

    def drawRect_(self, rect):
        bounds = self.bounds()
        # The screen as it was, dimmed just enough that your selection and the glass line stand out.
        self.image.drawInRect_(bounds)
        NSColor.colorWithCalibratedWhite_alpha_(0, DIM).set()
        NSBezierPath.fillRect_(bounds)
        if len(self.points) < 2:
            self.draw_hint(bounds)
            return
        path = self.smooth_path()
        if self.encloses():
            # Inside your shape the screen is sharp again: exactly what Jarvis will look at.
            NSGraphicsContext.saveGraphicsState()
            closed = path.copy()
            closed.closePath()
            closed.addClip()
            self.image.drawInRect_(bounds)
            NSGraphicsContext.restoreGraphicsState()
        # A liquid-glass line: a wide soft blue glow, a milky body and a bright highlight on top.
        for (r, g, b, a), width in (((0.55, 0.80, 1.0, 0.18), 22), ((1, 1, 1, 0.35), 8), ((1, 1, 1, 0.95), 2.2)):
            NSColor.colorWithCalibratedRed_green_blue_alpha_(r, g, b, a).set()
            path.setLineWidth_(width)
            path.stroke()

    @objc.python_method
    def smooth_path(self):
        """Curves through the midpoints between mouse samples, so a quick drag isn't jagged."""
        path = NSBezierPath.bezierPath()
        path.setLineCapStyle_(NSLineCapStyleRound)
        path.setLineJoinStyle_(NSLineJoinStyleRound)
        pts = self.points
        path.moveToPoint_(NSMakePoint(*pts[0]))
        for (x0, y0), (x1, y1) in zip(pts[1:], pts[2:]):
            mid = NSMakePoint((x0 + x1) / 2, (y0 + y1) / 2)
            path.curveToPoint_controlPoint1_controlPoint2_(mid, NSMakePoint(x0, y0), NSMakePoint(x0, y0))
        path.lineToPoint_(NSMakePoint(*pts[-1]))
        return path

    @objc.python_method
    def draw_hint(self, bounds):
        attrs = {NSFontAttributeName: NSFont.systemFontOfSize_weight_(16, 0.3),
                 NSForegroundColorAttributeName: NSColor.whiteColor()}
        text = NSAttributedString.alloc().initWithString_attributes_(HINT, attrs)
        size = text.size()
        pill = NSMakeRect((bounds.size.width - size.width) / 2 - 22, bounds.size.height - 120,
                          size.width + 44, size.height + 20)
        shape = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(pill, pill.size.height / 2,
                                                                       pill.size.height / 2)
        NSColor.colorWithCalibratedWhite_alpha_(0, 0.45).set()  # a dark glass pill, readable on any screen
        shape.fill()
        NSColor.colorWithCalibratedWhite_alpha_(1, 0.45).set()
        shape.setLineWidth_(1)
        shape.stroke()
        text.drawAtPoint_(NSMakePoint(pill.origin.x + 22, pill.origin.y + 10))

    @objc.python_method
    def box(self):
        xs, ys = [p[0] for p in self.points], [p[1] for p in self.points]
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)

    @objc.python_method
    def encloses(self) -> bool:
        _, _, w, h = self.box()
        # A wobbly underline has plenty of area for its thin box; a real outline is tall and wide.
        return min(w, h) >= MIN_OUTLINE and area(self.points) >= ENCLOSED_SHARE * w * h

    def mouseDown_(self, event):
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        self.points = [(p.x, p.y)]
        self.setNeedsDisplay_(True)

    def mouseDragged_(self, event):
        if not self.points:
            return
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        self.points.append((p.x, p.y))
        self.setNeedsDisplay_(True)

    def mouseUp_(self, event):
        if not self.points:
            return
        x, y, w, h = self.box()
        if w < MIN_SIZE and h < MIN_SIZE:
            self.points = []  # a tap: let them try again
            self.setNeedsDisplay_(True)
            return
        b = self.bounds()
        W, H = b.size.width, b.size.height
        step = max(1, len(self.points) // MAX_POINTS)
        outline = [[px / W, 1 - py / H] for px, py in self.points[::step]] if self.encloses() else None
        if outline is None:
            # An underline or a strike-through: what it marks is mostly above it, so grow the box upward.
            if h < LINE_REACH:
                grow = LINE_REACH - h
                y, h = y - 0.3 * grow, h + grow
            if w < LINE_REACH:
                x, w = x - (LINE_REACH - w) / 2, LINE_REACH
            x, y = max(0, x), max(0, y)
            w, h = min(w, W - x), min(h, H - y)
        finish(0, {"x": x / W, "w": w / W, "y": 1 - (y + h) / H, "h": h / H, "points": outline})

    def keyDown_(self, event):
        if event.keyCode() == ESC:
            finish(1)


class Timeout(NSObject):
    def fire_(self, timer):
        finish(2)


def finish(code: int, box: dict | None = None):
    if box is not None:
        print(json.dumps(box), flush=True)
    # os._exit: SystemExit raised inside an AppKit callback is caught and logged, not obeyed.
    os._exit(code)


def main(argv: list[str]):
    if len(argv) != 1:
        sys.exit("usage: python -m jarvis.ui.select_area SCREENSHOT.png")
    image = NSImage.alloc().initWithContentsOfFile_(argv[0])
    if image is None:
        sys.exit(f"can't read {argv[0]}")
    frame = NSScreen.screens()[0].frame()  # the one with the menu bar, which `screencapture -m` captures
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    window = KeyWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    window.setLevel_(NSScreenSaverWindowLevel)  # above the menu bar and the Dock
    window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                  | NSWindowCollectionBehaviorFullScreenAuxiliary)
    view = DrawView.alloc().initWithFrame_image_(NSMakeRect(0, 0, frame.size.width, frame.size.height), image)
    window.setContentView_(view)
    window.makeKeyAndOrderFront_(None)
    window.makeFirstResponder_(view)
    app.activateIgnoringOtherApps_(True)
    timeout = Timeout.alloc().init()
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        TIMEOUT_SECONDS, timeout, "fire:", None, False)
    AppHelper.runEventLoop()


if __name__ == "__main__":
    main(sys.argv[1:])
