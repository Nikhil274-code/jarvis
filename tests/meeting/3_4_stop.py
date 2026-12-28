"""The conversation loop itself with pretend ears, mouth and mind.
3: a playing and a held key at once, then a plain "Stop."
4: the stop key pressed while "was that for me?" / "is it a request?" is being asked."""
from pretend import *
import threading, time, io, contextlib, numpy as np
from jarvis import main as jm, running, motion
demo = jm.demo
from jarvis.demo import session
from jarvis.tools import repeat
jm.chime = jm.save_heard = lambda *a: None
jm.corrections.add = lambda *a, **k: None
class Over(Exception): pass
class Mic:
    last_speech_seconds, last_wait, last_hold = 2.0, 0.0, 0.0
    def __init__(s, said): s.said, s.silent = list(said), 0
    def record(s, start_timeout=None, drain=True):
        s.silent = 0 if s.said else s.silent + 1
        if s.silent > 3: raise Over
        s.now = s.said.pop(0) if s.said else None
        return None if s.now is None else np.zeros(16000, np.float32)
class Ears:
    last_logprob, last_no_speech, next_prompt = -0.2, 0.0, None
    early = None
    def __init__(s, mic): s.mic = mic
    def transcribe(s, audio, prompt=None):
        if s.early: s.early(s.mic.now.replace("Jarvis, ", ""))
        return s.mic.now
    def plain_hints(s): return ""
class Mouth:
    said = []
    def say(s, t, **k): pass
    feed = say
    def cancel(s): pass
class Mind:
    class awareness:
        clarify = staticmethod(lambda *a: False); hints = staticmethod(lambda h: h)
    def __init__(s): s.asked, s.stopped, s.request, s.pressed = [], threading.Event(), "", None
    def note(s, a, b): pass
    def is_for_me(s, t): s.pressed and s.pressed(); return True
    is_request = is_for_me
    def asked_last(s): return False
    def cut_off(s, t): pass
    def handle(s, text, say_part=None):      # as Agent.handle begins: the event is cleared, then the demonstration has its turn
        s.stopped.clear(); s.asked.append(text)
        if demo.quick(text): session.SESSION.stop("stopped")
        return ""
def talk(*said, early=None, press=False):
    mic, mind = Mic(said), Mind()
    ears = Ears(mic); ears.early = early
    c = jm.Conversation({"follow_up_seconds":1,"barge_in":False,"barge_in_threshold":1,"daily_briefing":False}, None, mic, ears, mind, Mouth())
    c.listen_after_wake, c.tell_finished_tasks, c.take_correction, mind.take_followup = mic.record, lambda: False, lambda: None, lambda: None
    c.wait_spoken = lambda r: False
    if press: mind.pressed = lambda: c.stops == 0 and c.stop()
    with contextlib.redirect_stdout(io.StringIO()):
        try: c.run()
        except Over: pass
    return mind, c
class Playing:
    live, state, started, ended, stopping, why = True, "playing", time.monotonic(), 0, "", ""
    job, shown, task = {}, None, None
    def order(s, what, **k): s.live = False
def both():
    session.SESSION.replay = Playing()
    session.SESSION._show = lambda: None
    ev = threading.Event(); repeat._job.update(stop=ev, what="holding w", thread=None, since=time.monotonic(), why="")
    return ev
for name, early in (("no early words", None), ("early words", lambda w: demo.stop_early(w) or running.stop_early(w))):
    ev = both(); first = {}
    e = early and (lambda w: (early(w), first.update(held=not ev.is_set(), playing=session.SESSION.replay.live)))
    before = running.acting()
    talk("Jarvis, stop.", early=e)
    print(f"3 {name}: before {before}; right after the early words {first or '-'}; at the end: key still held={not ev.is_set()}, still playing={session.SESSION.replay.live}")
session.SESSION.replay = None; repeat._job.update(stop=None, what="")
mind, c = talk("Jarvis, open Safari.", press=True)
print("4 stop key while 'is it a request' is asked: presses", c.stops, "carried out all the same:", mind.asked)
