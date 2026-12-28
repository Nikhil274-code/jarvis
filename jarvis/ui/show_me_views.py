"""What is drawn when Jarvis is shown a picture (jarvis/ui/show_me.py): the picture with the box on it, the same view in the panel and over a
frozen display; the small view of what is selected; the strip of examples. They tell the panel what happened and decide nothing themselves."""

import objc
from AppKit import (NSAccessibilityPostNotification, NSAccessibilityValueChangedNotification, NSBezierPath, NSButton, NSColor,
                    NSCompositingOperationSourceOver, NSCursor, NSEventModifierFlagShift, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSGraphicsContext, NSImage, NSImageInterpolationHigh, NSImageInterpolationNone,
                    NSSegmentedControl, NSTrackingActiveAlways, NSTrackingArea, NSTrackingInVisibleRect, NSTrackingMouseEnteredAndExited, NSTrackingMouseMoved,
                    NSView)
from Foundation import NSAttributedString, NSMakePoint, NSMakeRect, NSObject

from jarvis.ui import show_me_geometry as g

DIM = 0.45  # black over what is not selected
DIM_SCREEN = 0.25  # the same over a frozen display, where you still have to find the thing
LENS, LENS_SCREEN = 96, 132  # points; the magnifier in the panel and over a display
MAGNIFIED = 8  # dots of the display to a pixel of the picture in the magnifier
LENS_STAYS = 1.5  # seconds after the last arrow key
CLICK = 3  # points; moved less than this between press and release, it was a click
RETURN, ENTER, ESC, BACKSPACE = 36, 76, 53, 51
ARROWS = {123: (-1, 0), 124: (1, 0), 125: (0, 1), 126: (0, -1)}
KIND = {"is": (0.35, 0.85, 0.50), "not": (1.0, 0.45, 0.40)}
GLASS = (0.55, 0.80, 1.0)  # the blue of the line in select_area.py


def white(alpha):
    return NSColor.colorWithCalibratedWhite_alpha_(1, alpha)


def black(alpha):
    return NSColor.colorWithCalibratedWhite_alpha_(0, alpha)


def colour(rgb, alpha=1.0):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, alpha)


def rounded(box, radius):
    return NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSMakeRect(*box), radius, radius)


def words(text, size=12, alpha=0.9, weight=0.0):
    return NSAttributedString.alloc().initWithString_attributes_(
        text, {NSFontAttributeName: NSFont.systemFontOfSize_weight_(size, weight), NSForegroundColorAttributeName: white(alpha)})


def write(text, middle, **k):
    """One line of text with its middle here."""
    line = words(text, **k)
    line.drawAtPoint_(NSMakePoint(middle[0] - line.size().width / 2, middle[1] - line.size().height / 2))


def image_of(cg, size):
    """Its size is set to its pixels, so that parts of it can be named in pixels."""
    return NSImage.alloc().initWithCGImage_size_(cg, size)


def draw_part(image, size, part, into, smooth=True):
    """part in pixels of the picture, origin top left; into in points of a flipped view."""
    NSGraphicsContext.currentContext().setImageInterpolation_(NSImageInterpolationHigh if smooth else NSImageInterpolationNone)
    x, y, w, h = part
    image.drawInRect_fromRect_operation_fraction_respectFlipped_hints_(
        NSMakeRect(*into), NSMakeRect(x, size[1] - y - h, w, h), NSCompositingOperationSourceOver, 1.0, True, None)


def draw_cross(at, reach):
    x, y = at
    for shade, width in ((black(0.7), 3.5), (NSColor.whiteColor(), 1.5)):
        path = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - reach * 0.6, y - reach * 0.6, reach * 1.2, reach * 1.2))
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            path.moveToPoint_(NSMakePoint(x + dx * reach * 0.3, y + dy * reach * 0.3))
            path.lineToPoint_(NSMakePoint(x + dx * reach, y + dy * reach))
        path.setLineWidth_(width)
        shade.set()
        path.stroke()


class PictureView(NSView):
    """changed(), clicked(pixel), accepted(), cancelled() are set by whoever shows it."""

    def initWithFrame_screen_(self, frame, screen):
        self = objc.super(PictureView, self).initWithFrame_(frame)
        self.screen = screen  # over a whole frozen display: the magnifier follows the pointer, and the hint is drawn here
        self.image, self.size, self.sharp = None, (1, 1), 2.0
        self.box = self.point = None
        self.suggested = False  # the box is a guess nobody has touched yet
        self.kind, self.marking, self.dropping, self.hint = "is", False, False, ""
        self.zoom, self.centre = 1.0, None
        self.hold = None  # what the mouse has hold of: (what, pressed at, the box then)
        self.lens = None  # (where it is drawn beside, the pixel it is about)
        self.pill_low = False
        self.drawn = []
        self.changed = self.accepted = self.cancelled = lambda: None
        self.clicked = lambda pixel: None
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_("AXImage")
        self.setAccessibilityLabel_("Frozen screen" if screen else "Picture")
        self.setAccessibilityHelp_("Click the thing or draw a box around it. Arrow keys move the box, with Shift they resize it. "
                                   "Return accepts, Escape cancels.")
        self.addTrackingArea_(NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            self.bounds(), NSTrackingMouseMoved | NSTrackingMouseEnteredAndExited | NSTrackingActiveAlways | NSTrackingInVisibleRect, self, None))
        return self

    def isFlipped(self):
        return True

    def acceptsFirstResponder(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDownCanMoveWindow(self):  # a drag on the picture draws; on the empty place for one it moves the panel
        return self.image is None

    def resetCursorRects(self):
        if self.image is not None:
            self.addCursorRect_cursor_(self.bounds(), NSCursor.crosshairCursor())

    def becomeFirstResponder(self):
        self.setNeedsDisplay_(True)
        return True

    def resignFirstResponder(self):
        self.lens = None
        self.setNeedsDisplay_(True)
        return True

    def accessibilityValue(self):
        if self.image is None:
            return "No picture yet"
        if self.box is None:
            return "Nothing selected" if self.screen else "The whole picture"
        x, y, w, h = self.box
        spot = f", pressed at {round(self.point[0] - x)}, {round(self.point[1] - y)} within it" if self.point else ""
        return f"Box {w} by {h} pixels, {x} from the left, {y} from the top{spot}"

    @objc.python_method
    def show(self, image, size, box=None, point=None, kind="is"):
        self.image, self.size, self.box, self.point, self.kind = image, size, box, point, kind
        self.zoom, self.centre, self.marking, self.suggested, self.lens, self.hold = 1.0, None, False, False, None, None
        if self.window():
            self.window().invalidateCursorRectsForView_(self)
        self.setNeedsDisplay_(True)

    @objc.python_method
    def at(self):
        b = self.bounds().size
        return g.fit((b.width, b.height), self.size, self.zoom, self.centre)

    @objc.python_method
    def put(self, box, suggested=False):
        """The box is now this."""
        self.point = g.carry(self.point, self.box, box)
        self.box, self.suggested = box, suggested
        self.refresh()
        NSAccessibilityPostNotification(self, NSAccessibilityValueChangedNotification)
        self.changed()

    @objc.python_method
    def mark(self, pixel):
        """The spot to press, kept inside the box. Whole pixels: that is what the file has."""
        x, y, w, h = self.box or (0, 0, *self.size)
        self.point = min(max(int(pixel[0]), x), x + w - 1), min(max(int(pixel[1]), y), y + h - 1)
        self.refresh()
        self.changed()

    # -- drawing ---------------------------------------------------------------------------
    @objc.python_method
    def refresh(self):
        """A whole display is too much to draw again for every movement of the mouse: only what is different."""
        if not self.screen:
            self.setNeedsDisplay_(True)
            return
        now = self.parts()
        for box in self.drawn + now:
            self.setNeedsDisplayInRect_(NSMakeRect(*box))
        self.drawn = now

    @objc.python_method
    def parts(self):
        out = [self.pill_box()] if self.screen else []
        if self.box:
            out.append(g.grown(g.to_view(self.box, self.at()), 8))
        if self.lens:
            out.append(g.grown(self.lens_box(), 4))
        return out

    @objc.python_method
    def lens_box(self):
        b, side = self.bounds().size, LENS_SCREEN if self.screen else LENS
        return *g.lens_at(self.lens[0], side, (b.width, b.height)), side, side

    @objc.python_method
    def pill_box(self):
        b, size = self.bounds().size, words(self.hint, size=15, weight=0.3).size()
        w, h = size.width + 44, size.height + 20
        return (b.width - w) / 2, b.height - 110 - h if self.pill_low else 90, w, h

    def drawRect_(self, rect):
        b = self.bounds()
        whole = (0, 0, b.size.width, b.size.height)
        if not self.screen:
            rounded(whole, 8).addClip()
            black(0.35).set()
            NSBezierPath.fillRect_(b)
        if self.image is None:
            self.draw_empty(whole)
            return
        at = self.at()
        shown = g.to_view((0, 0, *self.size), at)
        if not self.screen:
            NSColor.colorWithCalibratedWhite_alpha_(0.5, 1).set()  # what shows through a picture with see-through parts
            NSBezierPath.fillRect_(NSMakeRect(*shown))
        draw_part(self.image, self.size, (0, 0, *self.size), shown)
        box = g.to_view(self.box, at) if self.box else None
        if box or self.screen:
            shade = NSBezierPath.bezierPathWithRect_(b)
            if box:
                shade.appendBezierPathWithRect_(NSMakeRect(*box))
                shade.setWindingRule_(1)  # even-odd: all but the box
            black(DIM_SCREEN if self.screen else DIM).set()
            shade.fill()
        if box:
            self.draw_box(box)
        if self.point:
            scale, left, top = at
            draw_cross((left + (self.point[0] + 0.5) * scale, top + (self.point[1] + 0.5) * scale), 9)
        if self.screen:
            self.draw_pill()
        if self.lens:
            self.draw_lens()
        if self.dropping or (not self.screen and self.window() and self.window().firstResponder() is self):
            edge = rounded(g.grown(whole, -1), 7)
            edge.setLineWidth_(3 if self.dropping else 2)
            colour(GLASS, 1 if self.dropping else 0.6).set()
            edge.stroke()

    @objc.python_method
    def draw_empty(self, whole):
        edge = rounded(g.grown(whole, -8), 8)
        edge.setLineWidth_(1.5)
        edge.setLineDash_count_phase_([6, 5], 2, 0)
        (colour(GLASS) if self.dropping else white(0.35)).set()
        edge.stroke()
        middle = whole[2] / 2, whole[3] / 2
        write(self.hint, (middle[0], middle[1] - 10), size=14, weight=0.2)
        write("PNG, JPEG, HEIC, WebP, TIFF or GIF", (middle[0], middle[1] + 13), size=11, alpha=0.6)

    @objc.python_method
    def draw_box(self, box):
        line = colour(KIND["not"]) if self.kind == "not" else NSColor.whiteColor()
        for shade, width in ((black(0.6), 3.5), (line, 1.5)):
            path = NSBezierPath.bezierPathWithRect_(NSMakeRect(*box))
            path.setLineWidth_(width)
            if self.suggested:
                path.setLineDash_count_phase_([5, 4], 2, 0)
            shade.set()
            path.stroke()
        for x, y in g.handles(box):
            dot = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 3.5, y - 3.5, 7, 7))
            line.set()
            dot.fill()
            black(0.7).set()
            dot.setLineWidth_(1)
            dot.stroke()

    @objc.python_method
    def draw_pill(self):
        box = self.pill_box()
        shape = rounded(box, box[3] / 2)
        black(0.72).set()
        shape.fill()
        white(0.35).set()
        shape.setLineWidth_(1)
        shape.stroke()
        write(self.hint, (box[0] + box[2] / 2, box[1] + box[3] / 2), size=15, weight=0.3, alpha=1)

    @objc.python_method
    def draw_lens(self):
        x, y, side, _ = self.lens_box()
        pixel = self.lens[1]
        window = self.window()
        mag = MAGNIFIED / (window.backingScaleFactor() if window else self.sharp)
        NSGraphicsContext.saveGraphicsState()
        frame = rounded((x, y, side, side), 10)
        frame.addClip()
        NSColor.colorWithCalibratedWhite_alpha_(0.08, 1).set()
        frame.fill()
        part, into = g.lens_part(pixel, side, mag, self.size)
        draw_part(self.image, self.size, part, (x + into[0], y + into[1], into[2], into[3]), smooth=False)
        middle = x + side / 2, y + side / 2
        if self.box:
            line = NSBezierPath.bezierPathWithRect_(NSMakeRect(
                middle[0] + (self.box[0] - pixel[0]) * mag, middle[1] + (self.box[1] - pixel[1]) * mag, self.box[2] * mag, self.box[3] * mag))
            for shade, width in ((black(0.6), 3), (NSColor.whiteColor(), 1.5)):
                shade.set()
                line.setLineWidth_(width)
                line.stroke()
        for shade, width in ((black(0.6), 3), (colour(GLASS), 1)):
            cross = NSBezierPath.bezierPath()
            for dx, dy in ((8, 0), (0, 8)):
                cross.moveToPoint_(NSMakePoint(middle[0] - dx, middle[1] - dy))
                cross.lineToPoint_(NSMakePoint(middle[0] + dx, middle[1] + dy))
            cross.setLineWidth_(width)
            shade.set()
            cross.stroke()
        NSGraphicsContext.restoreGraphicsState()
        white(0.7).set()
        frame.setLineWidth_(1.5)
        frame.stroke()

    # -- the mouse -------------------------------------------------------------------------
    @objc.python_method
    def where(self, event):
        p = self.convertPoint_fromView_(event.locationInWindow(), None)
        return p.x, p.y

    @objc.python_method
    def look_closer(self, point):
        self.lens = point, g.to_picture(point, self.at(), self.size)

    def mouseDown_(self, event):
        if self.image is None:
            return
        if self.window():
            self.window().makeFirstResponder_(self)
        p, at = self.where(event), self.at()
        pixel = g.to_picture(p, at, self.size)
        spot = self.point and (at[1] + self.point[0] * at[0], at[2] + self.point[1] * at[0])
        if self.marking or (spot and max(abs(spot[0] - p[0]), abs(spot[1] - p[1])) <= g.REACH):
            what = "point"
        else:
            what = (self.box and g.grip(p, g.to_view(self.box, at))) or "new"
        self.hold = what, p, self.box
        if what == "point" and self.marking:
            self.marking = False
            self.mark(pixel)
        self.look_closer(p)
        self.refresh()

    def mouseDragged_(self, event):
        if self.hold is None:
            return
        what, start, box = self.hold
        p, at = self.where(event), self.at()
        pixel = g.to_picture(p, at, self.size)
        dx, dy = (p[0] - start[0]) / at[0], (p[1] - start[1]) / at[0]
        self.look_closer(p)
        if what == "point":
            self.mark(pixel)
        elif what == "new":
            if max(abs(p[0] - start[0]), abs(p[1] - start[1])) >= CLICK:
                self.put(g.box_between(g.to_picture(start, at, self.size), pixel, self.size))
        elif what == "move":
            self.put(g.move(box, dx, dy, self.size))
        else:
            self.put(g.resize(box, what, dx, dy, self.size))

    def mouseUp_(self, event):
        if self.hold is None:
            return
        (what, start, _), p = self.hold, self.where(event)
        self.hold = None
        self.lens = self.lens if self.screen else None
        self.refresh()
        still = max(abs(p[0] - start[0]), abs(p[1] - start[1])) < CLICK
        # A click on a box you made yourself leaves it; on a guess, or beside the box, it asks for another guess.
        if still and (what == "new" or (what == "move" and self.suggested)):
            self.clicked(g.to_picture(p, self.at(), self.size))

    def mouseMoved_(self, event):
        if not self.screen:
            return
        p = self.where(event)
        self.look_closer(p)
        if g.inside(p, g.grown(self.pill_box(), 40)):  # the hint gets out of the way of what is under it
            self.pill_low = not self.pill_low
        self.refresh()

    def mouseEntered_(self, event):
        pass

    def mouseExited_(self, event):
        if self.hold is None:
            self.lens = None
            self.refresh()

    def magnifyWithEvent_(self, event):
        self.enlarge(1 + event.magnification(), self.where(event))

    def scrollWheel_(self, event):
        if self.image is None or self.zoom == 1:
            return
        scale, b = self.at()[0], self.bounds().size
        c = self.centre or (self.size[0] / 2, self.size[1] / 2)
        half = b.width / 2 / scale, b.height / 2 / scale  # not further than the edge, or scrolling back would seem stuck
        self.centre = tuple(min(max(v - d / scale, min(m, s / 2)), max(s - m, s / 2))
                            for v, d, m, s in zip(c, (event.scrollingDeltaX(), event.scrollingDeltaY()), half, self.size))
        self.refresh()

    @objc.python_method
    def enlarge(self, by, about=None):
        """Zooms the picture in the panel, keeping the pixel under the pointer (or the box, or the middle) where it is."""
        if self.image is None or self.screen:
            return
        b, at = self.bounds().size, self.at()
        if about is None:
            x, y, w, h = g.to_view(self.box or (0, 0, *self.size), at)
            about = x + w / 2, y + h / 2
        pixel = g.to_picture(about, at, self.size)
        base = at[0] / self.zoom
        self.zoom = min(max(self.zoom * by, 1.0), max(1.0, g.MAX_SCALE / base))
        scale = base * self.zoom
        self.centre = None if self.zoom == 1 else (pixel[0] + (b.width / 2 - about[0]) / scale, pixel[1] + (b.height / 2 - about[1]) / scale)
        self.refresh()

    # -- the keys --------------------------------------------------------------------------
    def keyDown_(self, event):
        code, shift = event.keyCode(), event.modifierFlags() & NSEventModifierFlagShift
        if code == ESC:
            self.cancelled()
        elif code in (RETURN, ENTER):
            self.accepted()
        elif code == BACKSPACE and self.image is not None:
            self.put(None)
        elif code in ARROWS and self.box:
            dx, dy = ARROWS[code]
            box = g.resize(self.box, "se", dx, dy, self.size) if shift else g.move(self.box, dx, dy, self.size)
            corner = (box[0] + box[2], box[1] + box[3]) if shift else box[:2]
            x, y, _, _ = g.to_view((*corner, 0, 0), self.at())
            self.lens = (x, y), corner
            self.put(box)
            NSObject.cancelPreviousPerformRequestsWithTarget_selector_object_(self, "putLensAway:", None)
            self.performSelector_withObject_afterDelay_("putLensAway:", None, LENS_STAYS)
        elif code not in ARROWS:
            objc.super(PictureView, self).keyDown_(event)

    def putLensAway_(self, _):
        if self.hold is None:
            self.lens = None
            self.refresh()


class TargetView(NSView):
    """What is selected, on its own."""

    def initWithFrame_(self, frame):
        self = objc.super(TargetView, self).initWithFrame_(frame)
        self.image, self.size, self.box, self.point = None, (1, 1), None, None
        self.setAccessibilityElement_(True)
        self.setAccessibilityRole_("AXImage")
        self.setAccessibilityLabel_("What Jarvis will look for")
        return self

    def isFlipped(self):
        return True

    @objc.python_method
    def show(self, image, size, box, point):
        self.image, self.size, self.box, self.point = image, size, box, point
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        b = self.bounds().size
        rounded((0, 0, b.width, b.height), 8).addClip()
        black(0.35).set()
        NSBezierPath.fillRect_(self.bounds())
        if self.image is None:
            write("Target", (b.width / 2, b.height / 2), size=11, alpha=0.45)
            return
        x, y, w, h = box = self.box or (0, 0, *self.size)
        scale, left, top = g.fit((b.width - 8, b.height - 8), (w, h))
        draw_part(self.image, self.size, box, (left + 4, top + 4, w * scale, h * scale))
        if self.point:
            draw_cross((left + 4 + (self.point[0] + 0.5 - x) * scale, top + 4 + (self.point[1] + 0.5 - y) * scale), 7)


class PanelButton(NSButton):
    """Reached with Tab whatever the system setting for keyboard navigation says: the panel must work without a mouse."""

    def canBecomeKeyView(self):
        return self.isEnabled()

    def acceptsFirstMouse_(self, event):
        return True


class Kinds(NSSegmentedControl):
    def canBecomeKeyView(self):  # as PanelButton
        return self.isEnabled()

    def acceptsFirstMouse_(self, event):
        return True


class Thumb(PanelButton):
    """One example in the strip, with a mark for its kind (a shape, not just a colour), or the place to add one."""

    def initWithFrame_(self, frame):
        self = objc.super(Thumb, self).initWithFrame_(frame)
        self.image, self.size, self.box, self.kind, self.chosen = None, (1, 1), None, "is", False
        self.setTitle_("")
        self.setBordered_(False)
        return self

    def isFlipped(self):
        return True

    @objc.python_method
    def show(self, image, size, box, kind, chosen):
        self.image, self.size, self.box, self.kind, self.chosen = image, size, box, kind, chosen
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        b = self.bounds().size
        whole = (2, 2, b.width - 4, b.height - 4)
        shape = rounded(whole, 7)
        NSGraphicsContext.saveGraphicsState()
        shape.addClip()
        black(0.35).set()
        shape.fill()
        if self.image is None:
            write("+", (b.width / 2, b.height / 2 - 1), size=20, alpha=0.8)
        else:
            x, y, w, h = part = self.box or (0, 0, *self.size)
            scale, left, top = g.fit((whole[2] - 6, whole[3] - 6), (w, h))
            draw_part(self.image, self.size, part, (whole[0] + 3 + left, whole[1] + 3 + top, w * scale, h * scale))
        NSGraphicsContext.restoreGraphicsState()
        (colour(GLASS) if self.chosen else white(0.25)).set()
        shape.setLineWidth_(2 if self.chosen else 1)
        shape.stroke()
        if self.image is not None:
            self.draw_mark((b.width - 10, b.height - 10))

    @objc.python_method
    def draw_mark(self, middle):
        x, y = middle
        disc = NSBezierPath.bezierPathWithOvalInRect_(NSMakeRect(x - 7, y - 7, 14, 14))
        colour(KIND[self.kind]).set()
        disc.fill()
        lines = [(-3, 0), (-1, 2.5), (3.5, -2.5)] if self.kind == "is" else [(-3.5, 0), (3.5, 0)]
        mark = NSBezierPath.bezierPath()
        mark.moveToPoint_(NSMakePoint(x + lines[0][0], y + lines[0][1]))
        for dx, dy in lines[1:]:
            mark.lineToPoint_(NSMakePoint(x + dx, y + dy))
        mark.setLineWidth_(2)
        black(0.85).set()
        mark.stroke()
