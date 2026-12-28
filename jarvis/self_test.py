"""Nightly self-test: replays the questions you've asked (from the day logs) and checks Jarvis still
handles each the same way, so a change to a shortcut, the prompt or a tool that breaks something
you really say shows up the next morning instead of mid-request.

Only the first decision is replayed (a shortcut, a code path, or which tool the model picks, or that it
answers itself). Nothing is run: no app opens, nothing is searched, nothing is spoken.

    data/selftest/cases.jsonl   one line per distinct question: when it was asked, what happened live,
                                and the baseline (what the first replay chose)
    logs/selftest/DATE.txt      each night's report; a one-line summary also goes to jarvis.log

Runs inside Jarvis (macOS won't let a separate night job open the Desktop folder), between
START_HOUR and END_HOUR, once a night, only on the charger and while no one is talking to Jarvis.

    uv run python -m jarvis.self_test --accept    makes last night's choices the new baselines
                                                  (after a change that was meant to alter them)
"""

import json
import re
import subprocess
import sys
import threading
import time
from datetime import date, datetime

from jarvis.config import ROOT

DIR = ROOT / "data" / "selftest"
CASES = DIR / "cases.jsonl"
LAST_RUN = DIR / "last_run.txt"
REPORTS = ROOT / "logs" / "selftest"
DAYS = ROOT / "data" / "days"
START_HOUR, END_HOUR = 3, 6
MAX_CASES = 150  # ~2 s each: about 5 minutes a night
CHECK_EVERY_SECONDS = 600


def on_charger() -> bool:
    try:
        return "AC Power" in subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True,
                                            timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return False


def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9']+", text.lower()))


def _load() -> list[dict]:
    if not CASES.exists():
        return []
    return [json.loads(line) for line in CASES.read_text().splitlines() if line.strip()]


def _save(cases: list[dict]):
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = CASES.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in cases))
    tmp.replace(CASES)


def add_case(question: str, choice: str):
    """A lesson just taught (jarvis/taught.py): replayed every night from now on against what it should do."""
    cases = [c for c in _load() if _key(c["q"]) != _key(question)]
    _save(cases + [{"q": question, "when": datetime.now().strftime("%Y-%m-%d %H:%M"), "live": choice, "baseline": choice, "last": choice}])


def collect(cases: list[dict]) -> list[dict]:
    """Adds questions from the day logs before today that aren't cases yet; keeps the newest MAX_CASES."""
    seen = {_key(c["q"]) for c in cases}
    today = date.today().isoformat()
    for path in sorted(DAYS.glob("*.jsonl")):
        if path.stem >= today:
            continue
        for line in path.read_text().splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            q = (e.get("you") or "").strip()
            # "(Jarvis gave the daily briefing...)" and similar notes aren't things you said.
            if not q or q.startswith("(") or _key(q) in seen or len(_key(q).split()) < 2:
                continue
            seen.add(_key(q))
            actions = e.get("actions") or []
            cases.append({"q": q, "when": f"{path.stem} {e.get('time', '12:00')}",
                          "live": actions[0]["tool"] if actions else "answer", "baseline": None})
    return cases[-MAX_CASES:]


def run(agent, lock: threading.Lock | None = None, should_stop=lambda: False) -> str:
    """Replays every case; returns the report. lock is held for one question at a time, so a request
    that arrives meanwhile waits for at most that one (~2 s)."""
    cases = collect(_load())
    started, results = time.monotonic(), []
    for case in cases:
        if should_stop():
            break
        when = datetime.strptime(case["when"], "%Y-%m-%d %H:%M")
        try:
            if lock:
                with lock:
                    source, choice = agent.first_step(case["q"], when)
            else:
                source, choice = agent.first_step(case["q"], when)
        except Exception as e:  # one broken case is itself worth reporting; the rest still run
            source, choice = "error", f"error: {e}"
        case["last"] = choice
        if case["baseline"] is None:
            case["baseline"] = choice
            case["new"] = True
        results.append((case, source, choice))
    report = _report(results, len(cases), time.monotonic() - started) + "\n" + health()[0]
    for case in cases:
        case.pop("new", None)
    _save(cases)
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / f"{date.today().isoformat()}.txt").write_text(report)
    return report


def _report(results: list, total: int, seconds: float) -> str:
    changed = [(c, s, ch) for c, s, ch in results if not c.get("new") and ch != c["baseline"]]
    new = [(c, s, ch) for c, s, ch in results if c.get("new")]
    # The replay has no conversation, so follow-ups ("and tomorrow?") can differ for good reasons.
    unlike_live = [(c, s, ch) for c, s, ch in results if ch != c["live"]]
    lines = [f"Self-test {datetime.now():%Y-%m-%d %H:%M}: {len(results)} of {total} questions replayed in "
             f"{seconds:.0f} s. {len(changed)} changed since their baseline, {len(new)} new.", ""]
    if len(results) < total:
        lines += ["Stopped early: someone started talking to Jarvis.", ""]
    lines.append("CHANGED since the baseline (check these first: a change may have broken them):")
    lines += [f"  {c['q']!r}: was {c['baseline']}, now {ch} ({s})" for c, s, ch in changed] or ["  none"]
    lines += ["", "Different from what happened when you asked (often a follow-up that needed the conversation):"]
    lines += [f"  {c['q']!r} ({c['when']}): live {c['live']}, replay {ch} ({s})" for c, s, ch in unlike_live] or ["  none"]
    lines += ["", "New questions added (their baseline is tonight's choice):"]
    lines += [f"  {c['q']!r}: {ch} ({s})" for c, s, ch in new] or ["  none"]
    return "\n".join(lines) + "\n"


LOG = __import__("pathlib").Path.home() / "Library/Logs/Jarvis/jarvis.log"
LOG_MARK = DIR / "log_offset.txt"  # how far into jarvis.log the last health check read
HEALTH_RE = re.compile(r"^Health: (?P<line>.+)$", re.M)


def health() -> tuple[str, str]:
    """(report section, one spoken line or "") from what jarvis.log recorded since the last check: wakes, likely
    missed wakes, TV wakes, failed actions, crashes, replies you cut off. Only counts and tool names, no text."""
    try:
        start = int(LOG_MARK.read_text()) if LOG_MARK.exists() else 0
        size = LOG.stat().st_size
        with LOG.open("rb") as f:
            f.seek(start if start <= size else 0)  # a smaller log was rotated: read it all
            text = f.read().decode("utf-8", "replace")
        DIR.mkdir(parents=True, exist_ok=True)
        LOG_MARK.write_text(str(size))
    except OSError as e:
        return f"Health: couldn't read the log ({e})\n", ""
    wakes = len(re.findall(r"\] awake \(score", text))
    near = [float(x) for x in re.findall(r"near miss \(peak ([\d.]+), needs 0\.5", text)]
    missed = sum(1 for x in near if x >= 0.4)
    tv = len(re.findall(r"wasn't said to me", text))
    failed = re.findall(r"\[agent\] (\w+) failed:", text)
    crashes = len(re.findall(r"^Traceback", text, re.M))
    stopped = len(re.findall(r"stopped by the stop key", text))
    tools = ", ".join(f"{name} x{failed.count(name)}" for name in dict.fromkeys(failed)) or "none"
    section = (f"Health since the last check: {wakes} wakes, {missed} likely missed wakes (near misses of 0.4 or "
               f"more), {tv} wakes by TV or other talk, {len(failed)} failed actions ({tools}), {crashes} crashes, "
               f"{stopped} replies cut off with Esc.\n")
    worth = []
    if crashes:
        worth.append(f"{crashes} crash{'es' if crashes != 1 else ''}")
    if failed:
        worst = max(set(failed), key=failed.count).replace("_", " ")
        worth.append(f"{len(failed)} failed action{'s' if len(failed) != 1 else ''}, mostly {worst}")
    if missed >= 3:
        worth.append(f"{missed} wake words I may have missed")
    line = ("Since yesterday: " + "; ".join(worth[:-1]) + ("; and " if len(worth) > 1 else "") + worth[-1] + "."
            ) if worth else ""
    return section + (f"Health: {line}\n" if line else ""), line


CHANGED_RE = re.compile(r"(\d+) changed since their baseline")


def briefing_part() -> str:
    """One sentence for the morning briefing when last night's replay found requests handled differently."""
    report = REPORTS / f"{date.today().isoformat()}.txt"
    if not report.exists():
        return ""
    text = report.read_text()
    parts = []
    if (m := CHANGED_RE.search(text)) and m[1] != "0":
        n = int(m[1])
        parts.append(f"Last night's self-check found {n} request{'s' if n != 1 else ''} I now handle differently; "
                     f"the list is in logs/selftest.")
    if h := HEALTH_RE.search(text):
        parts.append(h["line"])
    return " ".join(parts)


def accept():
    """After a deliberate change: every case's latest replay becomes its baseline."""
    cases = _load()
    moved = 0
    for c in cases:
        if c.get("last") and c["last"] != c["baseline"]:
            c["baseline"] = c["last"]
            moved += 1
    _save(cases)
    print(f"{moved} baselines updated.")


def start_nightly(agent, lock: threading.Lock, is_idle, free_model):
    """Background thread: once a night between START_HOUR and END_HOUR, on the charger, while Jarvis is
    asleep with its models unloaded (is_idle). Talking to Jarvis stops it after the current question.
    free_model() unloads the model afterwards, unless a conversation is now using it."""
    def loop():
        while True:
            time.sleep(CHECK_EVERY_SECONDS)
            now = datetime.now()
            done_today = LAST_RUN.exists() and LAST_RUN.read_text().strip() == now.date().isoformat()
            if done_today or not START_HOUR <= now.hour < END_HOUR or not is_idle() or not on_charger():
                continue
            DIR.mkdir(parents=True, exist_ok=True)
            LAST_RUN.write_text(now.date().isoformat())  # first, so a failure can't make it repeat all night
            try:
                report = run(agent, lock, should_stop=lambda: not is_idle())
                print("[self-test] " + report.splitlines()[0])
            except Exception as e:
                print(f"[self-test] failed: {e}")
            with lock:
                if is_idle():
                    free_model()

    threading.Thread(target=loop, name="self-test", daemon=True).start()


if __name__ == "__main__":
    if sys.argv[1:] == ["--accept"]:
        accept()
    else:
        sys.exit("usage: python -m jarvis.self_test --accept")
