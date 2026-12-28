"""Several showings of one task laid side by side: what is always done, what changes and how it goes on, what was done only sometimes.

No model: a step is known by its kind and by what it was done to (name, identifier, column of a table), never by its place or its timing, so more
mouse, other pauses and a moved button make no difference. A showing that goes through the task several times counts as several. What two or three
showings can't settle is left open here and asked by session.py; nothing is made up. The showings themselves stay as they were recorded.
"""

import re
from collections import Counter

from jarvis.demo import know
from jarvis.demo import steps as st

ALIKE = 0.75          # so much of a showing must be steps of the other for the two to be one task
SURE = 0.8            # a step this alike is that step
NEAR = 24             # points: a spot without a name this close to the other one is the same spot
PLAIN_KEYS = {48, 36, 76, 51, 117, 123, 124, 125, 126}   # tab, return, arrows...: they stand anywhere, so their order says nothing by itself
PRESSED = {"AXButton", "AXLink", "AXMenuItem", "AXMenuBarItem", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXTab", "AXDisclosureTriangle", "AXSlider", "AXSwitch"}   # nothing is typed into these: the field is one that came or was there
TYPING_GAP, MENDED_GAP = 1.0, 0.3


# ---- one showing --------------------------------------------------------------------------------------------------------------
def clean(demo: dict) -> dict:
    """What was typed as it stood in the end: letters taken back at once are left out along with the keys that took them back."""
    events, drop, region, typed = demo["events"], set(), set(), []

    def take_back(n):
        for i in typed[len(typed) - n:]:
            drop.add(i)
            drop.add(next((j for j in range(i + 1, len(events)) if events[j]["k"] == "keyup" and events[j]["c"] == events[i]["c"]), i))
        del typed[len(typed) - n:]
    for s in st.steps(events):
        inside = range(s["from"], s["to"])
        if s["do"] == "type":
            typed += [i for i in inside if events[i]["k"] == "key" and events[i]["c"] not in st.MODIFIERS]
            region.update(inside)
            continue
        codes = set(s.get("keys") or [])
        if s["do"] in ("keys", "holdkeys") and 51 in codes and codes <= {51} | st.OPTION | st.CMD:
            n = sum(events[i]["k"] == "key" and events[i]["c"] == 51 for i in inside)
            if codes & st.CMD:
                n = len(typed)
            elif codes & st.OPTION:
                text = "".join(events[i]["s"] for i in typed)
                n = len(text) - len(re.sub(r"(?:\S+\s*){0,%d}$" % n, "", text))
            if 0 < n <= len(typed):
                take_back(n)
                drop.update(i for i in inside if events[i]["k"] != "move")
                region.update(inside)
                continue
        if s["do"] != "move":
            typed = []
    if drop:  # a shift that was held for a letter now gone
        left = [i for i in range(len(events)) if i not in drop]
        for a, b in st.spans([events[i] for i in left]):
            span = [i for i in left[a:b] if events[i]["k"] != "move"]
            if span and all(i in region and events[i].get("c") in st.MODIFIERS for i in span):
                drop.update(span)
    out, back, last = [], 0.0, None
    for i, e in enumerate(events):
        if i in drop:
            continue
        gap = e["t"] - events[last]["t"] if last is not None else 0
        if last is not None and any(j in drop for j in range(last + 1, i)) and gap > MENDED_GAP:
            back += gap - MENDED_GAP
        out.append({**e, "t": round(e["t"] - back, 5)})
        last = i
    # A pause for thought in the middle of a text doesn't make two texts of it.
    now = st.steps(out)
    for a, b in zip(now, now[1:]):
        if a["do"] == b["do"] == "type" and a["e"]["w"] == b["e"]["w"] and (gap := out[b["from"]]["t"] - out[a["to"] - 1]["t"]) > TYPING_GAP:
            for e in out[b["from"]:]:
                e["t"] = round(e["t"] - gap + TYPING_GAP, 5)
    return {**demo, "events": out, "seconds": out[-1]["t"] if out else 0.0}


def read(demo: dict) -> list[dict]:
    """The steps, each with the app it is in and, for typing, the field."""
    out, field = [], {}
    for s in st.steps(demo["events"]):
        if s["do"] == "move":
            continue
        e, w = s["e"], demo["windows"][s["e"]["w"]]
        at = (e.get("x", 0), e.get("y", 0), (w["w"], w["h"]))
        if s["do"] == "click":
            a = e.get("a") or {}
            field[e["w"]] = (None if a.get("role") in PRESSED else a, at, 0)
        known, spot, tabs = field.get(e["w"], (None, at, 0))
        if s["do"] == "keys" and 48 in s["keys"]:
            field[e["w"]] = (known, spot, tabs + 1)
        elif s["do"] == "keys" and set(s["keys"]) & st.RETURN:
            field[e["w"]] = (None, spot, 0)
        out.append({"s": s, "do": s["do"], "app": w["bundle"] or w["app"], "field": (known, spot, tabs), "at": at, "a": e.get("a"),
                    "label": (known or {}).get("label", "") if s["do"] == "type" and not tabs and (known or {}).get("role") in know.CONTROLS else ""})
    return out


def _numberless(label: str) -> str:
    return re.sub(r"\d+", "#", label.lower())


def _renamed(x: str, y: str) -> bool:
    """ "Save" and "Save entry", for two controls in the same place; not when only one of them does something that is asked about."""
    p, q = set(know.plain(x).split()), set(know.plain(y).split())
    asks = lambda s: bool(st.ASK_RE.search(s) or st.YOURS_RE.search(s))
    return bool(p and q) and p != q and (p <= q or q <= p) and asks(x) == asks(y)


def _like(a: dict | None, b: dict | None, at, bt) -> float:
    """How surely the two are the same thing, or the same thing of another row."""
    here = at[2] == bt[2] and max(abs(at[0] - bt[0]), abs(at[1] - bt[1])) <= NEAR
    if not a or not b:
        return SURE if not a and not b and here else 0.0
    if a.get("id") and a.get("id") == b.get("id"):
        return 1.0
    x, y = a.get("label", ""), b.get("label", "")
    if know.opposite(x, y):
        return 0.0
    if "row" in a and "row" in b:
        return 1.0 if a.get("table", "") == b.get("table", "") and abs((a["rx"] - a["dx"]) - (b["rx"] - b["dx"])) <= 4 else 0.0  # the column begins at the same place
    alike = a["role"] == b["role"] or {a["role"], b["role"]} <= know.ROLE_LIKE
    if x and y and alike:
        if know.plain(x) == know.plain(y):
            return 1.0
        if re.search(r"\d", x) and _numberless(x) == _numberless(y) or a["role"] in know.SHOW_VALUE and a.get("near") and a.get("near") == b.get("near"):
            return 0.9
        if here and _renamed(x, y):
            return SURE
        return 0.0 if a["role"] in know.CONTROLS - {"AXLink", "AXCheckBox", "AXRadioButton"} else 0.5  # an entry of a list can be another one each time; a button or a field is itself
    if not x and not y and alike and abs(a["w"] - b["w"]) <= 4 and abs(a["h"] - b["h"]) <= 4 and (here or know._share(a.get("near") or [], b.get("near") or []) >= .5):
        return SURE
    return 0.0


def _score(p: dict, q: dict, fields=True) -> float:
    if p["do"] != q["do"] or p["app"] != q["app"]:
        return 0.0
    s, t = p["s"], q["s"]
    if p["do"] == "type":
        (a, at, n), (b, bt, m) = p["field"], q["field"]
        return 1.0 if not fields else 0.6 if a is None or b is None else 0.0 if n != m else 1.0 if _like(a, b, at, bt) >= .5 else 0.0
    if p["do"] in ("keys", "holdkeys"):
        return 1.0 if set(s["keys"]) == set(t["keys"]) else 0.0
    if p["do"] in ("click", "drag", "hold"):
        how = lambda x: (x.get("n"), x["e"]["b"], set(x.get("mods") or []))
        return _like(p["a"], q["a"], p["at"], q["at"]) if how(s) == how(t) else 0.0
    return 1.0


def _passes(demo: dict) -> list[dict]:
    """The times the task was gone through in one showing: usually one. The first may have begun with a click that the others didn't need."""
    demo = clean(demo)
    every = read(demo)
    for skip in range(min(3, len(every))):
        rest = every[skip:]
        for p in range(1, len(rest) // 2 + 1):
            if len(rest) % p or any(_score(rest[i], rest[i % p], fields=False) < SURE for i in range(p, len(rest))):
                continue
            out = [{"demo": demo, "steps": rest[i:i + p]} for i in range(0, len(rest), p)]
            if any(_changes([x["steps"][i] for x in out]) for i in range(p)):
                return out
            return [{"demo": demo, "steps": every}]
    return [{"demo": demo, "steps": every}]


def _changes(column: list[dict]) -> bool:
    """Something about that step was different from time to time."""
    if column[0]["do"] == "type":
        return len({p["s"]["text"] for p in column}) > 1
    return any(len({(p["a"] or {}).get(k) for p in column}) > 1 for k in ("row", "nth", "label"))


# ---- several, side by side ----------------------------------------------------------------------------------------------------------
def _lay(columns: list[list], steps: list[dict]) -> tuple[list[list], int]:
    """Edit distance over steps: the new pass put under the columns there are, with new columns where it did something they don't have."""
    n, m, have = len(columns), len(steps), len(columns[0]) if columns else 0
    score = [[max(_score(p, q) for p in c if p) for q in steps] for c in columns]
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + score[i][j] if score[i][j] >= .5 else 0)
    out, i, j, met = [], 0, 0, 0
    while i < n or j < m:
        if i < n and j < m and score[i][j] >= .5 and best[i][j] == best[i + 1][j + 1] + score[i][j]:
            out.append(columns[i] + [steps[j]])
            i, j, met = i + 1, j + 1, met + 1
        elif j >= m or i < n and best[i][j] == best[i + 1][j]:
            out.append(columns[i] + [None])
            i += 1
        else:
            out.append([None] * have + [steps[j]])
            j += 1
    return out, met


def _telling(p: dict) -> bool:
    return p["do"] == "click" or p["do"] == "type" and p["field"][0] is not None or p["do"] == "keys" and not set(p["s"]["keys"]) <= PLAIN_KEYS


def _same_thing(a: dict, b: dict) -> bool:
    """That very row or item, wherever it stands now: what tells it from the others there is the same."""
    return bool(a.get("own")) and a.get("own") == b.get("own") and know.plain(a.get("label", "")) == know.plain(b.get("label", ""))


def _further(numbers: list[int]) -> int | None:
    """How much further each time; 0 the same, None no pattern."""
    apart = {b - a for a, b in zip(numbers, numbers[1:])}
    return apart.pop() if len(apart) == 1 else None if apart else 0


def learn(showings: list[dict], known: dict | None = None, once=False) -> dict:
    """{"fit": "one" (gone through once), "same", "different" (not one task) or "order" (the same steps in another order), "demo"}.
    The demo is one round of the task; its "learned" says what changes and how. known: earlier answers. once: also of what was gone through once."""
    passes = [p for d in showings for p in _passes(d)]
    columns = [[p] for p in passes[0]["steps"]]
    for one in passes[1:]:
        had = sum(all(c) for c in columns)
        columns, met = _lay(columns, one["steps"])
        left, new = [c for c in columns if c[-1] is None], [c[-1] for c in columns if not any(c[:-1])]
        if met and any(_telling(q) and any(p and _score(p, q) >= SURE for p in c) for c in left for q in new):
            return {"fit": "order", "demo": None}
        whole = met in (had, len(one["steps"]))  # all of one of them is in the other: then half of that is enough
        # Some text and a Return are in every task: with steps missing on one side, one that tells the task must be in both.
        told = met == had == len(one["steps"]) or any(c[-1] and _telling(c[-1]) and any(p and _score(p, c[-1]) >= SURE for p in c[:-1]) for c in columns)
        if not told or met < (0.5 if whole and met > 1 else ALIKE) * max(had, len(one["steps"])):
            return {"fit": "different", "demo": None}
    n = len(passes)
    if n == 1 and not once:
        return {"fit": "one", "demo": None}
    slips = [c for before, c in zip(columns, columns[1:]) if _slip(before, c)]
    slipped = {k for c in slips for k in range(n) if c[k]}
    columns = [c for c in columns if not any(c is s for s in slips)]
    base = max(range(n), key=lambda k: (k not in slipped, sum(c[k] is not None for c in columns), k))
    return {"fit": "same", "demo": _merged(showings, passes, columns, base, known or {})}


def _slip(before: list, column: list) -> bool:
    """The click before it made once more, in fewer than half of the showings: an impatient hand, not a step. Not for a switch, which the second click turns back."""
    there = [(p, q) for p, q in zip(before, column) if q]
    return 2 * len(there) < len(column) and all(p and q["do"] == "click" and (q["a"] or {}).get("role") not in know.TOGGLES and _score(p, q) >= SURE and
                                                (p["a"] or {}).get("row") == (q["a"] or {}).get("row") for p, q in there)


POPUP_RE = re.compile(r"\W*(?:not now|no,? thanks|maybe later|remind me later|got it|dismiss|skip (?:the )?(?:tour|intro|tip)|(?:close|hide|dismiss) (?:the )?(?:tip|hint|banner|ad|pop-?up|message|notice)|"
                      r"(?:accept|allow|reject|decline)(?: all)? cookies)\W*", re.I)   # what only answers something that came up by itself


def _merged(showings, passes, columns, base, known) -> dict:
    n, demo = len(passes), passes[base]["demo"]
    events, names, changing, moves, still, marks = [dict(e) for e in demo["events"]], Counter(), {}, [], [], []
    for c, column in enumerate(columns):
        there, mark = [p for p in column if p], {"col": c}
        if len(there) < n:
            together = c and [bool(x) for x in columns[c - 1]] == [bool(x) for x in column]  # steps that come and go together are one thing
            mark["maybe"] = marks[-1]["maybe"] if together else c + 1
        a, do, texts, sort = [x["a"] or {} for x in there], there[0]["do"], [], ""
        rows = [x.get("row") for x in a]
        same = any(_same_thing(x, y) for x, y in zip(a, a[1:]))
        if do == "type":
            sort, texts = "text", [x["s"]["text"] for x in there]
        elif do == "click" and None not in rows:
            if same or len(set(rows)) == 1:
                still.append(c)
            else:
                moves.append(_further(rows) if len(there) == n else None)
        elif do == "click" and len({know.plain(x.get("label", "")) for x in a}) > 1 and not all((_renamed(x.get("label", ""), y.get("label", "")) or know.counted(x.get("label", ""), y.get("label", ""))) and max(abs(p["at"][i] - q["at"][i]) for i in (0, 1)) <= NEAR
                                                                                                     for p, q, x, y in zip(there, there[1:], a, a[1:]) if know.plain(x.get("label", "")) != know.plain(y.get("label", ""))):
            sort, texts = "label", [x.get("label", "") for x in a]
        elif do == "click" and not same and None not in (nth := [x.get("nth") for x in a]) and len(set(nth)) > 1:
            sort, texts = "nth", nth
        if sort:
            name = there[0]["label"] or f"step {c + 1}"
            names[name] += 1
            name += f" {names[name]}" * (names[name] > 1)
            changing[name] = {"kind": sort, "texts": texts, "label": there[0]["label"]}
            mark["var"] = name
        marks.append(mark)
        if p := column[base]:
            for e in events[p["s"]["from"]:p["s"]["to"]]:
                e.update(mark)
    mine = [c[base]["s"] for c in columns if c[base]]
    events = st.tidy(events[mine[0]["from"]:mine[-1]["to"]])
    out = {**demo, "events": events, "seconds": events[-1]["t"]}
    from jarvis.demo.session import cut
    for c, column in enumerate(columns):  # what was done only in the others
        if column[base] is None:
            k = next(k for k in range(n) if column[k])
            theirs, s = passes[k]["demo"], column[k]["s"]
            put = st.tidy([{**e, **marks[c]} for e in theirs["events"][s["from"]:s["to"]]])
            at = next((i for i, e in enumerate(out["events"]) if e["col"] > c), len(out["events"]))
            out = cut(out, {"from": at, "to": at}, {**theirs, "events": put, "seconds": put[-1]["t"]})
    for e in out["events"]:
        if moves and e["col"] in still and "row" in (e.get("a") or {}):  # this one stays where it is while the others go down
            e["a"] = {k: v for k, v in e["a"].items() if k != "row"}
        del e["col"]
    for g, its in open_steps(out).items():
        dialog = its[0]["do"] == "click" and (out["windows"][its[0]["e"]["w"]].get("dialog") or len(its) == 1 and POPUP_RE.fullmatch((its[0]["e"].get("a") or {}).get("label", "")))
        if said := (known.get("optional") or {}).get(st.words(its[0], out)) or ("there" if dialog else ""):
            out = settle(out, g, said)
    out["learned"] = {"n": n, "next": n - base, "rows": bool(moves), "by": 0 if not moves else moves[0] if len(set(moves)) == 1 else None, "vars": changing}
    if len(showings) > 1:
        out["showings"] = showings
    return out


def settle(demo: dict, group: int, how: str) -> dict:
    """What was done only sometimes: "always", "there" (when what it is done to is there) or "never"."""
    from jarvis.demo.session import cut
    if how == "never":
        while s := next((s for s in st.steps(demo["events"]) if demo["events"][s["from"]].get("maybe") == group), None):
            demo = cut(demo, s)
        return demo
    events = []
    for e in demo["events"]:
        mine = e.get("maybe") == group
        events.append({k: v for k, v in e.items() if not (mine and k == "maybe")} | ({"opt": group} if mine and how == "there" else {}))
    return {**demo, "events": events}


def open_steps(demo: dict) -> dict[int, list[dict]]:
    """The steps nobody knows yet when to do: {group: its steps}."""
    out: dict = {}
    for s in st.steps(demo["events"]):
        if s["do"] != "move" and (g := s["e"].get("maybe")):
            out.setdefault(g, []).append(s)
    return out
