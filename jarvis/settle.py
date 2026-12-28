"""People change their minds halfway through a sentence: "text Mom I'll be late, wait, don't send it". What counts is what they
settled on, so that is worked out from the whole sentence before anything looks for a command in it.

deterministic: whether to look (revised), whether the answer may be used (only words that were said), whether a message still needs a
yes (risky)    model: what they settled on (SYSTEM, SHOWN)    trainable later: the same question, from corrected requests
The words that make it look are grammar ("wait", "actually", "don't", "instead"); they never decide anything themselves."""

import re
from dataclasses import dataclass

# Anywhere in the sentence, also inside what would be taken for the message. A sentence that only begins with "don't" is a plain
# refusal (jarvis/intent.py); one that only begins with "no," or "sorry" answers something.
TURN = (r"(?:no,? )?wait|hold on|actually|scratch that|never ?mind|forget (?:it|that|about (?:it|that))|on second thoughts?|i meant|i mean|sorry|my bad|oops|"
        r"correction|or rather|instead|rather|not (?:to )?\w+,|no(?=[,.! ]+(?:to|not|it'?s|make|text|send|tell|message|call|open|close|play|type|the|my|don'?t|do not|leave|[A-Z]))|"
        r"(?:don'?t|do not|stop|cancel|leave|hold off)\b")
_FIGURE = r"(?:\d[\d.,:]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
# One figure taken back for another, "60, no 65": "no 65" was written into a sheet (2026-12-23). "There are no 65 seats" has only one.
REVISED_RE = re.compile(r"(?<=\w)[\s,.;:!?\u2014-]+(?:" + TURN + r")\b|\b" + _FIGURE + r"\s*,?\s+no\b,?\s+" + _FIGURE + r"\b", re.I)
STARTS_OFF_RE = re.compile(r"^\W*(?:never ?mind|forget (?:it|that|about (?:it|that))|scratch that|leave it|cancel that|actually)\b[\s,.;:!]+(?=\w)", re.I)
# Still in the words to be sent after all that: one yes before it goes out.
TALKS_ABOUT_SENDING_RE = re.compile(r"\b(?:don'?t|do not|stop|cancel|never ?mind|scratch that|forget (?:it|that)|hold off)\b(?=[^.!?]{0,40}\b(?:send|sent|text|message|tell|deliver|it|that|anything)\b|\W*$)"
                                    r"|\b(?:wait|actually|scratch that|never ?mind|i meant|on second thoughts?|send (?:it|that|this) to)\b", re.I)

SYSTEM = """Someone speaks to Jarvis, an assistant on their Mac. You say whether they changed their mind halfway through the sentence.
Reply on one line, starting with one word:
KEEP - they didn't. Words like "don't", "wait", "sorry" or "cancel" belong to what they want sent, typed, played or looked up.
OFF - they call it off: in the end nothing is to be done or sent.
NOW: and the request as it stands at the end - they replaced a part (a name, a time, a thing, the words). Leave out what they took back, keep the rest, the verb too, use only their words.
ASK - it says two opposite things, or it can't be told what they want."""
# Other people, other things than in any test. As a conversation: shown as a list, the model wrote the list on.
SHOWN = (
    ("remind me at noon to buy milk, no, at one", "NOW: remind me at one to buy milk"),
    ("email Tara the notes, hmm, don't send them", "OFF"),
    ("tell Neha don't be late", "KEEP"),
    ("text Rohan we won, hang on, that was for Meera", "NOW: text Meera we won"),
    ("tell Sam sorry I missed your call", "KEEP"),
    ("message Neha I'm home, cancel that", "OFF"),
    ("ask Tara if he told her don't send it", "KEEP"),
    ("move the folder to the desktop, actually leave it where it is", "OFF"),
    ("play jazz, no, rock", "NOW: play rock"),
    ("start the washer, actually no, the dryer", "NOW: start the dryer"),
    ("Hide Word, actually no, Excel.", "NOW: Hide Excel"),
    ("forget that, what's the weather", "NOW: what's the weather"),
    ("let Sam know that actually the show is tomorrow", "KEEP"),
    ("text Neha never mind, it's fixed", "KEEP"),
    ("mute it and don't mute it", "ASK"),
    ("write to Tara happy birthday, but don't send it yet", "NOW: write to Tara happy birthday but don't send it"),
    ("pause the film instead", "KEEP"),
    # A bare number or word takes the place of its own kind, not of the number nearest to it.
    ("put milk 40 on the list on page 2, hmm, 50", "NOW: put milk 50 on the list on page 2"),
    ("ask Neha no, sorry, ask her perhaps", "NOW: ask Neha perhaps"),
)


@dataclass
class Settled:
    kind: str            # "same", "changed", "none", "unclear" or "unread"
    text: str            # the request to carry out


# "Stop", "don't", "cancel", "leave" take something back only as an order of their own. After a subject, an auxiliary, "to", a
# negation, a condition or a word that quotes ("why did you stop", "tell him to stop", "until I say stop", "type stop", "don't stop")
# they are part of the sentence's own meaning. "And why did you stop?" was asked about as a changed mind (2026-12-20 23:36).
ORDER_TURN_RE = re.compile(r"(?:don'?t|do not|stop|cancel|leave|hold off)$", re.I)
GOVERNED = frozenset("i you he she we they it who to not never don't do did does didn't doesn't will would could should can can't won't "
                     "might must may if when until till unless before after once whether why say says said type write dictate word "
                     "called saying please".split())
QUESTION_RE = re.compile(r"^\W*(?:(?:and|so|but|okay|ok|then|jarvis)[\s,]+)*(?:why|how|what|who|when|where|which|did|do|does|is|are|was|were|"
                         r"would|could|can|will|should|have|has)\b.*\?\W*$", re.I | re.S)
# Words that only stop or turn: with nothing else before the turn, it takes back the previous request, not part of this sentence.
# "No, I meant Calculator." after "Open Calendar." was asked about as an unclear change of mind (2026-12-22).
ONLY_STOPPING = frozenset("stop wait cancel no please jarvis okay ok now that it don't leave hold off on sorry actually oops my bad hmm uh um "
                          "oh well hey".split())


def takes_back(said: str, m: re.Match) -> bool:
    """The turn word found by REVISED_RE has something before it to take back."""
    before = _words(said[:m.start()])
    if not set(before) - ONLY_STOPPING:
        return False  # "Stop, stop.": nothing was asked for, it is all stopping
    if ORDER_TURN_RE.search(m[0].strip()):
        if before[-1] in GOVERNED or QUESTION_RE.match(said):
            return False
    return True


def revised(said: str) -> bool:
    """Whether the sentence has the grammar of a changed mind in it, wherever it stands."""
    # Only a turn with something before it in the sentence. One the sentence begins with ("Actually I don't need the calendar, shut
    # it.") is about what was asked before: read whole, with the conversation, by the model (it was settled as "nothing to do", 2026-12-22).
    return any(takes_back(said, m) for m in REVISED_RE.finditer(said))


def calls_off(said: str) -> bool:
    """Something stands behind the turn that can call it off. "Close Claude, sorry." and "Actually, remove the email." take nothing back."""
    last = None
    for last in REVISED_RE.finditer(said):
        pass
    if last and re.fullmatch(r"\W*(?:please )?(?:tell|text|message|send|ask|let|write to|ping) \w+", said[:last.start()], re.I) and not re.search(r"[,.;:!?]", last[0]):
        return False  # "Tell Vivaan never mind what I said": nothing stands before it to call off, so it is the message
    return bool(last) and not (re.search(r"\b(?:sorry|my bad|oops)$", last[0], re.I) and not _words(said[last.end():]))


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower().replace("\u2019", "'"))


GLUE = frozenset("a an the to of and but it that this my me at for in on with please is not don't do yet".split())


def _called_off(said: str, kept: str) -> bool:
    """Only the end of the sentence was dropped and nothing came in its place, and that end says not to: it was the calling off."""
    a, b = _words(said), _words(kept)
    return len(b) < len(a) and a[:len(b)] == b and bool(re.search(r"\b(?:don'?t|do not|cancel|stop|leave it|never ?mind|forget)\b", " ".join(a[len(b):])))


def read(said: str, reply: str) -> Settled:
    """The model's answer, used only when every word in it was said; anything else is unclear and gets asked about."""
    m = re.match(r"\W*(KEEP|OFF|ASK|NOW)\b[:\s]*(.*)", reply.strip())
    if not m:
        return Settled("unread", said)  # goes on as it is, and anything that leaves the Mac needs a yes
    if m[1] == "OFF" and not calls_off(said):
        return Settled("unread", said)
    if m[1] != "NOW":
        return Settled({"KEEP": "same", "OFF": "none", "ASK": "unclear"}[m[1]], said)
    line = m[2].strip().strip('"').strip()
    if re.fullmatch(r"(?:just )?(?:keep|leave) (?:(?:it|that|this|them|him|her)(?: \w+)?|.{1,30} (?:open|on|running|there|alone|as it is))[.!]?", line, re.I):
        return Settled("none", said)  # what is left is to leave things as they are
    if not line or set(_words(line)) - set(_words(said)) - GLUE:
        return Settled("unclear", said)
    # A change of mind takes something back. Only small words gone, or only the "sorry": nothing was taken back.
    gone = [w for w in _words(said) if w not in _words(line)]
    if _words(line) == _words(said) or not set(gone) - GLUE - {"i", "i'm", "he", "she", "we", "they", "you", "sorry", "actually"} and "no" not in _words(said):
        return Settled("same", said)
    return Settled("none", said) if _called_off(said, line) else Settled("changed", line[:1].upper() + line[1:])


def messages(said: str) -> list[dict]:
    turns = [m for q, a in SHOWN for m in ({"role": "user", "content": q}, {"role": "assistant", "content": a})]
    return [{"role": "system", "content": SYSTEM}, *turns, {"role": "user", "content": said}]


def both_ways(said: str) -> bool:
    """ "Open Maps and don't open Maps", "close Notes but keep Notes open": the same thing wanted and not wanted."""
    if k := re.match(r"(?:close|quit|delete|stop|remove|turn off)\s+(.+?)[\s,]+(?:and|but)\s+(?:keep|leave)\s+(.+?)(?:\s+(?:open|on|running|there|as it is))?[.!]?$", said, re.I):
        return bool(_words(k[2])) and set(_words(k[2])) - GLUE == set(_words(k[1])) - GLUE
    m = re.match(r"(.+?)[\s,]+(?:and|but)\s+(?:don'?t|do not)\s+(.+)", said.replace("\u2019", "'"), re.I)
    return bool(m) and bool(_words(m[2])) and set(_words(m[2])) - GLUE <= set(_words(m[1])) and bool(set(_words(m[2])) - GLUE)


def settle(said: str, ask) -> Settled:
    """ask(messages) is the model."""
    if both_ways(said):
        return Settled("unclear", said)
    return read(said, ask(messages(said)))


def risky(said: str) -> bool:
    """Whether words about sending, or a change of mind, still stand in the request: a message then needs a yes."""
    return bool(TALKS_ABOUT_SENDING_RE.search(said))
