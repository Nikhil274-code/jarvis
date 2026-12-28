"""Faults at every moment of adding a calendar event or sending a message: never twice, never a false "done". Real processes that die
(os._exit) or race each other; the calendar, the sent messages and the journal are files in a throwaway folder.

    .venv/bin/python tests/crash_recovery.py
"""
import json, os, subprocess, sys, tempfile, threading, time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
if len(sys.argv) > 1:
    folder, tool, how, args = Path(sys.argv[1]), sys.argv[2], sys.argv[3].split("+"), json.loads(sys.argv[4])
    from jarvis import apple_data, journal, tools  # noqa: F401  the app has every tool loaded before its first request; two threads loading them here at once deadlocked (1 run in 3)
    journal.DB = folder / "journal.sqlite3"
    done = folder / "done.jsonl"
    apple_data.in_app = lambda: True
    def events(day):
        if "blind" in how: raise PermissionError("no calendar access")
        rows = [json.loads(x) for x in done.read_text().splitlines()] if done.exists() else []
        return [(False, *map(int, r["time"].split(":")), r["title"]) for r in rows if r.get("title") and journal._event(r)["day"] == day.isoformat()]
    apple_data.day_events = events
    if tool == "recover":
        print(json.dumps([t for _, t in journal.recover()])); sys.exit()
    stop, asked = threading.Event(), []
    if "stopped" in how: stop.set()
    def act(**a):
        if "die-before" in how: os._exit(9)
        if "timeout-before" in how: raise TimeoutError("timed out")
        if "slow" in how: time.sleep(0.6)
        journal.dispatching()
        if "die-between" in how: os._exit(9)
        if "refused" in how: raise journal.NotDone("Calendar refused the event")
        with done.open("a") as f: f.write(json.dumps(a) + "\n"); f.flush(); os.fsync(f.fileno())
        if "die-after" in how: os._exit(9)
        if "stop-after" in how: stop.set()
        if "timeout" in how: raise TimeoutError("timed out")
        if "reset" in how: raise ConnectionResetError("Connection reset by peer")
        if "odd" in how: raise RuntimeError("something else")
        journal.accepted()
        return "Added."
    if tool == "plan":
        work = journal.begin(["open Notes", "add lunch at one", "text Mom"]); journal.step_done(work, 1); os._exit(9)
    ask = None if "nobody" in how else lambda q: asked.append(q) or "yes" in how
    if "twins" in how:  # two requests in one Jarvis: the conversation and a rule in the background
        with ThreadPoolExecutor(2) as pool:
            rs = list(pool.map(lambda _: journal.run(tool, act, args, ask, stop), range(2)))
        print(json.dumps([[r.text, r.status, asked] for r in rs])); sys.exit()
    try:
        r = journal.run(tool, act, args, ask, stop); print(json.dumps([r.text, r.status, asked]))
    except Exception as e:
        print(json.dumps([str(e), "failed", asked]))
    sys.exit()
results = []
def step(folder, tool, how="", **args):
    p = subprocess.run([sys.executable, __file__, str(folder), tool, how, json.dumps(args)], capture_output=True, text=True)
    if p.returncode not in (0, 9): raise SystemExit(p.stderr)
    return json.loads(p.stdout.splitlines()[-1]) if p.returncode == 0 else None
def count(f): return len((f / "done.jsonl").read_text().splitlines()) if (f / "done.jsonl").exists() else 0
def states(f):
    import sqlite3
    db = sqlite3.connect(f / "journal.sqlite3"); rows = [r[0] for r in db.execute("SELECT state FROM operations ORDER BY at")]; db.close(); return rows
tomorrow = (date.today() + timedelta(days=1)).isoformat()
WORDS = [("Dentist", "tomorrow", "17:00"), ("Team lunch", tomorrow, "13:00"), ("Call with Advik", "tomorrow", "09:30"), ("Gym", tomorrow, "18:15"), ("Flat viewing", "tomorrow", "11:00")]
def scenario(case):
    title, day, at = case
    ev = dict(title=title, day=day, time=at); again = dict(title=title.lower(), day=tomorrow if day == "tomorrow" else "tomorrow", time=at)
    msg = dict(name="Mom", message=f"{title} is at {at}", send=True)
    out = []
    def check(name, ok, got=""): out.append((f"{title}: {name}", bool(ok), str(got)))
    def fresh(): return Path(tempfile.mkdtemp(dir=BASE))
    f = fresh(); step(f, "add_event", "die-after", **ev); news = step(f, "recover"); r = step(f, "add_event", **again)
    check("event saved, then died, asked again: one event", count(f) == 1 and news == [] and "already" in r[0], (count(f), news, r))
    f = fresh(); step(f, "add_event", "die-after", **ev); r = step(f, "add_event", **again)
    check("the same without the start-up look", count(f) == 1 and r[1] == "verified", r)
    f = fresh(); step(f, "add_event", "die-before", **ev); news = step(f, "recover"); r = step(f, "add_event", **again)
    check("died before anything went out: told, then added when asked", count(f) == 1 and "isn't done" in news[0] and r[1] == "verified", (news, r))
    f = fresh(); step(f, "add_event", "die-between", **ev); r = step(f, "add_event", **again)
    check("died as it went out, calendar says no: added once", count(f) == 1 and r[2] == [], r)
    for fault in ("timeout", "reset", "odd"):
        f = fresh(); a = step(f, "add_event", fault, **ev); r = step(f, "add_event", **again)
        check(f"event, {fault} after it was saved: seen, not repeated", count(f) == 1 and a[1] == "verified" and "already" in r[0], (a, r))
        f = fresh(); a = step(f, "message_chat", fault, **msg); r = [step(f, "message_chat", **msg) for _ in range(3)]
        check(f"message, {fault} after it left: three more requests send nothing", count(f) == 1 and a[1] == "unconfirmed" and all(x[1] == "unconfirmed" and "Do it again anyway?" in x[2][0] for x in r), (a, r))
        check(f"message, {fault}: nobody there to ask: not repeated", step(f, "message_chat", "nobody", **msg)[1] == "unconfirmed" and count(f) == 1)
        r = step(f, "message_chat", "yes", **msg); check(f"message, {fault}: repeated only on an informed yes", count(f) == 2 and len(r[2]) == 1, r)
    f = fresh(); a = step(f, "message_chat", "timeout-before", **msg); r = step(f, "message_chat", **msg)
    check("timeout before it went out: a plain failure, may be tried again", a[1] == "failed" and count(f) == 1 and r[2] == [], (a, r))
    f = fresh(); step(f, "message_chat", "die-after", **msg); news = step(f, "recover"); r = step(f, "message_chat", **msg)
    check("message out, then died: uncertainty said, not repeated", count(f) == 1 and "can't tell" in news[0] and r[1] == "unconfirmed", (news, r))
    check("the words of the message are not in the journal", title.encode() not in (f / "journal.sqlite3").read_bytes())
    f = fresh(); step(f, "message_chat", "die-after", **msg)
    import sqlite3
    db = sqlite3.connect(f / "journal.sqlite3"); db.execute("UPDATE operations SET at='2026-01-01T00:00:00', started=1"); db.commit(); db.close()
    step(f, "add_event", **ev); step(f, "recover"); r = step(f, "message_chat", **msg)
    check("a year-old unknown outcome still asks first", len([x for x in (f / 'done.jsonl').read_text().splitlines() if 'message' in x]) == 1 and r[2], r)
    for what, a in (("message_chat", msg), ("add_event", ev)):
        f = fresh(); r = step(f, what, "twins+slow", **a)
        check(f"{what}: two identical requests at once in one Jarvis: one goes", count(f) == 1 and sorted(x[1] for x in r)[0] == "blocked", r)
        f = fresh()
        with ThreadPoolExecutor(3) as pool: r = list(pool.map(lambda _: step(f, what, "slow+nobody", **a), range(3)))
        check(f"{what}: three processes at once: one goes", count(f) == 1, r) if what == "add_event" else check(f"{what}: three processes at once: none doubled while one runs", count(f) - sum(x[1] == "returned" for x in r) == 0, (count(f), r))
    f = fresh(); r = step(f, "message_chat", "stopped", **msg); check("stopped before it went out: nothing went", count(f) == 0 and r[1] == "blocked" and states(f) == ["CANCELLED"], (r, states(f)))
    f = fresh(); r = step(f, "message_chat", "stop-after", **msg); check("stopped too late: says so", count(f) == 1 and r[0].startswith("Too late to stop"), r)
    f = fresh(); step(f, "add_event", "reset", **ev); r = step(f, "add_event", "blind", **ev); check("calendar can't be read: asks, adds nothing", count(f) == 1 and r[1] == "unconfirmed", r)
    f = fresh(); step(f, "add_event", "refused", **ev); r = step(f, "add_event", **ev); step(f, "add_event", **{**ev, "time": "20:00"})
    check("refused by the app, asked again: added once; another time is another event", count(f) == 2 and r[1] == "verified", r)
    f = fresh(); step(f, "plan"); news = step(f, "recover")
    check("three steps, cut off after one: says which are done, once", "Finished: open Notes. Not finished: add lunch at one, then text Mom" in news[0] and step(f, "recover") == [], news)
    return out
with tempfile.TemporaryDirectory() as BASE, ThreadPoolExecutor(5) as pool:
    for rows in pool.map(scenario, WORDS): results += rows
bad = [r for r in results if not r[1]]
for name, ok, got in results if "-v" in sys.argv else bad: print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{got[:400]}]"))
print(f"{len(results) - len(bad)} of {len(results)} hold\n" + ("ALL PASSED" if not bad else f"{len(bad)} FAILED")); sys.exit(bool(bad))
