"""Study mode by voice (jarvis/study.py), and closing a distraction: "close YouTube"."""

import re

from jarvis import study
from jarvis.tools.registry import osascript, tool

CLOSE_TAB = {"Safari": 'tell application "Safari" to close current tab of front window',
             "Google Chrome": 'tell application "Google Chrome" to close active tab of front window'}


@tool("start_study", "Turn on study mode: Jarvis asks before you drift to YouTube, Instagram and similar, and counts "
                     "focus time. 'study mode', 'start studying for 50 minutes'. minutes: how long, 0 if not said.",
      {"minutes": {"type": "integer"}}, [], direct=True)
def start_study(minutes: int = 0) -> str:
    return study.start(int(minutes or 0))


@tool("stop_study", "Turn off study mode and hear how long you focused: 'stop studying', 'end study mode'.", direct=True)
def stop_study() -> str:
    return study.stop()


def _label(what: str) -> str:
    return study.distraction(what.strip(), _host(what)) or what.strip()


def _host(what: str) -> str:
    word = re.sub(r"[^a-z0-9.]", "", what.lower().removesuffix(" tab"))
    return word if "." in word else f"{word}.com"


def _close_question(a: dict) -> str:
    label = _label(a.get("what", ""))
    return f"You're in study mode. Close {label}?" if study.active() else f"Close {label}?"


def _tab_on(browser: str, host: str) -> bool:
    from jarvis.tools.activity import _site
    site = _site(browser)
    return bool(site) and (site == host or site.endswith("." + host))


@tool("close_distraction", "Close a distracting site's tab (YouTube, Instagram, Netflix) or a distracting app: "
                           "'close YouTube', 'close the Instagram tab'. what: the site or app.",
      {"what": {"type": "string"}}, ["what"], action=True, confirm=_close_question, direct=True)
def close_distraction(what: str) -> str:
    from jarvis.notices import DISTRACTING_APPS
    from jarvis.tools.activity import front_app
    label, host = _label(what), _host(what)
    if label in DISTRACTING_APPS:
        osascript(f'tell application "{label}" to quit')
        return f"Closed {label}."
    front = front_app()
    browsers = [front] if front in CLOSE_TAB else []
    browsers += [b for b in CLOSE_TAB if b != front]
    for browser in browsers:
        try:
            if _tab_on(browser, host):
                osascript(CLOSE_TAB[browser])
                return f"Closed the {label} tab."
        except Exception as e:  # browser not running: try the next
            print(f"[study] {browser}: {e}")
    raise LookupError(f"I couldn't find a {label} tab in front in Safari or Chrome, so I closed nothing.")
