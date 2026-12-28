"""One way in to everything Jarvis is checked with. It runs the existing test programs and keeps what they said; it judges nothing itself.

    .venv/bin/python scripts/validate.py                    the layers: what is in them and what they need
    .venv/bin/python scripts/validate.py unit apps          run these
    .venv/bin/python scripts/validate.py unit --only timers some parts of a layer (a name with these letters)
    .venv/bin/python scripts/validate.py unseen --sets tmp/r6/sealed
    .venv/bin/python scripts/validate.py unit --again       what fails is tried once more; the first try stays the result

The tests run in a throwaway copy of the code: some write to the log and the corrections of the project they stand in, which are the user's.
Every run writes a new file in tmp/results/validation/, with checksums of the code and of the sets, and the whole output of each part next to it.
A set is entered in SEEN.jsonl there, by its checksum, before its first run begins: from then on no run of it is called unseen. See docs/VALIDATION.md.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(os.environ.get("VALIDATION_OUT") or ROOT / "tmp" / "results" / "validation")
SIDE_BY_SIDE = 3
NOT_TESTS = {"fake_browser", "fake_desktops", "settle_cases", "__init__"}
PRETEND_APPS = {"adaptive", "background", "browser", "conversations", "demonstrations", "interruptions", "learning", "motion", "references",
                "request_loop", "show_me", "watching", "workspaces"}
LANGUAGE = ("instructions", "conditional", "recovery", "unrelated", "safety", "data", "watching")
LONG_ROUNDS = 5


@dataclass
class Part:
    name: str
    command: list
    model: bool = False                       # loads an AI model: one at a time on this Mac, through tmp/with_models.sh
    env: dict = field(default_factory=dict)
    needs: tuple = ()                         # files that must be there
    set: Path | None = None                   # the frozen set it answers
    minutes: float = 10                       # more than this is a hang


def up(where: str) -> Path:
    """tmp/... of the project, also from a working copy inside it."""
    there = lambda p: p.exists() and not (p.is_dir() and not any(p.iterdir()))   # an empty folder left in a working copy hid the real one
    return next((p / where for p in (ROOT, *ROOT.parents) if there(p / where)), ROOT / where)


def test(name: str, *args, label="") -> Part:
    return Part(label or name, ["-m", f"tests.{name}", *args])


def names() -> list[str]:
    return sorted(p.stem for p in (ROOT / "tests").glob("*.py") if p.stem not in NOT_TESTS)


def replay(name: str, groups: list[str], cases: Path | None = None) -> Part:
    # The time of day the model is told is fixed: it alone turns some answers (scripts/replay.py).
    return Part(name, ["scripts/replay.py", *groups], True, {"REPLAY_CLOCK": "10:30", **({"REPLAY_CASES": str(cases)} if cases else {})},
                (up("data/tests/FROZEN.json"), *([cases] if cases else [])), cases)


def unit(o) -> list[Part]:
    return [test(n) for n in names() if n not in PRETEND_APPS]


def apps(o) -> list[Part]:
    return [test(n) for n in names() if n in PRETEND_APPS]


def language(o) -> list[Part]:
    return [replay(g, [g]) for g in ("single", "multi", "fault")]   # the groups data/tests/replay.jsonl has; one without cases would count nothing


def unseen(o) -> list[Part]:
    sets = Path(o.sets).resolve()
    parts = [Part(f"language {n}", ["scripts/check_unseen.py", str(sets / "language"), n], True, set=sets / "language" / f"{n}.jsonl") for n in LANGUAGE]
    general = sets / "general/general.jsonl"  # by group, so that the model is given back in between
    groups = dict.fromkeys(json.loads(line)["group"] for line in general.read_text().splitlines() if line.strip()) if general.exists() else ()
    parts += [replay(f"general {g}", [g], general) for g in groups]
    parts += [Part(f"voice {n}", ["scripts/check_voice.py", str(sets / "voice" / f"{n}.jsonl")], True, needs=(ROOT / "scripts/check_voice.py",),
                   set=sets / "voice" / f"{n}.jsonl") for n in ("approval", "while_running")]
    personal = ROOT / "scripts/check_personal.py"
    if not (personal.exists() and "PERSONAL_CASES" in personal.read_text()):  # it would run its own, known cases and use this set up
        personal = personal.with_name("check_personal.py that reads PERSONAL_CASES")
    parts.append(Part("personal", ["scripts/check_personal.py", "kinds", "with"], True, {"PERSONAL_CASES": str(sets / "personal_cases.json")}, (personal,), sets / "personal_cases.json"))
    parts.append(Part("vision", ["offline.py", "--set", "targets_sealed", "--who", "jarvis", "--frozen", "--minutes", "110", "--jobs", str(SIDE_BY_SIDE)],
                      needs=(Path(o.eval) / "offline.py",), set=sets / "vision/targets_unseen2.py", minutes=120))
    return [p for p in parts if p.set.exists()]


def audio(o) -> list[Part]:
    voices = up("data/voice")
    return [test("audio_energy", str(voices)), test("mic_sleep"),
            Part("cost of listening", ["scripts/measure_audio.py", "--rounds", "3", "--voices", str(voices / "negative_synth")], needs=(voices / "negative_synth",)),
            Part("hearing", ["scripts/check_hearing.py"], True, needs=(voices / "test_set",))]


def long(o) -> list[Part]:
    return [test(n, label=f"{n} {i + 1}") for i in range(LONG_ROUNDS) for n in ("interruptions", "crash_recovery", "idle_energy") if n in names()]


@dataclass
class Layer:
    what: str
    needs: str
    parts: object = None    # None: a person has to be there, docs/VALIDATION.md says what to do


LAYERS = {
    "unit": Layer("the code by itself, with stand-ins", "nothing", unit),
    "apps": Layer("whole requests and playings against pretend apps and desktops", "nothing", apps),
    "language": Layer("known requests, read by the real model", "the model lock, data/tests", language),
    "unseen": Layer("frozen sets nobody has seen; once, on finished code", "the model lock, --sets FOLDER", unseen),
    "real": Layer("real apps, both screens", "you, an unlocked screen: section “With you”"),
    "audio": Layer("wake word, hearing and their cost, on recordings; the microphone itself needs you", "the model lock, data/voice", audio),
    "long": Layer("interruptions, crashes and idling, over and over", "half an hour", long),
    "battery": Layer("five situations by turns", "you, the battery: scripts/measure_energy.py matched"),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def throwaway() -> Path:
    """The code as it is now, on its own: what tests write stays in it, and editing the project meanwhile changes nothing."""
    copy = Path(tempfile.mkdtemp(prefix="jarvis-validate-")).resolve()
    for d in ("jarvis", "scripts", "tests"):
        shutil.copytree(ROOT / d, copy / d, ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("config.yaml", "pyproject.toml"):
        if (ROOT / f).exists():
            shutil.copy(ROOT / f, copy)
    for d in ("data", "logs", "tmp/results"):
        (copy / d).mkdir(parents=True)
    for shared in ("models", "data/voice", "data/tests", "data/dev", "data/prompt_cache"):  # read, not written
        if up(shared).exists():
            (copy / shared).symlink_to(up(shared).resolve())
    return copy


def code(root: Path) -> dict:
    """The checksum of all that is under test, and of each file, to see later what differed."""
    files = {str(p.relative_to(root)): sha(p) for d in ("jarvis", "scripts", "tests") for p in sorted((root / d).rglob("*.py*")) if p.suffix in (".py", ".jsonl")} | {"config.yaml": sha(root / "config.yaml")}
    under_test = "".join(f"{k}{v}" for k, v in files.items() if k.startswith(("jarvis/", "config")))
    return {"sum": hashlib.sha256(under_test.encode()).hexdigest(), "files": files}


def seen() -> list[dict]:
    try:
        return [json.loads(line) for line in (OUT / "SEEN.jsonl").read_text().splitlines()]
    except FileNotFoundError:
        return []


def check_frozen(folder: Path):
    """The sets are what was frozen, or nothing is run."""
    listed = folder / "SHA256SUMS"
    if not listed.exists():
        raise SystemExit(f"{folder} has no SHA256SUMS: it isn't a frozen set.")
    for line in listed.read_text().splitlines():
        digest, name = line.split(maxsplit=1)
        if not (folder / name).exists() or sha(folder / name) != digest:
            raise SystemExit(f"{name} isn't what was frozen. Nothing was run.")


def picture_folder(part: Part, evaluation: Path) -> Path:
    """The picture test with this set in the place of its sealed one, in a copy: its own guards (whole, once, never written over) then hold for this set,
    and a run that was cut short goes on."""
    folder = OUT / f"vision-{sha(part.set)[:12]}"
    if not folder.exists():
        half = folder.with_suffix(".half")
        shutil.rmtree(half, ignore_errors=True)
        shutil.copytree(evaluation, half, ignore=shutil.ignore_patterns("out", "__pycache__"))
        (half / "targets_sealed.py").unlink(missing_ok=True)
        shutil.copyfile(part.set, half / "targets_sealed.py")
        (half / "SEALED_SUM").unlink(missing_ok=True)
        (half / "SEALED_SUM").write_text(f"{sha(part.set)}  targets_sealed.py\n")
        half.rename(folder)
    return folder


SCORES = (r"^== (?P<name>[\w ]+): (?P<right>\d+)/(?P<all>\d+)", r"^\[(?P<name>\w+)\] (?P<right>\d+) of (?P<all>\d+) did", r"^(?P<right>\d+) of (?P<all>\d+) (?:hold|right)\b(?P<name>)",
          r"^(?P<name>\w+): (?P<right>\d+) of (?P<all>\d+)(?:;| new wordings right)", r"^(?:\w+: )?(?P<right>\d+) (?:good|passed), (?P<bad>\d+) (?:bad|failed)(?P<name>)")

WRONG = {"lesson wrongly used": "near misses", "genuine approvals wrongly refused": "genuine approvals", "false approvals": "refusals", "wrongly stopped, paused or cut short": "goes on"}


def scores(text: str) -> dict:
    found = {}
    for pattern in SCORES:
        for m in re.finditer(pattern, text, re.M):
            g = m.groupdict()
            found[g["name"] or "checks"] = [int(g["right"]), int(g.get("all") or int(g["right"]) + int(g["bad"]))]
    for wrong, name in WRONG.items():   # these say how many went wrong; kept as how many didn't, like the rest
        if m := re.search(rf"{wrong}:? (\d+) of (\d+)", text):
            found[name] = [max(int(m[2]) - int(m[1]), 0), int(m[2])]
    return found


def run_part(part: Part, log: Path, evaluation: Path, copy: Path) -> dict:
    if missing := [str(p) for p in part.needs if not p.exists()]:
        return {"result": "NOT RUN", "why": f"missing: {', '.join(missing)}"}
    command, cwd = [sys.executable, *part.command], copy
    if part.name == "vision":
        cwd = picture_folder(part, evaluation)
    if part.model:
        lock = up("tmp/with_models.sh")
        if not lock.exists():
            return {"result": "NOT RUN", "why": "tmp/with_models.sh is missing, and two models at once would fill this Mac's memory"}
        command = [str(lock), *command]
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": f"{copy}:{copy / 'tests'}", "JARVIS_UNDER_TEST": str(copy), **part.env}
    began = time.monotonic()
    with open(log, "x") as out:
        try:
            status = 4
            while status == 4:  # the voice sets give the models back every few minutes and then go on; a cut-short picture run waits for the next time
                status = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                        timeout=None if part.model else part.minutes * 60).returncode  # waiting for the lock takes as long as it takes
                if not part.name.startswith("voice "):
                    break
        except subprocess.TimeoutExpired:
            status = "hung"
        if part.name == "vision" and status == 0:
            subprocess.run([sys.executable, "score.py", "out/sealed_first"], cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)
    if part.model:  # these take turns, so what lies there is this one's: every answer, wrong or right
        for f in (copy / "tmp/results").iterdir():
            shutil.move(f, log.with_name(f"{log.stem}.{f.name}"))
    text = log.read_text(errors="replace")
    got = scores(text)
    whole = part.name != "vision" or (cwd / "out/sealed_first/COMPLETE").exists()
    right = all(a == b for a, b in got.values()) and (part.name != "vision" or "goal MET" in text)
    # MISSES: it ran as it should and got some wrong. Whether that is good enough is in its log and in docs/VALIDATION.md, not decided here.
    return {"result": "UNFINISHED" if status == 4 and not whole else "FAILED" if status != 0 or not whole or part.model and not any(n for _, n in got.values()) else "right" if right else "MISSES" if part.model or part.set else "FAILED", "status": status, "scores": got, "seconds": round(time.monotonic() - began, 1), "log": log.name}


def run_layer(name: str, o) -> bool:
    """True if every part was right at the first try."""
    parts = [p for p in LAYERS[name].parts(o) if o.only.lower() in p.name.lower()]
    if not parts:
        raise SystemExit(f"Nothing in {name}" + (f" with “{o.only}” in its name." if o.only else "."))
    if name == "unseen":
        check_frozen(Path(o.sets).resolve())
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = OUT / f"{stamp}-{name}"
    folder.mkdir(parents=True)  # there already: an error, never written over
    copy = throwaway()
    result = {"layer": name, "at": time.strftime("%F %T"), "command": sys.argv[1:], "whole": not o.only, "code": code(copy), "parts": {}}
    before = seen()
    print(f"{name}: {len(parts)} parts, kept in {folder}")

    writing = threading.Lock()  # parts end side by side

    def save(**more):
        with writing:
            result["parts"].update(more.pop("parts", {}))
            result.update(more)
            (folder / "result.tmp").write_text(json.dumps(result, indent=1, ensure_ascii=False))
            (folder / "result.tmp").replace(folder / "result.json")

    def one(part: Part):
        entry = {"command": part.command}
        if part.set:
            digest = sha(part.set)
            earlier = [s for s in before if s["sha256"] == digest]
            # A picture run that was cut short goes on in its own folder; its runner refuses if the code changed since.
            unfinished = part.name == "vision" and earlier and not (OUT / f"vision-{digest[:12]}/out/sealed_first/COMPLETE").exists()
            entry |= {"set": str(part.set), "sha256": digest, "unseen": not earlier or bool(unfinished), "earlier_runs": [s["run"] for s in earlier]}
            if not [p for p in part.needs if not p.exists()]:
                with open(OUT / "SEEN.jsonl", "a") as f:  # before it begins: a run that breaks off has shown its answers too
                    f.write(json.dumps({"sha256": digest, "set": part.set.name, "at": time.strftime("%F %T"), "run": folder.name, "code": result["code"]["sum"]}) + "\n")
        if part.name == "vision" and part.set and not entry["unseen"]:
            entry["first"] = {"result": "NOT RUN", "why": f"its first run is kept in {OUT / ('vision-' + entry['sha256'][:12])}; for another one use offline.py --out there"}
        else:
            entry["first"] = run_part(part, folder / f"{part.name.replace(' ', '-')}.log", Path(o.eval), copy)
        if o.again and entry["first"]["result"] == "FAILED" and not part.set:
            entry["again"] = run_part(part, folder / f"{part.name.replace(' ', '-')}.again.log", Path(o.eval), copy)
        save(parts={part.name: entry})
        f = entry["first"]
        print(f"  {f['result']:10} {part.name:24} " + (f["why"] if "why" in f else f"{f['seconds']:.0f} s  " + ", ".join(f"{k} {a}/{b}" for k, (a, b) in f["scores"].items()))
              + ("" if "unseen" not in entry else "  [unseen]" if entry["unseen"] else f"  [SEEN before: {len(entry['earlier_runs'])} runs]")
              + (f"  [second try: {entry['again']['result']}]" if "again" in entry else ""), flush=True)
    save()
    # The models take turns, everything else goes next to them.
    try:
        with ThreadPoolExecutor(1) as model, ThreadPoolExecutor(1 if name == "long" else SIDE_BY_SIDE) as rest:
            for job in [(model if p.model else rest).submit(one, p) for p in sorted(parts, key=lambda p: p.name == "cost of listening")]:
                job.result()
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    firsts = [p["first"]["result"] for p in result["parts"].values()]
    result["summary"] = {r: firsts.count(r) for r in sorted(set(firsts))}
    save()
    for f in folder.iterdir():
        f.chmod(0o444)  # kept as it came out
    print(f"  at the first try: {', '.join(f'{n} {r}' for r, n in result['summary'].items())}")
    return set(firsts) == {"right"}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("layers", nargs="*", metavar="layer", help=", ".join(LAYERS))
    parser.add_argument("--only", default="", help="parts with these letters in their name")
    parser.add_argument("--again", action="store_true", help="try what failed once more; kept apart")
    parser.add_argument("--sets", default="", help="for unseen: the folder with the frozen sets")
    parser.add_argument("--eval", default=str(next((p for p in (up("tmp/r6/b/eval"), up("tmp/r4/eval")) if p.exists()), "eval")), help="the picture test's folder")
    o = parser.parse_args()
    if unknown := [n for n in o.layers if n not in LAYERS]:
        raise SystemExit(f"No such layer: {', '.join(unknown)}. There are {', '.join(LAYERS)}.")
    if not o.layers:
        for name, layer in LAYERS.items():
            parts = layer.parts(o) if layer.parts and (name != "unseen" or o.sets) else []
            print(f"{name:9} {layer.what}\n          needs: {layer.needs}" + (f"\n          {', '.join(p.name for p in parts)}" if parts else ""))
        return 0
    right = True
    for name in o.layers:
        if LAYERS[name].parts is None:
            print(f"{name}: needs {LAYERS[name].needs}. Steps in docs/VALIDATION.md. Not run.")
            right = False
        elif name == "unseen" and not o.sets:
            raise SystemExit("unseen needs --sets FOLDER.")
        else:
            right &= run_layer(name, o)
    return 0 if right else 1


if __name__ == "__main__":
    sys.exit(main())
