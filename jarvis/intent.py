"""What a sentence is for, settled before anything is done about it.

A shortcut sees words ("RAM usage"); the same words stand in an order, a doubt, a correction and a refusal. Whether to look
closer is plain code and knows only grammar, never topics: why-words, negations, "are you saying", "sorry, I mean", "if". What
the sentence is for is the model's reading (one short question to the model that is loaded anyway). A clear command has none
of that grammar in it and costs nothing extra.

deterministic: conflict(), state_question(), parse()    model: READ_PROMPT    trainable later: the same question, from corrections
"""

import re
from dataclasses import dataclass

# Grammar, not topics. Each turns an order into something else when it stands outside the words to type or search for.
WHY_RE = re.compile(r"\b(?:why|how come|because|caus(?:e|es|ed|ing)|reason|responsible|due to|that'?s what)\b", re.I)
DENY_RE = re.compile(r"\b(?:don'?t|do not|didn'?t|did not|never|isn'?t|is not|wasn'?t|weren'?t|aren'?t|not|without|rather than|stop telling)\b", re.I)
REPAIR_RE = re.compile(r"\b(?:sorry|i mean|i meant|no wait|wait no|scratch that|or rather|instead of)\b", re.I)
REPORT_RE = re.compile(r"\b(?:are you (?:saying|sure|telling)|you (?:just )?(?:said|told|mean|meant|did)|did you|were you|you'?re (?:saying|telling)|so you)\b", re.I)
# A closing "is it?" only turns a question round ("What time is it?" paid 0.4 s for a reading, 2026-12-21); "is it safe to ..." supposes.
SUPPOSE_RE = re.compile(r"\b(?:what if|would|could (?:it|that|this)|might|suppose|if (?:i|you|we|it|that)|(?:does|is) (?:it|that|this)\b(?!\s*(?:today|now|tonight|tomorrow|there|here)?\W*$))\b", re.I)
DOUBT_RE = re.compile(r"^\W*(?:really|seriously)\b|\bi thought\b", re.I)
GRAMMAR = {"doubted": DOUBT_RE, "why": WHY_RE, "denied": DENY_RE, "repaired": REPAIR_RE, "about what was said": REPORT_RE, "supposed": SUPPOSE_RE}
# "Is Spotify open?" asks about the Mac; "can you open Spotify?" asks for something.
STATE_RE = re.compile(r"^\W*(?:(?:so|and|but|okay|ok|hey|jarvis)[\s,]+)*(?:is|are|was|were|does|did|has|have|am|which|what|what's|who|when|where|how)\b(?! about\b)", re.I)

# "Text Mom, no, text Vivaan": what was cut out as the message begins with the speaker changing their mind.
CHANGED_MIND_RE = re.compile(r"^\W*(?:no|sorry|wait|actually|i mean|i meant|or rather|scratch that|not)\b", re.I)
# Words that only point at something, with nothing named after them: "close it", "open the second one", "send that to him".
POINTS_RE = re.compile(r"\b(?:it|that|this|them|those|these|(?:the |that |this )?(?:first|second|third|fourth|fifth|last|next|other|same)(?: one)?|(?:that|this) one)"
                       r"(?=\W*$|[,.;]| (?:to|for|from|please|now)\b)", re.I)
LISTED_RE = re.compile(r"\b(?:first|second|third|fourth|fifth|sixth|last) one\b", re.I)
TYPE_RE = re.compile(r"^\W*(?:(?:please|just|now|okay|ok|hey|jarvis|and|can you|could you)[\s,]+)*type\s+(?P<rest>\S.*)", re.I | re.S)
TYPE_PROMPT = """Jarvis types what the person dictates. They said: "{said}"
Which words do they want typed? Everything after "type" is to be typed, even when it sounds like an order, unless it clearly tells Jarvis
what to do once it has typed (press enter, send it, then open an app) or where to type (in Notes).
Reply on one line: the exact words to type | what Jarvis should do besides typing, or none"""


# A question answered by yes, no, a person or a time. "Can you", "will you" and "where's" may ask for something to be done; these don't.
ASKS_RE = re.compile(r"^\W*(?:(?:so|and|but|okay|ok|hey|jarvis)[\s,]+)*(?:did|does|has|have|had|is|are|was|were|am|who|when)\b(?! (?:you able|it possible|it okay)\b)", re.I)
# After "type": a description of what to write, or where or how, instead of the words themselves.
DESCRIBED_RE = re.compile(r"^(?:an?|the|some|my|your|his|her|our|their|this|that|these|those|it|code|out|what|whatever|something|anything|here|there|in|into|on|faster|slower)\b", re.I)
ELSEWHERE_RE = re.compile(r"\b(?:in|into|on|to) (?:(?:the|my|a) )?[\w.]+(?: [\w.]+)?\W*$|\b(?:whats ?app|send|press|hit|enter|return|times|again|don'?t send)\b", re.I)


def no_order(brain, said: str, recent: str) -> bool:
    """The model reads the sentence as asking for nothing to be done. Unreadable doesn't count: a real request isn't dropped on it."""
    try:
        r = parse(brain.write_text([{"role": "user", "content": prompt(said, recent)}], max_tokens=48), False)
    except ValueError:
        return False
    print(f"[intent] {r.act if r else 'unreadable'} (a call with no tools offered)")
    return bool(r) and r.act in NO_ACTION


def only_asks(text: str) -> bool:
    return bool(ASKS_RE.search(text)) and text.rstrip(" .\"'").endswith("?")


def plain_typing(said: str, names=()) -> str | None:
    """The words after "type" when nothing says where, how or what else: they are typed as they are, whatever they sound like. "Type
    transfer 9500 to Meera" was about to become a message, and "type wait, cancel everything" emptied the box (2026-12-20)."""
    from jarvis import planner
    m = TYPE_RE.match(said)
    rest = m["rest"].strip() if m else ""
    if len(rest.split()) < 2 or DESCRIBED_RE.match(rest) or planner.might_need(said):
        return None
    where = ELSEWHERE_RE.search(rest)
    to_someone = where and re.match(r"to\b", where[0], re.I) and not any(n.lower() in where[0].lower() for n in names)
    return rest.rstrip(".") if not where or to_someone else None


def points(text: str) -> bool:
    """A short order whose object is only pointed at."""
    return len(text.split()) <= 8 and bool(POINTS_RE.search(text))


def literal(said: str, ask) -> str | None:
    """The words to type when they could be taken for orders or questions themselves, or None for the usual way.
    ask(prompt) is the model; its answer only counts when it is exactly the end of what was said."""
    from jarvis import planner
    m = TYPE_RE.match(said)
    if not m or not (planner.might_need(said) or any(r.search(m["rest"]) for r in GRAMMAR.values())):
        return None
    words, bar, after = (ask(TYPE_PROMPT.format(said=said)).strip().splitlines() or [""])[0].partition("|")
    plain = lambda t: re.findall(r"\w+", t.lower())
    if bar and after.strip(" .").lower() == "none" and plain(words) == plain(m["rest"]):
        return m["rest"].strip().rstrip(".")
    return None


ACTS = {
    "command": "wants something done now",
    "lookup": "wants one plain fact read out",
    "diagnose": "wants to know the cause of a problem, or how to solve it",
    "challenge": "doubts or questions something Jarvis said",
    "correct": "says Jarvis misunderstood, or fixes their own words",
    "explain": "wants something explained, or why Jarvis did or said something",
    "compare": "wants options weighed or advice on a choice",
    "suppose": "asks what would happen, not for it to be done",
    "refuse": "only says not to do something, and asks for nothing to be done",  # "I don't need the calendar, shut it" asks for something
    "talk": "remark, thanks or small talk",
}
THINK = frozenset({"diagnose", "challenge", "correct", "explain", "compare", "suppose"})  # answered by reasoning, not by a tool's own sentence
NO_ACTION = THINK | {"lookup", "refuse", "talk"}  # nothing on the Mac is changed for these

READ_PROMPT = """You read what a person means when they talk to Jarvis, an assistant on their Mac.
Recent conversation:
{recent}
{open_question}The person now says: "{said}"
What is this sentence for? One of:
{acts}
Reply on one line, three parts with | between them:
1. the one word from the list
2. what they want to end up with, in at most 12 words, naming the thing meant instead of "it"
3. {question}"""
FITS = 'yes if running the tool "{tool}" ({about}) and only reading out its result gives them that completely, else no'
SAME = "same if this is still about the open question, else new"


@dataclass
class Reading:
    act: str
    goal: str
    fits: bool | None = None       # the shortcut gives the whole answer; None when there was none
    same: bool = False             # still about the open question


def outside(text: str, calls: list) -> str:
    """The sentence without the words that are only its content: a message to send, a search, a name."""
    for call in calls:
        for value in call.arguments.values():
            if isinstance(value, str) and len(value.split()) > 1:
                text = re.sub(r"\W+".join(map(re.escape, re.findall(r"\w+", value))) or r"(?!)", " ", text, flags=re.I)
    return text


def conflict(text: str, calls: list, action: bool) -> str | None:
    """Why the sentence may not be the plain order a shortcut takes it for, or None. action: the shortcut changes something."""
    if any(isinstance(v, str) and CHANGED_MIND_RE.match(v) for c in calls for v in c.arguments.values()):
        return "repaired"
    rest = outside(text, calls)
    if found := next((name for name, r in GRAMMAR.items() if r.search(rest)), None):
        return found
    return "a question" if action and state_question(rest) else None


# Words that lean on what was said before: a sentence with none of them, and nothing in common with the open question, is a new one.
POINTS_BACK_RE = re.compile(r"\b(?:it|its|that|this|they|them|those|these|so|then|still|again|same|instead|also|too|else|either|really|"
                            r"what about|how about|or)\b", re.I)
POLAR_RE = re.compile(r"^\W*(?:is|are|was|were|could|can|does|do|did|might|would|should|has|have|isn't|aren't|wasn't|doesn't|didn't|couldn't)\b", re.I)
DUMMY_IT_RE = re.compile(r"\b(?:is|was) it\W*$", re.I)  # "what time is it?": the "it" points at nothing
_PLAIN = frozenset("what when where which who whom whose how does did have has the and for with from your you are was were can could would will "
                   "about there here mine my me our please just".split())


def follows(said: str, question: str) -> bool:
    """The sentence may be about the open question, so it is worth a reading. A self-contained new question that shares no word
    with it isn't: an open "why" made every question for ten minutes pay a reading (0.35-0.62 s, C's speed work, 2026-12-21)."""
    # A yes/no question ("is Chrome using the CPU?", "could the heat be from charging?") puts a guess about it.
    if len(said.split()) <= 3 or POLAR_RE.match(said) or POINTS_BACK_RE.search(DUMMY_IT_RE.sub("", said)):
        return True
    words = lambda t: {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", t.lower())} - _PLAIN
    return bool(words(said) & words(question))


_FORMS = (r"\d{4}-\d{2}-\d{2} \d{1,2}:\d{2}", r"\d{1,2}:\d{2}", r"\d{4}-\d{2}-\d{2}")


def settled_value(old, new, schema: dict):
    """A setting changed by an answer, in the form the tool takes, or None when it isn't in that form. "Tomorrow morning." came
    back as due "morning", "Ten tonight." as "10:00" for a due time (C, 2026-12-21): a date-time stays a date-time, a number a number."""
    if schema.get("type") in ("integer", "number"):
        try:
            value = float(new)
        except (TypeError, ValueError):
            return None
        return int(value) if schema["type"] == "integer" and value.is_integer() else value
    if isinstance(old, str) and (form := next((f for f in _FORMS if re.fullmatch(f, old.strip())), None)):
        return new.strip() if isinstance(new, str) and re.fullmatch(form, new.strip()) else None
    told = schema.get("description", "")
    if form := _FORMS[0] if "YYYY-MM-DD HH:MM" in told else _FORMS[1] if "HH:MM" in told else None:
        return new.strip() if isinstance(new, str) and re.fullmatch(form, new.strip()) else None
    return new


_HOUR_WORDS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_H = r"(?P<h>1[0-2]|0?[1-9]|" + "|".join(_HOUR_WORDS) + ")"
SPOKEN_CLOCK_RE = re.compile(r"\b(?:(?P<part>half|quarter|twenty|ten|five|twenty-five) (?P<way>past|to) )?" + _H
                             + r"(?:[:.](?P<mi>[0-5]\d)| (?P<word>thirty|fifteen|forty-five|o'?clock))?\s*(?P<day>a\.?m\.?|p\.?m\.?|in the morning|"
                             r"in the afternoon|in the evening|at night|tonight|this evening|this morning|tomorrow morning|tomorrow evening|"
                             r"tomorrow night)\b", re.I)


def clock_in(said: str) -> str | None:
    """A time of day said with its part of the day ("ten tonight", "half past eight in the evening"), on a 24-hour clock, or None.
    The model turned "ten tonight" into 20:00 and "half past eight in the evening" into 19:30 (2026-12-22): code does the sum."""
    if not (m := SPOKEN_CLOCK_RE.search(said)):
        return None
    h = int(m["h"]) if m["h"].isdigit() else _HOUR_WORDS[m["h"].lower()]
    mi = int(m["mi"] or {"thirty": 30, "fifteen": 15, "forty-five": 45}.get((m["word"] or "").lower(), 0))
    if m["part"]:
        by = {"half": 30, "quarter": 15, "twenty": 20, "ten": 10, "five": 5, "twenty-five": 25}[m["part"].lower()]
        h, mi = (h, by) if m["way"].lower() == "past" else ((h - 2) % 12 + 1, 60 - by)
    pm = m["day"].lower().replace(".", "").startswith("p") or any(w in m["day"].lower() for w in ("afternoon", "evening", "night"))
    if "night" in m["day"].lower() and h in (12, 1, 2, 3, 4):  # "two at night" is the small hours
        pm = False
    return f"{h % 12 + (12 if pm else 0):02d}:{mi:02d}"


def state_question(text: str) -> bool:
    return bool(STATE_RE.search(text)) and text.rstrip(" .").endswith("?")


def _about(text: str, objective: str) -> bool:
    words = lambda t: {w for w in re.findall(r"[a-z]{4,}", t.lower())}
    return len(words(text) & words(objective)) >= max(1, len(words(objective)) / 2)


def parse(reply: str, shortcut: bool, objective: str = "") -> Reading | None:
    parts = [p.strip(" .\"'*") for p in reply.strip().splitlines()[0].split("|")] if reply.strip() else []
    act = re.sub(r"^\d\W*", "", parts[0]).lower().split(" ")[0] if parts else ""
    if act not in ACTS:
        return None
    last = re.sub(r"^\d\W*", "", parts[2]).lower() if len(parts) > 2 else ""
    goal = re.sub(r"^\d\W*", "", parts[1])[:120] if len(parts) > 1 else ""
    return Reading(act, goal, last.startswith("yes") if shortcut else None, not shortcut and bool(objective) and not last.startswith("new") and
                   (last.startswith("same") or _about(f"{goal} {last}", objective)))


def prompt(said: str, recent: str, objective: str = "", tool: str = "", about: str = "") -> str:
    question = FITS.format(tool=tool, about=about) if tool else SAME if objective else "the word none"
    return READ_PROMPT.format(recent=recent, said=said, question=question, acts="\n".join(f"- {a}: {d}" for a, d in ACTS.items()),
                              open_question=f"Open question, not answered yet: {objective}\n" if objective else "")
