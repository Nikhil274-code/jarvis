"""The pixels of one window, only while something is watched for in it: ScreenCaptureKit's stream, which sends a picture when the window has changed
and otherwise only says that it hasn't. Nothing is kept but the newest picture, in memory; an unread one is overwritten, never queued.

Measured 25 December, a window of 1200 x 800 points, 20 a second: 2 ms of processor time a second while nothing moves, about 30 while everything
does. While the screen is locked it sends nothing. There is no second way: still pictures (CGWindowListCreateImage) 20 a second, partly behind a
locked screen, went along with 114 GB of kernel memory that day; what exactly held it isn't known.
"""

import threading
import time

FPS = 1              # pictures a second: what the user asked for (25 December), after twenty a second in tests filled the memory
SHARP = 2            # dots to a point of the picture a likeness is judged by, as on the Mac's own screen
START = 3.0          # seconds the stream may take to begin


class Frame:
    __slots__ = ("pixels", "t", "n", "sharp", "stood")

    def __init__(self, pixels, t, n, sharp=None, stood=0.0):
        self.pixels, self.t, self.n = pixels, t, n   # rows of blue, green, red, one dot to a point; when it came; its number
        self.sharp = sharp                           # the same with SHARP dots to a point; None on a screen that has only one
        self.stood = stood                           # until when the window is known to have looked like the picture before this one


class Unseen(Exception):
    """That window can't be looked at."""


def _kit():
    """ScreenCaptureKit without a package of its own: only the few calls used here are described to pyobjc."""
    global _KIT
    if _KIT is not None:
        return _KIT
    import warnings

    import CoreMedia
    import objc
    import Quartz as Q
    from Foundation import NSObject
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        objc.loadBundle("ScreenCaptureKit", {}, bundle_path="/System/Library/Frameworks/ScreenCaptureKit.framework", scan_classes=False)
    one = lambda *kinds: {"callable": {"retval": {"type": b"v"}, "arguments": {0: {"type": b"^v"}, **{i: {"type": k} for i, k in enumerate(kinds, 1)}}}}
    tell = objc.registerMetaDataForSelector
    tell(b"SCShareableContent", b"getCurrentProcessShareableContentWithCompletionHandler:", {"arguments": {2: one(b"@", b"@")}})
    tell(b"SCShareableContent", b"getShareableContentExcludingDesktopWindows:onScreenWindowsOnly:completionHandler:", {"arguments": {4: one(b"@", b"@")}})
    for name in (b"startCaptureWithCompletionHandler:", b"stopCaptureWithCompletionHandler:"):
        tell(b"SCStream", name, {"arguments": {2: one(b"@")}})
    tell(b"SCStream", b"updateConfiguration:completionHandler:", {"arguments": {3: one(b"@")}})
    tell(b"SCStreamConfiguration", b"setMinimumFrameInterval:", {"arguments": {2: {"type": b"{CMTime=qiIq}"}}})

    class JarvisFrames(NSObject):
        def stream_didOutputSampleBuffer_ofType_(self, _stream, buffer, _kind):
            with objc.autorelease_pool():
                try:
                    image = CoreMedia.CMSampleBufferGetImageBuffer(buffer)
                    self.take(image, _dots(CoreMedia.CMSampleBufferGetSampleAttachmentsArray(buffer, False)) if image is not None else 0)
                except Exception as e:
                    self.lost(f"{type(e).__name__}: {e}")
        stream_didOutputSampleBuffer_ofType_ = objc.selector(stream_didOutputSampleBuffer_ofType_, signature=b"v@:@^{opaqueCMSampleBuffer=}q")

        def stream_didStopWithError_(self, _stream, error):
            self.lost(str(error.localizedDescription()) if error is not None else "it ended")
        stream_didStopWithError_ = objc.selector(stream_didStopWithError_, signature=b"v@:@@")
    _KIT = (CoreMedia, objc, Q, JarvisFrames)
    return _KIT


_KIT = None


def _dots(notes) -> int:
    """How many dots to a point the screen has that the window is on. A window isn't enlarged for a picture with more: it lies in the upper left corner, the rest is black."""
    return round(notes[0]["SCStreamUpdateFrameDisplayResolution"])


def halved(sharp):
    """The usual picture, one dot to a point, of a sharp one."""
    import cv2
    return cv2.resize(sharp, (sharp.shape[1] // SHARP, sharp.shape[0] // SHARP), interpolation=cv2.INTER_AREA)


class Slot:
    """The newest picture and nothing else."""

    def __init__(self, wake):
        self.wake, self.lock = wake, threading.Lock()
        self.wanted = False      # a picture was asked for
        self.frame, self.n, self.alive, self.over = None, 0, 0.0, ""   # alive: when the window was last known to look like the frame

    def put(self, pixels, t, sharp=None):
        with self.lock:
            self.n += 1
            self.frame, self.alive = Frame(pixels, t, self.n, sharp, self.alive), t
        self.wake()

    def same(self, t):
        """The window hasn't changed. News only to one who asked."""
        self.alive = t
        if self.wanted:
            self.wanted = False
            self.wake()

    def newest(self) -> Frame | None:
        with self.lock:
            return self.frame


class Stream(Slot):
    def __init__(self, number: int, size, wake, fps=FPS, own=False):
        """own: the window is this process's own (the practice app), for which the system asks no permission."""
        super().__init__(wake)
        cm, objc, _, Taker = _kit()
        look = objc.lookUpClass
        got, came = [], threading.Event()

        def done(content, error):  # what the system calls may give nothing back and raise nothing: either ends the whole process
            got.append((content, error))
            came.set()
        if own:
            look("SCShareableContent").getCurrentProcessShareableContentWithCompletionHandler_(done)
        else:
            look("SCShareableContent").getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(True, True, done)
        if not came.wait(START) or got[0][0] is None:
            raise Unseen(str(got[0][1]) if got else "the system didn't answer")
        window = next((w for w in got[0][0].windows() if w.windowID() == number), None)
        if window is None:
            raise Unseen("the window isn't there")
        self.cm, self.fps, self.odd = cm, fps, 0
        self.config = look("SCStreamConfiguration").alloc().init()
        self.config.setShowsCursor_(False)
        self.config.setQueueDepth_(3)
        self.config.setPixelFormat_(int.from_bytes(b"BGRA", "big"))
        self._size(size)
        self.taker = Taker.alloc().init()
        self.taker.take, self.taker.lost = self._take, self._lost
        self.stream = look("SCStream").alloc().initWithFilter_configuration_delegate_(look("SCContentFilter").alloc().initWithDesktopIndependentWindow_(window), self.config, self.taker)
        self.stream.addStreamOutput_type_sampleHandlerQueue_error_(self.taker, 0, None, None)
        begun, wrong = threading.Event(), []

        def on(error):
            wrong.append(error)
            begun.set()
        self.stream.startCaptureWithCompletionHandler_(on)
        if not begun.wait(START) or wrong[0] is not None:
            raise Unseen(str(wrong[0]) if wrong else "the picture didn't start")

    def _size(self, size):
        self.size = size   # in points
        self.config.setWidth_(int(size[0]) * SHARP)
        self.config.setHeight_(int(size[1]) * SHARP)
        self.config.setMinimumFrameInterval_(self.cm.CMTimeMake(1000 + self.odd, 1000 * self.fps))

    def resize(self, size):
        self._size(size)
        self.stream.updateConfiguration_completionHandler_(self.config, lambda _e: None)

    def soon(self):
        """One picture now, besides the regular ones: the system sends one whenever the settings change, so the interval changes by a thousandth."""
        self.odd ^= 1
        self.wanted = True
        self._size(self.size)
        self.stream.updateConfiguration_completionHandler_(self.config, lambda _e: None)

    def _lost(self, why):
        self.over = why
        self.wake()

    def _take(self, image, dots):
        if self.over:
            return
        now = time.monotonic()
        if image is None:  # it hasn't changed
            self.same(now)
            return
        import numpy as np
        Q = _KIT[2]
        Q.CVPixelBufferLockBaseAddress(image, 1)
        try:
            w, h, row = Q.CVPixelBufferGetWidth(image), Q.CVPixelBufferGetHeight(image), Q.CVPixelBufferGetBytesPerRow(image)
            pixels = np.frombuffer(Q.CVPixelBufferGetBaseAddress(image).as_buffer(h * row), dtype=np.uint8).reshape(h, row)[:, :w * 4].reshape(h, w, 4)[:, :, :3].copy()
        finally:
            Q.CVPixelBufferUnlockBaseAddress(image, 1)
        if dots == SHARP:
            self.put(halved(pixels), now, pixels)
        else:
            self.put(pixels[:h // SHARP, :w // SHARP].copy(), now)

    def close(self):
        if not self.over:
            self.over = "closed"
        stream, self.stream = self.stream, None
        if stream is not None:
            stopped = threading.Event()
            stream.stopCaptureWithCompletionHandler_(lambda _e: stopped.set())
            stopped.wait(1)
        self.frame = None


def of(mac, window: dict, wake, fps=FPS) -> Slot:
    """The pictures of that window."""
    if (own := getattr(mac, "frames", None)) is not None:   # the practice app's
        return own(window, wake)
    if not mac.Q.CGPreflightScreenCaptureAccess():
        raise Unseen("Screen Recording is off for me")
    return Stream(window["id"], window["box"][2:], wake, fps)
