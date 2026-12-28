"""Voice answers to a question about something that can't be taken back: pretend speaker, recorder, Whisper and name detector (nothing is heard or said)."""
import io, sys
from contextlib import redirect_stdout
import numpy as np
from types import SimpleNamespace as N
from jarvis.confirm import VoiceConfirmer, careful, WITH_NAME
try: from jarvis.audio.name_check import Name
except ImportError: sys.exit("base has none of this")
from jarvis.conversation import has_name

def run(answers, question="Delete the rule about the charger?", serious=True, reads=False, **how):
    asked, left = [], list(answers)
    cur = {}
    def record(**k):
        if not left: return None
        cur["t"] = left.pop(0)
        return np.ones(16000, np.float32) * .1
    c = VoiceConfirmer(N(say=asked.append), N(record=record, last_wait=1.0), N(transcribe=lambda a, prompt="": cur["t"], last_logprob=0.0, next_prompt=""), 5)
    c.find_name = lambda a: Name(.95 if has_name(cur["t"]) else .1, True)
    c.reads_answers = reads
    with redirect_stdout(io.StringIO()), careful(c, serious):
        ok = c.ask(question, **how)
        if not ok and reads == "then":   # the model read it as a go, as Agent._run_tool does
            ok = c.with_name()
    return ok, asked[1:], c.last_answer
for answers in (["Jarvis, yes."], ["Yes, Jarvis."], ["Yes.", "Jarvis, yes."], ["Yes.", "Jarvis, do it."], ["Yes.", "Yes.", "Jarvis, yes."], ["Jarvis.", "Jarvis. Yes."], ["No."], ["Jarvis, no."], ["Yes.", "Jarvis, no."],
                ["Yes.", "Jarvis, delete it.", "Jarvis, delete it."], ["Yes.", "Yes, Jarvis, delete it.", "Yes, Jarvis, delete it."], ["Yes.", "Yes, I am sure, Jarvis.", "Yes, I'm sure, Jarvis."], ["Yes.", "Jarvis, go for it.", "Jarvis, go for it."],
                ["Yes.", "Jarvis, run it.", "Jarvis, run it."]):
    print(answers, "->", run(answers))
print("non-serious, name in it", run(["Yes, Jarvis."], serious=False))
for a in ("Jarvis, the rule.", "Jarvis, the charger?", "Yes Jarvis, but keep the other one.", "Yes, Jarvis, and also text Mom.", "Jarvis, I'm not sure.", "Jarvis, are you sure?", "Jarvis, that one."):
    print("no yes:", a, "->", run(["Yes.", a, a])[0])
