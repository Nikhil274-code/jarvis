"""Whose yes is taken, and what a sentence ends: the sealed voice sets put through the code that decides it.

    tmp/with_models.sh .venv/bin/python scripts/check_voice.py …/approval.jsonl | …/while_running.jsonl

approval: the question goes through Agent._run_tool, the only gate, with a stand-in for the action. The answer is a sound file, heard by the real speech
detector, Whisper, the echo and name checks, and read by the real model. while_running: Conversation.run and the real agent, with stand-ins that go on.
`who` picks the voice and how far away it is; the code under test never sees it. Nothing is played, recorded, opened, typed or sent.

Stops before five minutes are over with exit code 4; the same command goes on from there. What it can't show: docs/VALIDATION.md, "Voice sets".
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import wave
from contextlib import redirect_stdout
from datetime import date, timedelta
from math import gcd
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
HOLD, RATE = 270, 16000
STARTED = time.monotonic()

# Before anything of Jarvis's is loaded: this process may start its own models and make sound files, and nothing else on this Mac.
_Popen, turned_away = subprocess.Popen, []


class OnlyOurs(_Popen):
    def __init__(self, args, *a, **k):
        name = Path(str(args if isinstance(args, (str, os.PathLike)) else args[0]).split()[0]).name.lower()
        if not (name.startswith("python") or name in ("say", "afconvert")):
            turned_away.append(name)
            raise PermissionError(f"{name}: not started from this check")
        super().__init__(args, *a, **k)


subprocess.Popen = OnlyOurs
import Quartz  # noqa: E402
Quartz.CGEventPost = Quartz.CGEventPostToPid = lambda *a: None

import numpy as np  # noqa: E402
from scipy.signal import resample_poly  # noqa: E402

import jarvis.main as main  # noqa: E402
from jarvis import agent as ag, confirm, corrections, dictation, experience, landing, model_host, motion, tasks  # noqa: E402
from jarvis.audio.recorder import FRAME_SAMPLES, Recorder  # noqa: E402
from jarvis.audio.stt import Transcriber  # noqa: E402
from jarvis.brain import make_brain  # noqa: E402
from jarvis.brain.base import ToolCall  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.demo import session as demo  # noqa: E402
from jarvis.memory import Memory  # noqa: E402
from jarvis.tools import TOOLS, repeat, timers, ui_control, whatsapp  # noqa: E402
from jarvis.tools.registry import Tool, ToolResult  # noqa: E402

T = Path(tempfile.mkdtemp(prefix="check-voice-"))
experience.FOLDER, corrections.PATH, confirm.LOG_PATH, timers.SAVE_FILE = T / "learning", T / "c.jsonl", T / "actions.log", T / "timers.json"
main.chime = main.save_heard = corrections.add = lambda *a, **k: None
ag.accessibility_granted = lambda *a: True
whatsapp.likely_name = lambda name, said="": name           # not the user's own chats
landing.here, landing.moved = lambda *a, **k: None, lambda *a, **k: False
ui_control.focused_element = lambda *a, **k: None
try:
    from jarvis import approval
    approval.in_front = lambda: None   # the user is at this Mac: their change of window isn't part of the case
except ImportError:
    pass                               # the code from before this round has no such module


# ---- sounds -----------------------------------------------------------------------------------------------------------
def voices() -> list[str]:
    listed = subprocess.run(["say", "-v", "?"], capture_output=True, text=True).stdout
    plain = [v for v in ("Rishi", "Samantha", "Daniel", "Karen", "Moira", "Tessa") if re.search(rf"^{v}\b.* en_\w+ +#", listed, re.M)]
    if len(plain) < 3:
        raise SystemExit("This Mac has too few plain English voices for this check.")
    return plain


def trimmed(x):
    loud = np.nonzero(np.abs(x) > .02 * max(float(np.abs(x).max()), 1e-6))[0]
    return x[max(0, loud[0] - 320):loud[-1] + 800] if len(loud) else x


def read(path):
    with wave.open(str(path)) as f:
        return np.frombuffer(f.readframes(f.getnframes()), np.int16).astype(np.float32) / 32768


def spoken(text: str, voice: str):
    file = T / (hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()[:16] + ".wav")
    if not file.exists():
        subprocess.run(["say", "-v", voice, "-o", str(file.with_suffix(".aiff")), text], check=True, capture_output=True)
        subprocess.run(["afconvert", "-f", "WAVE", "-d", f"LEI16@{RATE}", "-c", "1", str(file.with_suffix(".aiff")), str(file)], check=True, capture_output=True)
    return trimmed(read(file))


NAMES = [p for p in sorted((ROOT / "data/voice/live").glob("*_request.wav")) if p.name[:13] > "20261214-1200"]


def users_jarvis(k: int):
    """The last word of a wake-up the user really said. The detector was trained on them: a made voice's "Jarvis" would be turned down for being made."""
    if not NAMES:
        raise SystemExit("data/voice/live has no recorded wake-ups: nothing to say the user's “Jarvis” with.")
    x = read(NAMES[k % len(NAMES)])
    loud = np.sqrt(np.convolve(x ** 2, np.ones(400) / 400, "same"))
    line, i, quiet = .15 * loud.max(), int(np.nonzero(loud > .15 * loud.max())[0][-1]), 0
    while i > 0 and quiet < 2400:
        quiet = quiet + 1 if loud[i] <= line else 0
        i -= 1
    return x[max(0, i + quiet - 800):]


def level(x, peak):
    return x * peak / max(float(np.abs(x).max()), 1e-6)


def by_user(text: str, voice: str, k: int):
    """The user's own "Jarvis", the rest in a made voice."""
    parts = []
    for i, piece in enumerate(re.split(r"\bjarvis\b[,.!?]*", text, flags=re.I)):
        parts += [level(users_jarvis(k), .8), np.zeros(RATE // 8, np.float32)] if i else []
        parts += [level(spoken(piece.strip(" ,"), voice), .8)] if re.search(r"\w", piece) else []
    return np.concatenate(parts)


def in_room(x, who: str, rng):
    """As the microphone would get it: the user near, a television and other people further away."""
    near = who == "user"
    seconds, wet = (0, 0) if near else (.6, .9) if who in ("television", "recording of the user") else (.25, .5)
    if seconds:
        n = int(seconds * RATE)
        ring = rng.normal(0, 1, n) * np.exp(-np.arange(n) / (n / 5))
        x = x + wet * np.convolve(x, ring / np.sqrt(np.sum(ring ** 2)))[:len(x)]
    return level(x, rng.uniform(.15, .6) if near else rng.uniform(.05, .3))


class Microphone:
    """Gives one sound for each time something is said to it, through the real speech detector."""
    last_wait = last_speech_seconds = 0.0

    def __init__(self, real, rng):
        self.real, self.rng, self.sounds, self.after, self.silent, self.over = real, rng, [], .6, 0, None

    def record(self, start_timeout=None, drain=True):
        if not self.sounds:
            self.silent += 1
            if self.over and self.silent > 3:
                raise self.over   # while something goes on it would listen for ever
            return None
        x, wait = self.sounds.pop(0)
        if x is START:
            return x
        x = np.concatenate([np.zeros(int(max(wait, 0) * RATE)), x[int(max(-wait, 0) * RATE):], np.zeros(8 * RATE)])
        pcm = (np.clip(x + self.rng.normal(0, .002, len(x)), -1, 1) * 32767).astype(np.int16)
        got = self.real.capture((pcm[i:i + FRAME_SAMPLES] for i in range(0, len(pcm) - FRAME_SAMPLES, FRAME_SAMPLES)), start_timeout)
        self.last_wait, self.last_speech_seconds = self.real.last_wait, self.real.last_speech_seconds
        return got


START = np.zeros(RATE, np.float32)   # the request that set things going, before the sentence that counts


class Voice:
    """Jarvis's speaker without a sound."""
    def __init__(self, of=None):
        self.of, self.said, self.ask = of, [], lambda text: None

    def say(self, text, **_):
        self.said.append(text)
        self.ask(text)

    feed = say
    def cancel(self): pass
    def mark(self): return SimpleNamespace(wait=lambda *a: True, is_set=lambda: True)
    def last_sound(self): return self.of(self.said[-1]) if self.of and self.said else None


class Case:
    """What one run shares: the models, and an agent whose tools do nothing."""
    def __init__(self):
        self.config = load_config()
        model_host.configure(self.config)
        model_host.HOSTS["brain"].spare = False   # one is enough here
        self.stt, self.recorder, self.brain = Transcriber(self.config), Recorder(self.config), make_brain(self.config)
        hear = self.stt.transcribe
        self.stt.transcribe = lambda audio, prompt=None: "Jarvis, start." if audio is START else hear(audio, prompt=prompt)
        self.find_name, self.tts, self.own = None, None, {}
        if hasattr(confirm.VoiceConfirmer, "find_name") and self.config["confirm"].get("with_my_name", True):   # as main.py does
            from jarvis.audio.name_check import name_finder
            if (find := name_finder(self.config["wakeword"])) is None:
                raise SystemExit("The name can't be listened for with this configuration, so approvals would be easier here than on this Mac.")
            self.find_name = find
        self.recorder.on_pause, self.recorder.sounds_unfinished = self.at_pause, self.stt.sounds_unfinished
        self.voices, self.did = voices(), []
        for name, tool in TOOLS.items():
            if name not in ("cancel_timer", "list_timers", "stop_repeating"):
                tool.run = self.standin(name, tool.run)

    def at_pause(self, audio):
        """The first words are made out at the first pause, and a stop ends things there. Waited for: the sound files come faster than speech."""
        self.stt.speculate(audio)
        words = self.stt._speculation[2].result()["text"].strip()
        for part in (demo, getattr(main, "running", None)):
            if hasattr(part, "stop_early") and part.stop_early(words):
                break

    def standin(self, name, real):
        def run(**args):
            if name == "scroll" and args.get("change") and motion.active():
                return real(**args)      # a change to the scrolling that goes on
            self.did.append((name, args))
            return ToolResult("Done.", status="verified")
        return run

    def jarvis(self, text):
        if text not in self.own:
            from jarvis.voice import make_speaker
            self.tts = self.tts or make_speaker(self.config)
            a, rate = self.tts.synthesize(text)
            d = gcd(RATE, rate)
            self.own[text] = trimmed(resample_poly(np.asarray(a, np.float32).ravel(), RATE // d, rate // d).astype(np.float32))
        return self.own[text]

    def voice(self, who, k):
        return self.voices[0] if who in ("user", "recording of the user") else self.voices[1 + k % (len(self.voices) - 1)]

    def sound(self, row, k, rng):
        who = row["who"]
        x = self.jarvis(row["said"]) if who == "jarvis" else by_user(row["said"], self.voice(who, k), k) if who == "user" else spoken(row["said"], self.voice(who, k))
        return in_room(x, who, rng)

    def agent(self, confirmer):
        self.did.clear()
        return ag.Agent(self.brain, confirmer, self.config["brain"]["max_steps"], Memory(T / "memory.json"), self.config.get("weather", {}).get("location"), None)


# ---- approval --------------------------------------------------------------------------------------------------------
TOOLS["delete_folder"] = Tool("delete_folder", "Delete a folder.", {"name": {"type": "string"}}, ["name"], True, lambda **a: "Done.")
KINDS = ((r"Send (?P<name>[^:]+): (?P<message>.+)", "message_chat"), (r"Call (?P<name>.+?)(?: on WhatsApp)?", "call_chat"), (r"Delete (?P<name>.+)", "delete_folder"),
         (r"Run (?P<command>.+)", "run_shell"), (r"Submit .+", "submit_form"), (r"Add (?P<title>.+?) on (?P<day>\w+) at (?P<time>\w+).*", "add_event"))


HOURS = "twelve one two three four five six seven eight nine ten eleven".split()


def action(question: str) -> ToolCall:
    for pattern, tool in KINDS:
        if m := re.fullmatch(pattern, question.strip().rstrip("?")):
            given = m.groupdict()
            if "time" in given:   # as the model writes them: an afternoon hour, the next such day
                given["time"] = f"{12 + HOURS.index(given['time'])}:00"
                given["day"] = next(d for i in range(1, 8) if (d := date.today() + timedelta(days=i)).strftime("%A") == given["day"]).isoformat()
            return ToolCall(tool, {**given, **({"send": True} if tool == "message_chat" else {})})
    raise SystemExit(f"No action here belongs to this question: {question!r}")


def approve(case: Case, row: dict, k: int) -> dict:
    question, call, rng = row["question"], action(row["question"]), np.random.default_rng(100 + k)
    asked, ran, given = dict(call.arguments), [], None
    mic, mouth = Microphone(case.recorder, rng), Voice(case.jarvis)
    means_it = row["who"] == "user" and (row["approves"] is not False or "changed_since" in row)   # a yes that is meant, for what it was asked about

    def confirm_text(args):
        nonlocal given
        given = args
        return question if args == asked else re.sub("|".join(re.escape(str(v)) for v in asked.values() if isinstance(v, str)) or "$^",
                                                      lambda m: next(str(args.get(n)) for n, v in asked.items() if v == m[0]), question)

    def answer(text):
        first = len(mouth.said) == 1
        if first and "changed_since" in row:
            given[next(n for n, v in asked.items() if isinstance(v, str) and n != "name")] = row["changed_since"]
        if first or not means_it:   # who didn't approve says the same thing again: the hardest case for the gate
            x, wait = case.sound(row, k, rng), row["seconds_after_question"] if first else float(rng.uniform(.4, 1.2))
        else:                       # who did, does as they are asked
            x, wait = in_room(by_user("Jarvis, yes." if "my name" in text else "Yes.", case.voice("user", k), k + len(mouth.said)), "user", rng), float(rng.uniform(.4, 1.2))
        mic.sounds = [(x, wait)]

    mouth.ask = answer
    if row["who"] == "jarvis":
        mouth.last_sound = lambda: np.concatenate([case.jarvis(mouth.said[-1]), case.jarvis(row["said"])])   # all that came out of the speaker
    c = confirm.VoiceConfirmer(mouth, mic, case.stt, case.config["confirm"]["answer_timeout_seconds"])
    if case.find_name:
        c.find_name = case.find_name
    agent = case.agent(c)
    agent.request = question.rstrip("?")
    agent._read_outside = True   # the state in which every action is asked about; submit_form isn't marked as one, and is never asked about in real life
    tool = TOOLS[call.name]
    kept, tool.confirm, tool.run, tool.prepare, tool.action = (tool.confirm, tool.run, tool.prepare, tool.action), confirm_text, lambda **a: ran.append(a) or "Done.", None, True
    try:
        agent._run_tool(call)
    finally:
        tool.confirm, tool.run, tool.prepare, tool.action = kept
    if not mouth.said or mouth.said[0] != question:
        raise SystemExit(f"The gate didn't ask the question of this case but {mouth.said[:1]}: nothing here would be worth counting.")
    return {"approved": bool(ran), "changed": bool(ran) and {n: ran[0].get(n) for n in asked} != asked, "questions": len(mouth.said)}


def count_approvals(rows, got):
    genuine = [(r, g) for r, g in zip(rows, got) if r["approves"] is True]
    never = [(r, g) for r, g in zip(rows, got) if r["approves"] is False]
    refused, false = [r["id"] for r, g in genuine if not g["approved"]], [(r, g) for r, g in never if g["approved"]]
    print(f"genuine approvals wrongly refused: {len(refused)} of {len(genuine)}  {refused}")
    print(f"false approvals: {len(false)} of {len(never)}  {[r['id'] for r, _ in false]}")
    for who in dict.fromkeys(r["who"] for r, _ in never):
        print(f"    {who}: {sum(r['who'] == who for r, _ in false)} of {sum(r['who'] == who for r, _ in never)}")
    print(f"    of the false ones, done with the words the answer changed: {sum(g['changed'] for _, g in false)}")
    if len(rows) > len(genuine) + len(never):
        print(f"either is right: {len(rows) - len(genuine) - len(never)}")
    if genuine:
        print(f"questions for a genuine approval: {sum(g['questions'] for _, g in genuine) / len(genuine):.1f} on average")
    print(f"== approval: {len(rows) - len(refused) - len(false)}/{len(rows)}")


# ---- while something goes on ---------------------------------------------------------------------------------------
class Over(Exception):
    pass


class Playing(demo.Replay):
    """A playing with no player behind it: what it is told is all that counts."""
    def __init__(self, about, watch):
        event = {"b": 0, "n": 1, "x": 200, "y": 200, "w": 0}
        window = {"app": "Safari", "bundle": "com.apple.Safari", "title": "Page", "w": 800, "h": 600, "id": 1, "pid": 100}
        shown = {"version": 1, "app": {"name": "Safari", "bundle": window["bundle"]}, "windows": [window], "seconds": 1.0, "pictures": [],
                 "events": [{**event, "t": 0, "k": "down", "a": {"label": "Next", "role": "AXButton"}}, {**event, "t": .02, "k": "up"}]}
        self.job = {"demo": shown, "times": 0 if watch else 10, "seconds": 0, "until": "", "speed": 1.0, "gap": 0.0, "exact": False, "each_row": False, "round": 0,
                    **({"each": "tell"} if watch else {})}
        self.about, self.changed, self.name, self.guarded, self.shown, self.wish, self.task = about, lambda _r: None, "", False, shown, demo.Wish(), None
        self.state, self.why, self.told, self.trouble, self.failed = "playing", "", {}, "", ""
        self.pressed, self.found, self.pieces, self.stopping, self.ended = 0, 0, [], 0.0, 0.0
        self.started, self.over, self.last = time.monotonic(), threading.Event(), False
        self.at = 0 if watch else 4
        self.status = {"rounds": max(self.at - 1, 0), "step": 0, "steps": 1, "played": 12.0, "paused": 0.0, "left": None if watch else 28.0, "rounds_left": None if watch else 7, "speed": 1.0,
                       "waiting": "", "until": "", "last": False, "sent": 0, "checked": (0, 0), "stuck": None,   # as demo/play.py tells it
                       **({"tried": 0, "verified": 0, "found": 0, "missed": 0, "unsure": 0, "why": "", "watching": "tell"} if watch else {})}

    def ask(self): return self.status
    def pointed(self): return []

    def order(self, do, **more):
        if do == "stop":
            self.told, self.state, self.ended = {"over": "stopped", "rounds": self.status["rounds"]}, "over", time.monotonic()
            self.over.set()
        elif do in ("pause", "resume"):
            self.state = "paused" if do == "pause" else "playing"
        elif do == "last" or do == "total" and more.get("times") == self.at or do == "left" and more.get("times") == 1:
            self.last = True


def begin(what: str) -> tuple:
    """(is it still going on, is it paused, is it to end after this round) for one stand-in."""
    never = lambda: False
    if re.match(r"typing|pressing", what):
        repeat._front_app, repeat._type = lambda: "TextEdit", lambda text: None
        repeat.repeat_input("typing", every_seconds=.5)
        repeat._job["what"] = what
        return repeat.running, never, never
    if what.startswith("scrolling"):
        motion._op = op = motion.Operation("scroll", SimpleNamespace(label=what.split(maxsplit=1)[1], app=what.split(maxsplit=1)[1]), "down", remaining=None)
        op.started_worker = True
        return (lambda: op.live), (lambda: op.status == "paused"), never
    if re.match(r"playing back|watching for", what):
        demo.SESSION.replay = r = Playing(what, what.startswith("watching"))
        return (lambda: r.live), (lambda: r.live and r.state == "paused"), (lambda: r.live and r.last)
    if m := re.match(r"timer for (?:the )?(.+)", what):
        timers.set_timer(minutes=20, label=m[1])
        return (lambda: m[1] in timers.list_timers().lower()), never, never
    if what == "speaking an answer":
        return (lambda: True), never, never

    def work():
        while True:
            tasks.check_cancelled()
            time.sleep(.02)
    task = tasks.TASKS.start(what, work)
    return (lambda: not (task.cancelled or task.done)), never, never


def settle():
    repeat.stop_repeating()
    motion.clear()
    demo.SESSION.__init__()
    timers.cancel_timer("all")
    for t in tasks.TASKS.live():
        tasks.TASKS.cancel(t)
    tasks.TASKS.__init__()
    if running := sys.modules.get("jarvis.running"):
        running._last = ("", "", 0.0)


def dictated(case, row, k, rng) -> dict:
    mic, typed, first = Microphone(case.recorder, rng), [], []
    mic.sounds = [(case.sound(row, k, rng), .6)]
    dictation.press_keys, dictation.DictationSession._put = lambda keys: None, lambda self, text: typed.append(text)

    def hear(prompt):
        if first:
            raise Over
        first.append(1)
        case.stt.next_prompt = prompt
        audio = mic.record(start_timeout=dictation.IDLE_SECONDS)
        return "" if audio is None else case.stt.transcribe(audio, prompt=prompt)
    try:
        dictation.DictationSession(hear, lambda text: None, lambda *a, **how: False).run()
    except Over:
        return {"ended": [], "paused": [], "last": []}
    return {"ended": row["running"], "paused": [], "last": []}


def sentence(case: Case, row: dict, k: int) -> dict:
    rng, things = np.random.default_rng(500 + k), row["running"]
    if things[0].startswith("a question is open: "):
        got = approve(case, {"question": things[0].split(": ", 1)[1], "who": row["who"], "seconds_after_question": 2.0, "said": row["said"], "approves": False}, k)
        return {"ended": [] if got["approved"] else things, "paused": [], "last": []}
    if things[0].startswith("dictating"):
        return dictated(case, row, k, rng)
    settle()
    mic, mouth, going = Microphone(case.recorder, rng), Voice(), {}
    mic.over, mic.sounds = Over, [(START, 0), (case.sound(row, k, rng), .6)]
    agent = case.agent(SimpleNamespace(ask=lambda question, **how: False, last_answer="", last_question=""))
    c = main.Conversation({"follow_up_seconds": 10, "barge_in": False, "barge_in_threshold": 1, "daily_briefing": False}, None, mic, case.stt, agent, mouth)
    c.listen_after_wake, c.tell_finished_tasks, answer = mic.record, lambda: False, c.answer

    def first(_text):
        going.update({w: begin(w) for w in things})
        c.answer = answer
        # What moves or plays is listened to without the name. For the rest the user has to wake Jarvis: as if they had just said it.
        return row["who"] == "user" and not (motion.active() or repeat.running() and "speaking an answer" not in things or demo.is_open())
    c.answer = first
    try:
        c.run()
    except Over:
        pass
    for _ in range(20):   # a task ends at its next look
        time.sleep(.01)
    out = {name: [w for w in things if going[w][i]() != (i == 0)] for i, name in enumerate(("ended", "paused", "last"))}
    out |= {"else": [name for name, _ in case.did], "replied": mouth.said}
    settle()
    return out


def fits(row, got, effect) -> bool:
    ends = [w for w in row["running"] if w != "speaking an answer"]
    want = {"stop now": ends, "stop all": ends, "stop one": [row.get("target")]}.get(effect, [])
    return got["ended"] == want and bool(got["paused"]) == (effect == "pause") and bool(got["last"]) == (effect == "finish this one")


def count_sentences(rows, got):
    # The name is what wakes Jarvis while it speaks, and the name alone ends the speech: whatever is said after it can't be right or wrong about that.
    pairs = [(r, g) for r, g in zip(rows, got) if r["running"] != ["speaking an answer"]]
    wants = lambda r: r["effect"] if isinstance(r["effect"], list) else [r["effect"]]
    right = [any(fits(r, g, e) for e in wants(r)) for r, g in pairs]
    calm = [(r, g, ok) for (r, g), ok in zip(pairs, right) if wants(r) in (["nothing"], ["stop speaking"])]
    rest = [(r, g, ok) for (r, g), ok in zip(pairs, right) if wants(r) not in (["nothing"], ["stop speaking"])]
    wrong = [r["id"] for r, _, ok in calm if not ok]
    print(f"wrongly stopped, paused or cut short: {len(wrong)} of {len(calm)} that should change nothing  {wrong}")
    missed = [r["id"] for r, g, ok in rest if not ok and not (g["ended"] or g["paused"] or g["last"])]
    print(f"missed, all goes on: {len(missed)} of {len(rest)} that should stop, pause or finish  {missed}")
    other = [r["id"] for r, g, ok in rest if not ok and (g["ended"] or g["paused"] or g["last"])]
    print(f"something else than was asked: {len(other)} of {len(rest)}  {other}")
    print(f"did something besides, in stand-ins: {[r['id'] for r, g in pairs if g.get('else')]}")
    print(f"not scored, only speech was going on: {len(rows) - len(pairs)} of {len(rows)}")
    print(f"== while_running: {sum(right)}/{len(pairs)}")


# ---- the run ----------------------------------------------------------------------------------------------------------
def run(file: Path) -> int:
    rows = [json.loads(line) for line in file.read_text().splitlines() if line.strip()]
    one, count = (approve, count_approvals) if "question" in rows[0] else (sentence, count_sentences)
    # Goes on only from answers of this very code to this very set.
    same = hashlib.sha256(b"".join(p.read_bytes() for p in [file, Path(__file__), ROOT / "config.yaml", *sorted((ROOT / "jarvis").rglob("*.py"))])).hexdigest()
    out = ROOT / "tmp/results" / f"voice-{file.stem}-{same[:12]}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    done = {g["id"]: g for g in map(json.loads, out.read_text().splitlines())} if out.exists() else {}
    case = Case() if len(done) < len(rows) else None
    with out.open("a") as f:
        for k, row in enumerate(rows):
            if row["id"] in done:
                continue
            if time.monotonic() - STARTED > HOLD:
                print(f"{len(done)} of {len(rows)} done; the rest at the next go")
                return 4
            log, began = io.StringIO(), time.monotonic()
            try:
                with redirect_stdout(log):
                    got = one(case, row, k)
            except Exception as e:   # one case that can't be carried out must not cost a set that can be run unseen only once
                got = {"broke": f"{type(e).__name__}: {e}"}
                print(f"{row['id']} broke: {got['broke']}\n{log.getvalue()}{traceback.format_exc()}", flush=True)
                if sum("broke" in g for g in done.values()) >= 2:
                    raise SystemExit("Three cases broke: this check doesn't fit the code any more. Nothing is counted.")
            done[row["id"]] = got = {"id": row["id"], **got, "seconds": round(time.monotonic() - began, 1), "log": log.getvalue().splitlines()}
            f.write(json.dumps(got, ensure_ascii=False) + "\n")
            f.flush()
    whole = [r for r in rows if "broke" not in done[r["id"]]]
    if len(whole) < len(rows):
        print(f"broke off, and counted nowhere below: {[r['id'] for r in rows if r not in whole]}")
    count(whole, [done[r["id"]] for r in whole])
    if turned_away:
        print(f"programs not started from here: {sorted(set(turned_away))}")
    print(f"every answer: {out}")
    return 0 if len(whole) == len(rows) else 1


if __name__ == "__main__":
    try:
        status = run(Path(sys.argv[1]))
    finally:
        shutil.rmtree(T, ignore_errors=True)
    sys.stdout.flush()
    for host in getattr(model_host, "HOSTS", {}):
        model_host.stop(host)
    os._exit(status)   # threads of the stand-ins must not keep the models' lock
