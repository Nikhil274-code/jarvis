"""Where the parts built side by side meet: twelve faults two reviews found on 27 December 2026, each played through again in a process of its own with
a pretend model, voice and Mac (tests/meeting). python -m tests.meeting_points"""
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
# script: (what must be printed, what must not)
WANTED = {
    "1_forced_after_dont": (["said: \"Okay, I won't.\"", "ran: []"], ["ran: [('quit'", "ran: [('Tom'"]),   # "No, don't close Safari." closed it
    "1b_put_right": (["ran: [('open', 'Safari')]"], []),                                                          # and putting it right still works
    "2b_model_word_order": (["failed -> RUNS AGAIN", "unconfirmed -> held", "verified -> held"], []),             # a message sent, then disowned, went twice
    "3_4_stop": (["at the end: key still held=False, still playing=False", "carried out all the same: []"], ["key still held=True", "'held': False"]),
    "7_learned": (["kept links: []", "in use after: [{'name': 'Spotify'}]"], []),
    "gate": (["'adder.py': 'def add(a, b):", "'Yes, Jarvis, delete it.', 'Yes, Jarvis, delete it.'] -> ran 1"], ["-> ran 0"]),
    "named_yes": (["['Yes.', 'Jarvis, no.'] -> (False", "\"Yes, I'm sure, Jarvis.\"] -> (True", "no yes: Jarvis, that one. -> False"], ["no yes: Jarvis, the rule. -> True", "-> True\nno yes", "one. -> True", "sure. -> True", "Mom. -> True"]),
    "folder_yes": (["a file lands meanwhile: asked 1 ran 1"], []),
    "conv_stop": (["just ended by themselves: handed to the agent", "spoken with nobody there: [] | still kept for later: True"], ["NOT handed"]),
    "window_edit": (["\nyes: (['Dinner at eight.'], 1, False)", "altered, then yes: (['Dinner at nine.'], 2, False)", "altered, then no: ([], 2, True)",
                     "altered, then stopped: ([], 2, True)", "[('Tom', 'Dinner at nine.', True)]"], []),   # the window's edits against the gate (27 December, evening)
    "says_stopping": (["\nscrap it: 1", "a denial: 0", "only turned down: 0", "a note: 1", "small talk: 0", "dictation: [True, True, True, False, False]"], []),   # said, and not done (27 December, unseen voice set)
    "moving_stuck": (["told the orb, in order: [True, False]"], []),
}


def play(name):
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run([sys.executable, "-B", "-W", "ignore", str(HERE / "meeting" / f"{name}.py")], capture_output=True, text=True, timeout=90,
                           cwd=HERE.parent, env={**os.environ, "PYTHONPATH": f"{HERE.parent}:{HERE / 'meeting'}", "TMPDIR": tmp})
    return name, r.stdout, r.stderr


if __name__ == "__main__":
    good = bad = 0
    with ThreadPoolExecutor(4) as pool:
        for name, out, err in pool.map(play, WANTED):
            must, mustnt = WANTED[name]
            for text, there in [(t, True) for t in must] + [(t, False) for t in mustnt]:
                ok = (text in out) == there
                good, bad = good + ok, bad + (not ok)
                if not ok:
                    print(f"FAIL {name}: {'missing' if there else 'there'}: {text}\n{out[-500:]}{err[-500:]}")
    print(f"{good} of {good + bad} right")
    sys.exit(bool(bad))
