"""Routines the user taught and asked to keep: one file each, readable only by them, under data/routines.

Only what the user said yes to changes one, and what it was before stays in the file (three versions back). Nothing here trains a model.
"""

import json
import os
import re
import time
from pathlib import Path

from jarvis.config import ROOT
from jarvis.demo import steps, task

FOLDER = ROOT / "data" / "routines"
FORMAT = 1
OLDER = 3
FAILURES = 10


def slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]


def _file(name: str) -> Path:
    return FOLDER / (slug(name) + ".json")


def progress() -> Path:
    """Where the ledgers of what was entered are (data.py)."""
    return FOLDER / "progress"


def every() -> list[dict]:
    """Newest first."""
    out = []
    for f in FOLDER.glob("*.json") if FOLDER.is_dir() else ():
        try:
            r = json.loads(f.read_text())
        except (OSError, ValueError) as e:
            print(f"[demo] couldn't read the routine {f.name}: {e}")
            continue
        if r.get("format", 0) > FORMAT:
            print(f"[demo] {f.name} is from a newer version; left alone")
            continue
        out.append(r)
    return sorted(out, key=lambda r: -r["taught"])


def _write(r: dict):
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    put(_file(r["name"]), r)


def put(path: Path, r: dict):
    """Whole or not at all, and only for the user."""
    new = path.with_suffix(".new")
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(r, f)
    os.replace(new, path)


def exact(name: str) -> dict | None:
    path = _file(name)
    return next((r for r in every() if _file(r["name"]) == path), None) if path.stem else None


def save(name: str, demo: dict, how: dict, description: str = "") -> dict:
    """A new one, or a new version of one with that name (the caller asked first)."""
    now, before = time.time(), exact(name)
    r = {"format": FORMAT, "name": before["name"] if before else name, "task": task.understand(demo), "description": description or steps.describe(demo, 6), "app": demo["app"], "demo": demo,
         "how": {k: v for k, v in how.items() if v is not None}, "taught": now, "version": (before["version"] + 1) if before else 1,
         "older": ([{"version": before["version"], "until": now, "demo": before["demo"], "how": before["how"]}] + before["older"])[:OLDER] if before else [],
         "needs": ["Accessibility"] + (["Screen Recording"] if demo.get("pictures") else []),
         "dangers": [w for _, _, w in steps.dangers(demo)], "last_worked": None, "runs": before["runs"] if before else 0, "failures": []}
    _write(r)
    return r


def know(name: str, known: dict):
    """What was answered about it, or found out. It plays as it did, so this is no new version."""
    r = exact(name)
    r["how"] = {**r["how"], "known": known}
    _write(r)


def ran(name: str, worked: bool, why: str = ""):
    if (r := exact(name)) is None:
        return
    r["runs"] += 1
    if worked:
        r["last_worked"] = time.time()
    else:
        r["failures"] = ([{"at": time.time(), "why": why}] + r["failures"])[:FAILURES]
    _write(r)


def back(name: str) -> bool:
    """The version before this one is the routine again; this one is kept among the older ones."""
    r = exact(name)
    if r is None or not r["older"]:
        return False
    was = r["older"][0]
    now = {"version": r["version"], "until": time.time(), "demo": r["demo"], "how": r["how"]}
    r.update(demo=was["demo"], how=was["how"], task=task.understand(was["demo"]), version=r["version"] + 1, older=([now] + r["older"][1:])[:OLDER], description=steps.describe(was["demo"], 6),
             dangers=[w for _, _, w in steps.dangers(was["demo"])], last_worked=None)
    _write(r)
    return True


def delete(name: str) -> bool:
    if (r := exact(name)) and not any(o["name"] != r["name"] and o["demo"].get("id", "") == r["demo"].get("id") for o in every()):
        from jarvis.demo import data
        data.forget(progress(), r["demo"].get("id") or slug(name))
    try:
        _file(name).unlink()
        return True
    except FileNotFoundError:
        return False


def when(r: dict, now: float | None = None) -> str:
    days = (time.mktime(time.localtime(now or time.time())[:3] + (0, 0, 0, 0, 0, -1)) - time.mktime(time.localtime(r["taught"])[:3] + (0, 0, 0, 0, 0, -1))) / 86400
    return {0: "today", 1: "yesterday"}.get(round(days), f"{round(days)} days ago")
