"""The shortcut that opens the quick command from any app. macOS hands over only this one combination: no key is watched for it, and it needs
no permission."""

import ctypes
import json
from Foundation import NSUserDefaults

import objc

_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
COMMAND, SHIFT, OPTION, CONTROL = 0x100, 0x200, 0x800, 0x1000  # Carbon's own numbers
KEYS = {"opt+space": (49, OPTION, "Option Space"), "ctrl+opt+space": (49, CONTROL | OPTION, "Control Option Space"),
        "opt+shift+space": (49, OPTION | SHIFT, "Option Shift Space"), "ctrl+opt+j": (38, CONTROL | OPTION, "Control Option J")}
SIGNS = {"opt+space": "⌥ SPACE", "ctrl+opt+space": "⌃⌥ SPACE", "opt+shift+space": "⌥⇧ SPACE", "ctrl+opt+j": "⌃⌥ J"}
EXCLUSIVE = 1  # refused when another app already holds it


class _Type(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_uint32), ("event", ctypes.c_uint32)]


class _Id(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


_CALLED = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_carbon.GetApplicationEventTarget.restype = ctypes.c_void_p
_carbon.InstallEventHandler.argtypes = [ctypes.c_void_p, _CALLED, ctypes.c_ulong, ctypes.POINTER(_Type), ctypes.c_void_p, ctypes.c_void_p]
_carbon.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, _Id, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)]
_carbon.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
_carbon.GetEventParameter.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                                      ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
_pressed = {}
_id = 0


def _on_press(_next, _event, _data):
    ident = _Id()
    if _carbon.GetEventParameter(_event, 0x2d2d2d2d, int.from_bytes(b"hkid", "big"), None, ctypes.sizeof(ident), None, ctypes.byref(ident)):
        return -9874
    if ident.signature != int.from_bytes(b"JRVS", "big") or ident.id not in _pressed:
        return -9874
    _pressed[ident.id]()
    return 0


_handler = _CALLED(_on_press)  # kept: macOS holds on to its address
_installed = False


class Key:
    def __init__(self, about: str, ref, number):
        self.number = number
        self.about, self.ref = about, ref

    def release(self):
        _carbon.UnregisterEventHotKey(self.ref)
        _pressed.pop(self.number, None)


def register(about: str, run) -> Key | None:
    """None when macOS refuses it."""
    global _installed, _id
    if about not in KEYS:
        return None
    target = _carbon.GetApplicationEventTarget()
    if not _installed:
        if _carbon.InstallEventHandler(target, _handler, 1, ctypes.byref(_Type(int.from_bytes(b"keyb", "big"), 5)), None, None):
            return None
        _installed = True
    code, held, _ = KEYS[about]
    _id += 1
    ref = ctypes.c_void_p()
    if _carbon.RegisterEventHotKey(code, held, _Id(int.from_bytes(b"JRVS", "big"), _id), target, EXCLUSIVE, ctypes.byref(ref)) != 0:
        return None
    _pressed[_id] = run
    return Key(about, ref, _id)


def _of_macos() -> set[tuple[int, int]]:
    """What macOS's own shortcuts use, those switched on in System Settings."""
    out = ctypes.c_void_p()
    if _carbon.CopySymbolicHotKeys(ctypes.byref(out)) != 0 or not out:
        return set()
    return {(int(k["kHISymbolicHotKeyCode"]), int(k["kHISymbolicHotKeyModifiers"])) for k in objc.objc_object(c_void_p=out) if k.get("kHISymbolicHotKeyEnabled")}


def _launchers():
    """Event taps aren't listed by Carbon. Warn about uncertain defaults separately from registered bindings."""
    from AppKit import NSWorkspace
    out = {}
    for bundle, label in (("com.openai.chat", "ChatGPT"), ("com.openai.codex", "ChatGPT / Codex")):
        if NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle) is None:
            continue
        domain = NSUserDefaults.standardUserDefaults().persistentDomainForName_(bundle) or {}
        raw = domain.get("KeyboardShortcuts_toggleLauncher")
        try:
            shortcut = json.loads(raw) if isinstance(raw, str) else raw
            if shortcut is not None:
                out[int(shortcut["carbonKeyCode"]), int(shortcut["carbonModifiers"])] = f"Used by {label}"
            elif raw is None:
                out.setdefault(KEYS["opt+space"][:2], f"May be used by {label}")
        except (ValueError, KeyError, TypeError):
            out.setdefault(KEYS["opt+space"][:2], f"May be used by {label}")
    return out


def choices(used: str | None) -> list[tuple[str, str, str]]:
    macos, launchers = _of_macos(), _launchers()
    return [(about, words, "" if about == used else "Used by macOS" if (code, held) in macos else launchers.get((code, held), ""))
            for about, (code, held, words) in KEYS.items()]
