"""What the model is shown before it reads a sentence about a showing: labelled sentences (examples.jsonl), some of every kind that never change and are
kept by the model between requests, and the few most like the sentence at hand. To teach it a new way of saying something, add a line to that file.

Measured 24 December on 450 sentences nobody had tuned for: with five to ten examples and forty corrections by rule 286 were read right, with these 120
and no rules 353.
"""

import json
import math
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

FILE = Path(__file__).with_name("examples.jsonl")
ALWAYS, ALIKE = 120, 8       # examples in the part that is kept; those chosen for the sentence
STEPS = '1 click New Entry, 2 type "milk", 3 press tab, 4 click Next, 5 click Done'
FIELDS = '''Fields after "do", only what the person said:
"times": how many rounds, "seconds": for how long, "extra": true when that comes on top of what was asked before
"each": only when it should wait for some thing to come up by itself, at any moment and place, and act every time it does: "click" it, "tell" them, or "count" it; not for going round after round
"until": what ends it: "appears" (some words or a thing show up), "disappears" (something is gone, or it goes on only as long as something is there), "enabled" (a button can be pressed), "app" (an app opens or closes), "content" (no rows, items or pages are left), "complete" (it finishes), "user" (they say when), "unclear" (nothing a screen could show); "what": the words or thing meant
"op" with "step": which change to the steps: "remove", "only", "from" (begin there), "until" (end there), "longer", "shorter", "wait" (until loaded), "redo" (show it anew), "rows" (the next row each time), "same" (not the next row)
"pace": "up" or "down", "name": of the routine, "source": where the entries come from, a file, table, column, list or copied text, in all the words they said for it, or the entries themselves when they said a different one for each round, "where": another window or screen to do it in
"aspect": what a question is about: "left", "count", "step", "why", "waiting", "last", "wrong", "found" (how often the thing came up), "missed" (how often it got away) or "general"'''


@lru_cache(1)
def _all() -> dict[str, list[dict]]:
    """By what is going on. While it is paused all that can be said while it plays can be said too."""
    out = defaultdict(list)
    for line in FILE.read_text().splitlines():
        e = json.loads(line)
        out[e["state"]].append(e)
    playing, paused = out["playing"], out["paused"]
    out["playing"] = playing + [e for e in paused if e["want"]["do"] not in ("retry", "resume", "skip")]
    out["paused"] = paused + playing
    return out


def _line(e: dict) -> str:
    # Not `"said" {...}`: one answer in twelve then went on in that form and began with a sentence instead of the JSON, now and then another example's (26 December).
    return f'{e["said"].replace(chr(34), chr(39))} -> {json.dumps(e["want"], ensure_ascii=False)}'


@lru_cache(8)
def always(state: str) -> str:
    """Every kind of answer in turn, the state's own first, until there are enough."""
    kinds = defaultdict(list)
    for e in _all()[state]:
        w = e["want"]
        kinds[w["do"], w.get("until"), w.get("op"), "source" in w, w.get("each"), e.get("about")].append(e)   # about: why something is not for Jarvis at all
    chosen = []
    while len(chosen) < ALWAYS and any(kinds.values()):
        for k in kinds.values():
            if k and len(chosen) < ALWAYS:
                chosen.append(k.pop(0))
    chosen.sort(key=lambda e: hash_of(e["said"]))  # mixed, and the same each time: the kept part must not change
    return "\n".join(map(_line, chosen))


def hash_of(s: str) -> int:
    import zlib
    return zlib.crc32(s.encode())


def _parts(s: str) -> set:
    words = re.findall(r"[a-z]+|\d+", s.lower())
    return set(words) | set(zip(words, words[1:]))


@lru_cache(8)
def _weights(state: str):
    parts = [(e, _parts(e["said"])) for e in _all()[state]]
    count = Counter(w for _, p in parts for w in p)
    weigh = {w: math.log((len(parts) + 1) / (1 + n)) ** 2 for w, n in count.items()}
    return [(e, p, math.sqrt(sum(weigh[w] for w in p)) + 1e-6) for e, p in parts], weigh


def alike(state: str, said: str) -> str:
    """The ones that share the most telling words with it, the closest last."""
    pool, weigh = _weights(state)
    mine = _parts(said)
    best = sorted(pool, key=lambda x: -sum(weigh[w] for w in mine & x[1]) / x[2])[:ALIKE]
    return "\n".join(_line(e) for e, p, _ in reversed(best) if mine & p)
