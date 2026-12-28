"""Conversation.run with pretend ears, voice and agent: counted key presses have just ended by themselves, music plays, the user says "Jarvis, stop that."
And: a background task that finishes while the Mac is in a dark wake (display off, nobody there)."""
import io, threading, time, sys
from contextlib import redirect_stdout
from types import SimpleNamespace as N
import numpy as np
from jarvis import main, power, tasks, journal, corrections
main.save_heard = lambda a: None; main.chime = lambda: None
main.settings = N(on=lambda *a: False)
from jarvis.tools import repeat
said, notes, spoken = [], [], []
def handle(text, say_part=None): said.append(text); return ""
agent = N(note=lambda *a: notes.append(a), is_for_me=lambda t: True, is_request=lambda t: True, asked_last=lambda: False, stopped=threading.Event(), history=[],
          awareness=N(clarify=lambda *a: False, hints=lambda h: h), handle=handle, take_followup=lambda: None, request="", confirmer=N(take_correction=lambda: None))
def conv(words):
    c = main.Conversation({"follow_up_seconds": 8, "barge_in": False, "barge_in_threshold": .5}, N(), N(record=lambda **k: None, last_hold=0.0), N(transcribe=lambda a: words, last_logprob=0.0, plain_hints=lambda: "", next_prompt=""),
                          agent, N(say=spoken.append, feed=spoken.append, mark=lambda: N(wait=lambda *a: None), cancel=lambda: None, preload=lambda: None))
    c.listen_after_wake = lambda: np.ones(16000, np.float32) * .1
    c.answer = lambda t: said.append(t) or False
    c.hear_next = lambda: None
    c.take_correction = lambda: None
    return c
for ended in (False, True):
    said.clear(); notes.clear()
    if ended:
        stop = threading.Event(); repeat._job.update(stop=stop, what="down")
        repeat.over(stop, "pressing down", "finished after 3 presses") if hasattr(repeat, "over") else repeat._job.update(stop=None, what="")
    with redirect_stdout(io.StringIO()): conv("Jarvis, stop that.").run()
    print("key presses just ended by themselves:" if ended else "nothing ended lately:", "handed to the agent" if said else "NOT handed to the agent", notes)
# dark wake
if hasattr(power, "asleep"):
    power.attended = lambda: False
    now = time.monotonic(); power._slept = (now, time.time() - now)
    lock = main.WorkLock("x") if hasattr(main, "WorkLock") else threading.Lock()
    t = threading.Thread(target=main.deliver_while_asleep, args=(N(busy=lock, touch=lambda: None), conv("").speaker, conv("")), daemon=True); t.start()
    with redirect_stdout(io.StringIO()):
        tasks.TASKS.start("flight search", lambda: "Two flights."); time.sleep(1.5)
    print("dark wake (asleep: %s):" % power.asleep(), "spoken with nobody there:", spoken, "| still kept for later:", tasks.TASKS.has_ready())
