"""What is going on by itself right now, and the one way to end it.

    kind        started by                   ends within                         late work
    scrolling   motion.py                    the step under way                  each operation has its own token
    pressing    tools/hold.py, repeat.py     20 ms (held), one press (repeated)  each run has its own stop event; its keys are let go by the run itself
    playing     demo/play.py, own process    the event under way                 the process lets go of its keys and is gone; a killed one is cleaned up by Replay._guard
    tasks       tasks.py                     2 s, then said as unsure            each task has its own mark, looked at before every step and every report

What each kind of stop means (the words are looked at in stop_said() and everything_said(); richer sentences are the model's):
    "stop"              what moves or presses on the Mac in front: scrolling, pressing, playing. Tasks go on.
    the stop key        the same, and the speech and the rest of the request (Conversation.stop)
    "stop everything"   the same, and every task
    one task, pause, finish this round: tasks.py (by name), motion.py and demo/session.py, which know what they can do.
Nothing here waits for a model, a lock held while working, or an app.
"""

import re
import sys
import time

JUST_NOW = 5.0       # seconds: the early "stop" already ended it by the time the whole sentence is made out
LISTEN_ON = 120.0    # pressing goes on for up to hours; without the name it is listened for this long
RECENT = 120.0
on_change = None     # main sets it: called with whether something moves by itself, so that the stop key is listened for
_last = ("", "", 0.0)   # what ended last, why, when
_told = False   # whether it was told to end

EVERYTHING_RE = re.compile(r"^\W*(?:(?:ok(?:ay)?|jarvis|please|now|just)[\s,]+)*(?:stop|cancel|end|halt|abort) (?:everything|all of (?:it|that|them|this))(?:[\s,.!]+(?:please|jarvis|now|right now|you'?re doing))*\W*$", re.I)


def _demo():
    """The session once something was shown or played; it isn't loaded just to ask."""
    module = sys.modules.get("jarvis.demo.session")
    return module and module.SESSION


def acting() -> list[str]:
    """What moves or presses by itself."""
    from jarvis import motion
    from jarvis.tools import repeat
    demo = _demo()
    return (["scrolling"] if motion.active() else []) + ([repeat.what()] if repeat.running() else []) + (["playing"] if demo and demo.state() in ("playing", "paused") else [])


def stop_acting(why: str) -> list[str]:
    """Ends all of it at once and says what it was. From any thread; waits for nothing."""
    from jarvis import motion
    from jarvis.tools import repeat
    was = acting()
    motion.cancel(why)
    repeat.halt(why)
    if demo := _demo():
        demo.stop(why)
    return was


def stop_everything(why: str) -> tuple[list[str], str]:
    """(what moved by itself, what there is to say about the tasks)."""
    from jarvis import tasks
    was = stop_acting(why)
    return was, " ".join(tasks.TASKS.cancel(t) for t in tasks.TASKS.live() if not t.done)


def everything_said(words: str) -> bool:
    return bool(EVERYTHING_RE.match(words))


def stop_said(words: str) -> bool:
    """Only a plain stop, for something that is going on, or was until a moment ago. "Don't stop", "why did you stop?", "stop when it's done" are none."""
    from jarvis import dictation, motion
    from jarvis.shortcuts import STOP_REPEAT_RE, STOP_RUNNING_RE
    from jarvis.tools import repeat
    if dictation.active.is_set():
        return False   # those are words for the page
    just = bool(just_ended())
    if motion.is_stop(words) or everything_said(words):
        return bool(just or acting() or (recent := motion.snapshot()) and recent["status"] == "stopped" and recent["seconds_ago"] <= JUST_NOW)
    said = words.strip().rstrip(".!?")
    return (repeat.running() or just) and bool(STOP_RUNNING_RE.match(said) or STOP_REPEAT_RE.match(said)) or \
        bool((motion.active() or repeat.running()) and re.fullmatch(r"\W*(?:jarvis\W+)?(?:cancel|abort)(?: (?:it|that|this))?\W*(?:jarvis\W*)?", words, re.I))


def stop_early(words: str) -> bool:
    """At the first pause in what is being said (Transcriber.on_early)."""
    return stop_said(words) and bool(stop_acting("You asked me to stop."))


def listening() -> bool:
    """Whether a "stop" without the name should still be heard."""
    from jarvis import motion
    from jarvis.tools import repeat
    return motion.active() or repeat.running() and time.monotonic() - repeat.since() <= LISTEN_ON


def changed():
    from jarvis import motion
    from jarvis.tools import repeat
    if on_change is not None:
        try:
            on_change(motion.active() or repeat.running())   # a replay has its own sign and stop key; counted here, nobody would say when it ends
        except Exception as e:  # the orb not hearing of it must not stop or keep anything going
            print(f"[running] on_change: {type(e).__name__}: {e}")


def ended(what: str, why: str, told: bool = True):
    """told: something stopped it. What came to its end by itself leaves the next "stop that" to mean something else."""
    global _last, _told
    _last, _told = (what, why, time.monotonic()), told
    changed()


def just_ended() -> str:
    return _last[0] if _told and time.monotonic() - _last[2] <= JUST_NOW else ""


def note() -> str:
    """For the model: what "stop that" and "why did you stop?" are about. Scrolling and playing tell their own (motion.note, demo)."""
    from jarvis.tools import repeat
    if repeat.running():
        return f"\nGoing on by itself now: {repeat.what()}. To end it: stop_repeating."
    what, why, at = _last
    return f"\nEnded {time.monotonic() - at:.0f} s ago: {what} ({why})." if what and time.monotonic() - at <= RECENT else ""
