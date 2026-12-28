"""Screenshot search: "find the screenshot with the boarding pass" opens the screenshot whose text matches.

The text in each screenshot is read once with macOS's on-device text recognition (Vision) and kept in
data/screenshot_index.json; nothing leaves the Mac. A background pass reads new screenshots while the Mac is
on the charger (a few at a time on battery), and a search first reads any it hasn't yet.
"""

import json
import re
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from jarvis.config import ROOT
from jarvis.tools import finder
from jarvis.tools.registry import run_cmd, tool

INDEX_FILE = ROOT / "data" / "screenshot_index.json"
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".heic"}
NAME_RE = re.compile(r"^(?:Screenshot|Screen Shot|CleanShot)\b", re.I)
CHECK_EVERY_SECONDS = 600
ON_BATTERY_PER_ROUND = 3
TEXT_CHARS = 4000
_lock = threading.Lock()
FILLER = finder.FILLER | {"screenshot", "screenshots", "screen", "shot", "picture", "image", "took", "had", "has",
                          "showing", "shows", "of"}


def folders() -> list[Path]:
    """Where screenshots are saved (System Settings' choice), plus the Desktop, macOS's default."""
    out = [Path.home() / "Desktop"]
    try:
        chosen = subprocess.run(["defaults", "read", "com.apple.screencapture", "location"],
                                capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        chosen = ""
    if chosen:
        p = Path(chosen).expanduser()
        if p.is_dir() and p not in out:
            out.insert(0, p)
    return out


def screenshots() -> list[Path]:
    found = []
    for folder in folders():
        for p in folder.iterdir():
            if p.suffix.lower() in IMAGE_TYPES and NAME_RE.match(p.name):
                found.append(p)
    return found


def _load() -> dict:
    try:
        return json.loads(INDEX_FILE.read_text())
    except FileNotFoundError:
        return {}


def _save(index: dict):
    INDEX_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = INDEX_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(index, ensure_ascii=False))
    tmp.replace(INDEX_FILE)


def unread(index: dict) -> list[Path]:
    return [p for p in screenshots() if index.get(str(p), {}).get("mtime") != p.stat().st_mtime]


def read_new(limit: int | None = None) -> int:
    """Reads the text of screenshots not read yet (newest first); returns how many it read."""
    from jarvis.tools.screen import recognize_text
    with _lock:
        index = _load()
        todo = sorted(unread(index), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]
        for p in todo:
            try:
                text = recognize_text(p)
            except Exception as e:  # an unreadable file is noted, so it isn't retried every round
                print(f"[screenshots] couldn't read {p.name}: {e}")
                text = ""
            index[str(p)] = {"mtime": p.stat().st_mtime, "text": re.sub(r"\s+", " ", text)[:TEXT_CHARS]}
        gone = [k for k in index if not Path(k).exists()]
        for k in gone:
            del index[k]
        if todo or gone:
            _save(index)
    return len(todo)


def on_charger() -> bool:
    try:
        return "AC Power" in run_cmd(["pmset", "-g", "batt"], timeout=5)
    except Exception:
        return False


def start_index():
    """Background thread (voice mode): read new screenshots every 10 minutes; all of them on the charger,
    a few on battery."""
    def loop():
        while True:
            time.sleep(CHECK_EVERY_SECONDS)
            try:
                n = read_new(None if on_charger() else ON_BATTERY_PER_ROUND)
                if n:
                    print(f"[screenshots] read {n} new screenshot{'s' * (n != 1)}")
            except Exception as e:
                print(f"[screenshots] indexing failed: {e}")

    threading.Thread(target=loop, name="screenshots", daemon=True).start()


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in FILLER and len(w) > 1}


def find(about: str) -> list[Path]:
    query = _words(about)
    if not query:
        return []
    scored = []
    for path, entry in _load().items():
        words = _words(entry["text"])
        # Whole words count fully; a word that starts the same ("boarding" for "board") counts half.
        score = sum(1.0 if q in words else 0.5 if len(q) >= 4 and any(w.startswith(q[:5]) for w in words) else 0
                    for q in query)
        if score:
            scored.append((score, entry["mtime"], Path(path)))
    if not scored:
        return []
    best = max(s for s, _, _ in scored)
    # Only screenshots about as good as the best: one stray matching word isn't a match.
    good = [(s, t, p) for s, t, p in scored if s >= max(best * 0.75, min(len(query), 1.5))]
    good.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return [p for _, _, p in good if p.exists()]


def _preamble(a: dict) -> str:
    n = len(unread(_load()))
    return f"Reading your {n} newest screenshots first." if n > 5 else ""


@tool("find_screenshot", "Find and open a screenshot by the text or thing in it, e.g. 'find the screenshot with the "
                         "boarding pass', 'open my screenshot of the wifi password'. about: what was in it.",
      {"about": {"type": "string"}}, ["about"], action=True, direct=True, preamble=_preamble,
      confirm=lambda a: f"Find the screenshot with {a['about']}?")
def find_screenshot(about: str) -> str:
    read_new()
    if not _load():
        return "You don't have any screenshots saved."
    hits = find(about)
    if not hits:
        return f"None of your screenshots has {about.strip()} in it."
    finder.remember(hits[:10])
    best = hits[0]
    run_cmd(["open", str(best)])
    taken = datetime.fromtimestamp(best.stat().st_mtime)
    more = (f" {len(hits) - 1} other{'s' * (len(hits) != 2)} match too; say open the second one."
            if len(hits) > 1 else "")
    return f"Opened the screenshot from {taken:%-d %B}, {taken:%-I:%M %p}.{more}"
