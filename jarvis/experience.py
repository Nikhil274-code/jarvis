"""What Jarvis could learn from: data/learning/YYYY-MM.jsonl, kept only on this Mac and readable only by the user.

One line per request (what was asked, which tools were chosen and how it turned out) and one per verdict on it (said
again, stopped, corrected with the right action). Nothing is trained from here by itself. A tool that worked proves nothing about
whether it was the right thing to do ("Is Spotify open?" answered by opening it), so examples() gives only what a person settled:
approved in the review, or corrected by the user with an action that was then checked.

Private words never reach the file: what was typed, sent or remembered becomes <text>, people become <person>, and a
request they can't be cut out of isn't kept at all.

Sorting, reviewing and measuring them: jarvis/learning.py.

    .venv/bin/python -m jarvis.experience export DIR  # train.jsonl and validation.jsonl for mlx_vlm.train
"""

import hashlib
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from jarvis.config import ROOT
from jarvis.learned import writing
from jarvis.memory import is_self_statement

FOLDER = ROOT / "data" / "learning"
TESTS = ROOT / "data" / "tests"
VERSION = 1
CONTEXT_SECONDS = 600
AGAIN_SECONDS = 120  # between a complaint and the request that puts it right being done
AGAIN = ("said again", "told it was wrong", "no, I meant")
HELD_OUT = 5  # one request in five is never trained on, only tested with

# Arguments kept as they are. Everything else that is text is taken as private.
OPEN_ARGS = frozenset("""action app apps browser kind sort day when number count item direction amount level site every_seconds times
for_seconds repeat steps key keys label shopping max_price min_price min_rating min_stars include exclude keep_all count query about
place origin destination movie cinema format to profile reveal video period city symbol stock baseline on which""".split())
# "name" is an app, a file or a person, depending on the tool.
OPEN_NAMES = frozenset({"open_app", "quit_app", "find_files", "open_on_site", "watch_stock", "check_stocks", "stop_watching_stock",
                        "set_stock_baseline", "watch_price", "stop_watching_price", "arrange_window", "run_routine"})
PEOPLE = frozenset({"name", "recipient", "contact", "person", "who"})
NEVER = frozenset({"fill_my_details", "change_detail", "clear_detail", "choose_email", "set_home_address", "remember", "forget",
                   "paste_earlier_copy", "get_clipboard", "set_clipboard", "clipboard_history", "delete_snippet", "run_shell", "run_applescript"})
SECRET_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d\s().-]{6,}\d|\b\d{5,}\b|\b(?:password|passcode|otp|pin|cvv)\b.*", re.I)

# Sentences whose words are the user's own or meant for somebody. With no tool call to say which part is private nothing is cut out of
# them: "Text Mom ..., wait, don't send it" and "Remember I'm allergic to ..." stood in the file word for word (2026-12-20).
OWN_WORDS_RE = re.compile(r"^\W*(?:(?:hey|jarvis|please|just|now|okay|ok|so|and|also|actually|can you|could you|no)[\s,]+)*(?:text|tell(?! me\b)|message|send|email|mail|write|reply|"
                          r"answer|ask|let \w+ know|type|dictate|note|jot|remember|remind|save|forget|add|put(?! on\b))\b", re.I)
SHORT_ORDER = 3  # words: "Send it." says nothing private

_again: tuple[str, float] | None = None  # the request that was just said again, by id, and when: the next one is its second try
_recent: list[dict] = []  # the last few, for context and verdicts: {"id", "raw", "at", "request", "calls"}


def private(said: str) -> bool:
    """Whether a sentence carries the user's own words, a message for somebody, or a number or password."""
    return bool(SECRET_RE.search(said)) or len(said.split()) > SHORT_ORDER and bool(OWN_WORDS_RE.match(said) or is_self_statement(said))


def for_log(said: str) -> str:
    return "(private words, not logged)" if private(said) else said


def args_for_log(tool: str, args: dict) -> dict:
    """A call as a log may show it: apps, numbers and searches as they are, anybody's words only by their length."""
    def shown(key, value):
        if tool not in NEVER and (key in OPEN_ARGS or key in PEOPLE):
            return SECRET_RE.sub("<text>", value) if isinstance(value, str) else value
        return f"<{len(str(value))} characters>" if isinstance(value, (str, list, dict)) and value else value
    return {k: shown(k, v) for k, v in args.items() if not k.startswith("_")}


def _hide(text: str, found: str, mark: str) -> str | None:
    """text with found replaced; None when it isn't there word for word (then it can't be cut out safely)."""
    words = re.findall(r"\w+", found)
    if not words:
        return text
    out, n = re.subn(r"\W+".join(map(re.escape, words)), mark, text, flags=re.I)
    return out if n else None


def clean(request: str, calls: list[dict]) -> tuple[str, list[dict]] | None:
    """The request and its tool calls without private words, or None when that can't be done."""
    out = []
    for call in calls:
        if call["tool"] in NEVER:
            return None
        args = {}
        for key, value in call["args"].items():
            if key.startswith("_"):
                continue
            if isinstance(value, list):  # the lines for a sheet or a document
                for line in filter(str.strip, map(str, value)):
                    if (hidden := _hide(request, line, "<text>")) is None:
                        return None
                    request = hidden
                args[key] = ["<text>"] * len(value)
                continue
            if not isinstance(value, str) or not value.strip() or (key in OPEN_ARGS) or (key == "name" and call["tool"] in OPEN_NAMES):
                args[key] = SECRET_RE.sub("<text>", value) if isinstance(value, str) else value
                continue
            mark = "<person>" if key in PEOPLE else "<text>"
            hidden = _hide(request, value, mark)
            if hidden is None:
                return None
            request, args[key] = hidden, mark
        out.append({"tool": call["tool"], "args": args})
    if "<text>" not in request and len(request.split()) > SHORT_ORDER and (OWN_WORDS_RE.match(request) or is_self_statement(request)):
        return None
    return SECRET_RE.sub("<text>", request), out


def _append(entry: dict):
    path = FOLDER / f"{datetime.now():%Y-%m}.jsonl"
    FOLDER.mkdir(parents=True, exist_ok=True, mode=0o700)
    with writing(FOLDER / "requests"):
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


USES_LISTS = frozenset({"use_item", "read_found", "open_result", "rank_results"})


def record(request: str, calls: list[dict], source: str, areas: list[str], model: str, found: str = "", reply: str = "",
           reading: dict | None = None) -> str | None:
    """calls: [{"tool", "args", "status"}]. Returns the entry's id, or None when it was too private to keep."""
    cleaned = clean(request, calls)
    now = time.monotonic()
    if cleaned is None:
        _recent.append({"id": None, "raw": request, "at": now})
        del _recent[:-12]
        return None
    said, kept = cleaned
    before = [{"request": r["request"], "calls": r["calls"]} for r in _recent[-2:] if r["id"] and now - r["at"] < CONTEXT_SECONDS]
    if not any(c["tool"] in USES_LISTS for c in kept):
        found = ""  # file names and pages that merely happened to be listed are nobody's business here
    private = "<text>" in said or "<person>" in said
    entry = {"v": VERSION, "type": "request", "id": uuid.uuid4().hex[:12], "time": datetime.now().isoformat(timespec="seconds"),
             "request": said, "before": before, "found": found, "areas": areas, "source": source, "model": model, "calls": kept,
             "statuses": [c.get("status", "unknown") for c in calls], "reply": "" if private else SECRET_RE.sub("<text>", reply)[:300],
             "reading": reading, "origin": "this Mac", "scope": "training candidate", "private": private}
    global _again
    if _again and now - _again[1] < AGAIN_SECONDS:
        entry["again_of"] = _again[0]
    _again = None
    _append(entry)
    _recent.append({"id": entry["id"], "raw": request, "at": now, "request": said, "calls": kept})
    del _recent[:-12]
    return entry["id"]


def verdict(kind: str, request: str = "", preferred: dict | None = None, status: str = "", by: str = "user", why: str = "", means: str = ""):
    """kind: "said again", "stopped", "corrected", "told it was wrong", "approved", "rejected". request: the words it is about (the latest if
    left out). preferred: {"tool", "args"}, what should have been done. why: the kind of correction (learned.KINDS). means: what they said it
    stands for."""
    global _again
    about = next((r for r in reversed(_recent) if r["id"] and (not request or r["raw"] == request)), None)
    if about is None:
        return
    entry = {"v": VERSION, "type": "verdict", "of": about["id"], "time": datetime.now().isoformat(timespec="seconds"), "kind": kind, "by": by}
    if why:
        entry["why"] = why
    if means and not private(means):
        entry["means"] = means
    if preferred:
        cleaned = clean(about["raw"], [preferred])
        if cleaned is None:  # the right action names something the request didn't say; keep the complaint only
            entry["preferred"] = None
        else:
            entry.update(preferred=cleaned[1][0], preferred_request=cleaned[0], preferred_status=status)
    if kind in AGAIN:
        _again = about["id"], time.monotonic()
    _append(entry)


def load() -> list[dict]:
    """Every kept request with its verdicts, oldest first."""
    requests, verdicts, undone = {}, [], set()
    for path in sorted(FOLDER.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") == "request":
                requests[e["id"]] = {**e, "verdicts": []}
            elif e.get("type") == "verdict":
                verdicts.append(e)
            elif e.get("type") == "undo":
                undone.add(e["batch"])
    for v in verdicts:
        if v["of"] in requests and v.get("batch") not in undone:
            requests[v["of"]]["verdicts"].append(v)
    for e in requests.values():  # said again, and the second time it worked: that is what the first one should have been
        if e.get("again_of") in requests:
            requests[e["again_of"]]["second_try"] = {k: e[k] for k in ("id", "request", "calls", "statuses")} | {"complaint": bool(e["verdicts"])}
    return list(requests.values())


def mismatch(request: str, calls: list[dict]) -> str | None:
    """Why these actions can't be what the sentence asked for, whatever their result was; None when nothing speaks against them."""
    from jarvis import intent
    from jarvis.agent import CHANGES
    from jarvis.tools import TOOLS
    if not any(getattr(TOOLS.get(c["tool"]), "action", False) or c["tool"] in CHANGES for c in calls):
        return None
    if intent.state_question(request):
        return "asked about the state, and the state was changed"
    return "told not to" if intent.DENY_RE.search(request) else None


CLOCK_RE = re.compile(r"\b(?:time|today|tonight|now|date|day is it|weather|battery|running|open(?:ed)?\?|left|calendar|news)\b", re.I)


def nothing_in_it(e: dict) -> str:
    """Why a request can't teach the model anything, right or wrong; "" when it can."""
    if e["calls"]:
        return ""
    if e["source"] != "model" or e["reply"].startswith("("):
        return "Jarvis's own code handled it, not the model"
    return "answered in words that were only true then" if CLOCK_RE.search(e["request"]) or re.search(r"\d", e["reply"]) else "talk, with nothing done"


def second_calls(e: dict) -> list[dict] | None:
    """What was done when they said it again, if that was something else and nothing speaks against it."""
    again = e.get("second_try")
    good = again and again["calls"] and not again["complaint"] and not set(again["statuses"]) & BAD
    return again["calls"] if good and again["calls"] != e["calls"] else None


def eligibility(e: dict) -> tuple[float, list[str]]:
    """How good a lesson this is, 0 to 1, with the reasons. Only 0.8 and up is trained on."""
    judged = [v for v in e["verdicts"] if v["kind"] in ("approved", "rejected")]
    kinds = [v["kind"] for v in e["verdicts"]]
    fix = next((v for v in reversed(e["verdicts"]) if v.get("preferred")), None)
    calls = [fix["preferred"]] if fix else e["calls"]
    if judged:  # the latest look at it counts
        return (0.0, ["you rejected it"]) if judged[-1]["kind"] == "rejected" else (1.0, ["you approved it"])
    if why := nothing_in_it(e):
        if not fix:
            return 0.0, [why]
    if why := mismatch(fix["preferred_request"] if fix else e["request"], calls):
        return 0.0, [why]
    if fix:
        if fix.get("why") in ("once", "none"):
            return 0.0, ["you changed your mind that once; no lesson for another day"]
        return (0.6, ["you corrected it, and the right action was checked; waits for your review"]) if fix.get("preferred_status") == "verified" else (
            0.5, ["you corrected it; the right action wasn't checked"])
    if second_calls(e):
        return 0.5, ["you said it again, and then something else was done"]
    if kinds or any(s in BAD for s in e["statuses"]):
        return 0.0, ["it failed or you complained"]
    if (e.get("reading") or {}).get("goal_met") is False:
        return 0.0, ["it didn't answer the question"]
    if e["calls"] and all(s == "verified" for s in e["statuses"]):
        return 0.4, ["the action worked; nobody has said it was the right one"]
    return 0.2, ["unchecked"]


BAD = {"failed", "partial", "blocked", "declined"}
TRAIN_FROM = 0.8


def standing(e: dict) -> tuple[str, dict | None]:
    """("proven", what to learn), ("review", the best guess) or ("no", None)."""
    score, _ = eligibility(e)
    if score == 0:
        return "no", None
    fix = next((v for v in reversed(e["verdicts"]) if v.get("preferred")), None)
    again = None if fix else second_calls(e)
    lesson = ({"request": fix["preferred_request"], "calls": [fix["preferred"]]} if fix else {"request": e["request"], "calls": again} if again else
              {"request": e["request"], "calls": e["calls"]} if e["calls"] else {"request": e["request"], "calls": [], "reply": e["reply"]})
    return ("proven" if score >= TRAIN_FROM else "review"), lesson


def _key(request: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", request.lower()))


def families(requests: list[str]) -> dict[str, str]:
    """Each request's family: paraphrases that share most of their words, so a family is never split between training and testing."""
    from jarvis.corrections import _words as words
    heads: list[tuple[str, set]] = []
    out = {}
    for r in sorted(set(requests)):
        mine = words(r)
        head = next((h for h, w in heads if mine and len(mine & w) / len(mine | w) >= 0.5), None)
        if head is None:
            heads.append((r, mine))
        out[r] = head or r
    return out


def held_out(request: str) -> bool:
    return int(hashlib.sha256(_key(request).encode()).hexdigest(), 16) % HELD_OUT == 0


def _test_requests() -> set[str]:
    rows = [json.loads(line) for p in TESTS.glob("*.jsonl") for line in p.read_text().splitlines() if line.strip()]
    return {_key(turn["q"]) for row in rows for turn in row.get("turns", [row])}  # replay.jsonl has several per line


def examples() -> tuple[list[dict], list[dict]]:
    """(to train on, held out), proven ones only, each request once. Anything in data/tests stays out of training."""
    tests, train, test, rows = _test_requests(), {}, {}, []
    for e in load():
        state, lesson = standing(e)
        if state == "proven":
            rows.append({**e, **lesson, "why": eligibility(e)[1]})
    family = families([r["request"] for r in rows] + [b["request"] for r in rows for b in r["before"]] + sorted(tests))
    tested = {family[t] for t in tests}  # a paraphrase of a test question counts as that question
    kept_back = lambda q: _key(q) in tests or family[q] in tested or held_out(family[q])
    for row in rows:  # nor may one come in as what was said before
        row["before"] = [b for b in row["before"] if not kept_back(b["request"])]
    for row in rows:
        (test if kept_back(row["request"]) else train)[_key(row["request"])] = row
    return list(train.values()), list(test.values())


# Stand-ins for what was cut out, so the model learns the shape of the request and not the mark.
PEOPLE_NAMES = ("Asha", "Rohan", "Meera", "Daniel", "Sara", "Vikram", "Lena", "Omar")
TEXTS = ("I'll be ten minutes late", "Can we move it to Friday", "The draft is ready for you", "Please check the second page",
         "See you at the station", "Thanks for the help yesterday")


def _filled(row: dict) -> dict:
    pick = int(hashlib.sha256(row["id"].encode()).hexdigest(), 16)
    text = json.dumps({"request": row["request"], "calls": row["calls"]})
    return json.loads(text.replace("<person>", PEOPLE_NAMES[pick % len(PEOPLE_NAMES)]).replace("<text>", TEXTS[pick % len(TEXTS)]))


def as_chat(row: dict, system: str) -> dict:
    """One line for mlx_vlm.train: the same system text, context and request the model sees live, and the right answer."""
    filled = _filled(row)
    now = datetime.fromisoformat(row["time"])
    messages = [{"role": "system", "content": f"{system}\nNow: {now:%A %Y-%m-%d %-I:%M %p}.{row['found']}"}]
    for b in row["before"]:
        messages += [{"role": "user", "content": b["request"]},
                     {"role": "assistant", "content": "Done: " + ", ".join(c["tool"] for c in b["calls"]) if b["calls"] else "Okay."}]
    messages.append({"role": "user", "content": filled["request"]})
    answer = {"role": "assistant", "content": row.get("reply", "") if not filled["calls"] else ""}
    if filled["calls"]:
        answer["tool_calls"] = [{"id": f"call_{i}", "type": "function", "function": {"name": c["tool"], "arguments": c["args"]}}
                                for i, c in enumerate(filled["calls"])]
    return {"messages": messages + [answer]}


def export(folder: Path):
    from jarvis import router
    from jarvis.agent import SYSTEM_PROMPT
    from jarvis.brain.gemma_mlx import tool_text
    from jarvis.tools import TOOLS
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    for name, rows in zip(("train", "validation"), examples()):
        lines = []
        for row in rows:
            names = router.tools_for([a for a in row["areas"] if a in router.AREAS], set(TOOLS)) or []
            names += [c["tool"] for c in row["calls"] if c["tool"] not in names]
            system = SYSTEM_PROMPT.format(home="", memory="").strip() + tool_text([TOOLS[n].schema() for n in names if n in TOOLS])
            lines.append(json.dumps(as_chat(row, system), ensure_ascii=False))
        with open(os.open(folder / f"{name}.jsonl", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n" * bool(lines))
        print(f"{name}: {len(lines)} examples")


def _rewrite(keep) -> int:
    """Drops every line of the files that keep(line as data) turns down; returns how many requests went."""
    gone = 0
    with writing(FOLDER / "requests"):
        for path in FOLDER.glob("*.jsonl"):
            lines = [(x, json.loads(x)) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]
            kept = [x for x, e in lines if keep(e)]
            if len(kept) == len(lines):
                continue
            gone += sum(e.get("type") == "request" and not keep(e) for _, e in lines)
            tmp = path.with_suffix(".tmp")
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write("".join(x + "\n" for x in kept))
            tmp.replace(path)
    return gone


def forget_ids(ids: set[str]) -> int:
    """Deletes these requests and everything said about them, for good."""
    return _rewrite(lambda e: not ids & {e.get("id"), e.get("of")})


def forget(words: str) -> int:
    return forget_ids({e["id"] for e in load() if words.lower() in json.dumps(e, ensure_ascii=False).lower()})


KEEP_DAYS = 120


def prune() -> int:
    """What nobody has looked at in four months goes: the list must not grow for ever, and old everyday requests teach little."""
    limit = (datetime.now() - timedelta(days=KEEP_DAYS)).isoformat()
    return forget_ids({e["id"] for e in load() if e["time"] < limit and standing(e)[0] != "proven"})


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "export":
        export(Path(sys.argv[2]))
    else:
        print(__doc__)
