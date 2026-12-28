"""What a sentence asks of learning by demonstration.

might() only decides whether to look closer: a net of words, wide on purpose, that costs one short question when it catches too much. What was
meant is the model's reading. Every number, speed and length of time is read from the user's own words by code, never from the model.
"""

import json
import re
from dataclasses import dataclass, field

from jarvis.demo import amounts as am
from jarvis.demo import edits, ends, steps

MIGHT_RE = re.compile(r"\b(?:watch(?:ing)?|observe|look at what|learn|copy(?:ing)? (?:me|what|my|this|that|exactly)|mimic|mirror|imitate|walk you through|follow along|follow what|record|demonstrat\w*|"
                      r"teach|taught|repeat(?:ing|ed)|show(?:n|ed|ing)? (?:you|jarvis|u)|shown|repeat|replay|redo|routines?|remember (?:this|how|what i|that as|it as)|save (?:this|that|it|what)|"
                      r"what i(?:'m| am|'ve| have|'ll| will)? (?:just |about to )?(?:do(?:ing|ne)?|did|show\w*)|(?:do|doing) (?:the )?(?:same|this|that|it)|like i (?:do|did|just)|as i (?:do|did)|"
                      r"do (?:what|as|exactly)|same (?:thing|clicks|steps)|take over (?:from|after)|pick (?:this|it) up|pay attention|my (?:clicks|moves|movements|actions))\b", re.I)
ACTS = ("watch", "done", "go", "run", "pause", "resume", "stop", "change", "skip", "again", "last_round", "retry", "undo", "save", "show", "edit", "delete", "list", "status", "drop", "none")


# To look for "this" is to find it when it comes, not to look at it: the one word the model reads over in a short sentence.
LOOKS_FOR_RE = re.compile(r"\b(?:look|watch|search|hunt|scan)(?:ing)? (?:out )?for (?:this|that|it|these|those|them|(?:another|more|any) (?:one|of)?)\b", re.I)
# Something is to be done each time a thing comes up. Wide: the model says whether it is a thing on the screen.
WHENEVER_RE = re.compile(r"\b(?:whenever|(?:every|each|any) ?time|as (?:soon|often) as|the (?:moment|second|instant|minute)|(?:keep|have|with) (?:an |your )?eyes? (?:on|out|open)|(?:look(?:ing)?|watch(?:ing)?) (?:out )?for|on the lookout|when (?:it|one|another(?: one)?|they) (?:turns?|shows?|comes?|pops?) up)\b", re.I)


class Prompt(str):
    """The question as one text, and as the messages whose first part the model can keep."""
    messages: list


def messages(prompt: str) -> list[dict]:
    return getattr(prompt, "messages", None) or [{"role": "user", "content": prompt}]


# What each act means, by what is going on: the model only gets the ones that are possible then.
NONE = "none: anything else, such as a question, music, a video, a timer, a reminder, opening, copying or saving something, or a request without a showing"
_KEPT = {"run": "run: play a saved routine, or one they taught before", "show": "show: tell what a routine does, step by step", "edit": "edit: change or leave out one step of a routine",
         "delete": "delete: delete a saved routine", "list": "list: say which routines there are"}
CHOICES = {
    "": {"watch": "watch: the person is about to do something themselves, for Jarvis to watch, learn, remember or repeat; or wants a thing on the screen pressed, reported or counted each time it comes up, which they then point out", **_KEPT},
    "shown": {"go": "go: do what they showed: now, again, some number of times, for some time, until something happens, or only some of its steps", "edit": "edit: change the steps without starting: leave one out, wait longer at one, do one differently, use the next row each time",
              "undo": "undo: take back the last change to the steps", "watch": "watch: the person will show something new, or show it once more",
              "save": "save: keep what they showed, as a routine or under a name", "drop": "drop: forget what they showed", "status": "status: a question about how the playing went, or why it ended",
              **{k: v for k, v in _KEPT.items() if k != "edit"}},
    "watching": {"go": "go: they have finished showing it, and Jarvis should now do it", "done": "done: they have finished showing it, and don't ask Jarvis to begin",
                 "save": "save: they have finished, and it should be kept under a name", "drop": "drop: throw away what they are showing"},
    "playing": {"change": "change: how fast, for how long, how many times or until when it should go; also to keep going", "pause": "pause: wait, because they want a moment with the mouse or for any other reason", "resume": "resume: go on after a pause",
                "stop": "stop: end it right now", "last_round": "last_round: finish the round it is in and then end, or not begin another round", "skip": "skip: pass over the step it is at, this once",
                "again": "again: start over from the first step", "edit": "edit: change the steps for all rounds: leave one out, wait longer at one, click something else, use the next row each time", "undo": "undo: take back the last change to the steps",
                "status": "status: any question about the playing: how long or how many are left or done, which step, why it paused, what it waits for, what went wrong",
                "save": "save: keep it as a routine"},
}
# While it is held up at a step there is one thing more that can be asked for.
GO_ON = "resume: go on with that playing from where it broke off, for the rounds that are left"
RETRY = "retry: try the step it is stuck at once more, or look again for what it couldn't find, because it has moved or is there now"
EXAMPLES = {
    "": """"Look at how I do this, then keep at it for an hour until the word Finished shows up." {"do": "watch"}
"Play the next song and watch the match with me." {"do": "none"}
"Copy the first line." {"do": "none"}
"Me first, and the others are for Jarvis." {"do": "watch"}
"Start my backup check." {"do": "run", "name": "backup check"}""",
    "shown": """"Now go on with that until Ready appears." {"do": "go"}
"Do it slower." {"do": "go"}
"Run it, but not the typing." {"do": "go"}
"The typing isn't needed." {"do": "edit"}
"Why did that end so early?" {"do": "status"}
"Open Mail and start a new message." {"do": "none"}""",
    "watching": """"Right, that was all, off you go, five rounds." {"do": "go"}
"So that is how it goes." {"do": "done"}
"There, keep that as backup check." {"do": "save", "name": "backup check"}
"How tall is Mount Everest?" {"do": "none"}""",
    "playing": """"Can you slow down a bit?" {"do": "change", "pace": "down"}
"Go on for three minutes longer." {"do": "change"}
"I need the mouse for a moment." {"do": "pause"}
"Let this one end and then that's it." {"do": "last_round"}
"The typing isn't needed." {"do": "edit"}
"Is it nearly through?" {"do": "status"}
"Next song." {"do": "none"}""",
}
EXAMPLES["paused"] = EXAMPLES["playing"] + """
"Once more with that press, it should be there." {"do": "retry"}
"It is on the left side these days." {"do": "retry"}
"That is dealt with, go ahead." {"do": "resume"}"""

@dataclass
class Wish:
    do: str = "none"
    name: str = ""
    times: int | None = None
    seconds: float | None = None
    forever: bool = False
    extra: bool = False          # "another", "more": on top of what is planned
    only: bool = False           # that much from now on, whatever was planned
    total: bool = False          # counted from the beginning
    speed: float | None = None   # as a share of the speed shown
    faster: float | None = None  # as a share of the speed now
    gap: float | None = None
    every: float | None = None   # a round begins this often
    until: dict | None = None    # something to be seen on the screen (ends.End as data)
    exact: bool = False
    rows: bool | None = None     # each time the next row (True), the same (False), not said (None)
    apps: bool = False
    where: str = ""
    edits: tuple = ()            # changes to the steps: {"op", "steps"} (edits.py)
    source: str = ""             # where each round's own values come from: "the spreadsheet I have open", "apples, pears and plums"
    for_now: bool = False        # a change for this run only
    aspect: str = ""             # what a question about the playing asks for
    each: str = ""               # not round after round but each time some thing comes up by itself: click it, tell, count (lookout.py)
    unclear: str = ""            # what has to be asked before anything begins: end, amount, later
    known: dict = field(default_factory=dict)   # what was asked and answered about this task (session.py): kept with a routine

    def amount(self) -> bool:
        return bool(self.times or self.seconds or self.forever or self.until)


_LOOSE = {"my", "the", "routine", "a", "that", "one", "saved"}


def _words(s: str) -> set:
    return set(re.findall(r"[a-z0-9]+", s.lower())) - _LOOSE


def _named(name: str, said: str) -> bool:
    """The routine's name is in the sentence, also when it was heard in two words: "time sheet" for "timesheet"."""
    words = _words(name)
    joined = re.sub(r"[^a-z0-9]", "", name.lower())
    one = lambda ws: {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in ws}  # "export photos" is "photo export"
    return bool(words) and (one(words) <= one(_words(said)) or len(joined) >= 8 and joined in re.sub(r"[^a-z0-9]", "", said.lower()))


def might(said: str, state: str, routines=(), demo: dict | None = None, last: str = "", fresh: bool = False) -> bool:
    """fresh: they have just shown it or it has just played; then the model reads whatever short sentence comes, because no list of words
    knows every way to say "off you go" (measured 2026-12-24: the list let one in ten of them pass unseen)."""
    if certain(said, state, demo, last, routines) or state == "shown" and elsewhere(said, state, demo, last, routines):
        return False  # the wider of the two not while it plays: there a missed "stop" is worse than a slow answer
    if state in ("playing", "paused") and _SUBJECTS_RE.search(re.sub(r"\bthe time\b", "", said, flags=re.I)) and not _HALTS_RE.search(said) and elsewhere(said, state, demo, last, routines):
        return False
    if state == "shown" and fresh and len(said.split()) <= 30:
        return True
    if state == "" and (_partly(said, routines) or re.search(r"\b(?:you (?:learned|learnt|know how)|i(?:'ve| have)? (?:taught|saved)|saved ones?|you(?:'ve| have) (?:got )?(?:saved|stored|kept|learned|learnt))\b|\b(?:start|begin) (?:learning|watching|recording)\b", said, re.I)):
        return True
    if demo and state in ("shown", "playing", "paused") and edits.direct(said, demo, last):
        return True
    if any(_named(name, said) for name in routines):
        return True
    if WHENEVER_RE.search(said) and len(said.split()) <= 40 and not (state == "" and _I_DO_RE.search(said)):
        return True
    if state in ("watching", "playing", "paused"):  # then even "faster" and "that's it" are about it; a long sentence without its words isn't
        return len(said.split()) <= (25 if state == "watching" else 16) or bool(MIGHT_RE.search(said)) or bool((a := am.read(said)).seconds or a.times) or bool(edits.ABOUT_RE.search(said))
    if state == "shown" and len(said.split()) <= 8 and re.search(r"\b(?:start|go|begin|run|again|more times?|once|twice|play)\b", said, re.I):
        return True
    if state == "shown" and re.search(r"\b(?:like that|keep|name it|call (?:it|that|this)|until)\b", said, re.I):
        return True
    if state == "" and (_SHOWS_RE.search(said) or _FIRST_ME_RE.search(said)) or state == "watching" and (ends.FOREVER_RE.search(said) or ends.TELLS_RE.search(said) or ends.clause(said)):
        return True
    if state == "shown" and (ends.TELLS_RE.search(said) or re.search(r"\b(?:until|till|til|stop|non-?stop|minutes|hours?|seconds|don'?t (?:lose|forget))\b", said, re.I) or
                             re.search(r"\b(?:you (?:actually )?(?:pick|get|see|learn|understand|going to do)|going to do|you (?:know|remember))\b", said, re.I)):
        return True
    if state == "shown" and len(said.split()) <= 12 and ASKS_RE.search(said) and re.search(r"\b(?:stop\w*|paus\w*|finish\w*|end\w*|wrong|work\w*|happen\w*|rounds?|times|far|long|fail\w*|quit|br[eo]ak?e?|successful\w*)\b", said, re.I):
        return True
    if state == "shown" and len(said.split()) <= 14 and re.search(r"\b(?:longer|wait|rows?|lines?|items?|entry|entries|cells?)\b", said, re.I):
        return True
    if state == "shown" and len(said.split()) <= 10 and not ASKS_RE.search(said) and (am.read(said).times or re.search(r"\b(?:it|that|this|those|them|these)\b", said, re.I)):
        return True
    if state == "shown" and len(said.split()) <= 25 and (len(said.split()) > 1 and not names_more(said, Wish(), "") or _POINTS_RE.search(said) or edits.UNDO_RE.search(said) or
                                                         edits.ABOUT_RE.search(said) and re.search(r"\bsteps?|\blast|\bfirst|\bwhere i|\bclick|\bpress|\btyp(?:e|ing)", said, re.I)):
        return True
    return bool(MIGHT_RE.search(said))


# "Whenever I open Calculator": what they do themselves isn't something that turns up on the screen, unless it is seeing it.
_I_DO_RE = re.compile(r"\b(?:whenever|(?:every|each|any) ?time|as (?:soon|often) as|the (?:moment|second|instant|minute)|when) i(?:'m| am)?\b(?! (?:\w+ )?(?:see|spot|notice|find|get (?:a|an|the|one|this|that)))", re.I)


# Jarvis's own subjects, and the verbs its other requests begin with: a sentence that names its own thing with one of these isn't about the showing.
_SUBJECTS_RE = re.compile(r"\b(?:timers?|alarms?|reminders?|music|songs?|playlist|podcast|news|weather|battery|volume|brightness|dark mode|percent of|what time is it|the time(?! (?:to|for)\b))\b", re.I)
_HALTS_RE = re.compile(r"\b(?:stop|pause|wait|hold|enough|quit|end|cancel|halt|kill|turn off|finish|done|cut)\b", re.I)   # with one of these it may be the playing that is to end
_ORDERS = set("open close quit launch send type write call text message email search google look find set turn switch lock mute put show check add press create make book order read tell play remind delete fix copy submit give".split())
FOR_NOW_RE = re.compile(r"\b(?:just|only) (?:for )?(?:this|the current) (?:run|time|once|one|go)\b|\b(?:for )?this (?:time|run|once) only\b|\bthis (?:one|1) time\b|\b(?:for|just) (?:now|today)\b|\bjust (?:this )?once\b", re.I)
_WENT_RE = re.compile(r"\b(?:stop\w*|paus\w*|finish\w*|end(?:ed)?|wrong|work(?:ed)?|happen\w*|rounds?|times|fail\w*|quit|br[eo]ak?e?|successful\w*|anything|running|errors?|mistakes?|went|(?:go|gone) (?:in|through|well)|did (?:it|you|that))\b", re.I)
# "Your turn", "what have you picked up", "did you manage it": about Jarvis and what it was shown, whatever else is in it.
_MINE_RE = re.compile(r"\byour (?:turn|go|side)\b|\bover to you\b|\byou(?:'ve| have)? (?:just |actually )?(?:did|do|does|got|get|pick\w*|see|saw|learn\w*|manage\w*|ran|stop\w*|quit|paus\w*|fail\w*|finish\w*|understood|understand|remember|know)\b", re.I)
_CALLED_RE = re.compile(r"^\W*(?:(?:hey|ok(?:ay)?|jarvis|now|so|and|no|then|please|just|yes|actually|oh)\W+)*", re.I)


# Said of rounds, of steps and of where the entries come from, however it begins: "put in the numbers from the second column", "finish each round at the tab".
_OF_ROUNDS_RE = re.compile(r"\b(?:rounds?|each|every|per|one (?:at a time|by one|after another)|steps?|clicks?|typing|the (?:rest|others|remaining|next one)|column|clipboard|copied|spread ?sheet|sheet|csv|xlsx|txt|list|table|the (?:whole )?lot)\b", re.I)


# What a shortcut (shortcuts.py) can be for that nobody means about a showing: each has its own object, an app, a person, a sum, a place. Not in it: what is
# pressed, held, typed, copied, run, recorded or paused, the errors of what ran, and tables. A showing consists of these.
OWN_TOOLS = frozenset("""open_app quit_app open_url open_on_site open_chat open_chrome_profile browser_search browser_new_tab scroll arrange_window switch_desktop lock_screen sleep_display dim_screen brighten_screen
message_chat call_chat check_whatsapp catch_up_chat send_file_chat send_to_phone calculate set_reminder set_alarm remind_when_open alert_me add_rule add_exam add_deadline add_day_plan plan_day note_to_self get_events
whats_due list_exams daily_briefing find_flights movie_showtimes check_stocks watch_stock watch_price research_web distance_from_home directions_from_home find_document find_files find_screenshot find_saved_page save_page
clean_downloads play_song_number youtube_today youtube_subscribers list_running_apps time_spent memory_use join_meeting create_file write_code""".split())


def certain(said: str, state: str, demo: dict | None = None, last: str = "", routines=()) -> bool:
    """A plain order that a shortcut carries out without the model, about a thing of its own: it doesn't wait for a reading, whatever is going on. Asked
    first, the model cost these 0.3-0.6 s each, and once took "save this page" after a showing for "save this" (26 December)."""
    from jarvis import intent, shortcuts
    from jarvis.tools import TOOLS
    if quick(said, state) or not (calls := shortcuts.match_steps(said) or shortcuts.match(said)):
        return False
    calls = calls if isinstance(calls, list) else [calls]
    rest = intent.outside(said, calls)  # what a message says or a search is for is no word about the showing
    if rest != said:
        rest = re.sub(r"\b(?:that|saying)\W*$", "", rest)   # "tell Mom that ..."
    acts = any(getattr(TOOLS.get(c.name), "action", False) for c in calls)
    return (all(c.name in OWN_TOOLS for c in calls) or bool(_SUBJECTS_RE.search(rest))) and not (
        intent.conflict(said, calls, acts) or intent.POINTS_RE.search(rest) or re.search(r"\b(?:again|same|once more)\b", said, re.I) or
        edits.UNDO_RE.search(rest) or ends.clause(rest) or ends.TELLS_RE.search(rest) or ends.FOREVER_RE.search(rest) or
        demo and (edits.direct(rest, demo, last) or edits.mentions(re.sub(r"^\W*\w+", "", rest), demo)) or any(_named(n, rest) for n in routines))


def elsewhere(said: str, state: str, demo: dict | None = None, last: str = "", routines=()) -> bool:
    """Plainly an ordinary request, told by its words alone: then it isn't held up by a question to the model. Asked in every short sentence for three
    minutes after a showing, that question made "open Safari" 0.6 s slower. In doubt it says no: only what is an order or a question of another kind
    is let past."""
    from jarvis import shortcuts
    if quick(said, state) or demo and (edits.direct(said, demo, last) or edits.mentions(said, demo)) or any(_named(n, said) for n in routines):
        return False
    if edits.UNDO_RE.search(said) or ends.clause(said) or ends.TELLS_RE.search(said) or ends.FOREVER_RE.search(said) or MIGHT_RE.search(said) or KEEP_RE.search(said) or _MINE_RE.search(said):
        return False
    if _SUBJECTS_RE.search(said):
        return True
    if _OF_ROUNDS_RE.search(said):
        return False
    a = am.read(said)
    if a.seconds or a.times or a.speed or a.faster:
        return False
    if shortcuts.match(said):
        return not re.search(r"\b(?:it|that|this|again)\b", said, re.I)
    if ASKS_RE.search(said) and not _REQUEST_RE.match(said):
        return not _WENT_RE.search(said)
    verb = re.search(r"[a-z][a-z']*", _REQUEST_RE.sub("", _CALLED_RE.sub("", said)).lower())
    return bool(verb) and verb[0] in _ORDERS and len(said.split()) > 1 and not re.search(r"\b(?:it|that|this|those|them|these)\W*$|\b(?:give|play|do|put|write|type) (?:it|that|this|them)\b", said, re.I)


def parse(reply: str) -> dict:
    if "{" not in reply and re.match(r'\W*"?do"?\s*:', reply):  # the braces are left out now and then
        reply = "{" + reply.strip().rstrip("}") + "}"
    m = re.search(r"\{.*\}", reply, re.S)
    try:
        out = json.loads(m[0]) if m else {}
    except ValueError:
        w = re.search(r'"do"\s*:\s*"(\w+)"', reply)  # cut off or mistyped after the part that matters most
        out = {"do": w[1]} if w else {}
        if w and (each := re.search(r'"each"\W{1,4}"(click|tell|count)"', reply)):
            out["each"] = each[1]
    return out if isinstance(out, dict) else {}


def check(said: str, got: dict) -> Wish:
    """The reading, held to what was said."""
    plain = re.sub(r"[^a-z0-9 ]+", " ", said.lower())
    wish = Wish(do=got.get("do") if got.get("do") in ACTS else "none")
    if wish.do == "none":
        return wish
    a = am.read(said)
    for k in ("seconds", "times", "extra", "only", "total", "speed", "faster", "gap", "every"):
        setattr(wish, k, getattr(a, k))
    if wish.times and isinstance(got.get("times"), int) and got["times"] != wish.times and re.search(rf"(?<![\d.]){got['times']}(?![\d.])", am.plain(said)):
        wish.times = got["times"]  # "twenty in all, that was one, so nineteen more": several were said, and which one counts is a matter of meaning
    if wish.speed is None and wish.faster is None and got.get("pace") in ("up", "down") and wish.do == "change" and not (a.times or a.seconds or a.total or a.extra):
        wish.faster = 1.3 if got["pace"] == "up" else 1 / 1.3
    wish.unclear = "later" if a.later else "amount" if a.unread else ""
    spoken = lambda text: all(w in plain.split() for w in re.findall(r"[a-z0-9]+", str(text).lower()))
    if (name := str(got.get("name") or "").strip(" .\"'")) and spoken(name):
        wish.name = name
    if wish.do == "save" and not wish.name and (m := re.search(r"\b(?:as|(?:call|name) (?:it|this|that)|(?:under|by|it|this|that) the name(?: of)?)\s+(?!well\b|usual\b|(?:i|you|we)\b)(?:my |the |a )?([\w' ]{2,40}?)(?: (?:please|jarvis|routine)| and (?:keep|hang|hold|store|save|remember)\b.*)*\W*$", said, re.I)):
        wish.name = m[1].strip()
    wish.exact = bool(re.search(r"\bexact|\bprecise|\bidentical|\bsame (?:timing|places|spots)", said, re.I))
    wish.rows = (bool(got.get("rows")) and bool(re.search(r"\b(?:row|item|line|entry|entries|cell|next|each|every)", said, re.I))) or None
    wish.apps = bool(re.search(r"\bin both\b|\b(?:both|two|three|several|many|different|other|multiple) (?:apps|programs)\b|\bacross\b", said, re.I)) or \
        bool(got.get("apps")) and bool(re.search(r"\b(?:apps?|both|between|several|two|then|other)\b", said, re.I))
    if (where := str(got.get("where") or "").strip()) and spoken(where) and re.search(r"\b(?:desktop|space|screen|window|monitor|display|tab)\b", where, re.I):
        wish.where = where
    elif m := re.search(r"\b(?:the |my )?other (?:\w+ )?(?:window|screen|desktop|display)\b|\bdesktop (?:\d+|one|two|three|four|five|six)\b", said, re.I):
        wish.where = m[0]
    if got.get("each") in ("click", "tell", "count") and wish.do in ("watch", "go", "change", "done", "save") and not (wish.every or wish.gap):   # "every ten seconds" is round after round
        wish.each = got["each"]
    wish.for_now = bool(FOR_NOW_RE.search(said))
    if (source := str(got.get("source") or "").strip(" .\"'")) and spoken(source) and wish.do in ("go", "run", "edit", "change", "resume"):
        wish.source = source
    return wish


# Whole sentences that need no reading: a stop must not wait for a model. Closed sets, nothing else.
_FILL = r"(?:(?:ok(?:ay)?|jarvis|please|now|no|hey|right|just)[\s,.!]+)*"
STOP_RE = re.compile(rf"^\W*{_FILL}(?:stop|halt|enough|abort|cancel|that'?s enough|stop (?:it|that|this|there|now|everything|playing|repeating|the replay|doing (?:that|this|it)))(?:[\s,.!]+(?:please|jarvis|now|stop|thanks?|it))*\W*$", re.I)
PAUSE_RE = re.compile(rf"^\W*{_FILL}(?:pause|wait|freeze|hold it|hold on|hang on|one (?:sec|second|moment)|pause (?:it|that|this|there))(?:[\s,.!]+(?:please|jarvis|now|a (?:sec|second|moment|minute)))*\W*$", re.I)
RESUME_RE = re.compile(rf"^\W*{_FILL}(?:resume|continue|carry on|go on|keep going|unpause)(?:[\s,.!]+(?:please|jarvis|now))*\W*$", re.I)


WATCH_RE = re.compile(rf"^\W*{_FILL}(?:watch (?:me|this|closely)|learn (?:this|from me)|(?:learn|remember) how (?:to|i) do this)(?:[\s,.!]+(?:please|jarvis|now|closely|carefully))*\W*$", re.I)


def quick(said: str, state: str) -> Wish | None:
    if state == "" and WATCH_RE.match(said):
        return Wish(do="watch")
    if state in ("playing", "paused"):
        for r, do in ((STOP_RE, "stop"), (PAUSE_RE, "pause"), (RESUME_RE, "resume")):
            if r.match(said):
                return Wish(do=do)
    return None


SOURCE_PROMPT = """Someone tells an assistant that repeats some steps: "{said}"
If the sentence says where the values for each round come from (a spreadsheet, one of its tabs or columns, a file, a copied list, or several names, numbers or things said in a row), copy all of those words out of the sentence, just as they stand there. Otherwise write NONE.
Example: "run it for each address in the file clients" -> the file clients
Example: "do it for red, green and blue" -> red, green and blue
Example: "once for Kim, once for Lee, then we're done" -> Kim, once for Lee
Example: "open tab two of my stock file and enter the codes" -> tab two of my stock file
Example: "a new one every round, in this order: oak, elm, ash" -> oak, elm, ash
Example: "enter five, fifteen and fifty instead" -> five, fifteen and fifty
Example: "click Save, then Next, then Close" -> NONE
Example: "do it for ten minutes" -> NONE
Answer:"""


FROM_RE = re.compile(r",[^,]+(?:,| and )|\b(?:from|in|of|on|with|use) (?:the |my |a |that |those )?(?:[\w']+ ){0,3}(?:files?|spread ?sheet|sheet|workbook|csv|xlsx|txt|column|tab|table|list|clipboard|pdf|document|notes?)\b|\bcopied\b", re.I)


def source(said: str, ask) -> str:
    got = ask(SOURCE_PROMPT.format(said=said.replace('"', "'"))).strip().splitlines()
    words = lambda s: re.findall(r"[a-z0-9]+", s.lower())
    if got and not set(words(got[0])) - {"the", "this", "that", "list", "table", "rows", "file"}:
        return ""  # "down the list" is the one on the screen they are working in
    return got[0].strip(" .\"'") if got and words(got[0]) and not re.match(r"\W*none\b", got[0], re.I) and set(words(got[0])) <= set(words(said)) else ""


KINDS = {"appears": ends.TEXT, "disappears": ends.DISAPPEARS, "enabled": ends.ENABLED, "app": ends.APP, "content": ends.CONTENT, "complete": ends.COMPLETE, "user": ends.USER, "unclear": ends.UNCLEAR}
QUESTION = """Jarvis, an assistant on a Mac, can learn by being shown: the person does something with their own mouse and keyboard while Jarvis watches, and Jarvis then repeats those clicks and keys.
You are told what is going on and what the person says. Which is it? Reply with one line of JSON and nothing before it. "do" is one of:
{choices}
{fields}
Examples (the steps in them are: {steps}):
{examples}"""


def question(said: str, state: str, about: str, routines, demo, at, broken=False) -> tuple[Prompt, dict]:
    """The question, and the acts that are possible now."""
    from jarvis.demo import lessons
    now = "playing" if state == "paused" else state
    choices = {**CHOICES[now], **({"show": _KEPT["show"], "drop": "drop: forget what was shown for good, only when they speak of forgetting or deleting it"} if now == "playing" else {"watch": "watch: they begin the showing again from the start"} if now == "watching" else {}),
               **({"retry": RETRY, "watch": "watch: they will show the whole task anew"} if state == "paused" else {})}
    fixed = QUESTION.format(choices="\n".join([*choices.values(), NONE]), fields=lessons.FIELDS, steps=lessons.STEPS, examples=lessons.always(state))
    if broken:
        choices["resume"] = GO_ON
    volatile = f"Right now: {about}"
    if demo and state != "watching":
        volatile += "\nThe steps now: " + ", ".join(f"{i} {steps.words(s, demo)}" for i, s in enumerate(edits.listed(demo)[:30], 1)) + "." + (f" It is at step {at}." if at else "")
    if routines:
        volatile += f"\nSaved routines: {', '.join(routines[:20])}."
    if broken:
        volatile += f"\nAlso possible: {GO_ON}"
    s = said.replace('"', "'")
    if near := lessons.alike(state, s):
        volatile += f"\nExamples most like what they say:\n{near}"
    out = Prompt(f'{fixed}\n{volatile}\nThe person says: "{s}"')
    out.messages = [{"role": "system", "content": fixed, "volatile": volatile}, {"role": "user", "content": f'The person says: "{s}"'}]
    return out, choices


def understand(said: str, state: str, about: str, routines: list[str], ask, demo: dict | None = None, at: int | None = None, last: str = "", broken: bool = False) -> Wish:
    """ask(prompt) -> the model's words. demo, at: what was shown and the step it is at. The model says what is meant; what is checked here is only what
    can be checked: numbers, names and steps against the words, and that nothing is pressed or stopped by mistake."""
    if wish := quick(said, state):
        return wish
    asked, choices = question(said, state, about, routines, demo, at, broken)
    got = parse(ask(asked))
    if state == "shown" and got.get("do") in ("run", "again", "resume", "change") and not (broken and got["do"] == "resume") and not (got["do"] == "run" and _saved_one(said, routines)):
        got = {**got, "do": "go", "name": ""}  # what was just shown, not a routine of that list
    if got.get("each") in ("click", "tell", "count") and (got.get("do") not in choices or state in ("playing", "paused") and got["do"] == "edit" and got["each"] != "click"):
        got = {"do": {"": "watch", "shown": "go", "watching": "go"}.get(state, "change"), "each": got["each"]}   # it said what to do each time in the wrong place
    if state in ("shown", "watching") and got.get("do") in ("go", "watch") and not got.get("each") and LOOKS_FOR_RE.search(said):
        got = {**got, "do": "go", "each": "click"}
    if state in ("playing", "paused") and got.get("do") in ("go", "run", "continue"):
        got = {**got, "do": "resume" if state == "paused" else "change"}
    if "pace" not in got and isinstance(got.get("speed"), (int, float)) and got["speed"] != 1:
        got["pace"] = "up" if got["speed"] > 1 else "down"
    if got.get("do") not in choices or got["do"] == "none":
        return _missed_stop(said, state, ask)
    wish = check(said, got)
    if (n := got.get("times")) and isinstance(n, int) and not (wish.times or wish.seconds) and re.search(rf"(?<![\d.]){n}(?![\d.])", am.plain(said)) and wish.do in ("go", "run", "change", "resume"):
        wish.times, wish.extra, wish.unclear = n, got.get("extra") is True, ""  # "not more than twelve"
    if wish.do in ("run", "delete") and not wish.name:  # "timesheet time": called by one of its words
        known = str(got.get("name") or "").lower()
        some = [r for r in routines if _named(r, said)] or [r for r in routines if r.lower() == known and _words(r) & _words(said)] or _partly(said, routines)
        wish.name = some[0] if len(some) == 1 else ""
    asks = bool(ASKS_RE.search(said)) and not _REQUEST_RE.match(said)
    if wish.faster is None and wish.speed is None and got.get("pace") in ("up", "down") and wish.do in ("go", "run", "change") and not (wish.do == "change" and (wish.times or wish.seconds)):
        wish.faster = 1.3 if got["pace"] == "up" else 1 / 1.3
    if wish.do == "stop" and state in ("playing", "paused") and got.get("until") and ends.clause(said):
        wish.do = "change"  # "stop when it says paid" is an ending, not a stop
    if wish.do in ("go", "run", "change", "resume", "done", "watch") and not (wish.each and not re.search(ends.STRONG, said, re.I) and not re.search(r"\b(?:stop|end|finish|quit)\b", said, re.I)):
        _until(said, got, wish)   # "press it when it shows up" says when to press, not when to end
    if demo and state in ("shown", "playing", "paused") and wish.do in ("go", "edit", "change", "skip"):
        _steps(said, got, wish, demo, at, last, ask)
    if wish.do in ("go", "edit", "run") and (wish.source or not wish.until) and FROM_RE.search(said):
        # The reading leaves out part of it now and then: "the budget workbook", where they said which tab. Then another one would be entered.
        full = source(said, ask)
        if len(full.split()) > len(wish.source.split()) and not am.read(full).seconds:
            wish.source = full
    if wish.source and wish.each:
        wish.each = ""   # "use each figure in the sheet" is round after round, not waiting for something to come up
    if wish.do == "edit" and got.get("op") == "redo" and not wish.edits:
        wish.times = None   # "let me show you once more": that is no round to begin
    if wish.do == "undo":
        wish.edits = ()
    if wish.do == "status":
        wish.aspect = got["aspect"] if got.get("aspect") in ("left", "count", "step", "why", "waiting", "last", "wrong", "found", "missed", "general") else aspect(said, ask, demo)
        if wish.aspect in ("missed", "last") and re.match(r"\W*(?:\w+[\s,]+)?why\b", said, re.I):
            wish.aspect = "why"
    return _held(said, state, wish, about, routines, asks, ask)


HALT = '''An assistant is clicking and typing on someone's computer for them right now. The person says: "{said}"
Do they want the clicking to end (STOP), to be held for a moment (PAUSE), or are they saying something else, such as a question, praise or an order about some other thing (OTHER)? Reply with one word.'''


def _to_others(said: str, about: str, ask) -> bool:
    """ "The speed limit's thirty here", said to someone else in the room, isn't thirty rounds. Asked only when something else is named."""
    second = SECOND["playing", "change"]
    return bool(names_more(said, Wish(do="change"), about)) and bool(re.search(second[1], ask(second[0].format(said=said.replace('"', "'"))), re.I))


def _says_when(said: str) -> bool:
    """ "Stop when it says paid". "Quit messing with my screen" and "we stop at the bakery" have no such word: they don't say what ends it."""
    return bool(clause := ends.clause(said)) and not re.match(r"stop|end|finish|quit|halt", clause, re.I)


def _missed_stop(said: str, state: str, ask) -> Wish:
    """While it plays, a short sentence that was taken for nothing is asked about once more: a stop that isn't obeyed is the worst thing to miss."""
    if state != "playing" or len(said.split()) > 9 or ASKS_RE.search(said) and not _REQUEST_RE.match(said) or _OTHERS_RE.search(said) or _SUBJECTS_RE.search(said) \
            or _says_when(said) or re.search(r"\b(?:don'?t|do not|never) (?:\w+ )?(?:stop|pause)\b", said, re.I) or (first := (_CALLED_RE.sub("", said).lower().split() or [""])[0]) in _ORDERS and not _HALTS_RE.match(first):
        return Wish()
    word = (re.findall(r"\b(stop|pause|other)\b", ask(HALT.format(said=said.replace('"', "'"))), re.I) or ["other"])[-1].lower()
    return Wish(do=word) if word != "other" else Wish()


def _until(said: str, got: dict, wish: Wish):
    """What ends it, as the model read it. The words looked for must have been said, else it is asked about."""
    kind = KINDS.get(got.get("until"))
    if kind is None:
        if ends.TELLS_RE.search(said) and not wish.amount():
            wish.forever = True
        elif re.match(ends.STRONG, ends.clause(said), re.I) and not wish.amount():
            wish.unclear = wish.unclear or "end"  # an ending was said that the model didn't give: asked about, never dropped
        return
    part = ends.clause(said) or said
    if kind == ends.USER and re.match(ends.STRONG, part, re.I) and not (ends.SELF_RE.search(part) or ends.TELLS_RE.search(said) or ends.FOREVER_RE.search(said)):
        kind = ends.UNCLEAR  # "until the noise outside dies down": nobody said that they will stop it
    if kind == ends.USER:
        if not (ends.SELF_RE.search(said) or ends.TELLS_RE.search(said) or ends.FOREVER_RE.search(said) or re.match(ends.STRONG, part, re.I) or re.search(r"\b(?:stop|enough|end|finish|quit|forever|endless\w*|limit)\b", said, re.I)):
            return   # "whenever you're ready, start": nobody spoke of its end
        wish.forever = not (wish.times or wish.seconds)
        return
    # Coming and going are opposites, so there the words decide, not the model: "as long as it says loading" ends when that is gone.
    goes, comes = re.search(ends.GOES, part, re.I), re.search(ends.COMES, part, re.I)
    if kind == ends.TEXT and (goes and not comes or not goes and re.match(r"(?:as long as|so long as|while)\b", part, re.I)):
        kind = ends.DISAPPEARS
    elif kind == ends.DISAPPEARS and comes and not goes and re.match(r"(?:until|till|til|'til|when|once|if)\b", part, re.I):
        kind = ends.TEXT
    elif kind == ends.TEXT and re.search(r"\bcan (?:\w+ )?(?:press|click|push|hit|tap|be (?:pressed|clicked))\b|\bclickable\b", part, re.I):
        kind = ends.ENABLED
    if kind == ends.TEXT and re.search(ends.FINISHES, str(got.get("what") or "").strip(" .\"'"), re.I) and not re.search(r"\b(?:sa(?:y|ys|id|ying)|read(?:s|ing)?|words?|text|message|label|appears?|shows?|pops?)\b", part, re.I):
        kind = ends.COMPLETE   # what is waited for is that it finishes, not those words
    what = re.sub(r"^(?:the|that|a|an|this|my)\s+|\s+(?:button|window|dialog(?: box)?|message|text|word|words|label|icon|pop ?up|banner|screen|page|app)$", "", str(got.get("what") or "").strip(" .\"'"), flags=re.I)
    if kind == ends.UNCLEAR or kind in ends.NAMED | {ends.APP} and not (what and ends._spoken(what, said)):
        if kind == ends.APP and re.search(r"\bload", part, re.I):
            wish.until = ends.End(ends.APP, change="loaded", evidence=part).data()
        else:
            wish.unclear = wish.unclear or "end"
        return
    change = ""
    if kind == ends.APP:
        change = "closes" if re.search(r"\b(?:clos|quit|shut|crash|exit|gone)\w*", said, re.I) else "opens"
    wish.until = ends.End(kind, what=what if kind in ends.NAMED | {ends.APP} else "", change=change, evidence=part).data()
    if kind == ends.CONTENT and re.search(r"\b(?:rows?|items?|lines?|entry|entries|cells?|records?|list|table|sheet)\b", said, re.I):
        wish.rows = wish.rows or True


def _steps(said: str, got: dict, wish: Wish, demo, at, last, ask):
    """Which steps, and what becomes of them. A number that was said wins over the model's."""
    n, op = len(edits.listed(demo)), got.get("op")
    if op in ("rows", "same"):
        wish.rows, wish.edits = op == "rows", ({"op": op, "steps": []},)
    elif op in edits.OPS and op != "none" and not (wish.gap is not None and not edits.mentions(said, demo) and not edits.numbers(said, demo)):
        meant = got.get("step") if isinstance(got.get("step"), list) else [got.get("step")]
        meant = [i for i in meant if isinstance(i, int) and 1 <= i <= n]
        if (counted := edits.numbers(said, demo)) and not (meant and (set(meant) <= set(edits.mentions(said, demo)) or op == "from" and min(meant) > max(counted))):
            meant = counted  # else both were said, a number and a step by name, and the model read which: "begin from the tab, the first two are done"
        if op == "until":
            meant = meant and [max(meant)]
        elif op in ("from", "redo"):
            meant = meant and [min(meant)]
        if not meant and at and op in ("longer", "shorter", "redo", "remove", "wait"):
            meant = [at]
        if meant and not (op in ("remove", "only") and len(set(meant)) == n > 1):
            wish.edits = ({"op": op, "steps": sorted(set(meant))},)
    elif wish.do in ("go", "change") and (change := edits.direct(said, demo, last)):  # "play it without the last step", should the model miss it
        wish.edits = (change,)
    elif wish.gap is None and not (FROM_RE.search(said) and (wish.source or got.get("source") or op == "source")) and (wish.do == "edit" or wish.do == "go" and edits.mentions(said, demo)):  # "it shouldn't press Done, now try": never begun with Done in it
        change = edits.read(said, demo, at, ask, last)
        if change and change["op"] != "none":
            wish.edits = (change,)
            wish.rows = {"rows": True, "same": False}.get(change["op"], wish.rows)
    if wish.do == "skip" and wish.edits and wish.edits[0]["steps"] != [at] and not wish.for_now:
        wish.do = "edit"  # a step named, and not the one it is at
    if wish.edits and wish.edits[0]["op"] in ("longer", "shorter", "wait"):  # the time said is that pause, not how long to go on
        wish.edits[0]["seconds"], wish.seconds, wish.extra = wish.seconds, None, False
        wish.faster, wish.speed, wish.unclear = None, None, "" if wish.unclear == "amount" else wish.unclear


def _held(said: str, state: str, wish: Wish, about: str, routines, asks: bool, ask) -> Wish:
    """Nothing begins, ends or changes that nobody asked for: the few things that hold whatever the model made of a sentence."""
    if asks and not wish.each and not (wish.times or wish.seconds or wish.until or wish.edits or wish.source or wish.unclear) and wish.do in ("go", "run", "edit", "change", "stop", "last_round", "again"):
        if state in ("playing", "paused"):  # a question starts and stops nothing
            return Wish(do="status", aspect=aspect(said, ask))
        return Wish(do="show" if state == "shown" and re.search(r"\byou\b.*\b(?:do|repeat|learn\w*|remember|know)\b", said, re.I) else "none")
    if wish.do == "go" and state == "shown" and not (wish.each or wish.amount() or wish.edits or wish.source or wish.unclear) and _orders_else(said, names_more(said, wish, about)):
        return Wish()
    if wish.do == "go" and wish.edits and not wish.amount() and not wish.unclear and not BEGIN_RE.search(_REFUSED_RE.sub("", said)):
        wish.do = "edit"  # what a step should be like, and no word to begin
    if wish.do in ("go", "watch") and wish.each not in ("tell", "count") and not wish.until and NOT_YET_RE.search(said):   # "just count, don't press anything" begins
        return Wish()
    if wish.do == "go" and wish.forever and not re.search(r"\b(?:stop|enough|end|finish|forever)\b", said, re.I) and \
            not (BEGIN_RE.search(said) and re.match(r"(?:until|till|til|'til|unless)\b", ends.clause(said), re.I) and not NOT_YET_RE.search(said)):  # "until I tell you" ends it, "I'll tell you when" holds it back
        second = SECOND["shown", "go"]
        if not re.search(second[1], ask(second[0].format(said=said.replace('"', "'"))), re.I):
            return Wish()
    if wish.do == "edit" and not wish.edits and (wish.amount() or wish.gap is not None):
        wish.do = "go" if state == "shown" else "change"  # how much or how often is no change to the steps
    if wish.do == "pause" and wish.faster:
        wish.do = "change"  # "that's too quick for me"
    if wish.source and state == "shown" and wish.do == "edit" and all(e["op"] in ("rows", "same") for e in wish.edits):
        wish.do, wish.edits, wish.rows = "go", (), None  # the next value from a file each round is no change to the steps
    if wish.do == "stop" and _OTHERS_RE.search(said):
        return Wish()  # the timer's, the music's
    if wish.do not in ("stop", "pause", "save", "none") and _SUBJECTS_RE.search(said) and not (wish.each or wish.edits or wish.source or wish.until or wish.forever):
        return Wish()
    if state == "" and wish.do in ("run", "show", "edit", "delete") and not wish.name and not _of_a_routine(said, routines) and not _partly(said, routines):
        return Wish()
    if state == "shown" and wish.each in ("tell", "count"):   # "keep an eye on the score": is that a thing on the screen?
        second = SECOND["shown", "tell"]
        if re.search(second[1], ask(second[0].format(said=said.replace('"', "'"))), re.I):
            return Wish()
    if state in ("playing", "paused") and wish.do == "change" and not (wish.until and _says_when(said) or wish.source or wish.each) and _to_others(said, about, ask):
        return Wish()
    if state == "" and wish.do == "watch" and not re.search(r"\bdemo(?:nstrat\w*)?\b|\b(?:my|the) (?:clicks|steps|moves)\b", said, re.I):
        second = SECOND["", "watch"]
        reply = ask(second[0].format(said=said.replace('"', "'"), state=about))
        sure = re.search(second[1], reply, re.I)
        if not sure and (re.search(r"\belse\b", reply, re.I) or not LOOKS_FOR_RE.search(said)):
            return Wish()
        if not sure or sure[1].lower() == "point":
            wish.each = wish.each or "click"
    return wish


def _orders_else(said: str, other: list[str]) -> bool:
    """ "Copy the first line" begins with a verb of Jarvis's other requests, and no "it" or "that" says it is about what was shown."""
    first = next(iter(re.findall(r"[a-z][a-z']*", _REQUEST_RE.sub("", _CALLED_RE.sub("", said)).lower())), "")
    return first in other and first in _ORDERS and not re.search(r"\b(?:it|that|this|those|them|these|same|again)\b", said, re.I)


def _partly(said: str, routines) -> list[str]:
    """The routines one of whose telling words was said: "timesheet time" with one called weekly timesheet."""
    words = set(re.findall(r"[a-z]{4,}", said.lower()))
    return [r for r in routines if words & (_words(r) - _PLAIN)]


_PLAIN = set("open close make update export import send check clean start stop write daily weekly monthly morning evening file files photo photos report mail email list music note notes".split())


def _saved_one(said: str, routines) -> bool:
    """A routine of the list, and not what was shown just now: "repeat what I just showed you"."""
    return any(_named(n, said) for n in routines) or bool(re.search(r"\broutines?\b|\btaught\b|\b(?:yesterday|\w+day|last (?:week|month|time|night)|earlier|this morning)\b", said, re.I))


def _of_a_routine(said: str, routines) -> bool:
    return bool(OF_ROUTINES_RE.search(said)) or any(_named(n, said) for n in routines)


NOT_YET_RE = re.compile(r"\b(?:don'?t|do not|not|never|without) (?:\w+ ){0,3}(?:yet|anything|nothing)\b|\bnot yet\b|\b(?:don'?t|do not) (?:start|begin|run|play|go)\b", re.I)
# What else can be stopped here, by name. Nothing wider: judged by "names some other thing", "stop the bloody thing" and "stop the damn mouse"
# weren't obeyed, and a stop that isn't obeyed is far worse than a playing that ends by mistake.
_OTHERS_RE = re.compile(r"\b(?:stop|cancel|end|turn off|kill) (?:the |my |that |this )?(?:\w+ )?(?:timer|alarm|music|song|playlist|podcast|video|radio|reminder|call|meeting)\b", re.I)
KEEP_RE = re.compile(r"\bkeep (?:it|this|that)(?! (?:up|on|at|\w+ing|the same)\b)|\bfor later\b|\bdon'?t (?:lose|forget) (?:it|this|that)\b|\b(?:remember|save|store|name|call) (?:it|this|that|these|those)\b|\bkeep (?:it|this|that) as\b", re.I)
_SHOWS_RE = re.compile(r"\b(?:how|what|as|while) i(?:'m| am)?\b.*\b(?:do|doing|fill|make|perform|click|type|press|go|going|sort|enter|add|move)\b|\bmy (?:steps|clicks|moves|actions)\b|\bdemo(?:nstrat\w*)?\b|\beyes on\b", re.I)
_FIRST_ME_RE = re.compile(r"\b(?:i'?ll|i will|i'm (?:going to|gonna)|let me(?! know\b)|i do)\b.*\b(?:you|yours?|jarvis)\b", re.I)
_REFUSED_RE = re.compile(r"\b(?:shouldn'?t|don'?t|do not|needn'?t|no need to|not to|never) (?:\w+ )?(?:do|start|begin|go|run|repeat) (?:it|that|this|the)?|\b(?:start|begin|go|run|play|pick (?:it )?up)\b(?: \w+)? (?:from|at|with)\b|\bgo (?:as far|no further|up to)\b", re.I)
BEGIN_RE = re.compile(r"\b(?:start|begin|go|play|run|again|repeat|loop|keep)\b|\bdo what i\b|\bdo (?:it|that|this|the (?:whole|rest|same)|everything|all)\b|\btimes\b", re.I)
# "When you start again" and "have a go" ask nothing; "just to check, what are you going to do" and "tell me what you'll do" ask.
ASKS_RE = re.compile(r"^\W*(?:(?:jarvis|hey|um+|uh+|so|and|wait|ok(?:ay)?|but|hang on)[\s,.]+)*(?:(?:why|how|what|what's|which|where|did|is|are|was|were|has|do you|does|can|could|will|would)\b|when(?!ever\b| (?:you|i|we|it|that|this|the)\b)|have(?! (?:a|an|another|one)\b))"
                     r"|^[^,;.?!]*[,;.?!] *(?:so |and |but )?(?:why|how|what|which|where|when) (?:are|is|was|were|do|does|did|will|would|have|has)\b|\b(?:tell|remind) me (?:what|how|why|when|which)\b"
                     r"|^\W*(?:(?:jarvis|hey|um+|uh+|so|and|wait|ok(?:ay)?|but)[\s,.]+)*if (?:i|we)\b.*\b(?:will|would|could|might|do|are) you\b", re.I)
_REQUEST_RE = re.compile(r"^\W*(?:(?!what|how|why|when|where|which)\w+ ){0,2}?(?:can|could|will|would) you\b", re.I)
_POINTS_RE = re.compile(r"\b(?:do|repeat|give|run|play|go|keep|loop|have|try|start|carry|continue|redo|hit|take)\b.*\b(?:it|that|this|those|same|again|whole thing)\b", re.I)   # its object is what was shown

# It names the subject first, then the kind: asked for the kind alone it took half of these wrongly (measured 2026-12-24, 56 of 89 against 74).
ASPECT_PROMPT = """An assistant is clicking and typing on a computer for someone, the same steps over and over: {steps}. While it does, they ask it: "{said}"
First name what the question is about in a few words, then give its kind, like: the rain - OTHER. Kinds:
LEFT: how long or how many rounds it still needs, when it will be done
COUNT: how many rounds it has done, how long it has been at it
STEP: which step it is at, whether it has reached one
WHY: why it stopped, paused or ended
WAITING: what it is waiting for
LAST: whether the last round worked
WRONG: errors, what failed
GENERAL: how it is going, whether it is still running
OTHER: something in the world that has nothing to do with this clicking (weather, sport, people, messages, music, facts)"""
_CUES = (("wrong", r"wrong|errors?|fail\w*|br(?:eak|oke|oken)|problems?"), ("waiting", r"wait\w*|hold(?:ing)?[- ](?:\w+ )?up|stuck"), ("step", r"steps?"), ("last", r"last (?:one|round|time)"), ("why", r"why|reason|pause(?:d)? it"))


def aspect(said: str, ask, demo=None) -> str:
    from jarvis.demo import steps
    found = re.findall(r"\b(left|count|step|why|waiting|last|wrong|general|other)\b",
                       ask(ASPECT_PROMPT.format(said=said.replace('"', "'"), steps=steps.describe(demo, 5) if demo else "clicks and keys")), re.I)
    about = found[-1].lower() if found else "general"
    if about == "general":  # what it calls general although the word is there
        about = next((k for k, w in _CUES if re.search(rf"\b(?:{w})\b", said, re.I)), about)
    return about


# Words that say to repeat, how often, how fast and how: none of them names a thing. A replay presses real buttons, so a sentence with any other
# word in it ("open Safari again") isn't taken for "again", which is just what the model does take it for.
_ONLY_REPEATS = set("""do does doing did done it its this that these those them thing things same what i i'm i've im ive me my you your you're just showed shown show taught again
once twice thrice more another over and on off of in at to for from with without then now ok okay please jarvis hey um uh so well right alright yes yeah a an the all let's lets can could would will want need
like exactly precisely as is was be have has had go going gone goes start begin run play playing back replay repeat repeating redo keep keeps carry continue continuing try perform execute mimic make time times
round rounds loop loops repetition repetitions rep reps gap gaps pause pauses delay break breaks no any but of too also some between each every after wait waiting fast faster quick quicker quickly slow slower slowly bit little lot
much way speed pace timing normal original regular real half double full whole straight nonstop non stop forever indefinitely continuously endlessly until till by through way thing work part bit one's how
second seconds sec secs minute minutes min mins hour hours hr hrs quarter first top beginning step steps clicks click clicking press pressing keys key typing type moves movements actions action sequence there here up percent x
other next row rows item items line lines entry entries window desktop screen display few couple several dozen thousand once just only total altogether seem still while nice good great perfect thanks thank actually sorry about around some set sets button buttons field fields box typed letters part parts bits everything
skip skipping drop dropping remove removing leave leaving omit ignore ignoring cut undo change changes changed put take taking restore revert pausing without wrong right different differently use using instead add include included each reading out down along onto into process pattern limit list pages page ones total overall altogether extra additional words quarters own yourself word plan order orders bother trouble spend stay want wanted
let get gets rid quit mean including end ends onward onwards shouldn't needn't touch tad notch smidge hair ahead except minus afresh next beginning starting ending middle mouse keyboard control moment second last final third fourth fifth sixth seventh eighth ninth tenth else rest give hand over
current currently don't dont not never still yet why how many much when which who are were did does left remaining already until've there's what's isn't aren't wasn't didn't haven't won't can't unless instead except besides only but if or
later longer shorter through finish finished straight back off away we us our""".split())


def _command(said: str) -> str:
    """Without the reasons given along with it: "hurry up, you're going like a snail"."""
    said = re.sub(r"\bi (?:only |just )?(?:did|clicked|pressed|typed|used|needed)\b[^,.;]*", "", said, flags=re.I)
    said = re.split(r"\b(?:while|because|cos|since|so (?:that )?) ?(?:i|we)\b|\b(?:just|only) to\b", said, flags=re.I)[0]
    parts = [p.strip() for p in re.split(r"[,.;!?]+", said) if p.strip()]
    tells = [p for p in (_CALLED_RE.sub("", p) for p in parts) if p and not re.match(r"(?:the|i(?! (?:mean|want|need|said)\b)|i'(?!d like)\w+|it|it's|its|that's|you're|you've|my|there's|we|he|she|they|cos|because)\b", p, re.I)]
    return ", ".join(tells or parts)


def names_more(said: str, wish: Wish, about: str) -> list[str]:
    """The words in it that are about something else than repeating what was shown."""
    said = am.plain(_command(said))
    left = re.split(ends.CUE_RE.pattern, said.lower())[0] if wish.until or wish.forever or wish.unclear == "end" else said.lower()
    known = _ONLY_REPEATS | set(am.ONES) | set(am.TENS) | {"hundred", "couple"} | set(re.findall(r"[a-z']+", f"{about} {wish.where} {wish.source}".lower()))
    return [w for w in re.findall(r"[a-z][a-z']*", left.replace("\u2019", "'")) if w not in known and (w.endswith("'s") or w.split("'")[0] not in known) and w not in ("that's", "it's", "here's", "there's", "let's")]


OF_ROUTINES_RE = re.compile(r"\b(?:routines?|taught|teach|show(?:ed|n)|(?:me|i'm) showing|learn(?:ed|t))\b", re.I)
# Beginning to watch, and pressing things, are asked about twice: taking an ordinary request for one of them is worse than missing it.
SECOND = {  # (question, what the answer must look like for it to stand (for "tell" and "change": to fall), what it is otherwise)
    ("playing", "change"): ('''Jarvis is repeating some clicks on a computer for someone. Sort what is said in the room meanwhile: OTHER when it is about any other thing (weather, food, people, travel, music, mail, facts, other apps or devices), CLICKS when it can only be meant for the clicking.
"has the postman been yet" OTHER
"a bit quicker" CLICKS
"the train stops at Leeds" OTHER
"skip that one" CLICKS
"put some music on" OTHER
"what's taking so long" CLICKS
"how long do eggs take" OTHER
"until the list is empty" CLICKS
"we should start dinner at six" OTHER
"leave out the save button" CLICKS
"what's the longest river" OTHER
"you typed it in the wrong box" CLICKS
"I couldn't stop crying at that film" OTHER
"how many are done" CLICKS

Now this one, answer with the one word OTHER or CLICKS and nothing else: "{said}"''', r"\bother\b", "none"),
    ("shown", "go"): ('''Someone has shown an assistant some clicks that it can repeat. Now they say: "{said}"
They will say something more later. Will that be when to END, so that it begins clicking now, or when to BEGIN, so that it holds back until then?
"carry on till I say so" END
"I'll say when it's time to start" BEGIN
"off you go, I'll tell you when it's enough" END
"wait for my word" BEGIN
"I'll let you know when" BEGIN
"start, and I'll let you know when" END
Reply with one word.''', r"\bend\b", "none"),
    ("shown", "tell"): ('''Someone has just shown an assistant a thing on their computer screen. Now they say: "{said}"
Is the assistant to look out for something on that screen, like the thing they showed (SCREEN), or to follow something out in the world, like news, scores, mail, prices, weather or a person (WORLD)? Reply with one word.''', r"\bworld\b", "none"),
    ("", "watch"): ('''Someone says to their assistant: "{said}"
Is the speaker offering to demonstrate something, so that the assistant can see how they do it and copy it (DEMONSTRATE)? Or do they mean a button, icon or picture on the screen in front of them, which the assistant should look out for and press, report or count when it shows up (POINT)? Or are they asking for something else (ELSE): to look something up, keep, copy, open, record or play something, or to follow news, mail, prices, weather or anything else out in the world?
Reply with one word: DEMONSTRATE, POINT or ELSE.''', r"\b(demonstrat|point)", "none"),
    ("watching", "go"): ('''Someone has just shown their assistant how to do something. Now they say: "{said}"
What should the assistant do next: ACT (do it itself, because they tell it to) or WAIT (nothing yet, they only say the showing is over)? Reply with one word.''', r"\bact\b", "done"),
    ("", "run"): ('''Someone says to their assistant: "{said}"
What do they want? Reply with one word: ROUTINE (carry out a routine they taught it), REMINDER, MUSIC, NOTE, SEARCH or OTHER.''', r"^(?!.*\b(?:reminder|music|note|search))", "none"),
}


PICK_PROMPT = """The person asked for a routine they taught Jarvis: "{said}"
{listed}
Which one do they mean? Reply with its number only, or 0 if none of them clearly fits or two fit equally."""


def pick(said: str, name: str, routines: list[dict], ask, when) -> dict | None:
    """The routine meant: by its name, else by the model from their names, what they do and when they were taught."""
    if name:
        if len(same := [r for r in routines if _words(r["name"]) == _words(name)]) == 1:
            return same[0]
    if not routines:
        return None
    listed = "\n".join(f"{i}. {r['name']} (taught {when(r)}, in {r['app']['name']}): {r['description'][:140]}" for i, r in enumerate(routines[:20], 1))
    m = re.search(r"\d+", ask(PICK_PROMPT.format(said=said, listed=listed)))
    n = int(m[0]) if m else 0
    return routines[n - 1] if 1 <= n <= min(20, len(routines)) else None
