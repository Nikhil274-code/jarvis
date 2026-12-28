"""The things the user gave pictures of and asked to keep: one file each, readable only by them, under data/references. A file holds the marked part of
each picture, what the thing is known by (refs.py) and up to five earlier versions; nothing else of the screen, and nothing the model is shown."""

import json
import re
import time

from jarvis.config import ROOT
from jarvis.demo import saved

FOLDER = ROOT / "data" / "references"
FORMAT = 1
OLDER = 5
KEPT = ("examples", "looks", "not", "says", "notes", "exact")   # what a version is made of
_seen: dict = {}      # path -> (changed, the short account of it): the files are only read again when they changed


def _file(name: str):
    return FOLDER / (saved.slug(name) + ".json")


def _about(path) -> dict | None:
    changed = path.stat().st_mtime_ns
    if path not in _seen or _seen[path][0] != changed:
        try:
            r = json.loads(path.read_text())
        except (OSError, ValueError) as e:
            print(f"[refs] couldn't read {path.name}: {e}")
            return None
        if r.get("format", 0) > FORMAT:
            print(f"[refs] {path.name} is from a newer version; left alone")
            return None
        _seen[path] = changed, {k: r[k] for k in ("id", "name", "also", "app", "made", "changed", "version")}
    return _seen[path][1]


def every() -> list[dict]:
    """The short account of each, the last changed first."""
    return sorted(filter(None, map(_about, FOLDER.glob("*.json"))) if FOLDER.is_dir() else [], key=lambda r: -r["changed"])


def load(name: str) -> dict | None:
    known = exact(name)
    return json.loads(_file(known["name"]).read_text()) if known else None


def exact(name: str) -> dict | None:
    s = saved.slug(name)
    return next((r for r in every() if s and s in (saved.slug(n) for n in (r["name"], *r["also"]))), None)


def _write(r: dict):
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    saved.put(_file(r["name"]), r)


def save(r: dict, name: str) -> dict:
    """A new one, or a new version of the one with that id."""
    now, before = time.time(), next((load(o["name"]) for o in every() if o["id"] == r["id"]), None)
    out = {"format": FORMAT, **{k: r[k] for k in ("id", "also", "app", *KEPT)}, "name": name, "made": before["made"] if before else now, "changed": now,
           "version": before["version"] + 1 if before else 1,
           "older": ([{"version": before["version"], "until": now, **{k: before[k] for k in KEPT}}] + before["older"])[:OLDER] if before else []}
    if before and saved.slug(before["name"]) != saved.slug(name):
        _file(before["name"]).unlink()
    _write(out)
    return out


def rename(name: str, to: str) -> dict:
    r = load(name)
    old = r["name"]
    r.update(name=to, also=[n for n in dict.fromkeys([*r["also"], old]) if saved.slug(n) != saved.slug(to)][-4:], changed=time.time())
    _write(r)
    if saved.slug(old) != saved.slug(to):
        _file(old).unlink()
    return r


def back(name: str) -> dict | None:
    """The version before this one again; this one is kept among the older ones."""
    r = load(name)
    if r is None or not r["older"]:
        return None
    was, now = r["older"][0], time.time()
    this = {"version": r["version"], "until": now, **{k: r[k] for k in KEPT}}
    r.update({k: was[k] for k in KEPT}, version=r["version"] + 1, changed=now, older=([this] + r["older"][1:])[:OLDER])
    _write(r)
    return r


def delete(name: str) -> bool:
    if (r := exact(name)) is None:
        return False
    _file(r["name"]).unlink()
    return True


def named(said: str) -> list[dict]:
    """Those whose name, or another name of theirs, is in the sentence. The longest name first."""
    words = f" {re.sub(r'[^a-z0-9]+', ' ', said.lower())} "
    fit = [(max((len(n) for n in (r["name"], *r["also"]) if f" {re.sub(r'[^a-z0-9]+', ' ', n.lower()).strip()} " in words), default=0), r) for r in every()]
    most = max((n for n, _ in fit), default=0)
    return [r for n, r in fit if n and n == most]


def on_day(said: str, now: float | None = None) -> list[dict]:
    """Those given on the day the sentence speaks of: "the one I showed you yesterday"."""
    m = re.search(r"\b(today|this morning|yesterday|last night|(\d+|two|three|four|five|six) days ago)\b", said, re.I)
    if not m:
        return []
    word = m[1].lower()
    back_ = 0 if word in ("today", "this morning") else 1 if word in ("yesterday", "last night") else int(m[2]) if m[2].isdigit() else ("two", "three", "four", "five", "six").index(m[2].lower()) + 2
    day = lambda t: time.localtime(t)[:3]
    noon = time.mktime((*time.localtime(now or time.time())[:3], 12, 0, 0, 0, 0, -1)) - back_ * 86400
    return [r for r in every() if day(r["made"]) == day(noon)]
