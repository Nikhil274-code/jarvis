"""What Jarvis learns from being corrected: data/learned.jsonl, one line per lesson.

A lesson is saved when a request is followed, within two minutes, by a correction ("no, I meant...", "I'm saying
...") whose action then works, or when the user approves one in the review (jarvis/learning.py). The model first says what kind of
correction it was: only what will still hold another day is kept, "actually, the second one looks better" isn't. Later the lessons most
like a request go to the model as examples with it, and a lesson that matches a request closely outranks a code shortcut that would do
something else.

Nothing is overwritten: a lesson that a newer one replaces, that turned out wrong or that wasn't used for half a year is switched off
("off" says why) and can come back. Only being told to forget deletes one (learning.forget).
"""

import fcntl
import json
import math
import os
import re
import threading
import time
import uuid
from urllib.parse import urlsplit
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import lru_cache

from jarvis.config import ROOT
from jarvis.corrections import FILLER

PATH = ROOT / "data" / "learned.jsonl"
CORRECTION_SECONDS = 120
SHOWN = 5
MIN_SIMILARITY = 0.5   # share of meaningful words in common to be shown as an example
OVERRIDE_SIMILARITY = 0.8  # close enough that the lesson beats a shortcut
UNUSED_DAYS = 180
# What a correction can be, by the letter the model answers with. Only the first two are worth keeping as lessons.
KINDS = {"A": "lasting", "B": "hearing", "C": "tool", "D": "once", "E": "none"}
DOUBTED = "doubted: you corrected what it led to"
KEPT = ("lasting", "hearing", "tool")
KIND_PROMPT = """A voice assistant was asked: "{before}"
The user then said: "{after}", and the assistant did {tool}({args}), which worked.
What kind of remark was the second one?
A: they explained what a word of theirs stands for, or how they always want it. It will be the same next week.
B: the assistant had misheard a word that sounds alike.
C: the words were right, but the assistant used the wrong means or place for them.
D: they changed their mind, or want it differently only this time, today or for this occasion.
E: it isn't about the first request at all; it asks for something else.
Examples:
"Open the shop." then "The shop is Etsy." -> A
"Ring Dan." then "I said Jan." -> B
"Look up my invoice." then "Not online, on my Mac." -> C
"Book a table for two." then "Actually make that three." -> D
"Pause." then "Actually, how old is he?" -> E
Reply with the letter only."""
CORRECTION_RE = re.compile(r"^\W*(?:(?:hey )?jarvis\W+)?(?:no\b|nope\b|not that\b|wrong\b|i said\b|i meant\b|i mean\b|"
                           r"i'?m saying\b|i am saying\b|i asked\b|i told you\b|that'?s not\b|actually\b)", re.I)
WORD_RE = re.compile(r"[a-z0-9']+")
_lock = threading.RLock()
_shown: tuple[str, list[str]] = ("", [])  # the lessons the last request was given, by id
_followed: tuple[str, list[str]] = ("", [])  # those of them it then did


@contextmanager
def writing(path):
    """One writer at a time, also between Jarvis and the review window, which is a process of its own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock, open(os.open(path.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def words(text: str) -> set[str]:
    return {w for w in WORD_RE.findall(text.lower()) if w not in FILLER}


def similarity(a: str, b: str) -> float:
    wa, wb = words(a), words(b)
    return len(wa & wb) / max(len(wa | wb), 1) if wa and wb else 0.0


@lru_cache(1)
def _weights(stamp: float) -> tuple[dict, float]:
    """How telling a word is: "open" and "up" are in many of the known requests, "board" in none. Counted, so no list of words to keep."""
    from jarvis import app_examples
    known = [words(e["said"]) for e in app_examples.load()]
    count = Counter(w for ws in known for w in ws)
    weigh = lambda n: math.log((len(known) + 2) / (n + 1))
    return {w: weigh(n) for w, n in count.items()}, weigh(0)


def alike(a: str, lesson: str) -> float:
    """How much of what tells in a lesson's request comes back in this one: "Bring up the board" is like "Open the board", "Open the clipboard"
    isn't. What else is said doesn't count against it: whether the lesson fits is the model's to judge, this only decides what it gets to see."""
    from jarvis import app_examples
    try:
        stamp = os.path.getmtime(app_examples.PATH)
    except OSError:
        return similarity(a, lesson)
    known, rare = _weights(stamp)
    heavy = lambda ws: sum(known.get(w, rare) for w in ws)
    wa, wb = words(a), words(lesson)
    return heavy(wa & wb) / heavy(wb) if wa and wb else 0.0


def every() -> list[dict]:
    """All lessons, also the ones that are switched off."""
    if not PATH.exists():
        return []
    out = []
    for line in PATH.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def save(lessons: list[dict]):
    tmp = PATH.with_suffix(".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        f.write("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in lessons))
    tmp.replace(PATH)


def _stale(e: dict) -> bool:
    try:
        return datetime.now() - datetime.strptime(e.get("last") or e["when"], "%Y-%m-%d %H:%M") > timedelta(days=UNUSED_DAYS)
    except (KeyError, ValueError):
        return False


def load() -> list[dict]:
    """The lessons in force."""
    return [e for e in every() if not e.get("off") and not _stale(e)]


def kind_of(reply: str) -> str:
    """The kind the model named; "" when it didn't (then nothing is kept)."""
    m = re.search(r"\b([A-E])\b", reply.strip().upper())
    return KINDS[m[1]] if m else ""


def _site(url) -> bool:
    """Only the address of a site. What comes after it can be somebody's document, meeting or key."""
    parts = urlsplit(url if "//" in str(url) else f"//{url}")
    return parts.path in ("", "/") and not (parts.query or parts.fragment or "@" in parts.netloc)


def record(said: str, tool: str, args: dict, status: str = "", kind: str = "lasting", batch: str = "", by: str = "correction"):
    from jarvis import experience
    if experience.private(said) or tool in experience.NEVER or any(isinstance(v, (str, list)) and v and k not in experience.OPEN_ARGS | experience.PEOPLE and not (k == "url" and _site(v))
                                                                       for k, v in args.items() if not k.startswith("_")):
        if by == "correction":
            experience.verdict("corrected", said, why=kind)
        return print("[learned] not kept: it holds private words")
    entry = {"id": uuid.uuid4().hex[:8], "said": said, "tool": tool, "args": {k: v for k, v in args.items() if not k.startswith("_")},
             "when": time.strftime("%Y-%m-%d %H:%M"), "kind": kind, "by": by}
    if batch:
        entry["batch"] = batch
    with writing(PATH):
        lessons = every()
        for e in lessons:  # newest lesson wins
            if not e.get("off") and e["said"].lower() == said.lower():
                e["off"] = f"replaced by {entry['id']}"
        save(lessons + [entry])
    if by == "correction":
        experience.verdict("corrected", said, {"tool": tool, "args": entry["args"]}, status, why=kind)
    print(f"[learned] a correction -> {tool}")


def similar(text: str, k: int = SHOWN) -> list[tuple[float, dict]]:
    scored = sorted(((alike(text, e["said"]), e) for e in load()), key=lambda p: -p[0])
    # A misheard word says nothing about other requests: "Paul Nakul" was "call Nakul", "Paul Smith" is a name.
    return [(s, e) for s, e in scored[:k] if s >= MIN_SIMILARITY and (e.get("kind") != "hearing" or similarity(text, e["said"]) >= OVERRIDE_SIMILARITY)]


def note(text: str) -> str:
    """The prompt lines for the lessons like this request; "" when there are none."""
    global _shown
    found = similar(text)
    _shown = (text, [e["id"] for _, e in found if e.get("id")])
    if not found:
        return ""
    lines = [f'- "{e["said"]}" -> {e["tool"]}({json.dumps(e["args"], ensure_ascii=False)})' for _, e in found]
    return ("This user corrected you before on requests like this one; what they wanted then (do the same for the "
            "same kind of request):\n" + "\n".join(lines))


def overriding(text: str) -> dict | None:
    """A lesson so close to this request that it beats a code shortcut."""
    return next((e for _, e in similar(text) if similarity(text, e["said"]) >= OVERRIDE_SIMILARITY), None)


def outcome(request: str, calls: list[dict]):
    """After a request: the lessons it was given and followed have been used once more."""
    global _shown, _followed
    (text, ids), _shown, _followed = _shown, ("", []), ("", [])
    if text != request or not ids:
        return
    done = {c["tool"] for c in calls if c.get("status") not in ("failed", "blocked", "declined")}
    with writing(PATH):
        lessons = every()
        used = [e for e in lessons if e.get("id") in ids and e["tool"] in done]
        for e in used:
            e["used"], e["last"] = e.get("used", 0) + 1, time.strftime("%Y-%m-%d %H:%M")
        save(lessons)
    _followed = (request, [e["id"] for e in used])


def went_wrong(request: str):
    """The user complained about what a lesson led to: it stops counting until they have looked at it."""
    global _followed
    (text, ids), _followed = _followed, ("", [])
    if text != request or not ids:
        return
    with writing(PATH):
        lessons = every()
        for e in lessons:
            if e.get("id") in ids and not e.get("off"):
                e["against"], e["off"] = e.get("against", 0) + 1, DOUBTED
        save(lessons)
    print("[learned] a lesson led to something wrong; not used until you have looked at it")


def undo(batch: str) -> int:
    """Takes back what one review added, and gives back what that had replaced."""
    with writing(PATH):
        lessons = every()
        gone = {e["id"] for e in lessons if e.get("batch") == batch and not e.get("off")}
        for e in lessons:
            if e.get("id") in gone:
                e["off"] = "undone"
            elif (e.get("off") or "").removeprefix("replaced by ") in gone:
                del e["off"]
        save(lessons)
    return len(gone)


def is_correction(text: str) -> bool:
    return bool(CORRECTION_RE.match(text.strip()))
