"""Everything said today: one JSON line per exchange in data/days/YYYY-MM-DD.jsonl.

The chat history the brain sees is short and is cleared when the models unload after a quiet spell;
this log outlasts both (and restarts), so "what did I ask you this morning?" still works. A new file
starts each day.
"""

import json
import re
import threading
from datetime import date, datetime
from pathlib import Path

from jarvis.config import ROOT

DEFAULT_DIR = ROOT / "data" / "days"
# Every exchange shown is re-read on every model call (~0.55 ms a token), so only the newest ones
# go in, shortened: 25 x ~45 tokens adds about half a second.
PROMPT_EXCHANGES = 25
PROMPT_CHARS = 160


# "What was my previous question?": the model named today's first question instead (0 of 4), however
# the prompt or context was worded, so these are answered from the log in code.
LAST_QUESTION_RE = re.compile(
    r"^(?:(?:hey )?jarvis,? )?(?:"
    r"what (?:was|is) (?:the |my )?(?:last|previous|latest) (?:thing|question|request)"
    r"(?: (?:that )?i (?:asked|said)(?: (?:to )?you)?)?(?: before this| just now)?"
    r"|what did i (?:just |last )?(?:ask|say)(?: (?:to )?you)?(?: before this| last| just now)?"
    r")$", re.I)


def _short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= PROMPT_CHARS else text[:PROMPT_CHARS - 1].rstrip() + "…"


def forget_in(path: Path, words: str) -> int:
    """Removes the lines that mention these words."""
    if not path.exists():
        return 0
    pattern = re.compile(r"\b" + r"\W+".join(map(re.escape, words.split())) + r"\b", re.I)
    lines = path.read_text(encoding="utf-8").splitlines()
    kept = [x for x in lines if not pattern.search(x)]
    if len(kept) < len(lines):
        tmp = path.with_suffix(".tmp")
        tmp.write_text("".join(x + "\n" for x in kept), encoding="utf-8")
        tmp.replace(path)
    return len(lines) - len(kept)


def forget(words: str, folder: Path | None = None) -> int:
    """Removes the exchanges that mention these words."""
    return sum(forget_in(p, words) for p in (folder or DEFAULT_DIR).glob("*.jsonl"))


class DayLog:
    def __init__(self, folder: Path = DEFAULT_DIR):
        self.folder = folder
        self._lock = threading.Lock()

    def _path(self, day: date) -> Path:
        return self.folder / f"{day.isoformat()}.jsonl"

    def add(self, you: str, jarvis: str, actions: list[dict] | None = None):
        """actions: the tools used for this answer, [{"tool", "args", "result"}]. Shown to the brain
        with the exchange: without them, earlier "Click 7" -> "Clicked 7." taught it to answer
        "Click 5" with "Clicked 5." and call nothing."""
        entry = {"time": datetime.now().strftime("%H:%M"), "you": you, "jarvis": jarvis}
        if actions:
            entry["actions"] = [{**a, "result": _short(a["result"])} for a in actions]
        with self._lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            with self._path(date.today()).open("a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def today(self) -> list[dict]:
        path = self._path(date.today())
        if not path.exists():
            return []
        with self._lock:
            lines = path.read_text(encoding="utf-8").splitlines()
        entries = []
        for n, line in enumerate(lines, 1):
            try:
                entries.append(json.loads(line))
            except ValueError:  # e.g. a line cut short by a crash; the rest of the day still counts
                print(f"[day log] skipping unreadable line {n} of {path}")
        return entries

    def answer_last_question(self, text: str) -> str | None:
        """The reply to "what did I just ask?", or None when text isn't that question."""
        if not LAST_QUESTION_RE.match(text.strip().rstrip("?.! ")):
            return None
        entries = self.today()
        if not entries:
            return "You haven't asked me anything else today."
        last = entries[-1]
        return f"You asked: {last['you'].strip()}"

    def messages(self, skip_last: int = 0) -> list[dict]:
        """Today's exchanges as chat turns, minus the newest skip_last (already in the chat
        history). Each question carries its time, for "what did I ask this morning?"."""
        entries = self.today()
        entries = entries[:len(entries) - skip_last] if skip_last else entries
        out = []
        for n, e in enumerate(entries[-PROMPT_EXCHANGES:]):
            when = datetime.strptime(e["time"], "%H:%M")
            out.append({"role": "user", "content": f"[{when:%-I:%M %p}] {_short(e['you'])}"})
            actions = e.get("actions") or []
            if actions:
                ids = [f"day_{n}_{i}" for i in range(len(actions))]
                out.append({"role": "assistant", "content": "", "tool_calls": [
                    {"id": cid, "type": "function", "function": {"name": a["tool"], "arguments": a["args"]}}
                    for cid, a in zip(ids, actions)]})
                out += [{"role": "tool", "tool_call_id": cid, "content": a["result"]} for cid, a in zip(ids, actions)]
            out.append({"role": "assistant", "content": _short(e["jarvis"])})
        return out
