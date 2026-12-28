"""What the user teaches Jarvis out loud (2026-12-14): data/taught.jsonl, one line per lesson.

    "That was wrong."  -> "What should I have done?" -> "Open my college mail."   done now, and next time
    "That was wrong, the exam is on Friday."           the right answer, given next time
    "When I say deep work, open Notes and start studying."

A taught request is swapped for what the user meant before anything else looks at it, word for word the same
request only; requests like it get the lesson as an example. Nothing here skips a yes/no. The other kind of lesson,
"no, I meant ...", is in jarvis/learned.py. "What have I taught you" lists them; "forget that lesson" drops the last.
"""

import json
import re
import time

from jarvis.config import ROOT
from jarvis.learned import alike, words, writing

PATH = ROOT / "data" / "taught.jsonl"
ANSWER_SECONDS = 90    # how long "What should I have done?" waits
WRONG_SECONDS = 600    # "that was wrong" is about the last thing done, if it was this recent

_LEAD = r"^\W*(?:(?:no|nope|hey|jarvis|dude|bro|man)\W+)*"
WRONG_RE = re.compile(_LEAD + r"(?:that(?:'s| is| was)(?: (?:just|totally|completely|not right|still))* (?:wrong|incorrect|not right|not correct|"
                      r"not what i (?:asked|meant|wanted|said)(?: for)?)|(?:you(?:'re| are| were) wrong)|"
                      r"you (?:got|did) (?:that|it) wrong|wrong answer|you misunderstood(?: me)?|"
                      r"that(?:'s| is| was) a mistake|you made a mistake)\b(?P<rest>.*)$", re.I | re.S)
WHEN_I_SAY_RE = re.compile(_LEAD + r"(?:from now on,? |remember,? (?:that )?|and )?(?:when|whenever|if) i (?:say|tell you|ask(?: you)? for)[ ,:]+"
                           r"[\"“']?(?P<said>.+?)[\"”']?,?\s+(?:i mean|it means|that means|you should|i want you to|you have to|then|just)\s+(?P<means>.+?)\W*$"
                           r"|" + _LEAD + r"(?:from now on,? |remember,? (?:that )?)?(?:when|whenever) i say[ ,:]+[\"“']?(?P<said2>[^,\"”]+)[\"”']?,\s*(?P<means2>.+?)\W*$", re.I)
LIST_RE = re.compile(_LEAD + r"what (?:have i taught you|did i teach you|have you learn(?:ed|t)(?: from me)?)\W*$", re.I)
FORGET_RE = re.compile(_LEAD + r"(?:forget|undo|delete|remove) (?:(?:that|the last|my last|the) lesson|(?:the last thing |what )i (?:just )?taught you)\W*$", re.I)
NEVER_MIND_RE = re.compile(_LEAD + r"(?:never ?mind|nothing|forget it|leave it|it's (?:ok|okay|fine)|skip it|no)\W*$", re.I)
# These only mean something next to what was said before them: "open it" must not always open Spotify.
POINTS_BACK_RE = re.compile(r"\b(?:it|that|this|these|those|there|him|her|them|he|she|they|one|ones|again|same|first|second|"
                            r"third|last|next|previous|also|too|instead)\b", re.I)

PROMPT = """The user asked their Mac assistant: "{before}"
It answered or did: "{reply}"
The user says that was wrong: "{after}"
What did they want? Reply with one line:
DO: <the full command, as if they were asking for the first time> when it should have done, opened, sent or looked up something
FACT: <the right answer as one short sentence> when they are giving the right answer themselves
Use only their words. Examples:
asked "open my mail", said "you should have opened my college mail" -> DO: Open my college mail
asked "who is my DSA teacher", said "it's Dr Rao" -> FACT: Your DSA teacher is Dr Rao.
asked "when is the stats exam", said "it's on Friday at 10" -> FACT: The stats exam is on Friday at 10."""


def _key(text: str) -> str:
    text = re.sub(r"^\W*(?:(?:hey|ok|okay|so|and|please|jarvis|can you|could you)\W+)+", "", text.lower())
    return " ".join(re.findall(r"[a-z0-9']+", text)).removesuffix(" please")


def load() -> list[dict]:
    """The lessons in force."""
    return [e for e in _every() if not e.get("off")]


def _every() -> list[dict]:
    try:
        return [json.loads(line) for line in PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def _write(lessons: list[dict]):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in lessons), encoding="utf-8")
    tmp.replace(PATH)


def teachable(request: str) -> bool:
    """Whether a request means the same thing every time it's said."""
    return len(words(request)) >= 2 and not POINTS_BACK_RE.search(request)


def save(said: str, means: str = "", answer: str = "", batch: str = ""):
    entry = {"said": said.strip(), "when": time.strftime("%Y-%m-%d %H:%M")}
    entry |= {"means": means.strip()} if means else {"answer": answer.strip()}
    if batch:
        entry["batch"] = batch
    with writing(PATH):
        every = _every()
        for e in every:  # the newest lesson wins
            if not e.get("off") and _key(e["said"]) == _key(said):
                e["off"] = f"replaced by {entry['when']} {entry['said']}"
        _write(every + [entry])
    print("[taught] a lesson kept")


def lesson(text: str) -> dict | None:
    """The lesson for exactly this request."""
    key = _key(text)
    return next((e for e in load() if key and _key(e["said"]) == key), None)


def meant(text: str) -> str:
    """What a taught request stands for; any other request as it is."""
    found = lesson(text)
    if found and found.get("means"):
        print("[taught] a taught request")
        return found["means"]
    return text


def note(text: str) -> str:
    """Prompt lines for lessons about requests like this one."""
    near = [e for e in load() if 0.5 <= alike(text, e["said"])]
    if not near:
        return ""
    return "The user taught you this about requests like this one:\n" + "\n".join(
        f'- asked "{e["said"]}", they meant: {e["means"]}' if e.get("means") else
        f'- asked "{e["said"]}", the right answer is: {e["answer"]}' for e in near[-4:])


def listing() -> str:
    from jarvis import learned
    lessons = sorted(load() + learned.load(), key=lambda e: e["when"])
    if not lessons:
        return "Nothing yet. When I get something wrong, say that was wrong."
    def one(e):
        said = e["said"].rstrip(".?!")
        return f"{said} means {e['means'].rstrip('.')}" if e.get("means") else e["answer"].rstrip(".") if e.get("answer") else f"{said} is for {e['tool'].replace('_', ' ')}"
    more = f" And {len(lessons) - 3} more." if len(lessons) > 3 else ""
    return f"{'; '.join(one(e) for e in lessons[-3:][::-1])}.{more}"


def _restore(every: list[dict], gone: dict):
    """What a lesson had replaced counts again once that lesson is gone."""
    for e in every:
        if e.get("off") == f"replaced by {gone['when']} {gone['said']}":
            del e["off"]


def forget_last() -> str:
    """The last lesson, whichever way it was taught."""
    from jarvis import learned
    mine, theirs = load(), learned.load()
    if not mine and not theirs:
        return "You haven't taught me anything yet."
    if theirs and (not mine or theirs[-1]["when"] > mine[-1]["when"]):
        with writing(learned.PATH):
            left = [e for e in learned.every() if e.get("id") != theirs[-1].get("id") or e["said"] != theirs[-1]["said"]]
            for e in left:
                if e.get("off") == f"replaced by {theirs[-1].get('id')}":  # as in _restore
                    del e["off"]
            learned.save(left)
        return f"Forgotten: {theirs[-1]['said'].rstrip('.?!')}."
    with writing(PATH):
        every = [e for e in _every() if e != mine[-1]]
        _restore(every, mine[-1])
        _write(every)
    return f"Forgotten: {mine[-1]['said'].rstrip('.?!')}."


def undo(batch: str):
    with writing(PATH):
        gone = [e for e in _every() if e.get("batch") == batch]
        every = [e for e in _every() if e.get("batch") != batch]
        for e in gone:
            _restore(every, e)
        _write(every)


def command_in(rest: str) -> str:
    """The correction said along with "that was wrong", or "" when there's none."""
    rest = rest.strip(" ,.!?-:;")
    return rest if len(rest.split()) >= 2 and not re.fullmatch(r"(?:for|again|man|bro|dude|jarvis|you know)(?: \w+)?", rest, re.I) else ""


_VERBS = {"sent": "send", "told": "tell", "put": "put", "set": "set", "written": "write", "wrote": "write", "found": "find", "gone": "go",
          "shown": "show", "read": "read", "made": "make", "taken": "take", "given": "give", "searched": "search", "played": "play",
          "closed": "close", "typed": "type", "used": "use", "created": "create", "deleted": "delete", "muted": "mute",
          "replied": "reply", "stopped": "stop", "said": "say", "started": "start", "texted": "text", "added": "add", "moved": "move",
          "scheduled": "schedule", "paused": "pause", "saved": "save", "resumed": "resume", "run": "run"}
SHOULD_RE = re.compile(_LEAD + r"(?:you (?:should(?:'ve| have| of)?|were supposed to|had to|needed to)|i (?:wanted|want|asked|told|need|needed) you to|"
                       r"i (?:meant|mean|said)(?: to| for you to)?)[ ,:]+(?:just |have )?(?P<verb>[a-z]+)\b(?P<rest>.*)$", re.I | re.S)


def command_of(after: str) -> str | None:
    """ "You should have opened Google Classroom" -> "Open Google Classroom", without the model: it gave the first
    request back instead."""
    m = SHOULD_RE.match(after)
    if not m:
        return None
    verb = m["verb"].lower()
    verb = _VERBS.get(verb) or (verb[:-2] if verb.endswith("ed") and len(verb) > 4 else verb)
    return (verb.capitalize() + m["rest"]).strip(" .,!")


def gives_answer(after: str) -> bool:
    """ "It's Professor Mehta": the answer itself, not something to do."""
    return bool(re.match(r"^\W*(?:it(?:'s| is| was)|the (?:right |correct |real )?answer(?:'s| is)|(?:he|she|they)(?:'s| is|'re| are))\b", after, re.I))


def read(reply: str) -> tuple[str, str] | None:
    """("DO" or "FACT", text) from PROMPT's answer."""
    m = re.search(r"\b(DO|FACT):\s*(.+)", reply)
    return (m[1], m[2].strip().strip('"')) if m else None
