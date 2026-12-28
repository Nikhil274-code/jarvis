"""Check the macOS privacy permissions Jarvis needs, via the system frameworks (no extra packages)."""

import ctypes
import ctypes.util

_cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
_cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
_cg.CGRequestScreenCaptureAccess.restype = ctypes.c_bool
_ax = ctypes.CDLL(ctypes.util.find_library("ApplicationServices"))
_ax.AXIsProcessTrusted.restype = ctypes.c_bool


def screen_recording_granted() -> bool:
    return bool(_cg.CGPreflightScreenCaptureAccess())


def request_screen_recording():
    """Shows the system prompt (only the first time) pointing the user to System Settings."""
    _cg.CGRequestScreenCaptureAccess()


def accessibility_granted() -> bool:
    """Needed for typing text, pressing keys and brightness keys (System Events)."""
    return bool(_ax.AXIsProcessTrusted())


def request_app_permissions():
    """As Jarvis.app, ask for Calendar and Contacts at startup, so the first launch brings up every
    prompt at once instead of one in the middle of a request. Runs in the background: each prompt
    waits for the user."""
    import threading

    from jarvis import apple_data
    if not apple_data.in_app():
        return

    def ask():
        for name, request in (("Calendar", apple_data.calendar_access), ("Contacts", apple_data.contacts_access),
                              ("Reminders", apple_data.reminders_access)):
            print(f"[permissions] {name}: {'allowed' if request() else 'not allowed'}")

    threading.Thread(target=ask, name="permission-prompts", daemon=True).start()


def missing_permissions() -> list[str]:
    missing = []
    if not screen_recording_granted():
        missing.append("Screen Recording")
    if not accessibility_granted():
        missing.append("Accessibility")
    return missing
