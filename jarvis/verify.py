"""After an action, check on the Mac that it actually happened. A check returns a spoken problem, or None when
the action did what it said (or when there's no way to tell). The agent treats a problem as a failure: the model
gets one more go at it (jarvis/agent.py, RETRIES), and the user hears what went wrong instead of "done".

Only checks that can't misfire are here: whether an app is running is certain.
Not here because they check themselves: typed text (jarvis/landing.py: never retried, it could type twice), WhatsApp sends (chat header before, draft gone after), window moves
(_check_moved), calendar events (EventKit's save status) and files (created with "x", never overwriting).
"""

import re
import time
from urllib.parse import parse_qsl, unquote, urlparse

from jarvis.tools.registry import app_running

WAIT = 4.0  # seconds an app gets to start or quit


def _poll(condition, seconds: float = WAIT) -> bool:
    end = time.monotonic() + seconds
    while True:
        if condition():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.25)


def _open_app(args: dict, result_text: str) -> str | None:
    from jarvis.tools.apps import installed_app
    app = installed_app(args.get("name", ""))
    if _poll(lambda: app_running(app)):
        return None
    return f"{app} didn't start."


def _quit_app(args: dict, result_text: str) -> str | None:
    if not result_text.startswith("Closed "):
        return None  # "wasn't open": nothing to check
    from jarvis.tools.apps import installed_app
    app = installed_app(args.get("name", ""))
    if _poll(lambda: not app_running(app)):
        return None
    return f"{app} is still open; it may be asking about unsaved work."


def _media(args: dict, result_text: str) -> str | None:
    """Spotify takes "play" with nothing queued (just opened, or after a restart) and stays silent, while the
    tool says "Playing in Spotify." Only play and pause have a state to check."""
    want = {"play": "playing", "pause": "paused"}.get(args.get("action", ""))
    if want is None or result_text.startswith("No music app"):
        return None
    from jarvis.tools.media import PLAYERS
    from jarvis.tools.registry import osascript
    player = next((p for p in PLAYERS if p in result_text), None) or next(
        (p for p in PLAYERS if app_running(p)), None)
    if player is None:
        return None
    # The name comes from PLAYERS only; AppleScript needs it literal to know the app's terms.
    state = lambda: osascript(f'tell application "{player}" to player state as string')
    if _poll(lambda: state() == want):
        return None
    if want == "playing":
        return f"{player} didn't start playing; there may be nothing queued. Pick a song in {player} first."
    return f"{player} is still playing."


def _volume(args: dict, result_text: str) -> str | None:
    """HDMI and some AirPlay outputs have no volume of their own: the set is ignored and the level reads
    "missing value"."""
    from jarvis.tools.registry import osascript
    level = osascript("output volume of (get volume settings) as string")
    if level == "missing value":
        return "This sound output doesn't let the Mac set its volume; change it on the speaker or TV."
    want = max(0, min(100, int(args.get("level", 0))))
    # macOS rounds to its own 16 steps, so 50 can read back as 50 or 44.
    if abs(int(level) - want) > 7:
        return f"I set the volume to {want} percent, but it's at {level}."
    return None


class Unknown(Exception):
    """The check can't tell: neither worked nor failed."""


# Where a link was shared from, not which page it is.
TRACKING_RE = re.compile(r"^(?:utm_\w+|t|si|feature|ref\w*|fbclid|gclid|igsh\w*|spm|pp|ab_channel|cmpid|source|src|from)$", re.I)


def same_page(wanted: str, shown: str) -> bool:
    """The same page, not only the same site: the path and whatever in the address says which video, item or story it is."""
    def parts(url):
        p = urlparse(url if "://" in url else "https://" + url)
        host = re.sub(r"^(?:www|m|mobile)\.", "", (p.hostname or "").lower())
        path, query = unquote(p.path).rstrip("/"), {k: v for k, v in parse_qsl(p.query) if not TRACKING_RE.match(k)}
        if host == "youtu.be":
            host, path, query = "youtube.com", "/watch", {**query, "v": path.strip("/")}
        return host, path, query
    a, b = parts(wanted), parts(shown)
    return bool(a[0]) and a[:2] == b[:2] and all(b[2].get(k) == v for k, v in a[2].items())


def _use_item(args: dict, result_text: str) -> str | None:
    from jarvis import things
    from jarvis.tools.registry import osascript
    thing = things.get(args.get("item", ""))
    if args.get("action") == "note":
        from jarvis.tools import notes
        return None if any((thing.url or thing.path) in n["text"] for n in notes._all()) else "The note didn't save."
    if not thing.url or args.get("app"):
        raise Unknown("only a page opened in Safari can be read back")
    if _poll(lambda: same_page(thing.url, osascript('tell application "Safari" to get URL of front document'))):
        return None
    raise Unknown("Safari shows another address: still loading, or the link moved")


CHECKS = {"use_item": _use_item, "open_app": _open_app, "quit_app": _quit_app, "media_control": _media, "set_volume": _volume}


def inspect_result(name: str, args: dict, result_text: str) -> tuple[str, str | None]:
    fn = CHECKS.get(name)
    if fn is None or (name == "media_control" and (args.get("action") not in ("play", "pause")
                                                    or not result_text.startswith(("Playing", "Paused")))):
        return "unverified", None
    try:
        problem = fn(args, result_text)
        return ("failed" if problem else "verified"), problem
    except Exception as e:  # a check that can't run says nothing either way
        print(f"[verify] couldn't check {name}: {e}")
        return "unverified", None


def check(name: str, args: dict, result_text: str) -> str | None:
    return inspect_result(name, args, result_text)[1]
