"""Explicit, local commitments. No recording of ordinary conversations or screen contents."""
import json
import re
import sqlite3
from pathlib import Path
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from jarvis.config import ROOT

DB = ROOT / "data" / "assistant.sqlite3"


@contextmanager
def state(key, default=None):
    """Short transactions only. The worker never holds one during network or model calls."""
    DB.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB, timeout=3)
    try:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS records (name TEXT PRIMARY KEY, value TEXT)")
        row = db.execute("SELECT value FROM records WHERE name=?", (key,)).fetchone()
        value = json.loads(row[0]) if row else (default if default is not None else {})
        before = json.dumps(value)
        yield value
        body = json.dumps(value)
        if body != before:
            db.execute("INSERT OR REPLACE INTO records VALUES (?,?)", (key, body))
        db.commit()
    finally:
        db.close()


def read(key):
    if not DB.exists():
        return {}
    with state(key) as value:
        return value


def active():
    return next((g for g in read("goals").values() if g["status"] == "active"), None)


def describe(g):
    when = f", due {g['due']}" if g["due"] else ""
    return f"Goal {g['id']}, {g['title']}{when}. Next up, {g['next']}."


def day(text):
    from jarvis.tools.events import _parse_day
    d = _parse_day(text)
    if d < date.today():
        raise ValueError("Choose today or a future date.")
    return d.isoformat()


def command(text):
    s = text.strip().rstrip(".?!")
    m = re.fullmatch(r"(?:track (?:a |my )?goal|(?:set|add|create) (?:a |my )?goal(?: to)?|my goal is(?: to)?|make sure i (?:finish|complete))[: ,]+(.+?)(?: (?:by|before|due) (.+))?", s, re.I)
    if m:
        title = m[1].strip()
        due = day(m[2]) if m[2] else ""
        if due and " before " in s.lower():
            due = (date.fromisoformat(due) - timedelta(days=1)).isoformat()
            if due < date.today():
                return "That deadline has already passed."
        with state("goals") as goals:
            for g in goals.values():
                if g["title"].casefold() == title.casefold() and g["status"] != "done":
                    return "Already tracking " + describe(g)
            n = str(max(map(int, goals), default=0) + 1)
            goals[n] = dict(id=n, title=title, due=due, status="active", next=title, progress=[], notified="")
            return describe(goals[n])
    if re.fullmatch(r"(?:list|show|what are|review)(?: my)? goals", s, re.I):
        return " ".join(describe(g) + (" Paused." if g["status"] == "paused" else "")
                        for g in read("goals").values() if g["status"] != "done") or "No open goals."
    m = re.fullmatch(r"(?:(pause|resume|finish|complete|forget|plan|review|focus on) (?:my |the )?(?:current )?goal|goal)(?: (?:number )?(\d+))?(?: (next step|progress|due|is done|is complete)[: ,]*(.*))?", s, re.I)
    if not m:
        return None
    verb, num, field, value = m.groups()
    action = (field or verb or "review").lower()
    with state("goals") as goals:
        g = goals.get(num) if num else next((x for x in goals.values() if x["status"] ==
                                             ("paused" if action == "resume" else "active")), None)
        if not g:
            return "I couldn't find that goal. Say list my goals."
        if action == "forget":
            del goals[g["id"]]
            return "Goal forgotten."
        if action in ("progress", "next step", "due"):
            if not value:
                return "Tell me the " + action + " for this goal."
            if action == "progress":
                g["progress"].append([date.today().isoformat(), value])
            else:
                g["next" if action == "next step" else "due"] = day(value) if action == "due" else value
            g["notified"] = ""
        elif action in ("finish", "complete", "is done", "is complete"):
            g["status"] = "done"
            return "Completed " + g["title"] + "."
        elif action == "pause":
            g["status"] = "paused"
            return "Paused " + g["title"] + "."
        elif action in ("resume", "focus on"):
            g["status"] = "active"
            # First active goal is the default for follow-ups.
            rest = dict(goals)
            goals.clear()
            goals.update({g["id"]: g, **rest})
        elif action == "plan":
            return ("plan_day", {"when": "day" if datetime.now().hour < 17 else "evening", "tasks": g["next"]})
        last = " Last progress, " + g["progress"][-1][1] + "." if g["progress"] else ""
        return describe(g) + last


def document(s, agent):
    m = re.fullmatch(r"(link (?:this|this file|this document) to|check progress on|open the file for|unlink the file from) (?:my |the )?goal(?: (\d+))?", s, re.I)
    if not m:
        return
    from jarvis.tools import files
    from jarvis import jobs
    g = read("goals").get(m[2]) if m[2] else active()
    if not g:
        return "Choose an active goal first."
    action = m[1].split()[0].lower()
    if action == "unlink":
        with state("goals") as goals:
            goals[g["id"]].pop("file", None)
        return "Unlinked."
    if action == "link":
        path = files.file_from_url(files.front_document()[1])
    else:
        path = Path(g["file"]) if g.get("file") else None
    if not path or not path.is_file():
        return "I can't find that file. Open it and say link this file to my goal."
    path = path.resolve()
    if not any(path.is_relative_to(folder) for folder in files._allowed):
        return "That file is outside your readable folders."
    if path.suffix.lower() not in {".pdf", ".docx", ".txt", ".md", ".rtf", ".py", ".csv"}:
        return "Choose a text, PDF or Word document."
    if action == "link":
        if not agent.confirmer.ask(f"Link {path.name} to {g['title']}?"):
            return "Cancelled."
        with state("goals") as goals:
            goals[g["id"]]["file"] = str(path)
        return f"Linked {path.name}."
    if action == "open":
        from jarvis.brain.base import ToolCall
        result = agent._execute(ToolCall("open_path", {"path": str(path)}))
        return result.spoken or result.text
    if path.stat().st_size > 20_000_000:
        return "This file is too large for a progress check."
    body = files._file_text(path).strip()
    if not body:
        return "I couldn't extract any text."
    prompt = jobs.READ_PROMPT.format(goal=g["title"], name=path.name, text=body[:files.DOC_CHARS])
    summary = agent.brain.write_text([{"role":"user", "content":prompt}], max_tokens=160).strip()
    limit = "I could only review the beginning. " if len(body) > files.DOC_CHARS else ""
    return limit + (summary or "I couldn't determine progress.")


def suggestion(now):
    from jarvis import apple_data, foresight
    from jarvis.tools import activity
    today = now.date().isoformat()
    goals = read("goals")
    due = [g for g in goals.values() if g["status"] == "active" and g["due"]
           and g["due"] <= (now.date() + timedelta(days=3)).isoformat() and g["notified"] != today]
    if not due or activity._away() or not 8 <= now.hour < 22:
        return
    if any(g["notified"] == today for g in goals.values()):
        return
    end = foresight.free_until(now, apple_data.events_between(now.replace(hour=0, minute=0), now + timedelta(hours=3)))
    if not end or end - now < timedelta(minutes=55):
        return
    g = min(due, key=lambda x: x["due"])
    return f"goal-{g['id']}-{today}", describe(g) + f" You have time now. Say plan goal {g['id']}."


def delivered(key):
    if not key.startswith("goal-"):
        return True
    _, n, day_key = key.split("-", 2)
    with state("goals") as goals:
        g = goals.get(n)
        if not g or g["status"] != "active" or day_key != date.today().isoformat():
            return False
        g["notified"] = day_key
    return True
