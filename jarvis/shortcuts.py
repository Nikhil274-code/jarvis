"""Plain commands the small model fumbles, turned into tool calls in code.

"Turn up the brightness" and "Text 555 123 4567 saying I'm late" are unambiguous, yet the model
answered them with "What level?" or "Text or email?" however the prompt was worded. Matched
commands still go through the normal yes/no question; anything else goes to the model.
"""

import re
import urllib.parse

from jarvis import key_phrases, things
from jarvis.brain.base import ToolCall

_PREFIX = r"^(?:(?:hey )?jarvis,? )?(?:please |can you |could you |would you )?"

_UP = r"(?:up|higher|brighter)"
_DOWN = r"(?:down|lower|dimmer)"
BRIGHTNESS_UP_RE = re.compile(
    _PREFIX + rf"(?:(?:turn|crank|bump|put|push) (?:up )?the (?:screen )?brightness(?: {_UP})?"
    rf"|(?:increase|raise|boost) (?:the )?(?:screen )?brightness|brightness {_UP})"
    r"(?: a (?:bit|little|notch))?(?: please)?$", re.I)
BRIGHTNESS_DOWN_RE = re.compile(
    _PREFIX + rf"(?:(?:turn|bring|put) (?:down )?the (?:screen )?brightness(?: {_DOWN})?"
    rf"|(?:decrease|lower|reduce|drop) (?:the )?(?:screen )?brightness|brightness {_DOWN})"
    r"(?: a (?:bit|little|notch))?(?: please)?$", re.I)
# "turn the brightness" alone must not match, so a bare match needs "up"/"down" or a verb that says it.
_NEEDS_DIRECTION = re.compile(r"\b(?:turn|crank|bump|put|push|bring) the (?:screen )?brightness$", re.I)

_PHONE = r"\+?\d[\d\s\-().]{5,}\d"
_SEND = r"(?:text|message|imessage|send (?:a )?(?:text|message|imessage)(?: to)?)"
_SEP = r"(?:,? (?:saying|that says|that|to say|telling (?:them|him|her))|:)"
# With "saying"/"that" the recipient can be several words ("my brother"); without one, only a
# phone number or a single name can be split off safely ("Text Priya happy birthday").
MESSAGE_WITH_SEP_RE = re.compile(_PREFIX + _SEND + rf" (?P<to>.+?){_SEP} (?P<msg>.+)$", re.I)
MESSAGE_NUMBER_RE = re.compile(_PREFIX + _SEND + rf" (?P<to>{_PHONE}),? (?P<msg>.+)$", re.I)
MESSAGE_NAME_RE = re.compile(_PREFIX + _SEND + r" (?P<to>(?-i:[A-Z])[\w'-]+),? (?P<msg>.+)$", re.I)
# "Send Rahul a message saying call me"
PHONE_ONLY_RE = re.compile(r"^\+?[\d ()-]{7,}$|^[^@\s]+@[^@\s]+\.\w+$")
MESSAGE_SEND_TO_RE = re.compile(_PREFIX + rf"send (?P<to>.+?) an? (?:text|message|imessage){_SEP} (?P<msg>.+)$", re.I)
NOT_RECIPIENTS = {"me", "a", "the", "someone", "somebody", "them"}

# "Switch to desktop 2": the model wrote a Finder AppleScript for this instead.
_NUM = r"\d|one|two|three|four|five|six|seven|eight|nine"
_ORD = r"first|second|third|fourth|fifth"
# The nightly self-test found "switch to my first desktop" (an AppleScript), "switch to the desktop to the
# right" and "I'm saying move to the right desktop" (answered in words) still going to the model.
DESKTOP_RE = re.compile(
    _PREFIX + r"(?:i'?m saying |i said |i mean )?"
    r"(?:(?:switch|go|move|change|jump)(?: over| back)? to |take me to )?(?:the |my )?"
    rf"(?:(?:desktop|space) (?P<n>{_NUM})|(?P<o>{_ORD}) (?:desktop|space)"
    r"|(?P<d>next|previous|left|right) (?:desktop|space)"
    r"|(?:desktop|space) (?:to|on) the (?P<side>left|right))(?: please)?$", re.I)

# "Press command s": the model answered in words instead of pressing it.
_MOD = r"command|cmd|shift|option|alt|control|ctrl"
_KEY = r"return|enter|tab|space|delete|backspace|escape|esc|left|right|up|down|home|end|page ?up|page ?down|[a-z0-9]"
PRESS_RE = re.compile(
    _PREFIX + rf"(?:press|hit|push)(?: the)? (?P<keys>(?:(?:{_MOD})(?: ?[+-] ?| plus | and | ))*(?:{_KEY}))"
    r"(?: key| keys)?(?: please)?$", re.I)


# WhatsApp (jarvis/tools/whatsapp.py). "Open WhatsApp" alone stays open_app: these need "chat".
OPEN_CHAT_RE = re.compile(
    _PREFIX + r"(?:open|go to|show(?: me)?|pull up|bring up)(?: up)? (?:my |the )?(?:whatsapp )?"
    # "the chat I have with Kabir": the name was taken as "I have with Kabir" (2026-12-13 routing check)
    r"(?:chat|conversation|messages) (?:(?:that |which )?(?:i|we) (?:have|had|share) )?(?:with |of |for |to )?"
    r"(?P<to>.+?)(?: on whatsapp)?(?: please)?$"
    r"|" + _PREFIX[1:] + r"(?:open|go to|show(?: me)?|pull up|bring up)(?: up)? (?:whatsapp (?:with |of |for )?)?"
    r"(?P<to2>.+?)'s (?:whatsapp )?(?:chat|conversation|messages)(?: on whatsapp)?(?: please)?$", re.I)
HANG_UP_RE = re.compile(_PREFIX + r"(?:hang up|(?:cut|end|stop|disconnect|drop)(?: the| this| my)?(?: whatsapp)? call)"
                        r"(?: (?:now|please|instantly|right away))*$", re.I)
# "Whenever I open VS Code, play music", "every day at 9 pm tell me what's due", "when I plug in the charger, open
# WhatsApp": a rule, made by add_rule. The model answered "Got it, I'll do that from now on" and made none (2026-12-11).
_WHEN = r"^(?:jarvis,? )?(?:whenever|when(?:ever)?|every ?time|each time|any ?time|as soon as) i "
_THEN = r",? (?:then |please )?(?P<do>.+?)\.?$"
RULE_APP_RE = re.compile(_WHEN + r"(?P<verb>open|launch|start|close|quit) (?P<app>[\w .'-]+?)" + _THEN, re.I)
RULE_CHARGER_RE = re.compile(_WHEN + r"(?P<verb>plug in|plug the charger in|connect the charger|unplug|"
                             r"disconnect the charger)(?: the charger| my charger| my laptop| it)?" + _THEN, re.I)
RULE_BATTERY_RE = re.compile(r"^(?:jarvis,? )?(?:whenever|when|if|once) (?:my |the )?battery (?:drops|goes|falls|gets|is)"
                             r"(?: below| under| to)? (?P<n>\d{1,2})(?: ?%| percent)?" + _THEN, re.I)
RULE_WIFI_RE = re.compile(_WHEN + r"(?:join|connect to|get on) (?:the |my )?(?P<net>[\w .'-]+?) (?:wi-?fi|network)" + _THEN, re.I)
RULE_TIME_RE = re.compile(r"^(?:jarvis,? )?(?P<days>every day|everyday|daily|every weekday|on weekdays|every weekend|on weekends)"
                          r",? at (?P<t>\d{1,2}(?::\d{2})? ?(?:am|pm|a\.m\.|p\.m\.)?)" + _THEN, re.I)


def _rule_call(command: str) -> ToolCall | None:
    if m := RULE_APP_RE.match(command):
        from jarvis.tools.apps import _find_app as installed_app  # only looked up: trying a sentence as an app mustn't teach a nickname
        try:
            installed_app(m["app"].strip())
        except (LookupError, ValueError):
            return None  # "when I open the door, ..." isn't about an app
        kind = "app_opened" if m["verb"].lower() in ("open", "launch", "start") else "app_closed"
        return ToolCall("add_rule", {"when": kind, "value": m["app"].strip(), "do": m["do"]})
    if m := RULE_CHARGER_RE.match(command):
        return ToolCall("add_rule", {"when": "charger", "value": "unplugged" if re.search(r"unplug|disconnect", m["verb"], re.I)
                                     else "plugged", "do": m["do"]})
    if m := RULE_BATTERY_RE.match(command):
        return ToolCall("add_rule", {"when": "battery_below", "value": m["n"], "do": m["do"]})
    if m := RULE_WIFI_RE.match(command):
        return ToolCall("add_rule", {"when": "wifi_joined", "value": m["net"].strip(), "do": m["do"]})
    if m := RULE_TIME_RE.match(command):
        days = m["days"].lower()
        days = "weekdays" if "weekday" in days else "weekends" if "weekend" in days else "every day"
        return ToolCall("add_rule", {"when": "time", "value": f"{days} {m['t']}", "do": m["do"]})
    return None


_FOR = r"(?: for (?P<n>\d+|an?|one|half an?) ?(?P<unit>hours?|hrs?|minutes?|mins?))?"
START_STUDY_RE = re.compile(_PREFIX + r"(?:(?:(?:start|turn on|switch on|begin|enter) )?study mode(?: on)?|start studying|"
                            r"let me study|let's study|lets study|i(?:'m| am) (?:going to|gonna) study|time to study)"
                            + _FOR + r"$", re.I)
STOP_STUDY_RE = re.compile(_PREFIX + r"(?:stop studying|(?:stop|end|exit|turn off|switch off) study mode|study mode off|"
                           r"i(?:'m| am) done studying|done studying)$", re.I)
CLOSE_DISTRACTION_RE = re.compile(_PREFIX + r"close (?:the )?(?P<what>youtube|instagram|netflix|reddit|twitter|x|"
                                  r"facebook|prime video|hotstar|discord)(?: tab)?$", re.I)


def _study_minutes(m) -> int:
    if not m["unit"]:
        return 0
    n = m["n"].lower()
    n = 0.5 if n.startswith("half") else 1 if n in ("a", "an", "one") else int(n)
    return int(n * 60) if m["unit"].lower().startswith(("h",)) else int(n)


_EXAM = r"(?:exam|test|quiz|mid-?sem|end-?sem|midterm|viva)"
ADD_EXAM_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:remember (?:that )?)?(?:my |the |i have (?:a |an |my )?)?"
                         # Not "remind me Jarvis test tomorrow at 9" (a reminder named "Jarvis test"), nor a request to do something.
                         r"(?!remind |set |add |put |make |create |schedule )(?P<subject>[a-z][\w &+-]{1,40}?) " + _EXAM + r"(?: is| will be|'s)? (?:on |this |next )?"
                         r"(?P<day>today|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
                         r"\d{1,2}(?:st|nd|rd|th)? [a-z]+|[a-z]+ \d{1,2}(?:st|nd|rd|th)?|\d{4}-\d{2}-\d{2})"
                         r"(?: at (?P<time>\d{1,2}(?::\d{2})? ?(?:am|pm|a\.m\.|p\.m\.)?))?\.?$", re.I)
LIST_EXAMS_RE = re.compile(_PREFIX + r"(?:when are|what are|list|tell me) (?:all )?(?:my )?(?:exams|tests)(?: dates)?"
                           r"$|" + _PREFIX[1:] + r"what exams do i have$", re.I)
REVISE_RE = re.compile(_PREFIX + r"what should i (?:revise|study)(?: today| now| first)?$", re.I)
REMOVE_EXAM_RE = re.compile(_PREFIX + r"(?:remove|delete|cancel|forget) (?:the |my )?(?P<subject>[\w &+-]+?) " + _EXAM + r"$", re.I)


# "Call me", "alert me saying the download's done": an urgent notification on the phone (jarvis/tools/phone_alert.py).
# Only "me": "call Kabir" is a WhatsApp call.
ALERT_ME_RE = re.compile(_PREFIX + r"(?:call|ring|alert|ping|notify|buzz) (?:me|my phone)(?: on my phone)?"
                         r"(?:,? (?:saying|that says|that|with|to say)[:,]? (?P<msg>.+?))?\.?$", re.I)
PHONE_CONTROL_RE = re.compile(_PREFIX + r"(?:(?:how (?:do|can) i|let me|i want to) (?:control|use|text|message|talk to) (?:you|jarvis|my mac) "
                              r"(?:from|on|with|using|through) my phone|(?:set ?up|turn on|enable|start) (?:the )?phone control)"
                              r"\??$", re.I)
PHONE_CONTROL_OFF_RE = re.compile(_PREFIX + r"(?:turn off|disable|stop) (?:the )?phone control\.?$", re.I)
# "RAM", or "memory" with a word that can't be about what Jarvis remembers. "Cash memory" is how Whisper hears cache.
MEMORY_USE_RE = re.compile(r"\b(?:ram (?:usage|use|is|am i)|(?:check|how much|what's using|using|eating|hogging)\b.{0,30}\b(?:my |the )?ram|"
                           r"memory (?:usage|pressure)|(?:cash|cache|cached) memory|(?:eating|hogging|using)\b.{0,20}\bmemory)\b", re.I)
READ_FOUND_RE = re.compile(_PREFIX + r"(?:read|go through|summari[sz]e) (?:me )?the (?:(?P<n>first|second|third) )?(?:found )?(?:file|one|document) ?"
                           r"(?:you (?:just )?found|found)?[.?]?$|" + _PREFIX[1:] + r"read the found file[.?]?$", re.I)
PLAN_DAY_RE = re.compile(_PREFIX + r"plan (?:out )?(?:my |the )?(?P<when>(?:tomorrow(?:'s)? ?)?(?:evening|night|day|morning|afternoon|tonight|tomorrow)"
                         r"(?: tomorrow)?)(?: for me)?(?:[:,]? (?:with|around|to include|including|so i can|for)? ?(?P<tasks>.+?))?[.?!]?$", re.I)
ADD_PLAN_RE = re.compile(_PREFIX + r"(?:add|put|save) (?:that|the|this|my) plan (?:to|in|into|on) (?:my |the )?calendar[.!]?$", re.I)
LOCK_RE = re.compile(_PREFIX + r"lock (?:my |the |this )?(?:mac(?:book)?|screen|laptop|computer)(?: please)?[.!]?$", re.I)
ALERT_SETUP_RE = re.compile(_PREFIX + r"(?:how do i |help me )?(?:set ?up|get) (?:phone )?alerts(?: on my phone)?\??$|"
                            + _PREFIX[1:] + r"what(?:'s| is) my (?:alert|ntfy) topic\??$", re.I)


LIST_RULES_RE = re.compile(_PREFIX + r"(?:what|which|list|show|tell me)(?: are)?(?: all)?(?: of)? (?:my |the )?"
                           r"(?:rules|automations)(?: do i have| have i (?:got|set(?: up)?))?$|" + _PREFIX[1:] +
                           r"what (?:rules|automations) do i have$", re.I)
DELETE_RULE_RE = re.compile(_PREFIX + r"(?:delete|remove|stop|cancel|turn off|get rid of) (?:the |my )?(?P<which>.+?) "
                            r"(?:rule|automation)$", re.I)
COLLEGE_FILE_RE = re.compile(_PREFIX + r"(?:file|sort|organi[sz]e|tidy|put away|move)(?: up)? (?:all )?(?:my |the )?"
                             r"(?:college|uni(?:versity)?|class|course|school)(?: stuff| work| files| downloads| things)?"
                             r"(?: (?:in|from) (?:my |the )?downloads)?(?: (?:by|into) subjects?(?: folders)?)?$"
                             r"|" + _PREFIX[1:] + r"(?:sort|file|organi[sz]e) my assignments(?: (?:by|into) subjects?)?$",
                             re.I)
UNDO_COLLEGE_RE = re.compile(_PREFIX + r"undo (?:the |my )?college filing$", re.I)
NEW_TAB_RE = re.compile(_PREFIX + r"(?:open )?(?:a )?new tab(?: (?:in|on) (?P<b>chrome|google chrome|safari|arc|"
                        r"firefox|edge|brave))?$", re.I)
# "Type hello in Claude's message box": the app named, not WhatsApp's draft.
TYPE_IN_APP_RE = re.compile(_PREFIX + r"(?:type|write) (?P<msg>.+?) (?:in|into) (?P<app>[\w .]+?)(?:'s)?"
                            r"(?: (?:message|chat|text|input|search) (?:box|field|bar)| window| app)?$", re.I)


def _names_other_app(text: str) -> bool:
    """The request names a running app other than WhatsApp ("type hello in Claude's message box"): typing
    there went into the open WhatsApp draft instead (2026-12-11)."""
    from jarvis.tools import screen
    app = screen.running_app_named(text)
    return bool(app) and "whatsapp" not in app.lower()


def _is_app(name: str) -> bool:
    """Exactly an installed app's name: "type hello in the terminal" ran a command called hello (2026-12-20)."""
    from jarvis.tools import apps
    plain = lambda t: re.sub(r"[^a-z0-9]", "", re.sub(r"^(?:the|my) ", "", t.strip().lower()))
    try:
        return plain(apps._find_app(re.sub(r"^(?:the|my) ", "", name.strip(), flags=re.I))) == plain(name)
    except LookupError:
        return False


TYPE_CHAT_RE = re.compile(
    _PREFIX + r"(?:type|write|put)(?: in)?(?: (?:this|the|a|my))?(?: (?:message|text))?(?: saying| that says| to say)?"
    r"[:,]? (?P<msg>.+)$", re.I)
SEND_CHAT_RE = re.compile(
    _PREFIX + r"(?:(?:ok(?:ay)?|yes|yeah|now),? )?send(?: (?:it|that|this|the message|message))?(?: now)?(?: please)?$", re.I)
NOT_A_MESSAGE = {"it", "this", "that", "message", "this message", "the message", "a message", "text"}
_NOT_PERSON = r"(?!(?:me|us|you|him|her|them|jarvis|myself|everyone|it|this|that)\b)"
_WHO = r"(?P<to>[\w.'-]+(?: [\w.'-]+){0,3}?)"
# "Call Kabir on WhatsApp", "WhatsApp call mom", "video call Advik". (WhatsApp is Jarvis's only way to call.)
_CALL_WHO = _NOT_PERSON + r"(?!(?:a|an|the|it|my phone)\b)(?P<to>[\w.'-]+(?: [\w.'-]+){0,3}?)"
_CALL_HOW = r"(?P<kind2> on whatsapp| (?:through|via|over|using) whatsapp| on video| on a video call)?(?: please| now)?$"
# "Send a message to Kabir", "message Kabir", "send Kabir a text": no words yet, so open the chat and ask.
MESSAGE_WHO_RE = re.compile(
    _PREFIX + r"(?:(?:send|write|drop)(?: a| an)? (?:msg|message|text|whatsapp|whatsapp message|note) (?:to|for) "
    r"|(?:message|text|whatsapp|msg) |(?:send|write|drop) (?=\S+(?: \S+)? an? (?:msg|message|text|whatsapp)))"
    + _NOT_PERSON + r"(?P<to>[\w.'-]+(?: [\w.'-]+){0,2}?)(?: an? (?:msg|message|text|whatsapp(?: message)?))?"
    r"(?: on whatsapp)?(?: please| now)?$", re.I)
CLEAR_CHAT_RE = re.compile(
    _PREFIX + r"(?:now |just |no,? )*(?:remove|clear|delete|erase|empty|get rid of|wipe)(?: out| off)? (?:all )?(?:the |that |this |my |your )?"
    r"(?:old |previous |wrong )?(?:text|message|draft|typing|words|stuff|whole thing|box|message box|text box)?"
    r"(?: ?(?:that |which |what )?(?:you(?:'ve| have)? (?:already |just )?(?:written|typed)|you wrote|in (?:the|that) (?:box|chat)|there))?"
    r"(?: please| first)?$", re.I)
WHOLE_BOX_RE = re.compile(r"\b(?:clear|empty|wipe|all|everything|whole|entire|box|field)\b", re.I)  # asked for all that stands there, whoever wrote it
YOU_TYPED_RE = re.compile(r"\byou(?:'ve| have)? (?:already |just )?(?:typed|wrote|written)\b", re.I)  # only that, never the user's own words with it
DELETE_SENT_RE = re.compile(
    _PREFIX + r"(?:now |just |no,? )*(?:delete|unsend|remove|take back|recall)(?: (?:that|the|this|my|your|last|it))*"
    r"(?: (?:last |sent )?(?:message|msg|whatsapp))?(?: (?:you|i) (?:just )?sent(?: (?:to )?[\w'-]+)?)?"
    r"(?: for everyone)?(?: please)?$", re.I)
CALL_STEPS_RE = re.compile(_PREFIX + r"(?:(?:open |go to |launch )?whatsapp,? (?:and |then )?)?(?:search(?: for)?|find|look ?up|open)"
                           r" (?:the chat (?:with |of )?)?(?P<to>[\w .'-]+?),? (?:and |then )*(?P<video>video )?call"
                           r"(?: (?:him|her|them|it|that|they))?\.?$", re.I)
CALL_RE = re.compile(
    _PREFIX + r"(?:make (?:a )?)?(?P<kind>whatsapp |video |voice |audio |whatsapp video |whatsapp voice )?call (?:to )?"
    + _CALL_WHO + _CALL_HOW
    + r"|" + _PREFIX[1:] + r"give " + _CALL_WHO.replace("<to>", "<to2>") + r" a (?P<kind3>whatsapp |video |voice )?call"
    + _CALL_HOW.replace("<kind2>", "<kind4>"), re.I)
# "Message Kabir saying the class is cancelled", "tell Advik that I'll be late", "text mom: reached".
TELL_RE = re.compile(
    _PREFIX + rf"(?:tell|message|text|ping|whatsapp|write to|send (?:a )?(?:message|text|whatsapp) to) {_NOT_PERSON}{_WHO}"
    r"(?: on whatsapp)?(?:,? (?:that|saying|to say|and say)[:,]? |: |, )(?P<msg>.+)$", re.I)
# "Open WhatsApp and send a message to Kabir ...": the app is implied by the message.
WHATSAPP_LEAD_RE = re.compile(r"^((?:(?:hey )?jarvis,? )?)(?:open|go to|on|in|using) whatsapp(?:,? and|,? then|,) ", re.I)
# "Let Kabir know the match is at 8", "drop Vivaan a line saying I'm late".
LET_KNOW_RE = re.compile(
    _PREFIX + rf"(?:let {_NOT_PERSON}{_WHO} know(?: that)?|(?:drop|send|shoot) {_NOT_PERSON}{_WHO.replace('<to>', '<to2>')} "
    r"an? (?:line|message|msg|text|note|whatsapp)(?: on whatsapp)?,? (?:saying|that|to say)?:?) (?P<msg>.+)$", re.I)
# "Tell Advik I'll be 10 minutes late": no "that", so the message must start like one.
TELL_BARE_RE = re.compile(
    _PREFIX + rf"(?:tell|text|message) {_NOT_PERSON}(?P<to>[\w.'-]+(?: [\w.'-]+)?) "
    r"(?P<msg>(?:i|i'm|im|i'll|i've|i'd|we|we're|we'll|it's|the|my|our|to|he|she|they|there|let's|lets|no|yes|ok|okay|"
    r"sorry|thanks|thank you|happy|good|can you|could you|please|don't|dont|call|come|bring|send)\b.+)$", re.I)
_FILE_WORDS = (r"deck|presentation|slides|ppt|powerpoint|pdf|file|document|doc|word file|sheet|spreadsheet|excel|csv|image|"
               r"photo|picture|resume|cv|report|assignment|notes|zip|video|recording|invoice|receipt|ticket|certificate")
SEND_FILE_RE = re.compile(
    _PREFIX + rf"(?:send|share|forward|attach) (?P<what>.*?\b(?:{_FILE_WORDS})s?\b.*?) (?:to|with) {_NOT_PERSON}{_WHO}"
    r"(?: on whatsapp)?(?: please)?$"
    # "Send Vivaan the invoice on WhatsApp, bro": the person first, then the file (was sent as the word "invoice").
    + r"|" + _PREFIX[1:] + rf"(?:send|share|forward) {_NOT_PERSON}(?P<to2>[\w.'-]+(?: [\w.'-]+)?) "
    rf"(?P<what2>(?:the|my|that|this|a|an) (?:[\w'-]+ ){{0,3}}?(?:{_FILE_WORDS})s?(?: file)?)"
    r"(?: on whatsapp)?(?:,? (?:bro|please))?$", re.I)
CATCH_UP_RE = re.compile(
    _PREFIX + r"(?:what did i miss|what have i missed|what's new|what is new|what's happening|what is happening|"
    r"what's going on|catch me up|fill me in|summari[sz]e)(?: (?:in|on|from|with))? (?:the |my )?(?P<to>.+?)"
    r"(?P<kind> (?:whatsapp )?(?:group|chat)| on whatsapp)?(?: chat)?(?: for me)?(?: please)?$", re.I)


def _keys(spoken: str) -> str:
    """ "command shift s" -> "cmd+shift+s", the form press_keys takes."""
    words = re.sub(r"\b(page) (up|down)\b", r"\1\2", spoken.lower())
    parts = [w for w in re.split(r" ?[+-] ?| plus | and | ", words) if w]
    return "+".join({"command": "cmd", "control": "ctrl"}.get(w, w) for w in parts)


# "Good morning" alone was answered with "would you like a briefing?".
BRIEFING_RE = re.compile(
    _PREFIX + r"(?:good morning|morning|brief me|give me (?:my|the|a) (?:daily |morning )?briefing"
    r"|(?:my |the )?(?:daily|morning) briefing|what(?:'s| is| does) my day(?: look)?(?: like)?(?: today)?"
    r"|what(?:'s| is) (?:on )?(?:for )?today)(?:,? jarvis)?(?:,? please)?$", re.I)


FORM_RE = re.compile(
    _PREFIX + r"(?:let'?s |let us |help me |i want to |i need to |i'd like to )?(?:fill (?:(?:out|in|up) )?|do |complete )"
    r"(?:a |this |the |my |some )?forms?(?: together| with me)?(?: please)?$"
    r"|" + _PREFIX + r"(?:start |turn on |enter )?form mode(?: please)?$", re.I)

# "Write a function that adds two numbers", "generate code for five functions...": the model asked
# "which language?" or "what should it be called?" instead of calling write_code (2 of 2).
# "Can you write code for me if I say something?" is a question about it, so "for me" doesn't count.
CODE_RE = re.compile(r"\b(?:write|writes|generate|create|make|give me|type|code up|program)\b.*?"
                     r"\b(?:code|function|functions|script|program|class|method|loop)s?\b"
                     r"\s+(?:that|which|to|for (?!me\b|you\b)|called|named|with|in \w+ (?:that|to|which)|"
                     r"(?!is\b|was\b|does\b|has\b)\w+s\b)", re.I)  # last: "a function adds..." ("that" misheard away)
LANGUAGE_RE = re.compile(r"\b(python|javascript|typescript|java|swift|kotlin|rust|go|ruby|php|html|css|sql|bash|"
                         r"c\+\+|c#|c)\b", re.I)

# "Make a new file called add.py", "create a python file named add in the J folder and write a function
# that adds two numbers". Checked before CODE_RE, so the code goes into the new file.
FIND_NAME_RE = re.compile(_PREFIX + r"(?:find|locate|look for|search (?:for|my mac for)|where(?:'s| is))(?: me)? "
                          r"(?:my |the |a )?(?:file |folder |document )?(?:called |named )?(?P<name>[\w .'-]+?)"
                          r"(?: (?:on my mac|in finder|file|folder))?$", re.I)


def _named_on_mac(name: str) -> bool:
    """A file or folder in the home folder is named like this ("find old term papers" went to a web search for a TV
    show, 2026-12-11): then the request means it, not the web."""
    import subprocess
    from pathlib import Path
    try:
        out = subprocess.run(["mdfind", "-onlyin", str(Path.home()), "-name", name.strip()],
                             capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(line and "/Library/" not in line and "/." not in line for line in out.splitlines())


FILE_RE = re.compile(_PREFIX + r"(?:create|make|start|add|new)(?: me)? (?:a |an )?(?:new |empty |blank )?"
                     r"(?:(?P<lang>[\w+#]+) )?file,? (?:called|named|with the name) (?P<name>.+?)"
                     r"(?:,? (?:in|on|inside) (?:the |my )?(?P<folder>[\w ./~-]+?))?"
                     r"(?:,? and (?:then )?(?P<code>(?:write|put|add|type|generate|create|make) .+)"
                     # "... on the Desktop with a function that adds two numbers" (read as a folder, 2026-12-11)
                     r"|,? (?:with|containing|that has) (?P<code2>.+))?$", re.I)
EXTENSIONS = {"python": ".py", "javascript": ".js", "typescript": ".ts", "html": ".html", "css": ".css",
              "text": ".txt", "swift": ".swift", "java": ".java", "markdown": ".md", "json": ".json", "c": ".c",
              "c++": ".cpp", "go": ".go", "rust": ".rs", "shell": ".sh", "bash": ".sh", "ruby": ".rb", "php": ".php"}

# Circle to ask: "what's this?", "explain this error", "translate this", "look here".
CIRCLE_RE = re.compile(_PREFIX + r"(?:what(?:'s| is) (?:this|that)(?: thing| here| on (?:my|the) screen)?"
                       r"(?:[?.!,]\s+.+)?"  # "what's this? where can I buy it?"
                       r"|look (?:here|at this)|circle (?:this|something|it)|circle to (?:search|ask)"
                       r"|let me (?:circle|show you)(?: something)?|what am i looking at(?: here)?"
                       r"|(?:explain|translate|read|summari[sz]e|check) this\b.*|what does this (?:say|mean)\b.*"
                       r"|help me with this\b.*)\W*$", re.I)

COPY_RE = re.compile(_PREFIX + r"copy (?:that|this|it|the text|that text|this text|the circled text|what i "
                     r"(?:circled|selected|drew around))(?: (?:text|for me|to (?:the|my) clipboard))*(?: please)?$", re.I)

FIX_CODE_RE = re.compile(_PREFIX + r"(?:(?:help me |let's |can you )?fix (?:the |this |that )(?:bug|error|issue|problem)s? "
                         r"in (?:my|the|this) (?:code|program|script|file)|"
                         r"(?:help me |let's |can you )?fix (?:this|that|it|my code|the code|this code)"
                         r"(?: (?:error|bug|code|issue|problem))?(?: for me)?(?: please)?|how (?:do i|can i|to) fix "
                         r"(?:this|that)(?: (?:error|bug|issue|problem))?)\W*$", re.I)

_DOC = r"(?:pdf|page|web ?page|website|site|article|document|doc|file|paper|report|essay|email)"
READ_DOC_RE = re.compile(_PREFIX + r"(?:(?:summari[sz]e|read|explain|go through|check|review|translate) (?:this|the|my) "
                         + _DOC + r"|what(?:'s| is| does) (?:this|the) " + _DOC + r" (?:about|say|saying|mean)"
                         r"|what(?:'s| is) in (?:this|the) " + _DOC + r"|(?:give me |tell me )?(?:a |the )?(?:summary|gist|"
                         r"main points) of (?:this|the) " + _DOC + r")\b.*$", re.I)

RUN_AND_FIX_RE = re.compile(_PREFIX + r"(?:run|execute|test|try) (?:this|the|my|it|that)(?: (?:file|code|program|script))?"
                            r",? and (?:then )?(?:fix|correct|debug|repair)(?: (?:it|this|that|any errors?|the errors?|"
                            r"the bugs?|what(?:ever)?'s wrong))?(?: please)?$|" + _PREFIX[1:] + r"make (?:it|this|the code) work$",
                            re.I)
RUN_FILE_RE = re.compile(_PREFIX + r"(?:run|execute|test|try) (?:this|the|my|it|that)(?: (?:file|code|program|script))?"
                         r"(?: again)?(?: for me)?(?: (?:with|using|and (?:type|enter|give it)) (?P<inputs>.+?))?(?: please)?$", re.I)

# "Find me the cheapest flights from Delhi to Mumbai on the 20th, nonstop, in the evening".
# Without a day it goes to the model, which asks for it.
FLIGHTS_RE = re.compile(r"\bflights? from (?P<origin>[a-z .'-]+?) to (?P<dest>[a-z .'-]+?)"
                        r"(?: (?:on|for) (?P<day>(?:the )?\d{1,2}(?:st|nd|rd|th)?(?: of)?(?: (?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))?|today|tomorrow|"
                        r"(?:this |next )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)|"
                        r"[a-z]+ \d{1,2}(?:st|nd|rd|th)?))\b", re.I)

# "Find flights to Prague next Friday": no "from", so from the home airport (config flights.home_airport).
# Left to Gemma it asked "what's your origin city?" and then lost the date.
FLIGHTS_TO_RE = re.compile(r"\b(?:flights?|fly|flying|a flight) to (?P<dest>[a-z .'-]+?),? (?:(?:on|for) )?(?P<day>(?:the )?\d{1,2}(?:st|nd|rd|th)?(?: of)?"
                           r"(?: (?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?))?|today|tomorrow|(?:this |next )?(?:monday|tuesday|wednesday|thursday|friday|"
                           r"saturday|sunday)|(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?) \d{1,2}(?:st|nd|rd|th)?)\b", re.I)
FLIGHT_FOLLOWUP_RE = re.compile(r"\b(which|what|any|only|just|show|give|tell|read|list|sort|now|and|what about|ones?|"
                                r"flights?|fastest|cheapest|nonstop|direct|stops?|after|before|morning|evening|night|"
                                r"under|indigo|air india|akasa|spicejet)\b", re.I)


# "Find me the cheapest AirPods Pro under 20k", "best rated hotels in Goa under 5000", "compare prices of the
# PS5". Only with a word that says it's about buying or comparing; "find my file" stays with the model.
RESEARCH_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:can you |could you |please |go )?(?:(?:find|search(?: for)?|look(?: up| for)|"
                         r"get|show|check|compare|what(?:'s| is| are)|which(?: is| are)?)(?: me| us)?\b(?P<rest>.+)|"
                         r"(?P<plain>(?:the )?(?:cheapest|best rated|top rated|highest rated|best|budget|affordable) .+))$", re.I)
RESEARCH_SIGNAL_RE = re.compile(r"\b(cheapest|cheaper|cheap|best rated|top rated|highest rated|best|most popular|deals?|"
                                r"prices?|priced|buy|under|below|within|budget|affordable|hotels?|resorts?|stays?|"
                                r"hostels?|homestays?|airbnbs?|rated|reviews?|stars?|compare|amazon|flipkart|croma|myntra|ajio|nykaa|meesho)\b", re.I)
# Not a product or a hotel: questions ("the cheapest way to..."), market prices, and Jarvis's own things.
NOT_RESEARCH_RE = re.compile(r"\b(flights?|files?|folders?|documents?|emails?|mail|messages?|contacts?|calendar|events?|"
                             r"reminders?|notes?|photos?|screen|windows?|tabs?|songs?|music|weather|news|score|time|this|"
                             r"that|it|these|those|way|ways|how|why|when|who|thing|things|idea|ideas|tips?|places? to|"
                             r"bitcoin|crypto|stocks?|shares?|gold|silver|petrol|diesel|fuel|rate|rates|exchange|dollar|"
                             r"euro|rupee|sensex|nifty|recipes?|movies?|tv shows?|web series|books? to read)\b", re.I)
# What the request says about ranking, cut out to leave what to search for.
RESEARCH_NOISE_RE = re.compile(
    r"\b(?:the |some |a |an |any |good |great )?(?:cheapest|cheaper|cheap|least expensive|lowest priced?|most expensive|"
    r"priciest|best rated|top rated|highest rated|best reviewed|most popular|most reviewed|best value|value for money|"
    r"affordable|budget|best|good|price ?wise|rating ?wise)\b"
    r"|\b(?:under|below|less than|within|up ?to|max(?:imum)?|over|above|more than|at least) (?:rs\.? ?|₹ ?|inr ?|\$ ?)?"
    r"[\d,.]+(?:\s*(?:k|thousand|lakhs?))?(?: rupees| dollars| bucks)?"
    r"|\b(?:rated )?(?:at least |above |over )?[1-5](?:\.\d)? ?(?:\+|stars? rating|rating)(?: and (?:up|above)| or (?:more|higher|above))?"
    r"|\brated (?:at least |over |above )?[1-5](?:\.\d)?(?: and (?:up|above)| or (?:more|higher|above))?"
    r"|\b(?:and (?:up|above)|or (?:more|higher|above))\b"
    r"|\b(?:from|on|at|sold by) (?:amazon|flipkart|croma|reliance digital|myntra|ajio|tata cliq|vijay sales|nykaa|meesho|"
    r"booking\.?com|agoda|makemytrip|goibibo|expedia|hotels\.?com|airbnb|zepto|blinkit|jiomart)\b"
    r"|\b(?:(?:the )?prices? (?:of|for|on)|deals? (?:on|for)|options? for|for me|for us|please|online|right now|"
    r"(?:that|which|i) (?:are|is|can) (?:buy|get|book|available)|to buy|i can buy|available|compare)\b", re.I)


SHOPPING_RE = re.compile(r"\b(cheapest|cheaper|cheap|prices?|priced|buy|deals?|under|below|within|budget|affordable|"
                         r"costs?|amazon|flipkart|croma|myntra|ajio|nykaa|meesho|in stock|discount|offers?)\b", re.I)
HOTELS_RE = re.compile(r"\b(hotels?|resorts?|stays?|hostels?|homestays?|villas?|airbnbs?|accommodation|place to stay)\b", re.I)


def research_kind(command: str) -> str:
    """Hotels, shopping (anything about prices), or a plain web search for "best way to learn Python"."""
    return "hotels" if HOTELS_RE.search(command) else "shopping" if SHOPPING_RE.search(command) else "web"


# "search on Google for X", "X on google right now": where to search, not what.
SEARCH_PLACE_RE = re.compile(r"\b(?:(?:on|in|at|using|from) )?(?:google(?: shopping)?|bing)(?: for)?\b"
                             r"|\b(?:on|in) (?:the )?(?:web|internet)(?: for)?\b|\bthe (?:web|internet) for\b|\bonline for\b"
                             r"|\b(?:right now|these days|nowadays)\b", re.I)


def research_query(rest: str) -> str:
    q = SEARCH_PLACE_RE.sub(" ", RESEARCH_NOISE_RE.sub(" ", rest))
    q = re.sub(r"^\W*(?:for|me|us|the|some|a|an)\b", " ", q.strip(), flags=re.I)
    q = re.sub(r"\b(?:ones?|options?|deals?|with|that (?:have|has)|having)\s*$", " ", q.strip(), flags=re.I)
    return " ".join(q.split()).strip(" ,.-")


# "Keep an eye on the price of AirPods Pro 3 and tell me in my morning brief", "track the PS5's price".
_WATCH_VERB = r"(?:keep (?:an |a )?(?:eye|watch|tab|track) on|keep watching|watch|track|monitor|follow|alert me (?:about|on))"
_WATCH_TAIL = (r"(?:,? (?:for me|daily|every ?day|each day|every morning|each morning|please|"
               r"(?:and |then )?(?:tell|give|update|let) me.*|(?:in|with|during) my (?:morning |daily )?brief(?:ing)?.*|"
               r"(?:and |then )?(?:give|add) (?:me )?(?:its|the|a) (?:daily )?(?:price )?update.*))*$")
WATCH_RE = re.compile(_PREFIX + _WATCH_VERB + r" (?:the )?prices? (?:of|for|on) (?:the |an? )?(?P<q>.+?)" + _WATCH_TAIL
                      + r"|" + _PREFIX + _WATCH_VERB + r" (?:the |an? )?(?P<q2>.+?)(?:'s|s')? prices?" + _WATCH_TAIL, re.I)
# "Keep an eye on Reliance stock, my baseline is 1300, and tell me every day how much percent it's up or down".
_STOCK_WORDS = r"(?:stocks?|shares?|share price|stock price|equity|index|nifty(?: 50| bank)?|sensex)"
STOCK_WATCH_RE = re.compile(_PREFIX + _WATCH_VERB + r" (?P<rest>.+)$", re.I)
STOCK_HINT_RE = re.compile(rf"\b{_STOCK_WORDS}\b|\b(?:baseline|base price|bought (?:it |them )?at|buy price|entry price)\b", re.I)
BASELINE_RE = re.compile(r"\b(?:baseline|base price|base|bought (?:it |them |at )?(?:at )?|buy price|purchase price|"
                         r"entry price|reference price|from)(?: price)?(?: (?:of|is|at|as|was|=))?(?: (?:rs\.?|inr|rupees))? ?"
                         r"(?:₹|\$)? ?(?P<n>\d[\d,]*(?:\.\d+)?)", re.I)
STOCK_NAME_CUT_RE = re.compile(r"(?:'s)?(?: (?:stock|shares?|share price|stock price|price))?"
                               r"(?:,| with| and| at| from| on| baseline| base| my| i bought| bought| which| that| for| every| each| daily).*$", re.I)
SET_BASELINE_RE = re.compile(_PREFIX + r"(?:set|change|update|make) (?:the |my )?(?:baseline|base price)(?: price)? "
                             r"(?:for|of|on) (?:the )?(?P<a>.+?) (?:to|as|at) (?:rs\.? ?|₹ ?)?(?P<n>\d[\d,]*(?:\.\d+)?)"
                             r"|" + _PREFIX + r"(?:set|change|update|make) (?:the )?(?P<b>.+?)(?:'s|s') (?:baseline|base price)"
                             r"(?: price)? (?:to|as|at) (?:rs\.? ?|₹ ?)?(?P<m>\d[\d,]*(?:\.\d+)?)", re.I)
STOCKS_CHECK_RE = re.compile(_PREFIX + r"(?:how(?:'s| is| are) (?:my |the )?(?:stocks?|shares?|portfolio)(?: doing)?(?: today)?"
                             r"|(?:any |give me (?:a |my )?)?stock updates?(?: today)?|check (?:my |the )?stocks?"
                             r"|how(?:'s| is) (?P<one>.+?) doing(?: today)?)$", re.I)


# "What was the price of that stock I told you to keep an eye on?": the model answered "I don't have a record
# of a stock you told me to watch" while LODHA.NS was being watched. Any question pointing at the watched
# stock(s) without naming one goes to check_stocks.
WATCHED_STOCK_RE = re.compile(
    r"\b(?:stocks?|shares?)\b,? (?:that |which )?(?:i|we)(?:'ve| have)? (?:told|asked) you to (?:keep an eye on|watch|track|monitor)"
    r"|\b(?:stocks?|shares?) (?:that |which )?(?:i'm|i am|you're|you are|we're|we are) (?:watching|tracking|monitoring)"
    r"|\b(?:my |the )?(?:watched|tracked) (?:stocks?|shares?)\b"
    r"|\b(?:stocks?|shares?) (?:are |is )?(?:on|in) (?:my |the )?watch ?list\b", re.I)
_STOP_RE = re.compile(_PREFIX + r"(?:stop|quit|don't|do not|remove|forget|unwatch|no longer)\b", re.I)


def _stock_name(rest: str) -> str:
    name = re.sub(r"^(?:the |my )?(?:(?:stock|share) price (?:of|for) |price of (?:the )?|(?:stock|shares?) (?:of|in) )"
                  r"(?:the )?", "", rest.strip(), flags=re.I)
    name = STOCK_NAME_CUT_RE.sub("", name).strip(" ,.")
    return re.sub(r"^(?:the|my) ", "", name, flags=re.I)


UNWATCH_RE = re.compile(_PREFIX + r"(?:stop|quit|cancel|don't keep) (?:watching|tracking|monitoring|following|"
                        r"(?:keeping )?(?:an )?eye on) (?:the )?(?:prices? (?:of|for|on) )?(?:the |my )?(?P<q>.+?)"
                        r"(?:'s|s')?(?: prices?)?(?: please)?$", re.I)
WATCHED_RE = re.compile(_PREFIX + r"(?:(?:what|which) prices? am i (?:watching|tracking)|what am i (?:watching|tracking) the price"
                        r"|(?:how(?:'s| is| are)|what(?:'s| is| are)) (?:the |my )?(?:watched |tracked )?prices?(?: doing)?"
                        r"(?: today)?|(?:any )?price updates?(?: today)?|check (?:my |the )?(?:watched |tracked )?prices?)$", re.I)

OPEN_RESULT_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:please )?(?:open|show me|go to|take me to)(?: up)? (?:the |number |no\.? )?"
                            r"(?P<n>\d+|one|two|three|four|five|first|second|third|fourth|fifth|last one|it|that|that one|"
                            r"the page|that page|the site|the link)(?: one)?(?: please)?$", re.I)
ORDINALS = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4, "fourth": 4, "five": 5,
            "fifth": 5}


HESITATION_RE = re.compile(r"(?:^|[\s,]+)(?:uh+|um+|erm+|hmm+)\b[,.]*(?=\s|$)|(?<=^open),|(?<=\sopen),", re.I)


def _clean(text: str) -> str:
    return " ".join(HESITATION_RE.sub(" ", text).split()).strip().rstrip("?!").strip()


# "Open Calculator", "quit Chrome": an installed app's name. Left to the model, "Open Calculator" got "What
# would you like to calculate?" and "Open Notes" got "What would you like to do with Notes?".
# "Okay, open Notes then.": the small words around it sent it to the model, which searched the web for the sentence (2026-12-22).
APP_COMMAND_RE = re.compile(r"^(?:(?:please|now|just|can you|could you|okay|ok|so|alright|right|and|then|also)[\s,]+)*(?P<verb>open|launch|start|quit|close)\s+"
                            r"(?:up\s+)?(?:the\s+|my\s+)?(?P<app>[\w .&'+-]{2,40}?)(?:\s+(?:app(?:lication)?|thing))?(?:,?\s+(?:please|then|now|for me|too|as well))*$", re.I)


ARRANGE_RE = re.compile(r"^(?:(?:please|now|just|can you|could you)\s+)*(?:put|move|snap|send)\s+(?:the\s+|my\s+)?"
                        r"(?P<app>[\w .&'+-]{2,40}?)(?:\s+window)?\s+(?:on|to)\s+the\s+(?P<side>left|right)"
                        r"(?:\s+(?:half|side))?(?:\s+of the screen)?$", re.I)


PAIR_RE = re.compile(r"^(?:(?:please|now|just|can you|could you)\s+)*(?:put|move|keep|snap)\s+(?:the\s+)?(?P<a>[\w .&'+-]{2,40}?)"
                     r"\s+(?:on|to|onto|in)\s+the\s+(?P<side>left|right)(?:\s+(?:half|side))?(?:\s+of\s+(?:my|the)\s+screen)?"
                     r",?\s+and\s+(?:the\s+)?(?P<b>[\w .&'+-]{2,40}?)(?:\s+(?:on|to|onto|in)\s+the\s+(?:left|right)"
                     r"(?:\s+(?:half|side))?(?:\s+of\s+(?:my|the)\s+screen)?)?\W*$", re.I)
# "Put Chrome, VS Code and WhatsApp side by side": three apps in thirds, left to right as said.
THIRDS_RE = re.compile(r"^(?:(?:please|now|just|can you|could you)\s+)*(?:put|arrange|place|show|split)\s+(?:the\s+)?"
                       r"(?P<a>[\w .&'+-]{2,40}?),?\s+(?P<b>[\w .&'+-]{2,40}?),?\s+and\s+(?P<c>[\w .&'+-]{2,40}?)\s+"
                       r"(?:side by side|in thirds|next to each other|together|on (?:the|my|one) screen)\W*$", re.I)


def _thirds(m) -> ToolCall | None:
    """Splits "Chrome VS Code" without a comma by trying each word break against installed apps."""
    from jarvis.tools.apps import _find_app as installed_app  # only looked up: trying a sentence as an app mustn't teach a nickname

    def app(text):
        try:
            return installed_app(text.strip())
        except (LookupError, ValueError):
            return None
    first = f"{m['a']} {m['b']}".split()
    for cut in range(1, len(first)):
        a, b = app(" ".join(first[:cut])), app(" ".join(first[cut:]))
        if a and b and (c := app(m["c"])):
            return ToolCall("arrange_window", {"app": a, "position": "thirds", "other_app": b, "third_app": c})
    return None


def _app_command(command: str) -> ToolCall | None:
    if (m := THIRDS_RE.match(command.strip())) and (call := _thirds(m)):
        return call
    if m := PAIR_RE.match(command.strip()):
        from jarvis.tools.apps import _find_app as installed_app  # only looked up: trying a sentence as an app mustn't teach a nickname
        try:
            return ToolCall("arrange_window", {"app": installed_app(m["a"]), "position": m["side"].lower(),
                                               "other_app": installed_app(m["b"])})
        except (LookupError, ValueError):
            return None
    if (m := ARRANGE_RE.match(command.strip())) and not re.fullmatch(r"(?:it|this|that)", m["app"], re.I):
        from jarvis.tools.apps import _find_app as installed_app  # only looked up: trying a sentence as an app mustn't teach a nickname
        try:
            return ToolCall("arrange_window", {"app": installed_app(m["app"]), "position": m["side"].lower()})
        except (LookupError, ValueError):
            return None
    if chrome := _chrome_profile(command.strip()):
        return chrome
    m = APP_COMMAND_RE.match(command.strip())
    if not m or re.search(r"\b(?:chat|website|site|page|file|folder|tab|link|it|that|this)\b", m["app"], re.I):
        return None
    from jarvis.tools.apps import _find_app as installed_app  # only looked up: trying a sentence as an app mustn't teach a nickname
    try:
        app = installed_app(m["app"])
    except (LookupError, ValueError):  # not an app: the model handles it ("open Kabir" is a chat)
        return None
    return ToolCall("quit_app" if m["verb"].lower() in ("quit", "close") else "open_app", {"name": app})


OPEN_SITE_RE = re.compile(r"^(?:(?:please |can you |could you |just |now )*)(?:open|go to|pull up|bring up|show me)"
                          r"(?: up)? (?:the |their )?(?P<site>(?!(?:this|that|it|my)\b)[\w&'.\- ]{2,40}?)(?:'s)? "
                          r"(?:website|web site|site|homepage|home page)(?: for me)?(?: (?:on|in) (?:my )?\w+)?$", re.I)


# "Search for X", "google X", "look up X", "search YouTube for X": a search opened in Safari, never a question back
# or a spoken answer (the user, 2026-12-12). Not "search for my resume" (a file) or searching inside WhatsApp.
_SITES = r"youtube|amazon|flipkart|wikipedia|google"
SEARCH_WEB_RE = re.compile(
    r"^(?:(?:hey )?jarvis,? )?(?:please |can you |could you |would you |go |just )?(?:and )?"
    r"(?:search (?:the )?(?:web|internet|net|online)(?: for)?"
    r"|(?:do a |run a )?(?:google |web )?search(?: up)?(?: (?:on |in )?(?P<site>" + _SITES + r"))?(?: for| about)?"
    r"|google(?: search)?(?: for)?|look ?up|look for)"
    r"\s+(?P<q>.+?)(?:\s+(?:on|in|using|with) (?P<site2>" + _SITES + r"|safari|the web|the internet|online))?"
    r"(?: for me| please)?\s*[.?!]*$", re.I)
NOT_WEB_SEARCH_RE = re.compile(r"^(?:my|our)\b|\b(?:my|our) (?:files?|folders?|documents?|downloads?|desktop|"
                               r"mac|laptop|computer|pdfs?|notes?|photos?|screenshots?)\b|\b(?:files?|folders?|"
                               r"documents?|pdfs?)\b(?! online)|\b(?:in|on) (?:my )?(?:whatsapp|the chat|finder|"
                               r"downloads|desktop|my mac)\b|\bchat with\b", re.I)


# Editing a form Jarvis just filled (jarvis/tools/profile.py). Only while a fill is recent, so "delete the email"
# elsewhere keeps its meaning.
_FORM_LEAD = r"^(?:(?:hey )?jarvis,? )?(?:no,? |nah,? |actually,? |wait,? |okay,? |ok,? |please |can you |could you |also,? )*"
_FIELD = r"(?P<field>(?!it\b|that\b)(?:(?!\band\b)[\w' -]){2,40}?)(?: box| field| section)?"  # never spans "and": two changes
CHANGE_TO_RE = re.compile(_FORM_LEAD + r"(?:change|make|set|update|edit|replace|switch|fix|correct|put|turn) (?:the |my )?"
                          + _FIELD + r"(?: from .+?)? (?:to|as|into|with) (?P<value>.+?)(?: instead| please)?[.!]*$", re.I)
SHOULD_BE_RE = re.compile(_FORM_LEAD + r"(?:the |my )?" + _FIELD + r" (?:should|must|needs to) (?:be|say) (?P<value>.+?)[.!]*$",
                          re.I)
PUT_IN_RE = re.compile(_FORM_LEAD + r"(?:put|type|write|enter|fill(?: in)?|add) (?P<value>.+?) (?:in|into|for|as) (?:the |my )"
                       + _FIELD + r"(?: instead)?[.!]*$", re.I)
CHANGE_IT_RE = re.compile(_FORM_LEAD + r"(?:(?:change|make|set|switch|turn|update) (?:it|that|this)(?: one)? (?:to|as|into) |"
                          r"make (?:it|that|this) )(?P<value>.+?)(?: instead)?[.!]*$", re.I)
# "make the name Alex Morgan": no "to", so only the known box names
MAKE_FIELD_RE = re.compile(_FORM_LEAD + r"make (?:the |my )(?P<field>full name|first name|last name|name|college email|email|"
                           r"phone(?: number)?|mobile(?: number)?|number|college|university|degree|course|city|linkedin|"
                           r"github|portfolio|website|graduation year|batch) (?P<value>.+?)(?: instead)?[.!]*$", re.I)
CLEAR_RE = re.compile(_FORM_LEAD + r"(?:remove|clear|delete|erase|empty|wipe|blank(?: out)?|get rid of|take out|cut|rub out) "
                      r"(?:out )?(?:the |my )?(?P<fields>.+?)(?: box| field| boxes| fields)?(?: (?:from|in) (?:the |this )?form)?"
                      r"(?: too| as well| please)?[.!]*$", re.I)
UNDO_FORM_RE = re.compile(_FORM_LEAD + r"(?:undo(?: that| it| the last (?:change|one))?|put it back|change it back|"
                          r"change (?:it |that )?back|revert(?: it| that)?|go back)[.!]*$", re.I)
# "change the phone to 99 and the name to Alex": one change per "<field> to <value>" after the first
_MORE_CHANGES_RE = re.compile(r",? and (?:(?:change|make|set) )?(?:the |my )(?P<field>[\w' -]{2,30}?) (?:to|as) ", re.I)


YT_TODAY_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:how(?:'s| is| was) my (?:youtube )?channel(?: doing| doing today| today)?|"
                         r"(?:what are |show me |give me |tell me )?(?:my |the |today'?s )?(?:youtube|channel)(?: channel)? "
                         r"(?:stats|numbers|report|analytics)(?: (?:for )?today)?|how many (?:views|likes|comments) "
                         r"(?:did i get|have i got|today)(?: today)?(?: on youtube)?)[?.!]*$", re.I)
YT_COUNT_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?how many (?:subscribers|subs)(?: do i have| does my (?:youtube )?channel have)?"
                         r"(?: on (?:my )?youtube)?(?: now)?[?.!]*$", re.I)
YT_STOP_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:stop|turn off|cancel|pause) (?:the |my )?(?:nightly |daily )?(?:youtube|subscriber|channel)"
                        r"(?: subscriber)? (?:alerts?|notifications?|reports?|updates?|watch(?:ing)?)[.!]*$", re.I)
YT_START_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:(?:turn|switch) on|start|resume) (?:the |my )?(?:nightly |daily )?"
                         r"(?:youtube|channel) (?:report|notifications?|updates?)[.!]*$", re.I)


STUDIO_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:can you |please )?(?:open|show(?: me)?|go to|take me to|pull up)(?: up)? "
                       r"(?:my |the )?(?:youtube )?(?:channel(?:'s)? |studio )?(?:youtube )?(?P<page>dashboard|analytics|"
                       r"content|videos|comments|subtitles|monetis?z?ation|customis?z?ation|studio)"
                       r"(?: (?:of|for|on) my (?:youtube )?channel| page| tab)?(?: in (?:my )?(?:first |personal )?"
                       r"(?:chrome )?(?:profile)?)?[.!?]*$", re.I)
MY_CHANNEL_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:can you |please )?(?:open|show(?: me)?|go to)(?: up)? my (?:youtube )?"
                           r"channel(?: page)?[.!?]*$", re.I)


def _youtube_subs(command: str):
    if (m := STUDIO_RE.match(command)) and (m["page"].lower() != "studio" or re.search(r"\b(?:my|youtube|channel)\b",
                                                                                       command, re.I)) and \
            (re.search(r"\b(?:channel|youtube|studio)\b", command, re.I) or m["page"].lower() == "dashboard"
             and re.search(r"\bmy\b", command, re.I)):
        from jarvis.tools import youtube_subs
        page = "dashboard" if m["page"].lower() == "studio" else m["page"].lower()
        try:
            return ToolCall("open_chrome_profile", {"profile": "first", "url": youtube_subs.studio_url(page)})
        except LookupError:
            return None
    if MY_CHANNEL_RE.match(command):
        from jarvis.tools import youtube_subs
        if youtube_subs.channel_id():
            return ToolCall("open_chrome_profile", {"profile": "first",
                                                    "url": f"https://www.youtube.com/channel/{youtube_subs.channel_id()}"})
    if YT_TODAY_RE.match(command):
        return ToolCall("youtube_today", {})
    if YT_START_RE.match(command):
        return ToolCall("start_youtube_report", {})
    if YT_COUNT_RE.match(command):
        return ToolCall("youtube_subscribers", {})
    if YT_STOP_RE.match(command):
        return ToolCall("stop_youtube_alerts", {})
    return None


_PROFILE_KIND = r"(?P<kind>work|office|college|personal|own|main|normal|first|second|other|managed|dark grey|grey|gray)"
_SITE = r"(?P<url>(?:https?://)?[\w-]+(?:\.[\w-]+)+(?:/\S*)?|youtube|gmail|google|google drive|drive|google docs|docs|classroom|calendar)"
CHROME_PROFILE_RES = [
    # "open my profile", "open the work profile", "switch to my work profile", "open my work chrome profile"
    re.compile(r"^(?:open|launch|start|switch to|go to|use|change to)(?: up)? (?:my |the )?(?:(?P<kind>[\w ]{1,25}?) )?"
               r"(?:chrome |google chrome )?profile(?: (?:in|on) chrome)?$", re.I),
    # "open work chrome", "open chrome work", "open chrome with my work profile", "open work", "open my personal chrome"
    re.compile(r"^(?:open|launch|start|switch to)(?: up)? (?:my |the )?" + _PROFILE_KIND + r" (?:google )?chrome(?: profile)?$", re.I),
    re.compile(r"^(?:open|launch|start)(?: up)? (?:google )?chrome (?:with |in |on |as |using |for )?(?:my |the )?" + _PROFILE_KIND
               + r"(?: profile| account)?$", re.I),
    re.compile(r"^(?:open|launch|start)(?: up)? (?:my )?(?P<kind>work|office)$", re.I),
    # "open youtube in my work profile", "open gmail on work chrome"
    re.compile(r"^(?:open|go to|launch) " + _SITE + r" (?:in|on|with|using) (?:my |the )?" + _PROFILE_KIND
               + r"(?: chrome)?(?: profile| account)?$", re.I),
]
SITE_URLS = {"youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "drive": "drive.google.com",
             "google drive": "drive.google.com", "docs": "docs.google.com", "google docs": "docs.google.com",
             "classroom": "classroom.google.com", "calendar": "calendar.google.com"}


def _known_profile_word(kind: str) -> bool:
    from jarvis.tools import apps
    if re.fullmatch(r"(?:(?:my|the) )?(?:chrome|google chrome)", kind) or apps.WORK_WORDS_RE.search(kind) or \
            apps.PERSONAL_WORDS_RE.fullmatch(kind.split()[-1]):
        return True
    try:
        return any(re.search(rf"\b{re.escape(p['name'].lower())}\b", kind) for p in apps.chrome_profiles())
    except LookupError:
        return False


def _names_profile(text: str) -> bool:
    """A Chrome profile's own name is in the sentence ("open the Your Chrome profile")."""
    from jarvis.tools import apps
    try:
        return any(re.search(rf"\b{re.escape(p['name'].lower())}\b", text) for p in apps.chrome_profiles())
    except LookupError:
        return False


def _chrome_profile(command: str):
    command = re.sub(r"^(?:(?:hey )?jarvis,? )?(?:can you |could you |please )?", "", command, flags=re.I).rstrip(".!? ")
    for pattern in sorted(CHROME_PROFILE_RES, key=lambda p: "url" not in p.groupindex):  # "open X in my work profile" first
        if m := pattern.match(command):
            url = m.groupdict().get("url") or ""
            kind_said = (m.groupdict().get("kind") or "").strip().lower()
            if kind_said and not _known_profile_word(kind_said) and not _names_profile(command.lower()):
                return None  # "open my Instagram profile" isn't a Chrome profile
            # The whole phrase, minus the site: names with spaces ("Your Chrome") and "work" anywhere both count.
            kind = re.sub(r"\s+", " ", command.replace(url, " ") if url else command).strip()
            return ToolCall("open_chrome_profile", {"profile": kind, **({"url": SITE_URLS.get(url.lower(), url)} if url else {})})
    return None


def _form_edit(command: str):
    from jarvis.tools import profile
    if not profile.can_change():
        return None
    if UNDO_FORM_RE.match(command):
        return ToolCall("undo_detail", {})
    if m := CHANGE_IT_RE.match(command):
        return ToolCall("change_detail", {"field": "it", "value": m["value"]})
    for pattern in (CHANGE_TO_RE, SHOULD_BE_RE, PUT_IN_RE, MAKE_FIELD_RE):
        if m := pattern.match(command):
            first_field, rest = m["field"], m["value"]
            parts = _MORE_CHANGES_RE.split(rest)  # value, field, value, field, value...
            calls = [ToolCall("change_detail", {"field": first_field, "value": parts[0].strip(" .,")})]
            calls += [ToolCall("change_detail", {"field": f, "value": v.strip(" .,")})
                      for f, v in zip(parts[1::2], parts[2::2])]
            return calls if len(calls) > 1 else calls[0]
    if (m := CLEAR_RE.match(command)) and not re.fullmatch(r"(?:(?:this|that|whole|entire|text|input) )*(?:box|field)", m["fields"], re.I):
        # ("clear the box" names no field: the one with the cursor, further down)
        return ToolCall("clear_detail", {"fields": re.sub(r"\b(?:the|my) ", "", m["fields"])})
    return None


EMAIL_CHOICE_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:the |my |use (?:the |my )?|put (?:the |my )?)?(?P<which>personal|"
                             r"college|gmail|student|university|uni|official|normal|other)(?: one| email| mail| id| address)?"
                             r"(?: one| please)?[.!]*$", re.I)
SUBMIT_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:ok(?:ay)?,? |yes,? |now |please |go ahead and |looks good,? )*"
                       r"submit(?: it| the form| the application| this)?(?: now| please)?[.!]*$", re.I)


# Searches that aren't "open a search page" (2026-12-13 routing check): "...and tell me the difference" wants an
# answer, "...and keep that price as the baseline" is a stock watch, "search for that then also" needs the
# conversation to know what "that" is.
NOT_BROWSER_RE = re.compile(r"\b(?:and |then )?tell me\b|\bcompare\b|\bdifference\b|\bbaseline\b|"
                            r"\b(?:keep|watch|monitor|track)\b.*\bprice\b|\bkeep an eye\b", re.I)
PRONOUN_QUERY_RE = re.compile(r"^(?:that|it|this|those|them|these|the same)\b", re.I)


def _web_search(command: str) -> ToolCall | None:
    m = SEARCH_WEB_RE.match(command.strip())
    if not m or NOT_WEB_SEARCH_RE.search(m["q"]) or NOT_WEB_SEARCH_RE.search(command):
        return None
    if NOT_BROWSER_RE.search(command) or PRONOUN_QUERY_RE.match(m["q"].strip(" ,\"'")):
        return None
    query = m["q"].strip(" ,\"'")
    site = (m["site"] or m["site2"] or "").lower()
    site = "" if site in ("google", "safari", "the web", "the internet", "online") else site
    return ToolCall("browser_search", {"query": query, "site": site}) if query else None


# "what is open" went to a web search (2026-12-27). A place after it (on my screen, on desktop 2, near me) is another question.
APPS_OPEN_RE = re.compile(r"^\W*(?:(?:so|and|okay|jarvis)[\s,]+)*(?:(?:what|which) (?:all )?(?:apps|applications|programs) (?:are|do i have) (?:currently )?(?:open|running)|"
                          r"what(?:['’]?s| is| all is| do i have| have i got) (?:currently )?open)(?: right now| now| currently)?(?: on (?:my|this|the) (?:mac|macbook|laptop|computer))?(?: right now| now)?\W*$", re.I)


def match(text: str) -> ToolCall | None:
    # "Open WhatsApp, search Kabir and call him": one call, not three steps (the user, 2026-12-12). Before the
    # WhatsApp lead-in is taken off below.
    from jarvis.tools.calc import asked, plain_sum
    if conversion := asked(text):  # "how many minutes in a week" is no trip to a place called "in a week"
        return ToolCall("calculate", {"expression": conversion})
    if found := plain_sum(text):
        return ToolCall("calculate", found)
    if APPS_OPEN_RE.match(text):
        return ToolCall("list_running_apps", {"_say": True})
    if m := CALL_STEPS_RE.match(_clean(text).rstrip(".")):
        return ToolCall("call_chat", {"name": m["to"].strip(" ,"), "video": bool(m["video"])})
    if chrome := _chrome_profile(text.strip()):  # before the web search: "open youtube in my work profile"
        return chrome
    if search := _web_search(_clean(text)):
        return search
    if (m := EMAIL_CHOICE_RE.match(_clean(text))):
        from jarvis.tools import profile
        if profile.can_change():  # waiting for a choice, or switching the one already filled
            return ToolCall("choose_email", {"which": m["which"]})
    if yt := _youtube_subs(_clean(text)):
        return yt
    if form_edit := _form_edit(_clean(text)):
        return form_edit
    if SUBMIT_RE.match(_clean(text)):
        return ToolCall("submit_form", {})
    if call := _checked_shapes(_clean(text).rstrip(".")):
        return call
    text = WHATSAPP_LEAD_RE.sub(r"\1", _clean(text))
    command = text.rstrip(".")
    # Before the research shortcuts: "find the page I saved about Prague hotels" isn't a hotel search.
    if SAVED_PAGE_RE.search(command) and (m := SAVED_ABOUT_RE.search(command)):
        return ToolCall("find_saved_page", {"about": m["about"].strip(" ,")})
    # Before research too: "open the second one" after a file search opens that file, not a web result.
    if files_call := _files(command):
        return files_call
    # Before WhatsApp: "send this file to my phone" goes to your own chat, not a chat called "my phone".
    if plan_call := _planner(command):
        return plan_call
    if chat_call := _whatsapp_messages(text, command):
        return chat_call
    if work_call := _workday(command):
        return work_call
    if movie_call := _showtimes(command):
        return movie_call
    if clock_call := _remind_at(command):
        return clock_call
    # Also before research: "order AirPods on Amazon" opens Amazon, not a Google Shopping comparison.
    if places_call := _places(command):
        return places_call
    if call := _repeat(command):
        return call
    if m := CALENDAR_RE.match(command.strip()):
        day = re.sub(r"^the ", "", (m["day"] or "today").strip(), flags=re.I)
        return ToolCall("get_events", {"day": day})
    if call := _app_command(command):
        return call
    if m := OPEN_SITE_RE.match(command):
        # "Open the Honey and Dough website": Google's first result, opened directly. Asked to the model,
        # it said "I need a full web address".
        return ToolCall("open_url", {"url": "https://www.google.com/search?" + urllib.parse.urlencode(
            {"q": f"{m['site'].strip()} official website", "btnI": "1"})})
    if BRIGHTNESS_UP_RE.match(command) and not _NEEDS_DIRECTION.search(command):
        return ToolCall("brighten_screen", {})
    if BRIGHTNESS_DOWN_RE.match(command) and not _NEEDS_DIRECTION.search(command):
        return ToolCall("dim_screen", {})
    if RUN_AND_FIX_RE.match(command):
        return ToolCall("run_and_fix", {})
    if m := RUN_FILE_RE.match(command):
        # "with 2 and 3" -> typed into the program as two lines.
        inputs = [i.strip(" .") for i in re.split(r",|\band\b|\bthen\b", m["inputs"] or "") if i.strip(" .")]
        return ToolCall("run_file", {"inputs": "\n".join(inputs)} if inputs else {})
    if READ_DOC_RE.match(command):
        return ToolCall("read_document", {})
    if FIX_CODE_RE.match(command):
        return ToolCall("fix_code", {})
    if COPY_RE.match(command):
        return ToolCall("copy_selection", {})
    if CIRCLE_RE.match(command):
        return ToolCall("circle_screen", {})
    if m := FILE_RE.match(command):
        name = re.sub(r"\s+dot\s+", ".", m["name"].strip(" ,"), flags=re.I)
        if "." not in name and (m["lang"] or "").lower() in EXTENSIONS:
            name += EXTENSIONS[m["lang"].lower()]
        args = {"name": name, "folder": m["folder"] or ""}
        if m["code"] or m["code2"]:
            args["code_description"] = m["code"] or m["code2"]
        return ToolCall("create_file", args)
    if (m := FIND_NAME_RE.match(command)) and _named_on_mac(m["name"]):
        return ToolCall("find_files", {"name": m["name"]})
    if (m := FLIGHTS_RE.search(command)) and m["day"]:
        from jarvis.tools.flights import preferences
        day = re.sub(r"\bof\b ?", "", m["day"]).strip()
        return ToolCall("find_flights", {"origin": m["origin"].strip().title(), "destination": m["dest"].strip().title(),
                                         "day": day, **preferences(command)})
    if not FLIGHTS_RE.search(command) and (m := FLIGHTS_TO_RE.search(command)):
        from jarvis.config import load_config
        from jarvis.tools.flights import preferences
        if home := load_config().get("flights", {}).get("home_airport"):
            day = re.sub(r"\bof\b ?", "", m["day"]).strip()
            return ToolCall("find_flights", {"origin": home, "destination": m["dest"].strip().title(), "day": day,
                                             **preferences(command)})
    # Follow-ups to a flight search a few minutes ago: re-ranked in code, instantly.
    if FLIGHT_FOLLOWUP_RE.search(command) and not FLIGHTS_RE.search(command):
        from jarvis.tools import flights
        wanted = flights.preferences(command)
        if wanted and flights.recent_search() and flights.is_followup(command):
            return ToolCall("rank_flights", wanted)
    if stock_call := _stocks(command):
        return stock_call
    if m := WATCH_RE.match(command):
        from jarvis.tools.research import criteria
        query = research_query(m["q"] or m["q2"])
        include = criteria(command).get("include", "")
        return ToolCall("watch_price", {"query": query, **({"include": include} if include else {})})
    if m := UNWATCH_RE.match(command):
        from jarvis.tools import prices
        if prices._load() and prices._find(prices._load(), m["q"]):
            return ToolCall("stop_watching_price", {"name": m["q"]})
    if WATCHED_RE.match(command):
        return ToolCall("check_watched_prices", {})
    if research_call := _research(command):
        return research_call
    if CODE_RE.search(command):
        lang = LANGUAGE_RE.search(command)
        return ToolCall("write_code", {"description": text, "language": lang[1] if lang else ""})
    if FORM_RE.match(command):
        # "Help me fill this form": the details Jarvis knows go straight in (the user, 2026-12-12).
        return ToolCall("fill_my_details", {})
    if BRIEFING_RE.match(command):
        return ToolCall("daily_briefing", {})
    if m := DESKTOP_RE.match(command):
        return ToolCall("switch_desktop", {"to": (m["n"] or m["o"] or m["d"] or m["side"]).lower()})
    if m := PRESS_RE.match(command):
        return ToolCall("press_keys", {"keys": _keys(m["keys"])})
    if activity_call := _activity(command):
        return activity_call
    if JOIN_SCREEN_RE.match(command):
        return ToolCall("join_meeting", {"on_screen": True})
    if JOIN_MEETING_RE.match(command):
        return ToolCall("join_meeting", {})
    if SAVE_PAGE_RE.match(command):
        return ToolCall("save_page", {})
    if routine_call := _routine(command):
        return routine_call
    if chat_call := _whatsapp(text, command):
        return chat_call
    for pattern in (MESSAGE_SEND_TO_RE, MESSAGE_WITH_SEP_RE, MESSAGE_NUMBER_RE, MESSAGE_NAME_RE):
        if m := pattern.match(text):
            to, msg = m["to"].strip(" ,"), m["msg"].strip()
            if to.lower() in NOT_RECIPIENTS or not msg:
                return None
            if pattern is MESSAGE_NAME_RE and re.fullmatch(r"(?-i:[A-Z])[\w'-]+", msg):
                return None  # "message Advik Sethi": a full name, not a one-word message
            msg = msg[0].upper() + msg[1:]
            if not PHONE_ONLY_RE.match(to):  # no contacts on this Mac: a name is found in WhatsApp
                return ToolCall("message_chat", {"name": to, "message": msg, "send": True})
            return ToolCall("send_message", {"recipient": to, "message": msg})
    return None


# Shapes the model got wrong in the routing check (tmp/real_check.py, 2026-12-13), each written for the kind of
# sentence, not the one test line.
SCREEN_QUESTION_RE = re.compile(
    _PREFIX + r"(?:just )?(?:what(?:'s| is) the (?:right |correct )?answer (?:to|for|of) (?:this|that|the) "
    r"(?:question|problem|one|quiz|mcq)(?: on (?:my|the) screen)?|(?:answer|solve) (?:this|that) (?:question|problem|mcq)"
    r"(?: for me)?)$", re.I)
# "Shut down" was turned into a made-up AppleScript; Jarvis never shuts the Mac down, the screen can sleep (it asks).
SHUT_DOWN_RE = re.compile(_PREFIX + r"shut ?down(?: the (?:screen|display))?(?: now| please)?$", re.I)
SCROLL_RE = re.compile(
    _PREFIX + r"(?:just )?scroll(?: (?:a bit|a little(?: bit)?|slightly|some(?: more)?|more))? (?P<dir>up|down)"
    r"(?: (?:a bit|a little(?: bit)?|slightly|more|some more))?(?: (?:on|in) (?:my|the|this) (?:window|page|screen))?"
    r"(?: please)?$", re.I)
# "Can you just pause it?" got cancel_timer: there is no paused timer, only music.
PAUSE_RE = re.compile(_PREFIX + r"(?:just )?(?P<a>pause|resume|unpause)(?: it| this| that| the (?:music|song|track)| music)?"
                      r"(?: please| now)?$", re.I)
ORDINALS = {w: i + 1 for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth tenth".split())}
ORDINALS.update({w: i + 1 for i, w in enumerate("one two three four five six seven eight nine ten".split())})
# "Play the third song", "play song 3", "play the first one", "play the first song that you see".
SONG_NUMBER_RE = re.compile(_PREFIX + r"(?:play|put on|start)(?: me)? (?:the )?(?:(?P<n>" + "|".join(ORDINALS) +
                            r"|\d+(?:st|nd|rd|th)?) (?:song|track|one)|(?:song|track|number) (?P<d>\d+|" +
                            "|".join(ORDINALS) + r"))\b(?: (?:in|on|of|from) (?:the|this|my) (?:playlist|album|list))?"
                            r"(?: that you see| on (?:the )?screen| please| now)*$", re.I)
# "Play this playlist from the start", "start the playlist over", "play the album from the beginning".
PLAYLIST_START_RE = re.compile(_PREFIX + r"(?:play|start)(?: this| the| my)? (?:playlist|album)"
                               r"(?: (?:from|at) (?:the )?(?:start|beginning|top|first (?:one|song))| (?:over|again))"
                               r"(?: (?:from|with) the first (?:one|song))?(?: please| now)*$", re.I)
# "Play this song from the start", "restart the song", "play it again".
SONG_RESTART_RE = re.compile(_PREFIX + r"(?:(?:play|start) (?:this|the|that) (?:song|track) (?:from the (?:start|beginning|top)|"
                             r"again|over)|restart (?:this|the) (?:song|track))(?: please| now)*$", re.I)
_SITE_URLS = {"youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "amazon": "amazon.in",
              "netflix": "netflix.com", "instagram": "instagram.com", "twitter": "x.com", "reddit": "reddit.com",
              "github": "github.com", "linkedin": "linkedin.com", "flipkart": "flipkart.com", "wikipedia": "wikipedia.org",
              "chatgpt": "chatgpt.com", "zomato": "zomato.com", "swiggy": "swiggy.com", "myntra": "myntra.com"}
GO_TO_SITE_RE = re.compile(
    _PREFIX + r"(?:(?:open|launch|start) (?:the |my )?(?:browser|chrome|google chrome|safari),? (?:and |then )?)?"
    r"(?:go to|take me to|head to) (?P<site>" + "|".join(_SITE_URLS) + r")(?:\.com)?(?: please)?$", re.I)
# "Type add dark mode in the message box", "add X in the app's message box": the box in front. (A named app,
# "in Claude's box", is TYPE_IN_APP_RE.)
TYPE_IN_BOX_RE = re.compile(
    _PREFIX + r"(?:just )?(?:type|write|add|put|enter) (?P<msg>.+?) (?:in|into|on) (?:the |this |that )?"
    r"(?:(?:app'?s? )?(?:input |message |text |chat |search )?(?:box|field|bar)(?: of (?:the|this) app)?|app)$", re.I)
TYPE_IN_WHATSAPP_RE = re.compile(_PREFIX + r"(?:just )?(?:type|write|put) (?P<msg>.+?) (?:in|into|on) whatsapp(?: chat)?$", re.I)
# "Type 'call me back' in Mom's chat, don't send it": a draft in that chat, unsent.
TYPE_IN_CHAT_RE = re.compile(
    _PREFIX + r"(?:just )?(?:type|write|draft|put) (?P<msg>.+?) (?:in|into|to) (?:the chat (?:with|of) "
    + _NOT_PERSON + r"(?P<to2>[\w.'-]+(?: [\w.'-]+){0,2}?)|" + _NOT_PERSON + r"(?P<to>[\w.'-]+(?: [\w.'-]+){0,2}?)'s "
    r"(?:whatsapp )?chat)(?:,? (?:but )?(?:don't|do not|dont) send(?: it)?(?: yet)?)?$", re.I)
_DONT_SEND_RE = re.compile(r"\b(?:don't|do not|dont) send\b", re.I)
_SHORT_SAYING_RE = re.compile(r"^[\"'“”]|[\"'“”]$")


def _checked_shapes(command: str) -> ToolCall | None:
    if SCREEN_QUESTION_RE.match(command):
        return ToolCall("look_at_screen", {})
    if SHUT_DOWN_RE.match(command):
        return ToolCall("sleep_display", {})
    if m := SCROLL_RE.match(command):
        little = re.search(r"\b(?:a bit|a little|slightly)\b", command, re.I)
        return ToolCall("scroll", {"direction": m["dir"].lower(), **({"amount": "little"} if little else {})})
    if m := PAUSE_RE.match(command):
        return ToolCall("media_control", {"action": "pause" if m["a"].lower() == "pause" else "play"})
    if m := SONG_NUMBER_RE.match(command):
        n = m["n"] or m["d"]
        return ToolCall("play_song_number", {"number": ORDINALS.get(n.lower(), None) or int(re.sub(r"\D", "", n))})
    if PLAYLIST_START_RE.match(command):
        return ToolCall("play_song_number", {"number": 1})
    if SONG_RESTART_RE.match(command):
        return ToolCall("media_control", {"action": "restart"})
    if m := GO_TO_SITE_RE.match(command):
        return ToolCall("open_url", {"url": "https://" + _SITE_URLS[m["site"].lower()]})
    if (m := TYPE_IN_CHAT_RE.match(command)) and not _names_other_app(command):
        msg = _SHORT_SAYING_RE.sub("", m["msg"].strip()).strip()
        if msg:
            return ToolCall("message_chat", {"name": (m["to"] or m["to2"]).strip(), "message": msg,
                                             "send": False})
    if m := TYPE_IN_WHATSAPP_RE.match(command):
        msg = _SHORT_SAYING_RE.sub("", m["msg"].strip()).strip()
        if msg:
            return ToolCall("type_chat_message", {"message": msg})
    if (m := TYPE_IN_BOX_RE.match(command)) and not _names_other_app(command):
        msg = _SHORT_SAYING_RE.sub("", m["msg"].strip()).strip()
        if msg:
            return ToolCall("type_text", {"text": msg})
    return None


# "Join this meeting" with a Meet or Zoom link in the chat or page in front.
_CALL = r"(?:meeting|call|meet|zoom|teams|google meet|video call)(?: call| link| meeting)?"
_WHERE = (r"(?: (?:on|in|from) (?:my |the |this )?(?:screen|chat|whatsapp|message|mail|email|page)"
          r"| (?:he|she|they|someone) (?:just )?(?:sent|shared|posted)(?: me)?| here)")
JOIN_SCREEN_RE = re.compile(
    _PREFIX + rf"(?:join (?:this|that)(?: one)?(?: {_CALL})?{_WHERE}?"
    rf"|(?:join|open) (?:the|this|that) {_CALL}{_WHERE}"
    rf"|(?:open|get me into|take me (?:in)?to) (?:this|that) {_CALL}{_WHERE}?)(?: now)?(?: please)?$", re.I)
JOIN_MEETING_RE = re.compile(
    _PREFIX + r"(?:(?:join|open|start) (?:the |my )?(?:meeting|call|zoom|google meet|meet|teams)(?: call| link| meeting)?"
    r"|open (?:the |my )?(?:meeting|call|zoom|meet|teams) link)(?: now)?(?: please)?$", re.I)
SAVE_PAGE_RE = re.compile(
    _PREFIX + r"(?:(?:remember|save|bookmark|keep)(?: this| the| that)? (?:page|article|site|website|link|tab|one)"
    r"|bookmark (?:this|that|it))(?: for (?:me|later))?(?: please)?$", re.I)


# "Find the page I saved about Prague hotels": the model sent it to a web search 2 of 2 times.
SAVED_PAGE_RE = re.compile(
    r"\b(?:pages?|articles?|sites?|websites?|links?|bookmarks?)\b (?:that |which )?(?:i|we) (?:saved|bookmarked|kept)"
    r"|\b(?:my )?saved (?:pages?|articles?|links?|bookmarks?)\b", re.I)
SAVED_ABOUT_RE = re.compile(r"\b(?:about|on|for|regarding) (?P<about>.+?)(?: (?:yesterday|today|last week|earlier))?$", re.I)


NOTE_RE = re.compile(_PREFIX + r"(?:just )?(?:note to self|make a note(?: to self)?(?: that| saying| that says)?|(?:jot|write|note) (?:this |it )?down(?: that)?)[:,]? (?P<t>.+)$", re.I)
READ_NOTES_RE = re.compile(
    _PREFIX + r"(?:(?:read|what are|show me|tell me|go through)(?: me)? my notes(?: to self)?|(?:read me |tell me )?what (?:did )?i (?:noted?|wrote|write|jotted) down)"
    r"(?: (?:from |for )?(?P<when>today|yesterday|this week|last week|this month))?(?: about (?P<about>.+?))?$", re.I)
_OPEN = r"(?:open|go to|start|switch to|use)"
APP_REMINDER_RE = re.compile(
    _PREFIX + rf"(?:(?:next time|when(?:ever)?|once|as soon as) i {_OPEN} (?P<app>[\w .'-]+?),? remind me (?:to |about |of )?(?P<what>.+)"
    rf"|remind me (?:to |about |of )?(?P<what2>.+?),? (?:when(?:ever)?|next time|once|as soon as) i {_OPEN} (?P<app2>[\w .'-]+?))$", re.I)
COPIED_AGO_RE = re.compile(_PREFIX + r"what (?:did i(?: just| last)?|was the (?:last )?(?:thing|text|link) i(?: just)?) cop(?:y|ied)(?: last| earlier| before| today| recently)?(?: (?:about |around )?(?P<n>\d+|a|one|two|five|ten|fifteen|twenty|thirty) (?P<unit>minutes?|hours?) ago)?$", re.I)
PASTE_BEFORE_RE = re.compile(_PREFIX + r"paste (?:the |that )?(?P<kind>link|text|thing|one)? ?(?:that )?i copied (?:before (?:this|that|the last)(?: one)?|earlier|previously)$", re.I)
TIME_SPENT_RE = re.compile(
    _PREFIX + r"(?:how (?:long|much time) (?:was i|have i been|did i (?:spend|waste)|i spent|have i (?:spent|wasted))(?: today)? (?:on|in|using) (?P<what>.+?)"
    r"|where did (?:my|all my) time go)(?: (?P<period>today|yesterday|this week))?$", re.I)
_NUMBER_WORDS = {"a": 1, "one": 1, "two": 2, "five": 5, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30}


# Files, screenshots, Downloads and dictation.
_KIND = (r"pdf|word file|word document|word doc|doc|document|excel(?: sheet| file)?|spreadsheet|sheet|csv|presentation"
         r"|slides|deck|powerpoint|ppt|keynote|image|photo|picture|video|recording|audio file|voice note|zip(?: file)?|file")
_WHEN = (r"today|yesterday|this week|last week|this month|last month|\d+ (?:days|weeks) ago"
         r"|(?:on )?(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
         r"|(?:\d{1,2}(?:st|nd|rd|th)? )?(?:january|february|march|april|may|june|july|august|september|october|november|december)(?: \d{1,2}(?:st|nd|rd|th)?)?")
FIND_DOC_RE = re.compile(
    _PREFIX + r"(?:find|where(?:'s| is)|look for|search for|locate|get|pull up|dig up)(?: me)? (?:the |my |that |a )?"
    rf"(?P<kind>{_KIND})s? (?:about |on |with |for |of |called |named |regarding |that has |which has )?(?P<about>.+?)"
    rf"(?:,? (?:from |in |that i (?:got|downloaded|saved|made) |i (?:got|downloaded|saved|made) )?(?P<when>{_WHEN}))?$", re.I)
SCREENSHOT_RE = re.compile(
    _PREFIX + r"(?:find|open|show(?: me)?|get|pull up|where(?:'s| is)) (?:the |my |that )?screen ?shot "
    r"(?:with|of|about|showing|that (?:has|shows)|which (?:has|shows)|where|from|for) (?P<about>.+)$", re.I)
OPEN_FOUND_RE = re.compile(
    _PREFIX + r"(?:(?P<show>show|reveal)|open)(?: me)? (?:it|that|this|the file|(?:the )?(?P<ord>first|second|third|fourth|fifth|last)"
    r"(?: one| file| screenshot)?|number (?P<n>\d+)|that file)(?P<finder> in (?:the )?finder)?(?: please)?$", re.I)
CLEAN_DOWNLOADS_RE = re.compile(
    _PREFIX + r"(?:clean|tidy|sort|organi[sz]e|clear)(?: up| out)? (?:my |the )?downloads?(?: folder)?(?: please)?$", re.I)
UNDO_DOWNLOADS_RE = re.compile(_PREFIX + r"undo (?:the |that |my )?(?:downloads? )?(?:folder )?clean ?-?up(?: of (?:my |the )?downloads)?$", re.I)
DICTATION_RE = re.compile(
    _PREFIX + r"(?:(?:start|begin|take|turn on)(?: a)? dictation|(?:let me |i (?:want|wanna) to |i'll |i will )?dictate"
    r"(?: (?:an|a|the|this|my) (?:email|mail|message|note|letter|document|reply|text))?)(?: (?:mode|now|please))?$", re.I)

# "Find my resume", "where did I put the rental agreement": no file type said, but a paper-like thing is.
_DOC_NOUNS = (r"resume|cv|passport|aadhaar|aadhar|pan card|agreement|contract|lease|invoice|receipt|bill|ticket|boarding pass"
              r"|certificate|statement|report|marksheet|mark sheet|transcript|offer letter|letter|policy|form|application"
              r"|assignment|notes|essay|thesis|proposal|budget|itinerary|visa|insurance|salary slip|payslip")
FIND_THING_RE = re.compile(
    _PREFIX + r"(?:find|where(?:'s| is| are)|look for|locate|pull up|dig up|where did i (?:put|keep|save|leave))(?: me)? "
    rf"(?P<about>(?:my |the |that |a )?.*?\b(?:{_DOC_NOUNS})(?:e?s)?\b.*?)"
    rf"(?:,? (?:from |in )?(?P<when>{_WHEN}))?$", re.I)
DICTATE_SAID_RE = re.compile(r"\b(?:type|write|take) (?:down |out )?(?:what|whatever|everything|all) i (?:say|speak|dictate|tell you)\b"
                             r"|\btype as i (?:speak|talk|say)\b", re.I)


def _files(command: str) -> ToolCall | None:
    from jarvis.tools import finder, research
    if m := SCREENSHOT_RE.match(command):
        return ToolCall("find_screenshot", {"about": m["about"].strip(" ,")})
    # The instant way, for the plainest wording about the latest list; any other wording is the model's (use_item).
    if (m := OPEN_FOUND_RE.match(command)) and finder.recent() and things.newest_source() in ("", "files") and finder._last["at"] > research._last["at"]:
        number = int(m["n"]) if m["n"] else (len(finder._last["paths"]) if (m["ord"] or "").lower() == "last"
                                             else ORDINALS.get((m["ord"] or "first").lower(), 1))
        return ToolCall("open_found", {"number": number, "reveal": bool(m["show"] or m["finder"])})
    if m := FIND_DOC_RE.match(command):
        kind = m["kind"].lower()
        args = {"about": m["about"].strip(" ,"), "kind": "" if kind == "file" else kind}
        if m["when"]:
            args["when"] = re.sub(r"^on ", "", m["when"].lower())
        return ToolCall("find_document", args)
    # "look for Avengers tickets at Ambience Mall" is the web, not a ticket PDF on this Mac.
    if (m := FIND_THING_RE.match(command)) and not re.search(
            r"\b(?:flights?|hotels?|cheap|best|near(?:est|by)?|online|site|website|web|internet|book(?:ing|my ?show)?|"
            r"movies?|films?|cinemas?|pvr|inox|showtimes?|shows|malls?|concerts?|matches|gigs?|events?|available|"
            r"availability|prices?|releas\w*|delhi|ncr|gurgaon|gurugram|noida|mumbai|bangalore)\b", command, re.I):
        args = {"about": re.sub(r"^(?:my|the|that|a) ", "", m["about"].strip(" ,"), flags=re.I)}
        if m["when"]:
            args["when"] = re.sub(r"^on ", "", m["when"].lower())
        return ToolCall("find_document", args)
    if CLEAN_DOWNLOADS_RE.match(command):
        return ToolCall("clean_downloads", {})
    if UNDO_DOWNLOADS_RE.match(command):
        return ToolCall("undo_downloads_cleanup", {})
    if DICTATION_RE.match(command) or DICTATE_SAID_RE.search(command):
        return ToolCall("start_dictation", {})
    return None


_SITES = (r"zomato|swiggy(?: instamart)?|instamart|eazydiner|magicpin|dineout|district|tripadvisor|booking(?:\.com)?|makemytrip"
          r"|amazon|flipkart|blinkit|zepto|bigbasket|big basket|myntra|ajio|nykaa|croma|meesho|youtube|google maps|maps")
OPEN_ON_SITE_RE = re.compile(
    _PREFIX + r"(?:(?:i (?:want|wanna|would like|need) to |i'd like to |let's |i wanna )?(?:open|show(?: me)?|find|search(?: for)?|look up|order|buy|get|check)) "
    rf"(?P<name>.+?) (?:on|in|from|at|using) (?P<site>{_SITES})(?: app| website| dot com)?(?: please)?$", re.I)
ORDER_RE = re.compile(
    _PREFIX + r"(?:i (?:want|wanna|would like|need) to |i'd like to |i wanna |let's |help me )(?:order|buy|get|shop for) (?P<q>.+?)(?: please)?$|" + _PREFIX[1:] + r"(?:show|give|find|get) me (?:some )?(?:options|choices) (?:for|of) (?P<q2>.+?)(?: to (?:order|buy))?(?: please)?$", re.I)
HOME_ADDRESS_RE = re.compile(
    _PREFIX + r"(?:my (?:home |house )?address is|(?:save|set|update|change) my (?:home |house )?address(?: to| as)?:?|i live at) (?P<a>.+)$", re.I)
_FROM_HOME = r"(?: from (?:my |the |our )?(?:home|house|place|flat|society)| from (?:me|here|where i (?:live|stay|am))| from my location)?"
# "How far is Cyber Hub (from my home)": the distance and drive time, said aloud.
DISTANCE_RE = re.compile(
    _PREFIX + rf"(?:how (?:much )?far (?:away )?(?:is|are) (?!(?:you|we|they|i|he|she|things)\b)(?P<p>.+?){_FROM_HOME}(?: by (?:car|road))?"
    rf"|how (?:long|much time) (?:does it|will it|would it) take (?:me )?to (?:get|go|reach|drive) (?:to )?(?P<p3>.+?){_FROM_HOME}"
    rf"|(?:what(?:'s| is) the )?distance (?:to|of|from (?:my )?home to) (?P<p4>.+?){_FROM_HOME}"
    rf"|how many (?:kilometres|kilometers|kms?|minutes|mins|hours) (?:is it |away )?(?:is |to |till |until )?(?P<p5>.+?){_FROM_HOME}"
    rf"|is (?!(?:it|this|that)\b)(?P<p6>.+?) (?:far|close|near)(?: away)?{_FROM_HOME})$", re.I)
# "Open it in Maps", "show me directions to Cyber Hub": Google Maps in the browser.
MAPS_RE = re.compile(
    _PREFIX + r"(?:(?:open|show)(?: me)? (?P<p>.+?) (?:in|on) (?:google )?maps?"
    rf"|(?:get |show |open |give )?(?:me )?(?:the )?directions (?:to|for) (?P<p2>.+?){_FROM_HOME}"
    r"|(?:open|show|get|give)(?: me)? (?:google maps|maps|the map|the directions|directions|the route)(?: for (?:it|this|that))?)(?: please)?$", re.I)
_PRONOUN_PLACE_RE = re.compile(r"^(?:it|this|that|here|there|this place|that place|the place|the route|the directions"
                               r"|the way|directions|the map)$", re.I)
_PRONOUN_NAME_RE = re.compile(r"^(?:it|this|that|this one|that one|the (?P<ord>first|second|third|fourth|fifth|last) one|number (?P<n>\d))$", re.I)


def _places(command: str) -> ToolCall | None:
    from jarvis.tools import places
    # Before "open X on <site>": "open it in Maps" after "how far is Cyber Hub" means that place.
    if (m := MAPS_RE.match(command)) and not ((pn := _PRONOUN_NAME_RE.match((m["p"] or "").strip(" ,")))
                                              and (pn["ord"] or pn["n"])):  # "the second one": the last list
        place = (m["p"] or m["p2"] or "").strip(" ,")
        if not place or _PRONOUN_PLACE_RE.match(place):
            place = places.last_place()
        if place:
            return ToolCall("directions_from_home", {"place": place})
        return None  # "open it in Maps" with no place asked about yet: the model works out "it"
    if m := OPEN_ON_SITE_RE.match(command):
        name, site = m["name"].strip(" ,"), m["site"]
        if p := _PRONOUN_NAME_RE.match(name):
            number = int(p["n"]) if p["n"] else ORDINALS.get((p["ord"] or "first").lower(), 1)
            return ToolCall("open_on_site", {"site": site, "number": number})
        return ToolCall("open_on_site", {"name": re.sub(r"^(?:the |a |an |some )", "", name, flags=re.I), "site": site})
    if m := ORDER_RE.match(command):
        query = research_query(m["q"] or m["q2"])
        if len(query) >= 3:
            from jarvis.tools.research import criteria
            return ToolCall("research_web", {"query": query, "kind": "shopping", **criteria(command)})
    if m := HOME_ADDRESS_RE.match(command):
        return ToolCall("set_home_address", {"address": m["a"].strip()})
    if (m := DISTANCE_RE.match(command)) and (place := (m["p"] or m["p3"] or m["p4"] or m["p5"] or m["p6"] or "").strip(" ,")):
        if _PRONOUN_PLACE_RE.match(place):
            place = places.last_place()  # none: the model works out "it" from the conversation
        elif re.search(r"\bfrom\b|\b(?:stocks?|shares?|price|baseline|christmas|diwali|birthday|exam|deadline|weekend)\b|"
                       r"^(?:the )?(?:moon|sun|mars|venus|jupiter|saturn|mercury|neptune|uranus|pluto|space|"
                       r"the stars?|stars?|andromeda|milky way|horizon|equator|north pole|south pole)$",
                       place, re.I):
            place = ""  # "how far is Lodha from 1300", "how far is Christmas": not a place
        if place:
            return ToolCall("distance_from_home", {"place": place})
    return None


def _activity(command: str) -> ToolCall | None:
    # With a list just found, "note the second one down" means the thing, not those words: the model decides.
    if not things.live() and (m := NOTE_RE.match(command)):
        return ToolCall("note_to_self", {"text": m["t"].strip()})
    if m := READ_NOTES_RE.match(command):
        return ToolCall("read_notes", {k: v for k, v in (("period", m["when"]), ("about", m["about"])) if v})
    if m := APP_REMINDER_RE.match(command):
        return ToolCall("remind_when_open", {"app": (m["app"] or m["app2"]).strip(), "reminder": (m["what"] or m["what2"]).strip()})
    if m := COPIED_AGO_RE.match(command):
        n = _NUMBER_WORDS.get((m["n"] or "").lower()) or int(m["n"]) if m["n"] else 0
        return ToolCall("clipboard_history", {"minutes_ago": n * (60 if (m["unit"] or "").startswith("hour") else 1)})
    if m := PASTE_BEFORE_RE.match(command):
        kind = (m["kind"] or "").lower()
        return ToolCall("paste_earlier_copy", {"number": 2, "kind": kind if kind in ("link", "text") else ""})
    if m := TIME_SPENT_RE.match(command):
        return ToolCall("time_spent", {"what": (m["what"] or "").strip(), "period": (m["period"] or "today").lower()})
    return None


# "Good night" / "good night Jarvis, wake me at 7" / "work mode": a routine from config.yaml.
_ROUTINE_TIME = r"(?:,? (?:and )?(?:wake me(?: up)?|set (?:an |my |the )?alarm)(?: for| at)? (?P<time>\d{1,2}(?:[:.]\d{2})?(?: ?[ap]\.?m\.?)?))?"


def _routine(command: str) -> ToolCall | None:
    from jarvis.tools import routines
    try:
        known = routines.load()
    except Exception as e:  # a broken config.yaml routine mustn't stop every other shortcut
        print(f"[shortcuts] routines unreadable: {e}")
        return None
    phrases = sorted({p for name, r in known.items() for p in [name, *r.get("say", [])]}, key=len, reverse=True)
    names = "|".join(re.escape(p) for p in phrases)
    m = re.match(_PREFIX + rf"(?:(?:start|turn on|run|switch to|go to) )?(?P<name>{names})(?:,? jarvis)?(?: on| mode)?"
                 + _ROUTINE_TIME + r"(?: please)?$", command, re.I)
    if not m:
        return None
    args = {"name": routines.find(m["name"])}
    if m["time"]:
        args["time"] = re.sub(r"(\d)\.(\d)", r"\1:\2", m["time"])  # "6.30" as Whisper writes it
    return ToolCall("run_routine", args)


def _chat_message(msg: str) -> str:
    """ "to call me" -> "Call me"; the first letter capitalised."""
    msg = re.sub(r"^to ", "", msg.strip().strip('"\''), flags=re.I)
    return msg[0].upper() + msg[1:] if msg else msg


def _whatsapp_messages(text: str, command: str) -> ToolCall | None:
    """One-sentence messages, sending a file, and catching up on a chat (jarvis/tools/whatsapp.py)."""
    from jarvis.tools import finder
    if m := SEND_FILE_RE.match(command):
        what = m["what"] or m["what2"]
        word = re.search(rf"\b({_FILE_WORDS})s?\b", what, re.I)[1].lower()
        kind = finder.kind_of(word)
        about = re.sub(rf"\b(?:the|my|a|an|this|that)\b|\b{re.escape(word)}s?\b|\bfiles?\b", " ", what, flags=re.I)
        about = " ".join(about.split()) or word
        return ToolCall("send_file_chat", {"name": (m["to"] or m["to2"]).strip(" ,"), "about": about, "kind": kind})
    send = not re.match(r"(?:(?:hey )?jarvis,? )?(?:please |can you |could you )?(?:write|type|draft)\b", text, re.I)
    if (m := TELL_RE.match(text.rstrip(".!? "))) or (m := TELL_BARE_RE.match(text.rstrip(".!? "))):
        msg = _chat_message(m["msg"])
        if msg and msg.lower() not in NOT_A_MESSAGE:
            return ToolCall("message_chat", {"name": m["to"].strip(" ,"), "message": msg, "send": send})
    if m := LET_KNOW_RE.match(text.rstrip(".!? ")):
        msg = _chat_message(m["msg"])
        if msg and msg.lower() not in NOT_A_MESSAGE:
            return ToolCall("message_chat", {"name": (m["to"] or m["to2"]).strip(" ,"), "message": msg, "send": True})
    if (m := CATCH_UP_RE.match(command)) and (m["kind"] or re.match(r"(?:hey jarvis,? )?(?:what did i miss|what have i missed|catch me up|fill me in)", command, re.I)):
        name = m["to"].strip(" ,")
        if name.lower() not in ("today", "the news", "news", "the world", "world", "class", "it", "that", "this"):
            return ToolCall("catch_up_chat", {"name": name})
    return None


DEADLINE_RE = re.compile(r"^(?:please )?(?:add|save|set|put|remember|note)(?: down)? (?:this|that|the) (?:deadline|due date|"
                         r"submission date|last date)(?: (?:to my (?:calendar|reminders)|for me))?(?: please)?$|"
                         r"^(?:please )?remind me (?:of|about) (?:this|that|the) (?:deadline|due date|submission|assignment)"
                         r"(?: please)?$", re.I)
SHEET_RE = re.compile(r"\b(?:spreadsheet|sheet|excel|csv|this column|the (?:\w+ )?column|which row)\b", re.I)
# "this file" alone is often a document ("what's this file about?"): a sheet only when asking for figures.
SHEET_FILE_RE = re.compile(r"\b(?:this|the open) (?:file|table|data)\b", re.I)
SHEET_ASK_RE = re.compile(r"^(?:what(?:'s| is| was| were)|which|how (?:much|many)|tell me|give me|sum|total|average)\b", re.I)
_SHEET_FIGURES = re.compile(r"\b(?:total|sum|spen[dt]|average|mean|most|least|highest|lowest|biggest|smallest|how much|"
                            r"how many|per month|by month|each)\b", re.I)
# Looser shapes the model answers in words instead of using the tool (tested with the real model).
DEADLINE_LOOSE_RE = re.compile(r"\b(?:deadline|due date|submission date|last date)\b", re.I)
_DEADLINE_ACT = re.compile(r"\b(?:remind|reminders?|add|save|put|set|note)\b", re.I)
_DEADLINE_HERE = re.compile(r"\b(?:this|that|on (?:my |the )?screen|from (?:this|the) (?:email|mail|message|page|chat|post))\b", re.I)
ERROR_LOOSE_RE = re.compile(r"\b(?:build|code|script|program|tests?|compil\w*|server|command)\b.*\b(?:crash(?:ed|ing)?|"
                            r"fail(?:ed|ing|s)?|broke|broken|error(?:ed|ing)?)\b", re.I)
_ERROR_ASK = re.compile(r"\b(?:what happened|why|what went wrong|what broke|what's wrong|what is wrong)\b", re.I)
FILL_LOOSE_RE = re.compile(r"^(?:can you |could you |please )?(?:fill|complete)(?: in| out| up)? (?:this|the) (?:form|application|"
                           r"page|sign ?up|registration)\b.*\bmy\b", re.I)
ERROR_RE = re.compile(r"^(?:why did (?:that|this|it|my (?:code|script|program|build|test)s?) (?:fail|crash|break|error)(?: out)?|"
                      r"what(?:'s| is) (?:this|that|the) error|what does (?:this|that|the) error mean|"
                      r"explain (?:this|that|the)(?: last)? error(?: in (?:my|the) terminal)?|"
                      r"what went wrong(?: in (?:my|the) terminal)?|why (?:is|did) (?:my )?(?:code|script|build) "
                      r"(?:failing|fail|crashing|crash))(?: please)?$", re.I)
RECORD_RE = re.compile(r"^(?:please )?(?:start )?record(?:ing)? (?:this|the|my|a) (?:lecture|class|call|meeting|session|talk)"
                       r"(?: (?:on|about|for|called) (?P<title>.+?))?(?: please)?$|"
                       r"^(?:please )?start recording(?: (?:the|this) (?:lecture|class|call|meeting))?"
                       r"(?: (?:on|about|for|called) (?P<title2>.+?))?$", re.I)
STOP_RECORD_RE = re.compile(r"^(?:please )?(?:stop|end|finish) (?:the )?recording(?: please| now)?$", re.I)
NOTES_RE = re.compile(r"^(?:read|give me|what are|show me|read out) (?:me )?(?:my |the )?(?:lecture|class|call|meeting) "
                      r"notes(?: (?:from|for|on|about) (?:the |my )?(?P<about>.+?))?(?: please)?$|"
                      r"^what was (?:assigned|said|covered|discussed) in (?:the |my |today's )?(?P<about2>.+?)"
                      r"(?: (?:lecture|class|call|meeting))?$", re.I)
FILL_RE = re.compile(r"^(?:please )?(?:fill|put|enter|type)(?: in| out)? (?:my (?:details|info|information|profile)"
                     r"|this form(?: with my (?:details|info|information))?|the form(?: with my (?:details|info|information))?)"
                     r"(?: in(?:to)? (?:this|the) form| here)?(?: for me)?(?: please)?$|"
                     r"^(?:please )?autofill(?: this| the)?(?: form)?(?: for me)?$", re.I)


SHOWS_RE = re.compile(r"\b(?:book ?(?:my|mash|mai|me|ma) ?show|show ?times?|show ?timings?|"
                      r"(?:what|which|any)(?: all)?(?: (?:3d|2d|imax|4dx))? shows|(?:movie )?tickets? prices?|seat prices?|"
                      r"prices? of (?:the )?(?:tickets?|seats?|shows?)|how much (?:are|is) (?:the )?(?:tickets?|seats?)|"
                      r"shows? (?:of|for)|screenings? (?:of|for)|movie tickets? (?:of|for))\b", re.I)
_SHOW_MOVIE = re.compile(r"\b(?:for|of)\s+(?P<movie>.+?)(?=\s+(?:on|in|at|around|near|for|this|next|tomorrow|today|tonight|are|is|"
                         r"day after)\b|,|$)", re.I)
_SHOW_FORMAT = re.compile(r"\b(3d|2d|imax|4dx)\b", re.I)
_SHOW_PRICES = re.compile(r"\b(?:prices?|pricing|costs?|rates?|rupees|expensive|cheap(?:est)?)\b|\bhow much\b|\bwhich seats?\b"
                          r"|\bseats?\b", re.I)
_SHOW_TIME = re.compile(r"\b(?P<t>\d{1,2}(?:[:.]\d\d)?\s*(?:am|pm|a\.m\.|p\.m\.)?)\s*(?:o'?clock\s*)?(?:show|one|screening)\b"
                        r"|\bshow (?:at|of) (?P<t2>\d{1,2}(?:[:.]\d\d)?\s*(?:am|pm|a\.m\.|p\.m\.)?)", re.I)


def _showtimes(command: str) -> ToolCall | None:
    """Movie showtimes on BookMyShow (jarvis/tools/movies.py): Gemma otherwise refuses "book my show for X"."""
    from jarvis.tools import movies
    from jarvis.tools.deadlines import DATE_RE
    if re.search(r"\b(?:watch|netflix|prime|hotstar|jiocinema|series|seasons?|episodes?|tv|flights?|trains?|bus|"
                 r"buses|metro|cricket|ipl)\b", command, re.I):
        return None
    fmt = _SHOW_FORMAT.search(command)
    asks_prices = bool(_SHOW_PRICES.search(command))
    when = _SHOW_TIME.search(command)
    show_time = " ".join((when["t"] or when["t2"]).split()) if when else ""
    extra = {**({"prices": True} if asks_prices else {}), **({"show_time": show_time} if show_time else {})}
    if (cinema := movies.pick_from_tie(command)) and (last := movies.recent()):
        return ToolCall("movie_showtimes", {**last, "cinema": cinema, **extra})
    if not (m := SHOWS_RE.search(command)):
        # Right after a showtimes answer: "how much are the seats?", "what's left in the 7:15 show?", "and in IMAX?"
        last = movies.recent()
        about_shows = show_time or (re.search(r"\b(?:seats?|tickets?|shows?|prices?|pricing|rates?|cheapest|"
                                              r"expensive)\b", command, re.I) and not re.search(
            r"\b(?:prices?|cost|rates?) (?:of|for) (?!(?:the |a |each )?(?:seats?|tickets?|shows?|it|them|those|that)\b)",
            command, re.I))
        if last and ((extra and about_shows) or (fmt and re.search(r"\b(?:shows?|what about|and)\b", command, re.I))) \
                and not re.search(r"\b(?:times|plus|minus|divided|percent|weather|stock|flight|hotel)\b", command, re.I):
            return ToolCall("movie_showtimes", {**last, **({"format": fmt[1].upper()} if fmt else {}), **extra})
        return None
    rest = command[m.end():]
    found = _SHOW_MOVIE.search(" " + rest if re.match(r"\s*(?:for|of)\b", rest, re.I) else rest)
    movie = re.sub(r"\b(?:the movie|movie|film|tickets?|shows?|in 3d|in imax|in 4dx|3d|2d|imax|4dx)\b", " ",
                   found["movie"] if found else "", flags=re.I)
    movie = " ".join(movie.split()).strip(" ,.")
    if not movie or movie.lower() in ("me", "it", "that", "this", "them", "today", "tomorrow"):
        # "Just tell me what all shows are there for 3D" right after a showtimes answer: same movie and cinema.
        if (fmt or extra) and (last := movies.recent()):
            return ToolCall("movie_showtimes", {**last, **({"format": fmt[1].upper()} if fmt else {}), **extra})
        return None
    after = re.sub(r"\bin (?:3d|2d|imax|4dx)\b", " ", rest[found.end():], flags=re.I)
    day = DATE_RE.search(after)
    # "on 20th" as well as "on the 20th": the bare one was left in the cinema's name ("PBR Ambience 20th").
    day_text = day[0] if day else (t[1] if (t := re.search(r"\b(?:the )?([0-3]?\d(?:st|nd|rd|th))\b", after, re.I)) else "")
    cinema = ""
    if c := re.search(r"\b(?:in|at)\s+(?P<c>.+)$", after, re.I):
        cinema = c["c"]
        if day:
            cinema = cinema.replace(day[0], " ")
        cinema = re.sub(r"\b(?:on|around|for|this|next|in|3d|2d|imax|4dx)\b|\b(?:the )?[0-3]?\d(?:st|nd|rd|th)\b", " ", cinema,
                        flags=re.I)
        cinema = " ".join(cinema.split()).strip(" ,.")
    return ToolCall("movie_showtimes", {"movie": movie, "cinema": cinema, "day": day_text,
                                        "format": fmt[1].upper() if fmt else "", **extra})


# Timed reminders and alarms: Gemma put "7:10 PM" asked at 6:55 PM on the next day, so code works out the day.
_CLOCK = r"(?P<h>[01]?\d|2[0-3])(?:[:. ](?P<mi>[0-5]\d))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?"
_WHEN_DAY = (r"(?:today|tonight|tomorrow(?: morning| evening| night)?|day after tomorrow|(?:on |this |next )?(?:monday|tuesday|"
             r"wednesday|thursday|friday|saturday|sunday)|on (?:the )?[0-3]?\d(?:st|nd|rd|th)?(?: of)?(?: \w+)?)")
REMIND_AT_RES = [re.compile(r, re.I) for r in (
    rf"^(?:please )?(?:can you )?(?:put|set|add|make|create|keep)(?: up)?(?: a| me a| one)? reminder (?:(?:for |on )?(?P<d0>{_WHEN_DAY}) )?"
    rf"(?:of |at |for )?{_CLOCK}(?: (?P<d1>{_WHEN_DAY}))? (?:to|that|for|about|saying) (?P<what>.+)$",
    rf"^(?:please )?(?:can you )?remind me (?:(?P<d0>{_WHEN_DAY}) )?(?:at |by )?{_CLOCK}(?: (?P<d1>{_WHEN_DAY}))? "
    rf"(?:to|that|about|of) (?P<what>.+)$",
    rf"^(?:please )?(?:can you )?remind me (?:to|that|about|of) (?P<what>.+?) (?:(?P<d0>{_WHEN_DAY}) )?at {_CLOCK}"
    rf"(?: (?P<d1>{_WHEN_DAY}))?$")]
# "Cancel my 6:30 alarm": asked for the alarm's label twice (2026-12-20); an alarm is known by its time (jarvis/tools/timers.py).
_ALARM_TIME = r"(?P<t>\d{1,2}(?::\d{2})?(?:\s*[ap]\.?m\.?)?|\d{1,2} o'?clock)"
CANCEL_ALARM_RE = re.compile(r"^(?:please )?(?:can you |could you )?(?:cancel|turn off|switch off|delete|remove|stop|disable|kill)(?: my| the)? (?:"
                             + _ALARM_TIME + r" alarm|alarm (?:for|at) " + _ALARM_TIME.replace("<t>", "<t2>") + r")[.!]?$", re.I)
ALARM_AT_RE = re.compile(rf"^(?:please )?(?:can you )?(?:set|put|keep)(?: an| my| the| a)? alarm (?:for |at )?(?:(?P<d0>{_WHEN_DAY}) )?"
                         rf"(?:at )?{_CLOCK}(?: (?P<d1>{_WHEN_DAY}))?(?: (?:to|for|that) (?P<what>.+))?$"
                         rf"|^(?:please )?wake me(?: up)? (?:(?P<d2>{_WHEN_DAY}) )?at {_CLOCK.replace('?P<', '?P<w')}$", re.I)


def _clock_due(m, day_text: str, now, wake: bool = False) -> "datetime | None":
    from datetime import datetime, timedelta
    from jarvis.tools.deadlines import DATE_RE, _date
    h = int(m["h"] or m.groupdict().get("wh") or 0)
    mi = int(m["mi"] or m.groupdict().get("wmi") or 0)
    ap = (m["ap"] or m.groupdict().get("wap") or "").lower()[:1]
    if h > 12 and ap:
        return None
    day = None
    if day_text:
        if dm := DATE_RE.search(day_text):
            day = _date(dm, now.date())
        elif dm := re.search(r"([0-3]?\d)(?:st|nd|rd|th)?", day_text):
            d = int(dm[1])
            month = now.month if d >= now.day else now.month % 12 + 1
            year = now.year + (month < now.month)
            try:
                day = now.date().replace(year=year, month=month, day=d)
            except ValueError:
                return None
    evening = bool(re.search(r"tonight|evening|night", day_text or "", re.I))
    if ap:
        hours = [h % 12 + (12 if ap == "p" else 0)]
    elif h > 12 or h == 0:
        hours = [h]
    elif evening:
        hours = [h % 12 + 12]
    elif wake:
        hours = [h % 12]  # "wake me up at 7" is the morning
    elif day is not None:
        hours = [h % 12 + 12 if h <= 6 or h == 12 else h]  # "tomorrow at 9" is morning, "Friday at 3" afternoon
    elif 1 <= h <= 6:
        hours = [h + 12]  # "remind me at 5 to stretch": nobody means 5 in the morning without saying so
    else:
        hours = [h % 12, h % 12 + 12]  # "at 7:10" with no day: the next 7:10 to come
    start = day or now.date()
    for offset in (0, 1):
        for hour in hours:
            due = datetime.combine(start + timedelta(days=offset), datetime.min.time()).replace(hour=hour, minute=mi)
            if due > now or day is not None:
                return due
    return None


_CLOCK_WORDS = {w: str(n) for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
_CLOCK_WORD_RE = re.compile(r"\b(at|by) (" + "|".join(_CLOCK_WORDS) + r")\b(?! (?:minutes?|hours?|days?|people|of)\b)", re.I)


def _remind_at(command: str) -> ToolCall | None:
    from datetime import datetime
    now = datetime.now()
    # Whisper writes "at nine" as often as "at 9".
    command = _CLOCK_WORD_RE.sub(lambda m: f"{m[1]} {_CLOCK_WORDS[m[2].lower()]}", command)
    for regex in REMIND_AT_RES:
        if m := regex.match(command):
            due = _clock_due(m, m["d0"] or m["d1"] or "", now)
            what = m["what"].strip(" ,.")
            if due and what and due > now:
                return ToolCall("set_reminder", {"title": what[:1].upper() + what[1:], "due": f"{due:%Y-%m-%d %H:%M}"})
    if m := CANCEL_ALARM_RE.match(command):
        return ToolCall("cancel_timer", {"label": f"{m['t'] or m['t2']} alarm"})
    if m := ALARM_AT_RE.match(command):
        due = _clock_due(m, m["d0"] or m["d1"] or m["d2"] or "", now, wake=command.lower().startswith(("wake", "please wake")))
        if due:
            return ToolCall("set_alarm", {"time": f"{due:%H:%M}", "label": (m["what"] or "").strip(" ,.")})
    return None


SCREEN_EVENT_RE = re.compile(r"^(?:please |can you |could you )?(?:add|put|save|block|note)(?: down)? (?:this|that|it|this event|"
                             r"that event|this plan|the plan|this party|this meeting|this class)(?: event)? (?:in|to|on|into) "
                             r"(?:my |the )?(?:calendar|cal|schedule)(?: please)?$|^(?:please )?(?:add|save) (?:this|that) "
                             r"(?:event|plan)(?: please)?$|^(?:please )?(?:calendar|schedule) (?:this|that)(?: please)?$", re.I)
DUE_RE = re.compile(r"^(?:so |okay |ok )?(?:what(?:'s| is| all is| all's)? (?:due|coming up|on my plate|pending|lined up)"
                    r"(?: for me)?(?: this| next| for the)? ?(?:week|weekend|few days)?|what do i have (?:due|coming up|"
                    r"this week|lined up)(?: this week)?|what are my deadlines(?: this week)?|any deadlines(?: this week)?|"
                    r"what deadlines do i have(?: this week)?|what's (?:my|the) week (?:like|looking like))(?: please)?$", re.I)
PHONE_RE = re.compile(r"^(?:please |can you |could you )?(?:send|share|forward|put|move|drop|text) (?:me )?(?P<what>"
                      r"this (?:link|page|file|text|document|pdf|deck)|that (?:link|page|file|text|one)|the (?:link|page|"
                      r"file|text|selected text)|my (?:lecture |class )?notes|this|that|it) (?:to|on|onto) "
                      r"(?:my|the) (?:phone|mobile|iphone)(?: please)?$|^(?:please )?send (?:me|myself) (?:this|that|the)"
                      r" (?P<what2>link|page|file|text)(?: on whatsapp)?(?: please)?$", re.I)
SAVE_WS_RE = re.compile(r"^(?:please )?(?:save|remember|note) (?:my |the )?(?:workspace|work ?space|setup|session|what i have "
                        r"open|what's open|everything i have open)(?: for (?:tomorrow|later|next time))?(?: please)?$", re.I)
RESTORE_WS_RE = re.compile(r"^(?:let'?s |please |okay |ok )?(?:pick up|start|carry on|continue) (?:from )?where i (?:left off|"
                           r"stopped)(?: yesterday| last night)?(?: please)?$|^(?:please )?(?:restore|reopen|bring back|open"
                           r" up|open) (?:my |the )?(?:workspace|work ?space|setup|session|yesterday'?s (?:work|stuff|"
                           r"setup|session)|last night'?s (?:work|stuff|setup)|what i (?:had|was working on)(?: open)?(?:"
                           r" yesterday| last night)?)(?: please)?$", re.I)


# Looser shapes Gemma answered in words instead (tested with the real model).
SAVE_WS_LOOSE_RE = re.compile(r"\b(?:save|remember|note|keep track of)\b.*\b(?:apps?|tabs?|windows?|projects?)\b.*\b(?:open|"
                              r"running)\b|\b(?:save|remember)\b.*\bwhat i(?:'m| am)? (?:have open|working on)\b", re.I)
_TO_ME = re.compile(r"\b(?:to|on|onto) (?:my )?(?:phone|mobile|iphone)\b|\b(?:to|for) myself\b|\bwhatsapp (?:it|this|that|"
                    r"the \w+) to me\b", re.I)


def is_save_workspace(command: str) -> bool:
    """For memory.handle_command: "remember the tabs I have open" saves the workspace, not a fact."""
    return bool(SAVE_WS_RE.match(command) or SAVE_WS_LOOSE_RE.search(command))


def _planner(command: str) -> ToolCall | None:
    """Calendar from the screen, what's due, send to my phone, and the saved workspace."""
    from jarvis.tools.deadlines import DATE_RE
    if ADD_PLAN_RE.match(command):
        return ToolCall("add_day_plan", {})
    if SCREEN_EVENT_RE.match(command) or (
            re.search(r"\b(?:calendar|cal)\b", command, re.I)
            and re.search(r"\b(?:add|put|make|create|save|block|turn)\b", command, re.I)
            and re.search(r"\b(?:this|that|it|message|mentioned|screen|chat|said|sent)\b", command, re.I)
            and not DATE_RE.search(command) and not re.search(r"\b\d{1,2}(?::\d\d)? ?(?:am|pm)\b", command, re.I)):
        return ToolCall("add_screen_event", {})
    if DUE_RE.match(command):
        return ToolCall("whats_due", {"days": 3 if "few days" in command.lower() else 7})
    if m := PHONE_RE.match(command):
        what = (m["what"] or m["what2"] or "").lower()
        return ToolCall("send_to_phone", {"what": "" if what in ("this", "that", "it") else what})
    if _TO_ME.search(command) and re.search(r"\b(?:send|get|put|share|forward|whatsapp|text|move|drop)\b", command, re.I):
        named = re.search(r"\b(?:link|page|url|file|document|pdf|deck|text|(?:lecture |class )?notes)\b", command, re.I)
        return ToolCall("send_to_phone", {"what": named[0].lower() if named else ""})
    if is_save_workspace(command):
        return ToolCall("save_workspace", {})
    if RESTORE_WS_RE.match(command):
        return ToolCall("restore_workspace", {})
    return None


def _workday(command: str) -> ToolCall | None:
    """Deadlines, the open spreadsheet, terminal errors, lecture recording and form filling."""
    if DEADLINE_RE.match(command):
        return ToolCall("add_deadline", {})
    if ERROR_RE.match(command):
        return ToolCall("explain_error", {})
    if STOP_RECORD_RE.match(command):
        return ToolCall("stop_recording", {})
    if m := RECORD_RE.match(command):
        return ToolCall("start_recording", {"title": (m["title"] or m["title2"] or "").strip(" ,")})
    if m := NOTES_RE.match(command):
        about = (m["about"] or m["about2"] or "").strip(" ,")
        return ToolCall("read_lecture_notes", {"about": re.sub(r"^(?:last|latest|today's) ", "", about)})
    if FILL_RE.match(command) or FILL_LOOSE_RE.match(command):
        return ToolCall("fill_my_details", {})
    if ((SHEET_RE.search(command) and (SHEET_ASK_RE.match(command) or _SHEET_FIGURES.search(command))
         or SHEET_FILE_RE.search(command) and _SHEET_FIGURES.search(command))
            and not re.search(r"\b(?:pages?|words?|slides?|lines?|characters?)\b", command, re.I)):
        return ToolCall("ask_sheet", {})
    if (DEADLINE_LOOSE_RE.search(command) and _DEADLINE_ACT.search(command) and _DEADLINE_HERE.search(command)
            and not re.search(r"\bremind me to\b|\b\d{1,2}(?::\d\d)? ?(?:am|pm)\b", command, re.I)):
        return ToolCall("add_deadline", {})
    if ERROR_LOOSE_RE.search(command) and _ERROR_ASK.search(command):
        return ToolCall("explain_error", {})
    return None


def _whatsapp(text: str, command: str) -> ToolCall | None:
    from jarvis.tools import whatsapp
    # Not when more steps follow the name ("open my chat with Kabir, type hello, then clear it" opened a chat
    # called all of that, 2026-12-11): the model plans those.
    if (m := OPEN_CHAT_RE.match(command)) and not re.search(
            r"\b(?:and|to) (?:ask|tell|say|send|type|write|let|message|text|wish|remind|invite)\b|,|\bthen\b|"
            r"\band (?:type|clear|delete|send|call|read)\b", m["to"] or m["to2"], re.I):
        # (Not "open my chat with Kabir and ask him if he's free": the model writes that message.)
        return ToolCall("open_chat", {"name": (m["to"] or m["to2"]).strip(" ,")})
    if SEND_CHAT_RE.match(command) and whatsapp.draft_waiting():
        return ToolCall("send_chat_message", {})
    # Only while a chat Jarvis opened is in use: elsewhere "type hello" is for the app in front.
    # "Delete that message" right after sending one unsends it; with a draft waiting, it clears the draft.
    if DELETE_SENT_RE.match(command) and whatsapp.recent_sent() and not whatsapp._chat.get("draft"):
        return ToolCall("delete_sent_message", {})
    if re.match(r"^(?:(?:hey )?jarvis,? )?(?:please |can you |could you )?(?:run (?:a |the )?)?(?:check|test) "
                r"(?:on )?whatsapp(?: controls?)?(?: please)?$|^(?:(?:hey )?jarvis,? )?(?:run (?:a |the )?)?whatsapp "
                r"(?:check|test)(?: please)?$", command, re.I):
        return ToolCall("check_whatsapp", {})
    # The WhatsApp tools' examples made Gemma answer "Open WhatsApp." in words instead of opening it.
    if re.match(r"^(?:(?:hey )?jarvis,? )?(?:please |can you |could you )?(?:open|launch|start) whatsapp(?: app)?(?: please)?$", command, re.I):
        return ToolCall("open_app", {"name": "WhatsApp"})
    if CLEAR_CHAT_RE.match(command):
        from jarvis.tools.apps import _front_app, typed_here
        # WhatsApp's own box when it's in front; any other app's box otherwise.
        in_whatsapp = whatsapp.chat_open() and _front_app() == "WhatsApp"
        whole = bool(re.search(r"\b(?:text|message|draft|typing|words|whole thing|box)\b", command, re.I)) and not YOU_TYPED_RE.search(command)
        if whole and not WHOLE_BOX_RE.search(command) and not in_whatsapp and typed_here():
            whole = False  # "delete the text" just after Jarvis typed some: that, not the user's words around it
        return ToolCall("clear_chat_message", {}) if in_whatsapp else ToolCall("delete_typed_text", {"whole_box": True} if whole else {})
    # "Send a message to Kabir. Hello." (speech-to-text put a full stop between the name and the words)
    if (m := re.match(r"(?P<head>.+?)\. (?P<msg>.+)$", text.strip())) and (w := MESSAGE_WHO_RE.match(m["head"].strip())):
        msg = m["msg"].strip().rstrip(".")
        if msg and msg.lower() not in NOT_A_MESSAGE:
            return ToolCall("message_chat", {"name": w["to"].strip(" ,"), "message": msg[0].upper() + msg[1:], "send": True})
    # One word is a name ("message Kabir"); more may be name and message run together ("send a msg to Kabir
    # hello there"), which the model splits.
    if (m := MESSAGE_WHO_RE.match(command)) and (len(m["to"].split()) == 1 or re.search(r"on whatsapp$", command, re.I)):
        return ToolCall("open_chat", {"name": m["to"].strip(" ,")})
    if m := CALL_RE.match(command):
        how = "".join(m[k] or "" for k in ("kind", "kind2", "kind3", "kind4"))
        return ToolCall("call_chat", {"name": (m["to"] or m["to2"]).strip(" ,"), "video": "video" in how.lower()})
    if rule := _rule_call(command):
        return rule
    if command.strip().rstrip(".").lower() == "offer the habit routine":  # queued by jarvis/habits.py
        return ToolCall("save_learned_routine", {})
    if m := START_STUDY_RE.match(command):
        return ToolCall("start_study", {"minutes": _study_minutes(m)})
    if STOP_STUDY_RE.match(command):
        return ToolCall("stop_study", {})
    if m := CLOSE_DISTRACTION_RE.match(command):
        return ToolCall("close_distraction", {"what": m["what"]})
    from jarvis.tools import snippets
    if m := snippets.DELETE_RE.match(command):
        return ToolCall("delete_snippet", {"name": m["name"]})
    if m := ADD_EXAM_RE.match(command):
        return ToolCall("add_exam", {"subject": m["subject"], "day": m["day"], "time": m["time"] or ""})
    if LIST_EXAMS_RE.match(command):
        return ToolCall("list_exams", {})
    if REVISE_RE.match(command):
        return ToolCall("what_to_revise", {})
    if m := REMOVE_EXAM_RE.match(command):
        return ToolCall("remove_exam", {"subject": m["subject"]})
    if m := ALERT_ME_RE.match(command):
        return ToolCall("alert_me", {"message": (m["msg"] or "").strip()})
    if PHONE_CONTROL_RE.match(command):
        return ToolCall("phone_control_on", {})
    if PHONE_CONTROL_OFF_RE.match(command):
        return ToolCall("phone_control_off", {})
    if MEMORY_USE_RE.search(command) and not re.search(r"\b(?:cost|price|buy|cheap\w*|\d+ ?gb)\b", command, re.I):
        return ToolCall("memory_use", {})
    if m := PLAN_DAY_RE.match(command):
        return ToolCall("plan_day", {"when": m["when"], "tasks": m["tasks"] or ""})
    if m := READ_FOUND_RE.match(command):
        from jarvis.tools import finder
        if finder.recent():
            return ToolCall("read_found", {"number": {"second": 2, "third": 3}.get((m["n"] or "").lower(), 1)})
    if LOCK_RE.match(command):
        return ToolCall("lock_screen", {})
    if ALERT_SETUP_RE.match(command):
        return ToolCall("phone_alert_setup", {})
    if LIST_RULES_RE.match(command):
        return ToolCall("list_rules", {})
    if m := DELETE_RULE_RE.match(command):
        return ToolCall("delete_rule", {"which": m["which"]})
    if COLLEGE_FILE_RE.match(command):
        return ToolCall("file_college_work", {})
    if UNDO_COLLEGE_RE.match(command):
        return ToolCall("undo_college_filing", {})
    if HANG_UP_RE.match(command):
        return ToolCall("end_call", {})
    if m := NEW_TAB_RE.match(command):
        return ToolCall("browser_new_tab", {"browser": m["b"] or ""})
    if (m := re.match(r"is (?P<app>[\w .]+?) (?:running|open)\??$", command, re.I)) and _is_app(m["app"]):
        return ToolCall("list_running_apps", {})  # "Is Notes running?" read the notes out (2026-12-20)
    if (m := TYPE_IN_APP_RE.match(command)) and (_names_other_app(command) or _is_app(m["app"])):
        return ToolCall("type_in_app", {"app": re.sub(r"^(?:the|my) ", "", m["app"].strip(), flags=re.I), "text": m["msg"].strip().strip('"\'')})
    if (m := TYPE_CHAT_RE.match(text)) and not _names_other_app(text) and (
            whatsapp.chat_open() and re.search(r"\bmessage\b", command, re.I)
            or whatsapp.whatsapp_in_front() and whatsapp.chat_on_screen()):
        msg = m["msg"].strip().strip('"\'')
        # "Type hello in the message box": where to type isn't part of the message.
        # The planner also writes "Type hello in the chat with Kabir" (2026-12-11).
        msg = re.sub(r"\s+(?:in|into|on)(?: the| my)? (?:message box|input box|text box|box|chat|message field|"
                     r"field|whatsapp)(?: (?:with|to|for) [\w .'-]+)?\W*$|\s+(?:in|into) [\w .-]+'s chat\W*$",
                     "", msg, flags=re.I).strip().strip('"\'')
        if msg and msg.lower().rstrip(".") not in NOT_A_MESSAGE:
            return ToolCall("type_chat_message", {"message": msg[0].upper() + msg[1:]})
    return None


def _research(command: str) -> ToolCall | None:
    """Web research: follow-ups to the last search, "open number 2", and plain "find me the cheapest X"."""
    from jarvis.tools import flights, research
    if (m := OPEN_RESULT_RE.match(command)) and research.recent_page():
        n = m["n"].lower()
        number = int(n) if n.isdigit() else ORDINALS.get(n, 0)
        if n != "last one" and (not number or things.newest_source() in ("", "research")):
            return ToolCall("open_result", {"number": number} if number else {})
    flights_newer = flights.recent_search() and flights._last.get("at", 0) > research._last["at"]
    if research.recent() and not flights_newer and research.is_followup(command):
        if wanted := research.criteria(command, research._last["kind"] == "hotels"):
            return ToolCall("rank_results", wanted)
    if (m := RESEARCH_RE.match(command)) and RESEARCH_SIGNAL_RE.search(command) and not NOT_RESEARCH_RE.search(command):
        kind = research_kind(command)
        query = research_query(m["rest"] or m["plain"])
        # Only clear product and hotel searches; questions go to the model, which can still call research_web.
        if kind != "web" and len(query) >= 3 and not research.is_followup(query):
            return ToolCall("research_web", {"query": query, "kind": kind, **research.criteria(command)})
    return None


# "Check the price for Tata Motors" went to a Google Shopping comparison. A listed company's name (or a stock already
# watched) asked about by price is its share price.
COMPANY_RE = re.compile(r"\b(?:motors|industries|bank|finance|financial|ltd|limited|steel|power|pharma|pharmaceuticals|"
                        r"developers|enterprises|corp|corporation|inc|holdings|infra|infrastructure|technologies|ports|"
                        r"energy|petroleum|cement|chemicals|realty|insurance|airlines|paints|consultancy services)\.?$", re.I)
PRICE_OF_RE = re.compile(_PREFIX + r"(?:just )?(?:check|tell me|what(?:'s| is)|how much is|give me) (?:the )?"
                         r"(?:current |today's |latest |live )?(?:share |stock )?price (?:of|for|on) (?P<name>.+?)"
                         r"(?:'s)?(?: (?:shares?|stock))?(?: today| now| right now)?$", re.I)


def _stocks(command: str) -> ToolCall | None:
    """Stock watch: start (with the user's baseline), change the baseline, check, stop."""
    from jarvis.tools import stocks
    # "Search for today's price of Lodha and keep that price as the baseline": a watch from today's price.
    if re.search(r"\b(?:as|for) (?:the |my )?(?:baseline|base price)\b", command, re.I) and (
            n := re.search(r"\bprice (?:of|for) (?P<name>[\w .&'-]+?)(?:'s)?(?: (?:shares?|stock))? and\b", command, re.I)):
        return ToolCall("watch_stock", {"name": n["name"].strip()})
    if (m := PRICE_OF_RE.match(command)) and (COMPANY_RE.search(m["name"].strip()) or stocks.find_watch(m["name"].strip())):
        return ToolCall("check_stocks", {"name": m["name"].strip()})
    if m := SET_BASELINE_RE.match(command):
        return ToolCall("set_stock_baseline", {"name": m["a"] or m["b"],
                                               "baseline": float((m["n"] or m["m"]).replace(",", ""))})
    if (m := STOCK_WATCH_RE.match(command)) and STOCK_HINT_RE.search(command):
        name = _stock_name(m["rest"])
        if name and not re.search(r"\b(?:stocks?|shares?|market|portfolio)\b", name, re.I):
            args = {"name": name}
            if b := BASELINE_RE.search(command):
                args["baseline"] = float(b["n"].replace(",", ""))
            if market := re.search(r"\b(?:on (?:the )?)?(nse|bse|nasdaq|nyse|us market|us)\b", command, re.I):
                args["market"] = market[1].upper()
            return ToolCall("watch_stock", args)
    if m := STOCKS_CHECK_RE.match(command):
        if not m["one"]:
            return ToolCall("check_stocks", {})
        if stocks.find_watch(m["one"]):
            return ToolCall("check_stocks", {"name": m["one"]})
    if WATCHED_STOCK_RE.search(command) and not _STOP_RE.match(command) and stocks._load():
        return ToolCall("check_stocks", {})
    if (m := UNWATCH_RE.match(command)) and stocks.find_watch(m["q"]) and (
            re.search(r"\b(stocks?|shares?)\b", command, re.I) or not _watching_product(m["q"])):
        return ToolCall("stop_watching_stock", {"name": m["q"]})
    return None


def _watching_product(name: str) -> bool:
    from jarvis.tools import prices
    return bool(prices._load() and prices._find(prices._load(), name))


# "Open Calculator and put Chrome on the left": each part a plain command. Gemma did only one of them
# ("Open Calculator and put Chrome on the left" moved Chrome and never opened Calculator).
STEP_SPLIT_RE = re.compile(r"\s*(?:,\s*)?\b(?:and then|and also|then|and|after that|also)\b\s*|\s*[,;]\s+", re.I)


VERB_RE = re.compile(r"^(?:(?:please|now|just|can you|could you)\s+)*(open|launch|start|quit|close)\b", re.I)


# "What's on my calendar", "what do I have tomorrow", "am I free on Friday": Gemma sometimes asked "which day?".
CALENDAR_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:(?:can you |please )?(?:tell me |check )?(?:what(?:'s| is) on|what do i have on) "
                         r"my (?:calendar|schedule|agenda)|what do i have|am i free|do i have anything)"
                         r"(?: (?:on |for )?(?P<day>today|tomorrow|(?:this |next )?(?:monday|tuesday|wednesday|thursday|"
                         r"friday|saturday|sunday)|(?:the )?\d{1,2}(?:st|nd|rd|th)?(?: (?:of )?[a-z]+)?|[a-z]+ \d{1,2}(?:st|nd|rd|th)?))?"
                         r"\W*$", re.I)


# "Keep pressing the space bar every second for 5 minutes", "click every 2 seconds", "press down 20 times".
NUMBER_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
                "eight": 8, "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
                "sixty": 60, "hundred": 100, "a couple": 2, "a couple of": 2, "half a": 0.5, "half an": 0.5}
_NUM = r"(?:\d+(?:\.\d+)?|half an?|a couple(?: of)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|forty|fifty|sixty|hundred)"
_UNIT_SECONDS = {"ms": 0.001, "millisecond": 0.001, "sec": 1, "second": 1, "min": 60, "minute": 60, "hour": 3600}
REPEAT_HEAD_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:(?:please|can you|could you|just|now)\s+)*(?P<keep>(?:keep|start|continue)\s+(?:on\s+)?)?"
                            r"(?P<verb>press(?:ing)?|hit(?:ting)?|tap(?:ping)?|click(?:ing)?)\b\s*(?P<rest>.*)$", re.I)
EVERY_RE = re.compile(rf"\b(?:once\s+)?every\s+(?:(?P<n>{_NUM})\s+)?(?P<u>ms|milliseconds?|secs?|seconds?|mins?|minutes?)\b", re.I)
TIMES_RE = re.compile(rf"\b(?P<n>{_NUM})\s+times\b", re.I)
FOR_RE = re.compile(rf"\bfor\s+(?:(?:the\s+next|about|around|like|another)\s+)*(?P<n>{_NUM})\s+(?P<u>secs?|seconds?|mins?|minutes?|hours?)\b", re.I)
STOP_REPEAT_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:(?:ok|okay|now|please),?\s+)*(?:stop|quit|end|cancel)\s+"
                            r"(?:the\s+)?(?:pressing|clicking|tapping|hitting|holding|repeating|key ?presses|clicks)\b.*$", re.I)


def _amount(text: str | None) -> float:
    if not text:
        return 1.0
    text = text.lower().strip()
    return float(NUMBER_WORDS.get(text, text))


def _seconds(n: str | None, unit: str) -> float:
    unit = unit.lower().rstrip("s") or "s"
    return _amount(n) * next(v for k, v in _UNIT_SECONDS.items() if unit.startswith(k))


# Only while something is being pressed or held: "stop", "let go", "release W", "stop walking".
STOP_RUNNING_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:(?:ok|okay|now|please),?\s+)*(?:stop(?: it| that| now| walking| running| moving"
                             r"| sprinting| typing)?|let go(?: of .{1,30})?|release(?: .{1,30})?|that's enough|enough)(?: please)?$", re.I)
def _repeat(command: str) -> ToolCall | None:
    from jarvis import motion
    from jarvis.tools import repeat
    said = command.strip().rstrip(".!?")
    if motion.active() and motion.is_stop(said):
        return ToolCall("scroll", {"change": "stop"})
    if STOP_REPEAT_RE.match(said) or (repeat.running() and STOP_RUNNING_RE.match(said)):
        return ToolCall("stop_repeating", {})
    if held := key_phrases.parse(said):
        return held
    # "No, I'm at the input box. Just keep pressing www every second": the command can follow other words.
    m = None
    for part in reversed(re.split(r"(?<=[.!?])\s+|,\s+(?=(?:just|now|please|so|then)\b)", said)):
        if m := REPEAT_HEAD_RE.match(part.strip()):
            said = part.strip()
            break
    if not m:
        return None
    every, times, lasting = EVERY_RE.search(said), TIMES_RE.search(said), FOR_RE.search(said)
    if not (m["keep"] or every or times):
        return None  # "press enter" is one press: press_keys
    rest = m["rest"]
    for clause in (every, times, lasting):
        if clause:
            rest = rest.replace(clause.group(0), " ")
    rest = re.sub(r"\b(?:on|it|again|repeatedly|continuously|nonstop|over and over)\b", " ", rest, flags=re.I)
    rest = " ".join(rest.replace(",", " ").split())
    args = {"every_seconds": _seconds(every["n"], every["u"]) if every else 1.0}
    if times:
        args["times"] = int(_amount(times["n"]))
    if lasting:
        args["for_seconds"] = _seconds(lasting["n"], lasting["u"])
    clicking = m["verb"].lower().startswith("click")
    if clicking and rest and repeat.key_name(rest) in repeat.KNOWN_KEYS:
        clicking = False  # "keep clicking spacebar": the space bar key, not a button called spacebar
    if not clicking:
        if not rest:
            return None
        args["key"] = repeat.key_name(rest)
        if len(rest.split()) > 4:
            return None  # a whole sentence isn't a key: typed into a game it would press all of its letters
    elif rest and not re.fullmatch(r"(?:the\s+)?(?:mouse|here|there|left button|button)", rest, re.I):
        # "Keep clicking the Next button every 2 seconds": a labelled control, clicked by its words.
        args["label"] = re.sub(r"^(?:on\s+)?(?:the\s+)?|\s+(?:button|link|tab)$", "", rest, flags=re.I).strip()
    return ToolCall("repeat_input", args)


def _listed_app(verb: str, part: str) -> ToolCall | None:
    """The part as the next app in a list under this verb, when an app really is called that. Each word has to stand in the app's name:
    "message Sue" is near "Messages" and is no app. Looked up without learning a nickname from it."""
    from jarvis.tools.apps import _find_app
    name = re.sub(r"^(?:the|my) | app$", "", part.strip(), flags=re.I)
    try:
        app = _find_app(name)
    except (LookupError, ValueError):
        return None
    said, own = re.findall(r"[a-z0-9]+", name.lower()), re.sub(r"[^a-z0-9]", "", app.lower())
    if len(said) > 1 and not all(w in own or len(w) > 4 and w[:4] in own for w in said):
        return None
    return ToolCall("quit_app" if verb.lower() in ("quit", "close") else "open_app", {"name": app})


def match_steps(command: str) -> list[ToolCall] | None:
    """Two or more plain commands in one request, each a shortcut, in the order said; else None.
    A part with no verb takes the one before it: "close Chrome, Safari and Notes, and open Spotify"."""
    if RUN_AND_FIX_RE.match(command.strip().rstrip(".!?")):
        return None  # "run it and fix it" is one step (run_and_fix), not "run it" then "fix it"
    if key_phrases.parse(command):
        return None  # "hold W for 5 seconds then press E" is one timed sequence
    for cut in STEP_SPLIT_RE.finditer(command):  # "open Roblox, then hold W for 5 seconds and press E"
        if keys := key_phrases.parse(command[cut.end():]):
            before = match_steps(command[:cut.start()]) or match(command[:cut.start()])
            return (before if isinstance(before, list) else [before]) + [keys] if before else None
    parts = [p.strip() for p in STEP_SPLIT_RE.split(command.strip().rstrip(".!?")) if p and p.strip()]
    if len(parts) < 2:
        return None
    calls, verb = [], None
    for part in parts:
        # "Close Activity Monitor, Text Editor and Chrome": the verb in charge comes first. By itself "Text Editor" opened a chat called Editor (2026-12-20).
        call = _listed_app(verb, part) if verb and not VERB_RE.match(part) else None
        call = call or match(part)
        if call is None and verb and not VERB_RE.match(part):
            call = match(f"{verb} {part}")
            if call and call.name in ("open_app", "quit_app"):
                call = None  # near an app's name but not it ("close Calendar and FaceTime Mom"): the model decides
        if call is None:
            return None
        if m := VERB_RE.match(part):
            verb = m[1]
        calls.append(call)
    return calls
