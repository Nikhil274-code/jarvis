"""scripts/validate.py on a small pretend project: what it keeps, and that a set can't be unseen twice. No model, no real test is run; some seconds.

    .venv/bin/python tests/validation.py [-v]
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[-600:]}]"))


root = Path(tempfile.mkdtemp(prefix="validation-")).resolve()
for d in ("jarvis", "scripts", "tests", "tmp", "data/tests", "sets/language", "sets/general", "sets/vision", "sets/voice", "eval"):
    (root / d).mkdir(parents=True)
shutil.copy(HERE / "scripts/validate.py", root / "scripts")
write = lambda name, text: (root / name).write_text(text)
write("jarvis/a.py", "x = 1\n"); write("config.yaml", "a: 1\n"); write("data/tests/FROZEN.json", "{}")
write("tmp/with_models.sh", "#!/bin/sh\necho locked >> \"$(dirname \"$0\")/lock.txt\"\nexec \"$@\"\n"); (root / "tmp/with_models.sh").chmod(0o755)
write("tests/well.py", "print('5 of 5 hold')\n")
write("tests/broken.py", "import sys\nprint('3 of 5 hold'); sys.exit(1)\n")
write("tests/quiet_lie.py", "print('3 passed, 2 failed')\n")  # says that it failed, and ends as if it hadn't
write("tests/once_bad.py", "import sys, pathlib\nf = pathlib.Path('tmp/tried')\nif f.exists(): print('1 of 1 hold')\nelse: f.write_text(''); print('0 of 1 hold'); sys.exit(1)\n")
write("tests/browser.py", "print('2 of 2 right')\n"); write("tests/fake_browser.py", "raise SystemExit('not a test')\n")
write("scripts/check_unseen.py", "import sys\nprint(f'== {sys.argv[2]}: 1/2   middle 0.1 s')\nprint('  a sentence that was wrong')\n")
write("scripts/replay.py", "import os, sys\nassert os.environ['REPLAY_CLOCK'] and os.environ['REPLAY_CASES']\nprint(f'[{sys.argv[1]}] 2 of 2 did what was asked')\n")
write("sets/language/safety.jsonl", '{"a": 1}\n'); write("sets/language/data.jsonl", '{"a": 2}\n')
write("sets/general/general.jsonl", '{"group": "steps"}\n{"group": "cancel"}\n{"group": "steps"}\n')
write("sets/voice/approval.jsonl", '{"a": 3}\n'); write("sets/vision/targets_unseen2.py", "NEW = 1\n")
write("eval/targets_sealed.py", "OLD = 1\n"); (root / "eval/targets_sealed.py").chmod(0o444); write("eval/SEALED_SUM", "old")
write("eval/offline.py", """import hashlib, os, pathlib, sys
assert hashlib.sha256(open('targets_sealed.py', 'rb').read()).hexdigest() == open('SEALED_SUM').read().split()[0] and 'NEW' in open('targets_sealed.py').read()
assert (pathlib.Path(os.environ['JARVIS_UNDER_TEST']) / 'jarvis/a.py').exists()
out = pathlib.Path('out/sealed_first'); out.mkdir(parents=True, exist_ok=True)
n = len(list(out.glob('scene*'))); (out / f'scene{n}').write_text('')
if n: (out / 'COMPLETE').write_text('')
else: sys.exit(4)
""")
write("eval/score.py", "print('goal NOT met')\n")
sums = lambda: write("sets/SHA256SUMS", "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  ./{p.relative_to(root / 'sets')}\n" for p in sorted((root / "sets").rglob("*")) if p.is_file() and p.name != "SHA256SUMS"))
sums()
KEPT = root / "tmp/results/validation"


def run(*args):
    before = set(KEPT.glob("*/result.json"))
    env = {k: v for k, v in os.environ.items() if k != "VALIDATION_OUT"}
    done = subprocess.run([sys.executable, "scripts/validate.py", "--eval", str(root / "eval"), *args], cwd=root, env=env, capture_output=True, text=True)
    new = sorted(set(KEPT.glob("*/result.json")) - before)
    return done.returncode, done.stdout + done.stderr, [json.loads(p.read_text()) for p in new], [p.parent for p in new]


code, said, results, _ = run()
check("without a layer it lists them and runs nothing", code == 0 and not results and all(n in said for n in ("unit", "apps", "language", "unseen", "real", "audio", "long", "battery")), said)
code, said, (r,), (folder,) = run("unit", "--again")
parts = r["parts"]
check("the unit layer has every test but those of pretend apps and the helpers", set(parts) == {"well", "broken", "quiet_lie", "once_bad"}, list(parts))
check("a failure is a failure, in the file and in the exit code", code == 1 and parts["broken"]["first"]["result"] == "FAILED" and parts["broken"]["first"]["scores"] == {"checks": [3, 5]}, parts["broken"])
check("a program that reports failures but ends well has failed", parts["quiet_lie"]["first"]["result"] == "FAILED", parts["quiet_lie"])
check("right only at the second try: the first stays the result, the second is kept apart", parts["once_bad"]["first"]["result"] == "FAILED" and parts["once_bad"]["again"]["result"] == "right" and r["summary"] == {"FAILED": 3, "right": 1}, (parts["once_bad"], r["summary"]))
check("the whole output is kept, and nothing can be written over", "3 of 5" in (folder / "broken.log").read_text() and not os.access(folder / "result.json", os.W_OK) and not os.access(folder / "broken.log", os.W_OK))
check("with checksums of the code", len(r["code"]["sum"]) == 64 and "jarvis/a.py" in r["code"]["files"])
was = r["code"]["sum"]
code, said, (r,), _ = run("apps"); check("all right: exit code 0", code == 0 and r["parts"]["browser"]["first"]["scores"] == {"checks": [2, 2]}, said)
code, said, results, _ = run("real"); check("a layer that needs a person is never reported as run", code == 1 and "Not run" in said and not results, said)
code, said, results, _ = run("unseen"); check("unseen without a folder: refused", code and "--sets" in said and not results, said)

write("sets/language/data.jsonl", '{"a": "changed"}\n')
code, said, results, _ = run("unseen", "--sets", "sets"); check("a set that isn't what was frozen: nothing is run", code and "Nothing was run" in said and not results and not (KEPT / "SEEN.jsonl").exists(), said)
write("sets/language/data.jsonl", '{"a": 2}\n')
code, said, (r,), (folder,) = run("unseen", "--sets", "sets"); parts = r["parts"]
check("the first run is unseen, with the set's checksum", parts["language safety"]["unseen"] is True and len(parts["language safety"]["sha256"]) == 64, parts["language safety"])
check("a general set is run by group, and is unseen in each", parts["general steps"]["unseen"] and parts["general cancel"]["unseen"] and parts["general steps"]["first"]["scores"] == {"steps": [2, 2]}, parts)
check("half right isn't right", parts["language safety"]["first"]["result"] == "MISSES" and parts["language safety"]["first"]["scores"] == {"safety": [1, 2]}, parts["language safety"])
check("what stands in the sets isn't shown, only counted", "a sentence" not in said and "a sentence" in (folder / "language-safety.log").read_text(), said)
check("no scorer for the spoken set: not run, and not used up", parts["voice approval"]["first"]["result"] == "NOT RUN" and "approval" not in (KEPT / "SEEN.jsonl").read_text(), parts["voice approval"])
check("models only through the lock", (root / "tmp/lock.txt").read_text().count("locked") == 4)
check("a picture run that was cut short is unfinished", parts["vision"]["first"]["result"] == "UNFINISHED" and parts["vision"]["unseen"], parts["vision"])
check("the old sealed set is untouched", (root / "eval/targets_sealed.py").read_text() == "OLD = 1\n")
shutil.copy(root / "sets/language/safety.jsonl", root / "sets/language/recovery.jsonl"); sums(); time.sleep(1.1)
code, said, (r,), _ = run("unseen", "--sets", "sets"); parts = r["parts"]
check("the second run is on a set that was seen, and says so", parts["language data"]["unseen"] is False and len(parts["language data"]["earlier_runs"]) == 1 and "SEEN before" in said, parts["language data"])
check("another name doesn't make it new", parts["language recovery"]["unseen"] is False, parts["language recovery"])
check("the picture run goes on where it stopped, still its first, and a missed goal isn't a pass", parts["vision"]["unseen"] and parts["vision"]["first"]["result"] == "MISSES" and parts["vision"]["first"]["log"] and (KEPT / f"vision-{parts['vision']['sha256'][:12]}/out/sealed_first/COMPLETE").exists(), parts["vision"])
time.sleep(1.1); code, said, (r,), _ = run("unseen", "--sets", "sets", "--only", "vision")
check("finished, it isn't run as the first again", r["parts"]["vision"]["first"]["result"] == "NOT RUN" and not r["whole"], r["parts"])
write("jarvis/a.py", "x = 2\n"); time.sleep(1.1); _, _, (r,), _ = run("apps"); check("other code, other checksum", r["code"]["sum"] != was)
write("tests/browser.py", "import pathlib\nfor f in ('jarvis/a.py', 'data/corrections.jsonl', 'logs/actions.log'): open(f, 'a').write('# mine')\nprint('2 of 2 right')\n"); time.sleep(1.1)
code, said, (r,), _ = run("apps")
check("what a test writes stays out of the project", code == 0 and (root / "jarvis/a.py").read_text() == "x = 2\n" and not (root / "data/corrections.jsonl").exists() and not (root / "logs").exists(), said)
check("no copy is left behind", not [p for p in Path(tempfile.gettempdir()).glob("jarvis-validate-*") if (p / "tests/quiet_lie.py").exists()])
write("scripts/check_voice.py", """import os, pathlib, sys
assert pathlib.Path(sys.argv[1]).exists()
kept = pathlib.Path('tmp/results/voice-half'); n = len(kept.read_text()) if kept.exists() else 0; kept.write_text('x' * (n + 1))
if n < 2: print(n + 1, 'of 3 done'); sys.exit(4)
print('genuine approvals wrongly refused: 1 of 2  []'); print('false approvals: 0 of 1  []'); print('== approval: 2/3')
""")
write("scripts/check_personal.py", "print('with: 1 of 1 new wordings right, lesson wrongly used 0 of 1')\n"); write("sets/personal_cases.json", "{}"); sums(); locks = (root / "tmp/lock.txt").read_text().count("locked")
time.sleep(1.1); _, _, (r,), _ = run("unseen", "--sets", "sets", "--only", "voice"); first = r["parts"]["voice approval"]
check("a voice set goes on until it is through, giving the models back in between, and counts as one first run", first["unseen"] and first["first"]["result"] == "MISSES" and first["first"]["scores"] == {"approval": [2, 3], "genuine approvals": [1, 2], "refusals": [1, 1]}
      and (root / "tmp/lock.txt").read_text().count("locked") == locks + 3, first)
time.sleep(1.1); _, _, (r,), _ = run("unseen", "--sets", "sets", "--only", "personal")
check("lessons: a scorer that would read its own cases isn't run, and the set isn't used up", r["parts"]["personal"]["first"]["result"] == "NOT RUN" and "personal" not in (KEPT / "SEEN.jsonl").read_text(), r["parts"])
write("scripts/check_personal.py", "import json, os\njson.load(open(os.environ['PERSONAL_CASES']))\nprint('kinds: 3 of 4; kept but should not be 1')\nprint('with: 6 of 6 new wordings right, lesson wrongly used 1 of 6')\n")
time.sleep(1.1); _, _, (r,), _ = run("unseen", "--sets", "sets", "--only", "personal"); first = r["parts"]["personal"]
check("one that reads the set is, once, with both its scores", first["unseen"] and first["first"]["result"] == "MISSES" and first["first"]["scores"] == {"kinds": [3, 4], "with": [6, 6], "near misses": [5, 6]}, first)
subprocess.run(["chmod", "-R", "u+w", str(root)]); shutil.rmtree(root)
print(f"{good} of {good + bad} hold\n" + ("ALL PASSED" if not bad else f"{bad} FAILED"))
sys.exit(bool(bad))
