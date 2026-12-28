"""Meeting heads-up: Jarvis says, unasked, "Design review starts in 10 minutes, at 3 PM" before each timed
Calendar event, and "join the meeting" opens its link (Zoom, Meet, Teams...) from the event's URL, location
or notes.

Checked once a minute through EventKit, which only works inside Jarvis.app: a local lookup, no network,
so it costs next to nothing. All-day events are skipped.
"""

import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

from jarvis import apple_data, power, settings
from jarvis.tools.registry import tool

HEADS_UP_MINUTES = 10
CHECK_EVERY_SECONDS = 60
SOUND = "/System/Library/Sounds/Glass.aiff"
LINK_RE = re.compile(r"https?://[^\s<>\"']*(?:zoom\.us|meet\.google\.com|teams\.microsoft\.com|teams\.live\.com|"
                     r"webex\.com|whereby\.com|gotomeeting\.com|meet\.jit\.si|chime\.aws)[^\s<>\"']*", re.I)
ANY_LINK_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_announced: set[tuple[str, datetime]] = set()


def meeting_link(event: dict) -> str:
    """The video-call link in the event: a known meeting site anywhere first, then the event's own URL."""
    for field in ("url", "location", "notes"):
        if m := LINK_RE.search(event.get(field) or ""):
            return m[0].rstrip(".,)")
    if m := ANY_LINK_RE.search(event.get("url") or ""):
        return m[0]
    return ""


def _clock(dt: datetime) -> str:
    return dt.strftime("%-I:%M %p").replace(":00 ", " ")


def heads_up(event: dict, now: datetime) -> str:
    minutes = max(1, round((event["start"] - now).total_seconds() / 60))
    title = event["title"].strip() or "Your meeting"
    text = (f"Heads up: {title} starts in {minutes} minute{'s' * (minutes != 1)}, "
            f"at {_clock(event['start'])}.")
    if meeting_link(event):
        text += " Say join the meeting and I'll open the link."
    return text


def due(events: list[dict], now: datetime) -> list[dict]:
    """Events to announce now: starting within HEADS_UP_MINUTES and not announced yet."""
    out = []
    for e in events:
        key = (e["id"] or e["title"], e["start"])
        if key not in _announced and now < e["start"] <= now + timedelta(minutes=HEADS_UP_MINUTES):
            _announced.add(key)
            out.append(e)
    return out


def start_watch(speaker):
    """Background thread, voice mode only (Jarvis.app): the heads-up before each meeting."""
    if not apple_data.in_app():
        return

    def loop():
        while True:
            power.pause(CHECK_EVERY_SECONDS)
            if not settings.on("heads_up"):  # read each time: turning it off by voice works at once
                continue
            now = datetime.now()
            try:
                events = apple_data.events_between(now, now + timedelta(minutes=HEADS_UP_MINUTES + 1))
            except PermissionError:
                continue  # Calendar access is off; get_events already tells the user how to fix it
            except Exception as e:
                print(f"[meetings] couldn't read the calendar: {e}")
                continue
            for event in due(events, now):
                text = heads_up(event, now)
                print(f"[meetings] {text}")
                subprocess.run(["afplay", SOUND], check=False)
                speaker.say(text)

    threading.Thread(target=loop, name="meetings", daemon=True).start()


def _nearest_with_link(now: datetime) -> dict | None:
    """The meeting to join: the one with a link whose start is closest to now (started up to an hour
    ago, or starting in the next 30 minutes)."""
    events = apple_data.events_between(now - timedelta(hours=1), now + timedelta(minutes=30))
    linked = [e for e in events if meeting_link(e)]
    return min(linked, key=lambda e: abs((e["start"] - now).total_seconds())) if linked else None


# ---- a link on the screen: "join this meeting" while a chat shows a Meet or Zoom link -----------------------

# Also without "https://": chat apps and text recognition often show just "meet.google.com/abc-defg-hij".
BARE_LINK_RE = re.compile(r"(?:https?://)?(?:[\w-]+\.)*(?:meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}"
                          r"|zoom\.us/(?:j|w|my)/[\w?=.&-]+|teams\.microsoft\.com/l/meetup-join/[^\s<>\"']+"
                          r"|teams\.live\.com/meet/[^\s<>\"']+|meet\.jit\.si/[\w-]+)", re.I)
SCREEN_NODES = 4000
JOIN_WAIT_SECONDS = 25
JOIN_BUTTONS = ["Join now", "Ask to join", "Join meeting", "Join from your browser"]
MEETING_APPS = {"Microsoft Teams", "zoom.us"}
# Turned off before joining, so nobody sees or hears you before you're ready; one click turns them back on.
PRIVACY_BUTTONS = ["Turn off microphone", "Turn off camera"]


def _links_in(text: str) -> list[str]:
    out = []
    for m in BARE_LINK_RE.finditer(text or ""):
        link = m[0].rstrip(".,)")
        out.append(link if link.lower().startswith("http") else "https://" + link)
    return out


def _window_strings() -> list[str]:
    """Every piece of text and every link address in the front window, top to bottom (Accessibility)."""
    from jarvis.tools import ui_control
    _, app = ui_control._app()
    window = ui_control._get(app, "AXFocusedWindow") or ui_control._get(app, "AXMainWindow")
    if window is None:
        return []
    found, stack, seen = [], [window], 0
    while stack and seen < SCREEN_NODES:
        element = stack.pop()
        seen += 1
        for attribute in ("AXURL", "AXValue", "AXTitle", "AXDescription"):
            value = ui_control._get(element, attribute)
            if value is not None and not isinstance(value, (str, bool, int, float)):
                value = str(value)  # AXURL is an NSURL
            if isinstance(value, str) and ("meet" in value or "zoom" in value or "teams" in value or "jit" in value):
                found.append(value)
        stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    return found


def _screen_text() -> str:
    """The front window's text read off a screenshot, for apps that don't share their text."""
    import tempfile

    from jarvis.tools.activity import front_window_id
    from jarvis.tools.registry import run_cmd
    from jarvis.tools.screen import recognize_text
    window = front_window_id()
    with tempfile.TemporaryDirectory() as tmp:
        path = f"{tmp}/window.png"
        run_cmd(["screencapture", "-x", "-o", "-t", "png", *(["-l", str(window)] if window else ["-m"]), path])
        return recognize_text(path)


def link_on_screen() -> str:
    """The meeting link in the front window; the lowest one (the newest message in a chat) if several."""
    links = []
    try:
        for text in _window_strings():
            links += _links_in(text)
    except Exception as e:
        print(f"[meetings] couldn't read the window: {e}")
    if not links:
        text = _screen_text()
        # Text recognition sometimes splits an address with spaces: try it joined up only if nothing was found.
        links = _links_in(text) or _links_in(re.sub(r"(?<=[./-]) | (?=[./-])", "", text))
    return links[-1] if links else ""


def _press_first(labels: list[str]) -> str:
    from jarvis.tools import ui_control
    for label in labels:
        try:
            return ui_control.press(label)
        except (LookupError, ValueError, RuntimeError):
            continue
    return ""


def _join(link: str) -> str:
    """Opens the link, then presses its Join button once the page or app shows it."""
    from jarvis.tools import files
    from jarvis.tools.activity import front_app
    subprocess.run(["open", link], check=True, timeout=15)
    where = "Google Meet" if "meet.google" in link else "Zoom" if "zoom.us" in link else \
        "Teams" if "teams." in link else "the meeting"
    deadline = time.monotonic() + JOIN_WAIT_SECONDS
    privacy_done = False
    while time.monotonic() < deadline:
        time.sleep(1)
        app = front_app()
        # Only press inside the browser or meeting app the link opened: never in the chat still in front.
        if app not in files.BROWSERS and app not in MEETING_APPS:
            continue
        if "meet.google" in link and not privacy_done and settings.on("meet_mute"):
            privacy_done = bool([label for label in PRIVACY_BUTTONS if _press_first([label])])
        # A bare "Join" is only safe to look for on Zoom's own page.
        pressed = _press_first(JOIN_BUTTONS + (["Join"] if "zoom.us" in link else []))
        if pressed.lower().startswith("join from your browser"):
            continue  # Zoom without its app: the browser page has its own Join next
        if pressed:
            off = " with your microphone and camera off" if privacy_done else ""
            asked = " I've asked to join; the host has to let you in." if pressed.lower().startswith("ask") else ""
            return f"Joining {where}{off}.{asked}"
    return (f"I've opened {where}, but I couldn't find its Join button. It may want your name or a sign-in; "
            "press Join yourself.")


@tool("join_meeting", "Join a video call (Google Meet, Zoom, Teams). on_screen true for 'join this meeting' when "
                      "the link is in the chat or page in front; otherwise the meeting starting now in the "
                      "Calendar. For 'join the meeting', 'join this call'.",
      {"on_screen": {"type": "boolean"}}, [], action=True, confirm=lambda a: "Join the meeting?", direct=True)
def join_meeting(on_screen: bool = False) -> str:
    link = link_on_screen() if on_screen else ""
    if not link:
        event = _nearest_with_link(datetime.now())
        if event is not None:
            link = meeting_link(event)
        elif not on_screen:
            link = link_on_screen()
    if not link:
        return ("I can't see a meeting link on your screen or in your calendar. Open the message with the "
                "link, then say join this meeting.")
    return _join(link)
