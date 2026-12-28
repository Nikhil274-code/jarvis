"""Marks the moments Jarvis itself presses Esc, so the stop-key watcher (another process: the orb's UI)
can tell them from yours. WhatsApp's delete, closing its menu with Esc, stopped Jarvis mid-sentence, so
"WhatsApp didn't offer Delete for everyone" was never heard (2026-12-10)."""

import time
from pathlib import Path

MARK = Path.home() / "Library/Caches/Jarvis/jarvis_pressed_esc"
WINDOW = 1.5  # seconds after Jarvis's own Esc during which an Esc isn't taken as yours


def mark():
    MARK.parent.mkdir(parents=True, exist_ok=True)
    MARK.touch()


def recent() -> bool:
    try:
        return time.time() - MARK.stat().st_mtime < WINDOW
    except FileNotFoundError:
        return False
