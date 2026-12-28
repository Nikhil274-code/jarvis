"""Spoken key sequences, mostly for games, turned into hold_keys steps (jarvis/tools/hold.py):
"hold W for 2 seconds, then press E once, then same" -> steps "w 2, e", repeat 2.

The words are first boiled down (numbers to digits; times, counts and intervals to tokens), then cut into clauses.
Each clause has to be understood completely, or the whole request is left to the model: "hold on a second" or
"press Submit" must never press a key.
"""

import re

from jarvis.brain.base import ToolCall

ONES = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
                                   "fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: n * 10 for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
UNITS = {"ms": .001, "millisecond": .001, "s": 1, "sec": 1, "second": 1, "min": 60, "minute": 60, "hr": 3600, "hour": 3600}
HEARD_AS = {"queue": "q", "cue": "q", "ex": "x", "tea": "t", "see": "c", "sea": "c", "bee": "b", "dee": "d", "gee": "g",
            "jay": "j", "kay": "k", "el": "l", "em": "m", "en": "n", "ess": "s", "eff": "f", "ee": "e"}
KEEP_MEANS_HOLD = {"w", "a", "s", "d", "shift", "ctrl"}  # "keep pressing W" is walking; other keys are pressed again and again
MAX_STEPS = 500

FILLER_RE = re.compile(r"\b(?:please|um+|uh+|like|just|okay|ok|so|bro|basically|also|first(?:ly)?|finally|lastly|(?:real(?:ly)? )?quick(?:ly)?|now|"
                       r"can you|could you|would you|will you|i (?:want|need) you to|i want to|go ahead and|for me|in (?:the|my) game)\b")
_N = r"\d+(?:\.\d+)?"
_UNIT = r"(?:milliseconds?|ms|seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"
_SPAN = rf"(?:{_N} ?{_UNIT}|{_N}s\b)"
SPAN_RE = re.compile(rf"(?:\b(?P<lead>for|in|after|every|each|within)\s+)?(?:(?:about|around|roughly|exactly|the next|another|at least|a total of)\s+)*"
                     rf"(?P<span>{_SPAN}(?:\s+(?:and\s+)?{_SPAN})*)(?P<later>\s+later\b)?")
FOREVER_RE = re.compile(r"\b(?:until (?:i|you)(?:'m| am)? (?:say|tell you|told|ask you|stop)(?: to)?(?: stop)?(?: it)?|till i say stop|forever|non-?stop|endlessly|"
                        r"infinitely|indefinitely|continuously|constantly|on (?:a )?(?:loop|repeat)|in a loop|over and over(?: again)?|repeatedly)\b")
TOKEN_RE = re.compile(r"<([a-z])(\d+)>")
VERB = r"(?:press|push|hold|tap|hit|click|release|let go|wait|pause|walk|run|move|sprint|jump|strafe|repeat|do|loop|keep|start|double|right click|left click|again|same|the same)"
SPLIT_RE = re.compile(r"\s*(?:[,;.:!?]|\b(?:and then|then|after that|afterwards?|followed by|next)\b)+\s*(?:and\s+)?")
AND_RE = re.compile(rf"(?<=>)\s+and\s+|(?<!\bpress)(?<!\bpressing)\s+and\s+(?={VERB}(?:ing)?\b)")
LEAD_RE = re.compile(r"^(?:(?P<keep>keep|start|continue|begin)(?: on)?\s+|(?:and|to|by|try|you)\s+)+")
HOLD_RE = re.compile(r"^(?:press(?:ing)? and )?hold(?:ing)?\b(?: down(?! arrow\b(?! (?:up|down|left|right)\b))(?= .))?(?: on to)?\s*(?P<keys>.*)$")
PRESS_RE = re.compile(r"^(?P<verb>press|push|hit|hitt|tap|tapp)(?:ing)?\b(?: down(?! arrow\b(?! (?:up|down|left|right)\b))(?= .))?(?: on)?\s*(?P<keys>.*)$")
HELD_RE = re.compile(r"^(?P<keys>.+?) (?:pressed(?: down)?|held(?: down)?|down)$")
UP_RE = re.compile(r"^(?:let go(?: of)?|release|releasing|letting go(?: of)?|stop (?:holding|pressing)|unpress|lift)\b\s*(?P<keys>.*)$")
WAIT_RE = re.compile(r"^(?:wait(?:ing)?|paus(?:e|ing)|rest|delay|do nothing|stop|stand still|stay still)?(?: (?:a (?:bit|moment|little)|there|for))*$")
MOVE_RE = re.compile(r"^(?P<how>walk|run|runn|move|mov|go|sprint|strafe|straf)(?:ing)?(?: (?:to the )?(?P<where>forwards?|ahead|straight|backwards?|back|left|right))?$")
CLICK_RE = re.compile(r"^(?P<side>left|right|double)?[ -]?click(?:ing)?(?: the)?(?: mouse)?(?: button)?$")
SAME_WITH_RE = re.compile(r"^(?:and )?(?:do |repeat )?(?:the |it |that )?(?:same|again|that|it)(?: thing)?(?: again)?(?: but)? (?:with|for|on|using) (?P<keys>.+?)(?: instead(?: of .+)?)?$")
AGAIN_WORDS = set("do doing repeat repeating loop looping redo restart start keep the this that it all of whole entire exact same thing "
                  "things sequence step steps combo process cycle pattern everything again over back from beginning following and "
                  "more time times".split())
AGAIN_TRIGGER = re.compile(r"\b(?:same|repeat(?:ing)?|again|loop(?:ing)?|redo|restart|start over|(?:do|doing) (?:it|that|this|all|everything|the))\b")


class _NotKeys(Exception):
    """A clause isn't about keys, so the request isn't ours."""


def _digits(t: str) -> str:
    t = re.sub(r"\b(?:double (?:u|you)|doubleu|double-u|dubya)\b", "w", t)
    t = re.sub(r"\bfor (?:to|too) (?=seconds|minutes)", "for 2 ", t)
    t = re.sub(rf"\b({'|'.join(TENS)})[ -]({'|'.join(list(ONES)[1:10])})\b", lambda m: str(TENS[m[1]] + ONES[m[2]]), t)
    t = re.sub(rf"\b({'|'.join(TENS | ONES)})\b", lambda m: str((TENS | ONES)[m[1]]), t)
    t = re.sub(r"\b(?:a |(\d+) )hundred\b", lambda m: str(100 * int(m[1] or 1)), t)
    t = re.sub(r"\b(\d+) point (\d+)\b", r"\1.\2", t)
    t = re.sub(rf"\b(\d+) and a half\b", r"\1.5", t)
    t = re.sub(rf"\b(?:a|1) ({_UNIT}) and a half\b", r"1.5 \1", t)
    t = re.sub(rf"\b(\d+) ({_UNIT}) and a half\b", r"\1.5 \2", t)
    t = re.sub(rf"\b(?:half an?|half|a half) (?={_UNIT})", "0.5 ", t)
    t = re.sub(r"\ba couple(?: of)? ", "2 ", t)
    t = re.sub(r"\ba few ", "3 ", t)
    t = re.sub(r"\b(every|each) other (?=second|minute)", r"\1 2 ", t)
    t = re.sub(r"\b(every|each) (?=(?:second|minute|hour)\b)", r"\1 1 ", t)
    return re.sub(rf"\ban? (?={_UNIT})", "1 ", t)


def _span(text: str) -> float:
    return sum(float(n) * UNITS[(u.rstrip("s") or "s") if u != "ms" else "ms"]
               for n, u in re.findall(rf"({_N}) ?([a-z]+)", text))


def _boil(text: str) -> tuple[str, list[float]]:
    """Plain words plus tokens: <d> lasting, <w> wait first, <e> every, <x> times, <m> more times, <f> forever."""
    values: list[float] = []

    def token(kind: str, value: float = 0) -> str:
        values.append(value)
        return f" <{kind}{len(values) - 1}> "
    t = text.lower().replace("’", "'").strip().rstrip(".!?, ")
    t = re.sub(r"^(?:hey )?jarvis\b,?", " ", t)
    t = _digits(re.sub(r"\s+", " ", FILLER_RE.sub(" ", t)).strip())
    t = re.sub(r"\bonce every\b", "every", t)
    t = re.sub(r"\b(?:once more|(?:1|one) more time|another time)\b", "again", t)
    t = re.sub(r"\b(?:all )?at once\b", "together", t)
    t = re.sub(r"\bonce\b", "1 times", re.sub(r"\btwice\b", "2 times", re.sub(r"\b(?:thrice)\b", "3 times", t)))
    t = re.sub(rf"\b({_N}) times (?:a|per|every|each)(?: 1)? (second|minute)\b",
               lambda m: token("e", UNITS[m[2]] / float(m[1])) if float(m[1]) else m[0], t)
    t = re.sub(r"\b(\d+) more times?\b", lambda m: token("m", int(m[1])), t)
    t = re.sub(r"\b(?:for )?(\d+) times?\b", lambda m: token("x", int(m[1])), t)
    t = SPAN_RE.sub(lambda m: token("w" if m["later"] or m["lead"] in ("in", "after") else
                                    "e" if m["lead"] in ("every", "each") else "d", _span(m["span"])), t)
    t = FOREVER_RE.sub(lambda m: token("f"), t)
    t = re.sub(r"\b(?:and )?(?:at the same time|simultaneously|meanwhile|while|whilst)(?: (?:you're|you are|also))?\s*(?=\S)(?![,.;])", " <&> ", t)
    t = re.sub(r"\s+and((?:(?!\band\b|,|\bthen\b).)*?) (?:<&>|at the same time|simultaneously|together)\s*(?=$|,|\.|<|\bthen\b)", r" <&> \1", t)
    t = re.sub(r"\b(?:at the same time|simultaneously|together)\b", " ", t)
    t = re.sub(r"\s+and (?=keep (?:press|tap|hit|push|click|jump))", " <&> ", t)
    return " ".join(t.split()), values


def _chords(spoken: str, held: bool) -> list[str]:
    """ "shift and the W key" -> ["shift+w"]. "W A S D" pressed is four presses; held, all four together."""
    from jarvis.tools import hold, repeat
    chords = []
    parts = re.split(r"\s*(?:\+|\band\b|\bplus\b|\bwith\b)\s*", spoken.strip())
    for part in parts:
        part = re.sub(r"^(?:(?:down(?! arrow\b(?! (?:up|down|left|right)\b))|the|my|both|letter|on)\s+)+|(?:\s+(?:key|keys|button|buttons|again|(?<!arrow )down|together))+$", "", part).strip()
        if click := re.fullmatch(r"(left|right)?[ -]?(?:mouse|click)(?: (?:button|click))?", part):
            chords.append([f"{click[1] or 'left'} click"])
            continue
        if re.fullmatch(r"[wasd]{2,4}|[a-z0-9](?: [a-z0-9])+", part):
            chords += [[k] for k in part.replace(" ", "")]
            continue
        # A shortcut said without "and": "command shift S".
        keys = [k for k in repeat.key_name(HEARD_AS.get(part, part)).split("+") if k]
        if not keys or not all(hold.known(k) for k in keys):
            raise _NotKeys(part)
        chords.append(keys)
    if held or len(parts) > 1:
        return ["+".join(dict.fromkeys(k for c in chords for k in c))]
    return ["+".join(c) for c in chords]


def _num(x: float) -> str:
    return f"{x:.6g}"


def _clause(clause: str, values: list[float], verb: str, last: bool) -> tuple[list[str], str]:
    """One clause as steps, and its verb for the next clause to borrow ("hold W for 2 seconds, D for 1")."""
    if "<&>" in clause:
        return _overlap(clause, values, last), "hold"
    tok = {k: values[int(i)] for k, i in TOKEN_RE.findall(clause)}
    rest = " ".join(TOKEN_RE.sub(" ", clause).split())
    first = [f"wait {_num(tok['w'])}"] if "w" in tok else []
    lead = LEAD_RE.match(rest)
    keep = bool(lead and lead["keep"])
    rest = rest[lead.end():] if lead else rest
    lasting, every, times = tok.get("d"), tok.get("e"), tok.get("x")
    if first and not rest:
        return first, verb
    if lasting and WAIT_RE.match(rest) and rest:
        return first + [f"wait {_num(lasting)}"], verb
    if re.fullmatch(r"(?:wait|pause)(?: a (?:bit|moment|little))?", rest):
        return first or ["wait 1"], verb
    if m := UP_RE.match(rest):
        keys = "" if m["keys"] in ("", "it", "everything", "all", "them", "that", "all keys") else _chords(m["keys"], True)[0] + " "
        return first + [f"{keys}up" if keys else "release"] + ([f"wait {_num(lasting)}"] if lasting else []), verb
    if m := MOVE_RE.match(rest):
        where = m["where"] or ("forward" if m["how"] == "sprint" else "")
        if not where:
            raise _NotKeys(rest)
        key = {"b": "s", "l": "a", "r": "d"}.get(where[0], "w")
        kind, chords = "hold", [f"shift+{key}" if m["how"] == "sprint" else key]
    elif rest in ("jump", "jumping"):
        kind, chords = "tap", ["space"]
    elif m := CLICK_RE.match(rest):
        kind, chords = "tap", [f"{'right' if m['side'] == 'right' else 'left'} click"]
        times = (times or 1) * 2 if m["side"] == "double" else times
    elif m := HOLD_RE.match(rest):
        kind, chords = "hold", _chords(m["keys"], True)
    elif m := PRESS_RE.match(rest):
        kind, chords = "tap", _chords(m["keys"], False)
    elif keep and (m := HELD_RE.match(rest)):
        kind, chords = "hold", _chords(m["keys"], True)
    elif verb and rest:
        kind = "tap" if verb == "hold" and not lasting else verb  # "hold W for 2 seconds, then E": E is one press
        chords = _chords(rest, kind == "hold")
    else:
        raise _NotKeys(rest)
    said = kind
    if kind == "tap" and not every and not times and (lasting or keep or "f" in tok):
        # "Press W for 5 seconds" holds it. "Keep pressing E" presses it again and again, but "keep pressing W" walks.
        if (lasting and not keep and "f" not in tok) or KEEP_MEANS_HOLD.intersection(chords[0].split("+")):
            kind = "hold"
        else:
            every = 1.0
    if kind == "hold":
        key = "+".join(chords)
        if times or every:
            if not lasting or (every and every <= lasting):
                raise _NotKeys(rest)
            one = [f"{key} {_num(lasting)}"] + ([f"wait {_num(every - lasting)}"] if every else [])
            return first + one * int(times or 1), said
        return first + [f"{key} {_num(lasting)}" if lasting else f"{key} down"], said
    out = []
    for chord in chords:
        step = chord
        if every:
            step += f" every {_num(every)}"
            if not times and not lasting and not last:
                raise _NotKeys("how many times?")
        if times and (times != 1 or every):
            step += f" x{int(times)}"
        elif every and lasting:
            step += f" for {_num(lasting)}"
        out.append(step)
    return first + out, said


def _overlap(clause: str, values: list[float], last: bool) -> list[str]:
    """ "hold W for 10 seconds while pressing space every 2 seconds", either way round."""
    sides = [s.strip() for s in clause.split("<&>") if s.strip()]
    if len(sides) == 1:
        raise _NotKeys(clause)
    if len(sides) > 2:
        raise _NotKeys(clause)
    toks = [{k: values[int(i)] for k, i in TOKEN_RE.findall(s)} for s in sides]
    words = [" ".join(TOKEN_RE.sub(" ", s).split()) for s in sides]
    if words[0].startswith("<"):
        raise _NotKeys(clause)

    def is_hold(w):
        w = LEAD_RE.sub("", w)
        return bool(HOLD_RE.match(w) or MOVE_RE.match(w))
    plain = [_clause(w, values, "hold", True)[0][0] for w in words]
    held = [is_hold(w) or p.endswith(" down") for w, p in zip(words, plain)]
    for i, (w, t, p) in enumerate(zip(words, toks, plain)):  # "hold shift while pressing W" holds both
        if re.search(r"\w+ing\b", w) and not {"e", "x"} & set(t) and KEEP_MEANS_HOLD.intersection(p.split(" ")[0].split("+")):
            held[i], plain[i] = True, p.split(" every ")[0]
        elif any(held) and not re.match(VERB, LEAD_RE.sub("", w)) and "x" not in t and "e" not in t:
            held[i] = True  # "hold W and D at the same time": D has no verb of its own
    lasting = toks[0].get("d") or toks[1].get("d")
    if all(held):
        keys = "+".join(dict.fromkeys("+".join(p.removesuffix(" down") for p in plain).split("+")))
        return [f"{keys} {_num(lasting)}" if lasting else f"{keys} down"]
    if not any(held):
        raise _NotKeys(clause)
    h = held.index(True)
    key, tap, tok = plain[h].removesuffix(" down"), plain[1 - h].split(" every ")[0], toks[1 - h]
    tap, _, count = tap.partition(" x")
    again = "e" in tok or "f" in tok or re.search(r"\b(?:keep|\w+ing)\b", words[1 - h])
    every = tok.get("e", 1.0 if again and "x" not in tok else 0.5)
    times = int(tok.get("x", 0)) or (int(count) if count else 0)
    if times:
        if lasting and times * every > lasting:
            every = lasting / times
        rest = [f"wait {_num(lasting - times * every)}"] if lasting and lasting > times * every else []
        return [f"{key} down", f"{tap} every {_num(every)} x{times}", *rest, f"{key} up"]
    if not again:
        return [f"{key} down", tap] + ([f"wait {_num(lasting)}", f"{key} up"] if lasting else [])
    if lasting:
        return [f"{key} down", f"{tap} every {_num(every)} for {_num(lasting)}", f"{key} up"]
    if not last:
        raise _NotKeys("for how long?")
    return [f"{key} down", f"{tap} every {_num(every)}"]


def _again(clause: str) -> bool:
    """ "same", "repeat that 3 times", "do it again", or a count on its own (", 5 times")."""
    rest = " ".join(TOKEN_RE.sub(" ", clause).split())
    if not rest:
        return bool(re.search(r"<[xmfe]\d", clause))
    return set(rest.split()) <= AGAIN_WORDS and bool(AGAIN_TRIGGER.search(rest))


def _swap(steps: list[str], spoken: str) -> list[str]:
    """ "The same with D": the first key of the sequence becomes D, wherever it's used."""
    new = _chords(spoken, True)[0]
    old = next((k for s in steps if (k := _key_of(s)) is not None), None)
    return [new + s[len(old):] if _key_of(s) == old else s for s in steps]


def _key_of(step: str) -> str | None:
    if step == "release" or step.startswith("wait "):
        return None
    return re.sub(r" (?:down|up|\d\S*|x\d+|every .*)$", "", re.sub(r" every .*$", "", step))


def parse(text: str) -> ToolCall | None:
    boiled, values = _boil(text)
    clauses = [c.strip() for part in SPLIT_RE.split(boiled) for c in AND_RE.split(part) if c.strip()]
    if not clauses:
        return None
    # "While holding W, press E 3 times": the comma belongs to the overlap, not to a new step.
    if clauses[0].startswith("<&>") and len(clauses) > 1:
        clauses[:2] = [f"{clauses[0].removeprefix('<&>').strip()} <&> {clauses[1]}"]
    steps: list[str] = []
    unit: list[str] = []   # what "same" repeats: everything before the first "same"
    copies, loop, verb, repeated = 1, None, "", False
    try:
        for n, clause in enumerate(clauses):
            last = n == len(clauses) - 1
            if _again(clause):
                tok = {k: values[int(i)] for k, i in TOKEN_RE.findall(clause)}
                endless = "f" in tok or bool(re.search(r"\b(?:keep|loop|looping)\b", clause)) and not {"x", "m", "d"} & set(tok)
                how = {"repeat": 0 if endless or "d" in tok or ("e" in tok and "x" not in tok) else 1,
                       "for_seconds": tok.get("d", 0), "every_seconds": tok.get("e", 0)}
                if not steps:
                    if len(clauses) == 1:
                        return _last_again(clause, tok, how)
                    loop = {**how, "repeat": int(tok["x"]) if "x" in tok else how["repeat"]}
                    continue
                if loop:
                    return None
                if not unit:
                    unit, copies = list(steps), 1
                if not how["repeat"] or how["every_seconds"]:
                    if not last or copies > 1:
                        return None
                    loop = {**how, "repeat": int(tok["x"]) if "x" in tok else 0}
                    continue
                more, repeated = _more(clause, tok), True
                copies += more
                if len(unit) * copies > MAX_STEPS and not last:
                    return None
                if len(unit) * copies <= MAX_STEPS:
                    steps += unit * more
                continue
            if steps and (m := SAME_WITH_RE.match(" ".join(TOKEN_RE.sub(" ", clause).split()))):
                steps = steps + _swap(unit or steps, m["keys"])
                unit, copies = [], 1
                continue
            new, verb = _clause(clause, values, verb, last)
            steps += new
            unit, copies = [], 1
    except _NotKeys:
        return None
    if len(clauses) == 1 and not _ours_alone(boiled, steps):
        return None
    if copies > 1 and unit:
        steps, loop = unit, {"repeat": copies}
    if not any(_key_of(s) for s in steps):
        return None
    if not loop and not repeated and all(re.fullmatch(r"\S+(?: click)?", s) for s in steps):
        return None  # plain presses, one after another: press_keys
    if len(clauses) == 1 and "<&>" not in boiled and re.search(r"<e\d", boiled) and not re.search(r"<x\d", boiled):
        loop = {"repeat": 0}  # "hold W for 2 seconds every 10 seconds"
    return _call(steps, **(loop or {}))


def _more(clause: str, tok: dict) -> int:
    """How many extra rounds. "Repeat that 3 times" and "do that 3 times" are 3 in all; "same 3 times" and "3 more
    times" come on top of the one already said."""
    if "m" in tok:
        return int(tok["m"])
    if "x" in tok:
        return max(0, int(tok["x"]) - (0 if re.search(r"\b(?:same|again)\b", clause) else 1))
    return 1


def _ours_alone(boiled: str, steps: list[str]) -> bool:
    """A single clause is ours when it holds something. "Press E 20 times" and "keep pressing space" are repeat_input;
    "hold up" means wait; "run forward" needs a time or a "keep"."""
    if re.search(r"\bhold up\b", boiled) or not any(re.fullmatch(r"(?!wait)\S+(?: click)? (?:down|\d[\d.]*)", s) for s in steps):
        return False
    words = " ".join(TOKEN_RE.sub(" ", boiled).split())
    if MOVE_RE.match(LEAD_RE.sub("", words)) and not words.startswith("sprint"):
        return bool(re.search(r"<[df]\d", boiled) or words.startswith("keep"))
    return True


def _last_again(clause: str, tok: dict, how: dict) -> ToolCall | None:
    """ "Do that again", said on its own right after a key sequence."""
    from jarvis.tools import hold
    if not hold.last or not TOKEN_RE.sub(" ", clause).strip():
        return None
    count = int(tok.get("x") or tok.get("m") or 1)
    return ToolCall("hold_keys", {**hold.last, **({"repeat": count} if how["repeat"] and count > 1 else
                                                 {k: v for k, v in how.items() if v or k == "repeat"} if not how["repeat"] else {})})


def _call(steps: list[str], repeat: int = 1, for_seconds: float = 0, every_seconds: float = 0) -> ToolCall:
    args: dict = {"steps": ", ".join(steps)}
    if repeat != 1:
        args["repeat"] = repeat
    if for_seconds:
        args["for_seconds"] = for_seconds
    if every_seconds:
        args["every_seconds"] = every_seconds
    return ToolCall("hold_keys", args)
