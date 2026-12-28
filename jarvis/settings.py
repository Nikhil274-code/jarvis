"""Settings you change by voice: "stop calling me sir", "turn off the morning briefing", "whenever I ask how far,
just tell me the kilometres". Kept in data/settings.json and read each time the behaviour happens, so a
change works at once, without a restart.

These are handled in code before anything else (the memory and the model included): a sentence the model
only reads can't change what Jarvis's own shortcuts do. Each change is said back, so a wrong match is heard
and can be undone at once. "What are my settings?" reads them all.
"""

import json
import re
import threading

from jarvis.config import ROOT

SETTINGS_FILE = ROOT / "data" / "settings.json"
_lock = threading.Lock()

# name: (default, {value: what it means, said back after a change})
SETTINGS = {
    "distance": ("say", {"say": "for how far, I'll say the distance and drive time and won't open Maps",
                         "maps": "for how far, I'll open Google Maps"}),
    "meet_mute": (True, {True: "when I join a Google Meet, I'll turn your microphone and camera off first",
                         False: "when I join a Google Meet, I'll leave your microphone and camera as they are"}),
    "sir": (True, {True: "I'll call you sir now and then", False: "I won't call you sir"}),
    "one_moment": (True, {True: "I'll sometimes say one moment before a slow lookup",
                          False: "I won't say one moment before lookups"}),
    "briefing": (None, {True: "you'll get the morning briefing after your first question of the day",
                        False: "no morning briefing"}),
    "heads_up": (True, {True: "I'll tell you 10 minutes before each meeting",
                        False: "no meeting heads-up"}),
    "notices": (True, {True: "I'll speak up about low battery and meeting clashes, at a pause",
                       False: "no notices: I'll only speak when spoken to"}),
    "downloads_reminder": (True, {True: "I'll mention a cluttered Downloads folder once a week",
                                  False: "no Downloads reminders"}),
}

_LEAD = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:okay,? |ok,? |so,? |and |also,? )?(?:please |can you |could you |would you )?"
                   r"(?:remember(?: (?:this|one thing|a thing|something))?(?: for me)?[,:]? (?:that )?)?"
                   r"(?:from now on,? |by default,? |in future,? )?", re.I)
_NO = r"(?:don'?t|do not|never|stop|quit|no more|no need to|not|without)"
# "Stop" and "skip" alone are left out: said during a briefing they mean "stop talking", not "never again".
_OFF = (r"(?:turn off|switch off|disable|no more|(?:don'?t|do not|never)(?: (?:give|do|read|tell|warn|remind|want))?(?: me)?"
        r"|stop (?:giving|doing|reading|telling|sending)(?: me)?)")
_ON = r"(?:turn on|switch on|enable|start|resume|bring back|give me|i want)"
# (setting, value, pattern). Order matters: the "don't" forms come before the plain ones they contain.
RULES = [
    ("sir", False, rf"\b{_NO} (?:call|calling|say|saying) (?:me )?sir\b|\bturn off (?:the )?sir\b"),
    ("sir", True, r"\b(?:call me sir|start calling me sir|say sir)\b|\bturn on (?:the )?sir\b"),
    ("one_moment", False, rf"\b{_NO} (?:say|saying) (?:one|just a) (?:moment|second)\b|\bturn off (?:the )?one moment\b"),
    ("one_moment", True, r"\b(?:start saying|say|turn on) (?:the )?(?:one|just a) (?:moment|second)\b"),
    ("briefing", False, rf"\b{_OFF} (?:the |my |a )?(?:morning |daily )?briefings?\b"),
    ("briefing", True, rf"\b{_ON} (?:the |my |a )?(?:morning |daily )?briefings?\b"),
    ("heads_up", False, rf"\b{_OFF} (?:the |my )?(?:meeting )?(?:heads[ -]?ups?|meeting (?:alerts?|warnings?|reminders?|announcements?))\b"
                        rf"|\b{_NO} (?:tell|warn|remind) me (?:about|before) (?:my )?meetings\b"),
    ("heads_up", True, rf"\b{_ON} (?:the |my )?(?:meeting )?(?:heads[ -]?ups?|meeting (?:alerts?|warnings?|reminders?|announcements?))\b"
                       r"|\b(?:tell|warn|remind) me before (?:my )?meetings\b"),
    ("notices", False, rf"\b{_OFF} (?:the |my |your )?(?:notices|alerts|announcements|proactive (?:stuff|mode))\b"
                       r"|\bonly speak when (?:i )?speak to you\b"),
    ("notices", True, rf"\b{_ON} (?:the |my |your )?(?:notices|alerts|announcements|proactive (?:stuff|mode))\b"),
    ("downloads_reminder", False, rf"\b{_OFF} (?:the |my )?downloads? (?:folder )?(?:reminders?|nag|nagging|messages?|alerts?)\b"
                                  rf"|\b{_NO} (?:remind|tell|nag) me about (?:my |the )?downloads\b"),
    ("downloads_reminder", True, rf"\b{_ON} (?:the |my )?downloads? (?:folder )?(?:reminders?|messages?|alerts?)\b"),
    ("meet_mute", False, rf"\b(?:{_NO}|keep) (?:turn(?:ing)? off |mut(?:e|ing) |switch(?:ing)? off )?(?:my )?(?:mic|microphone|camera|video)"
                         r"(?: and (?:my )?(?:mic|microphone|camera|video))? (?:on )?(?:when|while|as) (?:you |i )?join"),
    ("meet_mute", True, r"\b(?:mute|turn off|switch off) (?:my )?(?:mic|microphone|camera|video)(?: and (?:my )?(?:mic|microphone|camera|video))?"
                        r" (?:when|while|as|before) (?:you |i )?join"),
]
LIST_RE = re.compile(r"^(?:what are|tell me|read|list|show me)(?: me)? (?:all )?(?:my |your |the )?settings$", re.I)
RESET_RE = re.compile(r"^(?:reset|undo) (?:all )?(?:my |your |the )?settings(?: to (?:the )?defaults?)?$", re.I)


def _load() -> dict:
    try:
        data = json.loads(SETTINGS_FILE.read_text())
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError as e:  # a broken file mustn't stop Jarvis or its watchers: defaults until it's fixed
        print(f"[settings] {SETTINGS_FILE.name} is unreadable, using defaults: {e}")
        return {}


def get(name: str, default=None):
    """The setting's value: what was set by voice, else default (e.g. from config.yaml), else the built-in one."""
    saved = _load()
    if name in saved:
        return saved[name]
    if default is None and name == "briefing":  # its starting value lives in config.yaml
        from jarvis.config import load_config
        default = bool((load_config().get("conversation") or {}).get("daily_briefing", True))
    return default if default is not None else SETTINGS[name][0]


def on(name: str, default=None) -> bool:
    return bool(get(name, default))


def set_value(name: str, value) -> str:
    if name not in SETTINGS or value not in SETTINGS[name][1]:
        raise ValueError(f"Unknown setting {name}={value!r}")
    with _lock:
        saved = {k: v for k, v in _load().items() if k in SETTINGS}
        saved[name] = value
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SETTINGS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved, indent=1))
        tmp.replace(SETTINGS_FILE)
    print(f"[settings] {name} = {value}")
    return f"Okay: {SETTINGS[name][1][value]}."


def _distance(text: str):
    """ "Whenever I ask how far, just tell me the kilometres; don't open Maps" -> "say". None if unclear."""
    if not re.search(r"\bhow far\b|\bdistance\b|\bhow long (?:it|does it) take", text):
        return None
    # Only a standing wish: "how far is Cyber Hub, open it in Maps" is a request, not a setting.
    if not re.search(r"\b(?:whenever|every time|each time|always|by default|from now on|in future|next time"
                     r"|(?:if|when) i ask|don'?t want|i want you to|remember)\b", text):
        return None
    say = re.search(rf"\b{_NO}(?: want(?: you)? to| you)? (?:\w+ )?open (?:google )?maps?\b|\bjust (?:tell|say)\b"
                    r"|\btell me the (?:kilomet|km|distance)|\b(?:kilometres|kilometers|km) and (?:the )?time\b", text)
    maps = re.search(r"\b(?:always |just )?open (?:google )?maps?\b", text)
    if say:
        return "say"
    if maps:
        return "maps"
    return None


def describe() -> str:
    lines = []
    for name, (default, meanings) in SETTINGS.items():
        value = get(name, default if default is not None else True)
        lines.append(meanings[value])
    return "Here's how I'm set: " + "; ".join(lines) + "."


def handle_command(user_text: str) -> str | None:
    """Changes a setting the user asked for, and says so; None if the sentence isn't about a setting."""
    text = _LEAD.sub("", user_text.strip().lower()).strip(" .!?")
    if LIST_RE.match(text):
        return describe()
    if RESET_RE.match(text):
        with _lock:
            SETTINGS_FILE.unlink(missing_ok=True)
        return "Okay: all settings are back to how they started."
    if (value := _distance(user_text.strip().lower())) is not None:
        return set_value("distance", value)
    for name, value, pattern in RULES:
        if re.search(pattern, text):
            return set_value(name, value)
    return None
