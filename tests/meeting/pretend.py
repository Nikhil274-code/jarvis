"""Shared pretend Mac and model for the review. Run only with PYTHONPATH=<a COPY of m or base>, so data/ and logs/ of m stay untouched.
No program is started, no model is loaded, no message can go anywhere."""
import subprocess, os
def _no(*a, **k): raise OSError("pretend: no programs")
class _P:
    def __init__(self,*a,**k): _no()
subprocess.run = subprocess.check_output = subprocess.call = _no
subprocess.Popen = _P
import tempfile
from pathlib import Path
import jarvis, jarvis.tools
from jarvis import agent as ag, objective, intent, settle, journal
from jarvis.agent import Agent
from jarvis.brain.base import BrainReply, ToolCall
from jarvis.confirm import is_yes
from jarvis.tools import TOOLS, whatsapp
journal.DB = Path(tempfile.mkdtemp())/"j.sqlite3"
ag.accessibility_granted = lambda *x: True
whatsapp.likely_name = lambda name, request="": name
whatsapp.whatsapp_in_front = lambda: False
ag._whatsapp_chat_in_front = lambda: False
sent = []
TOOLS["message_chat"].run = lambda name, message="", send=False, **k: sent.append((name, message, send)) or "Sent."
TOOLS["quit_app"].run = lambda **k: sent.append(("quit",)+tuple(k.values())) or "Closed."
TOOLS["open_app"].run = lambda **k: sent.append(("open",)+tuple(k.values())) or "Open."
class No:
    last_answer=""
    def __init__(self): self.asked=[]
    def ask(self,q): self.asked.append(q); return False
class Brain:
    """act: what the sentence reader answers; script: what chat() gives, a string or a list of calls."""
    def __init__(self, act="NONE", script=()): self.act, self.script, self.forced = act, list(script), []
    def write_text(self, messages, max_tokens=0):
        c = messages[0]["content"]
        if c == settle.SYSTEM: return "KEEP"
        if "What is this sentence for?" in c: return self.act
        if len(messages)>1 and "volatile" in messages[0]: return self.area
        return "NONE"
    area = "messages"
    def chat(self, messages, tools=None, images=None, on_text=None, force_tool=False, **k):
        self.forced.append(force_tool)
        s = self.script.pop(0) if self.script else "Okay."
        return BrainReply(s, []) if isinstance(s,str) else BrainReply("", s)
def agent():
    a = Agent(Brain(), No(), 6, None, "", None)
    a._learn = a._learn_correction = lambda *x, **k: None
    a.awareness.context = lambda t: ""; a.awareness.command = lambda t, x: None
    return a
def say(a, text, act="NONE", script=(), area="messages"):
    a.brain = Brain(act, script); a.brain.area = area
    n = len(sent); r = a.handle(text)
    print(f"  > {text!r}\n    ran: {sent[n:]}  asked: {a.confirmer.asked}  forced: {a.brain.forced}\n    said: {r!r}")
    a.confirmer.asked.clear(); return r, sent[n:]
