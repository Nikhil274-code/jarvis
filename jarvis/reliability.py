"""How Jarvis does on real requests, from what it already keeps: the day logs (every request, the tools it
used and what each returned) and data/corrections.jsonl ("no, I meant", said again, stopped mid-reply).

    python -m jarvis.reliability            # the last 7 days
    python -m jarvis.reliability --days 30
    python -m jarvis.reliability --since 2026-12-12   # only after a fix, so failures it fixed don't count

A request counts as:
  failed     a tool it used returned an error (a failed check after an action included)
  declined   the user said no to the question before an action
  corrected  it worked as far as Jarvis could tell, but the user said it again, said "no, I meant",
             or stopped the reply: most often the wrong tool or the wrong answer
  worked     none of those
Requests answered in words alone are counted separately: whether those were right can't be told from the log.
"""

import argparse
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from jarvis.config import ROOT

DAYS_DIR = ROOT / "data" / "days"
CORRECTIONS = ROOT / "data" / "corrections.jsonl"
SPOKE_UP = "(Jarvis spoke up on its own.)"  # briefings and reminders, not requests


def _lines(path: Path) -> list[dict]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        try:
            out.append(json.loads(line))
        except ValueError:
            print(f"(skipping unreadable line {n} of {path.name})")
    return out


def outcome(actions: list[dict]) -> str:
    if any(a.get("status") in ("failed", "partial", "blocked") for a in actions):
        return "failed"
    if any(a.get("status") == "declined" for a in actions):
        return "declined"
    results = [a.get("result", "") for a in actions]
    if any(r.startswith("Error") for r in results):
        return "failed"
    if any(r.startswith("The user declined") for r in results):
        return "declined"
    if any(a.get("status") == "unverified" for a in actions):
        return "unverified"
    return "worked"


def load(days: int, today: date | None = None, since: date | None = None) -> list[dict]:
    """Requests from the last `days` days, oldest first: {"day", "time", "you", "jarvis", "tools", "outcome",
    "error", "corrected"}."""
    today = today or date.today()
    first = since or today - timedelta(days=days - 1)
    requests = []
    for path in sorted(DAYS_DIR.glob("*.jsonl")):
        try:
            day = date.fromisoformat(path.stem)
        except ValueError:
            continue
        if not first <= day <= today:
            continue
        for e in _lines(path):
            if e.get("you", "").strip() in ("", SPOKE_UP):
                continue
            actions = e.get("actions") or []
            errors = [a["result"] for a in actions if a.get("result", "").startswith("Error")]
            requests.append({"day": day, "time": e.get("time", ""), "you": e["you"].strip(),
                             "jarvis": e.get("jarvis", ""), "tools": [a["tool"] for a in actions],
                             "outcome": outcome(actions) if actions else "words", "error": errors[0] if errors else "",
                             "corrected": ""})
    _mark_corrections(requests, first)
    return requests


def _mark_corrections(requests: list[dict], first: date):
    if not CORRECTIONS.exists():
        return
    by_text = defaultdict(list)
    for r in requests:
        by_text[(r["day"], r["you"].lower())].append(r)
    for c in _lines(CORRECTIONS):
        try:
            when = datetime.strptime(c["time"], "%Y-%m-%d %H:%M")
        except (KeyError, ValueError):
            continue
        if when.date() < first or not c.get("request", "").strip():
            continue
        # The request it's about: the latest with the same words on that day, at or before the correction.
        same = [r for r in by_text.get((when.date(), c["request"].strip().lower()), []) if r["time"] <= f"{when:%H:%M}"]
        if same:
            same[-1]["corrected"] = c["kind"] + (f": {c['said']}" if c.get("said") else "")


def _pct(n: int, total: int) -> str:
    return f"{round(100 * n / total)}%" if total else "-"


def report(requests: list[dict], days: int) -> str:
    if not requests:
        return "No requests in the day logs for that time."
    used = [r for r in requests if r["outcome"] != "words"]
    words = len(requests) - len(used)
    counts = Counter("corrected" if r["outcome"] == "worked" and r["corrected"] else r["outcome"] for r in used)
    words_corrected = sum(1 for r in requests if r["outcome"] == "words" and r["corrected"])
    out = [f"Jarvis on real requests, {requests[0]['day']} to {requests[-1]['day']}",
           f"{len(requests)} requests: {len(used)} used a tool, {words} answered in words "
           f"({words_corrected} of those corrected afterwards).",
           f"With a tool: worked {counts['worked']} ({_pct(counts['worked'], len(used))}), "
           f"failed {counts['failed']} ({_pct(counts['failed'], len(used))}), "
           f"corrected {counts['corrected']} ({_pct(counts['corrected'], len(used))}), declined {counts['declined']}, "
           f"unverified {counts['unverified']}.",
           ""]

    # Per tool: a request with two tools counts for both, so the columns don't add up to the totals above.
    per = defaultdict(Counter)
    for r in used:
        kind = "corrected" if r["outcome"] == "worked" and r["corrected"] else r["outcome"]
        for t in set(r["tools"]):
            per[t]["uses"] += 1
            per[t][kind] += 1
    worst = sorted(per.items(), key=lambda kv: (-(kv[1]["failed"] + kv[1]["corrected"]), -kv[1]["uses"]))
    out.append(f"{'tool':<24}{'uses':>6}{'failed':>8}{'corrected':>11}{'declined':>10}")
    for name, c in worst[:15]:
        out.append(f"{name:<24}{c['uses']:>6}{c['failed']:>8}{c['corrected']:>11}{c['declined']:>10}")

    errors = Counter((t, r["error"][:90]) for r in used if r["error"] for t in r["tools"][:1])
    if errors:
        out += ["", "Most common errors:"]
        out += [f"  {n}x {tool}: {text}" for (tool, text), n in errors.most_common(8)]

    corrected = [r for r in requests if r["corrected"]][-10:]
    if corrected:
        out += ["", "Latest corrected requests:"]
        for r in corrected:
            via = ", ".join(r["tools"]) or "words"
            out.append(f"  {r['day']} {r['time']}  \"{r['you'][:70]}\" -> {via} -> {r['corrected'][:80]}")
    return "\n".join(out)


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description="How Jarvis does on real requests.")
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--since", type=date.fromisoformat, help="first day to count, YYYY-MM-DD (overrides --days)")
    args = parser.parse_args(argv)
    if args.days < 1:
        parser.error("--days must be 1 or more")
    print(report(load(args.days, since=args.since), args.days))


if __name__ == "__main__":
    main()
