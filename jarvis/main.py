"""Jarvis: sleep -> "Jarvis" -> listen -> think/act -> speak -> follow-ups -> sleep.

Run:  uv run python -m jarvis            voice mode
      uv run python -m jarvis --text     type requests and yes/no answers (no mic needed)
      uv run python -m jarvis --text --mute
"""

import argparse
import fcntl
import gc
import os
import signal
import subprocess
import re
import threading
import time
import sys
import traceback
import wave
from pathlib import Path

import numpy as np

from jarvis import attention, background, console, corrections, dictation, experience, form_mode, journal, lecture, motion, notices, power, running, self_test, settings, stages, tasks
from jarvis.agent import Agent
from jarvis.audio.power import WorkLock
from jarvis.brain import make_brain
from jarvis.config import ROOT, load_config
from jarvis.confirm import TextConfirmer, VoiceConfirmer, ask_for
from jarvis.day_log import DayLog
from jarvis.demo import session as demo
from jarvis.conversation import is_ack, is_dismissal, is_hesitation, is_noise, has_name, strip_wake_word
from jarvis.permissions import (missing_permissions, request_app_permissions, request_screen_recording,
                                screen_recording_granted)
from jarvis.memory import Memory
from jarvis import model_host
from jarvis.model_host import quiet_libraries
from jarvis.tools import activity, briefing, downloads, files, meetings, memory_tools, prices, profile, screenshots, timers, web, workspace
from jarvis.ui import events
from jarvis.voice import make_speaker
from jarvis.voice.base import SilentSpeaker

WAKE_SOUND = "/System/Library/Sounds/Tink.aiff"
# Less speech than this right after waking is the tail of "hey jarvis" handed back by the listener,
# not a request. Whisper invents text for such a scrap ("I'll see you next time."), so it is only
# transcribed together with what follows.
WAKE_SCRAP_SECONDS = 0.6
MAX_IGNORED = 3  # unanswered noise or "hmm"s in a row before Jarvis goes back to sleep
LOCK_PATH = ROOT / "data" / "jarvis.lock"
# The last request as Whisper got it, to check by ear when Jarvis mishears.
# Each wake-up's "hey jarvis", named by what followed: _request clips are you, and train the voice
# check on how you sound at your desk (scripts/train_my_voice.py --retrain); _empty ones show false
# wake-ups. Only the newest are kept.
WAKE_CLIPS = ROOT / "data" / "voice" / "live"
WAKE_CLIPS_KEPT = 200
HEARD_PATH = Path.home() / "Library" / "Logs" / "Jarvis" / "last_heard.wav"


def single_instance():
    """Returns the held lock file, or None if another Jarvis is already running. Two copies (the
    login item plus one opened from Finder) would both answer every "hey jarvis"."""
    LOCK_PATH.parent.mkdir(exist_ok=True)
    lock = LOCK_PATH.open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # released by the OS when the process exits
    except BlockingIOError:
        lock.close()
        return None
    lock.write(str(os.getpid()))
    lock.flush()
    return lock


class IdleUnloader:
    """Frees the brain and Whisper after a stretch with no conversation (their unload() ends their
    processes, jarvis/model_host.py)."""

    def __init__(self, idle_seconds: float, unload):
        self.idle_seconds = idle_seconds
        self.unload = unload
        self.busy = WorkLock("a request")  # held while a request is being handled
        self.last_active = time.monotonic()
        self._used = threading.Event()  # set while models may be loaded; there is nothing to watch before that
        threading.Thread(target=self._watch, name="idle-unloader", daemon=True).start()

    def touch(self):
        self.last_active = time.monotonic()
        self._used.set()

    @property
    def loaded(self) -> bool:
        return self._used.is_set()

    def _watch(self):
        while True:
            self._used.wait()
            if (left := self.last_active + self.idle_seconds - time.monotonic()) > 0:
                time.sleep(left)
                continue
            with self.busy:
                # Checked again: a conversation may have run while this waited for the lock (a 60-second
                # reply was followed by the history being wiped as Jarvis went quiet).
                if time.monotonic() - self.last_active < self.idle_seconds:
                    continue
                self.unload()
                self._used.clear()
            gc.collect()
            print(f"[jarvis] idle: models unloaded, conversation cleared ({_give_back_memory()} MB handed back)")


def _give_back_memory() -> int:
    """Hands memory freed by the unloaded models back to macOS (MB). Freed memory otherwise stays counted
    against Jarvis: ~130 MB after one conversation."""
    import ctypes
    try:
        relief = ctypes.CDLL("/usr/lib/libSystem.B.dylib").malloc_zone_pressure_relief
        relief.restype = ctypes.c_size_t
        return round(relief(None, 0) / 1e6)
    except (OSError, AttributeError) as e:
        print(f"[jarvis] couldn't hand memory back: {e}")
        return 0


def check_permissions(speaker):
    request_app_permissions()
    if not screen_recording_granted():
        request_screen_recording()
    missing = missing_permissions()
    if missing:
        msg = (f"Missing permission: {' and '.join(missing)}. Turn it on in System Settings, "
               f"Privacy and Security, for the app running Jarvis.")
        print(f"[jarvis] {msg}")
        # Accessibility is optional (only typing and key presses need it), so only Screen Recording is spoken.
        if "Screen Recording" in missing:
            speaker.say(msg)


def run_text(config: dict, mute: bool, memory: Memory):
    speaker = SilentSpeaker() if mute else make_speaker(config)
    timers.configure(speaker)
    brain = make_brain(config)
    agent = Agent(brain, TextConfirmer(), config["brain"]["max_steps"], memory,
                  config.get("weather", {}).get("location"), DayLog())
    agent.two_stage = bool(config["brain"].get("two_stage", True))
    idle = IdleUnloader(config["brain"]["idle_unload_seconds"],
                        lambda: (brain.unload(), speaker.unload(), agent.reset()))
    check_permissions(speaker)
    from jarvis import briefs
    briefs.start(brain, idle)
    print("Jarvis text mode. Type a request (Ctrl+C to quit).")
    while True:
        text = input("\nYou: ").strip()
        if not text:
            continue
        with idle.busy:
            events.state("thinking")
            brain.preload()
            speaker.preload()
            agent.handle(text, say_part=speaker.feed)
            if form_mode.take_request():
                def hear():
                    try:
                        return input("\nForm: ")
                    except EOFError:
                        return None
                form_mode.FormSession(hear, speaker.feed, agent.confirmer.ask).run()
            if dictation.take_request():
                print("(Dictation only works in voice mode.)")
            idle.touch()
        speaker.mark().wait()
        events.state("asleep")


def _start_heartbeat():
    """Touches data/heartbeat every minute; the watchdog (scripts/watchdog.py) alerts the phone if it goes stale."""
    beat = ROOT / "data" / "heartbeat"

    def loop():
        while True:
            beat.touch()
            power.pause(60)
    threading.Thread(target=loop, name="heartbeat", daemon=True).start()


def deliver_while_asleep(idle: IdleUnloader, speaker, conv):
    """A background task that finishes after the conversation ended is said at once, like a meeting heads-up."""
    while True:
        tasks.TASKS.finished.wait()
        tasks.TASKS.finished.clear()
        while tasks.TASKS.has_ready() or demo.SESSION.note:
            if power.asleep():  # said into a closed lid it would count as told
                power.pause(60)
                continue
            if not idle.busy.acquire(blocking=False):  # in a conversation, which says it itself at a pause
                background.wait_free(idle.busy)
                continue
            try:
                speaker.preload()
                if why := demo.take_trouble():
                    speaker.say(why)
                conv.tell_finished_tasks()
                speaker.mark().wait()
            finally:
                idle.touch()
                idle.busy.release()


# A reply that means the request didn't happen: three in a row pause the rule that made it (jarvis/rules.py).
AUTO_FAILED_RE = re.compile(r"^(?:that didn't work|i couldn't|i can't|i don't have|there's no|sorry)", re.I)


def typed_handler(recorder, idle, brain, speaker, conv, agent):
    def handle_typed(text, client, aloud=False, confirmer=None, wanted=lambda: True, work=None):
        """A typed request (jarvis/inbox.py, jarvis/console.py): the same agent and tools as a spoken one; yes/no goes to the typer.
        aloud=False: nothing is spoken, and the voice isn't even loaded. wanted: False once it was stopped. work(say_part): done instead of
        handing the text to the agent."""
        from jarvis.inbox import TypedConfirmer
        recorder.typed.set()  # Jarvis only waiting to hear more is no reason to keep someone who types waiting
        with idle.busy:
            recorder.typed.clear()
            if not wanted():
                return
            idle.touch()
            events.state("thinking")
            brain.preload()
            if aloud:
                speaker.preload()
            conv.current = text  # what a stop now belongs to
            print(f"You: {'(a profile detail, not logged)' if profile.is_detail(text) else experience.for_log(text)}  (typed)")
            voice_confirmer = agent.confirmer
            agent.confirmer = confirmer or TypedConfirmer(client, speaker if aloud else None)

            events.asked(confirmer.request.id if confirmer else None)

            def say_part(part):
                if not wanted():
                    return
                client.send(jarvis=part)
                if aloud:
                    speaker.feed(part)
            try:
                reply = work(say_part) if work else agent.handle(text, say_part=say_part)
                while wanted() and (more := agent.take_followup()):
                    reply = agent.handle(more, say_part=say_part)
                if aloud:
                    speaker.mark().wait(60)
                form_mode.take_request()  # it listens to the mic too
                if dictation.take_request():  # dictation listens to the mic; left waiting, it would start on the next spoken turn
                    print("[dictation] not started: the request was typed")
            finally:
                events.asked(None)
                agent.confirmer = voice_confirmer
                idle.touch()
                events.state("asleep")
            client.send(done=reply)
    return handle_typed


def run_voice(config: dict, memory: Memory):
    # Imported here so --text mode works without touching the microphone stack.
    from jarvis.audio.mic import Mic
    from jarvis.audio.recorder import Recorder
    from jarvis.audio.stt import Transcriber
    from jarvis.audio.wakeword import WakeWordListener

    speaker = make_speaker(config)
    timers.configure(speaker)
    prices.start_daily_checks()  # voice mode only: text-mode test runs mustn't search on their own
    meetings.start_watch(speaker)  # "Design review starts in 10 minutes", from the Calendar
    activity.start_watch(speaker)  # app reminders, clipboard history, time spent per app
    downloads.start_watch(speaker)  # a weekly word about a cluttered Downloads folder
    screenshots.start_index()  # reads new screenshots' text for "find the screenshot with..."
    workspace.start_autosave(activity._away)  # what's open, every 30 min, for "pick up where I left off"
    mic = Mic(config)
    listener, recorder, stt = WakeWordListener(config, mic), Recorder(config, mic), Transcriber(config)
    listener.own_sound = getattr(speaker, "recent_sound", lambda: None)  # its own voice must not wake it (jarvis/audio/wakeword.py)
    recorder.on_pause = stt.speculate  # transcription starts at the first pause (jarvis/audio/stt.py)
    recorder.sounds_unfinished = stt.sounds_unfinished  # "send it to Kabir and..." waits for the rest
    stt.on_early = lambda words: running.stop_early(words) or demo.stop_early(words)  # "stop" ends what goes on by itself at the first pause, not after the whole wait
    recorder.is_muted = mic.is_speaking = speaker.is_speaking
    brain = make_brain(config)
    confirmer = VoiceConfirmer(speaker, recorder, stt, config["confirm"]["answer_timeout_seconds"])
    if config["confirm"].get("with_my_name", True):
        from jarvis.audio.name_check import name_finder
        confirmer.find_name = name_finder(config["wakeword"])
    agent = Agent(brain, confirmer, config["brain"]["max_steps"], memory,
                  config.get("weather", {}).get("location"), DayLog())
    agent.two_stage = bool(config["brain"].get("two_stage", True))
    idle = IdleUnloader(config["brain"]["idle_unload_seconds"],
                        lambda: (brain.unload(), stt.unload(), speaker.unload(), agent.reset()))
    conv = Conversation(config["conversation"], listener, recorder, stt, agent, speaker)
    lecture.configure(mic, stt, brain, idle, speaker)  # "record this lecture" (jarvis/lecture.py)
    check_permissions(speaker)
    # "Pause listening" in the menu bar closes the microphone; the loop simply waits for audio.
    events.on("mute", mic.pause)
    events.on("unmute", mic.resume)
    events.on("stop", conv.stop)  # Esc while Jarvis talks or thinks (jarvis/ui/app.py)
    running.on_change = events.moving  # and while something scrolls or presses keys by itself
    motion.on_change = lambda _moving: running.changed()
    demo.on_change, demo.on_outline = events.demo, events.outline
    demo.on_trouble = tasks.TASKS.finished.set
    events.on("demo_stop", lambda: demo.stop("the stop button"))
    events.on("demo_done", conv.shown_enough)
    # Replays past questions at night to catch anything a change broke (jarvis/self_test.py).
    self_test.start_nightly(agent, idle.busy, is_idle=lambda: not idle.loaded, free_model=brain.unload)

    threading.Thread(target=deliver_while_asleep, args=(idle, speaker, conv), name="tasks-delivery", daemon=True).start()

    def say_notice(text):
        speaker.preload()
        before = getattr(speaker, "_epoch", 0)
        speaker.say(text)
        speaker.mark().wait()
        idle.touch()
        return getattr(speaker, "_epoch", 0) != before  # cut off with the stop key: that kind stays quiet for a day
    # Low battery, clashing meetings: said between conversations, never over one (jarvis/notices.py).
    from jarvis import briefs
    briefs.start(brain, idle)
    attention.configure(agent)
    for key, text in journal.recover():  # before anything new is asked for; said when there's a quiet moment
        notices.post(key, text)
    notices.start(idle.busy, say_notice, lambda text: agent.note("(Jarvis spoke up on its own.)", text))
    def run_on_its_own(sentence, why):
        # A rule's "do", the study guard's question (jarvis/background.py): busy is already held, so it never talks
        # over a conversation; asks out loud like any request.
        from jarvis import rules
        idle.touch()
        brain.preload()
        speaker.preload()
        print(f"Jarvis on its own ({why}): {sentence}")
        agent.automatic = True
        try:
            reply = agent.handle(sentence, say_part=speaker.feed)
            speaker.mark().wait(60)
        finally:
            agent.automatic = False
            idle.touch()
        if why.startswith("rule "):
            rule_id = int(why.split()[1])
            if (agent.outcomes and agent.outcomes[-1] in ("failed", "partial", "blocked")) or (
                    not agent.outcomes and AUTO_FAILED_RE.match(reply or "")):
                rules.failed(rule_id)
            else:
                rules.succeeded(rule_id)
    from jarvis import screen_answer
    screen_answer.start(idle.busy, brain, idle.touch)  # Cmd+E+0: answer the question on screen
    from jarvis import rules
    background.start(idle.busy, run_on_its_own)
    rules.start()  # "when X, do Y" (jarvis/rules.py)
    if old := experience.prune():
        print(f"[learning] {old} old requests that taught nothing were deleted")
    from jarvis import habits
    habits.start()  # "you open these together most evenings: make it a routine?" (jarvis/habits.py)
    from jarvis.tools import exams
    from jarvis.tools import youtube_subs
    youtube_subs.start()  # YouTube daily/weekly reports (jarvis/tools/youtube_subs.py)
    _start_heartbeat()  # proof of life for scripts/watchdog.py
    exams.start()  # exams in the calendar get revision reminders (jarvis/tools/exams.py)

    handle_typed = typed_handler(recorder, idle, brain, speaker, conv, agent)
    def handle_phone(text, confirmer):
        # Typed on the phone (jarvis/phone_remote.py): the same agent, but silent; the reply goes back to the phone.
        with idle.busy:
            idle.touch()
            events.state("thinking")
            brain.preload()
            print(f"You: {'(a profile detail, not logged)' if profile.is_detail(text) else experience.for_log(text)}  (from the phone)")
            voice_confirmer = agent.confirmer
            agent.confirmer, agent.from_phone = confirmer, True
            said = []
            try:
                while text:
                    before = len(said)
                    reply = agent.handle(text, say_part=said.append)
                    if len(said) == before:  # done without a word: at the Mac the screen shows it, not here
                        said.append(reply)
                    text = confirmer.take_correction() or agent.take_followup()
                dictation.take_request()  # both listen to the mic: not for a request from the phone
                form_mode.take_request()
            finally:
                agent.confirmer, agent.from_phone = voice_confirmer, False
                idle.touch()
                events.state("asleep")
            print(f"[phone] replied: {' '.join(said)}")
            return " ".join(s.strip() for s in said if s and s.strip())
    from jarvis import inbox, phone_remote
    console.Desk(handle_typed, conv.stop, agent, speaker, idle, mic, conv.shown_enough)
    events.desk(hello=console.hello(config, time.time(), demo.watches()))
    phone_remote.start(handle_phone)
    inbox.serve(handle_typed)
    mic.start()
    if revive := getattr(mic, "revive", None):  # a microphone can come out of sleep dead; in a thread: opening one takes a moment
        power.on("woke", lambda: mic.paused.is_set() or threading.Thread(target=revive, name="mic-revive", daemon=True).start())
    _music("unduck")  # music left turned down if Jarvis stopped mid-conversation
    print("Jarvis is asleep. Say 'Jarvis'.")
    while True:
        score = listener.wait()
        with idle.busy:
            idle.touch()  # a long conversation doesn't count as idle time
            events.state("listening")  # same moment as the chime
            print(f"[jarvis] awake (score {score:.2f})")
            _music("duck")
            brain.preload()  # all load in the background while you talk
            stt.preload()
            speaker.preload()
            asked = False
            try:
                asked = conv.run()
            except Exception:
                # One failed request must not kill the always-on assistant; the full traceback
                # goes to the log so the cause is still visible.
                traceback.print_exc()
                speaker.say("Sorry, something went wrong.")
            finally:
                _music("unduck")
            idle.touch()
            save_wake_clip(listener.last_wake, score, asked)
        events.state("asleep")
        print("[jarvis] asleep")


class Conversation:
    """One wake-up: answer, then keep listening for follow-ups until silence or a dismissal."""

    def __init__(self, cfg: dict, listener, recorder, stt, agent, speaker):
        self.follow_up = float(cfg["follow_up_seconds"])
        self.barge_in = bool(cfg["barge_in"])
        self.barge_in_threshold = float(cfg["barge_in_threshold"])
        self.daily_briefing = bool(cfg.get("daily_briefing", True))
        self.listener, self.recorder, self.stt = listener, recorder, stt
        self.agent, self.speaker = agent, speaker
        self.stopped = threading.Event()  # the stop key was pressed during this reply
        self.stops = 0  # how often it was pressed: a request said before a press isn't carried out after it (run)
        self.current = ""  # the request being answered, for the corrections list

    def stop(self):
        """The stop key: silence now, and drop the rest of this reply, including sentences the
        model is still writing (they'd otherwise start playing right after the cut)."""
        print("[jarvis] stopped by the stop key")
        if not self.stopped.is_set():
            corrections.add("stopped", self.current)
        self.stopped.set()
        self.agent.stopped.set()
        self.stops += 1
        running.stop_acting("the stop key")
        self.speaker.cancel()

    def shown_enough(self):
        """The sign's button while watching: the same as saying "that's it"."""
        self.agent.note("(They pressed Done after showing me something.)", demo.SESSION.enough())

    def _feed(self, text: str):
        if not self.stopped.is_set():
            self.speaker.feed(text)

    def run(self) -> bool:
        """True if a request was heard (False: the wake-up was followed by nothing usable)."""
        asked = False
        chime()
        audio = self.listen_after_wake()
        just_woke = first = True
        ignored = 0  # noise and "hmm"s in a row that got no answer
        while audio is not None:
            stages.begin(getattr(self.recorder, "last_hold", 0.0))  # A: where a request's time goes (jarvis/stages.py)
            save_heard(audio)
            stops = self.stops
            with stages.part("transcription"):
                heard = self.stt.transcribe(audio)
            if first and not has_name(heard) and not self.name_was_said():
                print(f"[jarvis] woken by something that wasn't my name; going back to sleep (heard {heard!r})")
                return asked
            first = False
            text = strip_wake_word(heard)
            print(f"You: {'(a profile detail, not logged)' if profile.is_detail(text) else experience.for_log(heard)}")
            if heard.strip() and not text:
                # Only the wake word: right after waking you paused before the question, or in a follow-up you
                # said "hey jarvis" again (which used to end the conversation). The question comes next.
                if not just_woke:
                    chime()
                just_woke = True
                audio = self.recorder.record(drain=False)
                continue
            woke, just_woke = just_woke, False
            if self.stops != stops:
                print("[jarvis] the stop key was pressed after that was said; not doing it")
                audio = self.hear_next()
                continue
            if running.everything_said(text) and (tasks.TASKS.live() or running.acting()):
                was, told = running.stop_everything("You asked me to stop everything.")
                self.agent.note(text, f"(Stopped: {', '.join(was) or 'nothing that moved'}. {told})")
                if told:   # a task can't be seen ending
                    self.speaker.say(told)
                asked, ignored = True, 0
                audio = self.hear_next()
                continue
            if running.stop_said(text) and (not demo.quick(text) or running.acting() != ["playing"]):
                # No model and no name needed: what goes on by itself ends on the word. Seen on the screen, so nothing is said.
                was = running.stop_acting("You asked me to stop.") or [running.just_ended() or "scrolling"]
                self.agent.note(text, f"({motion.describe()})" if "scrolling" in was else f"(Stopped {', '.join(was)}.)")
                asked, ignored = True, 0
                audio = self.hear_next()
                continue
            showing = demo.quick(text)
            if not text or is_dismissal(text) and not showing:  # "that's it" ends the showing, not the conversation
                return asked
            if is_noise(text, self.stt.last_logprob) or (not woke and not self.agent.is_for_me(text)):
                # Background talk in a follow-up window is ignored; after the wake word it was meant for Jarvis.
                print(f"[jarvis] not clear enough to answer (log-probability {self.stt.last_logprob:.2f})")
                if woke:
                    self.speaker.say("Sorry, I didn't catch that.")
                ignored += 1
                if ignored >= MAX_IGNORED and not running.listening() and not demo.is_open():  # a TV left on would otherwise keep Jarvis awake for ever
                    return asked
                self.stt.next_prompt = self.stt.plain_hints()
                audio = self.hear_next()
                continue
            if woke and not self.agent.is_request(text):
                # Woken by a TV or other people talking: back to sleep without a word.
                print("[jarvis] that wasn't said to me (TV or background talk); going back to sleep")
                return asked
            if not woke and not showing and is_ack(text) and (is_hesitation(text) or not self.agent.asked_last()):
                print("[jarvis] just an acknowledgement; still listening")
                ignored += 1
                if ignored >= MAX_IGNORED and not demo.is_open():
                    return asked
                self.stt.next_prompt = self.stt.plain_hints()
                audio = self.hear_next()
                continue
            if not woke and self.agent.awareness.clarify(self.stt, audio, text):
                self.speaker.say("I heard two different questions. Could you repeat that?")
                self.stt.next_prompt = self.stt.plain_hints()
                audio = self.hear_next()
                continue
            if self.stops != stops:
                print("[jarvis] the stop key was pressed meanwhile; not doing it")
                audio = self.hear_next()
                continue
            asked, ignored = True, 0
            interrupted = self.answer(text)
            # "No. Open Spotify." to "Open Splatter?": do what was meant instead of dropping it.
            while not interrupted:
                if fixed := self.take_correction():
                    print(f"You (correcting): {experience.for_log(fixed)}")
                    corrections.add("no, I meant", self.agent.request,
                                    getattr(self.agent.confirmer, "last_question", ""), said=fixed)
                elif fixed := self.agent.take_followup():  # "yes, and also ..."
                    print(f"You (also): {experience.for_log(fixed)}")
                else:
                    break
                interrupted = self.answer(fixed)
            if form_mode.take_request():
                self.fill_form()
                return asked
            if dictation.take_request():
                self.dictate()
                return asked
            if interrupted:
                print("[jarvis] interrupted")
                chime()
                just_woke = True
                audio = self.listen_after_wake()
            elif self.follow_up > 0:
                if self.tell_finished_tasks():  # a background lookup finished while we talked
                    chime()
                    just_woke = True
                    audio = self.listen_after_wake()
                    continue
                print(f"[jarvis] listening for a follow-up ({self.follow_up:g} s)")
                self.stt.next_prompt = self.agent.awareness.hints(self.stt.plain_hints())
                audio = self.hear_next()
                # The day's briefing waits for a quiet moment: given after the first answer, it cut into
                # a conversation about movie tickets.
                if audio is None and not (getattr(self.recorder, "typed", None) and self.recorder.typed.is_set()) and settings.on("briefing", self.daily_briefing) and briefing.due_today() and self.free_moment("briefing"):
                    if self.brief():
                        chime()
                        just_woke = True
                        audio = self.listen_after_wake()
            else:
                return asked
        return asked

    def _own_reply(self, audio) -> str:
        """The measures, when this is what Jarvis just said coming back. Only a clear match, as for the wake word (jarvis/audio/echo.py)."""
        played = getattr(self.speaker, "recent_sound", lambda: None)()
        if played is None:
            return ""
        from jarvis.audio import echo
        own, how = echo.own_voice(audio, played, certain=True)
        return how if own else ""

    def hear_next(self):
        """What is said in the follow-up window. It stays open while something goes on by itself: "stop" must not need the name."""
        typed = getattr(self.recorder, "typed", None)
        signal = {"give_up": typed} if typed is not None else {}
        audio = self.recorder.record(start_timeout=self.follow_up, drain=True, **signal)
        if audio is not None and (mine := self._own_reply(audio)):  # its last words coming back were taken for a request (C, 2026-12-22)
            print(f"[jarvis] that was my own voice ({mine}); still listening")
            audio = self.recorder.record(start_timeout=self.follow_up, drain=False, **signal)
            if audio is not None and self._own_reply(audio):
                audio = None
        while audio is None and not (typed and typed.is_set()) and (running.listening() or demo.is_open()):
            if why := demo.take_trouble():
                self.speaker.say(why)
            audio = self.recorder.record(start_timeout=self.follow_up, drain=False, **signal)
        if audio is None and (why := demo.take_trouble()):
            self.speaker.say(why)
        if audio is None and (why := motion.take_failure()):  # it ended by itself in a way worth knowing, and nobody has asked
            self.speaker.say(why)
        return audio

    def name_was_said(self) -> bool:
        """Whisper's second opinion on the sound that woke Jarvis. A video woke it twice on 2026-12-14 and what it
        said got typed; of 98 real wake-ups this turns away one (tmp/results/2026-12-14-name-check.txt)."""
        clip = self.listener.last_wake
        if clip is None:
            return True
        kept = self.stt.last_logprob, self.stt.last_no_speech  # of the request, read after this
        said = self.stt.transcribe(clip.astype(np.float32) / 32768, prompt="Jarvis.")
        self.stt.last_logprob, self.stt.last_no_speech = kept
        return has_name(said)

    def listen_after_wake(self):
        """The request said with or after "hey jarvis" (kept: drain=False). A pause after the wake
        word leaves only a scrap of it first; then the question that follows is added to it."""
        audio = self.recorder.record(drain=False)
        if audio is None or self.recorder.last_speech_seconds >= WAKE_SCRAP_SECONDS:
            return audio
        more = self.recorder.record(drain=False)
        return None if more is None else np.concatenate([audio, more])

    def answer(self, text: str) -> bool:
        """Think and speak; sentences play while later ones are still being generated.
        With barge-in on, a "hey jarvis" heard while Jarvis talks cuts it off; returns True then."""
        self.stopped.clear()
        self.current = text
        events.asked("voice")
        events.desk(turn={"who": "you", "text": console.shown(text), "via": "voice"})
        take_played = getattr(self.speaker, "take_played", lambda: [])
        take_played()
        try:
            reply = self.agent.handle(text, say_part=self._feed)
        except BaseException:
            self.speaker.cancel()
            raise
        events.asked(None)
        interrupted = self.wait_spoken(reply)
        stages.end()  # A
        attention.after_turn(reply, cut_off=interrupted or self.stopped.is_set())
        if interrupted or self.stopped.is_set():
            # The next request is often about what was being said, so the brain learns where it stopped.
            self.agent.cut_off(" ".join(take_played()))
        return interrupted

    def take_correction(self) -> str | None:
        take = getattr(self.agent.confirmer, "take_correction", None)
        return take() if take else None

    def fill_form(self):
        """Form mode: listen without the wake word until "done"; see jarvis/form_mode.py."""
        def hear():
            self.stt.next_prompt = form_mode.FORM_PROMPT
            audio = self.recorder.record(start_timeout=form_mode.IDLE_SECONDS, drain=True)
            # Not saved to last_heard.wav: what's dictated into a form stays out of the files.
            return None if audio is None else self.stt.transcribe(audio, prompt=form_mode.FORM_PROMPT)
        self.speaker.mark().wait()  # "Form mode on..." finishes before listening starts
        # Read-backs repeat what was dictated, so they stay out of the log.
        form_mode.FormSession(hear, lambda text: self.speaker.feed(text, log=False), self._ask_to_send).run()
        self.speaker.mark().wait()

    def _ask_to_send(self, question: str, **how) -> bool:
        """All that typing and form mode ever ask is whether something may be sent."""
        return ask_for(self.agent.confirmer, question, **how)

    def dictate(self):
        """Dictation: type what's said until "stop dictation"; see jarvis/dictation.py."""
        def hear(prompt):
            self.stt.next_prompt = prompt
            audio = self.recorder.record(start_timeout=dictation.IDLE_SECONDS, drain=True)
            # Not saved to last_heard.wav, and not logged: dictated text stays out of the files.
            return None if audio is None else self.stt.transcribe(audio, prompt=prompt)
        self.speaker.mark().wait()  # "Dictation on..." finishes before listening starts
        dictation.DictationSession(hear, lambda text: self.speaker.feed(text, log=False), self._ask_to_send).run()
        # Typing began with Jarvis's "Go ahead.", which made the next request ("Jarvis, close Chrome") get
        # typed too. Recording the end replaces it as Jarvis's last line. The dictated words stay out.
        self.agent.note("(Typing mode ended.)", "Done.")
        self.speaker.mark().wait()

    @staticmethod
    def free_moment(kind: str) -> bool:
        """The briefing once came in the middle of an unanswered question about the battery (2026-12-19)."""
        choice = attention.decide(kind, 0, attention.moment())
        attention.log(kind, choice)
        return choice[0] == attention.SPEAK_NOW

    def brief(self) -> bool:
        """The day's first briefing, once the day's first conversation goes quiet: asked for nothing, Jarvis
        would otherwise make you wait through it before your question. Returns True if cut off."""
        self.stopped.clear()
        self.current = "the morning briefing"
        text = briefing.daily_briefing()
        print("[jarvis] daily briefing")
        self.agent.note("(Jarvis gave the daily briefing without being asked.)", text)
        self._feed(text)
        return self.wait_spoken(text)

    def tell_finished_tasks(self) -> bool:
        """Speaks background tasks that finished ("Your flight search to Prague is done. ..."). True if cut off."""
        for task in tasks.TASKS.ready():
            text = tasks.spoken(task)
            self.agent.note(f"(Background task finished: {task.label}.)", text)
            self.stopped.clear()
            self._feed(text)
            if self.wait_spoken(text):
                return True
        return False

    def wait_spoken(self, reply: str) -> bool:
        """Waits while reply is spoken. With barge-in on, a "hey jarvis" heard meanwhile cuts it
        off and returns True."""
        done = self.speaker.mark()
        if not self.barge_in:
            done.wait()
            return False
        # Talking over Jarvis muffles "hey jarvis", so a lower bar applies while it speaks. Its own
        # voice scores ~0 unless it says its name, so keep the normal bar for replies that do.
        threshold = None if "jarvis" in reply.lower() else self.barge_in_threshold
        heard = self.listener.wait(until=done, threshold=threshold) is not None
        if heard:
            self.speaker.cancel()
            done.wait()
        return heard


class Timestamped:
    """Prefixes each line written to the log with the time, so slow replies and odd wake-ups can
    be traced afterwards. Only used when output goes to a file (the app), not a terminal."""

    def __init__(self, stream):
        self.stream, self.at_line_start = stream, True

    def write(self, text: str) -> int:
        for part in text.splitlines(keepends=True):
            if self.at_line_start and part.strip():
                self.stream.write(time.strftime("%H:%M:%S "))
            self.stream.write(part)
            self.at_line_start = part.endswith("\n")
        return len(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)


def write_wav(path: Path, audio: np.ndarray):
    """16 kHz mono; float audio (-1..1) or int16."""
    if audio.dtype != np.int16:
        audio = (np.clip(audio, -1, 1) * 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(audio.tobytes())


def save_heard(audio: np.ndarray):
    try:
        write_wav(HEARD_PATH, audio)
    except OSError as e:  # a diagnostic; never worth failing a request over
        print(f"[jarvis] couldn't save {HEARD_PATH}: {e}")


def _music(action: str):
    """Turn playing music down while listening, back up after (jarvis/tools/media.py duck/unduck)."""
    from jarvis.tools import media
    try:
        getattr(media, action)()
    except Exception as e:  # Spotify slow to answer must not stop Jarvis listening
        print(f"[music] couldn't {action} the music: {e}")


def save_wake_clip(audio: np.ndarray | None, score: float, asked: bool):
    if audio is None:
        return
    name = f"{time.strftime('%Y%m%d-%H%M%S')}_{score:.2f}_{'request' if asked else 'empty'}.wav"
    try:
        write_wav(WAKE_CLIPS / name, audio)
        for old in sorted(WAKE_CLIPS.glob("*.wav"))[:-WAKE_CLIPS_KEPT]:
            old.unlink()
    except OSError as e:
        print(f"[jarvis] couldn't save wake clip {name}: {e}")


def chime():
    # Not waited on: the mic keeps buffering, so words said over the chime are kept.
    subprocess.Popen(["afplay", WAKE_SOUND])


def run_check():
    """Diagnostics, mainly for Jarvis.app: open -W -a Jarvis --stdout log.txt --args --check"""
    from jarvis import apple_data
    from jarvis.permissions import accessibility_granted
    from jarvis.tools.contacts import find_people
    from jarvis.tools.events import get_events
    print(f"running as Jarvis.app: {apple_data.in_app()}")
    print(f"screen recording: {screen_recording_granted()}  accessibility: {accessibility_granted()}")
    if apple_data.in_app():
        print(f"calendar: {apple_data.calendar_access()}  contacts: {apple_data.contacts_access()}")
    print(f"microphone: {apple_data.microphone_status()}")
    import numpy as np
    import sounddevice as sd
    audio = sd.rec(16000, samplerate=16000, channels=1, dtype="float32")
    sd.wait()
    print(f"microphone level over 1 s: {float(np.sqrt(np.mean(audio ** 2))):.5f} (0 means silence)")
    for label, fn in (("calendar today", lambda: get_events("today")),
                      ("contacts lookup", lambda: f"{len(find_people('a'))} people match 'a'")):
        start = time.monotonic()
        try:
            result = fn()
        except Exception as e:  # report every check, even after one fails
            result = f"FAILED: {e}"
        print(f"{label} ({time.monotonic() - start:.2f} s): {result}")


def main():
    parser = argparse.ArgumentParser(description="Jarvis voice assistant")
    parser.add_argument("--text", action="store_true", help="type instead of speaking")
    parser.add_argument("--mute", action="store_true", help="with --text: print replies instead of speaking")
    parser.add_argument("--check", action="store_true",
                        help="print permissions and time a calendar and contacts lookup, then exit")
    args = parser.parse_args()
    if args.check:
        run_check()
        return
    lock = single_instance()
    if lock is None:
        print("Jarvis is already running (see its menu-bar icon).")
        return
    # A process started in the background (shell "&", some launchers) inherits "ignore Ctrl+C";
    # without this, neither Ctrl+C nor the menu bar's Quit (which sends SIGINT) would stop Jarvis.
    signal.signal(signal.SIGINT, signal.default_int_handler)
    if not sys.stdout.isatty():
        sys.stdout = Timestamped(sys.stdout)
    quiet_libraries()
    config = load_config()
    model_host.configure(config)  # Gemma, Whisper and Kokoro run in child processes (jarvis/model_host.py)
    files.configure(config)
    web.configure(config)
    memory = Memory()
    memory_tools.configure(memory)
    ui = None
    if config.get("ui", {}).get("enabled", False):
        ui = events.start()
        # "Quit Jarvis" in the menu bar: the same clean exit as Ctrl+C.
        events.on("quit", lambda: os.kill(os.getpid(), signal.SIGINT))
    power.start(ui is not None)
    try:
        if args.text:
            run_text(config, args.mute, memory)
        else:
            run_voice(config, memory)
    except (KeyboardInterrupt, EOFError):
        print("\nJarvis stopped.")
    finally:
        demo.SESSION.close()
        if ui:
            ui.close()


if __name__ == "__main__":
    main()
