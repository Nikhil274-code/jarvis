"""What ends a repeating, as a structure that can be looked at and checked, instead of whatever word followed "until".

The model says which kind of ending is meant. Code then holds that against the words: something on the screen is only waited for when the user spoke
of something that can be seen there, and never when the ending is something they themselves will say or do. When the two don't agree, the ending is
UNCLEAR and the user is asked, because a wrong guess either runs for ever or stops on a word in somebody's note (both happened on 2026-12-24).
"""

import json
import re
from dataclasses import asdict, dataclass

USER, DURATION, COUNT = "user", "duration", "count"
APPEARS, DISAPPEARS, TEXT, APP, COMPLETE, CONTENT, ENABLED = "appears", "disappears", "text", "app", "complete", "content", "enabled"
UNCLEAR = "unclear"
SEEN = {APPEARS, DISAPPEARS, TEXT, APP, COMPLETE, CONTENT, ENABLED}   # what the player looks for on the screen
NAMED = {APPEARS, DISAPPEARS, TEXT, ENABLED}                          # ... by a word


@dataclass
class End:
    kind: str
    what: str = ""            # the words looked for, as they were said
    change: str = ""          # for an app: opens, closes, loaded
    evidence: str = ""        # the part of the sentence it was read from
    source: str = "accessibility"   # where the player looks; it never reads the screen as a picture for this
    looks: int = 2            # so many looks in a row must agree, so that a flicker doesn't count
    most: float | None = None # wait at most this long for it (None: the playing itself goes on until then)
    failing: str = "pause"    # when it can't be seen in that app: pause and say so

    def data(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in ("", None)}


CUE_RE = re.compile(r"\b(?:until|till|til|'til|unless|when|whenever|once|as soon as|the (?:moment|minute|second|instant)(?= (?:it|that|the|this|you|i|we|there|a|an|my|your)\b)|if|while|as long as|so long as|by the time|before)\b|"
                    r"\b(?:stop|end|finish|quit|halt)(?: \w+)? (?:at|on|after|with)\b", re.I)
FOREVER_RE = re.compile(r"\bforever\b|\b(?:keep|carry) (?:it |this |that )?(?:on\b|going|doing|repeating|at\b|running|clicking|playing)|\bnon-?stop\b|\bindefinitely\b|\bover and over\b|\bon (?:a )?(?:loop|repeat)\b|"
                        r"\bloop (?:it|this|that)\b|\bendless(?:ly)?\b|\bcontinuous(?:ly)?\b|\bnever stop\b|\bdon'?t (?:\w+ )?(?:stop|end|finish|quit)\b|\bno (?:limit|end)\b|\b(?:do not|no) stop(?:ping)?\b|\bagain and again\b|\ball (?:day|night)\b", re.I)
# The user is the one who ends it: they, not something on the screen, are who the clause is about.
SELF_RE = re.compile(r"\b(?:i|i'm|i am|i'll|i've|i'd|we|we're)\b|\b(?:hear|hearing) (?:from )?(?:me|my)\b|\bme (?:say|tell|ask|shout|call|yell|to say)\b|\bmy (?:say so|word|signal|voice|command|go ahead|call)\b|"
                     r"\b(?:you're|you are|you get|told|asked) (?:told|asked|otherwise|not to|to (?:stop|quit|end))\b|\b(?:further|other) (?:notice|orders?|instructions?)\b|\bi say\b|\bmy (?:\w+ )?(?:instructions?|orders?|word|signal|command|say|permission)\b", re.I)
WITNESS_RE = re.compile(r"\b(?:i|we|you)(?:'ll| will| can| could)? (?:see|spot|notice|get to|reach|find|hit|are at|run out)\b", re.I)   # "until I see Done": they only say what is seen
SCREEN_RE = re.compile(r"\b(?:appear\w*|show(?:s|ing|ed)?|pop\w*|com(?:e|es|ing) (?:up|out|in)|turn(?:s|ed)?|go(?:es|ne|ing)? (?:away|grey|gray|green|red|blank)|gone|vanish\w*|disappear\w*|visible|screen|button|window|dialog\w*|pop ?up|changes? to|switches to|turns to|becomes|status|"
                       r"message|banner|icon|picture|logo|spinner|page|tab|bar|menu|word|words|text|label|load\w*|open(?:s|ed)?|clos(?:e|es|ed)|launch\w*|quits?|finish(?:es|ed)?|complet\w*|percent|100|done|ready|"
                       r"full|reach\w*|hits?|empty|bottom|end|last|no more|left(?! (?:the|a|my|for|to)\b)|out of|rows?|items?|lines?|entries|entry|cells?|files?|list|every|all|available|clickable|enabled|active|says|reads|see|spot|notice|error|result\w*|download\w*|upload\w*|export\w*|import\w*|install\w*)\b", re.I)
_OF = {   # what must be in the clause for each kind the model may name
    DISAPPEARS: r"\b(?:isn'?t|aren'?t|not|gone|go(?:es|ing)? away|disappear\w*|vanish\w*|no longer|isn't|not there|clos(?:e|es|ed)|hid\w*|stops? (?:showing|spinning)|leaves?|clear(?:s|ed)?|away|finish\w*)\b",
    APP: r"\b(?:load\w*|open(?:s|ed|ing)?|clos(?:e|es|ed|ing)|launch\w*|quits?|start(?:s|ed)? up|crash\w*|shuts?|up and running|ready|finish\w*|done)\b",
    COMPLETE: r"\b(?:finish\w*|complet\w*|done|100|percent|full|end\w*|ready|through|over|reach\w*|hits?)\b",
    CONTENT: r"\b(?:rows?|items?|lines?|entries|entry|cells?|files?|list|every\w*|all|end|bottom|last|no more|left(?! (?:the|a|my|for|to)\b)|out|run|empty|pages?|table|sheet|column|document|photos?|records?|names?|emails?|orders?|nothing|through)\b",
    ENABLED: r"\b(?:available|clickable|enabled|active|can be (?:pressed|clicked)|lights? up|stops? being gr[ea]y)\b"}

STRONG = r"(?:until|till|til|'til|unless|as long as|so long as|while)\b"   # an ending is meant, whatever comes after it
GOES = r"\b(?:gone|nowhere|go(?:es|ing)? away|disappear\w*|vanish\w*|no longer|clos(?:es|ed)|(?:isn'?t|is not|aren'?t|not) (?:\w+ ){0,2}(?:there|visible|showing|shown|on (?:the )?screen)|off the screen)\b"
FINISHES = r"\s+(?:(?:is|are|has|have|been|being|'s|gets?)\s+)*(?:finish(?:es|ed|ing)?|done|complet(?:es|ed|e|ing)|over|through|ended|ends)$"   # "the upload finishes"; "says finished" are words on the screen
COMES = r"\b(?:appear\w*|show(?:s|ed|ing)?(?: up)?|pop(?:s|ped)?(?: up)?|com(?:es|e|ing) up|turns? up)\b"

QUESTION = """Someone has some clicks repeated for them and says: "{said}"
What ends the repeating? Reply with one line of JSON: {{"ends": KIND, "what": "the words or thing to look for, if any"}}. KIND is one of:
PERSON: the speaker says so, asks, interrupts, comes back, has had enough; or it just goes on
APPEARS: a button, window, picture or message shows up on the screen
DISAPPEARS: something on the screen goes away
TEXT: certain words or a certain number can be read on the screen
ENABLED: a button can be pressed at last
APP: an app, page or window opens, closes or has loaded
COMPLETE: a progress bar, download or other task reaches its end
CONTENT: there are no more rows, items or pages, or the end of the document is reached
AMOUNT: a length of time or a number of times
VAGUE: something that can't be seen on a screen"""
_KINDS = {"PERSON": USER, "APPEARS": APPEARS, "DISAPPEARS": DISAPPEARS, "TEXT": TEXT, "ENABLED": ENABLED, "APP": APP, "COMPLETE": COMPLETE, "CONTENT": CONTENT, "AMOUNT": DURATION, "VAGUE": UNCLEAR}


# They will say when: "I'll tell you", "I will inform you when to finish", "wait for my word".
TELLS_RE = re.compile(r"\b(?:i|we)(?:'ll| will| shall)? (?:just |then |only |also )?(?:tell|inform|say|let you know|shout|call|holler|signal|give you|stop you|end it|be the one|want you to stop|go (?:ok(?:ay)?|stop|enough))\b|"
                      r"\b(?:wait for|on|at|till|until) my (?:\w+ )?(?:word|signal|call|command|say so|say|instructions?|orders?)\b", re.I)


def clause(said: str) -> str:
    """From the word that begins the ending to the end of the sentence; "" when there is none."""
    found = [m for m in CUE_RE.finditer(said)]
    strong = [m for m in found if re.match(r"(?:until|till|til|'til|unless)", m[0], re.I)]
    m = (strong or found or [None])[0]
    return said[m.start():].strip() if m else ""


def _spoken(what: str, said: str) -> bool:
    have = set(re.findall(r"[a-z0-9]+", said.lower()))
    want = re.findall(r"[a-z0-9]+", what.lower())
    return bool(want) and all(w in have for w in want)


def read(said: str, bounded: bool, ask) -> End | None:
    """bounded: a time or a count was already read from the sentence. None: nothing was said about an ending."""
    part = clause(said)
    if (m := TELLS_RE.search(said)) and not bounded:
        return End(USER, evidence=m[0])
    if not part:
        return End(USER, evidence="forever") if FOREVER_RE.search(said) and not bounded else None
    if bounded and not SCREEN_RE.search(part) and not SELF_RE.search(part):
        return None  # "stop after ten minutes": the amount is all there is to it
    m = re.search(r"\{.*?\}", ask(QUESTION.format(said=said.replace('"', "'"))), re.S)
    try:
        got = json.loads(m[0]) if m else {}
    except ValueError:
        got = {}
    kind = _KINDS.get(str(got.get("ends") or "").upper(), UNCLEAR)
    what = re.sub(r"^(?:the|that|a|an|this|some)\s+|\s+(?:button|window|dialog(?: box)?|message|text|word|words|icon|pop ?up|banner|screen|page|app)$", "", str(got.get("what") or "").strip(" .\"'"), flags=re.I)
    return check(said, part, kind, what, bounded)


def check(said: str, part: str, kind: str, what: str, bounded: bool) -> End | None:
    """The model's kind, held against the words."""
    strong = bool(re.match(r"(?:until|till|til|'til|unless|as long as|so long as|while)", part, re.I))
    theirs = bool(SELF_RE.search(part)) and not WITNESS_RE.search(part)
    if theirs:   # whatever the model made of the words after it, they are what the user will say or do
        return End(USER, evidence=part) if strong or FOREVER_RE.search(said) or kind == USER else None
    if kind == DURATION:
        return None if bounded else End(UNCLEAR, evidence=part)
    if kind == USER and not WITNESS_RE.search(part) and not FOREVER_RE.search(said):
        # Someone else, or nothing that can be seen: "till my boss is happy". Going on without an end needs a word from the user that they will end it.
        return End(UNCLEAR, evidence=part) if strong or re.search(r"\b(?:stop|end|finish|quit)\b", said, re.I) else None
    if kind == USER:
        if SCREEN_RE.search(part) and strong:
            return End(UNCLEAR, evidence=part)
        return End(USER, evidence=part) if strong or FOREVER_RE.search(said) else None
    if kind == UNCLEAR and what and _spoken(what, part) and not re.fullmatch(r"(?:it|that|something|anything|things?|some\w*)", what, re.I):
        # Called vague although it names what to look for, and the words say what becomes of it.
        words = re.search(r"\b(?:words?|text|says?|reads?|changes? to|switches to|turns to|becomes)\b", part, re.I)
        kind = TEXT if words else APPEARS if re.search(rf"{COMES}|\bopens?\b|\blaunches\b", part, re.I) else DISAPPEARS if re.search(rf"{GOES}|\bquits?\b", part, re.I) else UNCLEAR
    if kind == UNCLEAR:
        return End(UNCLEAR, evidence=part) if strong or re.search(r"\b(?:stop|end|finish|quit)\b", said, re.I) else None
    if kind == TEXT and re.search(r"\b(?:appear|pop|show|come)", part, re.I) and not re.search(r"\b(?:words?|text|says?|reads?|written|number)\b", part, re.I):
        kind = APPEARS
    # Coming and going are opposites, so there the words decide, not the model.
    goes, comes = re.search(GOES, part, re.I), re.search(COMES, part, re.I)
    if kind in (APPEARS, TEXT) and goes and not comes:
        kind = DISAPPEARS
    elif kind == DISAPPEARS and comes and not goes:
        kind = APPEARS
    if kind in (APPEARS, DISAPPEARS, TEXT) and not re.search(r"\b(?:window|dialog|button|message|words?|text|menu|icon|sign|banner|page|tab)\b", part, re.I) and \
            (m := re.search(r"(?:until|till|til|when|once|if|as soon as) ((?:\w+ ){1,3}?)(opens?|launches|quits?|closes|has (?:opened|closed|quit))\b", part, re.I)):
        kind, what = APP, re.sub(r"^(?:the|my)\s+", "", m[1].strip(), flags=re.I)
    if kind == TEXT and (m := re.search(r"\b(?:changes?|switches|turns) to (.+)$|\bbecomes (.+)$", part, re.I)):
        what = (m[1] or m[2]).strip(" .!?")
    if kind == TEXT:
        what = re.sub(r"^(?:the )?(?:words?|text|message|phrase)\s+", "", what, flags=re.I)
    if kind in NAMED:
        what = re.sub(rf"\s*(?:\b(?:button|window|dialog(?: box)?|message|icon|pop ?up|banner|screen|sign)\b\s*)?\b(?:is|are|has|have)?\s*(?:{GOES}|{COMES}).*$", "", what, flags=re.I).strip()
    fits = SCREEN_RE.search(part) and (kind not in _OF or re.search(_OF[kind], part, re.I))
    if not fits or kind in NAMED and not _spoken(what, part):
        return End(UNCLEAR, evidence=part)
    change = ""
    if kind == APP:
        change = "closes" if re.search(r"\b(?:clos|quit|shut|crash|exit)\w*", part, re.I) else "opens" if re.search(r"\b(?:open|launch|start|come)\w*", part, re.I) and not re.search(r"\bload", part, re.I) else "loaded"
        what = what if _spoken(what, part) else ""
        if change != "loaded" and not what:
            return End(UNCLEAR, evidence=part)
    return End(kind, what=what if kind in NAMED | {APP} else "", change=change, evidence=part)
