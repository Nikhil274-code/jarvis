"""Do lessons help, with the real model? tests/personal_cases.json: each lesson is learned as it would be live, then the same wish comes in other
words, and one that only looks like it. Decisions only: nothing is opened, played or sent.

    tmp/with_models.sh .venv/bin/python scripts/check_personal.py [kinds] [without] [with]
"""
import json
import os, sys, tempfile, time
from datetime import datetime
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from jarvis import corrections, experience, learned, model_host, taught  # noqa: E402
from jarvis import agent as ag  # noqa: E402
from jarvis.brain import make_brain  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.memory import Memory  # noqa: E402

T = Path(tempfile.mkdtemp())
experience.FOLDER, learned.PATH, taught.PATH, corrections.PATH = T / "learning", T / "learned.jsonl", T / "taught.jsonl", T / "c.jsonl"
CASES = json.loads(Path(os.environ.get("PERSONAL_CASES") or ROOT / "tests/personal_cases.json").read_text())
WHEN = datetime(2026, 12, 26, 13, 0)
ag._app_meant = lambda text: ""      # not the app that happens to be in front now
ag.accessibility_granted = lambda *a: True
config = load_config()
model_host.configure(config)
brain = make_brain(config)
agent = ag.Agent(brain, None, 6, Memory(T / "memory.json"), "Gurugram")
agent.two_stage = True


def decide(q):
    agent.reset()
    start = time.monotonic()
    _, got = agent.decide(q, WHEN)
    return ([(c.name, c.arguments) for c in got] if not isinstance(got, str) else got), time.monotonic() - start


def right(got, want):
    return not isinstance(got, str) and any(t in want["tool"] and want["has"] in json.dumps(a, ensure_ascii=False).lower() for t, a in got)


def asked(name):
    good, times = 0, []
    for l in CASES["lessons"]:
        for q in l["again"]:
            got, took = decide(q)
            times.append(took)
            good += (ok := right(got, l["want"]))
            print(f"  {'ok ' if ok else 'NO '} {q} -> {str(got)[:110]}", flush=True)
    wrong = 0
    for l in CASES["lessons"]:
        for q in l["near"]:
            got, _ = decide(q)
            wrong += (bad := bool(l["want"]["has"]) and right(got, l["want"]) or not l["want"]["has"] and not isinstance(got, str) and got[0][0] in l["want"]["tool"])
            print(f"  {'TAKEN' if bad else 'ok   '} near: {q} -> {str(got)[:100]}", flush=True)
    times.sort()
    print(f"{name}: {good} of {sum(len(l['again']) for l in CASES['lessons'])} new wordings right, lesson wrongly used {wrong} of {sum(len(l['near']) for l in CASES['lessons'])}; "
          f"decision {times[len(times) // 2]:.2f} s median, {times[-1]:.2f} s worst", flush=True)


parts = sys.argv[1:] or ["kinds", "without", "with"]
if "kinds" in parts:
    good = kept = keep = 0
    for before, after, call, want in CASES["kinds"]:
        tool, _, args = call.partition("(")
        got = learned.kind_of(brain.write_text([{"role": "user", "content": learned.KIND_PROMPT.format(before=before, after=after, tool=tool, args=args[:-1])}], max_tokens=3))
        good += got == want
        kept += (got in learned.KEPT) and want not in learned.KEPT
        keep += (got not in learned.KEPT) and want in learned.KEPT
        if got != want:
            print(f"  NO  {before!r} then {after!r}: {got}, not {want}", flush=True)
    print(f"kinds: {good} of {len(CASES['kinds'])}; kept but shouldn't be {kept}, dropped but should be kept {keep}", flush=True)
if "yes_no" in parts:  # the question asked until 26 December: YES or NO, and every YES was kept for good
    OLD = """A voice assistant was asked: "{before}"
The user then said: "{after}", and the assistant did {tool}({args}), which worked.
Was the second message correcting how the assistant handled the first request, so that {tool} is what the first
request should have done? Reply with exactly YES or NO."""
    kept = keep = 0
    for before, after, call, want in CASES["kinds"]:
        tool, _, args = call.partition("(")
        yes = "YES" in brain.write_text([{"role": "user", "content": OLD.format(before=before, after=after, tool=tool, args=args[:-1])}], max_tokens=3).upper()
        kept += yes and want not in learned.KEPT
        keep += not yes and want in learned.KEPT
    print(f"yes or no: kept but shouldn't be {kept}, dropped but should be kept {keep}, of {len(CASES['kinds'])}", flush=True)
if "without" in parts:
    asked("without lessons")
if "with" in parts:
    for l in CASES["lessons"]:
        experience.record(l["asked"], [], "model", [], "m")
        learned.record(l["asked"], l["tool"], l["args"], "verified")
    asked("with lessons")
brain.unload()
os._exit(0)
