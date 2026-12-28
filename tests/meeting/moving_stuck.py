"""The orb's "something moves" (Esc is listened for) after a scroll/hold ends while a replay is paused, and then the replay ends."""
import threading, time, types
from jarvis import running, motion
from jarvis.tools import repeat
from jarvis.demo import session as demo
sent = []
running.on_change = sent.append
motion.on_change = lambda _m: running.changed()
S = demo.SESSION
S.replay = types.SimpleNamespace(live=True, state="paused")
stop = threading.Event(); repeat._job.update(stop=stop, what="holding w", since=time.monotonic(), why="")
running.changed(); repeat.over(stop, "holding w", "finished")
S.replay.live = False   # the replay is over; main has demo.on_change = events.demo, which doesn't tell running
print("told the orb, in order:", sent, "| really acting now:", running.acting())
# What Esc in any other app then does (jarvis/ui/app.py:130 sends "stop" while it thinks something moves)
from types import SimpleNamespace as N
from jarvis import main, corrections
noted = []; corrections.add = lambda *a, **k: noted.append(a)
c = main.Conversation({"follow_up_seconds": 8, "barge_in": False, "barge_in_threshold": .5}, N(), N(), N(), N(stopped=threading.Event()), N(cancel=lambda: None))
c.current = "open Safari"; c.stop()
print("Esc in another app -> noted as a correction:", noted, "| requests being made out now are dropped: stops =", c.stops)
