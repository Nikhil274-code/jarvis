"""How long, how often, how fast: read from the user's own words by code, never by the model. Everything is first brought into one form
("10mins", "ten minutes", "a couple of minutes" -> "10 minutes", "2 minutes"), so the patterns after that only know digits."""

import re
from dataclasses import dataclass

ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
TENS = {w: (i + 2) * 10 for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
TENS["fourty"] = 40
SCALE = {"hundred": 100, "thousand": 1000}
UNIT = {"s": 1, "m": 60, "h": 3600}
_U = r"(?P<u>s(?:ec(?:ond)?s?)?|m(?:in(?:ute)?s?)?|h(?:(?:ou)?rs?)?)\b"
_NTH = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split(), 1)}
_N = r"(?P<n>\d+(?:\.\d+)?)"
_MORE = r"(?:(?:more|extra|other|additional|further|full|whole|complete|straight|good|solid) )*"
_TIMES = r"(?:times?|rounds?|repetitions?|repeats?|reps?|loops?|go(?:es)?|iterations?|runs?|passes|cycles?|laps?|turns?)"


def digits(text: str) -> str:
    """Number words as digits: "a hundred and twenty five" -> "125", "two and a half" -> "2.5"."""
    out, words, i = [], text.split(), 0

    def plain(w):
        return w.strip(",.!?;:")
    while i < len(words):
        w = plain(words[i])
        if w in SCALE and SCALE[w] >= 100 and i + 1 < len(words) and re.match(r"(?:more )?(?:times|rounds|goes|minutes|seconds|laps)\b", " ".join(words[i + 1:i + 3])):
            out.append(f"{SCALE[w]:g}")  # "hundred times"
            i += 1
            continue
        if w not in ONES and w not in TENS and not (w in ("a", "an") and i + 1 < len(words) and plain(words[i + 1]) in SCALE) and not re.fullmatch(r"\d+(?:\.\d+)?", w):
            out.append(words[i])
            i += 1
            continue
        total, last, j, seen = 0.0, "", i, False
        while j < len(words):
            w = plain(words[j])
            broken = j > i and re.search(r"[,.!?;:]$", words[j - 1])  # "five, ten minutes" is not fifteen
            if broken:
                break
            if re.fullmatch(r"\d+(?:\.\d+)?", w) and not seen:
                total, last = float(w), "n"
            elif w in ONES and last in ("", "t", "s") and (last != "t" or 0 < ONES[w] < 10):
                total, last = total + ONES[w], "o"
            elif w in TENS and last in ("", "s"):
                total, last = total + TENS[w], "t"
            elif w in ("a", "an") and not seen:
                total, last = 1.0, "o"
            elif w in SCALE and last in ("o", "t", "n"):
                total, last = total * SCALE[w], "s"
            elif w == "and" and last == "s" and j + 1 < len(words) and (plain(words[j + 1]) in ONES or plain(words[j + 1]) in TENS):
                pass
            elif w == "point" and last in ("o", "t") and j + 1 < len(words) and plain(words[j + 1]) in ONES:
                share = ""  # "one point two five"
                while j + 1 < len(words) and plain(words[j + 1]) in ONES and ONES[plain(words[j + 1])] < 10:
                    share, j = share + str(ONES[plain(words[j + 1])]), j + 1
                total, last = float(f"{total:g}.{share}"), "n"
            elif w == "and" and seen and [plain(x) for x in words[j + 1:j + 3]] == ["a", "half"]:
                total, last, j = total + 0.5, "n", j + 2
            else:
                break
            seen = True
            j += 1
        tail = re.search(r"[,.!?;:]+$", words[j - 1])
        out.append(f"{total:g}" + (tail[0] if tail else ""))
        i = j
    return " ".join(out)


def plain(said: str) -> str:
    """The sentence in one form: lower case, digits, whole units."""
    s = " " + said.lower().replace("\u2019", "'").replace("\u00bd", ".5") + " "
    s = re.sub(r"(\d)(?=(?:s|sec|secs|seconds?|m|mins?|minutes?|h|hrs?|hours?|ms|times|rounds|reps)\b)", r"\1 ", s)
    s = re.sub(r"(?<=[a-z])-(?=[a-z])", " ", re.sub(r"(\d)-(?=[a-z])", r"\1 ", s))
    s = re.sub(r"\b(?:three|3) quarters of an hour\b", "45 minutes", s)
    s = re.sub(r"\b(?:a |an |one )?quarter (?:of an |of a |an )?hour\b", "15 minutes", s)
    s = re.sub(r"\bhalf (?:an |a |of an )?hour\b", "30 minutes", s)
    s = re.sub(r"\bhalf (?:a |of a )?minute\b", "30 seconds", s)
    s = re.sub(r"\b(?:three|3) quarters of a minute\b", "45 seconds", s)
    s = re.sub(r"\b(?:a |an |one )?quarter of a minute\b", "15 seconds", s)
    s = re.sub(r"\bhalf (?:a )?dozen\b", "6", s)
    s = re.sub(r"\b(?:a )?couple(?: of)?(?: more)?\b", lambda m: "2 more" if "more" in m[0] else "2", s)
    s = re.sub(r"\b(?:a |another )few(?: more)?\b|\bseveral(?: more)?\b", lambda m: "3 more" if re.search("more|another", m[0]) else "3", s)
    s = re.sub(r"\btwice\b(?! (?:as|the))", "2 times", re.sub(r"\bthrice\b", "3 times", s))
    s = re.sub(r"\b(?:twice|2 times) (?=as|the)", "2 times ", s)
    s = re.sub(r"\bonce (?:more|again)\b", "1 more times", s)
    s = digits(s)
    s = re.sub(r"\b(\d+) dozen\b", lambda m: str(int(m[1]) * 12), re.sub(r"\ba dozen\b", "12", s))
    s = re.sub(rf"\b(?:an?|another) (?=(?:(?:whole|full|extra|good|solid|more) )*(?:seconds?|secs?|minutes?|mins?|hours?|{_TIMES[3:-1]})\b)", lambda m: "1 more " if "other" in m[0] else "1 ", s)
    s = re.sub(rf"\banother (?=\d)", "more ", s)
    s = re.sub(r"\b(\d+(?:\.\d+)?) ((?:more )?)(seconds?|minutes?|hours?) and (?:a|1|0\.5) half\b", lambda m: f"{float(m[1]) + .5:g} {m[2]}{m[3]}", s)
    s = re.sub(r"\b(\d+) (minutes?|hours?) (\d+)(?= *(?:$|[,.!?]))", lambda m: f"{m[0]} {'seconds' if m[2].startswith('m') else 'minutes'}", s)  # "1 minute 30"
    return " ".join(_corrected(s).split())


_CUE = re.compile(r"\b(?:no|nah|nope|sorry|actually|i mean|make (?:that|it)|scratch that|or rather|correction)\b[\s,.]*(?:(?:no|wait|sorry|make|it|that|i|mean|actually|let's|say|um+|uh+|for|do|rather|more like)[\s,.]+)*(?=\d)")


def _corrected(s: str) -> str:
    """ "5 no 10 minutes", "10 minutes, sorry, 5": only what they ended on counts."""
    while cues := [m for m in _CUE.finditer(s) if re.search(r"\d", s[:m.start()])]:
        m = cues[-1]
        before, after = s[:m.start()], s[m.end():]
        old = list(re.finditer(rf"\d+(?:\.\d+)?(?P<rest> {_MORE}(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|{_TIMES}))?", before))[-1]
        new = re.match(r"\d+(?:\.\d+)?(?P<more> more)?", after)
        unit = "" if re.match(rf" {_MORE}(?:[smh]\b|sec|min|hour|hr|{_TIMES}\b|x\b|%|percent)", after[new.end():]) else old["rest"] or ""
        s = before[:old.start()] + after[:new.end()] + unit + after[new.end():]
        if len(cues) == 1:
            break
    return s


@dataclass
class Amounts:
    seconds: float | None = None
    times: int | None = None
    extra: bool = False          # on top of what is going on
    only: bool = False           # that much from now on, whatever was planned
    total: bool = False          # counted from the beginning
    speed: float | None = None   # as a share of the speed shown
    faster: float | None = None  # as a share of the speed now
    gap: float | None = None
    every: float | None = None   # a round begins this often
    later: bool = False          # they want it to begin at another time
    unread: bool = False         # an amount was said that couldn't be made out


_GAP = re.compile(rf"\b(?:with (?:1 |a )?|wait(?:ing)?(?: for)? |paus(?:e|ing)(?: for)? |leav(?:e|ing) |rest(?:ing)?(?: for)? |put )?(?:an? )?{_N} (?P<u>ms|milliseconds?|s(?:ec(?:ond)?s?)?|m(?:in(?:ute)?s?)?)\b"
                  rf"(?: (?:gaps?|pauses?|breaks?|breathers?|delays?|waits?|rest|apart|of (?:rest|pause|gap)))?(?: (?:in )?between\b| in the middle of (?:the )?rounds\b| after (?:each|every)\b|(?<=apart)|(?<=gap)|(?<=gaps)|(?<=delay)|(?<=break)|(?<=breaks))")
_GAP2 = re.compile(rf"\b(?:gaps?|pauses?|breaks?|delays?|wait) (?:of|for) (?:about )?{_N} (?P<u>ms|milliseconds?|s(?:ec(?:ond)?s?)?|m(?:in(?:ute)?s?)?)\b(?: (?:in )?between\b| after (?:each|every)\b)?")
_NO_GAP = re.compile(r"\b(?:no|needn'?t|don'?t|do not|without|no need to|stop) (?:\w+ )?(?:wait\w*|paus\w*|gaps?|delays?|breaks?|rest\w*)(?: \w+){0,2} between\b|\b(?:get rid of|remove|lose|drop|skip|cut(?: out)?) (?:the |that |any )?(?:gaps?|delays?|pauses?|breaks?|waits?|waiting)\b(?=.*\b(?:between|rounds?)\b)|\b(?:no|zero|0|without (?:any |a )?|don't (?:leave|take) (?:any |a )?) ?(?:gaps?|delays?|pauses?|pausing|waiting|breaks?|stopping|rest)\b|\bback to back\b|\bnon ?stop\b|\bstraight after (?:each other|one another)\b")
_EVERY = re.compile(rf"\b(?:once |1 time |1 times )?every {_N} {_U}")
_LATER = re.compile(rf"\b(?:start|begin|go|play|do it|run)\b.*\bin {_N} {_U}(?! (?:flat|or less|time))")
_SPEED = (
    (re.compile(r"\b(?:half|1/2|0\.5)(?: (?:of )?(?:the |that |its )?(?:(?P<now>current|present) )?(?:speed|pace)| as (?:fast|quick(?:ly)?))"), 0.5),
    (re.compile(r"\bquarter(?: (?:of )?(?:the )?(?:(?P<now>current|present) )?(?:speed|pace)| as fast)"), 0.25),
    (re.compile(r"\bdouble(?: (?:the |that )?(?:(?P<now>current|present) )?(?:speed|pace)| time| as fast)|\bdouble the (?:speed|pace)|\bat double\b"), 2.0),
    (re.compile(r"\btriple(?: (?:the |that )?(?:(?P<now>current|present) )?(?:speed|pace))"), 3.0),
    (re.compile(r"\b(?:normal|original|regular|real|usual|same|full|default|ordinary)(?: \w+)? (?:speed|pace|timing|tempo)\b|\b(?:speed|pace) (?:i|as i) (?:showed|did)\b|\bspeed (?:back )?to normal\b"), 1.0),
)
_SHARE = re.compile(rf"\b{_N} ?(?P<of>x|%|percent|per cent|times)(?: (?:of )?(?:the |that |its )?(?:(?P<now>current|present) )?(?P<way>speed|pace|as fast|as quick(?:ly)?|as slow(?:ly)?|faster|quicker|slower|normal speed))?(?= |[,.!?]|$)")
_UP = re.compile(r"\b(?:faster|quicker|more quickly|speed (?:it |this |that |things )?up|(?<!don't )(?<!not )(?<!needn't )(?<!need to )hurry(?: (?:it )?up)?|too slow(?:ly)?|(?:pick|step|crank) (?:it |the pace )?up(?: the pace)?|get a move on|(?:fast|quick(?:ly)?) as (?:you (?:can|like|please|want)|possible))\b")
_DOWN = re.compile(r"\b(?:slower|more slowly|slow (?:it |this |that |things )?down|too (?:fast|quick(?:ly)?)|ease off|slow(?:ly)? (?:it )?(?:a (?:bit|little|touch))|less fast|not so fast|take your time|(?:no|not any|isn't any|don't|do not|needn't|no need to) (?:rush|hurry))\b")


def _by(s: str) -> float:
    return 1.5 if re.search(r"\b(?:much|way|a lot|far|loads|significantly)\b", s) else 1.12 if re.search(r"\ba (?:little|bit|tad|touch|smidge|notch)\b|\bslightly\b", s) else 1.3


def read(said: str) -> Amounts:
    s, a = plain(said), Amounts()

    def cut(m):
        nonlocal s
        s = s[:m.start()] + " ; " + s[m.end():]
    if m := _LATER.search(s):
        a.later = True
        return a
    if m := _GAP.search(s) or _GAP2.search(s):
        a.gap = float(m["n"]) / 1000 if m["u"].startswith(("ms", "milli")) else float(m["n"]) * UNIT[m["u"][0]]
        cut(m)
    elif m := _NO_GAP.search(s):
        a.gap = 0.0
        cut(m)
    if m := _EVERY.search(s):
        a.every = float(m["n"]) * UNIT[m["u"][0]]
        cut(m)
    for m in _SHARE.finditer(s):
        n, of, way = float(m["n"]), m["of"], m["way"] or ""
        if of == "times" and not way and n == int(n) or not n:
            continue  # a count
        if not way and re.search(r"\b(?:reach\w*|hits?|gets? to|shows?|says|is at|progress|complete|done|bar)\b(?: \w+){0,2} $", s[:m.start()]):
            continue  # how far something else has got
        n = n / 100 if of in ("%", "percent", "per cent") else n
        if "slow" in way:
            n = 1 / n
            a.faster = n
        elif m["now"] or way in ("faster", "quicker") and of not in ("x", "times"):
            a.faster = n if m["now"] else 1 + n  # "20 percent faster"
        else:
            a.speed = n
        cut(m)
        break
    if a.speed is None and a.faster is None:
        for r, n in _SPEED:
            if m := r.search(s):
                if n != 1.0 and m.groupdict().get("now"):
                    a.faster = n
                else:
                    a.speed = n
                cut(m)
                break
    if a.speed is None and a.faster is None:
        up, down = _UP.search(s), _DOWN.search(s)
        if up and not down:
            a.faster = _by(s)
        elif down:
            a.faster = 1 / _by(s)
    durations, before = [], None
    for m in re.finditer(rf"\b{_N} (?P<more>{_MORE}){_U}", s):
        n, unit = float(m["n"]) * UNIT[m["u"][0]], UNIT[m["u"][0]]
        if before and unit < before[1] and re.fullmatch(r"[\s,]*(?:and )?", s[before[0]:m.start()]):
            durations[-1] += n  # "2 minutes 30 seconds"
        else:
            durations.append(n)
        before = (m.end(), unit)
    if durations:
        a.seconds = durations[-1] or None
    left = re.sub(rf"\b{_N} {_MORE}{_U}", " ; ", s)
    counts = [m for m in re.finditer(rf"(?<![\d.])\b(?P<n>\d+) {_MORE}{_TIMES}\b|\b(?P<k>\d+) (?:(?:more|extra|other|additional)(?: ones?)?|ones|of (?:those|these|them|it)|(?:in )?total|in all|altogether|overall|all together)\b", left)]
    ordinal = re.search(rf"\bafter (?:the |your )?(?P<w>{'|'.join(_NTH)}|\d+(?:st|nd|rd|th)) {_TIMES}\b", left)
    if not counts and ordinal:  # "stop after the ninth go"
        a.times = _NTH.get(ordinal["w"]) or int(re.sub(r"\D", "", ordinal["w"]))
    if counts:
        many = [m for m in counts if int(m["n"] or m["k"]) > 1] or counts  # "I do it 1 time, you do it 100 times"
        a.times = int(many[-1]["n"] or many[-1]["k"]) or None
        for m in reversed(counts):
            left = left[:m.start()] + " ; " + left[m.end():]
    bare = re.fullmatch(r"(?:.*\b(?:do|make|give me|want|to|just|only|of|say) )?(\d+)(?: (?:then|please|instead|now))?\W*", left.strip(" ;"))
    if a.times is None and a.seconds is None and bare and re.search(r"\b(?:do|make|give me|want|just|only)\b", left) and not re.search(r"\b(?:steps?|rows?|speed|percent)\b", s):
        a.times = int(bare[1]) or None  # "do nine of them, no, make that six"
    if a.times is None and re.search(r"\b(?:just |only )once\b|\bonce(?: (?:only|is enough|please))?(?:[,.!?]|$| so\b| to\b| and\b)|\bone time\b|\bgive (?:it|that|this) (?:just )?one \w+\b", said.lower()) and not re.search(r"\bonce(?: (?:more|again))\b", said.lower()):
        a.times = 1
    if a.times is None and a.seconds is None and (m := re.search(r"\bmore (\d+)\W*$", left)):
        a.times = int(m[1]) or None  # "another half a dozen"
    a.only = bool(re.search(r"\b(?:only|just|and that's (?:it|all)|then (?:stop|quit|finish|end|you're done)|left to go)\b", s)) and bool(a.times or a.seconds)
    a.total = bool(re.search(r"\b(?:in total|altogether|all in all|total|overall|from the (?:start|beginning))\b", s))
    a.extra = bool(re.search(r"\b(?:more|extra|longer|add|additional|further|extend|on top)\b", s)) and not a.total
    # A unit without a number that could be read, or a bare number nothing was done with: say so rather than play once.
    a.unread = not (a.seconds or a.times) and bool(re.search(r"\b(?:for|another|about)\b[^;]*\b(?:minutes|hours|seconds|mins|hrs|secs)\b|\bfor \d+\b(?! (?:step|row))|\b(?:some|many|x) (?:times|minutes)\b", left))
    return a
