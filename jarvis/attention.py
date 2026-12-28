"""Whether now is the moment to say something nobody asked for. Every announcement passes here, so a briefing can't walk into
an unanswered question. Plain code; each decision is written to data/attention.jsonl (the kind of notice and the reason, never its
words), so the rules can be judged on real days before anything new is allowed to speak."""

import json
import time
from dataclasses import dataclass
from datetime import datetime

from jarvis.config import ROOT

LOG = ROOT / "data" / "attention.jsonl"
SPEAK_NOW, DEFER, SHOW_NOTIFICATION, SAVE_FOR_LATER, NO_RESPONSE, EXECUTE_SILENTLY = (
    "SPEAK_NOW", "DEFER", "SHOW_NOTIFICATION", "SAVE_FOR_LATER", "NO_RESPONSE", "EXECUTE_SILENTLY")
URGENT = ("battery-5-", "timer", "reminder", "meeting")  # worth breaking in for: late is useless
KEEP_SECONDS = {"briefing": 6 * 3600, "screen": 1800, "battery": 1800}  # after this it is no longer news
GAP_SECONDS = 120  # between two things nobody asked for
CALL_APPS = ("zoom.us", "FaceTime", "Microsoft Teams", "Webex")


@dataclass
class Moment:
    question_open: bool = False   # the user's last question has no answer yet
    last_spoke_up: float = 0.0    # time.monotonic() of the last unasked announcement
    in_call: bool = False
    quiet_hours: bool = False
    away: bool = False            # nobody has touched the Mac for a while
    unsettled: str = ""           # why the conversation isn't over yet, though nobody is talking; "" when it is
    hour: int = -1                # the local hour, for what goes stale with the day; -1: not known


DISMISSED_SECONDS = 24 * 3600     # a kind of notice you cut off stays quiet this long
AWAY_SECONDS = 600
_dismissed: dict[str, float] = {}


def dismissed(key: str):
    """You stopped it while it was being said."""
    _dismissed[key.split("-")[0]] = time.monotonic()


_spoke_at = -1e9
_agent = None


def configure(agent):
    global _agent
    _agent = agent


def moment(quiet_hours: bool = False) -> Moment:
    o = getattr(_agent, "objective", None)
    return Moment(bool(o and o.active()), _spoke_at, _in_call(), quiet_hours, _away(), unsettled(), datetime.now().hour)


# A follow-up window that runs out says nothing about whether the user got what they wanted. At 23:36 on 20 Dec, 21 s after "And why did
# you stop?" got "Could you say just the final version?", the day's briefing was read out as "a free moment". Each of these ends: by
# itself after its cool-down, or sooner when something then works.
FAILED_COOL = 300        # after a failure, a correction or being cut off
ASKED_COOL = 300         # Jarvis asked something and heard no answer
BRIEFING_UNTIL = 18      # from this hour the day's briefing is stale: its weather and calendar are for a day mostly gone
_turn = {"at": -1e9, "asked": False, "cut_off": False}


def after_turn(reply: str, cut_off: bool = False):
    """Every reply, once spoken (jarvis/main.py): whether it left a question open, or was cut off."""
    _turn.update(at=time.monotonic(), asked=reply.rstrip().endswith("?"), cut_off=cut_off)


def unsettled(at: float | None = None) -> str:
    """Why an unasked announcement would cut into an unfinished conversation now, or ""."""
    at = time.monotonic() if at is None else at
    since = at - _turn["at"]
    if _turn["asked"] and since < ASKED_COOL:
        return "Jarvis asked something and has no answer yet"
    if _turn["cut_off"] and since < FAILED_COOL:
        return "the user cut Jarvis off"
    from jarvis import dictation, objective
    if dictation.active.is_set():
        return "dictation is on"
    try:
        from jarvis import motion
        if motion.active():
            return "something is still moving"
    except ImportError:  # until B's jarvis/motion.py is merged
        pass
    from jarvis.demo import session
    if session.is_open():
        return "something is being shown or played"
    done = [d for d in objective.RECORD if at - d.at < FAILED_COOL]
    last_good = max((i for i, d in enumerate(done) if d.status == "verified" and not d.disowned), default=-1)
    after = done[last_good + 1:]
    if any(d.disowned for d in after):
        return "the user just corrected Jarvis"
    if any(d.status in ("failed", "partial", "unknown") for d in after):
        return "the last request didn't fully work"
    return ""


def _away() -> bool:
    try:
        import Quartz
        return Quartz.CGEventSourceSecondsSinceLastEventType(Quartz.kCGEventSourceStateCombinedSessionState, 0xFFFFFFFF) > AWAY_SECONDS
    except Exception:
        return False


def _listening() -> set[str] | None:
    """The apps other than Jarvis that take sound from a microphone right now, as macOS counts them; None when it can't say."""
    import ctypes
    import os

    class Address(ctypes.Structure):
        _fields_ = [("selector", ctypes.c_uint32), ("scope", ctypes.c_uint32), ("element", ctypes.c_uint32)]
    code = lambda t: int.from_bytes(t.encode(), "big")
    audio = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

    def value(obj: int, what: str, kind):
        at, size, out = Address(code(what), code("glob"), 0), ctypes.c_uint32(ctypes.sizeof(kind)), kind()
        return out.value if audio.AudioObjectGetPropertyData(ctypes.c_uint32(obj), ctypes.byref(at), 0, None, ctypes.byref(size), ctypes.byref(out)) == 0 else None
    at, size = Address(code("prs#"), code("glob"), 0), ctypes.c_uint32(0)
    if audio.AudioObjectGetPropertyDataSize(ctypes.c_uint32(1), ctypes.byref(at), 0, None, ctypes.byref(size)) != 0:
        return None
    ids = (ctypes.c_uint32 * (size.value // 4))()
    if audio.AudioObjectGetPropertyData(ctypes.c_uint32(1), ctypes.byref(at), 0, None, ctypes.byref(size), ctypes.byref(ids)) != 0:
        return None
    from AppKit import NSRunningApplication
    family = {os.getpid(), os.getppid()}
    found = set()
    for obj in ids:
        if not value(obj, "piri", ctypes.c_uint32) or (pid := value(obj, "ppid", ctypes.c_int32)) in family or pid is None:
            continue
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        name = str(app.localizedName()) if app else str(pid)
        if "jarvis" not in name.lower():
            found.add(name)
    return found


def _in_call() -> bool:
    """Another app is using the microphone. An app that is merely open is no call. When macOS can't say, only a call app in front counts."""
    try:
        if (apps := _listening()) is not None:
            return bool(apps)
    except Exception as e:
        print(f"[attention] can't tell who uses the microphone: {type(e).__name__}")
    try:
        from jarvis.tools.apps import _front_app_name
        return _front_app_name() in CALL_APPS
    except Exception:
        return False


def decide(key: str, age: float, now: Moment, at: float | None = None) -> tuple[str, str]:
    """(what to do, why). key starts with the kind of notice; age: seconds since it was posted."""
    at = time.monotonic() if at is None else at
    kind = key.split("-")[0]
    if age > KEEP_SECONDS.get(kind, 24 * 3600):
        return NO_RESPONSE, "out of date"
    if key.startswith(URGENT):
        return (SHOW_NOTIFICATION, "urgent, in a call") if now.in_call else (SPEAK_NOW, "urgent")
    if kind in _dismissed and at - _dismissed[kind] < DISMISSED_SECONDS:
        return NO_RESPONSE, "you cut this kind off lately"
    if now.quiet_hours:
        return DEFER, "quiet hours"
    if now.away:
        return DEFER, "nobody is at the Mac"
    if now.in_call:
        return DEFER, "in a call"
    if now.question_open:
        return DEFER, "a question is still open"
    if now.unsettled:
        return DEFER, now.unsettled
    if kind == "briefing" and now.hour >= BRIEFING_UNTIL:
        return NO_RESPONSE, "too late in the day for the day's briefing"
    if at - now.last_spoke_up < GAP_SECONDS:
        return DEFER, "spoke up a moment ago"
    return SPEAK_NOW, "a free moment"


def spoke():
    global _spoke_at
    _spoke_at = time.monotonic()


_last_logged: dict[str, tuple[str, str]] = {}


def log(key: str, decision: tuple[str, str]):
    kind = key.split("-")[0]
    if _last_logged.get(kind) == decision:  # the loop asks every few seconds; only a change is news
        return
    _last_logged[kind] = decision
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), "kind": kind, "did": decision[0], "why": decision[1]}) + "\n")
