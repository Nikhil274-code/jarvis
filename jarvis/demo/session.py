"""One demonstration at a time: watching, what was shown, and the playing of it. The only part the rest of Jarvis talks to.

    command(said, agent)   the reply to a sentence that is about this ("" = done, nothing to say), or None when it isn't
    stop(why)              from any thread, at once: the stop key, the stop control, "stop"
    open()                 True while Jarvis must keep listening without its name being said

Speaks only for a question, trouble, or what was asked. Everything heavy is imported when it is first needed.
"""

import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

from jarvis.audio.power import awake
from jarvis.config import ROOT, load_config
from jarvis.confirm import ask_for
from jarvis.demo import edits, read, steps, task
from jarvis.demo.given import Given
from jarvis.demo.given import front as given_front
from jarvis.demo.read import Wish

NEWLY = 180.0  # so long after a showing or a playing every short sentence is read as possibly about it (one short question each)
FRESH = 900            # what was shown this long ago is still "that"
RECENT = 120           # a playing that ended this recently is what "another five minutes" is about
DANGER_MOST = 20       # how often something that sends or deletes may be repeated on one yes
SILENT_MOST = 5.0      # a player that gave no sign of life for this long is stopped from outside
UNSURE_MOST = 3        # so many it wasn't sure of and none it was: the user is told, once
OPEN_MOST = 600        # listening without the name goes on this long into a playing; after that "Jarvis, stop" (and the stop key) do it
GOES_ON = 1000         # values worked out ahead for a number or a date that goes on by itself
NOT_YET = "I can't wait for things to come up yet. I can repeat what you show me: a number of times, for some time, or until something appears."
HOW = ("times", "seconds", "forever", "speed", "gap", "until", "exact", "rows", "known", "each")   # what is kept of the way a routine is played
# "Continue from where you stopped" when nothing is being played: about a playing that ended before it was through, and nothing else.
GO_ON_RE = re.compile(r"^\W*(?:\w+\W+){0,3}?(?:continue|carry on|go on|keep going|resume|pick up)(?:\W+(?:with|it|that|this|them|entering|typing|filling|the (?:routine|task|rows?|entries|list|table|rest)))*\W+(?:(?:from\W+)?where (?:you|we|i|it|that)\b|from there\b)", re.I)
NOTHING = "I haven't watched you do anything yet. Say watch me, and show me."

on_trouble = None      # main sets it: called when there is a note to say
on_outline = None      # main sets it: (what is pointed out: [x, y, width, height, sure] in points of the screen)
on_change = None       # main sets it: (state, text, pid of the player or None) for the sign on the screen


class Replay:
    """One run of the player, and the two eyes on it: what it says, and whether it still says anything."""

    def __init__(self, job: dict, about: str, changed, name="", guarded=False, command=None):
        self.job, self.about, self.changed, self.name, self.guarded = job, about, changed, name, guarded
        self.spotted = self.doubts = self.counted = lambda _replay: None
        self.shown, self.wish, self.task = job["demo"], None, None   # the steps before each round's values were put in; what was asked for; whose showing it is
        self.state, self.why, self.told = "starting", "", {}
        self.trouble, self.pressed, self.found, self.pieces = "", 0, 0, []
        self.status, self.answered, self.failed = {}, threading.Event(), ""   # what it last said of itself; the last thing that went wrong
        self.started, self.ended = time.monotonic(), 0.0
        self.stopping = 0.0
        self.file = Path(tempfile.mkstemp(prefix="jarvis-held-")[1])
        self.over = threading.Event()
        self.lock = threading.Lock()
        self.proc = subprocess.Popen(command(str(self.file)) if command else [sys.executable, "-m", "jarvis.demo.play", str(self.file)], cwd=ROOT, text=True, bufsize=1,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self._send(job)
        threading.Thread(target=self._listen, name="replay", daemon=True).start()
        threading.Thread(target=self._guard, name="replay-watchdog", daemon=True).start()

    def _send(self, what: dict):
        try:
            with self.lock:
                self.proc.stdin.write(json.dumps(what) + "\n")
                self.proc.stdin.flush()
        except (OSError, ValueError):  # it is over already
            pass

    def order(self, do: str, **more):
        if do == "stop":
            self.stopping = self.stopping or time.monotonic()
        self._send({"do": do, **more})

    def ask(self) -> dict:
        """Where it stands, as the player itself says; what it said last when it doesn't answer at once."""
        if self.live:
            self.answered.clear()
            self._send({"do": "status"})
            self.answered.wait(0.6)
        return self.status

    def pointed(self) -> list[dict]:
        """What is pointed out right now: {"example", "box", "sure"}."""
        self.answered.clear()
        self.pieces = []
        self._send({"do": "piece"})
        self.answered.wait(1)
        return self.pieces

    @property
    def live(self) -> bool:
        return not self.over.is_set()

    def _listen(self):
        for line in self.proc.stdout:
            try:
                got = json.loads(line)
            except ValueError:
                print(f"[demo] {line.rstrip()}")
                continue
            if "status" in got:
                self.status = got["status"]
                self.answered.set()
            if "there" in got:
                if on_outline is not None and self.live:
                    on_outline(got["there"])
            elif "piece" in got:
                self.pieces = got["piece"]
                self.answered.set()
            elif "seen" in got:
                self.found = got["seen"]
                self.counted(self)
                if self.job.get("each") == "tell":
                    self.spotted(self)
            elif "unsure" in got:
                if got["unsure"] == UNSURE_MOST and not self.pressed:
                    self.doubts(self)
            elif "pressed" in got:
                self.pressed = got["pressed"]
            elif "paused" in got:
                self.state, self.why, self.trouble = "paused", got["paused"], got["paused"] if got.get("trouble") else ""
                self.failed = self.trouble or self.failed
                self.changed(self)
            elif "over" in got:
                self.told = got
            elif "status" not in got:
                self.state, self.trouble, self.why = "playing", "", ""
                self.changed(self)
        self.proc.wait()
        if not self.told:  # it died: whatever it held is let go from here
            from jarvis.demo.play import Held, let_go_for
            left = let_go_for(self.file)
            print(f"[demo] the player ended without a word (code {self.proc.returncode}); let go of {left or 'nothing'}")
            try:
                done = Held(self.file).read()["rounds"]
            except (OSError, ValueError):  # it never got as far as filling it
                done = 0
            self.told = {"over": "stopped" if self.stopping else "it broke off unexpectedly", "rounds": done, "failed": not self.stopping}
        self.file.unlink(missing_ok=True)
        self.why, self.ended, self.state = self.told["over"], time.monotonic(), "over"
        self.over.set()
        if self.job.get("each") == "show" and on_outline is not None:
            on_outline([])
        print(f"[demo] played: {self.told}")
        self.changed(self)

    def rounds(self) -> int:
        """Rounds done, counted from the showing on."""
        return self.job["round"] + (self.told.get("rounds") if self.told else self.status.get("rounds") or 0)

    def broken_off(self) -> bool:
        """It ended before it was through."""
        return not self.live and self.told["over"] not in ("time", "times", "until", "last") and not self.told["over"].startswith("finished")

    @awake("a replay")
    def _guard(self):
        from jarvis.demo.play import Held
        while not self.over.wait(0.5):
            try:
                seen = Held(self.file).read()
                alive = seen["alive"] if seen["ok"] else 0
            except (OSError, ValueError):  # it hasn't got as far as filling it, and may hang right there
                alive = 0
            quiet = time.monotonic() - max(self.started, alive)
            if quiet > SILENT_MOST or self.stopping and time.monotonic() - self.stopping > 1:
                print(f"[demo] the player hasn't answered for {quiet:.1f} s; ending it")
                self.proc.terminate()
                if not self.over.wait(0.4):
                    self.proc.kill()
                    self.over.wait(2)
                return


def watches() -> bool:
    return bool((load_config().get("demonstrations") or {}).get("watch_for"))


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.recorder = None
        self.wish = Wish()              # what was said along with "watch me"
        self.replacing = None           # (routine or None, step number, what it was) while one step is shown again
        self.demo, self.demo_at, self.name = None, 0.0, ""
        self.replay: Replay | None = None
        self.note = ""                  # trouble nobody has been told of yet
        self.before: list = []          # what was shown before each change to it, newest last
        self.last_op, self.last_at = "", 0.0   # the last change to the steps, for "and the last one as well"
        self.task = None                # changes with each new showing or routine, not with changes to its steps
        self.earlier = None             # (demonstration, wish, name) from before this watching: it may be another showing of the same task
        self.repeated = False           # that one was played before this watching
        self.after = None               # (demonstration, rows) to go back to when a change was for one playing only
        self.given = Given(self)        # things shown by a picture instead of a click
        self.kept = None                # (what they said, the state, when, its reading) of a sentence that was read before its turn came
        self.asked = None               # (what they said, its reading, what was asked, when): the next sentence may be the answer

    # -- where things stand --
    def state(self) -> str:
        if self.recorder is not None:
            return "watching"
        if self.replay is not None and self.replay.live:
            return "paused" if self.replay.state == "paused" else "playing"
        return "shown" if self.demo and time.monotonic() - self.demo_at < FRESH else ""

    def open(self) -> bool:
        s = self.state()
        return s == "watching" or s in ("playing", "paused") and time.monotonic() - self.replay.started < OPEN_MOST

    def about(self) -> str:
        s = self.state()
        if s == "watching":
            return "Jarvis is watching them show something" + (", to be played " + self._amount(self.wish) if self.wish.amount() else "") + "."
        if s in ("playing", "paused"):
            each = self.replay.job.get("each")
            return (f"Jarvis is watching a window for a thing they showed it, to {EACH[each]} each time it comes up" if each else f"Jarvis is playing back {self.replay.about}") + (f", paused because: {self.replay.why or 'they asked'}." if s == "paused" else ".")
        if s:
            ended = self.replay is not None and time.monotonic() - self.replay.ended < RECENT
            return f"they showed Jarvis something a moment ago ({steps.describe(self.demo, 4)[:160]})" + (", and it was just played." if ended else "; it isn't being played.")
        return "nothing is being watched or played."

    @staticmethod
    def _amount(w: Wish) -> str:
        n = w.seconds
        return f"{w.times} times" if w.times else (f"for {n / 60:g} minutes" if n >= 60 else f"for {n:g} seconds") if n else \
            f"until {_until(w.until)}" if w.until else "until they stop it" if w.forever else "once"

    def _show(self):
        if on_change is None:
            return
        s = self.state()
        try:
            if s == "watching":
                r = self.recorder
                on_change("watching", f"Watching you in {r.target['app']}" if not r.several else "Watching you", None)
            elif s in ("playing", "paused"):
                where = self.replay.job["demo"]["app"]["name"]
                each = self.replay.job.get("each")
                doing = "Using your mouse and keyboard" if not each else "Pointing it out" if each == "show" else "Watching for it"
                on_change(s, f"Paused: {self.replay.why or 'say resume'}" if s == "paused" else f"{doing} in {where}" + (f" \u00b7 {self.replay.found}" if self.replay.found and each != "show" else ""), self.replay.proc.pid)
            else:
                on_change("", "", None)
        except Exception as e:  # the sign failing must not stop or start anything
            print(f"[demo] sign: {type(e).__name__}: {e}")

    def _changed(self, replay: Replay):
        if replay is not self.replay:
            return
        self._show()
        if replay.trouble and not replay.stopping:
            self._trouble(f"{replay.trouble} I've paused.")
        elif not replay.live:
            why = replay.why
            fine = bool(replay.stopping) or why in ("time", "times", "until", "last", "stopped") or why.startswith(("finished", "the stop", "told", "Jarvis is gone"))
            if replay.name:
                from jarvis.demo import saved
                if why in ("time", "times", "until", "last") or why.startswith("finished") or not fine:
                    saved.ran(replay.name, fine, "" if fine else why)
            with self.lock:
                if self.after:
                    (self.demo, self.wish.rows), self.after = self.after, None
            if not fine:
                self._trouble(f"I stopped: {why[0].lower() + why[1:] if not why.startswith('I') else why}".rstrip(".") + ".")

    def _trouble(self, text: str):
        print(f"[demo] {text}")
        self.note = text
        if on_trouble is not None:
            on_trouble()

    def take_trouble(self) -> str:
        with self.lock:
            text, self.note = self.note, ""
            return text

    # -- watching --
    def watch(self, wish: Wish, replacing=None) -> str:
        from jarvis.demo.place import Mac
        from jarvis.demo.record import Recorder
        if self.state() in ("playing", "paused"):
            self.stop("showing something new")
            self.replay.over.wait(2)
        self.repeated = self.replay is not None and self.replay.task is self.task
        earlier = (self.demo, self.wish, self.name) if self.state() == "shown" and not replacing else None
        if self.recorder is not None:
            self.recorder.close()
        mac = Mac()
        pid = mac.front()
        w = next((w for w in mac.windows() if w["pid"] == pid and w["layer"] == 0 and w["box"][2] > 60 and w["box"][3] > 60), None)
        if w is None:
            return "Open the window you want to show it in first."
        bundle = mac.bundle(pid)
        if bundle in steps.YOURS_APPS:
            return f"I don't watch in {w['app']}. That one stays yours."
        recorder = Recorder({"pid": pid, "app": w["app"], "bundle": bundle, "id": w["id"]}, mac, wish.apps, ended=self._watched_enough, looks=watches())
        recorder.moved_to = lambda app: self._show()
        if not recorder.start():
            return "I'm not allowed to see your clicks and keys. Turn Jarvis on under Accessibility and Input Monitoring in System Settings, Privacy and Security."
        with self.lock:
            self.recorder, self.wish, self.replacing, self.earlier = recorder, wish, replacing, earlier
            self.name = self.name if replacing else ""
        self._show()
        return "Watching."

    def _watched_enough(self, why):
        self._trouble(f"{why[0].upper() + why[1:]}, so I stopped watching. Say start to play it.")
        self._finish()

    def enough(self) -> str:
        """The sign's Done button. A step shown again waits for a yes, so that one is finished by voice."""
        return "" if self.replacing or self.recorder is None else self._finish()

    def _finish(self) -> str:
        """Ends the watching; "" when there is something to play."""
        with self.lock:
            recorder, self.recorder = self.recorder, None
        if recorder is None:
            return ""
        demo = recorder.result()
        print(f"[demo] watched: {len(demo['events'])} events, {len(steps.steps(demo['events']))} steps, {demo['seconds']:.1f} s in {demo['app']['name']}; "
              f"left out: {recorder.away} elsewhere, {recorder.private} private, {recorder.lost} lost")
        self._show()
        if not demo["events"]:
            return f"I didn't see you do anything{' in ' + demo['app']['name'] if recorder.away else ''}." + (" What you did was in another app; say it goes through several apps and show me again." if recorder.away else "")
        if recorder.lost:
            return "That was too fast for me to take in all of it, so I haven't kept it. Show me once more?"
        with self.lock:
            if self.replacing:
                self.demo, self.demo_at = demo, time.monotonic()
                return ""
            self.demo, self.demo_at, self.before, self.task, self.after = {**demo, "id": uuid.uuid4().hex[:12]}, time.monotonic(), [], object(), None
        return self._another() if self.earlier else ""

    def _another(self) -> str:
        """Was that a further showing of the task shown before it? The steps themselves say. A question comes back only when they were done in another order."""
        from jarvis.demo import align, data
        (before, wish, name), self.earlier = self.earlier, None
        if before["app"]["bundle"] != self.demo["app"]["bundle"]:
            return ""
        showings = [*(before["showings"] if "showings" in before and not before.get("edited") else [before]), self.demo]
        got = align.learn(showings, wish.known)
        if got["fit"] == "same" and self.repeated and not name and "learned" not in before and any(v["kind"] == "text" and data.going_on(v["texts"]) is None for v in task.varying(got["demo"]).values()):
            got["fit"] = "another text"   # the first was repeated as it was: this is what to repeat now, not what comes after it
        print(f"[demo] beside the showing before it: {got['fit']}")
        if got["fit"] == "same":
            self.before = [(before, wish.rows)]
            self.demo, self.wish, self.name = {**got["demo"], "id": before.get("id") or self.demo["id"]}, self._together(wish, self.wish), name
            self._sign(f"{len(showings)} showings of it now")
        elif got["fit"] == "order":
            self.asked = ("", Wish(do="noted"), "order", time.monotonic(), showings)
            return self.ASK["order"]
        return ""

    # -- playing --
    def play(self, demo: dict, wish: Wish, agent, name="", rounds=0, paused=False, *, by=1, at=0, fill=None, shown=None, asked=None) -> str:
        """rounds: how many were done already, when it goes on with changed steps. paused: it waits for "resume" first. by: rows further each round. at:
        the event the first round begins with. fill: each round's own values. shown: the steps before those were put in. asked: the wish it came from."""
        from jarvis import permissions
        if not permissions.accessibility_granted():
            return "I can't use the mouse or keyboard while Accessibility is off for me. It's in System Settings, Privacy and Security."
        listed = steps.steps(demo["events"])
        found = steps.dangers(demo) if wish.each in ("", "click") else []
        yours = {str(listed[i]["from"]): f"The next step is yours: {w}. Do it, then say resume." for i, d, w in found if d == "yours"}
        ask = list(dict.fromkeys(w for _, d, w in found if d == "ask"))
        if ask:
            what, times = " and ".join(ask[:3]), wish.times or (None if wish.amount() or wish.each else 1)   # each time it comes up is any number of times
            if not times or times > DANGER_MOST:
                return f"It would {what} each time, so tell me how many times, {DANGER_MOST} at most."
            if not ask_for(agent.confirmer, f"That will {what}{f', {times} times' if times > 1 else ''}, for real. Go ahead?"):
                return "Okay, I won't."
        number = None
        if wish.where:
            number, wrong = self._other_window(demo, wish.where)
            if wrong:
                return wrong
        cfg = load_config().get("demonstrations") or {}
        if self.state() in ("playing", "paused"):
            self.replay.order("stop", why="another one started")
            self.replay.over.wait(2)
        speed = wish.speed or wish.faster or 1.0
        job = {"demo": demo, "each": wish.each, "times": wish.times or (None if wish.amount() or wish.each else 1), "seconds": wish.seconds, "until": wish.until, "speed": speed,
               "gap": max(0.0, wish.every - demo["seconds"] / speed) if wish.every else wish.gap, "exact": wish.exact,
               "each_row": bool(wish.rows), "round": rounds, "paused": paused, "yours": yours, "window": number, "stop_key": cfg.get("stop_key", "escape"), "on_touch": cfg.get("when_you_touch", "pause")}
        if by != 1 or at or fill:
            job |= {"by": by, "at": at, "fill": fill}
        if fill and "open" in fill:
            from jarvis.demo import data
            for line in fill.pop("open"):
                data.mark(Path(fill["ledger"]), **line)
        self.demo_at = time.monotonic()
        with self.lock:
            self.replay = Replay(job, f"\u201c{name}\u201d" if name else "what they showed", self._changed, name, bool(ask))
            self.replay.spotted, self.replay.doubts, self.replay.counted = self._spotted, self._doubts, lambda r: self._show() if r is self.replay else None
            self.replay.shown, self.replay.wish, self.replay.task = shown or demo, asked or wish, self.task
        self._show()
        return self._first_time(demo)

    def _first_time(self, demo) -> str:
        """Said once ever: that it needs the mouse, and how it is stopped. After that the sign on the screen says it."""
        from jarvis.commitments import state
        with state("demonstrations") as kept:
            if kept.get("told"):
                return ""
            kept["told"] = True
        key = (load_config().get("demonstrations") or {}).get("stop_key", "escape")
        return f"I need your mouse and keyboard for this. Touch either and I pause; {key.replace('+', ' ')} stops me."

    def _other_window(self, demo, where: str):
        """(window number, "") or (None, what to say)."""
        from jarvis import spaces
        app = demo["app"]["name"]
        try:
            here = spaces.read(app)
            shown = {w["id"] for w in demo["windows"]}
            windows = [w for w in here.windows if w.app == app]
            if spaces.is_here(where) or "same" in where.lower():
                return None, ""
            space = spaces.find_space(where, here) if spaces.places_in(where) or "desktop" in where.lower() else None
            if space is not None:
                windows = [w for w in windows if space.id in w.spaces]
            elif "other" in where.lower():
                windows = [w for w in windows if w.id not in shown]
            window = spaces.find_window(windows, "" if space or "other" in where.lower() else where, app, where, False)
            if not any(s.current and s.id in window.spaces for s in here.spaces):
                return None, "That window isn't on the desktop you're looking at, and I can only use the mouse in front of you. Go there and say start."
            return window.id, ""
        except (spaces.Which, spaces.NotThere, spaces.Unavailable, LookupError) as e:
            return None, str(e)

    def stop(self, why="stopped") -> bool:
        replay, self.note = self.replay, ""  # what was still to be said about it is of no use any more
        if replay is None or not replay.live:
            return False
        replay.order("stop", why=why)
        return True

    # -- a sentence --
    def command(self, said: str, agent) -> str | None:
        state = self.state()
        from jarvis.demo import saved
        routines = saved.every()
        demo = self.demo if state == "shown" else self.replay.shown if state in ("playing", "paused") and self.replay else None
        if read.certain(said, state, demo, self.last_op, [r["name"] for r in routines]):
            return None   # an open question stays open: this wasn't its answer
        answer, whole = self._answer(said, state)
        if answer is not None:
            return self._do(answer, state, routines, said, agent, self._asker(agent), saved)
        said = whole or said
        if (reply := self.given.command(said, agent, state)) is not None:
            return reply
        if state in ("", "shown") and GO_ON_RE.search(said) and not agent.from_phone and (going := self._go_on(agent, saved, said)) is not None:
            return going
        ask = self._asker(agent)
        wish = self._read(said, state, routines, demo, ask, bool(whole))
        if wish.do == "none":
            return None
        print(f"[demo] {state or 'idle'}: {wish.do}" + "".join(f" {k}={v}" for k, v in vars(wish).items() if k not in ("do", "source", "known") and v))
        if agent.from_phone and wish.do not in ("stop", "pause", "status", "list", "show"):
            return "I only do that at the Mac."
        if wish.each and not watches():
            return NOT_YET if wish.each == "click" else None   # to tell or to count isn't about a showing then
        self.note = ""  # trouble with what they have just gone past is old news
        if wish.do == "change" and wish.unclear == "end" and self.replay.job.get("each") and not re.search(r"\b(?:until|till|stop|end|finish|quit)\b", said, re.I):
            wish = Wish(do="skip")   # "wait for the next one" of a thing that is watched for: nothing is to end by it
        if wish.unclear and wish.do in ("go", "run", "change", "watch", "resume"):
            return self._ask_back(said, wish)
        return self._do(wish, state, routines, said, agent, ask, saved)

    def _read(self, said: str, state: str, routines, demo, ask, sure=False) -> Wish:
        """What the sentence asks of the showing. Read once, whoever asks first."""
        kept, self.kept = self.kept, None
        if kept and kept[:2] == (said, state) and time.monotonic() - kept[2] < 10:
            return kept[3]
        if not sure and not read.quick(said, state) and not read.might(said, state, [r["name"] for r in routines], demo, self.last_op, time.monotonic() - self.demo_at < NEWLY):
            return Wish()
        broken = state == "shown" and self.replay is not None and self.replay.task is self.task and self.replay.broken_off()
        try:
            return read.understand(said, state, self.about(), [r["name"] for r in routines], ask, self.demo if state == "" else demo, self._at(), self.last_op if time.monotonic() - self.last_at < 60 else "", broken)
        except ValueError as e:
            print(f"[demo] couldn't read that: {e}")
            return Wish()

    def halts(self, said: str, agent) -> bool:
        """Something said without the name while it plays: does it end or hold that, in whatever words? Then it is for Jarvis, and nothing else is asked.
        The reading is kept for command(), which comes next."""
        state = self.state()
        if state not in ("playing", "paused") or self.asked is not None or self.given.showing():
            return False
        from jarvis.demo import saved
        wish = self._read(said, state, saved.every(), self.replay.shown, self._asker(agent))
        self.kept = (said, state, time.monotonic(), wish)
        return wish.do in ("stop", "pause")

    @staticmethod
    def _asker(agent):
        return lambda p: agent.brain.write_text(read.messages(p), max_tokens=90)

    def _at(self) -> int | None:
        """The step it is at, counted as the user counts them."""
        if self.state() not in ("playing", "paused"):
            return None
        return self._counted(self.replay.job["demo"], self.replay.ask().get("step"))

    @staticmethod
    def _counted(demo, i) -> int | None:
        if i is None:
            return None
        every = steps.steps(demo["events"])
        return max(1, sum(s["do"] != "move" for s in every[:i + 1])) if every else None

    # -- asking first --
    ASK = {"end": "What on the screen should end it? Or shall I go on until you say stop?", "amount": "How long, or how many times?", "later": "I can only start right away. Say start when you want it.",
           "typed": "You typed something different each time. Should I type exactly those again?",
           "row": "Should I use the next row each time, or this same one?", "stride": "You left out rows in between. Shall I leave out as many each time, or do every row?",
           "values": "You typed something different each time. Which file or list do the next ones come from, or should I type exactly those again?",
           "go_on": "It went on by the same amount each time. Should I go on like that?", "target": "You clicked something different each time. Should I click the first or the last of them?",
           "order": "You did it in another order this time. Should I do it as you did first, or as you did just now?",
           "each": "Should I click it each time it comes up, or just tell you?",
           "half": "I stopped in the middle of a round. Should I do that one again from its start, or go on with the next one?"}

    def _ask_back(self, said: str, wish: Wish, what="", words="", more=None) -> str:
        what = what or wish.unclear
        self.asked = None if what == "later" else (said, wish, what, time.monotonic(), more)
        return words or self.ASK[what]

    def _answer(self, said: str, state: str):
        """(a finished reading or None, the two sentences to be read as one or "")."""
        asked, self.asked = self.asked, None
        if asked is None or time.monotonic() - asked[3] > 45 or read.quick(said, state) or len(said.split()) > (60 if asked[2] in ("values", "source") else 14):
            return None, ""
        before, wish, what, _, *more = asked
        if what in _ANSWERS:
            return self._answered(what, wish, said, more[0] if more else None), ""
        if what == "row":
            same, following = re.search(r"\b(?:same|this one|this row|that one|again|repeat|only this)\b", said, re.I), re.search(r"\b(?:next|each|every|following|new|down|different|one by one)\b", said, re.I)
            if bool(same) == bool(following):
                return None, ""
            wish.rows = bool(following)
            return wish, ""
        if what == "typed":
            if not re.search(r"\b(?:yes|yeah|yep|sure|exactly|same|again|please|do)\b", said, re.I) or re.search(r"\b(?:no|not|don'?t)\b", said, re.I):
                return None, ""
            wish.exact = True
            return wish, ""
        if re.search(r"\b(?:until|till|when) i\b|\b(?:go on|keep going|i'?ll (?:say|tell)|just go|yes|yeah|say stop)\b", said, re.I) and what == "end":
            wish.unclear, wish.forever = "", not wish.amount()
            return wish, ""
        # The part that couldn't be read makes room for the answer.
        from jarvis.demo import ends
        if what == "end":
            head = before[:len(before) - len(ends.clause(before))] if ends.clause(before) else before
            return None, f"{head.rstrip(' ,.')} {'' if ends.clause(said) else 'until '}{said}"
        return None, f"{before.rstrip(' ,.')} {said}"

    def _answered(self, what: str, wish: Wish, said: str, more) -> Wish | None:
        """The answer to one of the questions about how the task goes on. It is kept with the task, so that it is asked once."""
        from jarvis.demo import align, data
        if what in ("values", "source"):
            if what == "source" or data.SOURCE_RE.search(said) or len(data.items(said)) > 1:
                wish.source = said
                return wish
            wish.exact = bool(_YES_RE.search(said)) and not _NO_RE.search(said)
            return wish if wish.exact else None
        if what == "each":
            wish.each = next((v for v, r in (("tell", r"\b(?:tell|say|let|notify|alert|just|only|don'?t|no)\b"), ("count", r"\bcount|\btally"), ("click", f"{PRESS}|\\b(?:yes|yeah|first)\\b")) if re.search(r, said, re.I)), "")
            return wish if wish.each else None
        if what == "column":
            heads = more["heads"]
            words = f" {data.plain(said)} "
            fit = sorted((h for h in heads if h and f" {data.plain(h)} " in words), key=len)
            nth = next((i for i, w in enumerate(("first", "second", "third", "fourth", "fifth", "sixth")) if f" {w} " in words), None)
            nth = int(m[1]) - 1 if (m := re.search(r" (?:column|number) (\d+) ", words)) else nth
            among = more["among"] or list(range(len(heads)))
            got = fit[-1] if fit else among[nth] if nth is not None and nth < len(among) else "same" if re.search(r"\b(?:same|always|every time|each time|yes|constant)\b", said, re.I) else None
            if got is None:
                return None
            self._know(wish, columns={**wish.known.get("columns", {}), more["key"]: got})
            return wish
        got = next((v for v, r in _ANSWERS[what] if re.search(r, said, re.I)), None)
        if got is None:
            return None
        if what == "order":
            self.before, self.demo = [(self.demo, self.wish.rows)], more[-1 if got == "last" else -2]
            return wish
        if what == "optional":
            for g, first in more.items():
                self.demo = align.settle(self.demo, g, got if got != "there" or first["do"] == "click" else "never")
                wish.known.setdefault("optional", {})[steps.words(first, self.demo)] = got
        self._know(wish, **({"optional": wish.known["optional"]} if what == "optional" else {what: got}))
        return wish

    def _know(self, wish: Wish, **what):
        wish.known = {**wish.known, **what}
        self.wish.known = {**self.wish.known, **{k: v for k, v in what.items() if k != "half"}}
        if not self.name or "half" in what:
            return
        from jarvis.demo import saved
        if r := saved.exact(self.name):  # a routine that is kept keeps the answer too
            was = r["how"].get("known") or {}
            new = self._kept({**self.wish.known, **({"source": was["source"]} if "source" in was else {})})  # another file for once isn't its file from now on
            if "optional" in what:
                saved.save(self.name, self.demo, {**r["how"], "known": new}, r["description"])
            elif new != was:
                saved.know(self.name, new)

    @staticmethod
    def _kept(known: dict) -> dict:
        """A list that was said is for that time; a file, the clipboard and the open table are looked at again."""
        return {k: v for k, v in known.items() if k != "half" and not (k == "source" and v["kind"] == "list")}

    def _do(self, w: Wish, state, routines, said, agent, ask, saved) -> str | None:
        do = w.do
        if do == "noted":
            return ""
        if state == "watching" and do in ("stop", "pause"):
            do = "done"
        if do == "watch":
            return self.watch(w)
        if do == "drop":
            self.stop()   # "I don't want you to do this any more": what is forgotten isn't played on either
            with self.lock:
                recorder, self.recorder = self.recorder, None
                if self.demo:
                    self.before.append((self.demo, self.wish.rows))  # "no, bring it back"
                self.demo = None
            if recorder is not None:
                recorder.close()
                self._show()
            return ""
        if do in ("done", "go") and state == "watching":
            if wrong := self._finish():
                if self.asked and do == "go":  # what is still to be asked comes before it begins
                    self.asked = (said, Wish(**{**vars(self._together(self.wish, w)), "do": "go"}), *self.asked[2:])
                return wrong
            if self.replacing:
                return self._put_in(agent, saved)
            if do == "done" and not self.wish.each:   # "press this whenever it comes up" was said before the showing: that was the go
                return ""  # the sign going away says it
            return self._begin(self.demo, self._together(self.wish, w), agent, said=said)
        if do == "done":
            return None
        if do == "resume" and state not in ("playing", "paused") and self.replay is not None and time.monotonic() - self.replay.ended < RECENT:
            return self._go_on(agent, saved, said, w)
        if do == "retry":
            if state in ("playing", "paused"):
                if (what := self._stuck_at_danger()) and not ask_for(agent.confirmer, f"That step will {what}, and it may have gone through already. Do it again?"):
                    return "Okay, I won't."
                self.replay.order("retry")
                return ""
            return self._go_on(agent, saved, said, w)
        if do in ("go", "run") or do == "again" and state not in ("playing", "paused"):
            if do == "run" and (r := read.pick(said, w.name, routines, ask, saved.when)):
                how = self._take_up(r)
                return self._begin(self._edited(r["demo"], w), self._together(how, w), agent, r["name"], said)
            if do == "run" and (w.name or not self.demo):
                return "I don't have a routine like that." + (f" I have {self._names(routines)}." if routines else "")
            if not self.demo:
                return NOTHING
            return self._begin(self._edited(edits.tag(self.demo) if w.edits else self.demo, w), self._together(self.wish, w), agent, self.name, said)
        if do == "undo":
            return self._undo(w, state, agent, saved)
        if do == "edit" and w.source and not w.edits and state == "shown":  # where the values come from, without beginning
            self.wish.source = w.source
            self._sign("With other values each time")
            return ""
        if w.source and state in ("playing", "paused") and not self.replay.job.get("each"):
            return "I can't switch to other values in the middle. Say stop, then tell me what to use."
        if do == "edit" and state in ("playing", "paused"):
            return self._change_running(w, agent, state == "paused")
        if do in ("pause", "resume", "stop", "change", "skip", "again", "last_round"):
            return self._steer(do, w, state, agent)
        if do == "save" and self.given.mine:
            return self.given.save(w.name, agent)
        if do == "save":
            if state == "watching" and (wrong := self._finish()):
                return wrong
            return self._save(w, agent, ask, saved)
        if do == "list":
            return f"You've taught me {self._names(routines)}." if routines else "You haven't saved any routines yet."
        if do == "status":
            return self._status(state, w.aspect)
        if do in ("show", "edit", "delete"):
            r = read.pick(said, w.name, routines, ask, saved.when) if w.name or not self.demo or do == "delete" else None
            if do == "edit" and r is None and self.demo and not read.OF_ROUTINES_RE.search(said):
                return self._change(w, agent)
            if r is None and (do == "delete" or not self.demo or w.name):
                return "I don't have a routine like that." + (f" I have {self._names(routines)}." if routines else "")
            if do == "delete":
                if not ask_for(agent.confirmer, f"Delete the routine {r['name']} for good?"):
                    return "Okay, I'll keep it."
                saved.delete(r["name"])
                return f"{r['name'].capitalize()} is deleted."
            return self._tell_steps(r["demo"] if r else self.demo, r) if do == "show" else self._edit(r, w, agent, saved, said, ask)
        return None

    @staticmethod
    def _names(routines) -> str:
        names = [r["name"] for r in routines[:8]]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    @staticmethod
    def _together(before: Wish, now: Wish) -> Wish:
        """What was said when it began, with what is said now on top. An amount said now replaces the earlier one."""
        out = Wish(**vars(before))
        if now.amount():
            out.times, out.seconds, out.forever, out.until = now.times, now.seconds, now.forever, now.until
        for k in ("speed", "faster", "gap"):
            if getattr(now, k) is not None:
                setattr(out, k, getattr(now, k))
        out.known = {**before.known, **now.known}
        for k in ("exact", "rows", "where", "source", "each"):
            setattr(out, k, getattr(now, k) or getattr(before, k))
        if now.rows is False:
            out.rows = False
        if now.every is not None:
            out.every, out.gap = now.every, None
        return out

    # -- beginning, and the one question that may come before it --
    def _begin(self, demo, wish: Wish, agent, name="", said="", going=None, paused=False) -> str:
        """going: how many rounds were done already, when it goes on with changed steps."""
        from jarvis.demo import align, data
        if _of(demo) and said and (not wish.each or wish.each == "click" and not re.search(PRESS, said, re.I)):
            wish.do = "go"
            return self._ask_back(said, wish, "each")   # a picture says what it looks like, not what to do with it
        if wish.each:
            return self._watch_for(demo, wish, agent, name, paused)
        if wish.exact:
            return self.play(demo["showings"][-1] if demo.get("showings") else demo, wish, agent, name)
        if wish.source or wish.known.get("source"):
            return self._from_rows(demo, wish, agent, name, said, paused)
        again = wish.amount() and (wish.times or 2) > 1
        got = demo if "learned" in demo else align.learn([demo])["demo"] if (again or wish.rows) and wish.rows is not False else None
        on = {}
        if got:
            learned, changing = got["learned"], task.varying(got)
            for k, v in changing.items():
                on[k] = _items_on(got, k, v["texts"]) if v["kind"] == "nth" else data.going_on(v["texts"])
                if v["kind"] != "text" and wish.known.get("target") and not on[k]:
                    got = _always(got, k, v, wish.known["target"])
                    del on[k]
            if None in on.values():
                kind = next(changing[k]["kind"] for k, v in on.items() if v is None)
                wish.do = "go"
                return self._ask_back(said, wish, "values" if kind == "text" else "target")
            if any(v["kind"] != "nth" and not data.sure(v["texts"]) for k, v in changing.items() if k in on) and learned["n"] < 3 and wish.known.get("go_on") is not True:
                wish.do = "go"
                return self._ask_back(said, wish, "values" if wish.known.get("go_on") is False else "go_on")
        if ask := self._unsettled(got or demo, wish, said, again):
            return ask
        if not got or not (on or got["learned"]["rows"] or "learned" in demo):
            self.wish.rows = wish.rows if self.wish.rows is None else self.wish.rows
            if wish.rows and _by_rows(demo):  # the row they did themselves is done; a kept routine begins with it, as it always has
                start = self._reached() or (0 if name else 1) if going is None else going
                return self.play(demo, wish, agent, name, **({"rounds": start} if start else {}), **({"paused": True} if paused else {}))
            return self.play(demo, wish, agent, name)
        by = self._by(learned, wish)
        if learned["rows"]:
            wish.rows = by != 0
        start = going if going is not None else self._reached() or learned["next"]
        more = {"rounds": start, "by": by or 1, "shown": got, "asked": Wish(**vars(wish))}
        demo = got
        if on:
            demo, at = task.compile(got, on)
            first = start - learned["next"] + 1
            values = []
            for i in range(first, first + (wish.times or GOES_ON)):
                now = {k: f(i) for k, f in on.items()}
                if None in now.values():
                    break
                values.append({at[k]: v if changing[k]["kind"] == "text" else {"nth": v, "own": [], "near": []} if changing[k]["kind"] == "nth" else {"label": v, "id": "", "near": [], "own": None, "twins": None}
                               for k, v in now.items()})
            more["fill"] = {"rounds": values}
        return self.play(demo, wish, agent, name, paused=paused, **more)

    # -- one thing, each time it comes up (lookout.py) --
    def _watch_for(self, demo, wish: Wish, agent, name="", paused=False) -> str:
        if _of(demo):   # a picture has no window of its own: it is looked for in the one in front
            window, wrong = given_front()
            if wrong:
                return wrong
            demo = {**demo, "app": {"name": window["app"], "bundle": window["bundle"]}, "windows": [window]}
        where = demo["app"]
        if where["bundle"] in steps.GAMES | set((load_config().get("demonstrations") or {}).get("not_in") or ()) and wish.each == "click":
            return f"I don't click by myself in {where['name']}: that can cost you your account. I can tell you when it comes up."
        if any(s["do"] not in ("move", "click", "scroll", "app") for s in steps.steps(demo["events"])):
            return "For that I need only the click on it. Show me just that."
        thing, wrong = _thing(demo)
        if wrong:
            return wrong
        if wish.each == "click" and any(d == "yours" for _, d, _ in steps.dangers(thing)):
            return "That one stays yours. I can tell you when it comes up."
        self.wish.each = wish.each   # saved now, it is saved as what it is
        return self.play(thing, wish, agent, name, paused=paused, shown=demo, asked=Wish(**vars(wish)))

    def _spotted(self, replay: Replay):
        if replay is self.replay and not replay.stopping:
            self._trouble(f"It's come up in {replay.job['demo']['app']['name']}.")

    def _doubts(self, replay: Replay):
        if replay is self.replay and not replay.stopping:
            self._trouble("Something that looks a little like it keeps coming up, but I'm not sure it's the same, so I'm leaving it. If it is, show me that one too.")

    @staticmethod
    def _by(learned, wish: Wish) -> int:
        """Rows further each round."""
        if not learned["rows"]:
            return 1 if wish.rows else 0
        if wish.known.get("stride") == "every":
            return 1
        return learned["by"] or (1 if wish.rows else 0)

    def _unsettled(self, demo, wish: Wish, said: str, again=True) -> str:
        """The one question that is still open about which row, and about what was done only sometimes; "" when there is none."""
        from jarvis.demo import align
        learned = demo.get("learned") or {}
        wish.do = "go"
        if learned.get("rows"):
            if learned["by"] is None and wish.rows is None:
                return self._ask_back(said, wish, "row")
            if learned["by"] not in (None, 1) and learned["n"] < 3 and "stride" not in wish.known:
                return self._ask_back(said, wish, "stride")
        elif wish.rows is None and again and _by_rows(demo):
            return self._ask_back(said, wish, "row")
        if groups := align.open_steps(demo):
            what = " and ".join(steps.words(g[0], demo) for g in list(groups.values())[:3])
            there = all(g[0]["do"] == "click" for g in groups.values())
            return self._ask_back(said, wish, "optional", f"Only sometimes did you {what}. Every time, {'only when it is there, ' if there else ''}or not at all?", {k: g[0] for k, g in groups.items()})
        return ""

    def _reached(self) -> int:
        """Rounds done since the showing: "three more" goes on after them, and doesn't do the same rows over."""
        r = self.replay
        return r.rounds() if r is not None and not r.live and r.task is not None and r.task is self.task and (r.job["each_row"] or r.job.get("fill")) else 0

    def _take_up(self, r: dict) -> Wish:
        """A kept routine is what is spoken of now."""
        how = Wish(do="go", **{k: v for k, v in r["how"].items() if k in HOW})
        self.demo, self.demo_at, self.name, self.before, self.wish, self.task, self.after = r["demo"], time.monotonic(), r["name"], [], how, object(), None
        return how

    # -- each round with the values of another row (data.py) --
    def _from_rows(self, demo, wish: Wish, agent, name, said, paused=False) -> str:
        from jarvis.demo import align, data, saved
        from jarvis.demo.place import Mac
        wish.do = "go"
        away = {w["id"] for w in demo["windows"]}
        try:
            mac = Mac()
            phrase = wish.source
            if wish.source:
                self._know(wish, source=data.find(wish.source, mac, away, said))
                wish.source = self.wish.source = ""
            table = data.read(wish.known["source"], mac, away)
        except data.Which as e:
            wish.source, wish.known = "", {k: v for k, v in wish.known.items() if k != "source"}
            return self._ask_back(said, wish, "source", str(e))
        got = demo if "learned" in demo else align.learn([demo], once=True)["demo"]
        learned = got["learned"]
        typed = {k: v for k, v in task.places(got).items() if v["kind"] != "nth"}
        if not typed:
            return "You didn't type anything in what you showed me, so I don't know where the values go."
        if len(typed) == 1 and (column := data.named(f"{phrase}, {said}" if phrase else "", table)):
            self._know(wish, columns={next(iter(typed)): column})
        fit = data.fit(table, typed, wish.known.get("columns"))
        if fit.ask:
            which = f" the {fit.ask}" if not fit.ask.startswith("step ") else f" what you typed in {fit.ask}"
            among = " or ".join(table.column(c) for c in fit.among[:3])
            return self._ask_back(said, wish, "column", f"Where does{which} come from: {among + ', or is it' if among else 'which column, or is it'} the same each time?",
                                  {"key": fit.ask, "among": fit.among, "heads": table.head or [f"column {i + 1}" for i in range(len(table.rows[0]))]})
        if len(table.rows[0]) == 1 and len(table.rows) > 1 and not fit.shown and table.id.startswith(("file:", "open:")) and data.kind(table.rows[0][0]) == "text":
            if "heading" not in wish.known:
                return self._ask_back(said, wish, "heading", f"Is \u201c{table.rows[0][0]}\u201d a heading, or the first one to do?")
            fit.first = int(wish.known["heading"])
        if not fit.columns:
            return f"Nothing you typed comes from {table.name}, so I don't know what to take from it."
        rows_on = learned["rows"] or _by_rows(got)
        if rows_on and wish.rows is None and learned["by"] is not None:  # another entry each time belongs in another row
            wish.rows = True
        if ask := self._unsettled(got, wish, said):
            return ask
        self._know(wish, columns={**wish.known.get("columns", {}), **{k: [table.head[c] if table.head else c, way] for k, (c, way) in fit.columns.items()}})

        folder, key = saved.progress(), got.get("id") or saved.slug(name)
        ledger, rows = data.Ledger(folder, key, table), table.rows
        value = lambda r: {k: data.turn(rows[r][c], way) for k, (c, way) in fit.columns.items()}
        full, short = {r: data.mark_of(rows[r]) for r in range(len(rows))}, lambda r: data.mark_of(value(r).values())
        every = [r for r in range(fit.first, len(rows)) if any(rows[r])]
        left = [r for r in every if full[r] not in ledger.done and not (ledger.changed and short(r) in ledger.typed)]
        lines, wrong = [], data.wrong(table, every, fit.columns)
        for r in every:
            if any(learned["vars"][k]["kind"] == "label" and (steps.ASK_RE.search(v) or steps.YOURS_RE.search(v)) for k, v in value(r).items()):
                wrong.setdefault(r, "names something I don't press from a list")
        if len(left) < len(every) and all(r in wrong for r in left):
            when = time.strftime("%-d %B", time.localtime(ledger.last)) if ledger.last else "before"
            if not agent.confirmer.ask(f"Everything in {table.name} was entered already, the last of it on {when}. Enter it all again?"):
                return "Okay, I won't."
            left, lines = every, [{"s": "over again"}]
            ledger.half = None
        demo, at = task.compile(got, fit.columns)
        where = data.mark_of([[e["k"], e.get("c"), e.get("w"), (e.get("a") or {}).get("label"), e.get("name")] for e in demo["events"] if e["k"] != "move"])
        begin, had = 0, []
        if ledger.half and (r := next((r for r in left if full[r] == ledger.half["r"]), None)) is not None:
            stop, answer = ledger.half["stop"], wish.known.pop("half", None)
            if answer == "next":
                lines.append({"s": "left", "r": full[r], "v": short(r)})
                left.remove(r)
            elif answer is None and stop and ledger.half["steps"] == where and _begins_with_click(demo, stop):
                begin, had = stop, ledger.half["in"]
                left = [r] + [x for x in left if x != r]
            elif answer is None:
                return self._ask_back(said, wish, "half", f"I stopped in the middle of {table.number(r)}. Should I do that one again from its start, or go on with the next one?")
        mine = {full[r]: r for r in fit.shown if r not in left}  # the ones they did themselves
        twice, seen, alike = [], {}, {}
        for r in left:
            (twice.append((r, (mine | seen)[full[r]])) if full[r] in mine or full[r] in seen else seen.setdefault(full[r], r))
        for r in seen.values():
            alike.setdefault(short(r), []).append(r)
        do = [r for r in seen.values() if r not in wrong]
        notes = _notes(table, {r: why for r, why in wrong.items() if r in left}, twice, [a for a in alike.values() if len(a) > 1], ledger.changed)
        if not do:
            return f"{notes} There's nothing left to enter from {table.name}.".strip()
        asked = Wish(**vars(wish))
        do = do[:wish.times]
        if not (wish.seconds or wish.until):
            wish = Wish(**{**vars(wish), "times": len(do), "forever": False})
        lines = [*lines, {"s": "open", "content": ledger.content, "rows": len(do), "steps": where}, *({"s": "shown", "r": full[r]} for r in fit.shown if full[r] not in ledger.done)]
        rounds = [{at[k]: v if learned["vars"][k]["kind"] == "text" else {"label": v, "id": "", "near": [], "own": None, "twins": None} for k, v in value(r).items()} for r in do]
        start = learned["next"] + data.rows_done(folder, key) + sum(x["s"] == "left" for x in lines)
        fill = {"rounds": rounds, "rows": [{"r": full[r], "v": short(r)} for r in do], "had": had, "ledger": str(ledger.path), "open": lines}
        reply = self.play(demo, wish, agent, name, rounds=start, paused=paused, by=(self._by(learned, wish) or 1) if rows_on else 1, at=begin, fill=fill, shown=got, asked=asked)
        return f"{notes} {reply}".strip()

    # -- going on after it ended too early --
    def _go_on(self, agent, saved, said, w: Wish | None = None) -> str | None:
        """None when nothing was broken off."""
        r = self.replay
        if r is None or r.live or r.task is not self.task or not self.demo:
            from jarvis.demo import data
            for key in data.unfinished(saved.progress()):  # Jarvis itself was restarted since
                if kept := next((x for x in saved.every() if (x["demo"].get("id") or saved.slug(x["name"])) == key and x["how"].get("known", {}).get("source")), None):
                    if not agent.confirmer.ask(f"Go on with \u201c{kept['name']}\u201d, which broke off part-way?"):
                        return None  # it was said about something else
                    return self._begin(kept["demo"], self._take_up(kept), agent, kept["name"], said)
            return None
        if not r.broken_off() or not self.state() and not agent.confirmer.ask(f"Go on with {r.about}, which broke off part-way?"):
            return None
        if r.wish.known.get("source") or r.wish.each:
            how = Wish(**vars(r.wish))
            if how.seconds and r.wish.each:
                how.seconds = (r.told.get("status") or {}).get("left") or how.seconds
            if how.times:
                how.times = max(1, how.times - r.told["rounds"])
            return self._begin(r.shown, how, agent, r.name, said)
        was, done, job = r.told.get("status") or {}, r.told["rounds"], r.job
        answer = w.known.get("half") if w else None
        if "at" not in r.told and answer is None:
            return self._ask_back(said, Wish(do="retry"), "half")
        done += answer == "next"
        left = max(1, job["times"] - done) if job["times"] else None
        how = Wish(do="go", times=left, seconds=was.get("left") or job["seconds"] if job["seconds"] else None, until=job["until"], speed=was.get("speed") or job["speed"], gap=job["gap"], exact=job["exact"], rows=job["each_row"] or None)
        how.forever = not how.amount()
        fill = {**job["fill"], "rounds": job["fill"]["rounds"][done:]} if job.get("fill") else None
        return self.play(job["demo"], how, agent, r.name, rounds=job["round"] + done, by=job.get("by", 1), at=0 if answer else r.told["at"], fill=fill, shown=r.shown, asked=r.wish)

    @staticmethod
    def _edited(demo, w: Wish) -> dict:
        """With the changes said along with "play it", for this playing only."""
        for e in w.edits:
            if e["op"] in ("remove", "only", "from", "until", "longer", "shorter", "wait") and e["steps"]:
                demo = edits.apply(demo, e["op"], e["steps"], e.get("seconds"))
        return demo

    # -- changing the steps of what was shown --
    def _change(self, w: Wish, agent) -> str:
        """Of what was shown, not of a saved routine: that one stays as it is until they say save."""
        if not w.edits:
            return "Which step?"
        e = w.edits[0]
        self.last_op, self.last_at, self.demo = e["op"], time.monotonic(), edits.tag(self.demo)
        if e["op"] in ("rows", "same"):
            self.before.append((self.demo, self.wish.rows))
            self.wish.rows = e["op"] == "rows"
            self._sign("The next row each time" if self.wish.rows else "The same row each time")
            return ""
        if not e["steps"]:
            return "Which step?"
        if e["op"] == "redo":
            said = self.watch(Wish(**{**vars(self.wish), "do": "go"}), replacing=(None, e["steps"][0], self.demo))
            return f"Show me what step {e['steps'][0]} should be." if said == "Watching." else said
        names = [steps.words(s, self.demo) for s in edits.listed(self.demo)]
        new = {**edits.apply(self.demo, e["op"], e["steps"], e.get("seconds")), "edited": True}
        if not edits.listed(new):
            return "That would leave nothing to do."
        self.before.append((self.demo, self.wish.rows))
        if w.for_now:
            self.after = self.after or (self.demo, self.wish.rows)
        self.demo, self.demo_at = new, time.monotonic()
        what = names[e["steps"][0] - 1]
        self._sign({"remove": f"Left out: {what}", "only": f"Only: {what}", "from": f"From: {what}", "until": f"Up to: {what}", "wait": f"Waits after: {what}", "longer": f"Waits longer at: {what}", "shorter": f"Waits less at: {what}"}[e["op"]])
        return ""

    def _change_running(self, w: Wish, agent, paused=False) -> str:
        """While it plays: goes on with the changed steps, for as long as was left. What needed a yes is asked about anew, because it isn't the same any more."""
        r = self.replay
        if r.job.get("each"):   # it has no steps; and it only ever takes the very thing it was shown
            if w.edits and w.edits[0]["op"] == "rows":   # "leave this one, take the next"
                r.order("skip")
                return ""
            return "" if not w.edits or w.edits[0]["op"] in ("only", "same") else "There are no steps in this one: I click it when it comes up."
        if not w.edits:
            return "Which step?"
        r.order("pause", why="you're changing it")
        now = r.ask()
        if w.edits[0]["op"] == "rows" and r.job["each_row"]:  # "do the next row instead": it goes down the rows already
            r.order("next_round")
            r.order("resume")
            return ""
        self.demo, self.demo_at = edits.tag(r.shown), time.monotonic()
        self.wish.rows = r.job["each_row"]
        back, self.after = self.after or (self.demo, self.wish.rows), None   # the playing that ends now isn't the one the change was for
        if w.edits[0]["op"] == "redo":
            self.stop("being changed")
            r.over.wait(2)
        said = self._change(w, agent)
        if said:
            return said
        self.after = None
        said = self._play_changed(r, now, agent, paused)
        if w.for_now:
            self.after = back
        return said

    def _play_changed(self, r: Replay, now: dict, agent, paused: bool) -> str:
        job, going = r.job, r.job["round"] + (now.get("rounds") or 0)
        if r.wish.known.get("source"):  # the ledger says which rows are left, once this playing has written its last line
            self.stop("being changed")
            r.over.wait(2)
            how = Wish(**{**vars(r.wish), "times": now.get("rounds_left") if r.wish.times else None, "speed": now.get("speed") or job["speed"], "rows": self.wish.rows or None})
            return self._begin(self.demo, how, agent, r.name, going=going, paused=paused)
        how = Wish(do="go", times=now.get("rounds_left"), seconds=now.get("left") if job["seconds"] or now.get("left") and not now.get("rounds_left") else None, until=now.get("until"),
                   speed=now.get("speed") or job["speed"], gap=job["gap"], exact=job["exact"], rows=self.wish.rows)
        how.forever = not how.amount()
        if job["each_row"] or job.get("fill"):
            how.known = dict(self.wish.known)
            return self._begin(self.demo, how, agent, "", going=going, paused=paused)
        return self.play(self.demo, how, agent, "", rounds=going, paused=paused)

    def _undo(self, w: Wish, state, agent, saved) -> str:
        if w.name or not self.before:
            r = saved.exact(w.name or self.name) if w.name or self.name else None
            if r is None or not r["older"]:
                return "There's no change to take back."
            if not agent.confirmer.ask(f"Go back to version {r['older'][0]['version']} of {r['name']}?"):
                return "Okay, it stays as it is."
            saved.back(r["name"])
            return ""
        self.demo, self.wish.rows = self.before.pop()
        self.demo_at = time.monotonic()
        self._sign("Back to how it was")
        if state in ("playing", "paused"):
            return self._play_changed(self.replay, self.replay.ask(), agent, state == "paused")
        return ""

    def _sign(self, text: str):
        """Shown for a moment: a change that can't be seen elsewhere, without a word being said."""
        if on_change is not None:
            on_change("note", text[:60], None)

    def _stuck_at_danger(self) -> str:
        """The step it is held up at, when it was done already without the result that belongs to it and really sends or changes something."""
        stuck = self.replay.ask().get("stuck") or {}
        if not stuck.get("done"):
            return ""  # not pressed yet: that was agreed to at the start
        return next((w for i, d, w in steps.dangers(self.replay.job["demo"]) if i == stuck["step"] and d == "ask"), "")

    def _steer(self, do, w: Wish, state, agent) -> str | None:
        r = self.replay
        if state not in ("playing", "paused"):
            if do == "change" and r is not None and time.monotonic() - r.ended < RECENT and w.amount():
                how = self._together(Wish(speed=r.job["speed"], gap=r.job["gap"], exact=r.job["exact"], rows=r.job["each_row"] or None, known=r.wish.known, each=r.job.get("each")), w)
                if how.each:
                    return self._begin(r.shown, how, agent, r.name)
                return self._begin(r.shown, how, agent, r.name) if (r.job["each_row"] or r.job.get("fill")) and r.task is self.task else self.play(r.job["demo"], how, agent, r.name)
            return None  # "stop" and "pause" with nothing playing belong to the music or whatever else is going on
        if do == "stop":
            self.stop()
            return ""
        goes_on = do == "resume"
        if goes_on and (w.amount() or w.speed or w.faster or w.gap is not None or w.every):
            do = "change"  # "carry on until Finish appears": how it goes on comes first, then it goes on
        if do == "again" and r.wish.known.get("source") and not agent.confirmer.ask("That enters the rows it has done once more. Go ahead?"):
            return "Okay, I won't."
        if do != "change":
            r.order({"again": "restart", "last_round": "last"}.get(do, do))
            return ""
        if w.amount() and r.guarded:  # the yes was for a number of times, and this goes past it
            if not w.times or w.times > DANGER_MOST or not ask_for(agent.confirmer, f"It really sends or changes something each time. {w.times} more times?"):
                return f"Then I'll leave it as it was. {DANGER_MOST} more times is the most I'd do."
        done = False
        if w.each and r.job.get("each"):
            if w.each == "click" != r.job.get("each"):   # what it presses is looked at as it is before any pressing begins
                return self._begin(r.shown, self._together(r.wish, w), agent, r.name)
            r.job.update(each=w.each)
            r.order("each", x=w.each)
            self._show()
            done = True
        if w.speed or w.faster:
            r.job["speed"] = min(max(w.speed or r.job["speed"] * w.faster, 0.1), 10.0)
            r.order("speed", x=r.job["speed"])
            done = True
        if w.gap is not None or w.every:
            r.job["gap"] = w.gap if w.gap is not None else max(0.0, w.every - r.job["demo"]["seconds"] / r.job["speed"])
            r.order("gap", x=r.job["gap"])
            done = True
        if w.until or w.forever:
            r.order("until", until=w.until)
            done = True
        elif w.seconds or w.times:
            some = {"seconds": w.seconds} if w.seconds else {"times": w.times}
            r.order("total" if w.total else "left" if w.only or not w.extra else "more" if w.seconds else "more_times", **some)
            done = True
        if state == "paused" and (goes_on or w.forever and not w.amount()):
            r.order("resume")
        return "" if done or state == "playing" else "Faster or slower, for how long, or how many times?"

    def _status(self, state, aspect="general") -> str:
        if state == "watching":
            return f"I'm watching, {len(self.recorder.events)} movements so far."
        r = self.replay
        if r is None or state not in ("playing", "paused") and time.monotonic() - r.ended > FRESH:
            return "Nothing has been played yet." if r is None else "I'm not playing anything."
        s, live = r.ask(), state in ("playing", "paused")
        if not s:
            return "It's still starting." if live else "It never got going."
        if r.job.get("each"):
            return self._status_each(r, s, live, state == "paused", aspect)
        n, demo = s["rounds"], r.job["demo"]
        rounds = f"{n} round{'s' * (n != 1)}"
        listed, at = edits.listed(demo), self._counted(demo, s["step"]) or 1
        step = f"step {at} of {len(listed)}, {steps.words(listed[at - 1], demo)}" if listed else "the only step"
        paused = live and state == "paused"
        end = {"times": "all the rounds were done", "time": "the time was up", "until": "what you were waiting for came", "last": "you asked for one last round"}.get(r.why, r.why)
        end = "you stopped it" if r.stopping and not live else end
        stuck = s.get("stuck") if live else None
        if stuck and aspect in ("waiting", "why", "step", "wrong"):
            n = self._counted(demo, stuck["step"]) or 1
            it = stuck.get("looking for") or ""
            return f"Step {n} of {len(listed)}, {steps.words(listed[n - 1], demo)}: {stuck['why'].rstrip('.')}." + (f" I'm looking for {it}." if it and it.lower() not in stuck["why"].lower() else "")
        if aspect == "left":
            if not live:
                return f"It's over: {rounds} done."
            if s["until"]:
                return f"It goes on until {_until(s['until'])}. {rounds.capitalize()} so far."
            if s["left"] is None:
                return f"There's no end set; it goes on until you stop it. {rounds.capitalize()} so far."
            return (f"{s['rounds_left']} round{'s' * (s['rounds_left'] != 1)}, " if s["rounds_left"] else "") + f"about {_time(s['left'])}."
        if aspect == "count":
            return f"{rounds.capitalize()} in {_time(s['played'])}" + (", and it's still going." if live and not paused else ".")
        if aspect == "step":
            return f"{step[0].upper() + step[1:]}, in round {n + 1}." if live else f"It ended at {step}, after {rounds}."
        if aspect == "why":
            return (r.why or "You asked me to.") if paused else f"It isn't paused. It's at {step}." if live else f"Because {end}." if end else "It just ended."
        if aspect == "waiting":
            return f"I'm waiting: {s['waiting'][0].lower() + s['waiting'][1:]}" if live and s["waiting"] and not s["waiting"].startswith("I ") else s["waiting"] if live and s["waiting"] else r.why if paused and r.why else "For you to say resume." if paused else \
                f"Until {_until(s['until'])}." if live and s["until"] else "Nothing."
        if aspect == "last":
            read, unread = s.get("checked") or (0, 0)
            return f"Yes, every step of round {n} was carried out" + (", and what I typed stands there." if read and not unread else f". Of {read + unread} values I could read back {read}, and those are right." if read else ". Whether the app took it, I can't tell.") if n else "No round is finished yet."
        if aspect == "wrong":
            return r.failed or (f"It ended because {end}." if not live and r.told.get("failed") else "Nothing went wrong.")
        return (f"Paused after {rounds}" + (f". {r.why}" if r.why else ".") if paused else f"Still going: {rounds} in {_time(s['played'])}." if live else f"It's over: {rounds} in {_time(s['played'])}, because {end}.")

    @staticmethod
    def _status_each(r: Replay, s: dict, live: bool, paused: bool, aspect: str) -> str:
        """Of a watching: what was seen, what was pressed and what came of it are three things, and what nobody saw isn't made up."""
        often = lambda n: "once" if n == 1 else "twice" if n == 2 else f"{n} times"
        did = f"I've clicked it {often(s['tried'])}" if s["tried"] else "I haven't clicked it yet"
        if s["tried"] and s["verified"] != s["tried"]:
            did += f", and {'saw something come of it ' + often(s['verified']) if s['verified'] else 'saw nothing come of it'}"
        saw = f"It has come up {often(s['found'])}" if s["found"] else "I haven't seen it yet"
        if aspect == "left":
            if not live:
                return f"It's over. {saw}."
            if s["until"]:
                return f"Until {_until(s['until'])}."
            if s["left"] is None and not s["rounds_left"]:
                return "There's no end set; I go on until you stop me."
            return f"{s['rounds_left']} more." if s["rounds_left"] else f"About {_time(s['left'])}."
        if aspect == "missed":
            lost = [f"{often(s['missed'])} it was gone or covered before I could click" if s["missed"] else "", f"{often(s['unsure'])} I wasn't sure it was the same" if s["unsure"] else ""]
            lost = " and ".join(x for x in lost if x)
            return (lost[0].upper() + lost[1:] + "." if lost else "None that I know of.") + " I look once a second, so a very short one I may not have seen at all."
        if aspect == "why" and not paused and live or aspect == "wrong" and not r.failed:
            why = s["why"]
            return f"The last one I left: {why}." if why else "I haven't left any that I saw."
        if aspect == "why":
            return r.why or "You asked me to."
        if aspect == "wrong":
            return r.failed
        if aspect == "found":
            return f"{saw}."
        if s["watching"] != "click":
            return f"{saw}."
        return f"Paused. {did}." if paused else f"{did}."

    # -- keeping --
    def _save(self, w: Wish, agent, ask, saved) -> str:
        if not self.demo:
            return NOTHING
        demo = self.after[0] if self.after else self.demo  # a change for one playing only isn't kept
        if self.name and not w.name and (kept := saved.exact(self.name)):  # "remember that", of a routine that was changed
            how = self._together(self.wish, w)
            saved.save(self.name, demo, {**{k: getattr(how, k) for k in HOW}, "known": self._kept(how.known)}, kept["description"])
            self.before = []
            self._sign(f"Saved: {self.name}")
            return ""
        said = steps.describe(demo, 20)
        try:
            about = " ".join(ask(f"Someone showed an assistant this on their Mac, in {self.demo['app']['name']}: {said}\nSay in one plain sentence of at most 20 words what it "
                                 "accomplishes. Only what these steps show; if that isn't clear, just say what is pressed.").split())[:200]
        except ValueError:
            about = ""
        name = w.name or f"{self.demo['app']['name'].lower()} routine"
        n = 2
        while not w.name and saved.exact(name):
            name, n = f"{self.demo['app']['name'].lower()} routine {n}", n + 1
        if w.name and saved.exact(name) and not agent.confirmer.ask(f"You already have a routine called {name}. Replace it?"):
            return "Okay, I've left it as it was."
        how = self._together(self.wish, w)
        saved.save(name, demo, {**{k: getattr(how, k) for k in HOW}, "known": self._kept(how.known)}, about)
        self.name, self.before = name, []
        if w.name:
            self._sign(f"Saved: {name}")
            return ""
        return f"Saved as {name}."  # they didn't choose the name, so they have to hear it

    def _tell_steps(self, demo, r) -> str:
        listed, meant = [s for s in steps.steps(demo["events"]) if s["do"] != "move"], task.understand(demo)
        lines = [f"{i}. {s['means']}" + ("  (needs your yes)" if s["needs"] == "ask" else "  (yours to do)" if s["needs"] else "") + (f"  ({s['when']})" if s["when"] else "") + ("  (another value each time)" if s["value"] else "") +
                 (f"  ({s['checked']})" if s["checked"] else "") for i, s in enumerate(meant["steps"], 1)]
        from jarvis.ui import events
        events.answer_box("\n".join(([r["name"] + ": " + r["description"]] if r else []) + lines[:60] + task.lines(meant)))
        few = "; ".join(steps.words(s, demo) for s in listed[:5])
        return f"In {demo['app']['name']}: {few}" + (f"; and {len(listed) - 5} more. They're all on your screen." if len(listed) > 5 else ".")

    # -- changing one step --
    def _edit(self, r, w: Wish, agent, saved, said, ask) -> str:
        demo = r["demo"] if r else self.demo
        e = edits.read(said, demo, None, ask)
        if e is None or not e["steps"] and e["op"] not in ("rows", "same"):
            return "Which step?"
        if e["op"] in ("rows", "same"):
            if not agent.confirmer.ask(f"Use the {'next' if e['op'] == 'rows' else 'same'} row each time in {r['name']}?"):
                return "Okay, it stays as it was."
            saved.save(r["name"], demo, {**r["how"], "rows": e["op"] == "rows"}, r["description"])
            return ""
        n = e["steps"][0]
        if e["op"] == "redo":
            said = self.watch(Wish(), replacing=(r, n, demo))
            return f"Show me what step {n} should be." if said == "Watching." else said
        new = edits.apply(demo, e["op"], e["steps"], w.seconds or next((x.get("seconds") for x in w.edits), None))
        if not edits.listed(new):
            return "That would leave nothing to do."
        do = {"remove": "Leave out", "only": "Keep only", "from": "Begin at", "until": "End after", "wait": "Wait after", "longer": "Wait longer at", "shorter": "Wait less at"}[e["op"]]
        which = " and ".join(steps.words(edits.listed(demo)[i - 1], demo) for i in e["steps"][:3])
        return self._accept(r, new, f"{do} step{'s' * (len(e['steps']) > 1)} {' and '.join(map(str, e['steps']))}, {which}?", agent, saved)

    def _put_in(self, agent, saved) -> str:
        """Another showing of one step, put where the old one was."""
        (r, n, before), self.replacing = self.replacing, None
        shown = self.demo
        step = [s for s in steps.steps(before["events"]) if s["do"] != "move"][n - 1]
        was, now = before["events"][step["from"]], [s for s in steps.steps(shown["events"]) if s["do"] != "move"]
        if "var" in was and step["do"] == "type" and [s["do"] for s in now].count("type") == 1:  # still the place where another value goes each time
            s = next(s for s in now if s["do"] == "type")
            shown = {**shown, "events": [{**e, "var": was["var"]} if s["from"] <= i < s["to"] else e for i, e in enumerate(shown["events"])]}
        new = {**cut(before, step, shown), "edited": True}
        self.demo = before
        return self._accept(r, new, f"Step {n} becomes {steps.describe(shown, 4)}, instead of {steps.words(step, before)}?", agent, saved)

    def _accept(self, r, new, question, agent, saved) -> str:
        if not agent.confirmer.ask(question):
            return "Okay, it stays as it was."
        if r:
            saved.save(r["name"], new, r["how"], steps.describe(new, 6))
        else:
            self.before.append((self.demo, self.wish.rows))
            self.demo, self.demo_at = new, time.monotonic()
        return ""

    def close(self):
        """Jarvis is quitting."""
        self.given.close()
        if self.recorder is not None:
            self.recorder.close()
        if self.stop("Jarvis is gone"):
            self.replay.over.wait(1.5)


EACH = {"click": "click it", "tell": "say so", "count": "count it", "show": "point it out"}
PRESS = r"\b(?:click|press|tap|hit|push|punch|smash|poke|select|choose|collect|grab|catch|get|take|claim|open|close|dismiss|activate|trigger|nail|smack|bop|whack|pop)(?:s|es|ing|ed)?\b"


def _of(demo: dict | None) -> str:
    """The thing of a picture (given.py) that this stands for, if it does."""
    return demo["events"][0].get("of", "") if demo and demo["events"] else ""


def _thing(demo: dict) -> tuple[dict, str]:
    """(the showing cut down to the one click on the thing to watch for, "") or ({}, what to say). Known by its name in the app, else by its looks."""
    from jarvis.demo import know, sight
    downs = [e for e in demo["events"] if e["k"] == "down"]
    named = lambda e: e.get("a") if not know.drawn(e.get("a"), demo["windows"][e["w"]]["w"], demo["windows"][e["w"]]["h"]) and (e["a"].get("label") or e["a"].get("id")) else None
    names = {(a["role"], a.get("label"), a.get("id")) for e in downs if (a := named(e))}
    seen = [sight.unpack(s) for e in downs for s in e.get("see", ())]
    if len(names) > 1 or names and any(not named(e) for e in downs):
        return {}, "You clicked more than one thing. Show me just the one to watch for."
    e = next((e for e in downs if named(e) or e.get("see")), None)
    if e is None:
        return {}, "I couldn't make out what you clicked there. Show me once more, and click right on it."
    e = dict(e)
    if not names:
        if e.get("of"):
            return demo, ""   # learnt already, from more than a click tells
        kept, one = sight.learn(seen)
        if not one:
            return {}, "You clicked more than one thing. Show me just the one to watch for."
        e.pop("a", None)
        e.update(see=[sight.pack(k) for k in kept], says=" ".join(filter(None, map(sight.words, kept))))
    up = next((dict(u) for u in demo["events"] if u["k"] == "up" and u["b"] == e["b"] and u["t"] >= e["t"]), {**{k: v for k, v in e.items() if k in ("b", "n", "x", "y", "w", "t")}, "k": "up"})
    return {**demo, "events": [e, up]}, ""


def _time(seconds: float) -> str:
    n = round(seconds)
    if n < 90:
        return f"{n} second{'s' * (n != 1)}"
    return f"{n / 60:.0f} minutes" if n < 5400 else f"{n / 3600:.1f} hours"


def _until(u: dict) -> str:
    what = u.get("what", "")
    return {"appears": f"{what} shows up", "text": f"\u201c{what}\u201d can be read there", "disappears": f"{what} is gone", "enabled": f"{what} can be pressed", "complete": "the progress is through", "content": "there is nothing more",
            "app": f"{what or 'the page'} {u.get('change', 'has loaded').replace('loaded', 'has loaded')}".replace("has has", "has")}.get(u["kind"], u["kind"])


_YES_RE = re.compile(r"\b(?:yes|yeah|yep|sure|exactly|same|again|please|do)\b", re.I)
_NO_RE = re.compile(r"\b(?:no|nope|not|don'?t)\b", re.I)
# What an answer to each question can come to, the first that fits.
_ANSWERS = {
    "values": (), "source": (), "column": (), "each": (),
    "stride": (("every", r"\b(?:every (?:single )?(?:row|one|line)|all|each (?:row|one)|next|no)\b"), ("as shown", r"\b(?:leave|skip|as many|like (?:that|i did|me)|same|yes|yeah|other|second|third)\b")),
    "go_on": ((False, _NO_RE.pattern), (True, r"\b(?:yes|yeah|yep|sure|please|go on|keep|continue|right|correct|exactly|do)\b")),
    "target": (("last", r"\b(?:last|latest|second|third)\b"), ("first", r"\bfirst\b")),
    "optional": (("never", r"\b(?:not at all|never|leave|skip|drop|no|don'?t|without)\b"), ("there", r"\b(?:when|if|there|sometimes|appears?|shows?|comes?)\b"), ("always", r"\b(?:every|each|always|yes|yeah|all)\b")),
    "order": (("last", r"\b(?:now|last|latest|second|this|new|either|doesn'?t matter)\b"), ("first", r"\b(?:first|before|earlier|old|original)\b")),
    "heading": ((False, r"\b(?:no|not|isn'?t)\b"), (True, r"\b(?:heading|header|title|yes|yeah|yep|skip|leave)\b"), (False, r"\b(?:first|do|entry|item|include)\b")),
    "half": (("next", r"\b(?:next|skip|go on|move on|carry on|leave)\b"), ("again", r"\b(?:again|start|over|redo|that one|same|yes)\b"))}


def _items_on(demo: dict, name: str, seen: list[int]):
    """i -> the i-th of the things of one name after the last one clicked; None when they weren't taken in turn."""
    apart = {b - a for a, b in zip(seen, seen[1:])}
    twins = next(e["a"].get("twins") or 0 for e in demo["events"] if e.get("var") == name and e["k"] == "down")
    by = apart.pop()
    return None if apart or not by else lambda i: n if 0 <= (n := seen[-1] + by * i) < twins else None


def _always(demo: dict, name: str, v: dict, which: str) -> dict:
    """The one they said, every time."""
    want = v["texts"][0 if which == "first" else -1]
    put = {"label": want, "id": "", "near": [], "own": None, "twins": None} if v["kind"] == "label" else {"nth": want, "own": [], "near": []}
    return {**demo, "events": [{**e, "a": {**e["a"], **put}} if e.get("var") == name and "a" in e else e for e in demo["events"]]}


def _begins_with_click(demo: dict, i: int) -> bool:
    """What comes there puts the cursor where it belongs by itself, so it doesn't matter what was clicked meanwhile."""
    first = next((e for e in demo["events"][i:] if e["k"] != "move"), None)
    return bool(first and first["k"] == "down" and first.get("a"))


def _notes(table, wrong: dict, twice: list, alike: list, changed: bool) -> str:
    """What the user has to know about the rows before they are entered. Rows are named by number, never by what is in them."""
    said = []
    if changed:
        said.append(f"{table.name[0].upper() + table.name[1:]} was changed since last time; what I entered then I leave out.")
    if wrong:
        some = [f"{table.number(r)} {why}" for r, why in list(wrong.items())[:3]]
        some[0] = some[0][0].upper() + some[0][1:]
        said.append(", ".join(some) + (f", and {len(wrong) - 3} more have something missing or wrong" if len(wrong) > 3 else "") + f". I'm leaving {'that one' if len(wrong) == 1 else 'those'} out.")
    if twice:
        a, b = twice[0]
        said.append(f"R{table.number(a)[1:]} is the same as {table.number(b)}" + (f", and {len(twice) - 1} more are like that" if len(twice) > 1 else "") + ", so I enter it once.")
    if alike:
        said.append(f"R{table.number(alike[0][0])[1:]} and {table.number(alike[0][1])} give the same entry; I enter both.")
    return " ".join(said)


def _by_rows(demo: dict) -> bool:
    """Something in a table was clicked, so "again" could mean the same row or the next."""
    return any("row" in (e.get("a") or {}) and e["a"].get("rows", 2) > 1 for e in demo["events"] if e["k"] == "down")


def cut(demo: dict, step: dict, put: dict | None = None) -> dict:
    """The demonstration without that step, or with another in its place (between two, when the step is empty); what comes after moves up or back in time."""
    before, old, after = demo["events"][:step["from"]], demo["events"][step["from"]:step["to"]], demo["events"][step["to"]:]
    windows, pictures = list(demo["windows"]), list(demo.get("pictures") or [])
    new, last = [], before[-1]["t"] if before else after[0]["t"] - steps.JOINT if after else 0.0
    start, end = (old[0]["t"], old[-1]["t"]) if old else (last + steps.JOINT * bool(before), last)
    if put:
        to = []
        for w in put["windows"]:
            same = next((i for i, v in enumerate(windows) if v.get("id") == w.get("id") and v["bundle"] == w["bundle"]), None)
            if same is None:
                windows.append(w)
                same = len(windows) - 1
            to.append(same)
        new = [{**e, "t": e["t"] + start, "w": to[e["w"]], **({"v": e["v"] + len(pictures)} if "v" in e else {})} for e in put["events"]]
        pictures += put.get("pictures") or []
    shift = (new[-1]["t"] if new else start) - end
    events = steps.tidy(before + new + [{**e, "t": e["t"] + shift} for e in after])
    return {**demo, "windows": windows, "pictures": pictures, "events": events, "seconds": events[-1]["t"] if events else 0.0}


SESSION = Session()
command, halts, stop, take_trouble = SESSION.command, SESSION.halts, SESSION.stop, SESSION.take_trouble


def is_open() -> bool:
    return SESSION.open()


def quick(said: str) -> bool:
    """A short sentence that can only be about what is being watched or played: a stop, a pause, or the end of the showing."""
    state = SESSION.state()
    return bool(read.quick(said, state)) or state == "watching" and len(said.split()) <= 8


def stop_early(words: str) -> bool:
    """At the first pause in what is being said, before the sentence is made out for good: only a plain stop."""
    return SESSION.state() in ("playing", "paused") and bool(read.STOP_RE.match(words)) and stop("you said stop")
