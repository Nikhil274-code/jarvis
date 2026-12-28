"""Changing what was shown by saying so: "leave out the last click", "wait a bit longer there", "no, put that back". The model says which change to
which step, from the list of the steps; a number or an order said by the user ("the second step") is read by code and wins. Only the steps named
are touched, and what it was before is kept by the caller."""

import json
import re

from jarvis.demo import steps as st

OPS = ("remove", "only", "from", "until", "longer", "shorter", "redo", "rows", "same", "wait", "none")
LONGER = 1.5         # seconds more when no number was said
PAUSE_KEPT = 0.15    # what is left of a pause that is shortened

QUESTION = """These steps were shown to an assistant, to be repeated:
{steps}
{at}The person now says: "{said}"
Which change to the steps do they want? Reply with one line of JSON: {{"op": OP, "steps": [numbers of the steps meant]}}. OP is one of:
remove: leave those steps out
only: play only those steps and none of the others
from: begin at that step
until: end after that step
longer: wait longer at that step
shorter: wait less, or no pause, at that step
redo: that step should be done differently; they will show it again, or it was the wrong button
rows: use the next row or item each time
same: use the same row or item each time
none: no change to the steps
Example: "everything but the typing" {{"op": "remove", "steps": [the step that types]}}"""

_ORDER = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)}
_STEP = r"(?:steps?|parts?|bits?|clicks?|actions?|moves?|keys?|press(?:es)?|stages?)"
# A sentence that may be about single steps; the wide net before the question is asked.
ABOUT_RE = re.compile(rf"\b(?:{_STEP}|{'|'.join(_ORDER)}|last|except|besides|apart from|without|but not|skip|leave (?:out|off)|drop|remove|take (?:out|off)|cut|omit|ignore|only|just the|where i|when i|wrong|instead|"
                      r"other button|longer|wait|slower there|pause|there|rows?|items?|cells?|lines?|entry|entries|differently|minus|afresh|bother|needs?|don'?t (?:do|click|press|type)|not the|from the|start (?:at|from|with)|begin (?:at|from|with)|up to|as far as)\b", re.I)
UNDO_RE = re.compile(r"\b(?:undo|put (?:it|that|them|those|the \w+(?: \w+)?) back|(?:bring|put|get) (?:the )?\w+(?: \w+)? back|keep (?:it|that|them) in|go back to (?:how|what|the way) it was|back (?:in|again)|as it was|revert|restore|take that back|never ?mind (?:that|the change)|"
                     r"forget (?:that|the) change|the (?:old|earlier|previous|original) (?:version|one|way))\b", re.I)


DROPS_RE = re.compile(r"\b(?:except|besides|apart from|other than|without|minus|but not|skip\w*|leave (?:out|off|that|the)|leaving out|drop\w*|remove|omit|take (?:out|off)|cut|ignore|don'?t|do not|bother|no need|get rid|forget|lose|not the|everything but|all but|scrap|ditch|bin|lose|kill|chuck|minus|pointless|by (?:mistake|accident)|accidentally|unnecessary|not needed|(?:don'?t|do not|didn'?t) need|shouldn'?t|out of it|(?:isn'?t|not) (?:needed|necessary))\b", re.I)


def _speaks_of(said: str, meant: list[dict], demo, at) -> bool:
    """The step is there in their words: "there" and "that step" for the one it is at, the name of what is pressed, or what is typed."""
    have = set(re.findall(r"[a-z0-9]+", said.lower()))
    if have & {"there", "here"} or re.search(rf"\b(?:this|that|the|where|when) (?:\w+ )?(?:{_STEP}|i)\b", said, re.I) and (at or have & {"where", "when", "click", "typing", "clicking", "press", "pressing", "part", "step", "bit"}):
        return True
    for s in meant:
        kind = {"type": {"typing", "type", "typed", "text"}, "scroll": {"scroll", "scrolling"}, "keys": {"key", "press"}, "drag": {"drag", "dragging"}, "click": {"click", "button"}}.get(s["do"], set())
        if have & kind or have & {w for w in re.findall(r"[a-z0-9]{2,}", st.words(s, demo).lower()) if w not in ("click", "type", "press", "the", "on", "in", "spot", "for", "hold")}:
            return True
    return False


def listed(demo: dict) -> list[dict]:
    """The steps as the user counts them."""
    return [s for s in st.steps(demo["events"]) if s["do"] not in ("move",)]


def tag(demo: dict) -> dict:
    """Each step remembers which one it was when it was shown, so that "step four" stays step four after another was left out."""
    if any("o" in e for e in demo["events"]):
        return demo
    events = [dict(e) for e in demo["events"]]
    for i, s in enumerate(listed(demo), 1):
        for e in events[s["from"]:s["to"]]:
            e["o"] = i
    return {**demo, "events": events}


def _where(demo, k: int) -> int | None:
    """Where the step shown as the k-th is now."""
    was = [demo["events"][s["from"]].get("o") for s in listed(demo)]
    if any(was):
        return was.index(k) + 1 if k in was else None
    return k if 1 <= k <= len(was) else None


_KINDS = {"click": ("click", "drag", "hold"), "press": ("keys", "holdkeys"), "key": ("keys", "holdkeys")}


def numbers(said: str, demo) -> list[int]:
    """The steps meant by number or order: "step 3", "the second one", "the last two", "the final click"."""
    from jarvis.demo.amounts import digits
    steps = listed(demo)
    n = len(steps)
    s = digits(re.sub(r"[^a-z0-9' ]+", " ", said.lower()))
    if m := re.search(rf"\blast (\d+)(?: {_STEP})?\b", s):
        return list(range(max(1, n - int(m[1]) + 1), n + 1))
    if m := re.search(rf"\bfirst (\d+)(?: {_STEP})?\b", s):
        return list(range(1, min(n, int(m[1])) + 1))
    found = []
    if m := re.search(r"\b(?:steps?|number) (?:number )?(\d+)(?: (?:to|through|till) (\d+))?((?: (?:and )?\d+)*)", s):
        found = list(range(int(m[1]), int(m[2]) + 1)) if m[2] else [int(m[1])]
        found += [int(x) for x in re.findall(r"\d+", m[3])]
    found += [int(x) for x in re.findall(r"\b(\d+)(?:st|nd|rd|th)\b", s)]
    out = []
    for w, i in [*_ORDER.items(), ("last", -1), ("final", -1)]:
        for m in re.finditer(rf"\b{w}\b", s):
            after = s[m.end():]
            if w == "second" and re.search(r"\b(?:1|a|one|\d+) $", s[:m.start()]) or re.match(r" (?:rows?|items?|lines?|cells?|times?|rounds?|go|change|word|thing you)\b", after) or re.match(r"s\b", after):
                continue
            if w in ("last", "final") and re.search(r"\bat $", s[:m.start()]):
                continue
            kind = re.match(r" (?:\w+ )?(click|press|key)", after)
            of = [j for j, x in enumerate(steps, 1) if x["do"] in _KINDS[kind[1]]] if kind else None
            if of:
                out += [of[i if i < 0 else i - 1]] if i <= len(of) else []
            elif i in (1, -1):
                out.append(1 if i == 1 else n)
            else:
                found.append(i)
    if re.search(r"\b(?:second to last|last but 1|last but one|next to last|2nd last)\b", said.lower() + s):
        return [n - 1]
    out = [w for i in found if (w := _where(demo, i))] + out
    return [i for i in dict.fromkeys(out) if 1 <= i <= n]


def mentions(said: str, demo) -> list[int]:
    """The steps meant by what they are: "the tab", "the typing", "new entry". A label that is an ordinary word too ("Next", "Done") doesn't count
    where it is one: "the next row", "when you're done"."""
    s, out = " " + " ".join(re.findall(r"[a-z0-9']+", said.lower())) + " ", []
    steps = listed(demo)
    typed = [i for i, x in enumerate(steps, 1) if x["do"] == "type"]
    for i, x in enumerate(steps, 1):
        if x["do"] == "type":
            name = x["text"].strip().lower()
        elif x["do"] in ("keys", "holdkeys"):
            name = st.key_words(x["keys"]).lower()
        else:
            name = ((x["e"].get("a") or {}).get("label") or "").lower()
        name = " ".join(re.findall(r"[a-z0-9']+", name))
        for m in re.finditer(rf" {re.escape(name)}(?= )", s) if len(name) > 1 else ():
            before, after = s[:m.start()], s[m.end():]
            if name == "next" and (re.match(r" (?!step |button |click |and |or |on |onwards |instead |as |too |one is |bit |gets |is |out |to |back |from |$)\w", after) or re.search(r"\b(?:do|comes|what's) $", before + " ") and not DROPS_RE.search(before)):
                continue
            if name == "done" and re.search(r"(?:'re|'m|'s|\b(?:are|is|am|be|been|have|has|not|all|well|get|gets|being))$", before):
                continue
            out.append(i)
            break
    if re.search(r" (?:typing|typed|text|writing) ", s) and len(typed) == 1:
        out.append(typed[0])
    return sorted(set(out))


ROWS_RE = re.compile(r"\b(?:next|new|another|following|different)\b(?: \w+){1,5} (?:each|every|per)\b|\b(?:next|new|another|following|different) (?:row|line|item|entry|record|cell|file)\b.*\b(?:time|round|go|always)\b|"
                     r"\b(?:down|along) (?:a|one|1) (?:row|line|item|cell)\b|\b(?:every|each) (?:row|line|item|entry|record|cell)\b|\bmov\w* down (?:one|1|a)\b|\b(?:row|line|item) by (?:row|line|item)\b", re.I)
SAME_RE = re.compile(r"\bsame (?:row|line|item|entry|record|cell)\b|\bstay on (?:this|that|the) (?:\w+ )?(?:row|line|item|cell)\b", re.I)
_REDO = re.compile(r"\b(?:let me|i'?ll|i will|i want to|i'?d (?:like to|rather)|i (?:also )?(?:want|need) to|can i|wants?|needs?)\b.*\b(?:show|redo|do(?:ing)?)\b.*\b(?:again|over|afresh|anew|differently|properly|you|once more|it)\b|\bredo\b|\bdifferently\b|\bwrong (?:button|one|key|thing)\b|"
                   r"\bother button\b|\b(?:do|doing|show) (?:\w+ )?(?:over|afresh)\b", re.I)
_LESS = re.compile(r"\b(?:don'?t|do not|no need to|needn'?t) (?:wait|pause|linger|hang)\b|\b(?:not|n't) (?:\w+ ){0,3}so (?:long|much)\b|\b(?:less|shorter|no|smaller|remove the|without the) (?:of a )?(?:wait\w*|paus\w*|gap|delay|time)\b|\b(?:wait|pause) (?:less|not so long)\b|\bshorter\b", re.I)
_MORE = re.compile(r"\b(?:longer|linger|hang (?:about|on|around)|wait|pause|more time|extra time|slow(?:er| down))\b", re.I)
_UNTIL = re.compile(r"\b(?:stop|end|finish|quit|halt)\w*\b(?! again)|\b(?:up to|as far as|no further than|until|till)\b", re.I)
_FROM = re.compile(r"\b(?:start|begin|commence|pick (?:it )?up)\w*\b|\bfrom\b.*\b(?:on|onwards?|down)\b|\bonwards?\b", re.I)
_ONLY = re.compile(r"\b(?:only|just|nothing but)\b", re.I)


def direct(said: str, demo: dict, last: str = "") -> dict | None:
    """The change, when both the step and what is to happen to it are said outright: then there is nothing for a model to make out.
    last: the change before this one, for "and the last one as well"."""
    if SAME_RE.search(said) or ROWS_RE.search(said):
        return {"op": "same" if SAME_RE.search(said) else "rows", "steps": []}
    s = said
    if m := re.search(r".*\b(?:sorry|no wait|wait no|i mean|scratch that)\b", s, re.I):  # what they ended on
        after = re.sub(r"\bnot (?:the )?(?:step )?\w+\b,?", "", s[m.end():])
        if re.search(r"\d", after) or numbers(after, demo) or mentions(after, demo):
            s = f"{m[0] if (m := DROPS_RE.search(s)) else ''} {after}"
    kept = re.sub(r",?\s*\b(?:and )?not (?:from |at |with |after )?(?:the )?\w+(?: \w+){0,3}\W*$", "", s, flags=re.I)
    if kept != s and not DROPS_RE.search(kept) and (numbers(kept, demo) or mentions(kept, demo)):
        s = kept  # "from the milk, not from new entry"
    # The step is in the part that says what to do with it: "begin from the tab, the first two are done", "only up to next, leave Done to me".
    for part in re.split(r"[,;]|\bbut\b|\bbecause\b|\bsince\b", s) if _FROM.search(s) or _UNTIL.search(s) else ():
        if (_FROM.search(part) or _UNTIL.search(part)) and (numbers(part, demo) or mentions(part, demo)):
            s = part
            break
    steps = (mentions(s, demo) if re.search(r"\bfirst \d* ?\w* ?(?:are|is) ", s, re.I) else []) or numbers(s, demo) or mentions(s, demo)
    bare = not steps
    if not steps and DROPS_RE.search(s):  # "remove 3 and 4"
        from jarvis.demo.amounts import digits
        steps = [w for x in re.findall(r"(?<![\w.])(?<!next )(?<!this )(?<!that )(?<!the )(?<!last )(?<!other )(?<!another )(?<!new )(\d+)(?=\W*(?:$|,|and\b|or\b|please\b|too\b))", digits(s.lower())) if (w := _where(demo, int(x)))]
    if not steps:
        return None
    if bare:  # a number that isn't called a step counts only for "remove 3 and 4"
        return {"op": "remove", "steps": steps} if re.search(rf"{DROPS_RE.pattern}\W+(?:number |the )?\w+\W*(?:$|,|and\b|or\b|please\b|too\b)", s, re.I) else None
    first = lambda r: (m.start() if (m := r.search(s)) else None)
    if _REDO.search(s) and not re.search(r"\b(?:skip|leave|drop|remove)\b", s, re.I):
        return {"op": "redo", "steps": steps[:1]}
    if _LESS.search(s):
        return {"op": "shorter", "steps": steps}
    if _MORE.search(s) and not re.match(r"\W*(?:no )?wait\b\W*(?:no\b|,)", s, re.I):
        return {"op": "longer", "steps": steps}
    if first(_UNTIL) is not None and not re.search(r"\bdon'?t (?:stop|end|finish)\b", s, re.I) and not re.search(r"\b(?:appears?|shows?|says|opens?|closes?|disappears?|gone|loads?|loaded|times|rounds?|minutes?|seconds?|hours?)\b|\bat the end\b", s, re.I):
        early = re.search(r"\bbefore\b", s[first(_UNTIL):], re.I)
        k = max(steps) - 1 if early else max(steps)
        return {"op": "until", "steps": [k]} if k else None
    if DROPS_RE.search(s) and re.search(r",|\band\b", s):  # "the typing, the first click and Done"
        steps = sorted({*steps, *mentions(s, demo)})
    if DROPS_RE.search(s) or re.match(r"\W*(?:and |or |also )?no (?!wait\b|i\b|that\b|it\b)", s, re.I):
        return {"op": "remove", "steps": steps}
    if first(_FROM) is not None:
        return {"op": "from", "steps": [min(steps)]}
    if _ONLY.search(s):
        return {"op": "only", "steps": steps}
    if last in ("remove", "longer", "shorter") and re.match(r"\W*(?:and|or|also|plus|same (?:for|with)|then|the)\b", s, re.I) and len(s.split()) <= 9:
        return {"op": last, "steps": steps}
    return None


def read(said: str, demo: dict, at: int | None, ask, last: str = "") -> dict | None:
    """{"op", "steps"} or None when no step is meant. at: the step it is at now, for "there" and "that step"."""
    if e := direct(said, demo, last):
        return e
    steps = listed(demo)
    n = len(steps)
    lines = "\n".join(f"{i}. {st.words(s, demo)}" + (f" (after a pause of {p:.0f} seconds)" if (p := _pause(demo, s)) >= 2 else "") for i, s in enumerate(steps, 1))
    reply = ask(QUESTION.format(steps=lines, said=said.replace('"', "'"), at=f"It is at step {at} now.\n" if at else ""))
    m = re.search(r"\{.*?\}", reply, re.S)
    try:
        got = json.loads(m[0]) if m else {}
    except ValueError:
        got = {}
    op = got.get("op") if got.get("op") in OPS else "none"
    meant = [int(i) for i in got.get("steps") or [] if isinstance(i, (int, float)) and 1 <= i <= n]
    if counted := numbers(said, demo):
        meant = counted
    if op in ("rows", "same"):
        return {"op": op, "steps": []} if re.search(r"\b(?:rows?|items?|lines?|entry|entries|cells?|next|same|each|every|one)\b", said, re.I) else None
    begins = re.search(r"\b(?:start|begin\w*|go|run|pick (?:it )?up|play|do it)(?: \w+){0,3} (?:from|at|with)\b", said, re.I)
    if op == "none" and counted:  # it named the step, and the words say what about it
        op = "from" if begins else "remove" if DROPS_RE.search(said) else "none"
    # What the user didn't speak of isn't changed: without the step's number, its words or a "there", the model made it up.
    if op != "none" and not counted and not _speaks_of(said, [steps[i - 1] for i in meant], demo, at):
        return None
    if op in ("longer", "shorter") and not re.search(r"\b(?:wait\w*|paus\w*|longer|shorter|linger|rush|slow(?:er|ly)?|time|quicker|faster)\b", said, re.I):
        return None
    if op in ("longer", "shorter") and not counted and re.search(r"\b(?:rounds?|times|between|total|speed|overall|altogether)\b", said, re.I):
        return None  # about the playing as a whole
    if op == "none" or not meant:
        if op in ("longer", "shorter", "redo", "remove") and at:
            meant = [at]
        else:
            return {"op": op, "steps": []} if op != "none" else None
    # The model mixes up "only", "from" and "remove"; the words for them are few.
    keeps = re.search(r"\b(?:only|just)\b", said, re.I) and not re.search(r"\b(?:just|only) (?:leave|skip|drop|remove|not|don'?t|take|forget|ignore|without|cut)\b", said, re.I)
    drops = DROPS_RE.search(said)
    if op == "only" and drops and not keeps:
        op = "remove"
    if op == "remove" and keeps and not drops:
        op = "only"
    if op == "remove" and not drops and begins:
        op = "from"
    if op in ("remove", "only") and len(meant) == n and n > 1:
        return {"op": "none", "steps": []}
    return {"op": op, "steps": sorted(set(meant))}


def _pause(demo, step) -> float:
    a = step["from"]
    first = next((e for e in demo["events"][a:step["to"]] if e["k"] != "move"), demo["events"][a])
    before = next((e for e in reversed(demo["events"][:a]) if e["k"] != "move"), None)
    return first["t"] - before["t"] if before else 0.0


def apply(demo: dict, op: str, steps: list[int], seconds: float | None = None) -> dict:
    """A new demonstration with that change; the given one stays as it was."""
    from jarvis.demo.session import cut
    now, n = listed(demo), len(listed(demo))
    if op in ("only", "from", "until", "remove"):
        out = {"only": [i for i in range(1, n + 1) if i not in steps], "from": list(range(1, min(steps))), "until": list(range(max(steps) + 1, n + 1)), "remove": steps}[op]
        for i in sorted(out, reverse=True):
            demo = cut(demo, now[i - 1])  # as they were counted before the first was taken out: two texts with nothing left between them would count as one
        return demo
    if op == "wait":  # after that step: the playing looks for a loaded page anyway, and this gives it a moment more
        if max(steps) == n:
            return {**demo, "seconds": demo["seconds"] + (seconds or LONGER)}
        op, steps = "longer", [max(steps) + 1]
    if op in ("longer", "shorter"):
        events = [dict(e) for e in demo["events"]]
        for i in steps:
            a, had = now[i - 1]["from"], _pause(demo, now[i - 1])
            add = (seconds or LONGER) if op == "longer" else -max(0.0, min(had, seconds or had) - PAUSE_KEPT)
            if a == 0:  # nothing comes before the first step of a round: the wait goes after it
                a = now[i - 1]["to"]
            for e in events[a:]:
                e["t"] = round(e["t"] + add, 5)
        if any(b["t"] < a["t"] for a, b in zip(events, events[1:])):  # mouse positions on the way that would now come before the step ahead of them
            last = 0.0
            for e in events:
                e["t"] = last = max(last, e["t"])
        return {**demo, "events": events, "seconds": events[-1]["t"]}
    raise ValueError(op)
