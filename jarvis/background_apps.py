"""Doing things in an app's real window while the user works in another one.

CAN is the only place that says what an app can do, and in which state of its window. What it can't do is refused before anything is
touched. Values reach AppleScript as arguments, never as script text.

Traps, all measured: "make new window" in Chrome jumps to the front and changes the desktop, whatever is asked, and so does a tab in a
minimized Chrome window. Safari goes on listing windows that are closed, so the window server decides what exists (jarvis/spaces.py).
"tell application" starts an app that isn't running, so an app the user quit meanwhile would come back: every script asks first.

Between looking and doing, the user may close, move or switch something. So the last look is made right before the script goes out
(_now), and what can be checked inside the script is checked there, in the same breath as the change.
"""

import os
import re
import shlex
import signal
import subprocess
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse

from jarvis import focus, spaces, tasks

SAFARI, CHROME, FINDER, TERMINAL, EXCEL, TEXTEDIT = "Safari", "Google Chrome", "Finder", "Terminal", "Microsoft Excel", "TextEdit"
BROWSERS = (SAFARI, CHROME)
LOAD_SECONDS = 12


class Can(Enum):
    VERIFIED = "seen to work on this Mac"
    UNSUPPORTED = "seen not to work, or not offered"
    UNTESTED = "offered by the app, not run here yet"
    # These two are how things are at the moment, never in the table: standing() finds them out.
    NOT_NOW = "works as a rule, but the app isn't answering"
    NEEDS_LEAVE = "macOS wants the user's permission for it first"

    def __bool__(self):
        raise TypeError("say which state you mean: `is Can.VERIFIED`")  # "untested" once counted as yes


YES, NO, UNTESTED = Can.VERIFIED, Can.UNSUPPORTED, Can.UNTESTED
# The one table. First what can be done without the app coming forward, then the states of the window it works in; both have to allow it
# (capability()). "front": with the app in front of the user, where other tools do the work (by keyboard and Accessibility). What isn't here, or isn't a Can, is NO. An app that isn't here isn't worked in at all, with the reason in NOT_AT_ALL.
CAN = {
    SAFARI:   {"front": YES, "new_tab": YES, "read": YES, "new_window": YES, "place": YES,
               "off": YES, "minimized": YES, "full": UNTESTED, "hidden": UNTESTED},
    CHROME:   {"front": YES, "new_tab": YES, "read": NO, "new_window": NO, "place": UNTESTED,
               "off": UNTESTED, "minimized": NO, "full": UNTESTED, "hidden": UNTESTED},
    FINDER:   {"front": YES, "folder": YES, "read": UNTESTED, "new_window": YES, "place": YES,
               "off": YES, "minimized": NO, "full": UNTESTED, "hidden": UNTESTED},  # minimized: showing another folder brought it up again (live, 20 December)
    TEXTEDIT: {"front": YES, "add": YES, "read": YES, "place": UNTESTED,
               "off": YES, "minimized": UNTESTED, "full": UNTESTED, "hidden": UNTESTED},
    EXCEL:    {"front": UNTESTED, "add": UNTESTED, "read": UNTESTED, "place": UNTESTED,
               "off": UNTESTED, "minimized": UNTESTED, "full": UNTESTED, "hidden": UNTESTED},
    TERMINAL: {"front": UNTESTED, "run": UNTESTED, "read": UNTESTED, "interrupt": UNTESTED, "place": UNTESTED,
               "off": UNTESTED, "minimized": UNTESTED, "full": UNTESTED, "hidden": UNTESTED},
}
# Something untested may be tried without a question only when it changes nothing that matters, is watched (focus.undisturbed) and is looked at
# afterwards. It is tried once; what was seen then decides for that version of the app.
HARMLESS = frozenset({"new_tab", "read", "folder", "place"})
# These are never done without a yes to this very thing, tested or not.
ASKS = frozenset({(EXCEL, "add"), (TERMINAL, "run")})
NOT_AT_ALL = {"Notes": "Notes doesn't say which note a window shows, so I can't work in a Notes window in the background.",
              "WhatsApp": "WhatsApp can't be controlled without bringing it to the front.",
              "Code": "VS Code can't be controlled without bringing it to the front."}
STATES = {"minimized": "is minimized", "hidden": "is hidden", "full": "is full screen", "off": "is on another desktop"}
FAILED_PAGE_RE = re.compile(r"^(?:failed to open page|safari can.?t|this site can.?t be reached|privacy error|your connection is not private|no internet)", re.I)
PROMPT_RE = re.compile(r"(?:[$%#❯➜»]|>)\s*$")
HALF_TYPED_RE = re.compile(r"[$%#❯»>]\s+\S")  # "nik@mac site % echo 50%" ends like a prompt, but somebody typed that
# The shell waits for the rest of an unfinished line: "quote> ", "then else> ", or bash's bare ">".
CONTINUES_RE = re.compile(r"^\s*(?:(?:for|while|repeat|select|until|if|then|else|elif|elif-then|math|cond|cmdor|cmdand|pipe|errpipe|foreach|case|function|subsh|array|quote|dquote|"
                          r"bquote|cmdsubst|mathsubst|braceparam|brace|heredocd?|always|cursh)\s*)*>\s*$")
BUSY_WORDS = "That terminal is still running something"


class CantThere(RuntimeError):
    """The app can't do it in the background; said as it is."""


class Gone(LookupError):
    """The window, tab, document or app isn't there any more."""


def capability(app: str, what: str, state: str = "") -> Can:
    """What is known about doing this in a window in that state: the weaker of the two, with what a first try has shown."""
    found = []
    for one in filter(None, (what, state)):
        known = CAN.get(app, {}).get(one, NO)
        known = known if isinstance(known, Can) else NO
        if known is UNTESTED:
            known = {"clean": YES, "bad": NO}.get(focus.tried(app, f"{what}:{state}" if state else what), UNTESTED)
        found.append(known)
    return NO if not found or NO in found else UNTESTED if UNTESTED in found else YES


TROUBLE_SECONDS = 60.0
_trouble: dict[str, tuple] = {}   # app: (NOT_NOW or NEEDS_LEAVE, what to say, when), from its last answer; gone with the next good one


def standing(app: str, what: str, state: str = "") -> Can:
    """capability(), and whether something stands in the way just now. A permission is looked for again each time: it may have been given."""
    known = capability(app, what, state)
    trouble = _trouble.get(app)
    if known is NO or trouble is None or trouble[0] is Can.NOT_NOW and time.monotonic() - trouble[2] > TROUBLE_SECONDS:
        return known
    return trouble[0]


def troubles() -> str:
    """For the model: which apps don't answer or aren't allowed just now, so it isn't promised."""
    return "".join(f"\n{said}" for app, (state, said, _at) in _trouble.items() if any(standing(app, what) is state for what in CAN.get(app, ())))


def places(app: str, what: str) -> dict:
    """{where: what is known of doing this there}, for "what can you do in Excel?" and docs/DESKTOPS.md."""
    row = {"in front": CAN.get(app, {}).get("front", NO), "in view behind another window": standing(app, what)}
    return row | {words: standing(app, what, state) for state, words in (("off", "on another desktop"), ("minimized", "minimized"), ("full", "full screen"), ("hidden", "hidden"))}


def can(app: str, what: str, state: str = "") -> bool:
    """Seen to work. Untested isn't enough; ask capability() to tell the two apart."""
    return capability(app, what, state) is YES


def why_not(app: str, what: str, state: str = "") -> str:
    """What to say when it isn't done."""
    if app not in CAN:
        return NOT_AT_ALL.get(app, f"I can't work in {app} in the background.")
    if capability(app, what) is NO:
        return {(CHROME, "read"): "Chrome doesn't let me read a page without bringing it to the front. Safari does.",
                (CHROME, "new_window"): "Google Chrome always jumps to the front when it opens a window, so I left it."}.get((app, what), f"I can't do that in {app} in the background.")
    if state and capability(app, what, state) is NO:
        return f"That {app} window {STATES[state]}, and using it would pull it up on your screen. Open it there first."
    return f"I haven't tried that in {app}{' while its window ' + STATES[state] if state else ''} yet, so I won't do it unseen. " + \
        ("Open it in front and I can." if CAN[app]["front"] is YES else "Open it in front and I can try.")


def _permit(app: str, what: str, state: str = "", still=lambda: True):
    """The one gate every way into an app goes through."""
    known, task = capability(app, what, state), tasks.current()
    agreed = task is not None and task.agreed
    if known is NO:
        raise CantThere(why_not(app, what, state))
    if (app, what) in ASKS and not agreed:
        raise CantThere("That has to be asked first.")
    if known is UNTESTED:
        if not (what in HARMLESS or agreed) or not focus.watched(app):
            raise CantThere(why_not(app, what, state))
        for key in {what: what, state: f"{what}:{state}"}.items():
            if key[0] and CAN[app][key[0]] is UNTESTED and not focus.tried(app, key[1]):
                focus.trial(app, key[1], still)


def _hidden(pid: int) -> bool:
    from AppKit import NSRunningApplication
    app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
    return bool(app is not None and app.isHidden())


def needs_yes(window, what: str) -> bool:
    """Whether the user has to be asked before doing this in that window, as it is now. What _permit() will refuse anyway isn't asked
    about, nor a window that is gone: the tool says why when it runs."""
    if (window.app, what) in ASKS:
        return True
    try:
        state = _find(window)[1]
    except Gone:
        return False
    return what not in HARMLESS and capability(window.app, what, state) is UNTESTED


def _state(window, here) -> str:
    """How the window is out of view: a key of STATES, or "" when it simply is on the desktop that shows."""
    on = [s for s in here.spaces if s.id in window.spaces]
    if window.bounds and window.bounds[2] < 80:
        return "minimized"
    return "hidden" if _hidden(window.pid) else "full" if any(s.number is None for s in on) else "off" if on and not any(s.current for s in on) else ""


def _find(window) -> tuple:
    """(the window as it is at this moment, its state)"""
    here = spaces.read(window.app)
    now = next((w for w in here.windows if w.id == window.id and w.pid == window.pid), None)
    if now is None:
        raise Gone(f"That {window.app} window was closed, so I stopped.")
    if window.spaces and now.spaces and not set(window.spaces) & set(now.spaces):
        raise Gone(f"That {window.app} window was moved to another desktop, so I stopped.")
    return now, _state(now, here)


def _now(window, what: str):
    """The last look before something is done to a window: it is still there, where it was, and this may be done to it."""
    if capability(window.app, what) is NO:
        raise CantThere(why_not(window.app, what))
    now, state = _find(window)
    _permit(window.app, what, state, still=lambda: state not in ("minimized", "hidden") or _find(window)[1] == state)
    focus.working_on(now.id)
    return now


@contextmanager
def _looking(window):
    """For reading: watched like a change as long as that hasn't been seen to leave the user alone."""
    if capability(window.app, "read") is not NO and capability(window.app, "read", _find(window)[1]) is UNTESTED:
        with focus.undisturbed(window.app, "read"):
            _now(window, "read")
            yield
    else:
        _now(window, "read")
        yield


def _script(script: str, args: list, timeout: float, changes: bool) -> str:
    """osascript that "cancel that" can end. One that changes something is let finish, or nobody would know whether it did."""
    proc = subprocess.Popen(["osascript", "-e", script, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if not changes:
        tasks.track(proc)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TimeoutError from None
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
        tasks.untrack(proc)
    if proc.returncode:
        tasks.check_cancelled()
        raise RuntimeError(err.strip() or f"osascript exited with {proc.returncode}")
    return out.removesuffix("\n")


def _ask(app: str, body: str, *args, timeout: float = 15, changes: bool = False) -> str:
    """One script to one app. `it` is argv; the app's name is ours, never the user's. changes: it does something, rather than look."""
    if app not in CAN:
        raise CantThere(why_not(app, ""))
    tasks.check_cancelled()
    task = tasks.current()
    if changes and task is not None:
        task.acting = True  # until the step is noted: "cancel that" waits for how it ends
    try:
        out = _script(f'on run argv\nif application "{app}" is not running then error "{app} is not running" number -600\ntell application "{app}"\n{body}\nend tell\nend run',
                       [str(a) for a in args], timeout, changes)
        _trouble.pop(app, None)
        return out
    except TimeoutError as e:
        _trouble[app] = (Can.NOT_NOW, f"{app} isn't answering.", time.monotonic())
        if changes:
            raise tasks.Unsure(f"{app} didn't answer, so I can't tell whether that happened. A dialog may be open in it. Have a look before asking again.") from e
        raise TimeoutError(f"{app} didn't answer. A dialog may be open in it.") from e
    except RuntimeError as e:
        said = str(e)
        if "-1712" in said:  # the app itself gave up waiting
            _trouble[app] = (Can.NOT_NOW, f"{app} isn't answering.", time.monotonic())
            kind = tasks.Unsure if changes else TimeoutError
            raise kind(f"{app} didn't answer{', so I can' + chr(39) + 't tell whether that happened' if changes else ''}. A dialog may be open in it.") from e
        if changes and task is not None:
            task.acting = False  # refused: nothing is on its way
        if "-1743" in said:
            _trouble[app] = (Can.NEEDS_LEAVE, f"macOS doesn't let me control {app}. You can allow it in System Settings, Privacy and Security, Automation.", time.monotonic())
            raise PermissionError(_trouble[app][1]) from e
        if re.search(r"-600\b|-609\b|not running", said):
            raise Gone(f"{app} isn't running any more, so I stopped.") from e
        if re.search(r"-1719\b|-1728\b", said):
            raise Gone(f"What I was working on in {app} isn't there any more, so I stopped.") from e
        if m := re.search(r"jarvis: (.+?) \(-?\d+\)", said):  # our own checks inside a script
            raise LookupError(m[1]) from e
        raise


_MARK = "\x1e"  # between the parts of an answer; nobody types it
WINDOW = "set w to first window whose id is ((item 1 of argv) as integer)\n"


# ---- browsers ----------------------------------------------------------------------------------------------------
def pages(app: str) -> dict:
    """{the app's own window id: [(title, address)]}, the tab in front first."""
    name, front = ("name", "current tab") if app == SAFARI else ("title", "active tab")
    out = _ask(app, f"""set out to ""
repeat with w in windows
try
set f to {front} of w
set out to out & "\\n@" & (id of w) & "\\t" & ({name} of f) & "\\t" & (URL of f)
repeat with t in tabs of w
set out to out & "\\n" & "\\t" & ({name} of t) & "\\t" & (URL of t)
end repeat
end try
end repeat
return out""")
    found, at = {}, None
    for line in out.split("\n"):
        parts = line.split("\t")
        if line.startswith("@") and len(parts) == 3:
            at = found.setdefault(parts[0][1:], [(parts[1], parts[2])])
        elif at is not None and len(parts) == 3 and (parts[1], parts[2]) not in at:
            at.append((parts[1], parts[2]))
    return found


def chrome_ids() -> dict:
    """{Chrome's own id: its place on screen}: Chrome numbers its windows its own way, so they are told apart by where they are."""
    out = _ask(CHROME, 'set out to ""\nrepeat with w in windows\nset b to bounds of w\nset out to out & (id of w) & " " & (item 1 of b) & " " & (item 2 of b) & " " & (item 3 of b) & " " & (item 4 of b) & "\\n"\nend repeat\nreturn out')
    return {p[0]: tuple(int(x) for x in p[1:]) for p in map(str.split, out.splitlines()) if len(p) == 5}


def own_id(window) -> str:
    """The id the app itself knows the window by."""
    if window.app != CHROME:
        return str(window.id)
    # Where it is now: where it was when the request began may be another window's place by now.
    now = next((w for w in spaces.read(CHROME).windows if w.id == window.id), None)
    if now is None:
        raise Gone("That Google Chrome window was closed, so I stopped.")
    x, y, w, h = (int(v) for v in now.bounds)
    hits = [i for i, b in chrome_ids().items() if max(abs(b[0] - x), abs(b[1] - y), abs(b[2] - x - w), abs(b[3] - y - h)) <= 2]
    if now.title and len(hits) > 1:
        named = pages(CHROME)
        hits = [i for i in hits if named.get(i, [("", "")])[0][0] and named[i][0][0] in now.title] or hits
    if len(hits) != 1:
        raise LookupError("I can't tell the Chrome windows there apart, so I haven't touched them.")
    return hits[0]


def add_pages(windows: list):
    """Fills in what the browser windows show, for telling them apart."""
    for app in BROWSERS:
        mine = [w for w in windows if w.app == app]
        if not mine:
            continue
        try:
            named = pages(app)
        except (RuntimeError, LookupError, OSError) as e:
            print(f"[spaces] couldn't read the {app} tabs: {type(e).__name__}: {e}")
            continue
        # One window that can't be told apart (minimized, or two in the same place) leaves only that one without its pages (2026-12-22 16:24).
        for w in mine:
            try:
                w.pages = named.get(own_id(w), [])
            except (RuntimeError, LookupError, OSError) as e:
                print(f"[spaces] couldn't tell which {app} window {w.id} is: {type(e).__name__}: {e}")


def open_page(app: str, window, url: str) -> dict:
    """Opens url in a tab of its own in that window and shows it there. The other tabs stay as they are."""
    _now(window, "new_tab")
    mine = own_id(window)
    if app == SAFARI:
        tab, _, row = _ask(app, WINDOW + "set t to make new tab at end of tabs of w with properties {URL:item 2 of argv}\nset current tab of w to t\nset n to index of t\n" + _ROW + "return (n as text) & linefeed & row",
                           mine, url, changes=True).partition("\n")
        return {"window": mine, "tab": int(tab), "row": row.split("\n")[:-1], "url": url, "real": window}
    tab = _ask(app, "set w to first window whose id is (item 1 of argv)\nset t to make new tab at end of tabs of w with properties {URL:item 2 of argv}\nreturn id of t", mine, url, changes=True)
    return {"window": mine, "tab": tab, "real": window}


def new_window(app: str, url: str = "") -> None:
    _permit(app, "new_window")
    _ask(app, "make new document with properties {URL:item 1 of argv}" if app == SAFARI else "make new Finder window", url, changes=True)


def _site(url: str) -> str:
    return ".".join((urlparse(url).hostname or "").split(".")[-2:])


def _our_tab(ref: dict, row: list[str]) -> int:
    """Which tab of the row is ours, from 1. Safari numbers its tabs by place only, and the user may close or open some meanwhile. Ours is the
    one at our place while it shows our address, or went on within that site with the rest of the row as it was. Otherwise the only one
    with our address. A tab is never taken for ours because it happens to stand there."""
    at, was = ref["tab"], ref["row"]
    others = lambda r: r[:at - 1] + r[at:]
    if len(row) >= at and (row[at - 1] in (ref["url"], "") or _site(row[at - 1]) == _site(ref["url"])) and (row[at - 1] == ref["url"] or others(row) == others(was)):
        return at
    hits = [n for n, url in enumerate(row, 1) if url == ref["url"]]
    if len(hits) != 1:
        raise Gone("The tabs there changed while the page was loading, so I can't tell whether it did.")
    return hits[0]


_ROW = """set row to ""
repeat with x in tabs of w
set u to ""
try
set u to (URL of x) as text
end try
if u is "missing value" then set u to ""
set row to row & u & linefeed
end repeat
"""


def page_state(app: str, ref: dict) -> tuple[str, str, bool, str]:
    """(title, address, still loading, text as far as it can be read)"""
    if app == SAFARI:
        row, title, url, text = (_ask(app, WINDOW + _ROW + """set n to (item 2 of argv) as integer
if n > (count of tabs of w) then return row & (item 3 of argv) & (item 3 of argv) & (item 3 of argv)
set t to tab n of w
set x to ""
try
set x to text of t as text
end try
set u to ""
try
set u to (URL of t) as text
end try
return row & (item 3 of argv) & (name of t) & (item 3 of argv) & u & (item 3 of argv) & x""", ref["window"], ref["tab"], _MARK).split(_MARK, 3) + ["", "", ""])[:4]
        row = row.split("\n")[:-1]
        at = _our_tab(ref, row)
        moved = at != ref["tab"]
        ref.update(tab=at, row=row, url=row[at - 1] or ref["url"])
        return ("", ref["url"], True, "") if moved or url != row[at - 1] else (title, url, not text.strip(), text)  # moved: read at the next look
    out = _ask(app, 'set w to first window whose id is (item 1 of argv)\nset t to first tab of w whose id is (item 2 of argv)\nreturn (title of t) & "\\n" & (URL of t) & "\\n" & (loading of t)', ref["window"], ref["tab"])
    title, url, loading = (out.split("\n") + ["", "", ""])[:3]
    return title, url, loading == "true", ""


def wait_loaded(app: str, ref: dict, asked: str, seconds: float | None = None) -> tuple[str, str, str]:
    """("loaded" | "failed" | "unsure", title, text). An address in the bar is no proof that the page came."""
    host = (urlparse(asked).hostname or "").removeprefix("www.")
    end, title, text = time.monotonic() + (seconds or LOAD_SECONDS), "", ""
    while time.monotonic() < end:
        tasks.check_cancelled()
        title, url, loading, text = page_state(app, ref)
        there = (urlparse(url).hostname or "").removeprefix("www.")
        if FAILED_PAGE_RE.match(title) or FAILED_PAGE_RE.match(text.strip()):
            return "failed", title, ""
        if not loading and title and there:
            if app == CHROME and title in (there, url, there + "/", host):
                return "unsure", title, ""  # how Chrome names a page it couldn't open, and one without a title
            if title not in ("Untitled", "Start Page"):
                if "real" in ref and not any(w.id == ref["real"].id for w in spaces.read(app).windows):
                    raise Gone(f"That {app} window was closed, so I stopped.")  # Safari still answers for a closed window
                return "loaded", title, text
        time.sleep(0.3)
    return "unsure", title, text


def page_text(app: str, window) -> tuple[str, str]:
    with _looking(window):
        title, _, text = _ask(app, WINDOW + 'return (name of current tab of w) & "\\n" & (text of current tab of w as text)', own_id(window)).partition("\n")
    return title, text


# ---- Finder, TextEdit, Excel -------------------------------------------------------------------------------------
_PLAIN = lambda p: unicodedata.normalize("NFC", str(p)).rstrip("/")


def show_folder(window, folder: Path) -> None:
    _now(window, "folder")
    now = _ask(FINDER, "set w to first Finder window whose id is ((item 1 of argv) as integer)\nset target of w to (POSIX file (item 2 of argv) as alias)\nreturn POSIX path of (target of w as alias)",
               window.id, folder, changes=True)
    if _PLAIN(now) != _PLAIN(folder):
        raise RuntimeError("That Finder window didn't change folder")


def folder_names(window) -> tuple[str, list[str]]:
    """(the folder that Finder window shows, the names in it)"""
    with _looking(window):
        folder, *names = _ask(FINDER, """set f to target of (first Finder window whose id is ((item 1 of argv) as integer))
set AppleScript's text item delimiters to item 2 of argv
return (name of f) & (item 2 of argv) & ((name of items of f) as text)""", window.id, _MARK).split(_MARK)
    return folder, [n for n in names if n]


# The document in that window, which must be the only one called that. Found in the same script that uses it: the user may close it or
# open another in between.
_DOCUMENT = {TEXTEDIT: WINDOW + """set n to name of w
if (count of (documents whose name is n)) is not 1 then error "jarvis: I can't tell which TextEdit document that is, so I haven't changed anything." number 9001
set d to first document whose name is n
""", EXCEL: WINDOW + """set n to name of w
if (count of (workbooks whose name is n)) is not 1 then error "jarvis: I can't tell which Microsoft Excel document that is, so I haven't changed anything." number 9001
set d to first workbook whose name is n
"""}


def document_text(window) -> str:
    with _looking(window):
        if window.app == TEXTEDIT:
            return _ask(TEXTEDIT, _DOCUMENT[TEXTEDIT] + "return text of d", window.id)
        return "\n".join("\t".join(r) for r in _rows(_ask(EXCEL, _DOCUMENT[EXCEL] + "set s to active sheet of d\n" + _CELLS, window.id)))


def add_text(window, text: str) -> str:
    """Puts text at the end of the open document, in the app, so what the user typed and hasn't saved stays."""
    _now(window, "add")
    out = _ask(TEXTEDIT, _DOCUMENT[TEXTEDIT] + """set was to text of d
set x to item 2 of argv
if was is not "" and was does not end with linefeed and was does not end with return then set x to linefeed & x
make new paragraph at end of text of d with data x
return n & (item 3 of argv) & was & (item 3 of argv) & (text of d)""", window.id, text, _MARK, changes=True)
    name, was, now = (out.split(_MARK) + ["", "", ""])[:3]
    plain = lambda t: t.replace("\r", "\n")
    # Counted, not compared: the user may be typing in the same document.
    if plain(now).count(plain(text)) <= plain(was).count(plain(text)):
        raise RuntimeError("The document didn't end up as it should. Have a look at it")
    return name


_CELLS = """set v to string value of used range of s
set AppleScript's text item delimiters to tab
if class of v is not list then return v as text
set out to ""
repeat with r in v
set out to out & (r as text) & "\\n"
end repeat
return out"""


def _rows(out: str) -> list[list[str]]:
    return [r.split("\t") for r in out.splitlines() if r.strip("\t ")]


def add_rows(window, rows: list[list[str]]) -> str:
    """Writes rows under the last used one of the open sheet, each in one go after looking that its cells are empty."""
    _now(window, "add")
    # The sheet is held by its name: the user may turn to another one halfway.
    book, sheet, first, empty = _ask(EXCEL, _DOCUMENT[EXCEL] + """set s to active sheet of d
set u to used range of s
set m to item 2 of argv
return n & m & (name of s) & m & ((first row index of u) + (count of rows of u)) & m & (((count of rows of u) is 1) and ((string value of cell 1 of row 1 of s) is ""))""", window.id, _MARK).split(_MARK)
    first = 1 if empty == "true" else int(first)
    with tasks.only(f"document:{EXCEL}:{book}", "the last thing you asked for"):  # one workbook can have two windows
        for done, row in enumerate(rows):
            try:
                shown = _ask(EXCEL, """set s to sheet (item 2 of argv) of (first workbook whose name is (item 1 of argv))
set r to (item 3 of argv) as integer
repeat with c from 1 to (count of argv) - 4
if (string value of cell c of row r of s) is not "" then error "jarvis: There was already something in row " & r & ", so I stopped." number 9002
end repeat
repeat with c from 1 to (count of argv) - 4
set value of cell c of row r of s to (item (c + 4) of argv)
end repeat
set out to ""
repeat with c from 1 to (count of argv) - 4
set out to out & (string value of cell c of row r of s) & (item 4 of argv)
end repeat
return out""", book, sheet, first + done, _MARK, *row, changes=True).split(_MARK)
            except (Exception, tasks.Cancelled) as e:
                if done:
                    said = f"{done} of the {len(rows)} rows are in {book}"
                    if tasks.current() is not None:
                        tasks.current().steps.append(said)  # also said after "cancel that"
                    if isinstance(e, LookupError):
                        raise RuntimeError(f"{str(e).rstrip('.')}. {said[0].upper()}{said[1:]}") from e
                raise
            plain = lambda v: re.sub(r"[^\w.]", "", v.lower()).removesuffix(".00")
            if [plain(v) for v in shown[:len(row)]] != [plain(v) for v in row]:
                raise RuntimeError(f"Row {first + done} doesn't show what I wrote. Have a look at it")
    return book


# ---- Terminal ----------------------------------------------------------------------------------------------------
_started: dict = {}   # {window number: (session, status file, what ran in front right after)} for what Jarvis itself started


def terminal_state(window) -> dict:
    """busy, the last line shown, and the folder the shell in that window is in."""
    with _looking(window):
        out = _ask(TERMINAL, WINDOW + 'set t to selected tab of w\nreturn (busy of t) & "\\n" & (tty of t) & "\\n" & (contents of t)', window.id)
    busy, tty, text = (out.split("\n", 2) + ["", "", ""])[:3]
    if not re.fullmatch(r"/dev/ttys\d+", tty):
        raise LookupError("I can't tell which session that terminal window shows.")
    last = next((line for line in reversed(text.splitlines()) if line.strip()), "")
    folder = shell_folder(tty)
    window.session = (tty, folder)  # what the user is asked about; run_there() holds it to that
    return {"busy": busy == "true", "tty": tty, "last": last, "text": text, "folder": folder}


def shell_folder(tty: str) -> Path | None:
    """Where the shell behind a terminal window is."""
    out = subprocess.run(["ps", "-t", tty.removeprefix("/dev/"), "-o", "pid=,comm="], capture_output=True, text=True, timeout=5).stdout
    shells = [line.split()[0] for line in out.splitlines() if re.search(r"(?:zsh|bash|fish|sh)$", line.strip())]
    if not shells:
        return None
    found = subprocess.run(["lsof", "-a", "-p", shells[-1], "-d", "cwd", "-Fn"], capture_output=True, text=True, timeout=5).stdout
    path = next((line[1:] for line in found.splitlines() if line.startswith("n")), "")
    return Path(path) if path else None


def ready_for_command(state: dict):
    """Nothing runs there and the user hasn't half-typed something, which the command would be glued to."""
    if state["busy"]:
        raise RuntimeError(f"{BUSY_WORDS}, so I left it alone.")
    if not PROMPT_RE.search(state["last"]) or HALF_TYPED_RE.search(state["last"]) or CONTINUES_RE.search(state["last"]):
        raise RuntimeError("Something is already typed in that terminal, so I left it alone.")


def one_command(command: str) -> str:
    """One whole line for the shell, or an error: a line break would run a second command nobody was asked about."""
    command = command.strip()
    if not command or "\n" in command or "\r" in command or any(ord(c) < 32 for c in command):
        raise ValueError("I need that as one single command.")
    try:
        shlex.split(command)
    except ValueError as e:
        raise ValueError("That command has a quote that isn't closed.") from e
    # "!" brings back an earlier command, "<<" waits for more lines, and after a closing & ; | the status would never be written.
    if command.endswith(("\\", "&", ";", "|")) or re.search(r"(?:^|\s)#|<<|!(?=[^\s=(])", command):
        raise ValueError("I can't run that line as it is.")
    words = list(shlex.shlex(command, posix=False, punctuation_chars=True))
    if words.count("(") + words.count("((") * 2 != words.count(")") + words.count("))") * 2 or words.count("{") != words.count("}") or words[0] in ("if", "for", "while", "until", "case", "select", "repeat", "function", "then", "do"):
        raise ValueError("I can't run that line as it is.")
    return command


# The user may have begun typing since the terminal was looked at: the line it ends with is compared in the script that sends the command.
_UNTYPED = """set seen to ""
repeat with p in paragraphs of ((contents of t) as text)
ignoring white space
if (p as text) is not "" then set seen to p as text
end ignoring
end repeat
considering case
if seen is not (item 4 of argv) then error "jarvis: Something was typed in that terminal just now, so I left it alone." number 9004
end considering
"""


def run_there(window, command: str) -> Path:
    """Starts the command in that terminal window; its exit status goes to the file given back."""
    command = one_command(command)
    _now(window, "run")
    asked = getattr(window, "session", None)
    state = terminal_state(window)
    if asked and asked != window.session:
        raise RuntimeError("That terminal shows another tab or folder than when I asked you, so I haven't run it.")
    ready_for_command(state)
    line = f"{command}; echo $?"
    if subprocess.run(["zsh", "-nc", line], capture_output=True, timeout=5).returncode:  # -n: read, not run
        raise ValueError("That command isn't complete.")
    done = Path(tempfile.mkdtemp(prefix="jarvis-run-")) / "status"
    _started[window.id] = (state["tty"], done, {})
    try:
        # The tab is taken by its session, and looked at once more in the same breath: the selected one may have changed.
        _ask(TERMINAL, WINDOW + """set t to first tab of w whose tty is (item 3 of argv)
if busy of t then error "jarvis: That terminal is still running something, so I left it alone." number 9003
""" + _UNTYPED + """do script (item 2 of argv) in t""", window.id, f"{line} > {shlex.quote(str(done))}", state["tty"], state["last"], changes=True)
    except tasks.Unsure:
        raise
    except Exception:
        _started.pop(window.id, None)  # never sent, so there is nothing to stop there
        raise
    end = time.monotonic() + 1
    while not (front := foreground(state["tty"])) and not done.exists() and time.monotonic() < end:
        time.sleep(0.02)
    _started[window.id] = (state["tty"], done, front)
    return done


def foreground(tty: str) -> dict:
    """{process group: its (process, start time)s} for what runs in front of the shell of that session. The shell itself, idle or busy with a
    builtin, is never one. The start time tells a process from a later one with the same number."""
    out = subprocess.run(["ps", "-t", tty.removeprefix("/dev/"), "-o", "pid=,pgid=,stat=,lstart=,comm="], capture_output=True, text=True, timeout=5).stdout
    rows = [p for p in (line.split(None, 8) for line in out.splitlines()) if len(p) == 9]
    shells = {p[1] for p in rows if "s" in p[2] or p[8].startswith("-") or p[8] == "login"}
    groups: dict = {}
    for p in rows:
        if "+" in p[2] and p[1] not in shells:
            groups.setdefault(int(p[1]), set()).add((int(p[0]), " ".join(p[3:8])))
    return groups


def interrupt(window) -> bool:
    """Control-C for what Jarvis started in that window, and only for that: by now something of the user's may run there. False when it can't be
    told to have stopped, such as a second command behind && that wasn't there yet when the first was noted."""
    if capability(window.app, "interrupt") is NO:
        raise CantThere(why_not(window.app, "interrupt"))
    tty, done, ours = _started.pop(window.id, ("", None, {}))
    if not tty or done.exists():
        return True  # never started, or over already
    now = foreground(tty)
    if not now:
        return bool(ours)  # what was ours is gone, and nothing else runs
    mine = [group for group, members in now.items() if members & ours.get(group, set())]
    for group in mine:
        os.killpg(group, signal.SIGINT)
    return bool(mine)


# ---- another screen ----------------------------------------------------------------------------------------------
def place(window, left: int, top: int, right: int, bottom: int):
    """Moves a window to a spot on a screen. This reaches another screen, never another desktop."""
    _now(window, "place")
    if window.app == CHROME:
        _ask(CHROME, "set bounds of (first window whose id is (item 1 of argv)) to {(item 2 of argv) as integer, (item 3 of argv) as integer, (item 4 of argv) as integer, (item 5 of argv) as integer}",
             own_id(window), left, top, right, bottom, changes=True)
        return
    _ask(window.app, WINDOW + "set bounds of w to {(item 2 of argv) as integer, (item 3 of argv) as integer, (item 4 of argv) as integer, (item 5 of argv) as integer}", window.id, left, top, right, bottom, changes=True)
