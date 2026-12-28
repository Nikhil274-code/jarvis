"""From what happened to what Jarvis may learn from it: sorting, the review, taking back, and whether it helps.

    captured   every request and every complaint about it (jarvis/experience.py), private words cut out
    sorted     what kind of correction it was (the model, jarvis/learned.py), and what can't teach anything (code, experience.nothing_in_it)
    reviewed   by the user, in batches: like with like, contradictions first (this file; the window is jarvis/ui/review.py)
    used       a few verified lessons that fit, with a request that is like them (learned.note, taught.note); never the whole list
    trained on only what was approved, only when the user asks for it (experience.export), never by itself

    .venv/bin/python -m jarvis.learning                 # how much there is, and whether it helps
    .venv/bin/python -m jarvis.learning review          # in the terminal; the same in a window: python -m jarvis.ui.review
    .venv/bin/python -m jarvis.learning undo            # take back the last review step
    .venv/bin/python -m jarvis.learning forget WORDS    # delete everything with these words, for good
"""

import json
import re
import sys
import uuid
from datetime import datetime

from jarvis import experience, learned, taught


def _calls(calls: list[dict]) -> str:
    return json.dumps([[c["tool"], c["args"]] for c in calls], sort_keys=True, ensure_ascii=False)


def in_words(calls: list[dict]) -> str:
    """ "open app: Notes", for somebody who doesn't know the tools."""
    def one(c):
        args = ", ".join(str(v) if isinstance(v, (str, int, float)) and not isinstance(v, bool) else f"{k}" for k, v in c["args"].items() if v not in ("", None, False, []))
        return c["tool"].replace("_", " ") + (f": {args}" if args else "")
    return ", then ".join(one(c) for c in calls) or "answered in words"


def groups() -> list[dict]:
    """What waits for the user, like with like, contradictions first: {"key", "title", "conflict", "rows": [{"ids", "said", "did", "why", "times"}]}."""
    waiting = []
    for e in experience.load():
        state, lesson = experience.standing(e)
        if state == "review":
            waiting.append((e, lesson))
    family = experience.families([lesson["request"] for _, lesson in waiting])
    rows: dict[tuple, dict] = {}
    for e, lesson in waiting:  # the same words with the same result are one line, however often it happened
        row = rows.setdefault((experience._key(lesson["request"]), _calls(lesson["calls"])), {
            "ids": [], "said": lesson["request"], "did": in_words(lesson["calls"]), "calls": lesson["calls"], "why": experience.eligibility(e)[1][0],
            "family": family[lesson["request"]], "corrected": any(v["kind"] in ("corrected", "said again", "told it was wrong") for v in e["verdicts"])})
        row["ids"].append(e["id"])
    done: dict[str, set] = {}
    for row in rows.values():
        done.setdefault(row["family"], set()).add(_calls(row["calls"]))
    out: dict[str, dict] = {}
    for row in rows.values():
        conflict = len(done[row["family"]]) > 1 and len({experience._key(r["said"]) for r in rows.values() if r["family"] == row["family"]}) == 1
        tool = row["calls"][0]["tool"] if row["calls"] else "words"
        key = "conflict:" + row["family"] if conflict else "corrected" if row["corrected"] else tool
        title = f"Two different answers to “{row['said']}”" if conflict else "Things you put right" if row["corrected"] else tool.replace("_", " ").capitalize()
        group = out.setdefault(key, {"key": key, "title": title, "conflict": conflict, "rows": []})
        group["rows"].append({k: row[k] for k in ("ids", "said", "did", "why")} | {"times": len(row["ids"])})
    for e in learned.every():
        if (e.get("off") or "") == learned.DOUBTED:
            group = out.setdefault("doubted", {"key": "doubted", "title": "Lessons that led to something you corrected", "conflict": True, "rows": []})
            group["rows"].append({"ids": ["lesson:" + e["id"]], "said": e["said"], "did": in_words([e]), "why": e["off"], "times": e.get("against", 1)})
    return sorted(out.values(), key=lambda g: (not g["conflict"], g["key"] != "corrected", -sum(r["times"] for r in g["rows"])))


def _new_batch() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S%f") + uuid.uuid4().hex[:4]  # the time first: the last one is the greatest


def _lasting(said: str, calls: list[dict]) -> bool:
    """Whether an approved request is worth showing the model with others like it: it means the same every time, and nothing was cut out of it."""
    return len(calls) == 1 and taught.teachable(said) and not re.search(r"<text>|<person>", said + _calls(calls))


def decide(ids: list[str], answer: str, means: str = "") -> str:
    """answer: "right", "wrong", "meant" (with what it should have been, in their words) or "forget". Returns the batch, for undo ("" after forget)."""
    if answer not in ("right", "wrong", "meant", "forget") or answer == "meant" and not means.strip():
        raise ValueError(f"not an answer: {answer!r}")
    lessons = {i.removeprefix("lesson:") for i in ids if i.startswith("lesson:")}
    rows = {e["id"]: e for e in experience.load() if e["id"] in ids}
    if answer == "forget":
        experience.forget_ids(set(rows))
        with learned.writing(learned.PATH):
            learned.save([e for e in learned.every() if e.get("id") not in lessons])
        return ""
    batch, now = _new_batch(), datetime.now().isoformat(timespec="seconds")
    known = {_calls([e]) + e["said"].lower() for e in learned.load()}
    for e in rows.values():
        _, lesson = experience.standing(e)
        entry = {"v": experience.VERSION, "type": "verdict", "of": e["id"], "time": now, "by": "user", "batch": batch}
        if answer == "right":
            experience._append({**entry, "kind": "approved"})
            said, calls = (lesson or e)["request"], (lesson or e)["calls"]
            if calls and _lasting(said, calls) and _calls(calls) + said.lower() not in known:
                learned.record(said, calls[0]["tool"], calls[0]["args"], batch=batch, by="review")
                known.add(_calls(calls) + said.lower())
        else:
            experience._append({**entry, "kind": "rejected"} | ({"means": means.strip()} if answer == "meant" and not experience.private(means) else {}))
    if answer == "meant":
        for said in {e["request"] for e in rows.values()}:
            if taught.teachable(said) and "<" not in said:
                taught.save(said, means=means, batch=batch)
    if lessons:
        with learned.writing(learned.PATH):
            every = learned.every()
            for e in every:
                if e.get("id") in lessons:
                    if answer == "right":
                        e.pop("off", None)
                    else:
                        e["off"] = "you said it was wrong"
            learned.save(every)
        if answer == "meant":
            for said in {e["said"] for e in every if e.get("id") in lessons}:
                taught.save(said, means=means, batch=batch)
    return batch


def last_batch() -> str:
    batches = []
    for path in experience.FOLDER.glob("*.jsonl"):
        lines = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
        undone = {e["batch"] for e in lines if e.get("type") == "undo"}
        batches += [e["batch"] for e in lines if e.get("type") == "verdict" and e.get("batch") and e["batch"] not in undone]
    return max(batches, default="")


def undo(batch: str = "") -> bool:
    """Takes back one review step, the last one unless said otherwise."""
    if not (batch := batch or last_batch()):
        return False
    experience._append({"v": experience.VERSION, "type": "undo", "batch": batch, "time": datetime.now().isoformat(timespec="seconds")})
    learned.undo(batch)
    taught.undo(batch)
    return True


def forget(words: str) -> int:
    """From every file lessons come from."""
    from jarvis import corrections, day_log
    gone = experience.forget(words) + day_log.forget_in(corrections.PATH, words)
    for file in (learned.PATH, taught.PATH):
        with learned.writing(file):
            gone += day_log.forget_in(file, words)
    return gone


def measure() -> dict:
    """Does being corrected help? For each lesson: the requests like it that came later, and how many of those went wrong again."""
    rows = [(e, datetime.fromisoformat(e["time"])) for e in experience.load()]
    complained = lambda e: any(v["kind"] in ("corrected", "said again", "told it was wrong", "rejected") for v in e["verdicts"])
    later = again = 0
    for lesson in learned.every() + taught.load():
        since = datetime.strptime(lesson["when"], "%Y-%m-%d %H:%M")
        for e, at in rows:
            if at > since and (at - since).total_seconds() > learned.CORRECTION_SECONDS and learned.alike(e["request"], lesson["said"]) >= learned.MIN_SIMILARITY:
                later += 1
                again += complained(e)
    return {"requests": len(rows), "complaints": sum(complained(e) for e, _ in rows), "like_a_lesson_later": later, "wrong_again": again,
            "used": sum(e.get("used", 0) for e in learned.every()), "against": sum(e.get("against", 0) for e in learned.every())}


def stats() -> str:
    rows = experience.load()
    states = [experience.standing(e)[0] for e in rows]
    reasons: dict[str, int] = {}
    for e, s in zip(rows, states):
        if s == "no":
            why = experience.eligibility(e)[1][0]
            reasons[why] = reasons.get(why, 0) + 1
    train, test = experience.examples()
    waiting, m = groups(), measure()
    return "\n".join([
        f"{len(rows)} requests kept: {states.count('proven')} approved, {states.count('review')} waiting in {len(waiting)} groups ({sum(len(g['rows']) for g in waiting)} lines), "
        f"{states.count('no')} with nothing to learn from.",
        *(f"  {n} × {why}" for why, n in sorted(reasons.items(), key=lambda x: -x[1])),
        f"Approved, each counted once: {len(train)} to train on, {len(test)} held out for testing.",
        f"Lessons in use: {len(learned.load())} corrections, {len(taught.load())} taught; switched off: {sum(bool(e.get('off')) for e in learned.every())}.",
        f"Lessons were used {m['used']} times and led to a complaint {m['against']} times. Later requests like a lesson: {m['like_a_lesson_later']}, wrong again: {m['wrong_again']}."])


def review():
    """In the terminal: a group at a time."""
    for g in groups():
        print(f"\n{g['title']}")
        for i, r in enumerate(g["rows"], 1):
            print(f"  {i}. “{r['said']}” -> {r['did']}" + (f"  ({r['times']} times)" if r["times"] > 1 else ""))
        answer = input("All right [y], all wrong [n], only some right [numbers], forget them [f], skip [Enter], stop [q]: ").strip().lower()
        ids = lambda rows: [i for r in rows for i in r["ids"]]
        if answer == "q":
            return
        if answer in ("y", "n", "f"):
            decide(ids(g["rows"]), {"y": "right", "n": "wrong", "f": "forget"}[answer])
        elif picked := {int(n) for n in re.findall(r"\d+", answer)}:
            decide(ids([r for i, r in enumerate(g["rows"], 1) if i in picked]), "right")
            decide(ids([r for i, r in enumerate(g["rows"], 1) if i not in picked]), "wrong")


if __name__ == "__main__":
    command, rest = (sys.argv[1] if len(sys.argv) > 1 else "stats"), sys.argv[2:]
    if command == "review":
        review()
    elif command == "undo":
        print("Taken back." if undo() else "There's nothing to take back.")
    elif command == "forget" and rest:
        print(f"Forgot {forget(' '.join(rest))} records.")
    else:
        print(stats())
