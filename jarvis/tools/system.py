import ctypes
import re

from jarvis.tools.registry import osascript, run_cmd, tool


@tool("memory_use", "How much memory (RAM) is in use, how much is cached, and which apps use the most. For 'check the "
                    "RAM usage', 'what's eating my memory', 'how much cached memory'.", direct=True)
def memory_use() -> str:
    total = int(run_cmd(["sysctl", "-n", "hw.memsize"]))
    stats = run_cmd(["vm_stat"])
    page = int(re.search(r"page size of (\d+)", stats)[1])

    def pages(name):
        return int(re.search(rf"{name}:\s+(\d+)", stats)[1]) * page
    # As Activity Monitor counts them: cached files are handed back as soon as an app needs the room.
    cached = pages("File-backed pages") + pages("Pages purgeable")
    used = total - cached - pages("Pages free") - pages("Pages speculative")
    apps: dict[str, int] = {}
    for line in run_cmd(["ps", "-axo", "rss=,comm="]).splitlines():
        rss, _, path = line.strip().partition(" ")
        if m := re.search(r"/([^/]+)\.app/", path):  # the outermost app: Chrome's helpers count as Chrome
            apps[m[1]] = apps.get(m[1], 0) + int(rss) * 1024
    top = sorted(apps.items(), key=lambda a: -a[1])[:3]
    gb = 1024 ** 3
    return (f"{used / gb:.1f} of {total / gb:.0f} gigabytes are in use, and {cached / gb:.1f} are cached. The biggest are "
            + ", ".join(f"{name} at {size / gb:.1f}" for name, size in top) + ".")


@tool("lock_screen", "Lock the Mac's screen: 'lock my Mac'.", action=True, confirm=lambda a: "Lock the Mac?")
def lock_screen() -> str:
    ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login").SACLockScreenImmediate()
    return "Locked."


@tool("get_battery", "Battery level and charging state.", direct=True)
def get_battery() -> str:
    out = run_cmd(["pmset", "-g", "batt"])
    m = re.search(r"(\d+)%;\s*([^;]+);", out)
    if not m:
        raise RuntimeError(f"Could not read battery status from: {out!r}")
    state = {"AC attached": "plugged in", "charged": "fully charged"}.get(m.group(2).strip(), m.group(2).strip())
    return f"Your battery is at {m.group(1)}% and {state}."


@tool("get_clipboard", "Read the clipboard text.")
def get_clipboard() -> str:
    text = run_cmd(["pbpaste"])
    return text[:4000] if text else "(clipboard is empty)"


@tool("set_clipboard", "Copy text to the clipboard.",
      {"text": {"type": "string"}}, ["text"],
      action=True, confirm=lambda a: f"Copy this to the clipboard: {a['text'][:80]}?", direct=True)
def set_clipboard(text: str) -> str:
    run_cmd(["pbcopy"], input_text=text)
    return "Copied to clipboard."


@tool("set_volume", "Set the volume. 0 silences or mutes the Mac.",
      {"level": {"type": "integer", "description": "0-100"}}, ["level"],
      action=True, confirm=lambda a: f"Set the volume to {a['level']} percent?", direct=True)
def set_volume(level: int) -> str:
    level = max(0, min(100, int(level)))
    osascript("on run argv\nset volume output volume (item 1 of argv as integer)\nend run", str(level))
    return f"Volume set to {level}%."


# DisplayServices (private but stable since 10.12) sets brightness directly, so no Accessibility is needed.
_ds = ctypes.CDLL("/System/Library/PrivateFrameworks/DisplayServices.framework/DisplayServices")
_ds.DisplayServicesSetBrightness.argtypes = [ctypes.c_uint32, ctypes.c_float]
_cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
_cg.CGMainDisplayID.restype = ctypes.c_uint32


def _brightness() -> float:
    value = ctypes.c_float()
    if _ds.DisplayServicesGetBrightness(_cg.CGMainDisplayID(), ctypes.byref(value)) != 0:
        raise RuntimeError("Could not read the screen brightness (external display?)")
    return value.value


STEP = 20  # percent per "brighter" / "dimmer"


def _clamp(level: int) -> int:
    return max(5, min(100, int(level)))  # 0 turns the panel black, which looks like a crash


def _set(level: int) -> str:
    if _ds.DisplayServicesSetBrightness(_cg.CGMainDisplayID(), level / 100) != 0:
        raise RuntimeError("Could not set the screen brightness")
    return f"Brightness set to {level}%."


# Three plain tools rather than one with a direction: with one, the model kept asking
# "what level?" for "make it brighter".
@tool("brighten_screen", "Make the screen brighter; no level needed.", action=True, direct=True,
      confirm=lambda a: f"Turn the brightness up to {_clamp(round(_brightness() * 100) + STEP)} percent?")
def brighten_screen() -> str:
    return _set(_clamp(round(_brightness() * 100) + STEP))


@tool("dim_screen", "Make the screen dimmer; no level needed.", action=True, direct=True,
      confirm=lambda a: f"Turn the brightness down to {_clamp(round(_brightness() * 100) - STEP)} percent?")
def dim_screen() -> str:
    return _set(_clamp(round(_brightness() * 100) - STEP))


@tool("set_brightness", "Set screen brightness to a percent.", {"level": {"type": "integer"}}, ["level"],
      action=True, direct=True, confirm=lambda a: f"Set the brightness to {_clamp(a['level'])} percent?")
def set_brightness(level: int) -> str:
    return _set(_clamp(level))


@tool("get_brightness", "Current screen brightness.", direct=True)
def get_brightness() -> str:
    return f"The brightness is at {round(_brightness() * 100)}%."


@tool("toggle_dark_mode", "Toggle dark mode.",
      action=True, confirm=lambda a: "Toggle dark mode?", direct=True)
def toggle_dark_mode() -> str:
    osascript('tell application "System Events" to tell appearance preferences to set dark mode to not dark mode')
    return "Dark mode toggled."


@tool("sleep_display", "Turn the screen off (dark; the sound stays).",
      action=True, confirm=lambda a: "Put the display to sleep?", direct=True)
def sleep_display() -> str:
    run_cmd(["pmset", "displaysleepnow"])
    return "Display is going to sleep."
