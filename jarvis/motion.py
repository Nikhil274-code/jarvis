"""Movement that goes on by itself: "keep scrolling", "twice more", "faster", "stop".

The model says what was meant with a few plain arguments (jarvis/tools/ui_control.py, scroll); check() holds the numbers and words to what
the user really said; then one worker runs the steps with no model call in between. The target is bound once and looked at before every
step. It ends at an edge, when the target is gone or changed, when the user scrolls or types there, when nothing moved twice, when
cancelled, or at an upper limit, and the reason is kept, so "why did you stop?" is answered from the record.

Only what can be undone may repeat: REPEATABLE is a closed list. Sending, deleting, buying and approving can't get in.
"""

import itertools
import re
import threading
import time
from dataclasses import dataclass, field

REPEATABLE = frozenset({"scroll"})
INTERVAL = 0.45        # seconds between steps when it keeps going at normal speed
COUNTED = 0.22         # between the steps of "three times": quick, but each one seen
SPEED = (0.35, 3.0)    # how far faster and slower may go
LIMIT_STEPS = 400      # the upper limit, whatever was asked
LIMIT_SECONDS = 600
PAUSE_SECONDS = 120    # a pause that long ends it
RECENT = 120           # a movement this recent is what "more" and "faster" are about
STALLS = 2             # this many steps in a row without movement end it
BLIND_MOST = 10        # a target whose movement can't be read: counted scrolls only, this many at most

_ids = itertools.count(1)
_lock = threading.RLock()
_step_lock = threading.Lock()   # one step at a time, whoever starts it
_op = None                       # the current or last operation
on_change = None                 # main sets it: called with True when a movement starts going on by itself, False when it ends


def _tell(moving: bool):
    if on_change is not None:
        try:
            on_change(moving)
        except Exception as e:  # the orb not hearing of it must not stop or keep a scroll going
            print(f"[motion] on_change: {type(e).__name__}: {e}")


class Stop(Exception):
    """The target can't be worked on any more; the message is what the user hears."""


@dataclass
class Operation:
    kind: str
    target: object                      # bound once: see ui_control.ScrollTarget for what it has to offer
    direction: str
    amount: str = "normal"              # little | normal | page
    speed: float = 1.0
    remaining: int | None = 1           # steps still to do; None: until something else ends it
    until: str = ""                     # "" | stopped | bottom | top | words to reach
    deadline: float = 0.0
    id: int = field(default_factory=lambda: next(_ids))
    status: str = "running"             # running | paused | done | stopped | failed
    steps: int = 0
    stalls: int = 0
    position: float | None = None       # where we left it, to tell the user's movement from ours
    reason: str = ""
    told: bool = True                   # False: a failure the user hasn't heard yet
    started: float = field(default_factory=time.monotonic)
    ended: float = 0.0
    paused_at: float = 0.0
    started_worker: bool = False
    seen: object = None                 # until a place: () -> True once it is in view
    stopped_at: float = 0.0             # when cancel() was called, for measuring
    last_move: float = 0.0              # when the last step moved anything
    token: threading.Event = field(default_factory=threading.Event)   # set: no step may start any more
    wake: threading.Event = field(default_factory=threading.Event)    # set: something changed, look again now

    @property
    def live(self) -> bool:
        return self.status in ("running", "paused")

    def end(self, status: str, reason: str, quiet: bool = True):
        with _lock:  # a stop and the worker's own end can come together: the first one is the reason kept
            if not self.live:
                return
            self.status, self.reason, self.ended = status, reason, time.monotonic()
            self.told = quiet
            self.token.set()
            self.wake.set()
            moved = self.started_worker
        if moved:
            _tell(False)


# ---- what the rest of Jarvis asks --------------------------------------------------------------------------------
def active() -> bool:
    with _lock:
        return bool(_op and _op.live)


def cancel(reason: str = "You asked me to stop.") -> bool:
    """Stops at once: no step starts after this returns. Safe from any thread, also while a step waits on a slow app."""
    with _lock:
        if not (_op and _op.live):
            return False
        _op.stopped_at = time.monotonic()
        _op.end("stopped", reason)
        return True


def last() -> Operation | None:
    """The current or a recent operation, for the scroll tool to carry its target and speed over; None when there is none."""
    with _lock:
        return _op if snapshot() else None


def clear():
    global _op
    with _lock:
        cancel("The conversation ended.")
        _op = None


def snapshot() -> dict:
    """The current or a recent movement; {} when there is none."""
    with _lock:
        op = _op
        if op is None or not op.live and time.monotonic() - op.ended > RECENT:
            return {}
        return {"id": op.id, "kind": op.kind, "target": getattr(op.target, "label", ""), "direction": op.direction, "amount": op.amount,
                "speed": round(op.speed, 2), "remaining": op.remaining, "until": op.until, "status": op.status, "steps": op.steps,
                "reason": op.reason, "seconds_ago": 0 if op.live else round(time.monotonic() - op.ended), "checked": _checked(op)}


def _checked(op: Operation) -> bool:
    return getattr(op.target, "checked", True)


def describe() -> str:
    """One honest sentence about the current or last movement, from the record only."""
    with _lock:
        op = _op
        if op is None:
            return "I haven't scrolled anything lately."
        op.told = True
        moved = "I didn't get it to move" if not op.steps else f"I scrolled {op.direction} {_times(op.steps)}"
        if not _checked(op):  # sent to the window, never seen to move: said as such
            label = getattr(op.target, "label", "that window")
            sent = f"I sent a scroll {op.direction} to {label} {_times(op.steps)}; I can't see whether its page moved"
            return f"{sent}." if op.status in ("done", "running") or not op.reason else f"{sent}, then stopped: {op.reason[0].lower()}{op.reason[1:]}"
        if op.status == "running":
            return f"I'm scrolling {op.direction} in {getattr(op.target, 'label', 'that window')}, {_times(op.steps)} so far."
        if op.status == "paused":
            return f"It's paused after {_times(op.steps)}. Say continue and I'll go on."
        if op.status == "done":
            return op.reason or f"{moved}, as you asked."
        return f"{moved}, then stopped: {op.reason[0].lower()}{op.reason[1:]}" if op.steps and op.reason else op.reason or f"{moved}."


def take_failure() -> str | None:
    """Something that went wrong after the user stopped listening, once."""
    with _lock:
        if _op and not _op.told:
            _op.told = True
            return _op.reason
        return None


def note() -> str:
    """For the model: the movement "more", "faster" and "the other way" are about."""
    s = snapshot()
    if not s:
        return ""
    state = "still going" if s["status"] == "running" else s["status"] if s["status"] == "paused" else \
        f"ended {s['seconds_ago']} s ago" + (f" ({s['reason']})" if s["reason"] else "")
    return f"\nLast movement: scroll {s['direction']} in {s['target']}, {_times(s['steps'])}{'' if s['checked'] else ' (sent, not seen to move)'}, {state}. A bare follow-up (more, faster, the other way, stop) is about it: call scroll."


def _times(n: int) -> str:
    return {0: "not at all", 1: "once", 2: "twice"}.get(n, f"{n} times")


# ---- running it --------------------------------------------------------------------------------------------------
def start(kind: str, target, direction: str, *, times: int = 0, seconds: float = 0, until: str = "", amount: str = "normal", speed: float = 1.0) -> Operation:
    """Begins a movement: the first step is done here, so a failure is known at once; the rest is done by one worker."""
    global _op
    if kind not in REPEATABLE:
        raise ValueError(f"{kind} isn't something I repeat by myself.")
    if direction not in ("up", "down") or amount not in ("little", "steady", "normal", "page"):
        raise ValueError("Scroll up or down, by a little, normally or by pages.")
    if not getattr(target, "checked", True) and (until or seconds or times > BLIND_MOST):
        raise Stop(f"I can't see {getattr(target, 'app', 'that')}'s page move, so I can't keep scrolling it by myself; "
                   f"I can scroll it a set number of times, up to {BLIND_MOST}.")
    endless = bool(until or seconds)
    op = Operation(kind, target, direction, amount, max(SPEED[0], min(SPEED[1], speed)), None if endless else max(1, min(times or 1, LIMIT_STEPS)), until,
                   time.monotonic() + min(seconds, LIMIT_SECONDS) if seconds else 0.0)
    if until and until not in ("stopped", "bottom", "top"):
        op.seen = target.finder(until)  # raises Stop when it isn't on the page at all
    with _lock:
        if _op and _op.live:
            _op.end("stopped", "You asked for another movement.")
        _op = op
    _step(op)
    with _lock:
        if op.live:
            op.started_worker = True
            threading.Thread(target=_worker, args=(op,), name=f"motion-{op.id}", daemon=True).start()
    if op.started_worker:
        _tell(True)
        if not op.live:  # ended in the moment between: the orb must not be left thinking it moves
            _tell(False)
    return op


def change(what: str) -> Operation | None:
    """faster, slower, reverse, pause, resume, stop: applied to the running movement. None when there is none to change."""
    with _lock:
        op = _op
        if not (op and op.live):
            return None
        if what == "stop":
            cancel()
        elif what in ("faster", "slower"):
            op.speed = max(SPEED[0], min(SPEED[1], op.speed * (1.6 if what == "faster" else 1 / 1.6)))
        elif what == "reverse":
            op.direction = "up" if op.direction == "down" else "down"
            op.stalls = 0
        elif what == "pause" and op.status == "running":
            op.status, op.paused_at = "paused", time.monotonic()
        elif what == "resume" and op.status == "paused":
            op.deadline += time.monotonic() - op.paused_at if op.deadline else 0
            op.status = "running"
        op.wake.set()
        return op


def _interval(op: Operation) -> float:
    return (COUNTED if op.remaining is not None else INTERVAL) / op.speed


def _worker(op: Operation):
    while op.live:
        if op.status == "paused":
            if not op.wake.wait(max(0.0, op.paused_at + PAUSE_SECONDS - time.monotonic())):
                op.end("stopped", "It was paused for two minutes, so I let it go.")
            op.wake.clear()
            continue
        wait = _interval(op)
        if op.deadline:
            wait = min(wait, max(0.0, op.deadline - time.monotonic()))
        if op.wake.wait(wait):  # changed or stopped: look again before anything moves
            op.wake.clear()
            continue
        _step(op)


def _step(op: Operation):
    """One step: look, move, look again. Everything that ends a movement is decided here, from what was seen."""
    with _step_lock:
        if op.status != "running":
            return
        if op.deadline and time.monotonic() >= op.deadline:
            return op.end("done", f"I scrolled {op.direction} for the time you asked.", quiet=True)
        if op.steps >= LIMIT_STEPS or time.monotonic() - op.started > LIMIT_SECONDS:
            return op.end("stopped", "I stopped after ten minutes; that's as long as I keep going by myself.", quiet=False)
        try:
            target = op.target
            target.check(op.started if op.position is None else op.last_move or op.started)
            here = target.position()
            if op.position is not None and here is not None and abs(here - op.position) > target.tolerance:
                return op.end("stopped", "You moved it yourself, so I stopped.")
            if op.seen and op.seen():
                return op.end("done", f"The {op.until} is in view.")
            if here is not None and target.at_edge(op.direction, here):
                return _edge(op)
            if op.token.is_set():
                return
            target.move(op.direction, op.amount, lambda: not op.token.is_set() and op.status == "running")
            after = target.position()
        except Stop as e:
            return op.end("failed" if not op.steps else "stopped", str(e), quiet=False)
        except Exception as e:  # an app that broke off mid-step: said as such, never as done
            print(f"[motion] step failed: {type(e).__name__}: {e}")
            return op.end("failed" if not op.steps else "stopped", f"{getattr(op.target, 'app', 'The app')} stopped answering, so I stopped.", quiet=False)
        with _lock:
            op.position = after
            if after is None or here is None or abs(after - here) > target.tolerance:
                op.steps, op.stalls, op.last_move = op.steps + 1, 0, time.monotonic()
                if op.remaining is not None:
                    op.remaining -= 1
            else:
                op.stalls += 1
            if op.seen and op.seen():
                return op.end("done", f"The {op.until} is in view.")
            if op.remaining == 0:
                return op.end("done", f"I scrolled {op.direction} {_times(op.steps)}." if _checked(op) else
                              f"I sent a scroll {op.direction} {_times(op.steps)}; I can't see whether it moved.")
            if op.stalls >= STALLS:
                return op.end("stopped" if op.steps else "failed", "It stopped moving, so I stopped.", quiet=False)
            if after is not None and target.at_edge(op.direction, after) and op.remaining is None:
                return _edge(op)


def _edge(op: Operation):
    edge = "bottom" if op.direction == "down" else "top"
    if op.until and op.until not in ("stopped", edge):
        return op.end("stopped", f"I reached the {edge} without seeing the {op.until}.", quiet=False)
    if not op.steps:
        return op.end("done", f"That's already the {edge}.", quiet=False)
    # Seen on screen when it was asked to go on; said when a count was cut short ("three more" and only one fitted).
    return op.end("done", f"That's the {edge}.", quiet=not op.remaining)


# ---- holding the model to the user's words -----------------------------------------------------------------------
_NUM = {"one": 1, "a": 1, "an": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
        "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "once": 1, "twice": 2, "thrice": 3, "couple": 2}
_SAID_NUM = r"(\d+|" + "|".join(_NUM) + r")"
KEEP_RE = re.compile(r"\b(?:keep|continu|go on|carry on|non-?stop|don'?t stop|until i|till i|when i (?:say|tell)|tell you when|until (?:you're )?told)", re.I)
EDGE_RE = {"bottom": re.compile(r"\b(?:bottom|end)\b", re.I), "top": re.compile(r"\b(?:top|beginning|start of)\b", re.I)}
CHANGE_RE = {"faster": re.compile(r"\b(?:fast|quick|speed (?:it )?up|hurry)", re.I), "slower": re.compile(r"\b(?:slow|gentl)", re.I),
             "reverse": re.compile(r"\b(?:other way|reverse|back(?:wards?)?|opposite)\b", re.I), "pause": re.compile(r"\b(?:pause|hold on|hang on|wait)\b", re.I),
             "resume": re.compile(r"\b(?:resume|continue|carry on|go on|keep going|start again)\b", re.I), "stop": re.compile(r"\b(?:stop|enough|halt)\b", re.I)}


def counts(text: str) -> dict:
    """The numbers the user said, by what they count: {"times": [...], "seconds": [...], "pages": [...]}."""
    found = {"times": [], "seconds": [], "pages": []}
    text = text.lower()
    for m in re.finditer(rf"\b{_SAID_NUM}(?:\s+more)?\s*(times?|steps?|pages?|screens?(?:ful)?s?|seconds?|secs?|minutes?|mins?)?\b", text):
        word, unit = m[1], m[2] or ""
        n = int(word) if word.isdigit() else _NUM[word]
        if word in ("once", "twice", "thrice"):
            found["times"].append(n)
        elif word == "couple" and re.search(r"\bcouple (?:of )?(?:more )?(?:times|pages)", text):
            found["pages" if "page" in text else "times"].append(2)
        elif unit.startswith(("time", "step")):
            found["times"].append(n)
        elif unit.startswith(("page", "screen")):
            found["pages"].append(n)
        elif unit.startswith(("sec", "min")):
            found["seconds"].append(n * (60 if unit.startswith("min") else 1))
        elif word.isdigit() and not re.search(rf"\b(?:page|section|chapter|number|to|at|of)\s+{word}\b", text) \
                or word not in ("a", "an", "one") and re.search(rf"\b{word}\s+more\b", text):
            found["times"].append(n)  # "two more", "3 more"
    return found


QUESTION_RE = re.compile(r"^\W*(?:why|what|how come|when|where|would|will it|is it|did you|have you)\b", re.I)
NOT_NOW_RE = re.compile(r"\bstop\w*\s+(?:when|once|at|after|before|if|un?til|as soon)\b|\b(?:don'?t|do not|never|not) stop|\bto stop\b", re.I)


TILL_TOLD_RE = re.compile(r"\b(?:until|till|til) (?:i|you're told)\b|\bwhen i (?:say|tell)|\btell you when\b|\bi'?ll (?:say|tell you)\b", re.I)
NOT_DIRECTION_RE = re.compile(r"\b(?:speed|hurry|slow|hang|hold|calm|wind|shut|give|turn it|wait) (?:it |things )?(?:up|down|on)\b", re.I)
_ANY_NUMBER = re.compile(rf"\b{_SAID_NUM}\b", re.I)


def _change_said(said: str, recent: dict | None) -> str:
    """The one change to the movement at hand that the words themselves ask for, or ""."""
    if not recent or NOT_NOW_RE.search(said) or re.search(r"\bdon'?t\b|\bnot\b", said):
        return ""
    going = ("faster", "slower", "pause") if recent.get("status") in ("running", "paused") else ()
    found = [c for c in going if CHANGE_RE[c].search(said)] + (["reverse"] if re.search(r"\b(?:other way|reverse|opposite)\b", said) else [])
    return found[0] if len(found) == 1 else ""


def check(user_text: str, args: dict, recent: dict | None = None) -> tuple[dict, str]:
    """(the arguments as the user's words allow them, "") or ({}, the reason it can't be done).

    The model reads what was meant; this holds it to what was said. A count or a time stands only when the user said that number; one the
    model made up is dropped (one step is the small, safe reading). A change (faster, stop...) stands only when the words ask for it, and
    one that doesn't is refused, never turned into "the same again". A direction the user didn't say comes from the movement just made."""
    recent = snapshot() if recent is None else recent
    said = user_text.lower().replace("\u2019", "'")
    out = {k: v for k, v in args.items() if v not in ("", 0, None)}
    if QUESTION_RE.match(said) and not re.search(r"\bscroll", said):
        return {}, "That was a question, not a request to scroll: answer it (motion.describe() has what happened)."
    numbers = counts(said)
    steps = numbers["times"] + numbers["pages"]
    stray = [m[1] for m in _ANY_NUMBER.finditer(said) if m[1] not in ("a", "an", "one", "once")]
    for key, allowed in (("times", steps), ("seconds", numbers["seconds"])):
        if (n := out.get(key)) is not None and n not in allowed:
            if len(allowed) == 1:
                out[key] = allowed[0]
            elif stray and not steps and not numbers["seconds"]:
                return {}, "The number the user said isn't a count of scrolls; ask how far to go."
            else:
                out.pop(key)
    if numbers["pages"]:
        out.setdefault("times", numbers["pages"][0])
        out["amount"] = "page"
    elif len(set(steps)) == 1 and not out.get("times"):
        out["times"] = steps[0]  # said, and lost on the way: "Twice more." came as {"direction": "down, times:2"} and scrolled once (2026-12-22)
    if not out.get("change") and (said_change := _change_said(said, recent)):
        out["change"] = said_change  # "Slower." and "Other way." came with an empty change, and were reported as done
    if TILL_TOLD_RE.search(said):  # "until I tell you to stop" outweighs the count they were complaining about
        out.pop("times", None), out.pop("seconds", None)
        out["until"] = "stopped"
    if until := str(out.get("until", "")).strip().lower():
        if until == "stopped" and not KEEP_RE.search(said):
            out.pop("until")
        elif until in EDGE_RE and not EDGE_RE[until].search(said):
            out.pop("until")
        elif until not in ("stopped", "bottom", "top"):
            words = [w for w in re.findall(r"[a-z0-9]{3,}", until) if w not in ("the", "section", "part")]
            if not words or not all(re.search(rf"\b{re.escape(w)}", said) for w in words):
                return {}, "I'm not sure where to stop. What should I scroll to?"
            out["until"] = until
    elif KEEP_RE.search(said) and not out.get("times") and not out.get("seconds"):
        out["until"] = "stopped"
    elif not out.get("times") and (edge := next((e for e, r in EDGE_RE.items() if re.search(rf"\b(?:to|till|until)\s+(?:the\s+)?(?:very\s+)?{r.pattern[2:]}", said)), None)):
        out["until"] = edge
    if change := out.get("change"):
        other = "up" if recent and recent.get("direction") == "down" else "down"
        if change not in CHANGE_RE or not CHANGE_RE[change].search(said) and not (change == "reverse" and recent and re.search(rf"\b{other}\b", said)) \
                or change == "stop" and NOT_NOW_RE.search(said):
            return {}, "The user's words don't ask to change the scrolling."
    plain = NOT_DIRECTION_RE.sub(" ", said)
    named = re.findall(r"\b(up|down)\b", plain)
    if out.get("until") in ("bottom", "top"):
        out["direction"] = "down" if out["until"] == "bottom" else "up"
    elif len(set(named)) == 1:
        out["direction"] = named[0]
    elif out.get("direction") not in ("up", "down") or recent and not named:
        out.pop("direction", None)  # the movement just made decides (the scroll tool), not a guess
    if (amount := out.get("amount")) and amount not in ("little", "normal", "page") or amount == "little" and not re.search(r"\b(?:little|bit|tad|slightly|touch)\b", said):
        out.pop("amount")
    elif re.search(r"\b(?:a little|a bit|a tad|slightly|a touch)\b", said) and "amount" not in out and out.get("change") not in ("faster", "slower"):
        out["amount"] = "little"
    return out, ""


# A whole utterance that only stops the movement, for the "stop" said without the wake word while one runs. Nothing more: "tell him to
# stop", "don't stop" and "stop when you reach the end" are none of these.
STOP_WORDS = re.compile(r"^\W*(?:(?:ok(?:ay)?|jarvis|please|now)[\s,]+)*(?:stop|halt|enough|that'?s enough|stop it|stop there|stop now|stop scrolling|stop that)(?:[\s,]+(?:please|jarvis|now|thanks?))*\W*$", re.I)


def is_stop(text: str) -> bool:
    return bool(STOP_WORDS.match(text.strip()))
