"""The gate with a pretend voice, model and tools; every write goes to a temporary folder."""
import io, sys, tempfile, time, json
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace as N
import numpy as np
import jarvis.tools
from jarvis import agent as ag, journal, confirm
from jarvis.brain.base import ToolCall
from jarvis.conversation import has_name
from jarvis.tools import TOOLS, files
T = Path(tempfile.mkdtemp()); journal.DB = T / "j.sqlite3"; confirm.LOG_PATH = T / "actions.jsonl"
ag.accessibility_granted = lambda: True
try: from jarvis.audio.name_check import Name
except ImportError: Name = None

def voice(answers):
    asked, left, cur = [], list(answers), {}
    def record(**k):
        if not left: return None
        cur["t"] = left.pop(0); return np.ones(16000, np.float32) * .1
    c = confirm.VoiceConfirmer(N(say=asked.append), N(record=record, last_wait=1.0), N(transcribe=lambda a, prompt="": cur["t"], last_logprob=0.0, next_prompt=""), 5)
    if Name: c.find_name = lambda a: Name(.95 if has_name(cur["t"]) else .1, True)
    return c, asked

def agent(answers, reads):
    c, asked = voice(answers)
    reads = list(reads)
    a = ag.Agent(N(write_text=lambda m, max_tokens=0: reads.pop(0) if reads else '{"go": true}'), c, 6, None, "", None)
    a.awareness = N(command=lambda *x: None, context=lambda *x: "", observed=lambda *x: None, heard=lambda *x: None)
    return a, asked

if __name__ == "__main__":
    # 1. "Yes, but call it adder.py" to a file with code in it, asked because the request came after reading a page
    files._front_editor = lambda: ("TextEdit", "com.x", T); files._folder = lambda said, front: T; files.run_cmd = lambda *a, **k: ""
    a, asked = agent(["Yes, but call it adder.py.", "Yes."], ['{"go": true, "change": {"name": "adder.py"}, "then": ""}'])
    a.request = "make a file called add.py that adds two numbers"; a._read_outside = True
    a._code = lambda *x, **k: "def add(a, b):\n    return a + b\n"
    out = io.StringIO()
    with redirect_stdout(out): r = a._run_tool(ToolCall("create_file", {"name": "add.py", "code_description": "adds two numbers"}))
    print("1. asked:", asked, "\n   told:", r.spoken, "\n   on disk:", {p.name: p.read_text() for p in T.glob("*.py")})
    # 2. a full yes with the name to a deletion
    done = []; t = TOOLS["delete_rule"]; t.confirm, t.run = (lambda x: "Delete the rule about the charger?"), (lambda **k: done.append(k) or "Deleted.")
    for answers in (["Yes, Jarvis, delete it."] * 4, ["Yes.", "Yes, Jarvis, delete it.", "Yes, Jarvis, delete it."], ["Jarvis, yes."]):
        done.clear(); a, asked = agent(answers, []); a.request = "delete the charger rule"
        with redirect_stdout(io.StringIO()): r = a._run_tool(ToolCall("delete_rule", {"which": "charger"}))
        print("2.", answers[:3], "-> ran", len(done), "| asked", asked, "|", r.spoken)
