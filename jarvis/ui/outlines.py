"""Thin frames round what Jarvis has found on the screen, while it only points things out (jarvis/demo/given.py). Clicks go through them, and they are
in no picture of the screen. A whole line: it is sure. A dashed one: it isn't."""

from AppKit import (NSBackingStoreBuffered, NSBezierPath, NSColor, NSPanel, NSScreen, NSStatusWindowLevel, NSView, NSWindowCollectionBehaviorCanJoinAllSpaces,
                    NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowCollectionBehaviorStationary, NSWindowSharingNone, NSWindowStyleMaskBorderless,
                    NSWindowStyleMaskNonactivatingPanel)
from Foundation import NSInsetRect, NSMakeRect

AROUND, MOST = 5, 24   # points of air round the thing; frames at once


class Frame(NSView):
    sure = True

    def drawRect_(self, _rect):
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(NSInsetRect(self.bounds(), 2, 2), 6, 6)
        if not self.sure:
            path.setLineDash_count_phase_((5.0, 4.0), 2, 0)
        for width, colour in ((4, NSColor.colorWithWhite_alpha_(0, 0.45)), (2, NSColor.systemGreenColor() if self.sure else NSColor.systemYellowColor())):
            path.setLineWidth_(width)   # dark under light: it shows on any ground
            colour.set()
            path.stroke()


class Outlines:
    def __init__(self):
        self.panels = []

    def _panel(self):
        panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(NSMakeRect(0, 0, 10, 10), NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
                                                                             NSBackingStoreBuffered, False)
        panel.setReleasedWhenClosed_(False)
        panel.setOpaque_(False)
        panel.setBackgroundColor_(NSColor.clearColor())
        panel.setHasShadow_(False)
        panel.setIgnoresMouseEvents_(True)
        panel.setSharingType_(NSWindowSharingNone)
        panel.setLevel_(NSStatusWindowLevel)
        panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary | NSWindowCollectionBehaviorFullScreenAuxiliary)
        panel.setContentView_(Frame.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10)))
        return panel

    def show(self, found: list):
        """found: [x, y, width, height, sure] from the top left of the first display, as clicks are. None left: they go, and take nothing more."""
        found = found[:MOST]
        while len(self.panels) < len(found):
            self.panels.append(self._panel())
        for panel in self.panels[len(found):]:
            panel.orderOut_(None)
        if not found:
            self.panels = []
            return
        top = NSScreen.screens()[0].frame().size.height
        for panel, (x, y, w, h, sure) in zip(self.panels, found):
            panel.setFrame_display_(NSMakeRect(x - AROUND, top - y - h - AROUND, w + 2 * AROUND, h + 2 * AROUND), False)
            panel.contentView().sure = bool(sure)
            panel.contentView().setNeedsDisplay_(True)
            panel.orderFrontRegardless()
