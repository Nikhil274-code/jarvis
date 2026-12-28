"""Background tasks: "find flights to Prague and let me know when it's done".

A slow lookup asked for that way runs on its own thread while the conversation carries on. Its result is
spoken at the next natural pause: when a follow-up window goes quiet, or straight away if Jarvis is asleep
(jarvis/main.py). "How's that going?" and "cancel that" are answered from the list here (jarvis/agent.py).

Cancelling stops the work, not just its result: the hidden browser a lookup is waiting on (up to 150 s and a few
hundred MB) is killed, and the task's next page read raises Cancelled instead of starting another.

A task that works in a real window on another desktop (jarvis/tools/elsewhere.py) also has the place it is bound to, the steps done so far
and a way to stop it there. only() lets one thing at a time work in one window, document or terminal; tasks elsewhere carry on.
At most WORKERS run side by side, the rest wait their turn. A thread exists only while its task runs, so nothing is used in between.

Which task "cancel ..." means is worked out from what is really running (Tasks.command): every word that says something has to fit the
task. Several that fit, or only part of the words fitting: it asks. The wrong one is never stopped to be helpful.
"""

import itertools
from collections import deque
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

from jarvis import power
from jarvis.audio.power import awake

# Asking for it to run in the background, in the user's words.
BACKGROUND_RE = re.compile(r"\b(?:in the background|let me know (?:when|once|if)|tell me (?:when|once) (?:it'?s|you'?re) "
                           r"(?:done|ready|finished)|get back to me|meanwhile|while i\b(?! (?:was|were|had|slept)\b)|ping me when|"
                           r"and (?:then )?let me know)\b", re.I)
STATUS_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:so,? )?(?:how(?:'s| is) (?:that|it|the \w+(?: \w+)?) (?:going|coming along)|"
                       r"is (?:that|it|the \w+(?: \w+)?) (?:done|ready|finished)(?: yet)?|any (?:update|news)(?: on (?:that|it))?|"
                       r"what(?:'s| is) the status)\W*$", re.I)
# Only words that can't mean something else: "cancel the alarm" used to stop whatever was running in the background.
LAST_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:cancel|stop|forget|drop) (?:that|it|(?:the|that|this|your) (?:search|lookup|task|job))\W*$", re.I)


@dataclass
class Task:
    label: str                      # "flight search to Prague"
    started: float = field(default_factory=time.monotonic)
    result: object = None           # ToolResult when done
    error: str = ""
    done: bool = False
    cancelled: bool = False
    told: bool = False
    procs: list = field(default_factory=list)  # subprocesses running for it now, killed on cancel
    id: int = field(default_factory=itertools.count(1).__next__)
    state: str = "QUEUED"
    agreed: bool = False            # the user said yes to this very thing; jarvis/background_apps.py won't run a command without it
    acting: bool = False            # something was sent to an app and it isn't yet noted in steps what came of it
    objective: str = ""             # what the user asked, in their words
    target: object = None           # spaces.Target: the window it is bound to
    place: str = ""                 # "Desktop 2"
    steps: list = field(default_factory=list)   # what has been done, as said to the user
    on_cancel: object = None        # stops what runs outside Jarvis; True when it was stopped
    over: threading.Event = field(default_factory=threading.Event)

    def step(self, done: str, state: str = "RUNNING"):
        """Notes something finished; raises Cancelled when the user has stopped the task since."""
        if done:
            self.steps.append(done)
        self.acting = False
        self.state = state
        check_cancelled()


STATES = ("QUEUED", "RUNNING", "WAITING_FOR_APPLICATION", "VERIFYING", "COMPLETED", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED", "UNKNOWN_AFTER_DISPATCH")
WORKERS = 6           # side by side; more than that on one Mac only gets in each other's way
SETTLE = 2.0          # how long "cancel that" waits for a step already sent to an app, to say truly whether it happened


class Busy(RuntimeError):
    """Something else is working there."""


class Unsure(TimeoutError):
    """It was sent to the app and no answer came: it may have happened, or may still. Never sent again."""


_held: dict[str, str] = {}
_held_lock = threading.Lock()


@contextmanager
def only(key: str, label: str, wait: float = 0):
    """One thing at a time in this window, document or terminal. wait: seconds to wait for it to come free instead of refusing at once."""
    end, task = time.monotonic() + wait, current()
    state = task.state if task else ""
    while True:
        with _held_lock:
            if key not in _held:
                _held[key] = label
                break
            other = _held[key]
        if time.monotonic() >= end:
            raise Busy(f"I'm still busy there with {other}. Ask me again when that's done.")
        if task:
            task.state = "QUEUED"
        check_cancelled()
        time.sleep(0.05)
    if task:
        task.state = state
    try:
        yield
    finally:
        with _held_lock:
            _held.pop(key, None)


class Cancelled(BaseException):  # not Exception: a lookup's own "except Exception" fallback must not swallow it
    pass


_here = threading.local()  # .task: the Task this thread is running, if any


def current() -> Task | None:
    return getattr(_here, "task", None)


def check_cancelled():
    """Raises Cancelled in a background task the user has cancelled; does nothing elsewhere."""
    task = current()
    if task is not None and task.cancelled:
        raise Cancelled(task.label)


def track(proc) -> None:
    """Registers a subprocess with the running background task, so "cancel that" can kill it."""
    task = current()
    if task is None:
        return
    task.procs.append(proc)
    if task.cancelled:  # cancelled between the check and the start
        proc.kill()


def carry(fn):
    """fn, run in another thread (a worker pool) as part of this thread's background task, so cancel reaches it."""
    task = current()

    def run(*args, **kwargs):
        _here.task = task
        try:
            return fn(*args, **kwargs)
        finally:
            _here.task = None  # pool threads are reused by later, unrelated work
    return run


def untrack(proc) -> None:
    task = current()
    if task is not None and proc in task.procs:
        task.procs.remove(proc)


def _stem(word: str) -> str:
    return re.sub(r"(?:ing|es|s)$", "", word) if len(word) > 3 else word


def _words(text: str) -> set:
    return {_stem(w) for w in re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower().replace("\u2019", "'")) if len(w) > 1}


# Words that don't tell one task from another.
_FILLER = _words("the a an my your this that it its it's that's one ones of on in at for with about from to there them those these is are was running going doing "
                 "working what what's whatever you you're i i'm asked started did me please now jarvis sir thanks thank right just up off over and background desktop space "
                 "number task tasks job jobs work thing things everything all both each every last latest first other rest for")
_TASK = _words("task tasks job jobs work background everything doing working")
_LOOKS = _words("search searches searching lookup lookups look looking page pages tab tabs research google googling")
_RUNS = _words("command commands script process")
_RUN_LABELS = _words("command build test")
_ALL_RE = re.compile(r"\b(?:all|everything|both|each|every|tasks|jobs|searches|lookups|builds|commands|pages|tabs)\b", re.I)
# "Stop the music" is about the music, also while "page for music" is loading.
_NOT_TASKS = _words("alarm timer stopwatch music song playlist playback video audio radio podcast reminder event meeting appointment call recording dictation talking speaking "
                    "listening reading order subscription booking")
_EXCEPT_RE = re.compile(r"\b(?:except(?: for)?|but not|but (?:keep|leave)|and (?:keep|leave)|apart from|other than|keep|leave|not)\b", re.I)
_VERB_RE = re.compile(r"^\W*(?:(?:hey|ok|okay|please|so|and|just|now|jarvis|actually|(?:can|could|would|will) you)\b[\s,]*)*"
                      r"(?P<first>on (?:the )?(?:desktop|space) \w+|on (?:the |my )?\w+ (?:desktop|space))?[\s,]*(?:please )?(?P<verb>cancel|call off|stop|abort|kill|pause|leave|forget|drop)\b(?P<rest>.*)$", re.I | re.S)
_LET_RE = re.compile(r"^\W*(?:please )?(?:let|leave|keep) (?:the |that |my )?(?P<what>.+?) (?:finish|run|running|going|go on|be|alone|carry on|continue)\W*$", re.I)
_YES_RE = re.compile(r"^\W*(?:yes|yeah|yep|sure|ok|okay|do it|go ahead|please do|stop it|cancel it|that one)(?:[\s,]+(?:please|stop it|cancel it|that one|do it|jarvis))*\W*$", re.I)
_NO_RE = re.compile(r"^\W*(?:no|nope|neither|none|nothing|never ?mind|leave (?:it|them)|forget it|don'?t)\b", re.I)
_NAMES_ONE_RE = re.compile(r"^\W*(?:the|that|this|my|just|only|on|desktop|number|first|second|third|last|\w+\W*$)", re.I)


def _without_place(text: str) -> str:
    from jarvis import spaces
    for said in spaces.places_in(text):
        text = re.sub(rf"\b{re.escape(said)}\b", " ", text, flags=re.I)
    return text


class Tasks:
    def __init__(self):
        self._tasks: list[Task] = []
        # Bounded, in-memory receipts survive removal of a spoken task. Never keep a worker or target.
        self._outcomes = deque(maxlen=20)
        self._lock = threading.Lock()
        self._queue: list = []      # (task, run) that wait for a free worker
        self._busy: list = []       # tasks with a worker
        self.finished = power.Signal()  # set when there is something to tell; main.py waits on it
        self._asked = None          # (when, the tasks to choose from) after "which one?"

    def _record(self, task):
        # Caller holds _lock. Cancellation after dispatch cannot prove that the operation stopped.
        state = task.state
        result = task.result
        status = getattr(result, "status", "")
        if state not in ("UNKNOWN_AFTER_DISPATCH", "PARTIALLY_COMPLETED"):
            if task.cancelled or state == "CANCELLED":
                state = "UNKNOWN_AFTER_DISPATCH" if task.acting or task.on_cancel is not None else "CANCELLED"
            elif status == "partial":
                state = "PARTIALLY_COMPLETED"
            elif status in ("unknown", "unconfirmed", "unverified", "uncertain", "unknown_after_dispatch"):
                state = "UNKNOWN_AFTER_DISPATCH"
            elif status in ("failed", "declined", "blocked") or getattr(result, "failed", False):
                state = "PARTIALLY_COMPLETED" if task.steps else "FAILED"
            elif state == "COMPLETED":
                state = "VERIFIED" if status == "verified" else "RETURNED"
        self._outcomes.appendleft({"ended": time.monotonic(), "id": task.id, "state": state, "label": task.label[:140],
                                   "seconds": round(time.monotonic() - task.started),
                                   "flights": getattr(result, "flight_summary", []) if state in ("VERIFIED", "RETURNED") else []})

    def outcomes(self):
        with self._lock:
            return list(self._outcomes)

    def start(self, label: str, run, **about) -> Task:
        task = Task(label, **about)
        with self._lock:
            # A finished task holds its result and its window; once told or cancelled nothing needs them.
            self._tasks = [t for t in self._tasks if not ((t.told or t.cancelled) and t.over.is_set())]
            self._tasks.append(task)
            self._queue.append((task, run))
        self._next()
        return task

    def _next(self):
        """Gives waiting tasks the workers that are free."""
        with self._lock:
            while self._queue and len(self._busy) < WORKERS:
                task, run = self._queue.pop(0)
                self._busy.append(task)
                task.state = "RUNNING"
                threading.Thread(target=self._work, args=(task, run), name=f"task-{task.label}", daemon=True).start()

    @awake("a task")
    def _work(self, task: Task, run):
        _here.task = task
        result, error, stopped, state = None, "", False, "COMPLETED"
        try:
            check_cancelled()
            result = run()
        except Cancelled:
            stopped = True
        except BaseException as e:  # reported like any other result, when the user next hears from Jarvis
            error, state = str(e) or type(e).__name__, "FAILED"
            if isinstance(e, Unsure):
                state = "UNKNOWN_AFTER_DISPATCH"
            elif task.steps:
                state = "PARTIALLY_COMPLETED"
            if task.steps and not isinstance(e, LookupError) and type(e) is not RuntimeError:  # those say themselves what is left there
                error = f"{error.rstrip('.')}. Already done: {', '.join(task.steps)}."
        with self._lock:  # against cancel(): either it was over first, or it was cancelled; never both
            task.result, task.error = result, error
            if stopped:
                task.state = "CANCELLED"
            elif task.state not in ("UNKNOWN_AFTER_DISPATCH", "PARTIALLY_COMPLETED"):
                task.state = state
            task.done = not task.cancelled
            self._record(task)
            if task in self._busy:
                self._busy.remove(task)
        _here.task = None
        task.over.set()
        if task.done:
            self.finished.set()
        print(f"[tasks] {task.label}: {'stopped after cancel' if task.cancelled else 'failed' if error else 'done'} after {time.monotonic() - task.started:.0f} s")
        self._next()

    def running(self) -> list[Task]:
        return [t for t in self._tasks if not t.done and not t.cancelled]

    def has_ready(self) -> bool:
        return any(t.done and not t.cancelled and not t.told for t in self._tasks)

    def ready(self) -> list[Task]:
        """Finished tasks not yet told to the user, marked as told."""
        with self._lock:
            out = [t for t in self._tasks if t.done and not t.cancelled and not t.told]
            for t in out:
                t.told = True
            self._tasks = [t for t in self._tasks if not (t.told or t.cancelled)]
        return out

    def status(self, only: list | None = None) -> str | None:
        """The answer to "how's that going?", or None with nothing running or waiting."""
        live = self.live() if only is None else only
        if not live:
            return None

        def took(t):
            n, unit = max(1, round(time.monotonic() - t.started)), "second"
            if n >= 120:
                n, unit = round(n / 60), "minute"
            return f"{n} {unit}{'s' * (n != 1)}"

        def how(t):
            if t.done:
                return "didn't work" if t.error else "is done"
            return "is waiting for its turn" if t.state == "QUEUED" else f"is still running, {took(t)} in"
        text = ", and ".join(f"the {t.label} {how(t)}" for t in live) + "."
        return text[0].upper() + text[1:]

    def live(self, place: str = "") -> list[Task]:
        """place: as labelled now; a task whose desktop got another number since is found under the new one."""
        if place:
            self._places("")
        with self._lock:
            return [t for t in self._tasks if not t.cancelled and not t.told and (not place or t.place.lower() == place.lower())]

    def cancel_last(self) -> str | None:
        live = self.live()
        return self.cancel(live[-1]) if live else None

    def cancel(self, task: Task) -> str:
        """What is true afterwards: what was already finished is said, never called cancelled."""
        with self._lock:
            finished = task.done
            if finished:
                task.told = True
            task.cancelled = not finished
            waiting = next((q for q in self._queue if q[0] is task), None)
            if waiting:
                self._queue.remove(waiting)
                task.state = "CANCELLED"
                self._record(task)
                task.over.set()
            procs = list(task.procs)
        name = _name(task)
        if finished:
            return f"The {name} had already finished."
        if waiting:
            return f"Cancelled the {name}. It hadn't started."
        for proc in procs:  # the thread itself stops at its next check_cancelled()
            proc.kill()
        if procs:
            print(f"[tasks] {task.label}: killed {len(procs)} running page read(s)")
        if task.acting:  # a step is on its way to the app: wait for it, to say truly what it did
            task.over.wait(SETTLE)
        if task.over.is_set() and task.state == "COMPLETED" and task.place:
            return f"The {name} had already finished."
        stopped = True
        if task.on_cancel is not None:
            try:
                stopped = bool(task.on_cancel())
            except Exception as e:
                print(f"[tasks] {task.label}: couldn't stop it there: {type(e).__name__}")
                stopped = False
        done = f" Already done: {', '.join(task.steps)}." if task.steps else ""
        if not stopped:
            return f"I've stopped following the {name}, but I couldn't stop it there. It may still be running.{done}"
        if task.acting:
            done += " One step was already on its way, so that may still happen."
        return f"Cancelled the {name}.{done}"

    def _places(self, text: str) -> tuple[set, bool]:
        """(the places named, as tasks are labelled; whether one of them can't be told). First puts right the labels of tasks whose desktop got
        another number since: a task stays with its desktop, not with the number."""
        from jarvis import spaces
        bound = [t for t in self.live() if getattr(t.target, "space", None)]
        said = spaces.places_in(text)
        if not bound and not said:
            return set(), False
        try:
            here = spaces.read()
        except spaces.Unavailable:
            here = None
        for t in bound:
            if here and (space := here.space(t.target.space.id)):
                t.place = spaces.label(space, here)
        found, unclear = set(), False
        for words in said:
            space, number = None, spaces.number_in(words)
            try:
                space = here and (spaces.find_space(words, here) or (spaces._my_space(here) if spaces.is_here(words) else None))
            except (LookupError, spaces.Unavailable):
                pass  # no such desktop, or several it could be
            if space or number:
                found.add(spaces.label(space, here) if space else f"Desktop {number}")
            else:
                unclear = True
        return found, unclear

    def which(self, found: list[Task]) -> str:
        """Asks which of these is meant; the user's next words are taken as the answer (_answer)."""
        self._asked = (time.monotonic(), found)
        names = [f"the {_name(t)}" for t in found]
        return f"Do you mean {names[0]}?" if len(names) == 1 else f"Which one, {', '.join(names[:-1])} or {names[-1]}?"

    def _fits(self, said: str, among: list[Task]) -> tuple[list[Task], list[Task]]:
        """(the tasks every telling word fits, those only some fit). Both empty: it isn't about a task."""
        telling = _words(_without_place(said)) - _FILLER
        kinds, own = telling & (_LOOKS | _RUNS), telling - _LOOKS - _RUNS
        noun = bool(kinds or _words(said) & _TASK or _without_place(said) != said)
        if own & _NOT_TASKS and not kinds:
            return [], []

        def of_kind(t):
            words = _words(t.label)
            return not kinds or bool(kinds & words or kinds & _LOOKS and words & _LOOKS or kinds & _RUNS and words & _RUN_LABELS)

        def words(t): return _words(f"{t.label} {t.objective}")
        if fits := [t for t in among if own <= words(t) and (of_kind(t) or own)]:
            return fits, []
        named = [t for t in among if own & words(t)]
        if re.search(r"\band\b", said, re.I):  # "the build and the jackets search"; with anything else after the "and" it is another request
            return (named if named and own <= set().union(*map(words, named)) else []), []
        return [], (named or [t for t in among if kinds and of_kind(t)]) if noun else []

    def _answer(self, text: str) -> str | None:
        """What follows on "which one?"; None when it is about something else."""
        asked, self._asked = self._asked, None
        if not asked or time.monotonic() - asked[0] > 45:
            return None
        live = self.live()
        found = [t for t in asked[1] if t in live]
        if _NO_RE.match(text):
            return "Okay, it keeps running." if len(asked[1]) == 1 else "Okay, they keep running."
        if not found:
            return None
        if _YES_RE.match(text):
            return self.cancel(found[0]) if len(found) == 1 else self.which(found)
        if re.fullmatch(r"\W*(?:both|all|everything)(?: of them| of those)?(?: please)?\W*", text, re.I):
            return " ".join(self.cancel(t) for t in found)
        if len(text.split()) > 8 or not _NAMES_ONE_RE.match(text):
            return None  # "search for jackets on Desktop 3" is a request of its own
        places, unclear = self._places(text)
        if unclear:
            return self.which(found)
        if places:
            found = [t for t in found if t.place in places]
        elif m := re.fullmatch(r"\W*(?:the )?(first|second|third|last)(?: one)?\W*", text, re.I):
            found = found[{"first": slice(0, 1), "second": slice(1, 2), "third": slice(2, 3), "last": slice(-1, None)}[m[1].lower()]]
            return self.cancel(found[0]) if found else None
        fits, _ = self._fits(text, found)
        return self.cancel(fits[0]) if len(fits) == 1 else None

    def sorts_out(self, text: str) -> bool:
        """ "Cancel the build, leave the search.": two orders about what is running, no change of mind."""
        m = _VERB_RE.match(text)
        return bool(m and _EXCEPT_RE.search(m["rest"]) and not re.search(r"\b(?:wait|sorry|actually|i mean|no)\b", text, re.I)
                    and sum(bool(_words(text) & _words(t.label)) for t in self.live()))

    def command(self, text: str) -> str | None:
        """ "Stop what you're doing on Desktop 2", "what's happening with my build?", "cancel everything". None: not about a task."""
        text = text.strip()
        if answer := self._answer(text):
            return answer
        if m := _VERB_RE.match(text):
            return self._stop(m["verb"].lower().replace("call off", "cancel"), f"{m['rest']} {m['first'] or ''}".strip())
        if (m := _LET_RE.match(text)) and (found := [t for t in self.live() if not t.done and _words(m["what"]) & _words(t.label)]):
            return f"Okay, I'll leave the {found[0].label} running."  # "Let the build finish." had started another one (2026-12-23)
        if re.match(r"^\W*(?:what'?s|what is|what are|how'?s|how is|how are|is|are|has|have|did|any)\b.*\b(?:happening|going|coming along|doing|running|loading|building|finish(?:ed)?|done|update|news|progress|status)\b", text, re.I):
            live = self.live()
            if live and re.match(r"^\W*(?:is|are) (?:anything|something|any of (?:it|them|those))\b", text, re.I):
                return self.status(live)
            if live and (places := self._places(text)[0]):
                return self.status([t for t in live if t.place in places])
            own = _words(text) - _FILLER - _LOOKS
            if found := [t for t in live if own & _words(f"{t.label} {t.objective if len(live) > 1 else ''}")]:
                return self.status(found)
        return None

    def _no_search(self, verb: str, said: str) -> str | None:
        """ "Cancel the jackets search" while nobody is searching for jackets. Left to the model, it was repeated back as if it were done."""
        own = _words(_without_place(said)) - _FILLER - _LOOKS
        if verb not in ("cancel", "stop", "abort", "kill", "forget", "drop") or not _words(said) & _words("search searching lookup") or own & _NOT_TASKS or len(own) > 3 or re.search(r"\band\b", said, re.I):
            return None
        return f"I'm not searching for {'that' if own else 'anything'}."

    def _stop(self, verb: str, rest: str) -> str | None:
        live = self.live()
        said, *kept = _EXCEPT_RE.split(rest, maxsplit=1) if verb != "leave" else [rest]
        if not live and not re.search(r"\w", said):
            return None
        places, unclear = self._places(said)
        place = " or ".join(sorted(places))
        telling = _words(_without_place(said)) - _FILLER
        if not live:
            about = re.search(r"\b(?:task|doing|working|that|it|everything|build)\b", said, re.I)
            return f"I'm not doing anything on {place}." if place and about else self._no_search(verb, said)
        if not re.search(r"\w", said):
            return None  # "Stop." is about talking
        here = [t for t in live if not places or t.place in places]
        fits, partly = self._fits(said, here)
        if verb == "leave":
            return "Okay, it keeps running." if fits and re.search(r"\b(?:running|going|alone)\b", said, re.I) else None
        if verb in ("forget", "drop") and not (telling & (_LOOKS | _RUNS) or _words(said) & _TASK or re.fullmatch(r"\W*(?:that|it)\W*", said, re.I)):
            return None  # "forget what I said about jackets"
        if place and not fits:
            elsewhere, _ = self._fits(_without_place(said), live) if telling else ([], [])
            if elsewhere:
                return self.which(elsewhere)
            return (self.which(here) if partly else f"I'm not doing that on {place}.") if here and (partly or telling & (_LOOKS | _RUNS)) else \
                None if telling and not telling & (_LOOKS | _RUNS) else f"I'm not doing anything on {place}."
        if kept:
            spare_words = _without_place(kept[0])
            spare_place, unclear_too = self._places(kept[0])
            if unclear_too:
                return self.which(here)
            if (_words(spare_words) - _FILLER) or spare_place:
                spare, _ = self._fits(spare_words, [t for t in live if not spare_place or t.place in spare_place])
                if not spare:
                    return self.which(here)
                fits = [t for t in fits if t not in spare]
                if not fits:
                    return "There's nothing else running."
        if not fits:
            if partly:
                return self.which(partly)
            if telling and telling <= _LOOKS | _RUNS:  # "cancel the search" while only a build runs
                what = "searching for anything" if telling & _LOOKS else "running a command"
                return f"I'm not {what}. {self.status(live)}"
            return self._no_search(verb, said)
        if unclear and len(live) > 1:
            return self.which(fits)  # "on the other desktop" with two others
        if verb == "pause":
            return f"I can't pause the {fits[0].label}. I can stop it, or leave it running."
        if len(fits) > 1 and not _ALL_RE.search(said) and not (telling and re.search(r"\band\b", said, re.I)) and not (place and re.search(r"\b(?:doing|working)\b", said, re.I)):
            if not (order := re.search(r"\b(?:last|latest|first)\b", _without_place(said), re.I)):
                return self.which(fits)
            fits = fits[:1] if order[0].lower() == "first" else fits[-1:]
        return " ".join(self.cancel(t) for t in fits)


def _name(task: Task) -> str:
    """ "build on Desktop 2" """
    return task.label + (f" on {task.place}" if task.place and task.place.lower() not in task.label.lower() else "")


def spoken(task: Task) -> str:
    if task.place:  # its own sentence says what and where
        return task.error.rstrip(".") + "." if task.error else str(getattr(task.result, "text", None) or task.result)
    if task.error:
        return f"The {task.label} didn't work: {task.error.rstrip('.')}."
    text = getattr(task.result, "spoken", None) or getattr(task.result, "text", None) or str(task.result)
    return f"Your {task.label} is done. {text}"


TASKS = Tasks()
