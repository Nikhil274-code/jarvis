"""What was started and what came of it, on disk before it happens, so nothing that leaves the Mac or lasts happens twice by accident.

Plain code. An action is reserved (NOT_DISPATCHED) in one transaction, so two identical requests can't both get through. The tool calls
dispatching() right before the step that can't be taken back. An error before that means nothing happened; any error after it means
nobody knows, and that is settled by looking (the calendar can be read) or by asking, never by trying again. Being asked for the same
thing once more is not proof that the first one failed. Message words are not kept, only a fingerprint; the user alone can read the file.

    NOT_DISPATCHED -> DISPATCHING -> ACCEPTED (the app took it) -> VERIFIED (seen)
         |                 |-> UNKNOWN_AFTER_DISPATCH -> RECONCILING -> VERIFIED, or FAILED_BEFORE_DISPATCH (looked: it isn't there)
         |-> FAILED_BEFORE_DISPATCH, CANCELLED
"""

import contextvars
import hashlib
import json
import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, time as clock, timedelta

from jarvis.config import ROOT

DB = ROOT / "data" / "journal.sqlite3"
KEEP_DAYS = 14           # finished ones; an unknown outcome is kept until it is settled
RUNNING_SECONDS = 600    # a reservation older than this has no one behind it any more
# Actions that leave something behind a second run would double.
ONCE = frozenset({"add_event", "add_day_plan", "add_screen_event", "add_deadline", "set_reminder", "message_chat", "send_chat_message", "send_to_phone",
                  "send_message", "send_email", "add_contact"})
# These call dispatching() themselves. For the others everything after the start counts as possibly done.
MARKED = frozenset({"add_event", "set_reminder", "message_chat", "send_chat_message", "send_to_phone", "send_message", "send_email"})
OPEN = ("NOT_DISPATCHED", "DISPATCHING", "RECONCILING", "UNKNOWN_AFTER_DISPATCH")
FINAL = ("VERIFIED", "ACCEPTED", "FAILED_BEFORE_DISPATCH", "CANCELLED")


class NotDone(RuntimeError):
    """The app itself said no, or the words are still in the box: certainly not done."""


class Cancelled(RuntimeError):
    pass


_running: set[str] = set()
_current: contextvars.ContextVar = contextvars.ContextVar("operation", default=None)


@contextmanager
def _db():
    DB.parent.mkdir(parents=True, exist_ok=True)
    new = not DB.exists()
    db = sqlite3.connect(DB, timeout=5, isolation_level=None)
    try:
        if new:
            os.chmod(DB, 0o600)
        db.execute("PRAGMA synchronous=FULL")  # on disk before the action runs, or the note is worth nothing
        db.execute("BEGIN IMMEDIATE")           # looking and reserving are one step: no second request in between
        db.execute("CREATE TABLE IF NOT EXISTS operations (id TEXT PRIMARY KEY, key TEXT, tool TEXT, what TEXT, state TEXT, at TEXT, pid INTEGER, started REAL, let_go INTEGER DEFAULT 0)")
        db.execute("CREATE TABLE IF NOT EXISTS work (id TEXT PRIMARY KEY, steps TEXT, done INTEGER DEFAULT 0, state TEXT, at TEXT)")
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
    finally:
        db.close()


def _event(args: dict) -> dict:
    from jarvis.tools.events import _parse_day
    return {"title": args["title"].strip(), "day": _parse_day(args["day"]).isoformat(), "time": clock.fromisoformat(args["time"]).strftime("%H:%M")}


def fingerprint(tool: str, args: dict) -> tuple[str, dict]:
    """(the same for the same deed however it was worded, what may be kept to look for it later)"""
    if tool == "add_event":
        what = _event(args)  # "tomorrow" is another day tomorrow
        text = json.dumps({**what, "title": what["title"].lower()}, sort_keys=True)
    else:
        if tool == "send_chat_message":  # it has no arguments: what it sends is the draft in the open chat
            from jarvis.tools import whatsapp
            args = {"name": whatsapp._chat.get("name"), "message": whatsapp._chat.get("draft"), "file": whatsapp._chat.get("file")}
        who = str(args.get("name") or args.get("recipient") or args.get("to") or "")
        what = {"who": who}
        # The two ways to send a WhatsApp message are one deed.
        tool = "message_chat" if tool == "send_chat_message" else tool
        text = json.dumps({"who": who, **{k: " ".join(str(v).split()).strip(" .") for k, v in args.items() if v and not k.startswith("_") and k not in ("name", "recipient", "to", "send")}},
                          sort_keys=True).lower()
    return hashlib.sha256(f"{tool}:{text}".encode()).hexdigest(), what


def happened(tool: str, what: dict) -> bool | None:
    """Looks whether it was done. None: can't be seen from here."""
    from jarvis import apple_data
    if tool != "add_event" or not apple_data.in_app():
        return None
    try:
        at = clock.fromisoformat(what["time"])
        return any((h, m) == (at.hour, at.minute) and title.strip().lower() == what["title"].lower()
                   for allday, h, m, title in apple_data.day_events(datetime.fromisoformat(what["day"]).date()) if not allday)
    except Exception as e:
        print(f"[journal] can't look for it: {type(e).__name__}")
        return None


def _set(op: str, state: str, let_go: bool = False):
    with _db() as db:
        db.execute("UPDATE operations SET state=?, let_go=max(let_go, ?) WHERE id=?", (state, int(let_go), op))


def _state(op: str) -> str:
    with _db() as db:
        return db.execute("SELECT state FROM operations WHERE id=?", (op,)).fetchone()[0]


def _alive(op: str, pid: int, started: float) -> bool:
    """Someone is still busy with it: this Jarvis, or another one that runs."""
    if op in _running:
        return True
    if pid == os.getpid() or time.time() - started > RUNNING_SECONDS:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def dispatching():
    """Called by a tool right before the step that can't be taken back. Stopped by then: it isn't taken."""
    if (mine := _current.get()) is None:
        return
    op, stopped = mine
    if stopped is not None and stopped.is_set():
        _set(op, "CANCELLED")
        raise Cancelled("Stopped before it went out.")
    _set(op, "DISPATCHING")


def accepted():
    """The app took it (the words left the box); nobody has seen it arrive."""
    if (mine := _current.get()) is not None:
        _set(mine[0], "ACCEPTED")


def _describe(tool: str, what: dict) -> str:
    return f"adding {what['title']} to your calendar" if tool == "add_event" else f"sending that to {what['who']}" if what.get("who") else "doing that"


def _reserve(key: str, tool: str, what: dict, allowed: set[str]) -> tuple[str, str, str]:
    """("go", new id, "") when nothing stands in the way, else ("busy" or "open", the earlier one's id, its state)."""
    with _db() as db:
        rows = db.execute(f"SELECT id, state, pid, started FROM operations WHERE key=? AND let_go=0 AND (state IN ({','.join('?' * len(OPEN))}) "
                          "OR tool='add_event' AND state IN ('VERIFIED','ACCEPTED')) ORDER BY at DESC", (key, *OPEN)).fetchall()
        for op, state, pid, started in rows:
            if op in allowed:
                continue
            if state in ("NOT_DISPATCHED", "DISPATCHING", "RECONCILING") and _alive(op, pid, started):
                return "busy", op, state
            if state == "NOT_DISPATCHED":  # it died before anything went out
                db.execute("UPDATE operations SET state='FAILED_BEFORE_DISPATCH' WHERE id=?", (op,))
                continue
            return "open", op, state
        op = uuid.uuid4().hex
        db.execute(f"DELETE FROM operations WHERE at<? AND state IN ({','.join('?' * len(FINAL))})", ((datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(), *FINAL))
        db.execute("INSERT INTO operations (id,key,tool,what,state,at,pid,started) VALUES (?,?,?,?,?,?,?,?)",
                   (op, key, tool, json.dumps(what), "NOT_DISPATCHED" if tool in MARKED else "DISPATCHING", datetime.now().isoformat(), os.getpid(), time.time()))
        _running.add(op)
        return "go", op, ""


def run(tool: str, action, args: dict, ask=None, stopped=None):
    """Runs a once-only action under its reservation; anything else just runs. ask(question) -> bool puts an unknown outcome to the
    user; without it the action is not repeated. stopped: the stop key's event."""
    if tool not in ONCE or tool == "message_chat" and not args.get("send"):
        return action(**args)
    from jarvis.tools.registry import ToolResult
    key, what = fingerprint(tool, args)
    allowed: set[str] = set()
    while True:
        way, op, state = _reserve(key, tool, what, allowed)
        if way == "go":
            break
        if way == "busy":
            return ToolResult("I'm already doing that.", spoken="I'm already doing that.", status="blocked")
        if state not in ("VERIFIED", "ACCEPTED"):
            _set(op, "RECONCILING")
        seen = happened(tool, what)
        if seen:
            _set(op, "VERIFIED")
            return ToolResult(f"{what['title']} is already in your calendar.", status="verified")
        if seen is False:
            _set(op, "FAILED_BEFORE_DISPATCH")  # looked: it isn't there, or was taken out since
            continue
        _set(op, state if state in ("VERIFIED", "ACCEPTED") else "UNKNOWN_AFTER_DISPATCH")
        if ask is None or not ask(f"I already tried {_describe(tool, what)}, and I can't tell whether it went through. Do it again anyway?"):
            text = "I haven't repeated it. Check whether the first one went through."
            return ToolResult(text, spoken=text, status="unconfirmed")
        _set(op, "UNKNOWN_AFTER_DISPATCH", let_go=True)  # the user knows and wants it again
        allowed.add(op)
    token = _current.set((op, stopped))
    try:
        result = action(**args)
        result = result if isinstance(result, ToolResult) else ToolResult(str(result))
    except BaseException as e:
        now = _state(op)
        if now == "CANCELLED":
            return ToolResult(str(e), spoken=str(e), status="blocked", failed=True)
        if now == "NOT_DISPATCHED" or isinstance(e, NotDone):
            _set(op, "FAILED_BEFORE_DISPATCH")
            raise
        if happened(tool, what):
            _set(op, "VERIFIED")
            return ToolResult(f"Added {what['title']} to your calendar.", status="verified")
        _set(op, "UNKNOWN_AFTER_DISPATCH")
        print(f"[journal] {tool}: {type(e).__name__} after it may have gone out")
        if not isinstance(e, Exception):
            raise
        text = f"Something went wrong while {_describe(tool, what)}, and I can't tell whether it went through. I won't repeat it by myself."
        return ToolResult(text, spoken=text, status="unconfirmed")
    finally:
        _current.reset(token)
        _running.discard(op)
    now = _state(op)
    if result.failed or result.declined:
        _set(op, "FAILED_BEFORE_DISPATCH" if now == "NOT_DISPATCHED" else "UNKNOWN_AFTER_DISPATCH")
        return result
    if happened(tool, what) and result.status == "returned":
        result.status = "verified"
    _set(op, "VERIFIED" if result.status == "verified" else "ACCEPTED" if now == "ACCEPTED" or result.status in ("returned", "unverified") else "UNKNOWN_AFTER_DISPATCH")
    if stopped is not None and stopped.is_set():
        result.text = result.spoken = "Too late to stop: " + result.text
    return result


# ---- requests of several steps
def begin(steps: list[str]) -> str:
    work = uuid.uuid4().hex
    with _db() as db:
        db.execute("DELETE FROM work WHERE at<?", ((datetime.now() - timedelta(days=KEEP_DAYS)).isoformat(),))
        db.execute("INSERT INTO work (id,steps,state,at) VALUES (?,?,'running',?)", (work, json.dumps(steps), datetime.now().isoformat()))
    return work


def step_done(work: str, count: int):
    with _db() as db:
        db.execute("UPDATE work SET done=? WHERE id=?", (count, work))


def finish(work: str, state: str = "ended"):
    with _db() as db:
        db.execute("UPDATE work SET state=?, steps='[]' WHERE id=?", (state, work))  # the words of a finished request aren't kept


def recover() -> list[tuple[str, str]]:
    """After a start: what the last run left open, as (key, sentence). Nothing is done again here."""
    if not DB.exists():
        return []
    news = []
    with _db() as db:
        ops = [r for r in db.execute("SELECT id, tool, what, state, pid, started FROM operations WHERE state IN ('NOT_DISPATCHED','DISPATCHING','RECONCILING')").fetchall()
               if not _alive(r[0], r[4], r[5])]
        work = db.execute("SELECT id, steps, done FROM work WHERE state='running'").fetchall()
    for op, tool, what, state, *_ in ops:
        what = json.loads(what)
        seen = False if state == "NOT_DISPATCHED" else happened(tool, what)
        _set(op, "VERIFIED" if seen else "FAILED_BEFORE_DISPATCH" if seen is False else "UNKNOWN_AFTER_DISPATCH")
        print(f"[journal] {tool} was cut off: {'it had been done' if seen else 'it had not been done' if seen is False else 'no way to tell'}")
        if seen is False:
            news.append((f"cutoff-{op}", f"I was cut off while {_describe(tool, what)}, and it isn't done. Ask me again if you still want it."))
        elif seen is None:
            news.append((f"cutoff-{op}", f"I was cut off while {_describe(tool, what)}. I can't tell whether it went through, so I won't repeat it."))
    for work_id, steps, done in work:
        steps = json.loads(steps)
        finish(work_id, "cut off")
        if done < len(steps):
            news.append((f"cutoff-{work_id}", f"I was cut off in the middle of something. Finished: {', then '.join(steps[:done]) or 'nothing'}. Not finished: {', then '.join(steps[done:])}."))
    return news
