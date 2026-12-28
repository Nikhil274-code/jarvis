"""Notes to self: "note to self, ask the society about EV charger timing" is kept in data/notes.jsonl, apart
from the chat, so it isn't lost when the conversation moves on. "Read my notes from this week" reads them back.
Nothing leaves the Mac; Apple Notes (create_note) is separate.
"""

import json
import re
import threading
from datetime import date, datetime, timedelta

from jarvis import things
from jarvis.config import ROOT
from jarvis.tools.registry import tool

NOTES_FILE = ROOT / "data" / "notes.jsonl"
READ_AT_MOST = 6
_lock = threading.Lock()


def _all() -> list[dict]:
    if not NOTES_FILE.exists():
        return []
    notes = []
    for line in NOTES_FILE.read_text(encoding="utf-8").splitlines():
        try:
            notes.append(json.loads(line))
        except ValueError:
            continue
    return notes


@tool("note_to_self", "Keep a short note for the user to hear later: 'note that ...', 'note to self, ...', 'jot down ...'. Needs no title and no yes.",
      {"text": {"type": "string"}}, ["text"], direct=True)
def note_to_self(text: str) -> str:
    text = text.strip()
    if not text:
        raise ValueError("The note is empty")
    if (thing := things.named_in(text)) and (where := thing.url or thing.path) not in text:
        text += f" {where}"
    entry = {"time": datetime.now().strftime("%Y-%m-%d %H:%M"), "text": text[0].upper() + text[1:]}
    with _lock:
        NOTES_FILE.parent.mkdir(parents=True, exist_ok=True)
        with NOTES_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return "Noted."


def _when(stamp: str) -> str:
    day = datetime.strptime(stamp, "%Y-%m-%d %H:%M").date()
    delta = (date.today() - day).days
    return "Today" if delta == 0 else "Yesterday" if delta == 1 else f"On {day:%A %-d %B}"


def _since(period: str) -> date | None:
    p = (period or "").strip().lower()
    today = date.today()
    return {"today": today, "yesterday": today - timedelta(days=1), "this week": today - timedelta(days=6),
            "last week": today - timedelta(days=13), "this month": today.replace(day=1)}.get(p)


@tool("read_notes", "Read back the user's notes to self. period: today, yesterday, this week, last week, this "
                    "month or empty for all. about: a topic to pick notes by, or empty.",
      {"period": {"type": "string"}, "about": {"type": "string"}}, [], direct=True)
def read_notes(period: str = "", about: str = "") -> str:
    notes = _all()
    since = _since(period)
    if since:
        notes = [n for n in notes if datetime.strptime(n["time"], "%Y-%m-%d %H:%M").date() >= since]
        if (period or "").strip().lower() == "yesterday":
            notes = [n for n in notes if datetime.strptime(n["time"], "%Y-%m-%d %H:%M").date() == since]
    words = [w for w in re.findall(r"[a-z0-9]+", (about or "").lower()) if len(w) > 2]
    if words:
        notes = [n for n in notes if any(w in n["text"].lower() for w in words)]
    span = f" {period.strip()}" if since else ""
    topic = f" about {about.strip()}" if words else ""
    if not notes:
        return f"You have no notes{topic}{span}."
    shown = notes[-READ_AT_MOST:]
    more = f" Here are the latest {len(shown)}." if len(notes) > len(shown) else ""
    count = "one note" if len(notes) == 1 else f"{len(notes)} notes"
    body = " ".join(f"{_when(n['time'])}: {n['text'].rstrip('.')}." for n in shown)
    return f"You have {count}{topic}{span}.{more} {body}"
