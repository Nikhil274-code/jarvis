import re
import time
from pathlib import Path

from jarvis.config import ROOT
from jarvis.permissions import screen_recording_granted
from jarvis.tools.registry import ToolResult, run_cmd, tool
from jarvis.ui import events

SCREEN_DIR = ROOT / "tmp" / "screens"
# Longest side in pixels sent to the model; bigger costs more memory and time with little gain.
MAX_SIDE = 1280
KEEP = 5


@tool("look_at_screen", "See what is on the screen.")
def look_at_screen() -> ToolResult:
    if not screen_recording_granted():
        return ToolResult("I can't see the screen: Screen Recording permission is off. Turn it on in "
                          "System Settings > Privacy & Security > Screen Recording for the app running Jarvis.")
    SCREEN_DIR.mkdir(parents=True, exist_ok=True)
    path = SCREEN_DIR / f"screen-{time.strftime('%Y%m%d-%H%M%S')}.png"
    with events.clear_way(hide=True):
        run_cmd(["screencapture", "-x", "-m", "-t", "png", str(path)])
    run_cmd(["sips", "-Z", str(MAX_SIDE), str(path)])
    for old in sorted(SCREEN_DIR.glob("screen-*.png"))[:-KEEP]:
        old.unlink()
    return ToolResult("Here is the current screen.", image_path=str(path))


TEXT_CHARS = 2500  # of the circled area's text handed to the model
FADE = 0.75  # how far outside-the-shape is washed towards white in what the model sees
PAD = 0.015  # of the screen, added around what was circled: a tight circle clips the edges of text


@tool("circle_screen", "Let the user draw around part of the screen, then see just that part. For "
                       "'what's this', 'look here', 'explain this', 'translate this' about something on screen.")
def circle_screen() -> ToolResult:
    import json
    import subprocess
    import sys

    from PIL import Image, ImageDraw
    if not screen_recording_granted():
        return ToolResult("I can't see the screen: Screen Recording permission is off.",
                          spoken="I can't see the screen while Screen Recording is off for me. You can turn it on "
                                 "in System Settings, Privacy and Security, Screen Recording.")
    SCREEN_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    full, crop = SCREEN_DIR / f"full-{stamp}.png", SCREEN_DIR / f"circled-{stamp}.png"
    # Frozen first, like circle to search: what you draw on is exactly what gets cropped.
    from jarvis.ui.select_area import TIMEOUT_SECONDS
    with events.clear_way(hide=True):
        run_cmd(["screencapture", "-x", "-m", "-t", "png", str(full)])
        proc = subprocess.run([sys.executable, "-m", "jarvis.ui.select_area", str(full)], cwd=ROOT,
                              capture_output=True, text=True, timeout=TIMEOUT_SECONDS + 15)
    if proc.returncode == 1:
        return ToolResult("The user cancelled.", spoken="Okay, never mind.")
    if proc.returncode == 2:
        return ToolResult("Nothing was circled.", spoken="I didn't see you circle anything, so I closed it.")
    if proc.returncode != 0:
        raise RuntimeError(f"the drawing overlay failed: {proc.stderr.strip()[-300:]}")
    box = json.loads(proc.stdout)
    with Image.open(full) as image:
        w, h = image.size
        left, top = max(0.0, box["x"] - PAD), max(0.0, box["y"] - PAD)
        right, bottom = min(1.0, box["x"] + box["w"] + PAD), min(1.0, box["y"] + box["h"] + PAD)
        x0, y0 = round(left * w), round(top * h)
        part = image.crop((x0, y0, round(right * w), round(bottom * h))).convert("RGB")
        if box.get("points"):
            # Outside the shape you drew is faded, not cut: the model still sees the context, but
            # what you drew around stands out. The outline is widened a little so its edge isn't clipped.
            outline = [(px * w - x0, py * h - y0) for px, py in box["points"]]
            mask = Image.new("L", part.size, 0)
            draw = ImageDraw.Draw(mask)
            draw.polygon(outline, fill=255)
            draw.line(outline + outline[:1], fill=255, width=max(4, round(PAD * w)), joint="curve")
            white = Image.new("RGB", part.size, (255, 255, 255))
            only_inside = Image.composite(part, white, mask)  # read for text: nothing from outside
            part = Image.composite(part, Image.blend(part, white, FADE), mask)
        else:
            only_inside = part
        only_inside.save(crop.with_suffix(".text.png"))
        part.thumbnail((MAX_SIDE, MAX_SIDE))
        part.save(crop)
    full.unlink()
    for pattern in ("circled-*.png", "screen-*.png"):
        for old in sorted(SCREEN_DIR.glob(pattern))[:-KEEP]:
            old.unlink()
    try:
        text = recognize_text(crop.with_suffix(".text.png"))
    except Exception as e:  # the picture alone still answers most questions
        print(f"[screen] text recognition failed: {e}")
        text = ""
    finally:
        crop.with_suffix(".text.png").unlink(missing_ok=True)
    _last.update(text=text, path=str(crop))
    print(f"[screen] circled {part.size[0]}x{part.size[1]} px, {len(text)} characters of text")
    # The exact text matters for follow-ups: "copy that", "save this number", "add this to my calendar".
    found = (f"Exact text in it, read by text recognition:\n{text[:TEXT_CHARS]}" if text
             else "Text recognition found no text in it.")
    return ToolResult(f"Here is the part of the screen the user drew around. {found}\n"
                      "If they asked to search for it, buy it or find a price, call browser_search with what it is.",
                      image_path=str(crop),
                      image_caption="This is the part of my screen I just drew around; the faded area is only context.")


_last = {"text": "", "path": ""}  # the latest circled area: "copy that" acts on it


def recognize_text(path) -> str:
    """The text in an image, top to bottom, with macOS's own on-device text recognition (Vision)."""
    import Vision
    from Foundation import NSURL
    handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(path)), None)
    request = Vision.VNRecognizeTextRequest.alloc().init()
    request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
    request.setUsesLanguageCorrection_(True)
    ok, error = handler.performRequests_error_([request], None)
    if not ok:
        raise RuntimeError(f"Vision: {error}")
    # Vision's boxes have their origin at the bottom left: higher y is further up the page.
    found = sorted(request.results() or [], key=lambda o: (-round(o.boundingBox().origin.y, 2),
                                                           o.boundingBox().origin.x))
    return "\n".join(str(o.topCandidates_(1)[0].string()) for o in found)


def _ocr() -> list[tuple[str, float, float, float, float]]:
    """Every line of text on the main display: (text, x, y, width, height), 0-1 of the screen, origin top left.
    The screenshot is deleted at once."""
    import tempfile
    import Vision
    from Foundation import NSURL
    with tempfile.TemporaryDirectory() as folder:
        shot = Path(folder) / "screen.png"
        with events.clear_way(hide=True):
            run_cmd(["screencapture", "-x", "-m", str(shot)])
        handler = Vision.VNImageRequestHandler.alloc().initWithURL_options_(NSURL.fileURLWithPath_(str(shot)), None)
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"Vision: {error}")
        out = []
        for o in request.results() or []:
            box = o.boundingBox()  # origin bottom left
            out.append((str(o.topCandidates_(1)[0].string()), box.origin.x, 1 - box.origin.y - box.size.height,
                        box.size.width, box.size.height))
        return out


def find_text_on_screen(pattern: str) -> tuple[float, float] | None:
    """The middle of the first text on the main display matching pattern, in screen points; None if absent.
    For dialogs macOS doesn't expose to Accessibility (WhatsApp's "Delete for everyone"). Nothing read is logged."""
    from AppKit import NSScreen
    rx = re.compile(pattern, re.I)
    frame = NSScreen.mainScreen().frame()
    for text, x, y, w, h in _ocr():
        if rx.search(text):
            return (x + w / 2) * frame.size.width, (y + h / 2) * frame.size.height
    return None


def screen_text(max_chars: int = 1500) -> str:
    """What the whole screen says, top to bottom. Kept out of the log."""
    lines = sorted(_ocr(), key=lambda t: (round(t[2], 2), t[1]))
    return "\n".join(t[0] for t in lines if t[0].strip())[:max_chars]


def _plain(name: str) -> str:
    """WhatsApp calls itself "\u200eWhatsApp": an invisible direction mark that stopped "WhatsApp" matching."""
    return name.strip("\u200e\u200f\u202a\u202b\u202c\ufeff ")


def running_app_named(text: str) -> str | None:
    """A running app the request names ("this WhatsApp message" -> WhatsApp); None if none is named."""
    from AppKit import NSWorkspace
    for app in NSWorkspace.sharedWorkspace().runningApplications():
        name = _plain(str(app.localizedName() or ""))
        if app.activationPolicy() == 0 and len(name) > 2 and name.lower() not in ("jarvis", "python", "finder") \
                and re.search(rf"\b{re.escape(name)}\b", text, re.I):
            return name
    return None


def app_window(app: str) -> tuple[float, float, float, float] | None:
    """(x, y, width, height) in screen points of app's biggest window on screen now; None if none is showing."""
    import Quartz
    wins = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID)
    boxes = [w["kCGWindowBounds"] for w in wins or [] if w.get("kCGWindowLayer") == 0
             and _plain(str(w.get("kCGWindowOwnerName", ""))).lower() == _plain(app).lower()]
    if not boxes:
        return None
    b = max(boxes, key=lambda b: b["Width"] * b["Height"])
    return b["X"], b["Y"], b["Width"], b["Height"]


def window_text(app: str, max_chars: int = 1500) -> str:
    """The words in one app's window, top to bottom ("what does this message mean" is about the WhatsApp
    window, not this whole screen with other windows' text beside it). "" when its window isn't showing."""
    from AppKit import NSScreen
    box = app_window(app)
    if box is None:
        return ""
    x0, y0, w0, h0 = box
    frame = NSScreen.mainScreen().frame()
    inside = []
    for text, x, y, w, h in _ocr():
        cx, cy = (x + w / 2) * frame.size.width, (y + h / 2) * frame.size.height
        if x0 <= cx <= x0 + w0 and y0 <= cy <= y0 + h0 and text.strip():
            inside.append((round(y, 2), x, text))
    return "\n".join(t for _, _, t in sorted(inside))[-max_chars:]  # the bottom of a chat is the newest


def click_point(x: float, y: float, right: bool = False):
    """A left (or right) click at a point on the main display (needs Accessibility, like any keystroke)."""
    import Quartz
    kinds = ((Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp) if right
             else (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp))
    button = Quartz.kCGMouseButtonRight if right else Quartz.kCGMouseButtonLeft
    # Move there first and let the app see the pointer arrive: WhatsApp's list ignored a click with no
    # pointer movement before it (2026-12-11), as a real hand never does that.
    Quartz.CGEventPost(Quartz.kCGHIDEventTap,
                       Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), button))
    time.sleep(0.15)
    for kind in kinds:
        event = Quartz.CGEventCreateMouseEvent(None, kind, (x, y), button)
        Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, 1)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.05)


def _confirm_copy(a: dict) -> str:
    if not _last["text"]:
        raise LookupError("There's no text from a circled area to copy. Say what's this, and circle it first.")
    first = _last["text"].splitlines()[0]
    more = f", {len(_last['text'].splitlines())} lines" if "\n" in _last["text"] else ""
    return f"Copy the circled text{more}, starting {first[:50]}?"


@tool("copy_selection", "Copy the text of the area the user last circled to the clipboard.",
      action=True, confirm=_confirm_copy, direct=True)
def copy_selection() -> str:
    run_cmd(["pbcopy"], input_text=_last["text"])
    return "Copied it."


@tool("fix_code", "Fix a bug: the user circles the error on screen, Jarvis reads the code file open in the "
                  "editor and asks before changing it. For 'fix this', 'fix this error'.")
def fix_code() -> str:
    raise RuntimeError("fix_code must go through the agent")  # jarvis/agent.py: _fix_code
