"""Freezing the screen to select something on it (jarvis/ui/show_me.py): one picture of every display at the same moment, each shown full size
on its own display until something is selected. The pictures of whole displays are on disk only while macOS writes them: they are read and
deleted at once, before anything is shown, so none is left behind however this ends."""

import os
import signal
import subprocess
from pathlib import Path

import Quartz
from AppKit import (NSApplication, NSBackingStoreBuffered, NSEvent, NSScreen, NSScreenSaverWindowLevel, NSWindow,
                    NSWindowCollectionBehaviorCanJoinAllSpaces, NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless)
from Foundation import NSURL, NSMakeRect
from PyObjCTools import AppHelper

from jarvis.ui import show_me_geometry as g
from jarvis.ui.show_me_views import PictureView, image_of

GREY = 128  # what refs.open_image lays under see-through parts
LEFT_ALONE = 120  # seconds; a frozen screen nobody touches lets go by itself
DRAW = "Click the thing, or draw a box around it  ·  Esc to cancel"
READY = "Return to use it  ·  arrows move it, Shift and arrows resize it  ·  Esc to cancel"
NO_EDGES = "I can't tell where that ends. Draw a box around it  ·  Esc to cancel"


def displays() -> list[dict]:
    """In the system's own order, which is the one screencapture writes its files in."""
    screens = {int(s.deviceDescription()["NSScreenNumber"]): s for s in NSScreen.screens()}
    _, ids, _ = Quartz.CGGetActiveDisplayList(32, None, None)
    out = []
    for i in ids:
        f, dots = screens[i].frame(), float(screens[i].backingScaleFactor())
        out.append({"frame": (f.origin.x, f.origin.y, f.size.width, f.size.height), "dots": dots})
    return out


def screencapture(paths: list[str]):
    subprocess.run(["screencapture", "-x", "-t", "png", *paths], check=True, capture_output=True, timeout=20)


def decode(source):
    """A CGImage of a picture file's path or bytes."""
    if isinstance(source, bytes):
        opened = Quartz.CGImageSourceCreateWithData(source, None)
    else:
        opened = Quartz.CGImageSourceCreateWithURL(NSURL.fileURLWithPath_(str(source)), None)
    cg = opened and Quartz.CGImageSourceCreateImageAtIndex(opened, 0, {Quartz.kCGImageSourceShouldCacheImmediately: True})
    if cg is None:
        raise OSError(f"macOS can't read the picture {source if not isinstance(source, bytes) else 'it was given'}")
    return cg


def size_of(cg):
    return Quartz.CGImageGetWidth(cg), Quartz.CGImageGetHeight(cg)


def save_part(cg, part, path):
    """Cut from the display's own picture, so its pixels and its colours stay exactly as they were."""
    write_png(Quartz.CGImageCreateWithImageInRect(cg, NSMakeRect(*part)), path)


def save_picture(picture, path):
    """A refs.Picture as a file that refs.open_image reads back the same. Its pixels are in the main display's colours, so the file has to say
    that (or they would be converted a second time), and the grey under see-through parts is taken out again."""
    import numpy as np
    h, w = picture.pixels.shape[:2]
    room = np.full((h, w, 4), 255, np.uint8)
    room[:, :, :3] = picture.pixels
    if picture.alpha is not None:
        clear = 255 - picture.alpha[:, :, None].astype(np.int32)
        room[:, :, :3] = np.clip(picture.pixels - (clear * GREY + 127) // 255, 0, picture.alpha[:, :, None])
        room[:, :, 3] = picture.alpha
    space = Quartz.CGDisplayCopyColorSpace(Quartz.CGMainDisplayID())
    kind = Quartz.kCGImageAlphaNoneSkipFirst if picture.alpha is None else Quartz.kCGImageAlphaPremultipliedFirst
    paper = Quartz.CGBitmapContextCreate(room, w, h, 8, w * 4, space, kind | Quartz.kCGBitmapByteOrder32Little)
    write_png(Quartz.CGBitmapContextCreateImage(paper), path)


def write_png(cg, path):
    out = Quartz.CGImageDestinationCreateWithURL(NSURL.fileURLWithPath_(str(path)), "public.png", 1, None)
    Quartz.CGImageDestinationAddImage(out, cg, None)
    if not Quartz.CGImageDestinationFinalize(out):
        raise OSError(f"can't write {path}")


def freeze(folder: Path, screens: list[dict], take=screencapture) -> list[dict]:
    """One {"cg", "size", "png", "frame", "dots"} for each display."""
    paths = [folder / f"display-{i + 1}.png" for i in range(len(screens))]

    def remove():
        for p in paths:
            p.unlink(missing_ok=True)

    def ended(*_):
        remove()
        os._exit(128 + signal.SIGTERM)
    before = signal.signal(signal.SIGTERM, ended)
    try:
        take([str(p) for p in paths])
        data = [p.read_bytes() for p in paths]
    finally:
        remove()
        signal.signal(signal.SIGTERM, before)
    pictures = [decode(d) for d in data]
    order = g.pair([size_of(cg) for cg in pictures], [(round(s["frame"][2] * s["dots"]), round(s["frame"][3] * s["dots"])) for s in screens])
    return [{"cg": pictures[i], "size": size_of(pictures[i]), "png": data[i], **s} for i, s in zip(order, screens)]


class KeyWindow(NSWindow):
    def canBecomeKeyWindow(self):  # a borderless window can't take keys without this
        return True


class Frozen:
    """picked(shot, box) or cancelled() is called once, with the windows gone. suggest(shot, pixel) gives a box, None, or a sentence."""

    def __init__(self, shots, picked, cancelled, suggest):
        self.shots, self.picked, self.cancelled, self.suggest = shots, picked, cancelled, suggest
        self.windows, self.views, self.over, self.touches = [], [], False, 0
        for shot in shots:
            view = PictureView.alloc().initWithFrame_screen_(NSMakeRect(0, 0, *shot["frame"][2:]), True)
            view.sharp, view.hint = shot["dots"], DRAW
            view.show(image_of(shot["cg"], shot["size"]), shot["size"])
            view.changed = lambda v=view: self.changed(v)
            view.clicked = lambda pixel, v=view, s=shot: self.click(v, s, pixel)
            view.accepted, view.cancelled = self.accept, self.cancel
            self.views.append(view)

    def show(self):
        app = NSApplication.sharedApplication()
        for shot, view in zip(self.shots, self.views):
            x, y, w, h = shot["frame"]
            window = KeyWindow.alloc().initWithContentRect_styleMask_backing_defer_(
                NSMakeRect(x, y, w, h), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
            window.setReleasedWhenClosed_(False)
            window.setLevel_(NSScreenSaverWindowLevel)  # above the menu bar and the Dock
            window.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary)
            window.setContentView_(view)
            window.orderFrontRegardless()
            self.windows.append(window)
        pointer = NSEvent.mouseLocation()
        i = g.display_at((pointer.x, pointer.y), [s["frame"] for s in self.shots])
        self.windows[i].makeKeyAndOrderFront_(None)
        self.windows[i].makeFirstResponder_(self.views[i])
        app.activateIgnoringOtherApps_(True)
        self.wait()

    def wait(self):
        self.touches += 1
        now = self.touches
        AppHelper.callLater(LEFT_ALONE, lambda: self.touches == now and self.cancel())

    def changed(self, view):
        """There is one selection: drawing on one display takes away the box on another."""
        if view.box:
            for other in self.views:
                if other is not view and other.box:
                    other.put(None)
        self.say(view, READY if view.box else DRAW)
        if self.windows:
            self.wait()

    def say(self, view, text):
        view.hint = text
        view.refresh()

    def click(self, view, shot, pixel):
        found = self.suggest(shot, pixel)
        if isinstance(found, tuple):
            view.put(found, suggested=True)
        else:
            self.say(view, f"{found}  ·  Esc to cancel" if found else NO_EDGES)

    def close(self):
        self.over = True
        for window in self.windows:
            window.orderOut_(None)
        for view in self.views:  # tens of megabytes each, and the views and their callbacks hold on to one another
            view.image = None
        self.windows, self.views, self.shots = [], [], []

    def accept(self):
        i = next((i for i, v in enumerate(self.views) if v.box), None)
        if i is None or self.over:
            return
        shot, box = self.shots[i], self.views[i].box
        self.close()
        self.picked(shot, box)

    def cancel(self):
        if self.over:
            return
        self.close()
        self.cancelled()

