"""The orb's process hears from macOS what goes on (it has the event loop that takes) and passes it on to Jarvis as {"mac": event} lines
(jarvis/power.py). Nothing here runs by itself: every line of it is a call from macOS.

What is typed never leaves the key handler: only that something was, at most once every LOOK_EVERY seconds.
"""

import ctypes
import time

import objc
from AppKit import NSEvent, NSEventMaskLeftMouseUp, NSEventMaskRightMouseUp, NSWorkspace
from Foundation import NSDistributedNotificationCenter, NSObject
from PyObjCTools import AppHelper

from jarvis import power

LOOK_AFTER = 1.0   # a copy lands and a window comes up a moment after the key or the click
LOOK_EVERY = 2.0   # however much is typed: as often as Jarvis used to look by itself

WORKSPACE = {"NSWorkspaceWillSleepNotification": "sleeping", "NSWorkspaceDidWakeNotification": "woke",
             "NSWorkspaceScreensDidSleepNotification": "display_off", "NSWorkspaceScreensDidWakeNotification": "display_on",
             "NSWorkspaceDidActivateApplicationNotification": "app"}
SESSION = {"com.apple.screenIsLocked": "locked", "com.apple.screenIsUnlocked": "unlocked"}
AT_ONCE = 4  # NSNotificationSuspensionBehaviorDeliverImmediately: otherwise held back while the orb isn't the active app, which is always
NETWORK = b"State:/Network/Global/IPv4", b"State:/Network/Global/IPv6"

_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
_cf.CFRunLoopGetMain.restype = ctypes.c_void_p
_cf.CFRunLoopAddSource.argtypes = [ctypes.c_void_p] * 3
_cf.CFStringCreateWithCString.restype = _cf.CFArrayCreate.restype = ctypes.c_void_p
_cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
_cf.CFArrayCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p]
_cf.CFRelease.argtypes = [ctypes.c_void_p]
_MODES = ctypes.c_void_p.in_dll(_cf, "kCFRunLoopCommonModes")
_CALLED = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
_STORE_CALLED = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


def _text(text: bytes) -> int:
    return _cf.CFStringCreateWithCString(None, text, 0x08000100)  # UTF-8


def _add_source(source: int | None, what: str):
    if not source:
        raise OSError(f"macOS gave no source for {what}")
    _cf.CFRunLoopAddSource(_cf.CFRunLoopGetMain(), source, _MODES)


class MacWatch(NSObject):
    def initWithSend_(self, send):
        """send(message): one line to Jarvis."""
        self = objc.super(MacWatch, self).init()
        self.send = send
        self.waiting, self.sent_at, self.pid = False, -1e9, 0
        self.level, self.net = power.battery(), None
        return self

    @objc.python_method
    def start(self, keys: bool):
        """keys: touched() will be called for every key; the orb has its own key handler already."""
        centre = NSWorkspace.sharedWorkspace().notificationCenter()
        for name in WORKSPACE:
            centre.addObserver_selector_name_object_(self, "workspace:", name, None)
        session = NSDistributedNotificationCenter.defaultCenter()
        for name in SESSION:
            session.addObserver_selector_name_object_suspensionBehavior_(self, "session:", name, None, AT_ONCE)
        self.clicks = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(NSEventMaskLeftMouseUp | NSEventMaskRightMouseUp,
                                                                            lambda event: self.touched())
        self._watch_battery()
        self._watch_network()
        self.send({"mac": "ready", "keys": keys})
        self._network_changed()  # Jarvis starts out knowing whether there is one

    def workspace_(self, note):
        event = WORKSPACE[str(note.name())]
        if event == "app":
            app = (note.userInfo() or {}).get("NSWorkspaceApplicationKey")
            self.touched(int(app.processIdentifier()) if app else 0)
        else:
            self.send({"mac": event})

    def session_(self, note):
        self.send({"mac": SESSION[str(note.name())]})

    @objc.python_method
    def touched(self, pid: int = 0):
        """A key, a click, or an app that came forward (pid). Several in a row make one look, after the last wait has run out."""
        self.pid = pid or self.pid
        if not self.waiting:
            self.waiting = True
            AppHelper.callLater(max(LOOK_AFTER, self.sent_at + LOOK_EVERY - time.monotonic()), self._look)

    @objc.python_method
    def _look(self):
        pid, self.pid, self.waiting, self.sent_at = self.pid, 0, False, time.monotonic()
        self.send({"mac": "look", "pid": pid})

    @objc.python_method
    def _watch_battery(self):
        io = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
        io.IOPSNotificationCreateRunLoopSource.restype = ctypes.c_void_p
        io.IOPSNotificationCreateRunLoopSource.argtypes = [_CALLED, ctypes.c_void_p]
        self.on_battery = _CALLED(lambda context: self._battery_changed())  # kept: macOS holds on to its address
        _add_source(io.IOPSNotificationCreateRunLoopSource(self.on_battery, None), "the battery")

    @objc.python_method
    def _battery_changed(self):
        level = power.battery()  # macOS also calls when only its guess of the time left has changed
        if level != self.level:
            self.level = level
            self.send({"mac": "battery"})

    @objc.python_method
    def _watch_network(self):
        sc = self.sc = ctypes.CDLL("/System/Library/Frameworks/SystemConfiguration.framework/SystemConfiguration")
        sc.SCDynamicStoreCreate.restype = sc.SCDynamicStoreCreateRunLoopSource.restype = sc.SCDynamicStoreCopyValue.restype = ctypes.c_void_p
        sc.SCDynamicStoreCreate.argtypes = [ctypes.c_void_p, ctypes.c_void_p, _STORE_CALLED, ctypes.c_void_p]
        sc.SCDynamicStoreSetNotificationKeys.argtypes = [ctypes.c_void_p] * 3
        sc.SCDynamicStoreCreateRunLoopSource.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_long]
        sc.SCDynamicStoreCopyValue.argtypes = [ctypes.c_void_p] * 2
        self.on_network = _STORE_CALLED(lambda store, keys, context: self._network_changed())
        self.keys = [_text(key) for key in NETWORK]
        listed = _cf.CFArrayCreate(None, (ctypes.c_void_p * len(self.keys))(*self.keys), len(self.keys), ctypes.addressof(ctypes.c_void_p.in_dll(_cf, "kCFTypeArrayCallBacks")))
        self.store = sc.SCDynamicStoreCreate(None, _text(b"Jarvis"), self.on_network, None)
        if not self.store or not sc.SCDynamicStoreSetNotificationKeys(self.store, listed, None):
            raise OSError("macOS wouldn't say when the network changes")
        _add_source(sc.SCDynamicStoreCreateRunLoopSource(None, self.store, 0), "the network")

    @objc.python_method
    def _network(self) -> tuple:
        """How the Mac reaches the internet now: (interface, router) for each kind of address it has; () when it doesn't."""
        found = []
        for key in self.keys:
            if value := self.sc.SCDynamicStoreCopyValue(self.store, key):
                about = objc.objc_object(c_void_p=value)
                found.append((str(about.get("PrimaryInterface")), str(about.get("Router"))))
                _cf.CFRelease(value)
        return tuple(found)

    @objc.python_method
    def _network_changed(self):
        net = self._network()
        if net != self.net:
            self.net = net
            self.send({"mac": "network", "up": bool(net)})
