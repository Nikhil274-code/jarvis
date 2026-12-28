"""What becomes of timers, reminders, notices, phone requests and time rules when the Mac sleeps, wakes up in the dark and wakes up; and that work in
progress holds the Mac awake and lets go. The clocks are pretended: "asleep" is the wall clock jumping while time.monotonic() stands still, which is
what macOS does. No sound, no network, nothing written outside a temporary folder; about 10 s.

    .venv/bin/python tests/sleep_wake.py [-v]
"""
import datetime as real
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import background, lecture, main, notices, phone_remote, power, rules, tasks  # noqa: E402
from jarvis.audio import power as audio_power  # noqa: E402
from jarvis.tools import timers  # noqa: E402

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:300]}]"))


folder = Path(tempfile.mkdtemp(prefix="sleep-wake-"))
slept = 0.0  # seconds the wall clock is ahead because the Mac slept
someone = [True]


class Now(real.datetime):
    @classmethod
    def now(cls, tz=None):
        return real.datetime.now(tz) + real.timedelta(seconds=slept)


wall = time.time
clock = SimpleNamespace(monotonic=time.monotonic, sleep=time.sleep, time=lambda: wall() + slept)
power.time = clock
power.attended = lambda: someone[0]
power.to_next = lambda seconds: .1  # the 60 s beat, hurried


def lid_closes(): someone[0] = False; power.happened("sleeping")
def sleeps(seconds): global slept; slept += seconds
def wakes(): someone[0] = True; power.happened("woke")


# ---- timers, alarms, reminders
said = []
timers.SAVE_FILE, timers.datetime, timers._announce = folder / "timers.json", Now, said.append
timers._start("reminder", Now.now() + real.timedelta(minutes=10), "turn off the gas")
timers._start("alarm", Now.now() + real.timedelta(minutes=20))
timers._start("pasta", Now.now() + real.timedelta(hours=3))
lid_closes(); sleeps(15 * 60); time.sleep(.4)
check("a reminder that falls due while the Mac sleeps isn't said into a dark wake", said == [], said)
check("and is still in the list and the file", len(timers._timers) == 3, len(timers._timers))
sleeps(15 * 60); wakes(); time.sleep(.4)
check("both are said on waking, as missed", len(said) == 2 and all("while the Mac was asleep" in s for s in said), said)
check("a timer that isn't due yet runs on by the wall clock", [t.label for t in timers._timers] == ["pasta"], timers._timers)
timers.cancel_timer("pasta"); said.clear()
lid_closes(); timers._start("tea", Now.now() - real.timedelta(seconds=1)); time.sleep(.3)
check("one waiting for the wake can be cancelled", timers.cancel_timer("tea") and not wakes() and time.sleep(.3) is None and said == [], said)
timers._start("tea", Now.now() + real.timedelta(seconds=.2)); time.sleep(.6)
check("awake: on time", said == ["Your tea is done."], said)

# ---- notices
told = []
notices.settings, notices.GATHER, notices.LOOK_AGAIN = SimpleNamespace(on=lambda what: True), .05, .1
notices.attention = SimpleNamespace(moment=lambda q: None, decide=lambda *a: ("SPEAK", ""), log=lambda *a: None, spoke=lambda: None, dismissed=lambda k: None,
                                    NO_RESPONSE="NO", SHOW_NOTIFICATION="SHOW", DEFER="DEFER", SPEAK_NOW="SPEAK")
notices.turn, notices._still_true = lambda choices: [k for k, _ in choices], lambda key: True
notices.subprocess = SimpleNamespace(run=lambda *a, **k: None)
threading.Thread(target=notices.deliver, args=(threading.Lock(), lambda text: told.append(text), lambda text: None), daemon=True).start()
lid_closes(); sleeps(600); notices.post("battery", "Battery is at 10 percent."); time.sleep(.5)
check("a notice isn't said into a dark wake either", told == [], told)
wakes(); time.sleep(.5)
check("but once someone is back", told == ["Battery is at 10 percent."], told)

# ---- requests from the phone
sent = []
remote = phone_remote.Remote(lambda text, confirmer: f"did {text}", sent.append)
now = clock.time()
remote.take({"event": "message", "message": "lock the Mac", "time": now - phone_remote.MAX_AGE - 5}, now)
check("a request from the time it slept isn't run late, and the phone is told so", remote.requests.empty() and "asleep" in sent[0], sent)
remote.take({"event": "message", "message": "lock the Mac", "time": now - 5}, now)
check("a fresh one is", remote.requests.get_nowait() == "lock the Mac")
hung = []
remote._line = SimpleNamespace(shutdown=lambda how: hung.append(how)); phone_remote._changed.clear()
power._handlers.clear(); power.on("woke", remote.reconnect); lid_closes(); sleeps(60); check("asleep, the line is left alone", not hung)
wakes(); check("on waking the dead line is hung up and opened again at once", hung and phone_remote._changed.is_set(), hung)

# ---- rules at a time of day
class Noon(real.datetime):
    at = real.datetime(2026, 12, 26, 12, 0)
    @classmethod
    def now(cls, tz=None): return cls.at


fired = []
rules.datetime, rules.fire = Noon, lambda r: fired.append(r["id"])
rules.load = lambda: [{"id": 1, "kind": "time", "value": "every day 12:10", "do": "x"}]
days = next(iter(rules.DAYS), None)
state = {}
rules._check(state); check("a rule for 12:10 waits at 12:00", not fired, fired)
Noon.at = real.datetime(2026, 12, 26, 12, 30); rules._check(state); rules._check(state)
check("slept through and woken 20 minutes late: once", fired == [1], fired)
fired.clear(); Noon.at = real.datetime(2026, 12, 26, 12, 50); rules._check({})
check("40 minutes late: not at all", not fired, fired)

# ---- work in progress holds the Mac awake
def held(): return dict(audio_power._held)
def in_force():
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    return any(f"pid {os.getpid()}(" in line and "PreventUserIdleSystemSleep" in line for line in out.splitlines())


check("nothing is held while there is nothing to do", not held() and not in_force(), held())
idle = main.IdleUnloader(60, lambda: None)
with idle.busy:
    check("a request holds it, and macOS says so", held() == {"a request": 1} and in_force(), held())
    check("somebody else can't take the lock meanwhile, nor holds anything", not idle.busy.acquire(blocking=False) and not idle.busy.acquire(timeout=.05) and held() == {"a request": 1}, held())
check("and lets go", not held() and not in_force(), held())
try:
    with idle.busy: raise RuntimeError
except RuntimeError:
    check("also when it fails", not held() and not idle.busy.locked(), held())
go, during = threading.Event(), []
task = tasks.TASKS.start("a page", lambda: (during.append(held()), go.wait(5)))
failing = tasks.TASKS.start("a broken one", lambda: 1 / 0)
time.sleep(.2); check("a task in the background holds it, a failed one no longer", held() == {"a task": 1}, held())
go.set(); task.over.wait(5); time.sleep(.1); check("until it is over", not held(), held())
import queue  # noqa: E402
q = queue.Queue(); writer = threading.Thread(target=lecture._writer, args=(q, SimpleNamespace(writeframes=lambda b: None, close=lambda: None))); writer.start()
time.sleep(.1); check("a recording holds it", held() == {"a recording": 1}, held())
q.put(None); writer.join(); check("until it is stopped", not held(), held())
from jarvis.demo import session  # noqa: E402
guard = next(c for c in vars(session).values() if isinstance(c, type) and "_guard" in vars(c))
over = threading.Event(); play = threading.Thread(target=guard._guard, args=(SimpleNamespace(over=over, file=folder / "none", started=time.monotonic(), ended=0, stopping=0, proc=None),)); play.start()
time.sleep(.1); check("a replay holds it", held() == {"a replay": 1}, held())
over.set(); play.join(); check("until it is over", not held(), held())

print(f"{good} of {good + bad} hold\n" + ("ALL PASSED" if not bad else f"{bad} FAILED"))
sys.exit(bool(bad))
