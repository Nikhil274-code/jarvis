"""Example phrasings of what the user may ask each app on this Mac to do, each with the action that does it:
data/app_examples.jsonl, written by scripts/learn_apps.py (Gemma writes the phrasings, code checks them).

With each request the closest few go to the model as examples, the way corrections do (jarvis/learned.py).
Unlike a correction, an example never outranks a code shortcut: it was written by a model, not the user.
"""

import json
import os

from jarvis.config import ROOT
from jarvis.learned import similarity

PATH = ROOT / "data" / "app_examples.jsonl"
SHOWN = 4
MIN_SIMILARITY = 0.45
_cache: dict = {"mtime": None, "rows": []}


def load() -> list[dict]:
    try:
        mtime = os.path.getmtime(PATH)
    except OSError:
        return []
    if _cache["mtime"] != mtime:
        rows = []
        for line in PATH.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        _cache.update(mtime=mtime, rows=rows)
    return _cache["rows"]


def similar(text: str, k: int = SHOWN) -> list[tuple[float, dict]]:
    scored = sorted(((similarity(text, e["said"]), e) for e in load()), key=lambda p: -p[0])
    out, seen = [], set()
    for s, e in scored:
        if s < MIN_SIMILARITY or len(out) >= k:
            break
        key = (e["tool"], json.dumps(e["args"], sort_keys=True))
        if key not in seen:  # one example per action: four phrasings of the same thing teach nothing
            seen.add(key)
            out.append((s, e))
    return out


def note(text: str) -> str:
    found = similar(text)
    if not found:
        return ""
    return ("Examples of requests like this and the action for each:\n" + "\n".join(
        f'- "{e["said"]}" -> {e["tool"]}({json.dumps(e["args"], ensure_ascii=False)})' for _, e in found))
