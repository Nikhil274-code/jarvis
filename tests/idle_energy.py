"""Jarvis's loops sleep until there is work (jarvis/power.py): that nothing is said late, twice or over a conversation, that what the
activity watcher counts is what the old look every two seconds counted, and that nothing runs while there is nothing to do. No app,
window, sound or microphone is touched; the network is a server inside this test.

    .venv/bin/python -m tests.idle_energy
"""
import http.server
import json
import random
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import attention, background, main, notices, phone_remote, power, rules, settings, study, tasks  # noqa: E402
from jarvis.tools import activity, timers  # noqa: E402

TMP = Path(tempfile.mkdtemp())
good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}")


def until(is_so, seconds=3.0):
    end = time.monotonic() + seconds
    while not is_so() and time.monotonic() < end:
        time.sleep(0.005)
    return bool(is_so())


def thread(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


def processor(fn, seconds):
    """Processor milliseconds this whole test spends while fn's loops have nothing to do for this long."""
    before = time.process_time()
    time.sleep(seconds)
    return (time.process_time() - before) * 1000


# ---- waiting
s, ended = power.Signal(), []
thread(lambda: ended.append((s.wait(20), time.monotonic())))
time.sleep(0.1); t0 = time.monotonic(); power.happened("woke")
check("waking up ends a wait, with nothing set", until(lambda: ended) and ended[0][0] is False and ended[0][1] - t0 < 0.2, ended)
s.set(); check("a signal set beforehand is not lost", s.wait(5) is True)
beat = (time.monotonic() + power.to_next(60) + 30) % 60
check("loops share one beat", abs(beat - 30) < 0.01, beat)
check("a wait that ended a hair early isn't followed by another at once", all(6 <= power.to_next(60) <= 66 for _ in range(1000)))
heard = []
power.on("test", lambda: 1 / 0); power.on("test", lambda: heard.append(1)); power.happened("test")
check("one listener's trouble doesn't keep it from the next", heard == [1])

# ---- a request Jarvis makes on its own
busy, ran = threading.Lock(), []
background.start(busy, lambda sentence, why: ran.append((sentence, time.monotonic(), busy.locked())))
time.sleep(0.05); t0 = time.monotonic(); background.submit("one", "rule 1")
check("runs at once when nobody talks, holding the conversation", until(lambda: ran) and ran[0][1] - t0 < 0.2 and ran[0][2], ran)
time.sleep(background.BEAT + 0.1)
busy.acquire(); background.submit("two", "rule 1"); background.submit("two", "rule 2"); background.submit("three", "rule 1"); time.sleep(0.6)
check("nothing runs during a conversation", len(ran) == 1, ran)
t0 = time.monotonic(); busy.release()
check("then each once, in order", until(lambda: len(ran) == 3) and [r[0] for r in ran] == ["one", "two", "three"], ran)
check("a breath after the conversation, no more", background.BEAT <= ran[1][1] - t0 < background.BEAT + 0.3, ran[1][1] - t0)

# ---- a finished background task, and trouble with something being played
told, trouble = [], []
idle = SimpleNamespace(busy=threading.Lock(), touch=lambda: None)
conv = SimpleNamespace(tell_finished_tasks=lambda: told.extend((t.label, time.monotonic()) for t in tasks.TASKS.ready()))
speaker = SimpleNamespace(preload=lambda: None, say=lambda text: trouble.append(text), mark=lambda: SimpleNamespace(wait=lambda: None))
main.demo.on_trouble = tasks.TASKS.finished.set
thread(main.deliver_while_asleep, idle, speaker, conv)
go = threading.Event(); tasks.TASKS.start("flight search", lambda: go.wait(5)); time.sleep(0.1)
check("nothing is told before it is done", not told)
t0 = time.monotonic(); go.set()
check("a finished task is told at once", until(lambda: told) and told[0][1] - t0 < 0.3, told)
idle.busy.acquire(); tasks.TASKS.start("page", lambda: "r"); time.sleep(0.4)
check("not over a conversation", len(told) == 1)
taken = tasks.TASKS.ready(); idle.busy.release(); time.sleep(background.BEAT + 0.3)
check("nor again when the conversation told it itself", len(taken) == 1 and len(told) == 1, told)
idle.busy.acquire(); tasks.TASKS.start("price", lambda: "r"); time.sleep(0.1); idle.busy.release()
check("else right after it, once", until(lambda: len(told) == 2) and not time.sleep(0.6) and len(told) == 2, told)
main.demo.SESSION._trouble("I stopped: the window is gone.")
check("trouble during playback is said without anyone asking", until(lambda: trouble, 1) and len(trouble) == 1, trouble)
cancelled = tasks.TASKS.start("quiet", lambda: time.sleep(0.2)); tasks.TASKS.cancel(cancelled); time.sleep(0.4)
check("a cancelled task says nothing", len(told) == 2, told)

# ---- the models are given back
unloaded = []
unloader = main.IdleUnloader(0.5, lambda: unloaded.append(time.monotonic()))
time.sleep(0.7); check("nothing to unload before the first request", not unloaded and not unloader.loaded)
unloader.touch(); time.sleep(0.3); unloader.touch(); last = time.monotonic()
check("unloaded once the quiet has lasted", until(lambda: unloaded, 2) and 0.45 < unloaded[0] - last < 0.8, unloaded)
time.sleep(0.7); check("only once", len(unloaded) == 1 and not unloader.loaded, unloaded)
unloader.touch()
with unloader.busy:
    time.sleep(0.7); unloader.touch()
time.sleep(0.2); check("not right behind a long conversation", len(unloaded) == 1)
check("but after it", until(lambda: len(unloaded) == 2, 2))

# ---- notices
notices.SOUND = str(TMP / "none.aiff"); real_run = subprocess.run
notices.subprocess = SimpleNamespace(run=lambda *a, **k: None)
settings_on, settings.on = settings.on, lambda *a, **k: True
attention.LOG = TMP / "attention.jsonl"; notices._still_true = lambda key: True
state = {"moment": attention.Moment(hour=12)}
attention.moment = lambda quiet_hours=False: state["moment"]
said, talk = [], threading.Lock()
thread(notices.deliver, talk, lambda text: said.append((text, time.monotonic())), lambda text: None)
time.sleep(0.1); t0 = time.monotonic(); notices.post("a-1", "A."); time.sleep(0.2); notices.post("b-1", "B."); notices.post("a-1", "A.")
check("what is posted together is said together, once, as soon as before", until(lambda: said, 3) and said[0][0] == "A. B." and said[0][1] - t0 < 3, said)
attention._spoke_at = -1e9
talk.acquire(); notices.post("c-1", "C."); time.sleep(notices.GATHER + 0.5)
check("a notice waits for the end of a conversation", len(said) == 1, said)
t0 = time.monotonic(); talk.release()
check("and comes soon after it", until(lambda: len(said) == 2, 4) and said[1][1] - t0 < 3.5, said)
state["moment"] = attention.Moment(hour=12, away=True); notices.post("d-1", "D."); time.sleep(notices.GATHER + 0.3)
check("nobody there: kept", len(said) == 2, said)
state["moment"] = attention.Moment(hour=12); t0 = time.monotonic(); power.happened("unlocked")
check("said as soon as they are back", until(lambda: len(said) == 3, 4) and said[2][1] - t0 < 2, said)

there, looked = {"now": False}, []
real_attended, power.attended = power.attended, lambda: there["now"]
notices.SETTLED, notices.battery = 0.4, lambda: looked.append(("battery", time.monotonic()))
for kind in ("calendar", "screen_time", "morning", "deadlines", "ahead"):
    setattr(notices, f"check_{kind}", lambda now, kind=kind: looked.append((kind, time.monotonic())))
thread(notices.watch); time.sleep(0.2)
check("locked: only the battery is looked at", {k for k, _ in looked} == {"battery"}, looked)
looked.clear(); power.happened("battery"); check("and that when it changes", until(lambda: looked, 1) and looked[0][0] == "battery", looked)
looked.clear(); there["now"] = True; t0 = time.monotonic(); power.happened("unlocked")
check("the rest once someone is back, when the network has had a moment", until(lambda: len(looked) == 6, 2) and all(t - t0 >= 0.4 for k, t in looked if k == "morning"), looked)
time.sleep(0.1); looked.clear(); t0 = time.monotonic(); power.happened("woke")
check("so also after a sleep without a lock", until(lambda: any(k == "morning" for k, _ in looked), 2) and looked[-1][1] - t0 >= 0.4, looked)
power.attended = real_attended

# ---- the front app and the clipboard: the same day, watched the old way and the new
DAY, STEP = 3 * 3600, 0.5
rng = random.Random(7)


def a_day():
    """(start, app, someone's hands on it, locked) stretches, and the moments of keys and clicks."""
    t, stretches, keys = 0.0, [], []
    while t < DAY:
        kind = rng.choices(["use", "read", "gone", "locked"], [6, 3, 1, 1])[0]
        long = {"use": rng.uniform(5, 400), "read": rng.uniform(20, 110), "gone": rng.uniform(200, 1500), "locked": rng.uniform(60, 1500)}[kind]
        app = rng.choice(["Code", "Safari", "WhatsApp", "Notes", "Spotify"]) if kind in ("use", "read") or not stretches else stretches[-1][1]
        stretches.append((t, app, kind))
        keys.append(t + 0.01)  # the switch itself, the lock, the return
        if kind == "use":
            at = t
            while (at := at + rng.expovariate(1 / 4)) < t + long:
                keys.append(at)
        t += long
    return stretches, sorted(keys)


stretches, keys = a_day()


def world(t):
    app, kind = next((a, k) for s, a, k in reversed(stretches) if s <= t)
    idle = t - next((k for k in reversed(keys) if k <= t), 0.0)
    return app, idle, kind == "locked"


def old_way():
    spent = Counter()
    for i in range(int(DAY / 2)):
        app, idle, locked = world((i + 1) * 2.0)
        if not (idle > activity.IDLE_SECONDS or locked):
            spent[app] += 2
    return spent


clock = SimpleNamespace(t=0.0)
activity._front = lambda: (world(clock.t)[0], 1)
activity._idle = lambda: world(clock.t)[1]
power.attended = lambda: not world(clock.t)[2]
activity._Clipboard = lambda: SimpleNamespace(check=lambda: looks.append(clock.t))
activity.ACTIVITY_DIR, activity.REMINDERS_FILE, activity.BROWSERS = TMP / "activity", TMP / "reminders.json", set()
opened, spoken, looks = [], [], []
activity._say = lambda text: spoken.append((clock.t, text))
from jarvis import habits  # noqa: E402
habits.seen = lambda app, now=None: opened.append(app)
study.STATE_FILE = TMP / "study.json"
power._keys = True


def new_way():
    """The watcher itself, on the pretend clock: looks where a key, a click or a lock brings one, and otherwise on its own beat."""
    activity._today, activity._today_date = {"apps": {}, "sites": {}}, datetime.now().date()
    activity._recent_switches.clear()
    watch, asked = activity._Watch(0.0), []
    pending = [k + 1.0 for i, k in enumerate(keys)] + [s for s, _, kind in stretches if kind == "locked"]
    pending = sorted(pending)
    last_sent, i = -10.0, 0
    while clock.t < DAY:
        wait = []
        watch.wait(SimpleNamespace(wait=wait.append))
        tick = clock.t + wait[0]
        while i < len(pending) and pending[i] < max(clock.t, last_sent + 2):
            i += 1
        if i < len(pending) and pending[i] <= tick:
            clock.t = last_sent = pending[i]
        else:
            clock.t = tick
        watch.look(clock.t)
    return Counter(activity._today["apps"])


power.time = SimpleNamespace(monotonic=lambda: clock.t, sleep=time.sleep, time=time.time)
(TMP / "reminders.json").write_text(json.dumps([{"app": "Spotify", "text": "to skip the ads"}]))
old, new = old_way(), new_way()
power.time = time
off = {app: round(new[app] - old[app]) for app in old}
check("time per app as before, within 1% and 10 s a switch at most", sum(abs(v) for v in off.values()) <= 0.01 * sum(old.values()) + 10, (dict(old), off))
print(f"  3 pretend hours: {sum(old.values()):.0f} s counted before, {sum(new.values()):.0f} s now; {int(DAY / 2)} looks before, {len(looks)} now")
apps_in_order = [a for i, (s, a, k) in enumerate(stretches) if k != "locked" and (i == 0 or a != stretches[i - 1][1])]
check("the last apps used are the same", list(activity.recent_switches.__globals__["_recent_switches"])[-1][1] == apps_in_order[-1], list(activity._recent_switches))
first = next(s for s, a, k in stretches if a == "Spotify" and k in ("use", "read"))
check("an app reminder comes when its app does, once", len(spoken) == 1 and 0 <= spoken[0][0] - first <= 3.1, (first, spoken))
check("the day was saved", json.loads(next((TMP / "activity").glob("*.json")).read_text())["apps"].keys() == new.keys())
activity.power.attended = lambda: True

w = activity._Watch(0.0); clock.t = 0.0; looks.clear()
w.coming, w.until, w.away = 99, 20.0, False
waits = []; w.wait(SimpleNamespace(wait=waits.append)); check("an app whose window is still to come is looked for every 2 s", waits == [2], waits)
w.look(1.0); check("until it is there, or 20 s have gone", w.coming == 99 and (w.look(21.0), w.coming)[1] == 0)
study._save({"on": True, "until": None}); w.look(22.0); waits.clear(); w.wait(SimpleNamespace(wait=waits.append))
check("while studying it looks as often as before", waits == [2] or w.away, (waits, w.away)); study._save({"on": False})

# ---- rules
rules.RULES_FILE = TMP / "rules.json"; fired = []
rules.fire = lambda rule: fired.append(rule["value"]); activity._away = lambda: False
noon = datetime(2026, 12, 24, 12, 0, 0); rule = lambda kind, value, **k: {"id": 1, "kind": kind, "value": value, "do": "x", **k}
check("no rules: nothing to look at", rules._next_check([], noon) is None and rules._next_check([rule("time", "every day 13:00", paused=True)], noon) is None)
check("a time rule is looked at when it is due", 20 <= rules._next_check([rule("time", "every day 12:00")], noon - timedelta(seconds=20)) <= 20.2 or power.to_next(60) < 20.2)
check("apps every 3 s while someone is there", rules._next_check([rule("app_opened", "Code")], noon) <= 3.3)
level = {"now": (80, False)}; notices.battery = lambda: level["now"]
rules.start(); time.sleep(0.1); rules._save([rule("charger", "plugged")]); time.sleep(0.1)
level["now"] = (80, True); t0 = time.monotonic(); power.happened("battery")
check("the charger is noticed when macOS tells of it", until(lambda: fired, 1) and time.monotonic() - t0 < 0.3 and fired == ["plugged"], fired)
rules._save([])

# ---- timers
rung = []; timers._announce = lambda text: rung.append((text, time.monotonic())); timers.SAVE_FILE = TMP / "timers.json"
now = SimpleNamespace(ahead=timedelta(0))
timers.datetime = type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime.now(tz) + now.ahead)})
timers._start("alarm", datetime.now() + timedelta(minutes=30)); time.sleep(0.1)
check("an alarm waits", not rung)
now.ahead = timedelta(minutes=31); t0 = time.monotonic(); power.happened("woke")  # the Mac slept through it
check("one slept through is told on waking", until(lambda: rung, 2) and rung[0][1] - t0 < 0.3, rung)
timers._start("tea timer", datetime.now() + now.ahead + timedelta(minutes=5)); t0 = time.monotonic(); timers.cancel_timer("tea")
check("cancelling still works", not timers._timers)


# ---- the phone
class Topic(http.server.BaseHTTPRequestHandler):
    opened, lines, close = [], [], threading.Event()

    def do_GET(self):
        Topic.opened.append((time.monotonic(), self.path))
        if Topic.refuse:
            self.send_error(503)
            return
        self.send_response(200); self.end_headers()
        self.wfile.write(b'{"event":"open"}\n'); self.wfile.flush()
        since, sent = self.path.split("since=")[1], 0
        for line in [x for x in Topic.lines if x["id"] == since]:
            sent = Topic.lines.index(line) + 1
        while not Topic.close.is_set():
            while sent < len(Topic.lines):
                self.wfile.write(json.dumps(Topic.lines[sent]).encode() + b"\n"); self.wfile.flush(); sent += 1
            time.sleep(0.01)

    def log_message(self, *a): pass

    def handle(self):
        try:
            super().handle()
        except OSError:  # the line was hung up, which is what some of the checks are about
            pass


Topic.refuse = False
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Topic); server.daemon_threads = True; thread(server.serve_forever)
phone_remote.SERVER = f"http://127.0.0.1:{server.server_port}"
phone_remote.SETTINGS_FILE, phone_remote.SEEN_FILE = TMP / "ntfy.json", TMP / "seen.json"
asked = []; remote = phone_remote.Remote(lambda text, confirmer: asked.append((text, time.monotonic())) or "ok", send=lambda text, to=None: None)
power.on("woke", remote.reconnect); power.on("network", lambda up: remote.reconnect() if up else None)
thread(remote.work); thread(remote.listen); time.sleep(0.3)
check("phone control off: no connection", not Topic.opened)
t0 = time.monotonic(); phone_remote.turn_on()
check("turned on: connected at once", until(lambda: Topic.opened, 2) and Topic.opened[0][0] - t0 < 0.3)
message = lambda i, text: {"event": "message", "id": f"m{i}", "time": time.time(), "message": text}
time.sleep(0.1); t0 = time.monotonic(); Topic.lines.append(message(1, "lock my Mac"))
check("a command from the phone runs at once", until(lambda: asked, 2) and asked[0][1] - t0 < 0.3, asked)
n = len(Topic.opened); t0 = time.monotonic(); power.happened("woke")
check("after sleep the line is opened again at once", until(lambda: len(Topic.opened) > n, 2) and Topic.opened[-1][0] - t0 < 0.5, len(Topic.opened))
Topic.lines.append(message(2, "volume 20"))
check("nothing is run twice or missed", until(lambda: len(asked) == 2, 2) and not time.sleep(0.3) and [a[0] for a in asked] == ["lock my Mac", "volume 20"], asked)
Topic.refuse = True; tries = len(Topic.opened); power.happened("network", up=True); time.sleep(3.2)
check("a server that refuses isn't pressed: after 2 s, then longer", len(Topic.opened) - tries == 2, len(Topic.opened) - tries)
power.happened("network", up=False); time.sleep(4); tries = len(Topic.opened); time.sleep(1.5)
check("without a network it doesn't try", len(Topic.opened) == tries)
Topic.refuse = False; t0 = time.monotonic(); power.happened("network", up=True)
check("and connects the moment there is one", until(lambda: len(Topic.opened) > tries, 2) and Topic.opened[-1][0] - t0 < 0.3)
Topic.lines.append(message(3, "next song")); check("commands go on", until(lambda: len(asked) == 3, 2), asked)
phone_remote.turn_off(); Topic.close.set(); time.sleep(0.3); n = len(Topic.opened); time.sleep(0.5)
check("turned off: the line stays closed", len(Topic.opened) == n)

# ---- all of it together, with nothing to do
spent = processor(None, 5)
check("all these loops together cost next to nothing at rest", spent < 15, f"{spent:.1f} ms of processor time in 5 s")
print(f"  every loop above at rest: {spent:.1f} ms of processor time in 5 s")

# ---- the orb's process
from Foundation import NSDate, NSDistributedNotificationCenter, NSRunLoop  # noqa: E402
from AppKit import NSWorkspace  # noqa: E402
from jarvis.ui import events, mac_watch  # noqa: E402


def turn_loop(seconds):
    NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(seconds))


mac_watch.SESSION = {"com.jarvis.test.locked": "locked"}  # never the real name: the whole Mac would hear it
mac_watch.LOOK_AFTER, mac_watch.LOOK_EVERY = 0.2, 0.6
sent = []; mac = mac_watch.MacWatch.alloc().initWithSend_(lambda m: sent.append((time.monotonic(), m))); mac.start(keys=True)
check("it says that it is watching, and whether there is a network", [m["mac"] for _, m in sent] == ["ready", "network"], sent)
sent.clear(); NSWorkspace.sharedWorkspace().notificationCenter().postNotificationName_object_("NSWorkspaceDidWakeNotification", None)
NSDistributedNotificationCenter.defaultCenter().postNotificationName_object_userInfo_deliverImmediately_("com.jarvis.test.locked", None, None, False)
turn_loop(0.3); check("sleep and lock are passed on", {"woke", "locked"} <= {m["mac"] for _, m in sent}, sent)
turn_loop(0.8); sent.clear(); t0 = time.monotonic()
typed = 0
while time.monotonic() < t0 + 1:
    typed += 1; mac.touched(4242 if typed == 3 else 0); turn_loop(0.005)
turn_loop(0.8); looks_sent = [(t, m) for t, m in sent if m["mac"] == "look"]
check("a second of typing makes two or three looks, the first a breath after it starts", typed >= 5 and 2 <= len(looks_sent) <= 4 and 0.15 < looks_sent[0][0] - t0 < 0.4, (typed, looks_sent))
check("the app that came forward is named", any(m["pid"] == 4242 for _, m in looks_sent), looks_sent)
check("what is typed isn't", all(set(m) <= {"mac", "pid"} for _, m in looks_sent))
sent.clear(); mac.level = (1, False); mac._battery_changed(); mac._battery_changed()
check("the battery is told of once per change", [m["mac"] for _, m in sent if m["mac"] == "battery"] == ["battery"], sent)

import io  # noqa: E402
from contextlib import redirect_stdout  # noqa: E402
from jarvis.ui import app as orb  # noqa: E402
lines = io.StringIO(); controller = orb.Controller.alloc().init()  # without its windows and menu
with redirect_stdout(lines):
    controller._watch_mac(); turn_loop(0.1)
lines = lines.getvalue().splitlines(keepends=True)
check("the orb's process says it in lines Jarvis reads", [json.loads(x)["mac"] for x in lines][:2] == ["ready", "network"], lines)
heard, gone = [], power.orb_gone; power.orb_gone = lambda: heard.append("gone"); power.on("woke", lambda: heard.append("woke")); events.on("mute", lambda: heard.append("mute"))
orb_process = events.OrbProcess.__new__(events.OrbProcess); orb_process.alive, orb_process.closing = True, False
orb_process.proc = SimpleNamespace(stdout=[*lines, '{"mac": "woke"}\n', "a log line\n", '{"cmd": "mute"}\n'], wait=lambda: 0)
orb_process._read_commands(); power.orb_gone = gone
check("Jarvis takes them in, the menu still works, and an orb that dies is noticed", heard == ["woke", "mute", "gone"] and power.online() is not None, heard)

check("the level is worked out only while it is shown", not events.wants_level())
events._ui = SimpleNamespace(send=lambda m: None, level=lambda *a: None)
check("not while asleep", (events.state("asleep"), events.wants_level())[1] is False and events.wants_level("voice"))
check("but while listening", (events.state("listening"), events.wants_level())[1] is True); events._ui = None

PAGE = (Path(__file__).resolve().parent.parent / "jarvis/ui/orb.html").read_text().split("<script>")[1].split("</script>")[0].replace('"use strict";', "")
js = """
var queue = [], drawn = 0, now = 0, timers = [];
var gl = new Proxy({}, {get: (t, k) => k === 'drawArrays' ? () => { drawn++ } : /^get(Shader|Program)Param/.test(String(k)) ? () => true : /^[A-Z_]+$/.test(String(k)) ? 1 : () => 1});
var stubGl = null, screenCanvas = {getContext: () => gl, style: {}, clientWidth: 180, clientHeight: 180, width: 0, height: 0};
var document = {getElementById: () => screenCanvas}, window = {devicePixelRatio: 2}, performance = {now: () => now};
var matchMedia = () => ({matches: false}), requestAnimationFrame = f => queue.push(f);
var setTimeout = () => 0, clearTimeout = () => 0, setInterval = () => 0, clearInterval = () => 0;
(function () {""" + PAGE + """})();
function frames(ms) { for (var end = now + ms; now < end && queue.length;) { now += 16; var f = queue; queue = []; f.forEach(g => g(now)); } }
window.jarvis.set({state: 'listening'}); frames(1000); var shown = drawn;
window.jarvis.set({state: 'asleep'}); frames(5000); var left = queue.length, after = drawn; frames(5000);
JSON.stringify([shown, left, drawn - after]);
"""
(TMP / "orb.js").write_text(js)
answer = real_run(["osascript", "-l", "JavaScript", str(TMP / "orb.js")], capture_output=True, text=True, timeout=20)
shown, left, after = json.loads(answer.stdout or "[0, -1, -1]")
check("the orb draws while listening", shown > 30, (shown, answer.stderr))
check("and no frame is even asked for once it has faded", left == 0 and after == 0, (left, after))

# ---- without the orb's process
power.POLL_SECONDS = 0.1; seen = []
power.on("look", lambda pid=0: seen.append("look")); power.on("battery", lambda: seen.append("battery"))
power.battery = lambda: level["now"]; power._keys = True; power.happened("network", up=False)
power.orb_gone(); time.sleep(0.35); level["now"] = (79, True); time.sleep(0.25)
check("Jarvis then looks for itself", "look" in seen and seen.count("battery") == 1 and power.sees_input(), seen)
check("and no longer believes there is no network", power.online() is None)

print(f"{good} good, {bad} bad")
sys.exit(bool(bad))
