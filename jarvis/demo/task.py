"""What was shown as a task and not only as movements: what stays the same, what changes, and what "again" would mean. Worked out once, from the
steps alone, when the showing ends. It is a reading laid beside the recording; the recording itself is never changed by it.

It claims only what was seen. Going down the rows is taken for the plan when the user went down them, twice or more; from one row nobody can
know, so that is asked. Text that was different each time has a source that can't be seen, so that is asked as well.
"""

from jarvis.demo import steps as st

C, V, X, Z = 8, 9, 7, 6
PACE = (0.02, 0.12)   # seconds from one letter of a value to the next: as it was typed, within these
SLOW = 3.0      # seconds: a wait this long before a step was either needed or a moment's thought


def _sign(s: dict) -> tuple:
    """What a step is, without the row it was in or the words typed."""
    e = s["e"]
    a = e.get("a") or {}
    if s["do"] in ("keys", "holdkeys"):
        return s["do"], tuple(sorted(s["keys"])), e["w"]
    if s["do"] == "type":
        return "type", e["w"]
    if "row" in a:
        return s["do"], e["w"], "row", a.get("table", ""), round(a["rx"] / 8), e.get("b"), s.get("n")
    if s["do"] in ("click", "drag", "hold"):
        return s["do"], e["w"], a.get("role"), a.get("label"), e.get("b"), s.get("n"), None if a.get("label") else (round(e["x"] / 8), round(e["y"] / 8))
    return s["do"], e["w"]


def _row(s: dict):
    return (s["e"].get("a") or {}).get("row") if s["e"]["k"] == "down" else None


def rounds(demo: dict) -> dict | None:
    """{"n", "steps", "by", "typed"} when they went through the same thing several times: by = how many rows further each time."""
    listed = [s for s in st.steps(demo["events"]) if s["do"] != "move"]
    signs = [_sign(s) for s in listed]
    for p in range(1, len(listed) // 2 + 1):
        if len(listed) % p or any(signs[i] != signs[i % p] for i in range(len(signs))):
            continue
        n, moves, typed = len(listed) // p, set(), []
        for i in range(p):
            here = [listed[i + p * k] for k in range(n)]
            if _row(here[0]) is not None:
                moves |= {_row(b) - _row(a) for a, b in zip(here, here[1:])}
            if here[0]["do"] == "type" and len({s["text"] for s in here}) > 1:
                typed.append([s["text"] for s in here])
        if len(moves) > 1:
            return None
        by = moves.pop() if moves else 0
        if p == 1 and not by and not typed:
            return None  # one thing pressed several times is just that
        return {"n": n, "steps": p, "by": by, "typed": typed, "to": listed[p - 1]["to"]}
    return None


def understand(demo: dict) -> dict:
    listed = [s for s in st.steps(demo["events"]) if s["do"] != "move"]
    ws, found, learned = demo["windows"], rounds(demo), demo.get("learned") or {}
    place = lambda e: ws[e["w"]].get("title") or ws[e["w"]]["app"]
    source = target = ""
    last = None
    for s in listed:
        if s["do"] == "click":
            last = (s["e"].get("a") or {}).get("label") or ""
        if s["do"] == "keys" and set(s["keys"]) & st.CMD:
            if set(s["keys"]) & {C, X} and not source:
                source = place(s["e"])
            elif V in s["keys"] and source:
                target = place(s["e"]) + (f", {last}" if last else "")
    slips = [i for i, s in enumerate(listed, 1) if s["do"] == "keys" and (set(s["keys"]) & st.CMD and Z in s["keys"] or set(s["keys"]) <= {51})]
    slow = [i for i, (a, b) in enumerate(zip(listed, listed[1:]), 2) if demo["events"][b["from"]]["t"] - demo["events"][a["to"] - 1]["t"] > SLOW]
    in_rows = any(_row(s) is not None for s in listed)
    kinds = [d for _, d, _ in st.dangers(demo)]
    changes = [[str(t) for t in v["texts"]] for v in varying(demo).values()] if learned else (found or {}).get("typed") or []
    by = learned.get("by", 0) if learned.get("rows") else found["by"] if found else 0
    times = learned.get("n") or (found["n"] if found else 1)
    # One entry a step: which events of the recording it is, what it means, and what decides whether and how it is done.
    each = [{"events": [s["from"], s["to"]], "means": st.words(s, demo), "in": place(s["e"]), "value": s["e"].get("var", "") if s["e"].get("var") in varying(demo) else "",
             "when": "only when it's there" if s["e"].get("opt") else "not clear" if s["e"].get("maybe") else "",
             "checked": "read back" if s["do"] == "type" else "found by its name" if (s["e"].get("a") or {}).get("label") else "", "needs": st.danger(s, demo)} for s in listed]
    return {"apps": list(dict.fromkeys(w["app"] for w in ws)), "steps": each,
            "app": demo["app"]["name"], "document": ws[0].get("title", ""), "from": source, "to": target,
            "same": [s["text"] for s in listed if s["do"] == "type" and not changes], "changes": changes,
            "each_time": "the next row" if by == 1 else f"{by:+d} rows" if by else "not clear" if in_rows else "the same", "why": f"shown for {times} rows" if by else "",
            "shown_rounds": times, "steps_a_round": found["steps"] if found else len(listed), "slips": slips, "waits": slow,
            "needs": "yours" if "yours" in kinds else "ask" if "ask" in kinds else ""}


def lines(task: dict) -> list[str]:
    """For the list of the steps on the screen."""
    out = []
    if task["from"] and task["to"]:
        out.append(f"Takes from {task['from']}, puts into {task['to']}.")
    if task["each_time"] == "the next row":
        out.append(f"Each time the next row ({task['why']}).")
    elif task["why"]:
        out.append(f"Each time {task['each_time']} ({task['why']}).")
    elif task["each_time"] == "not clear":
        out.append("It is in a list: the next row each time, or the same one? I'll ask.")
    if task["changes"]:
        out.append("What is typed was different each time: " + "; ".join(", ".join(c[:3]) for c in task["changes"][:2]))
    if task["slips"]:
        out.append(f"Step{'s' * (len(task['slips']) > 1)} {', '.join(map(str, task['slips'][:5]))} may only have put something right. Say leave it out if so.")
    return out


def places(demo: dict) -> dict:
    """{name: {"kind", "texts", "label"}} of what can have another value each round, as far as its step is still there."""
    there = {e.get("var") for e in demo["events"]}
    return {k: v for k, v in (demo.get("learned") or {}).get("vars", {}).items() if k in there}


def varying(demo: dict) -> dict:
    """Those that were different from time to time."""
    return {k: v for k, v in places(demo).items() if len(set(map(str, v["texts"]))) > 1}


def compile(demo: dict, names) -> tuple[dict, dict[str, int]]:
    """For the player: each of these gets a value of its own every round, put in at the event given back for it."""
    events, at, back = [], {}, 0.0
    for s in st.steps(demo["events"]):
        name, inside = demo["events"][s["from"]].get("var"), demo["events"][s["from"]:s["to"]]
        if name in names and s["do"] == "type":
            keys = [e for e in inside if e["k"] == "key"]
            took = inside[-1]["t"] - keys[0]["t"]
            at[name] = len(events)
            events.append({"t": round(keys[0]["t"] - back, 5), "k": "fill", "w": s["e"]["w"], "s": "", "name": name if not name.startswith("step ") else "value",
                           "pace": round(min(max(took / len(keys), PACE[0]), PACE[1]), 3), **{k: s["e"][k] for k in ("o", "opt", "maybe") if k in s["e"]}})
            back += took
            continue
        for e in inside:
            if name in names and e["k"] == "down":
                at.setdefault(name, len(events))
            events.append({**e, "t": round(e["t"] - back, 5)})
    kept = {k: v for k, v in demo.items() if k not in ("learned", "showings")}
    return {**kept, "events": events, "seconds": events[-1]["t"]}, at
