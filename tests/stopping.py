"""One stop for all that goes on by itself: what is told to stop stops, at once and for good, and what isn't doesn't. The keys are pretend: python -m tests.stopping"""
import io
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import numpy as np  # noqa: E402
import jarvis.tools  # noqa: E402,F401
from jarvis import dictation, journal, motion, tasks  # noqa: E402
import jarvis.main as jm  # noqa: E402
from jarvis.demo import session as demo  # noqa: E402
from jarvis.tools import apps, hold, repeat  # noqa: E402
try:
    from jarvis import running
except ImportError:   # the build before it
    running = None

journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:200]}]"))


# ---- a pretend keyboard and app
events, front = [], ["Game"]
hold._post = lambda key, down: events.append((time.monotonic(), key, down))
hold._post_key = lambda key, down, again=False: events.append((time.monotonic(), key, down))
hold.Q = type("Q", (), {"CGEventSourceKeyState": staticmethod(lambda *a: False), "kCGEventSourceStateHIDSystemState": 0, "kCGEventFlagMaskShift": 0})
repeat._front_app = lambda: front[0]
presses = lambda: sum(e[2] for e in events)
down = lambda: {k for k in {e[1] for e in events} if [e for e in events if e[1] == k][-1][2]}


def quiet(f, *a, **k):
    with redirect_stdout(io.StringIO()):
        return f(*a, **k)


def settle():
    quiet(repeat.stop_repeating); motion.clear(); events.clear(); front[0] = "Game"; time.sleep(.03)
    if running:
        running._last = ("", "", 0.0)


class Over(Exception):
    pass


class Mic:
    last_speech_seconds, last_wait = 2.0, 0.0
    def __init__(self, said): self.said, self.windows = list(said), 0
    def record(self, start_timeout=None, drain=True):
        self.windows += 1
        self.silent = 0 if self.said else getattr(self, "silent", 0) + 1
        if self.silent > 3: raise Over   # nobody says anything more, and it would listen on
        self.now = self.said.pop(0) if self.said else None
        return None if self.now is None else np.zeros(16000, np.float32)


class Ears:
    last_logprob, last_no_speech, next_prompt, during = -0.2, 0.0, None, None
    def __init__(self, mic): self.mic = mic
    def transcribe(self, audio, prompt=None):
        if self.during: self.during()
        return self.mic.now
    def plain_hints(self): return ""


class Mouth:
    def __init__(self): self.said = []
    def say(self, t): self.said.append(t)
    def cancel(self): pass
    feed = say


class Mind:
    class awareness:
        clarify = staticmethod(lambda *a: False); hints = staticmethod(lambda h: h)
    def __init__(self): self.asked, self.notes, self.stopped, self.request = [], [], threading.Event(), ""
    def note(self, a, b): self.notes.append((a, b))
    def is_for_me(self, t): return True
    def is_request(self, t): return True
    def asked_last(self): return False


def talk(*said, during=None):
    mic, mouth, mind = Mic(said), Mouth(), Mind()
    c = jm.Conversation({"follow_up_seconds": 1, "barge_in": False, "barge_in_threshold": 1, "daily_briefing": False}, None, mic, Ears(mic), mind, mouth)
    c.listen_after_wake, c.tell_finished_tasks, c.take_correction, mind.take_followup = mic.record, lambda: False, lambda: None, lambda: None
    c.answer = lambda t: mind.asked.append(t)
    if during: c.stt.during = lambda: during(c)
    try: quiet(c.run)
    except Over: pass
    return mic, mouth, mind, c


jm.chime = jm.save_heard = lambda *a: None
jm.corrections.add = lambda *a, **k: None
for words in ("Jarvis, stop.", "Jarvis, stop it.", "Jarvis, that's enough.", "Jarvis, let go.", "Jarvis, cancel.", "Jarvis, stop pressing."):
    settle(); quiet(hold.hold_keys, "w down"); time.sleep(.05); held = down()
    _, mouth, mind, _ = talk(words); time.sleep(.06)
    check(f"{words!r} after the window closed lets go of a held key, silently, without the model", held == {"w"} and not down() and not repeat.running() and not mind.asked and not mouth.said, (held, down(), mind.asked, mouth.said))
settle(); quiet(repeat.repeat_input, "space", .1); time.sleep(.15); talk("Jarvis, stop."); time.sleep(.08); n = presses(); time.sleep(.35)
check("and ends a repeated key", presses() == n and not repeat.running(), presses() - n)
settle(); quiet(hold.hold_keys, "w down"); mic, mouth, mind, _ = talk("Jarvis, how are you?", None, None, "Stop."); time.sleep(.05)
check("for two minutes no name is needed", not repeat.running() and mind.asked == ["How are you?"], (repeat.running(), mind.asked, mic.windows))
if running:
    settle(); quiet(hold.hold_keys, "w down"); repeat._job["since"] -= running.LISTEN_ON + 1; mic, *_ = talk("Jarvis, how are you?", None, "Stop.")
    check("after that the window closes as for anything else", mic.windows == 2, mic.windows)
for words in ("Jarvis, why did you stop?", "Jarvis, don't stop.", "Jarvis, stop when I say so.", "Jarvis, tell him to stop.", "Jarvis, what does stop mean?", "Jarvis, type stop pressing buttons in the box."):
    settle(); quiet(hold.hold_keys, "w down"); time.sleep(.05); talk(words)
    check(f"{words!r} ends nothing by itself", repeat.running() and down() == {"w"}, down())
# the stop key
settle(); quiet(hold.hold_keys, "shift+w down"); quiet(repeat.running); c = talk()[3]; quiet(c.stop); time.sleep(.06)
check("the stop key lets go of held keys", not down() and not repeat.running(), down())
settle(); quiet(repeat.repeat_input, "space", .1); quiet(c.stop); n = presses(); time.sleep(.3); check("and ends a repeated key", presses() == n and not repeat.running(), presses() - n)
settle(); mic, mouth, mind, c = talk("Jarvis, open Safari.", during=lambda c: c.stops == 0 and c.stop() if hasattr(c, "stops") else c.stop())
check("the stop key while the request is still being made out: it isn't carried out", not mind.asked, mind.asked)
settle(); mic, mouth, mind, c = talk("Jarvis, open Safari.", "Open Notes.", during=lambda c: None if hasattr(c, "once") else (setattr(c, "once", 1), c.stop()))
check("but the next one is", mind.asked == ["Open Notes."], mind.asked)
if running:
    moved = []
    running.on_change = moved.append; motion.on_change = lambda _m: running.changed()
    settle(); moved.clear(); quiet(hold.hold_keys, "w down"); check("the stop key is listened for while a key is held", moved == [True], moved)
    running.stop_acting("test"); time.sleep(.06); check("and no longer than that", moved[-1] is False, moved)
    settle(); quiet(hold.hold_keys, "w down"); motion._op = motion.Operation("scroll", type("P", (), {"label": "x"})(), "down", remaining=None); motion._op.started_worker = True
    motion.cancel(); check("one of two ending leaves it on", moved[-1] is True, moved)
    # at the first pause
    settle(); quiet(hold.hold_keys, "w down"); t = time.monotonic(); running.stop_early("Stop."); took = time.monotonic() - t; time.sleep(.05)
    check("the first pause is enough, and nothing is waited for", not down() and took < .01, (down(), took))
    _, mouth, mind, _ = talk("Jarvis, stop."); check("the whole sentence coming after it is not a second order", not mind.asked and not mouth.said and "holding w" in str(mind.notes), (mind.asked, mind.notes))
    settle(); quiet(hold.hold_keys, "w down"); dictation.active.set(); running.stop_early("Stop."); check("words for the page while typing mode is on stop nothing", repeat.running()); dictation.active.clear()
    settle(); check("with nothing going on, a stop is the agent's as before", not running.stop_said("Stop.") and not running.stop_early("Stop."))
    # why it ended
    settle(); quiet(hold.hold_keys, "w down"); check("the model is told what goes on", "holding w" in running.note(), running.note())
    front[0] = "Notes"; time.sleep(hold.APP_CHECK + .2); check("and why it ended", not down() and "switched away from Game" in running.note(), running.note())
    # an older run that ends late has no say over the newer one
    settle(); quiet(hold.hold_keys, "w down"); old = repeat._job["stop"]; quiet(hold.hold_keys, "a down"); time.sleep(.05); repeat.over(old, "holding w", "late"); check("a late ending leaves the newer run alone", repeat.running() and down() == {"a"}, down())
    settle(); slow = threading.Event(); real = repeat._front_app; repeat._front_app = lambda: front[0]; quiet(repeat.repeat_input, "space", .1); repeat._front_app = lambda: (slow.wait(1), front[0])[1]
    time.sleep(.15); running.stop_acting("test"); n = presses(); slow.set(); time.sleep(.1); check("a press waiting on a slow Mac doesn't come after the stop", presses() == n, presses() - n); repeat._front_app = real
    # everything
    T = tasks.TASKS; gone = threading.Event()
    def work():
        while True: tasks.check_cancelled(); time.sleep(.01)
    settle(); quiet(T.start, "flight search", work); time.sleep(.05); quiet(hold.hold_keys, "w down"); _, mouth, mind, _ = talk("Jarvis, stop."); time.sleep(.05)
    check("a plain stop leaves the task running", not down() and bool(T.live()), (down(), T.live()))
    quiet(hold.hold_keys, "w down"); _, mouth, mind, _ = talk("Jarvis, stop everything."); time.sleep(.05)
    check("'stop everything' ends both, and says so of what can't be seen", not down() and not [t for t in T.live() if not t.done] and "flight search" in " ".join(mouth.said) and not mind.asked, (down(), mouth.said, mind.asked))
    for words in ("Stop everything except the build.", "Don't stop everything.", "Why did everything stop?"): check(f"{words!r} isn't that", not running.everything_said(words))
    # a playing
    class Playing:
        live, note = True, ""; got = []
        def order(self, do, **more): self.got.append(do); self.live = False
    demo.SESSION.replay = Playing(); state = demo.SESSION.state; demo.SESSION.state = lambda: "playing" if demo.SESSION.replay.live else ""
    check("a playing is one of the things that go on", running.acting() == ["playing"]); running.stop_acting("test"); check("and is told to stop", Playing.got == ["stop"] and not running.acting()); demo.SESSION.state = state; demo.SESSION.replay = None
settle()
print(f"{good} of {good + bad} right")
sys.exit(bool(bad))
