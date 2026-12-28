"""Moments Jarvis likely got something wrong, kept for review: data/corrections.jsonl, one JSON line each.

Nothing here changes how Jarvis behaves. The list is read by hand (or by Claude) now and then, and the
mistakes that keep coming back become shortcuts or prompt fixes.

Kinds:
  "no, I meant"   the user answered a yes/no question with what they actually wanted
  "said again"    nearly the same request again soon after Jarvis answered it
  "stopped"       the user cut a reply short with the stop key
"""

import difflib
import json
import re
import threading
import time
from datetime import datetime

from jarvis.config import ROOT

PATH = ROOT / "data" / "corrections.jsonl"
REPEAT_SECONDS = 90
REPEAT_SIMILARITY = 0.6  # share of meaningful words the two requests have in common
# Left out when comparing: "what's the weather" and "what's the time" share only these.
FILLER = set("""a an the please jarvis hey can could would will you me my i i'm to for is are was what what's whats
it it's this that of in on at and now just again like tell show give do does did how much many any some there here
so ok okay yes yeah no nope stop""".split())
_lock = threading.Lock()


def add(kind: str, request: str, jarvis: str = "", said: str = ""):
    from jarvis import experience
    if experience.private(request) or experience.private(said):  # that it went wrong is worth knowing; a message's words aren't kept
        entry = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "kind": kind, "request": "", "jarvis": "", "said": ""}
    else:
        entry = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "kind": kind, "request": request, "jarvis": jarvis[:300], "said": said}
    try:
        with _lock, PATH.open("a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError as e:  # a full disk must not stop Jarvis answering
        print(f"[corrections] couldn't save: {e}")
        return
    print(f"[corrections] noted ({kind})")
    from jarvis import learned
    if kind != "stopped":  # silence asked for is no sign that it was the wrong thing to do
        learned.went_wrong(request)
    experience.verdict(kind, request, means=said if kind == "no, I meant" else "")


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower())) - FILLER


def is_repeat(text: str, previous: str, seconds_since: float) -> bool:
    """ "Open Spotify please" right after Jarvis answered "Open Spotify": the first try went wrong."""
    a, b = _words(text), _words(previous)
    if seconds_since > REPEAT_SECONDS or not a or not b:
        return False
    if len(a & b) / len(a | b) < REPEAT_SIMILARITY:
        return False
    # "Search for paper on desktop 2" after "search for ink on desktop 2" is the next request: each names its own thing. Only a word
    # that sounds like the one it replaces ("Splatter", "Spotify") is the same thing said again.
    mine, theirs = a - b, b - a
    return not mine or not theirs or any(difflib.SequenceMatcher(None, x, y).ratio() >= 0.5 for x in mine for y in theirs)


class Tracker:
    """Remembers the last exchange so the next request can be checked for a repeat."""

    def __init__(self):
        self.request, self.reply, self.at = "", "", 0.0

    def check(self, text: str):
        if self.request and is_repeat(text, self.request, time.monotonic() - self.at):
            add("said again", self.request, self.reply, said=text)

    def done(self, request: str, reply: str):
        self.request, self.reply, self.at = request, reply, time.monotonic()
