"""The question being worked on, kept until it is answered, dropped or replaced: "why is the battery draining?" stays open after
a battery level has been read out, so "so it's the RAM?" is understood as a doubt about the answer and not as a new order.

Plain code: what was asked, what was looked at, what was turned down, how long it stays open. Nothing here is written to disk.
"""

import re
import time
from dataclasses import dataclass, field

OPEN_SECONDS = 600
OPEN, DONE = ("INVESTIGATING", "AWAITING_CLARIFICATION", "PARTIALLY_COMPLETED", "BLOCKED", "UNKNOWN"), ("COMPLETED", "CANCELLED", "FAILED")
FRESH_SECONDS = 180  # the same reading taken again sooner tells nothing new


@dataclass
class Objective:
    objective: str
    intent: str
    request: str
    status: str = "PENDING"
    evidence_collected: list[dict] = field(default_factory=list)  # {"tool", "args", "found", "at"}: readings, never conclusions
    evidence_missing: list[str] = field(default_factory=list)
    attempted_actions: list[dict] = field(default_factory=list)   # {"tool", "args", "status"}
    rejected_explanations: list[str] = field(default_factory=list)
    user_corrections: list[str] = field(default_factory=list)
    next_action: str | None = None
    confidence: str | None = None  # "supported" or "not enough evidence"
    touched: float = field(default_factory=time.monotonic)

    def active(self) -> bool:
        return self.status not in DONE and time.monotonic() - self.touched < OPEN_SECONDS

    def touch(self):
        self.touched = time.monotonic()

    def saw(self, tool: str, args: dict, found: str, status: str):
        self.attempted_actions.append({"tool": tool, "args": args, "status": status})
        if status not in ("failed", "declined", "blocked") and not found.startswith("Error"):
            self.evidence_collected = [e for e in self.evidence_collected if (e["tool"], e["args"]) != (tool, args)]
            self.evidence_collected.append({"tool": tool, "args": args, "found": found[:700], "at": time.monotonic()})
        self.touch()

    def known(self, tool: str, args: dict) -> str | None:
        """What this exact reading gave a moment ago: not worth taking again."""
        return next((e["found"] for e in self.evidence_collected if (e["tool"], e["args"]) == (tool, args)
                     and time.monotonic() - e["at"] < FRESH_SECONDS), None)

    def objected(self, said: str, act: str, last_reply: str):
        """The user doubted or corrected the last answer: it isn't repeated."""
        (self.user_corrections if act == "correct" else self.rejected_explanations).append((said if act == "correct" else last_reply)[:200])
        self.status = "INVESTIGATING"
        self.touch()

    def past(self) -> bool:
        """It is about a time that is over, which a reading of this moment can't speak for."""
        return bool(PAST_RE.search(self.request + " " + self.objective))

    def evidence(self) -> dict:
        """What is known, what isn't, and what may be concluded. Plain code: the model gets it, it doesn't write it."""
        have = [e for e in self.evidence_collected if e["tool"] in EARLIER] if self.past() else self.evidence_collected
        missing = list(self.evidence_missing)
        if self.past():
            missing.append("which app used the power or caused it at that time" if have else "any record of that time")
        return {"question": self.objective, "observation_window": "earlier" if self.past() else "now",
                "available_evidence": [e["found"] for e in self.evidence_collected], "missing_evidence": missing,
                "supported_conclusions": [e["found"] for e in have], "possible_explanations": [] if have else ["not established"],
                "contradictions": list(self.user_corrections), "confidence": self.confidence or ("some" if have else "none"),
                "next_safe_action": "answer from what is there, and say what isn't known" if self.evidence_collected else "look"}

    def unfounded(self, reply: str, working: bool = False) -> str | None:
        """What is wrong with an answer as far as plain code can tell: a promise nobody keeps, a number from nowhere, a cause for
        something that was never watched. working: a background job really is running."""
        if not working and PROMISE_RE.search(reply):
            return "It promises to look or says something is running. Nothing is running: answer now from what is there."
        known = [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", " ".join(e["found"] for e in self.evidence_collected) + " " + self.request + " " + self.objective)]
        if made_up := next((n for n in re.findall(r"\d[\d,]*(?:\.\d+)?", reply) if not any(abs(float(n.replace(",", "")) - k) <= max(0.5, k * 0.06) for k in known)), None):
            return f"The number {made_up} was never measured. Use only numbers from the readings."
        if not self.past() or HEDGE_RE.search(reply):
            return None
        if CAUSE_RE.search(self.request) and not CAUSE_GIVEN_RE.search(reply):
            return "It tells what happened and leaves out the cause, which is what was asked. Say the cause, or that it isn't recorded."
        present = " ".join(e["found"] for e in self.evidence_collected if e["tool"] not in EARLIER)
        apps = {m.strip().lower() for m in re.findall(r"([A-Z][\w .]*?) \d+ \(\d+%\)", present)}
        if any(a in reply.lower() for a in apps) or not any(e["tool"] in EARLIER for e in self.evidence_collected):
            return "It names a cause for something that happened earlier, but the readings are of this moment. Say what is recorded and that the cause isn't."
        return None

    def honest(self) -> str:
        """The answer when the model can't give one that holds."""
        if self.past():
            record = next((e["found"].split(". Restarts")[0] for e in reversed(self.evidence_collected) if e["tool"] in EARLIER and "no battery record" not in e["found"]), "")
            return (record + ". " if record else "") + "I can't tell what caused it, because nothing was recording that then."
        return "I looked, but what I can see doesn't show the cause." if self.evidence_collected else "I don't have enough to go on to say why."

    def block(self) -> str:
        """The open question as the model sees it."""
        lines = [f"\nThe question being worked on: {self.objective}"]
        if self.evidence_collected:
            lines.append("Measured so far (readings, not causes): " + " / ".join(" ".join(e["found"].split())[:500] for e in self.evidence_collected[-3:]))
        if self.rejected_explanations:
            lines.append("Already said, and the user didn't accept it as the answer: " + " / ".join(self.rejected_explanations[-2:]))
        if self.user_corrections:
            lines.append("The user's correction: " + " / ".join(self.user_corrections[-2:]))
        if self.evidence_missing:
            lines.append("Still not known: " + "; ".join(self.evidence_missing[-2:]))
        return "\n".join(lines)

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "touched"}


EARLIER = frozenset({"mac_history"})  # tools that speak for a time that is over
PAST_RE = re.compile(r"\b(?:yesterday|last (?:night|evening|week|time)|this morning|overnight|earlier|ago|while i (?:was|slept)|(?:did|was|were|had)\b(?! you)|"
                     r"drained|dropped|restarted|crashed|flickered|shut down|happened)\b", re.I)
HEDGE_RE = re.compile(r"can(?:'?t| ?not)|couldn'?t|(?:do|does|is|are)(?:n'?t| not)\b|not (?:enough|clear|sure|recorded)|\bno (?:record|way|clear|sign)|likely|probably|might|may have|unclear|unknown", re.I)
# Asks what was behind it, and gives something as what was.
CAUSE_RE = re.compile(r"\b(?:why|how come|caus(?:e|es|ed|ing)|reason|fault|blame|responsible)\b|\b(?:what|who|which app)(?:'s| is| was| has been)? (?:made|making|drain\w*|using|used|ate|eating|kill\w*|"
                      r"crash\w*|froze|slow\w*|behind)\b|\bwhat did (?:that|this|it)\W*$", re.I)
CAUSE_GIVEN_RE = re.compile(r"\b(?:because|caus(?:e|es|ed|ing)|reason|due to|blame|crash report|panic|update)\b", re.I)
# Words of somebody who has looked.
SAYS_LOOKED_RE = re.compile(r"\bno (?:indication|sign|evidence|record|trace)s?\b|\b(?:don'?t|do not|didn'?t|haven'?t|have not|has not|hasn'?t) (?:seen|found|see|find|noticed|spotted|detected) any\b", re.I)
PROMISE_RE = re.compile(r"\b(?:i'?ll|i will|let me|let'?s|i'?m going to) (?:\w+ )?(?:let you know|check|look|find out|get back|take a look|see what|see if|run|investigate|dig)\b"
                        r"|\b(?:checkup|check|scan|search|investigation|it) is (?:still )?running\b|\bi'?m (?:still )?(?:checking|looking into|investigating|running)\b", re.I)

# "I will correct that.": something it is going to do, said in place of doing it.
WILL_DO_RE = re.compile(r"\b(?:(?:i'?ll|i will|let me|i'?m going to) (?:(?:just|now|quickly|then) )?(?!(?:not|never|stop|leave|keep|remember|be|wait|know)\b)[a-z]+|i'?m (?:now )?[a-z]+ing\b)", re.I)

# How to answer once the readings are in. The rules are about evidence, not about batteries.
REASON = """
Answer the user's actual question in one to three short spoken sentences. Rules:
- A reading is not a cause. Say something is the cause only if a reading above shows it; otherwise say it is likely, or that you can't tell.
- If what you have doesn't answer the question, say so plainly, and name what would.
- If the user doubts something you said, answer the doubt first: yes or no, and why. If you gave them the wrong thing, say that.
- Never just repeat a number you already gave. Don't offer unrelated things."""

JUDGE_PROMPT = """A person asked: "{goal}"
What was measured or looked up: {evidence}
They got this answer: "{reply}"
Does the answer give them what they asked for? An answer that isn't borne out by what was measured doesn't count. Reply with one line:
answered - if it does
open | what is still missing, in at most 10 words - if it doesn't, or if it says it can't tell"""


def judged(reply: str) -> tuple[bool, str]:
    line = (reply.strip().splitlines() or [""])[0]
    if re.match(r"\W*answered\b", line, re.I):
        return True, ""
    return False, line.partition("|")[2].strip(" .")[:100]


# ---- what was done: the record answers come from ---------------------------------------------------------------------------------
# One line per tool run, in memory only, the last few minutes. "And why did you stop?" was answered "I'm not sure which you want", and
# "the first link is the Wikipedia article" was said with nothing behind it (2026-12-20 23:34-23:36): an account of what Jarvis did
# comes from here, never from what sounds likely.
STATUS = {"returned": "verified", "verified": "verified", "unverified": "unknown", "unconfirmed": "unknown", "partial": "partial", "failed": "failed",
          "blocked": "failed", "held": "failed", "declined": "cancelled", "cancelled": "cancelled", "running": "running"}
TARGET_KEYS = ("name", "app", "window", "to", "url", "path", "title", "folder", "number", "label")  # never message words
PLACE_RE = re.compile(r"\bDesktop \d+\b|\bthe (?:left|right|other|second|external) (?:screen|display|monitor)\b", re.I)
KEEP_SECONDS = 600
REPEAT_SECONDS = 120


@dataclass
class Done:
    asked: str       # the request, or "(private words, not logged)"
    reading: str     # what it was taken to mean: the model's goal, or "a shortcut"
    tool: str
    target: str
    status: str      # requested | running | verified | partial | failed | cancelled | unknown
    why: str         # how it ended, in the tool's own words; "" when it simply worked
    args: dict
    at: float = field(default_factory=time.monotonic)
    disowned: bool = False   # the user said this was not what they asked for
    request: str = ""        # the words themselves, to work a doubted answer out again; "" when private
    had_number: bool = False # what came back has a number in it
    turn: int | None = None  # which request of the user's it was done for
    result: str = ""         # its first line, to tell a doubted answer worked out again from the first one; "" when private


RECORD: list[Done] = []


def done(asked: str, reading: str, tool: str, args: dict, status: str, text: str, turn: int | None = None) -> Done:
    from jarvis.experience import for_log
    state = STATUS.get(status, "unknown")
    target = ", ".join(str(args[k]) for k in TARGET_KEYS if args.get(k) not in (None, "", False))[:80]
    if (place := PLACE_RE.search(text)) and place[0].lower() not in target.lower():
        target = f"{target}, {place[0]}".strip(", ")  # "Which desktop did you use?" (2026-12-22): only the tool's own words said which
    why = "" if state == "verified" else (text.strip().split("\n")[0])[:160]
    private = for_log(asked or "") != (asked or "")
    d = Done(for_log(asked or ""), "(private)" if private else reading or "a shortcut", tool, target, state, why, {k: v for k, v in args.items() if not k.startswith("_")},
             request="" if private else asked or "", had_number=bool(re.search(r"\d", text)), turn=turn, result="" if private else text.strip().split("\n")[0][:160])
    RECORD.append(d)
    del RECORD[:-12]
    return d


def recent(seconds: float = KEEP_SECONDS) -> list[Done]:
    return [d for d in RECORD if time.monotonic() - d.at < seconds]


def last_done(seconds: float = REPEAT_SECONDS) -> Done | None:
    return RECORD[-1] if RECORD and time.monotonic() - RECORD[-1].at < seconds else None


def disown_last():
    """The user corrected Jarvis: what it last did was not what they wanted, so it doesn't count as something having changed."""
    if RECORD:
        RECORD[-1].disowned = True


_words = lambda text: re.findall(r"[\w']+", text.lower())
AGAIN_RE = re.compile(r"\b(?:again|retry|try it|one more time)\b", re.I)


def failed_before(tool: str, args: dict, request: str = "", turn: int | None = None, corrects: bool = False) -> str | None:
    """The same call failed a moment ago and nothing has happened since that could have changed it: what to tell the model instead of
    running it again. At 23:34 open_result failed with "I haven't looked anything up yet", and after the correction it ran again and
    failed the same way.
    turn: the user's request it is for now. Within one request the model doesn't repeat what failed. Asked for in a new one it gets a fresh try, because the
    window may have changed and only the user can know (26 December: "Delete." was refused for what had failed half a minute before). corrects: this
    request only says that the last answer was wrong, which asks for something else than the same call."""
    if turn is None and AGAIN_RE.search(request):
        return None  # asked to try once more
    args = {k: v for k, v in args.items() if not k.startswith("_")}
    for i in range(len(RECORD) - 1, -1, -1):
        d = RECORD[i]
        if time.monotonic() - d.at > REPEAT_SECONDS:
            return None
        if (d.tool, d.args) == (tool, args) and (d.status == "failed" or d.disowned):
            if turn is not None and d.turn != turn and d.status == "failed" and (not corrects or AGAIN_RE.search(request)):
                return None
            if (turn is None or d.turn != turn) and request and _words(request) == _words(d.request):
                return None  # the user says it once more, word for word: they want it tried once more
            if any(e.status == "verified" and not e.disowned for e in RECORD[i + 1:]):
                return None  # something worked in between: the conditions may have changed
            if d.disowned and d.status != "failed":  # "That's wrong": the same call gives the same answer
                return (f"Not run again: {tool} with these same settings gave the result the user just said was wrong. Work it out again from "
                        f'their original words ("{d.asked}")' + (f' and what they say now ("{request}")' if request else "") + ', differently, or say what you are unsure of.')
            return (f"Not run again: {tool} with these same settings failed {round(time.monotonic() - d.at)} seconds ago ({d.why or 'no reason given'}) "
                    "and nothing has changed since. Don't repeat it: do what is missing first, use another way, or say plainly what stops it.")
    return None


def _motion() -> str:
    try:
        from jarvis import motion
    except ImportError:  # until B's jarvis/motion.py is merged
        return ""
    return motion.describe() if motion.snapshot() else ""


def lines(seconds: float = KEEP_SECONDS) -> str:
    from jarvis.tools import TOOLS
    out = []
    shown = [d for d in recent(seconds) if not (d.status == "verified" and not getattr(TOOLS.get(d.tool), "action", True))]
    # (a sum or a reading that worked is an answer: a doubt about it is worked out again, not recounted; jarvis/agent.py)
    for i, d in enumerate(shown):
        if i + 1 < len(shown) and (shown[i + 1].tool, shown[i + 1].asked) == (d.tool, d.asked):
            continue  # counted on the last of a run of the same call for the same words
        times = 1
        while i - times >= 0 and (shown[i - times].tool, shown[i - times].asked) == (d.tool, d.asked):
            times += 1
        said = "something private" if d.reading == "(private)" else f'"{d.asked}"'
        out.append(f"- {round(time.monotonic() - d.at)} s ago, the user said {said}" + ("" if d.reading in ("(private)", "a shortcut") else f" (taken as: {d.reading})")
                   + f"; Jarvis ran {d.tool}" + (f" {d.args['direction']}" if d.args.get("direction") else "") + (f" on {d.target}" if d.target else "") + f", {'once' if times == 1 else f'{times} times'}"
                   + f", {WORDS.get(d.status, d.status)}" + (f": {d.why}" if d.why else "") + ("; the user then said this was not what they meant" if d.disowned else ""))
    if moving := _motion():
        out.append(f"- scrolling: {moving}")
    return "\n".join(out)


WORDS = {"verified": "and it worked", "partial": "and only part of it got done", "failed": "and it failed", "cancelled": "and it was called off",
         "unknown": "and it couldn't be confirmed", "running": "and it is still going", "requested": "not started yet"}
ABOUT_ME_RE = re.compile(r"\b(?:you|your|you're|you've)\b|\bdid i (?:just )?(?:ask|say|tell|search|look|want)\b|^\W*(?:and |so |but )?(?:did|didn't|has|hasn't|why did|why didn't)\s+(?:it|that)\s+(?:\w+\s+)?(?:work|open|send|sent|go|gone|stop|fail|play|save|close|finish|type)\w*\b", re.I)
OPINION_RE = re.compile(r"\b(?:you (?:sure|think|know|like|feel|recommend|suggest|prefer|mean|remember)|(?:how|who) are you|your (?:name|favou?rite|opinion))\b", re.I)  # not about what it did
ASKS_FOR_RE = re.compile(r"^\W*(?:(?:and|so|okay|jarvis)[\s,]+)*(?:please )?(?:can|could|would|will|won't) you\b(?! (?:tell|explain|say)\b)", re.I)  # "can you open it?" asks for it
ACCOUNT_PROMPT = """Jarvis, an assistant on a Mac, keeps a record of what it did, newest last:
{lines}
The user now asks: "{said}"
If the question is about what Jarvis did, is doing or didn't do, or what the user asked it for, answer it in one short spoken sentence in the first person, from this record only.
Asked why it did something: what the user said that it was done for. Asked where: the place and name the record gives. Asked why it stopped or
didn't: how it ended and the reason given. Compare what the user asked for with how many times it was done: if that is less, say so plainly.
Never give a reason the record doesn't give, and use plain words, not the record's. If the question is about something else, or doubts an
answer rather than asking what was done, reply NONE."""


def account(said: str, ask) -> str | None:
    """One sentence about what was done, from the record, or None when the question isn't about that. ask(prompt) is the model, and is
    only called for a question about Jarvis's own doing when there is something to tell."""
    from jarvis.settle import QUESTION_RE
    if not (QUESTION_RE.match(said) and ABOUT_ME_RE.search(said)) or ASKS_FOR_RE.match(said) or OPINION_RE.search(said) or not (record := lines()):
        return None
    reply = (ask(ACCOUNT_PROMPT.format(lines=record, said=said)).strip().splitlines() or [""])[0].strip().strip('"')
    if not reply or re.match(r"\W*NONE\b", reply):
        return None
    if re.match(r"\W*(?:the|this) user\b", reply, re.I):
        return plainly(recent()[-1]) if recent() else None  # the question told back, not answered: "The user asked why I couldn't close Notes."
    if re.search(r"\brecord(?:s|ed)?\b", reply, re.I) and not re.search(r"\brecord", said, re.I):
        return None  # it has no answer there; the conversation may: "the record doesn't specify which" was read out (2026-12-22)
    if recent() and (d := recent()[-1]).why and re.match(r"\W*(?:so |but |and |okay )*why\b", said, re.I):
        words = lambda t: {w for w in re.findall(r"[a-z]{4,}", t.lower())}
        if (told := words(d.why) - words(f"{d.target} {said}")) and not told & words(reply):
            return plainly(d)  # "I tried to close Notes." is no reason: the one on record is given (2026-12-23)
    known = (record + " " + said).lower()
    numbers = [n for n in re.findall(r"\d+(?:\.\d+)?", reply) if n not in known]
    names = [w for w in re.findall(r"\b[A-Z][\w.]*", reply) if w.lower() not in known and w.lower() not in OPENERS]
    numbers += [w for w in re.findall(r"\b(?:two|three|four|five|six|seven|eight|nine|ten|several|all)\b", reply.lower()) if w not in known]
    if numbers or names:
        print(f"[objective] the account named what the record doesn't have ({(numbers + names)[:3]}); saying it plainly")
        return plainly(recent()[-1]) if recent() else _motion() or None
    return reply


OPENERS = frozenset("i i'm i've i'll i'd the it it's that this you yes no because there nothing sorry only not just yeah okay a an my your "
                    "when after before since so but and".split())  # sentence openers, not names
SAID_AS = {"verified": "and it worked", "partial": "but only part of it got done", "failed": "and it didn't work", "cancelled": "and it was called off",
           "unknown": "and I couldn't confirm it", "running": "and it's still going", "requested": "and it hasn't started"}


def plainly(d: Done) -> str:
    if d.status == "verified" and d.result:
        return d.result  # the tool's own sentence: "The search for pans is open on Desktop 2."
    what = d.tool.replace("_", " ") + (f" for {d.target}" if d.target else "")
    return f"The last thing I did was {what}, {SAID_AS.get(d.status, "and I don't know how it ended")}" + (f": {d.why.rstrip('.')}." if d.why else ".")


def agrees(first: str, again: str) -> bool:
    """The numbers in an answer worked out again are the numbers given the first time."""
    nums = lambda t: sorted(float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", t))
    return bool(nums(first)) and nums(first) == nums(again)


def doubted_answer(first: str, again: str) -> str:
    """What to say after working a doubted answer out again: the number either way, and whether it changed. "Is that right?" got
    "Yes, that is correct." with no number (2026-12-22)."""
    again = again.strip().rstrip(".")
    return f"Yes, I worked it out again: {again}." if agrees(first, again) else f"I worked it out again, and it's different: {again}."
