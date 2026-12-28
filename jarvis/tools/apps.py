import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

from jarvis import landing
from jarvis.config import ROOT
from jarvis.tools.registry import ToolResult, osascript, run_cmd, tool

# Named keys for press_keys -> macOS virtual key codes.
KEY_CODES = {
    "return": 36, "enter": 36, "tab": 48, "space": 49, "delete": 51, "backspace": 51, "escape": 53,
    "esc": 53, "left": 123, "right": 124, "down": 125, "up": 126, "home": 115, "end": 119,
    "pageup": 116, "pagedown": 121, "forwarddelete": 117,
}
MODIFIERS = {"cmd": "command down", "command": "command down", "shift": "shift down",
             "option": "option down", "alt": "option down", "ctrl": "control down", "control": "control down"}


@tool("get_frontmost_app", "Name of the app in front.", direct=True)
def get_frontmost_app() -> str:
    name = osascript('tell application "System Events" to get name of first application process '
                     'whose frontmost is true')
    return f"{name} is the app in front."


# Processes named unlike their app: "Is VS Code open?" got "not running" while "Code" was in the list.
PROCESS_APP_NAMES = {"Code": "Visual Studio Code"}


_events_lock = __import__("threading").Lock()


def _running_apps() -> str:
    """list_running_apps, one caller at a time and retried once: three quits at once ("close Spotify, Calculator
    and VS Code") made System Events fail with -10000 (2026-12-11). Not AppKit's list, which is stale in
    Jarvis's worker threads (all three were "not open" when it was tried)."""
    with _events_lock:
        try:
            return list_running_apps()
        except Exception:
            __import__("time").sleep(0.5)
            return list_running_apps()


@tool("list_running_apps", "List open apps.")
def list_running_apps(_say: bool = False) -> "str | ToolResult":
    names = osascript('tell application "System Events" to get name of every process whose background only is false')
    names = [PROCESS_APP_NAMES.get(n, n) for n in names.split(", ")]
    text = ", ".join(names)
    if not _say:
        return text
    return ToolResult(text, spoken=(", ".join(names[:-1]) + " and " + names[-1] if len(names) > 1 else text) + (" are open." if len(names) > 1 else " is open."))


APP_FOLDERS = ["/Applications", "/Applications/Utilities", "/System/Applications",
               "/System/Applications/Utilities", "~/Applications"]


# What people call an app when that isn't a word of its name.
SPOKEN_NAMES = {"vscode": "visualstudiocode", "vs": "visualstudiocode", "code": "visualstudiocode",
                "settings": "systemsettings", "appstore": "appstore",
                # How Whisper hears them: "Open Claude" came out "Open Cloud" twice in a row (2026-12-17).
                "cloud": "claude", "satgpt": "chatgpt"}


# Names Whisper keeps mishearing, learned when the user says the name again right after a miss ("SatGPT" was
# heard for "ChatGPT" three times on 2026-12-17; at 0.77 it is just under the near-spelling cutoff).
ALIASES_PATH = ROOT / "data" / "app_aliases.json"
ALIAS_WINDOW = 60  # seconds from the miss to the retry that names the app
ALIAS_SIMILARITY = 0.6  # a retry this unlike the miss is a different request, not a correction
_last_miss: tuple[str, float] | None = None


def _aliases() -> dict:
    if not ALIASES_PATH.exists():
        return {}
    return json.loads(ALIASES_PATH.read_text())


def _learn_alias(wanted: str, app: str):
    """After a miss, the app the retry found becomes what the missed name means from now on."""
    global _last_miss
    import difflib
    miss, _last_miss = _last_miss, None
    if miss is None or miss[0] == wanted or time.monotonic() - miss[1] > ALIAS_WINDOW:
        return
    if difflib.SequenceMatcher(None, miss[0], wanted).ratio() < ALIAS_SIMILARITY:
        return
    aliases = _aliases()
    aliases[miss[0]] = app
    ALIASES_PATH.write_text(json.dumps(aliases, indent=1))
    print(f"[apps] learned: {miss[0]!r} means {app}")


def installed_app(name: str) -> str:
    """The installed app a spoken name means: exact, one word of its name ("Chrome" for Google
    Chrome) or a near spelling ("Spotfy"). Never a loose guess: "Splatter" (misheard "Spotify")
    scored closer to Weather than to Spotify, so an unclear name raises LookupError instead."""
    global _last_miss
    wanted = re.sub(r"[^a-z0-9]", "", name.lower().removesuffix(".app"))
    try:
        app = _find_app(name)
    except LookupError:
        if wanted:
            _last_miss = (wanted, time.monotonic())
        raise
    _learn_alias(wanted, app)
    return app


def _find_app(name: str) -> str:
    import difflib
    import glob
    import os
    apps = sorted({os.path.basename(p)[:-4] for folder in APP_FOLDERS
                   for p in glob.glob(os.path.expanduser(folder) + "/*.app")})
    squash = lambda text: re.sub(r"[^a-z0-9]", "", text.lower().removesuffix(".app"))
    wanted = squash(name)
    if not wanted:
        raise ValueError("No app name given")
    learned = _aliases().get(wanted)
    if learned in apps:
        return learned
    wanted = SPOKEN_NAMES.get(wanted, wanted)
    exact = [a for a in apps if squash(a) == wanted]
    if exact:
        return exact[0]
    by_word = [a for a in apps if wanted in [squash(w) for w in a.split()]]
    if len(by_word) == 1:
        return by_word[0]
    if by_word:  # "Microsoft": Word, Excel, Teams...
        raise LookupError(f"Which one: {', '.join(by_word[:4])}?")
    close = difflib.get_close_matches(wanted, {squash(a): a for a in apps}, n=2, cutoff=0.8)
    if len(close) == 1 or (close and difflib.SequenceMatcher(None, wanted, close[0]).ratio() >= 0.9):
        return {squash(a): a for a in apps}[close[0]]
    if wanted.startswith("open") and len(wanted) > 6:  # "Open" heard as part of the name: "OpenChart GPT"
        try:
            return _find_app(wanted[4:])
        except LookupError:
            pass
    raise LookupError(f"I couldn't find an app called {name}. Could you say it again?")


def named(text: str) -> list[str]:
    """Installed apps the text names, written as names are ("open Notes", not "my notes"): the whole name or the last word of a longer
    one ("Chrome"). A first word is always a capital, so it doesn't count."""
    import glob
    import os
    names = {os.path.basename(p)[:-4].replace("\u200e", "") for folder in APP_FOLDERS for p in glob.glob(os.path.expanduser(folder) + "/*.app")}
    rest = re.sub(r"^\W*\w+", "", text)
    return [n for n in sorted(names) if any(len(w) > 3 and w[:1].isupper() and re.search(rf"\b{re.escape(w)}\b", rest) for w in {n, n.split()[-1]})]


def fuller_name(said: str, name: str) -> str | None:
    """The app when the name was cut short: "OpenChart" of "OpenChart GPT". Only with words that were said right after it."""
    m = re.search(re.escape(name) + r"((?: [\w.&'+-]+){1,2})", said, re.I)
    after = m[1].split() if m else []
    for n in range(1, len(after) + 1):
        try:
            return _find_app(" ".join([name, *after[:n]]))
        except LookupError:
            continue
    return None


@tool("open_app", "Open an app by name.",
      {"name": {"type": "string"}}, ["name"],
      action=True, confirm=lambda a: f"Open {installed_app(a['name'])}?", direct=True)
def open_app(name: str) -> str:
    app = installed_app(name)
    run_cmd(["open", "-a", app])
    from jarvis import app_menus
    app_menus.learn_later(app)  # its menus, for requests about it later (jarvis/app_menus.py)
    return f"Opened {app}."


@tool("quit_app", "Quit an app by name. For several apps, call it once per app.",
      {"name": {"type": "string"}}, ["name"],
      action=True, confirm=lambda a: f"Quit {a['name']}?", direct=True)
def quit_app(name: str) -> str:
    # The installed app's real name: "tell application "Chrome"" pops up a "Where is Chrome?" dialog.
    app = installed_app(name)
    running = _running_apps().split(", ")
    if app not in running:
        return f"{app} wasn't open."  # telling a closed app to quit would launch it first
    osascript("on run argv\ntell application (item 1 of argv) to quit\nend run", app)
    return f"Closed {app}."


@tool("open_url", "Open a website by its address, also a bare one: 'go to bbc.com'.",
      {"url": {"type": "string"}}, ["url"],
      action=True, confirm=lambda a: f"Open {urlparse(a['url']).netloc or a['url']} in the browser?", direct=True)
def open_url(url: str) -> str:
    if re.fullmatch(r"[\w-]+(?:\.[\w-]+)+(?:[/?#]\S*)?", url):
        url = "https://" + url
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Only http and https URLs can be opened")
    run_cmd(["open", url])
    return f"Opened {url}."


def _front_app_name() -> str:
    name = osascript('tell application "System Events" to get name of first application process '
                     'whose frontmost is true')
    return {"Code": "VS Code"}.get(name, name)  # VS Code's process is called "Code"


def _confirm_type(a: dict) -> str:
    text = a["text"].strip()
    # Reading out code line by line made a question nobody could follow, cut off mid-word.
    if "\n" in text or len(text) > 80:
        lines = len(text.splitlines())
        return f"Type {lines} line{'s' * (lines != 1)} into {_front_app_name()}? It starts: {text.splitlines()[0][:50]}"
    return f"Type this: {text}?"


@tool("type_text", "Type short text the user dictates into the front app at the cursor. For code, use write_code.",
      {"text": {"type": "string"}}, ["text"],
      action=True, confirm=_confirm_type, direct=True, needs_accessibility=True)
def type_text(text: str) -> ToolResult:
    spot, place = landing.look(), landing.here()
    done = send_text(text)
    result = landed(spot, text, done)
    _typed["place"] = place
    if result.status != "verified" and landing.moved(place):
        return ToolResult("The cursor moved to another box while I was typing. Check where it went.", status="partial")
    return result


UNSURE = "I typed it, but couldn't confirm it landed."
PART = "Only part of that went in. Have a look."
CHANGED = "What went in isn't exactly what you said. Have a look."


def landed(spot, text: str, done: str) -> ToolResult:
    """done when the text is in the box, else what is known instead. Raises when it certainly isn't there."""
    found, went_in = landing.check(spot, text)
    print(f"[landing] {found}")  # never the text
    if found == "missing":
        _typed.update(text=_typed["text"].removesuffix(text))  # "delete what you typed" would take out the user's words
        raise RuntimeError("That didn't type. Click into the text box and ask again.")
    if found in ("part", "changed") and went_in is not None and _typed["text"].endswith(text):
        _typed.update(text=_typed["text"].removesuffix(text) + went_in)
    if found == "landed":
        return ToolResult(done, status="verified")
    if found in ("part", "changed"):
        return ToolResult(PART if found == "part" else CHANGED, status="partial")
    return ToolResult(UNSURE, status="unverified")


def send_text(text: str) -> str:
    """The keystrokes alone, for callers that read their own box afterwards."""
    _remember_typed(text)
    if "\n" in text or len(text) > 200:
        # Pasted, not typed: keystrokes into an editor get auto-indented and auto-closed, which wrecks
        # code, and long text types slowly. The old clipboard is put back afterwards.
        osascript('on run argv\nset hadOld to true\ntry\nset old to the clipboard\non error\nset hadOld to false\n'
                  'end try\nset the clipboard to (item 1 of argv)\n'
                  'tell application "System Events" to keystroke "v" using command down\ndelay 0.6\n'
                  'if hadOld then set the clipboard to old\nend run', text)
        return f"Typed {len(text.splitlines())} lines."
    osascript('on run argv\ntell application "System Events" to keystroke (item 1 of argv)\nend run', text)
    return "Typed it."


# What Jarvis last typed, and where: "delete what you typed" takes out exactly that, in any app.
_typed: dict = {"app": "", "text": ""}
SHORT_FIELD_ROLES = {"AXTextField", "AXSearchField", "AXComboBox"}
LONG_FIELD_LIMIT = 500  # characters: a message box, not a document


def _front_app() -> str:
    return osascript('tell application "System Events" to get name of first application process whose frontmost is true')


def _remember_typed(text: str):
    try:
        app = _front_app()
    except RuntimeError:
        app = ""
    # Another box of the same app starts anew: the words of both together stand in neither.
    more = _typed["app"] == app and not landing.moved(_typed.get("place"))
    _typed.update(app=app, text=_typed["text"] + text if more else text, place=landing.here())


def typed_here() -> bool:
    """Whether Jarvis typed in the box the cursor is in, and hasn't taken it out since."""
    return bool(_typed["text"]) and _typed["app"] == _front_app() and not landing.moved(_typed.get("place"))


@tool("delete_typed_text", "Delete text from the text box in front, in any app (Notes, Chrome, Slack, Claude...): "
                           "'delete what you typed', 'remove the text', 'clear the box'. For WhatsApp's box, "
                           "use clear_chat_message. whole_box: true only when asked to clear or empty the box, whoever wrote in it.",
      {"whole_box": {"type": "boolean"}}, [], action=True, needs_accessibility=True, confirm=lambda a: "Delete the text you typed?", direct=True)
def delete_typed_text(whole_box: bool = False) -> str | ToolResult:
    app = _front_app()
    # "Clear the box" is about all of it, also where Jarvis typed some: it used to look only for its own words, and gave up (2026-12-26).
    if not whole_box and typed_here():
        # Exactly what Jarvis typed, one backspace per character, so the user's own text stays.
        spot = landing.look()
        try:
            landing.take_out(_typed["text"], lambda script: osascript(script, timeout=30))
        except LookupError:
            raise LookupError("I can't see what I typed right before the cursor, so I haven't deleted anything. Say clear the box to empty all of it.") from None
        _typed.update(text="")
        return ToolResult("Deleted it.", status="verified" if landing.changed(spot) else "unverified")
    if not whole_box:
        raise LookupError("I haven't typed anything in this box, so I left your text alone. Say clear the box to empty it.")
    # The whole box, but only a message-sized one, never a whole document.
    from jarvis.tools import ui_control
    field = landing.focused()
    if field is None:
        raise LookupError("There's no text box selected. Click into it and ask again.")
    if ui_control.is_secure(field):
        raise PermissionError("That's a password box; I'll leave it alone.")
    role = ui_control._get(field, "AXRole") or ""
    value = ui_control._get(field, "AXValue")
    if not isinstance(value, str):
        raise LookupError("I can't read that box, so I haven't cleared it.")
    if role not in SHORT_FIELD_ROLES and not (role == "AXTextArea" and len(value) <= LONG_FIELD_LIMIT):
        raise PermissionError(f"That looks like a whole document ({len(value)} characters), so I won't wipe it. "
                              f"Select the part to delete and say delete.")
    osascript('tell application "System Events" to keystroke "a" using command down')
    osascript('tell application "System Events" to key code 51')
    left = landing.emptied(field)
    if left is False:
        raise RuntimeError("That box didn't empty. Select what's in it and say delete.")
    if _typed["app"] == app:
        _typed.update(text="")
    return ToolResult("Cleared it.", status="verified") if left else ToolResult("I pressed delete, but couldn't see whether the box emptied.", status="unverified")


def send_by_return(ask) -> ToolResult:
    """ "Send it" in an app without a send tool: Return, in the box Jarvis typed into and with its words seen there. When they
    can't be seen, ask(question) has to say yes first."""
    text = _typed["text"]
    if text and _typed["app"] != _front_app():
        raise LookupError(f"I typed that in {_typed['app']}, and another app is in front now. I haven't sent anything.")
    expect = None
    if text:
        ok, why, expect = landing.clear_to_send(text, _typed.get("place"), ask)
        if not ok:
            return ToolResult(why, spoken=why, declined=True)
    found = landing.press_return(text, press_keys, expect=expect)
    if found == "left":
        _typed.update(text="")
        return ToolResult(LEFT, status="verified")
    if found == "still":
        raise RuntimeError("I pressed Return, but the text is still in the box.")
    return ToolResult("Pressed Return. I can't see whether it went.", status="unconfirmed")


LEFT = "It's out of the box."  # not "sent": only the app knows that


@tool("write_code", "Write code the user asks for and type it at the cursor in the front app (VS Code, Xcode, a "
                    "terminal...). Pass only a description of the code, never the code: it is written for you.",
      {"description": {"type": "string", "description": "What the code should do, in the user's words"},
       "language": {"type": "string", "description": "e.g. Python; empty if not said"}}, ["description"],
      action=True, confirm=lambda a: f"Write {a['description']}?", needs_accessibility=True)
def write_code(description: str, language: str = "") -> str:
    # The agent writes the code and turns this call into type_text (jarvis/agent.py: _write_code).
    raise RuntimeError("write_code must go through the agent")


BROWSERS = ["Google Chrome", "Safari", "Arc", "Firefox", "Microsoft Edge", "Brave Browser"]


@tool("browser_new_tab", "Open a new tab in a browser: 'open a new tab', 'new tab in Chrome'. browser: the one "
                         "named, else empty for the browser in front (or the default one).",
      {"browser": {"type": "string"}}, [], action=True, needs_accessibility=True, direct=True,
      confirm=lambda a: f"Open a new tab in {a.get('browser') or 'the browser'}?")
def browser_new_tab(browser: str = "") -> str:
    import time
    from AppKit import NSWorkspace
    from Foundation import NSURL
    if browser.strip():
        app = installed_app(browser)
    elif (front := _front_app_name()) in BROWSERS:
        app = front
    else:
        handler = NSWorkspace.sharedWorkspace().URLForApplicationToOpenURL_(NSURL.URLWithString_("https://a.b"))
        app = handler.lastPathComponent().removesuffix(".app") if handler is not None else "Safari"
    run_cmd(["open", "-a", app])
    # It may be launching or on another desktop (4 s was too short for Chrome, 2026-12-11): the keystroke must
    # reach it, not the app in front before.
    for _ in range(100):
        if _front_app_name() == app:
            break
        time.sleep(0.1)
    else:
        raise RuntimeError(f"{app} didn't come to the front, so I opened no tab.")
    osascript('tell application "System Events" to keystroke "t" using command down')
    return f"Opened a new tab in {app}."


@tool("type_in_app", "Type text into another app's text box, unsent: 'type hello in Claude', 'write hi in Notes'. "
                     "Brings that app to the front, then types where its cursor is.",
      {"app": {"type": "string"}, "text": {"type": "string"}}, ["app", "text"], action=True,
      needs_accessibility=True, direct=True, confirm=lambda a: f"Type {a['text']} in {a['app']}?")
def type_in_app(app: str, text: str) -> ToolResult:
    name = to_front(app)
    result = type_text(text)
    if result.status == "verified":
        result.text = f"Typed it in {name}."
    return result


def to_front(app: str) -> str:
    """Brings the app to the front, ready for keys. Returns its name; raises when it didn't come."""
    import time
    name = installed_app(app)
    run_cmd(["open", "-a", name])
    for _ in range(40):
        if _front_app_name() in (name, {"Visual Studio Code": "VS Code"}.get(name, name)):
            break
        time.sleep(0.1)
    else:
        raise RuntimeError(f"{name} didn't come to the front, so I typed nothing.")
    time.sleep(0.3)
    return name


@tool("press_keys", "Press keys in the front app, e.g. cmd+c, return.",
      {"keys": {"type": "string"}}, ["keys"],
      action=True, confirm=lambda a: f"Press {a['keys']}?", direct=True, needs_accessibility=True)
def press_keys(keys: str) -> str:
    parts = [p.strip().lower() for p in keys.split("+") if p.strip()]
    if not parts:
        raise ValueError("No keys given")
    *mods, key = parts
    unknown = [m for m in mods if m not in MODIFIERS]
    if unknown:
        raise ValueError(f"Unknown modifier(s): {', '.join(unknown)}")
    using = ", ".join(MODIFIERS[m] for m in mods)
    using_clause = f" using {{{using}}}" if using else ""
    if key in KEY_CODES:
        action, arg = "key code (item 1 of argv as integer)", str(KEY_CODES[key])
        if KEY_CODES[key] == 53:
            from jarvis import synthetic
            synthetic.mark()
    elif len(key) == 1:
        action, arg = "keystroke (item 1 of argv)", key
    else:
        raise ValueError(f"Unknown key {key!r}")
    osascript(f'on run argv\ntell application "System Events" to {action}{using_clause}\nend run', arg)
    return f"Pressed {keys}."


@tool("create_note", "Create a note in the Apple Notes app, only when the user names Notes or Apple Notes, with the title they give. Any other "
                     "note (note that, jot down, note to self) is note_to_self.",
      {"title": {"type": "string"}, "body": {"type": "string"}}, ["title", "body"],
      action=True, confirm=lambda a: f"Create a note called {a['title']}?", direct=True)
def create_note(title: str, body: str) -> str:
    osascript('on run argv\ntell application "Notes" to make new note with properties '
              '{name:(item 1 of argv), body:(item 2 of argv)}\nend run', title, body)
    return f"Note '{title}' created."


def _due(due: str) -> datetime:
    """YYYY-MM-DD HH:MM, or a spoken day with the time ("tomorrow 21:00", "friday 9:30"): the model wrote
    "tomorrow 21:00" and the reminder failed (2026-12-11)."""
    due = due.strip()
    try:
        return datetime.strptime(due, "%Y-%m-%d %H:%M")
    except ValueError:
        pass
    m = re.fullmatch(r"(.+?)\s+(?:at\s+)?(\d{1,2}):(\d{2})", due)
    if not m:
        raise ValueError(f"I couldn't understand when {due!r} is; say a day and a time.")
    from jarvis.tools.events import _parse_day
    day = _parse_day(m[1])
    return datetime(day.year, day.month, day.day, int(m[2]), int(m[3]))


def _spoken_due(due: str) -> str:
    """ "2026-12-08 19:10" -> "today at 7:10 PM", so a wrong day is heard before saying yes."""
    try:
        when = _due(due)
    except ValueError:
        return f"due {due}"
    days = (when.date() - datetime.now().date()).days
    day = {0: "today", 1: "tomorrow"}.get(days, f"on {when:%A %-d %B}")
    return f"{day} at {when:%-I:%M %p}".replace(":00 ", " ")


@tool("set_reminder", "Add an Apple Reminder.",
      {"title": {"type": "string"},
       "due": {"type": "string", "description": "Optional, YYYY-MM-DD HH:MM"}},
      ["title"], action=True,
      confirm=lambda a: f"Add a reminder: {a['title']}" + (f", {_spoken_due(a['due'])}?" if a.get("due") else "?"),
      direct=True)
def set_reminder(title: str, due: str | None = None) -> str:
    from jarvis import journal
    if not due:
        journal.dispatching()
        osascript('on run argv\ntell application "Reminders" to make new reminder with properties '
                  '{name:(item 1 of argv)}\nend run', title)
        return f"Reminder '{title}' added."
    when = _due(due)
    # Build the date from numbers: AppleScript's date-string parsing depends on the system locale.
    journal.dispatching()
    osascript('on run argv\nset d to current date\nset day of d to 1\n'
              'set year of d to (item 2 of argv as integer)\nset month of d to (item 3 of argv as integer)\n'
              'set day of d to (item 4 of argv as integer)\n'
              'set time of d to ((item 5 of argv as integer) * 3600 + (item 6 of argv as integer) * 60)\n'
              'tell application "Reminders" to make new reminder with properties {name:(item 1 of argv), due date:d}\n'
              'end run', title, str(when.year), str(when.month), str(when.day), str(when.hour), str(when.minute))
    if when > datetime.now():
        from jarvis.tools import timers
        timers.add_reminder(title, when)  # Reminders only shows a banner; Jarvis also says it at that time
        return f"Reminder '{title}' added for {when:%A %-d %B at %-I:%M %p}. I'll say it then too."
    return f"Reminder '{title}' added for {when:%A %-d %B at %-I:%M %p}."


def _wanted(title: str, names: list[str]) -> list[str]:
    """The reminders the words name; all of them when they name none ("that reminder")."""
    words = [w for w in re.findall(r"\w+", title.lower()) if w not in ("the", "my", "that", "this", "a", "about", "to", "for", "reminder", "reminders", "one", "it", "from",
                                                                   "mark", "remove", "delete", "clear", "cancel", "finish", "complete", "completed", "done", "as", "off", "tick", "please", "jarvis", "can", "you", "and", "of", "get", "rid")]
    if not words:
        return list(names)
    exact = [n for n in names if n.lower() == title.strip().lower()]
    return exact or [n for n in names if all(w in n.lower() for w in words)]


@tool("finish_reminder", "Mark an Apple Reminder as done, or remove one from the list (it goes to Completed). title: the user's own words for which one (dentist; that one).",
      {"title": {"type": "string"}}, ["title"], action=True, confirm=lambda a: f"Mark {a['title']} as done?", direct=True)
def finish_reminder(title: str) -> ToolResult:
    """The briefing read two overdue reminders out and nothing could take one away: "There was no timer or alarm like that." (2026-12-23)."""
    from jarvis import apple_data, journal
    names = apple_data.open_reminders(datetime.now() + timedelta(days=1) if not title.strip() else None)
    found = list(dict.fromkeys(_wanted(title, names)))
    if not found:
        text = f"I don't see a reminder called {title.strip()}." if names and title.strip() else "You have no reminders due."
        return ToolResult(text, spoken=text, failed=True)
    if len(found) > 1:
        text = f"Which one: {', '.join(found[:4][:-1])} or {found[:4][-1]}?"
        return ToolResult(text, spoken=text, status="held")
    journal.dispatching()
    apple_data.finish_reminder(found[0])
    return ToolResult(f"Marked {found[0]} as done.", status="verified")


def confirm_applescript(args: dict) -> str:
    script = args["script"]
    # A shell command inside AppleScript would get past run_shell, which reads the command aloud.
    if "do shell script" in script.lower() or "doshellscript" in script.lower().replace(" ", ""):
        raise ValueError("Shell commands aren't allowed here. Call run_shell with the command instead.")
    return f"Shall I {args['purpose'].strip().rstrip('.?')}? The script is: {script[:200]}"


@tool("run_applescript",
      "Do a Mac task no other tool covers by scripting an app, e.g. Finder: empty the Trash, make a "
      "folder. Not for typing, key presses or clicks; shell commands go to run_shell.",
      {"purpose": {"type": "string", "description": "what it does, in a few plain words, e.g. empty the Trash"},
       "script": {"type": "string"}}, ["purpose", "script"],
      # The purpose makes the question understandable; the script itself is still read, because the
      # yes must be for what actually runs, not the model's description of it.
      action=True, confirm=lambda a: confirm_applescript(a))
def run_applescript(script: str, purpose: str = "") -> str:
    return osascript(script, timeout=30) or "Done (no output)."


@tool("ask_what_to_type", "Internal: 'type a message for me' with no words given: asks what to type.", direct=True)
def ask_what_to_type() -> str:
    # Spoken: typing mode starts, and everything said is typed until "send it" / "that's all" (jarvis/dictation.py).
    # Typed: the next typed sentence is typed (jarvis/agent.py _text_to_type). Left to the model, "type a message
    # in this box" once cleared the box instead (2026-12-12).
    from jarvis import dictation
    dictation.request()
    return "Go ahead."


# Chrome profiles: "open my profile" = the personal one, "open work" = the managed (work/college) one, so the
# "Who's using Chrome?" picker never has to be clicked (the user, 2026-12-12).
WORK_WORDS_RE = re.compile(r"\b(?:work|office|job|managed|company|college|school|uni|university|your chrome|grey|gray|"
                           r"dark|second|other)\b", re.I)
PERSONAL_WORDS_RE = re.compile(r"\b(?:my|personal|own|main|normal|first|home|private|default)\b", re.I)
# Chrome's own settings can't be read (macOS keeps other apps' data private), so the profiles come from Chrome's
# Profiles menu, in the picker's order, and opening one is choosing it there.
_NOT_PROFILES_RE = re.compile(r"^(?:edit|manage|add|open guest|guest|customi[sz]e|sign in|turn on sync)", re.I)


def _chrome_menu(timeout: float = 10.0) -> list[tuple[str, object]]:
    """[(profile name, its menu item)] from Chrome's Profiles menu; starts Chrome if needed."""
    import time
    from jarvis.tools import ui_control
    run_cmd(["open", "-a", "Google Chrome"])
    end = time.time() + timeout
    while True:
        try:
            _, app = ui_control._app("Google Chrome")
            items = [(label.split(" > ", 1)[1], el) for label, role, el in ui_control._menu_items(app)
                     if label.startswith("Profiles > ") and label.count(" > ") == 1]
            items = [(name, el) for name, el in items if not _NOT_PROFILES_RE.match(name)]
            if items:
                return items
            # Startup chooser, when Chrome hasn't published the Profiles menu yet.
            win = ui_control._get(app, "AXFocusedWindow")
            title = str(ui_control._get(win, "AXTitle") or "") if win is not None else ""
            if re.search(r"who.s using chrome|choose (?:a |your )?profile|profile picker", title, re.I):
                buttons = ui_control._window_controls(app)
                known = [p["name"] for p in chrome_profiles()]
                matches = [(name, el) for name in known for label, _, el in buttons if label == name]
                if known and [name for name, _ in matches] == known:
                    return matches
        except LookupError:
            pass
        if time.time() > end:
            raise LookupError("Chrome's Profiles menu didn't show up.")
        time.sleep(0.4)


CHROME_NAMES_FILE = "data/chrome_profiles.json"  # the names last seen in the menu, for matching sentences


def chrome_profiles() -> list[dict]:
    """[{name, managed}] as last seen in Chrome's Profiles menu, without starting Chrome. managed isn't knowable
    from the menu: the work one is found by name or position (pick_chrome_profile)."""
    import json
    from jarvis.config import ROOT
    try:
        names = json.loads((ROOT / CHROME_NAMES_FILE).read_text())
    except (OSError, ValueError):
        return []
    return [{"name": n, "managed": bool(WORK_WORDS_RE.search(n))} for n in names]


def _remember_chrome_names(names: list[str]):
    import json
    from jarvis.config import ROOT
    (ROOT / CHROME_NAMES_FILE).write_text(json.dumps(names))


def pick_chrome_profile(spoken: str, profiles: list[dict] | None = None) -> dict:
    profiles = chrome_profiles() if profiles is None else profiles
    if not profiles:
        raise LookupError("Chrome has no profiles yet.")
    said = spoken.strip().lower()
    for p in profiles:  # its own name: "Alex", "Your Chrome"
        if said and (said == p["name"].lower() or re.search(rf"\b{re.escape(p['name'].lower())}\b", said)):
            return p
    managed = [p for p in profiles if p["managed"]]
    personal = [p for p in profiles if not p["managed"]] or profiles
    if WORK_WORDS_RE.search(said):
        if managed:
            return managed[0]
        if len(profiles) > 1:
            return profiles[1]
        raise LookupError("Chrome has only one profile.")
    return personal[0]  # "my profile", "personal", or just "Chrome"


@tool("open_chrome_profile", "Open Google Chrome in one of the user's profiles, skipping the profile picker: "
                             "'open my profile' (personal), 'open work' / 'work Chrome' (the work one), 'open YouTube "
                             "in my work profile'. profile: what the user called it; url: a site to open, if any.",
      {"profile": {"type": "string"}, "url": {"type": "string"}}, ["profile"], direct=True)
def open_chrome_profile(profile: str, url: str = "") -> str:
    import time
    from jarvis.tools import ui_control
    menu = _chrome_menu()
    _remember_chrome_names([n for n, _ in menu])
    chosen = pick_chrome_profile(profile, [{"name": n, "managed": bool(WORK_WORDS_RE.search(n))} for n, _ in menu])
    element = dict(menu)[chosen["name"]]
    if ui_control._ax().AXUIElementPerformAction(element, "AXPress") != 0:
        raise LookupError("Chrome wouldn't switch profiles.")
    # Wait for a checked profile and a window before navigating. Don't type into an arbitrary window.
    end = time.monotonic() + 5
    while time.monotonic() < end:
        time.sleep(.3)
        _, app = ui_control._app("Google Chrome")
        selected = [el for label, _, el in ui_control._menu_items(app)
                    if label == "Profiles > " + chosen["name"] and ui_control._get(el, "AXMenuItemMarkChar")]
        if len(selected) == 1 and _chrome_window_ids():
            break
    else:
        raise LookupError("I couldn't verify the active Chrome profile. Check the profile picker.")
    if url:
        url = url if re.match(r"^[a-z]+://", url) else "https://" + url
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("I need a web address for Chrome.")
        window_id = osascript('tell application "Google Chrome" to get id of front window')
        osascript("""on run argv
set targetURL to item 2 of argv
tell application "Google Chrome"
    if (id of front window as text) is not (item 1 of argv) then error "Chrome window changed"
    tell front window to make new tab with properties {URL:targetURL}
end tell
end run""", window_id, url)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            time.sleep(.3)
            actual = osascript('tell application "Google Chrome" to get URL of active tab of front window')
            if actual.rstrip("/") == url.rstrip("/"):
                break
        else:
            raise LookupError("Chrome opened a tab but I couldn't verify the destination.")
    return f"Opened {chosen['name']}."


def _chrome_window_ids() -> list[int]:
    out = osascript('tell application "Google Chrome" to get id of every window')
    return [int(x) for x in re.findall(r"\d+", out or "")]
