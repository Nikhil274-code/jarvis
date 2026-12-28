"""WhatsApp chats by voice, in three steps the user drives:

    "open my chat with Priya"      finds the chat with WhatsApp's own search and opens it
    "type this message: on my way" puts the text in that chat's message box, unsent, and reads it back
    "send now"                     sends it

Chats are found by typing the name into WhatsApp's search box and pressing the matching result, so it
works for anyone you've chatted with, and for groups, without Contacts on the Mac. To make sure the
message can't land in the wrong chat, the name in the chat's header is checked before typing and again
before sending. When several chats match ("Advik" and "Advik Sethi"), the exact name wins; otherwise
Jarvis asks which one. Needs Accessibility (Jarvis presses WhatsApp's own buttons).
"""

import difflib
import json
import re
import subprocess
import time
from pathlib import Path

from jarvis.config import ROOT
from jarvis import journal, landing
from jarvis.tools import ui_control
from jarvis.tools.apps import send_text
from jarvis.tools.registry import ToolResult, osascript, run_cmd, tool

BUNDLE_ID = "net.whatsapp.WhatsApp"
CHAT_MINUTES = 10            # "type ..." goes to the chat opened within this long
MAX_NODES = 3000
RESULTS_WAIT_SECONDS = 1.2   # WhatsApp fills in search results a moment after typing
CLOSE_MATCH = 0.75           # how alike a heard name and a chat's name must be ("Advit" for "Advik")
_chat: dict = {}             # {"name", "opened", "draft"}: the chat Jarvis last opened
_sent: list[dict] = []       # {"name", "text", "at"}: messages Jarvis sent, newest last (for "delete that message")
TWICE_SECONDS = 60  # the same words to the same chat within this are a repeat, not a second message
# Names of chats Jarvis has opened (chat names only, never messages): for misheard names ("a jar" for
# "Kabir") and as spelling hints for speech-to-text.
KNOWN_PATH = ROOT / "data" / "whatsapp_chats.json"
NAME_MATCH = 0.65
LIKELY_MATCH = 0.5           # how alike a heard name and a known chat must be to use the known one
NOT_NAMES = {"jarvis", "you", "me", "him", "her", "them", "it"}
SAID_MATCH = 0.6            # a span of the request's own words must be this close to a known chat
COMMON_WORDS = {"send", "it", "to", "a", "the", "saying", "say", "tell", "ask", "message", "him", "her", "hi", "hello"}
TOOLS_WITH_NAMES = frozenset({"open_chat", "message_chat", "call_chat", "send_file_chat", "catch_up_chat"})


# ---- WhatsApp's window, read through Accessibility ---------------------------------------------------

def _app_element():
    from AppKit import NSRunningApplication
    apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID)
    if not apps:
        raise LookupError("WhatsApp isn't open.")
    AS = ui_control._ax()
    element = AS.AXUIElementCreateApplication(apps[0].processIdentifier())
    AS.AXUIElementSetMessagingTimeout(element, 1.0)
    AS.AXUIElementSetAttributeValue(element, "AXManualAccessibility", True)
    return element


def _elements() -> list:
    """Every element of WhatsApp's main window, top of the tree first."""
    app = _app_element()
    # The biggest standard window, not the "focused" one: WhatsApp keeps a hidden 500x500 window that it
    # sometimes reports as focused, and then the search box and Chats button weren't found (2026-12-11).
    windows = [w for w in ui_control._get(app, "AXWindows") or []
               if ui_control._get(w, "AXSubrole") in (None, "AXStandardWindow")]
    window = max(windows, key=lambda w: _frame(w)[2] * _frame(w)[3], default=None) \
        or ui_control._get(app, "AXFocusedWindow") or ui_control._get(app, "AXMainWindow")
    if window is None:
        raise LookupError("WhatsApp has no window open.")
    out, stack = [], [window]
    while stack and len(out) < MAX_NODES:
        element = stack.pop()
        out.append(element)
        stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    return out


def _frame(element) -> tuple[float, float, float, float]:
    AS = ui_control._ax()
    try:
        _, pos = AS.AXValueGetValue(ui_control._get(element, "AXPosition"), AS.kAXValueCGPointType, None)
        _, size = AS.AXValueGetValue(ui_control._get(element, "AXSize"), AS.kAXValueCGSizeType, None)
        return pos.x, pos.y, size.width, size.height
    except Exception:
        return 0.0, 0.0, 0.0, 0.0


def _is(element, role: str) -> bool:
    return role in (ui_control._get(element, "AXRole"), ui_control._get(element, "AXSubrole"))


def _search_field(elements):
    field = next((e for e in elements if _is(e, "AXSearchField")), None)
    if field is None:
        raise LookupError("I can't find WhatsApp's search box. Is the chat list showing?")
    return field


def _header_buttons(elements, field) -> list[tuple[float, str, object]]:
    """(left, label, element) of the labelled buttons in the open chat's header, left to right: the chat's
    name, then the video call, voice call and menu buttons."""
    fx, fy, fw, _ = _frame(field)
    found = []
    for e in elements:
        if _is(e, "AXButton"):
            x, y, w, h = _frame(e)
            label = ui_control._label(e)
            if label and y + h <= fy and x > fx + fw:
                found.append((x, label, e))
    return sorted(found, key=lambda b: b[0])


def _header(elements, field) -> str:
    """The open chat's name: the leftmost button in the header above the chat. (It used to span the header;
    since WhatsApp put the call buttons there it is only as wide as the name, ~20 points for "Kabir".)"""
    buttons = _header_buttons(elements, field)
    return buttons[0][1] if buttons else ""


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", text.replace("‎", "").lower()).strip()


def _activate():
    """Brings WhatsApp to the front. Its window may be on another Space (or full screen), and switching
    there takes a second or two, so this waits up to 8 s, asking again at 3 s and 6 s."""
    was_there = whatsapp_in_front() and _window_on_screen()
    subprocess.run(["open", "-b", BUNDLE_ID], check=True, timeout=15)
    for i in range(80):
        if i and not was_there and whatsapp_in_front() and _window_on_screen():
            time.sleep(0.4)  # the slide from another desktop ends a moment after the window is in place
            return
        # In front AND its window on the screen: frontmost can be true while its desktop hasn't come up yet, and
        # then reading the screen ("Delete for everyone") sees the other desktop.
        if whatsapp_in_front() and _window_on_screen():
            return
        if i == 30:
            from AppKit import NSApplicationActivateAllWindows, NSRunningApplication
            for app in NSRunningApplication.runningApplicationsWithBundleIdentifier_(BUNDLE_ID):
                app.activateWithOptions_(NSApplicationActivateAllWindows)
        time.sleep(0.1)
        if i == 60:  # still not in front: ask macOS to open it once more
            subprocess.run(["open", "-b", BUNDLE_ID], timeout=15)
    raise RuntimeError("WhatsApp didn't come to the front.")


def _window_on_screen() -> bool:
    """WhatsApp's main window is on this screen. Not just listed as on screen: while macOS slides over from
    another desktop it is listed with x = -1492, and a press then is dropped (2026-12-11: every failed open came
    right after a desktop switch, every press on a window already in place worked)."""
    from AppKit import NSScreen
    from Quartz import CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListOptionOnScreenOnly
    width = NSScreen.mainScreen().frame().size.width
    for w in CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID) or []:
        bounds = w.get("kCGWindowBounds") or {}
        if "WhatsApp" in str(w.get("kCGWindowOwnerName", "")) and w.get("kCGWindowLayer") == 0 \
                and bounds.get("Height", 0) > 200 and -20 < bounds.get("X", -9999) < width - 100:
            return True
    return False


def _escape():
    from jarvis import synthetic
    synthetic.mark()
    osascript('tell application "System Events" to key code 53')


def _results(field) -> list[tuple[str, float, object]]:
    """(label, top, element) of the result rows under the search box."""
    fx, fy, fw, fh = _frame(field)
    elements = _elements()
    # WhatsApp 2.26 keeps the chat list behind the search results, hidden but still listed: its "Kabir" row sat
    # above the real result and was pressed instead, and nothing opened (2026-12-11 live test). Real results come
    # under the first section heading ("Chats", "Contacts"...) below the search box.
    heading_y = min((_frame(e)[1] for e in elements
                     if (text := ui_control._label(e) or ui_control._get(e, "AXValue")) and isinstance(text, str)
                     and _norm(text) in ("chats", "contacts", "groups in common", "messages")
                     and _frame(e)[1] > fy + fh and _frame(e)[0] < fx + fw and not _is(e, "AXButton")), default=None)
    rows = []
    for e in elements:
        if _is(e, "AXButton") and (label := ui_control._label(e)):
            x, y, w, _ = _frame(e)
            if y > fy + fh and x < fx + fw and w > fw and (heading_y is None or y > heading_y):
                # "Kabir, 2 unread messages" is Kabir: with the count, it wasn't the exact name and two chats fit.
                label = re.sub(r",? \d+ unread (?:messages?|chats?).*$", "", label.replace("‎", "").strip(), flags=re.I)
                rows.append((label, y, e))
    return rows


def _show_chats():
    """Switches WhatsApp to its Chats section. In Calls (or Updates, Communities...) the search box searches
    that section, and pressing a result doesn't open a chat."""
    elements = _elements()
    field = next((e for e in elements if _is(e, "AXSearchField")), None)
    left = _frame(field)[0] if field is not None else 400
    for e in elements:
        x, _, w, _ = _frame(e)
        text = ui_control._label(e) or ui_control._get(e, "AXValue")
        if isinstance(text, str) and x + w <= left and re.match(r"chats?\b", _norm(text)):
            ui_control._ax().AXUIElementPerformAction(e, "AXPress")
            time.sleep(0.4)
            return
    print("[whatsapp] couldn't find the Chats section button; searching where WhatsApp is")


def _search(name: str):
    _show_chats()
    field = _search_field(_elements())
    ui_control._ax().AXUIElementPerformAction(field, "AXPress")
    time.sleep(0.2)
    osascript('tell application "System Events" to keystroke "a" using command down')
    send_text(name)
    time.sleep(RESULTS_WAIT_SECONDS)
    return field, _results(field)


def _pick(name: str, rows) -> tuple[str, object] | None:
    """The row for the heard name: an exact name (the top one, WhatsApp's most recent), else the only
    close one. Several different close names -> LookupError asking which."""
    wanted = _norm(name)
    rows = sorted(rows, key=lambda r: r[1])
    exact = [r for r in rows if _norm(r[0]) == wanted]
    if exact:
        return exact[0][0], exact[0][2]

    def alike(a: str, b: str) -> bool:
        return difflib.SequenceMatcher(None, a, b).ratio() >= CLOSE_MATCH

    # A name like the whole chat name ("Advi" for "Advik") beats one that only starts the same
    # ("Advik Sethi's Mom", or a group named "Advik, Kabir...").
    tiers = [[r for r in rows if alike(wanted, _norm(r[0]))],
             [r for r in rows if _norm(r[0]).startswith(wanted + " ")
              or alike(wanted, " ".join(_norm(r[0]).split()[:len(wanted.split())]))]]
    for near in tiers:
        names = list(dict.fromkeys(r[0] for r in near))
        if len(names) == 1:
            return near[0][0], near[0][2]
        if len(names) > 1:
            raise LookupError(f"I found {' or '.join(names[:4])}. Say the full name.")
    return None


def _opened(label: str, field, seconds: float) -> bool:
    for _ in range(int(seconds / 0.1)):
        if _norm(_header(_elements(), field)) == _norm(label):
            return True
        time.sleep(0.1)
    return False


def _open_from_list(name: str) -> str | None:
    """Opens the chat straight from WhatsApp's chat list, with the search box empty: WhatsApp 2.26 ignores
    presses and clicks on search results (2026-12-11). Only an exact name, so "Kabir" never opens a group
    whose name starts with Kabir. None when the chat isn't in the list on screen."""
    _show_chats()
    field = _search_field(_elements())
    if _box_text(field).strip():
        ui_control._ax().AXUIElementPerformAction(field, "AXPress")
        time.sleep(0.2)
        osascript('tell application "System Events" to keystroke "a" using command down')
        osascript('tell application "System Events" to key code 51')
        time.sleep(0.5)
    rows = [r for r in _results(field) if _norm(r[0]) == _norm(name)]
    if not rows:
        return None
    label, y, row = min(rows, key=lambda r: r[1])
    ui_control._ax().AXUIElementPerformAction(row, "AXPress")
    if _opened(label, field, 1.0):
        print(f"[whatsapp] opened {label!r} from the chat list (press)")
        return label
    from jarvis.tools import screen
    _activate()
    x, y, w, h = _frame(row)
    screen.click_point(x + w * 0.75, y + h / 2)
    if _opened(label, field, 1.5):
        print(f"[whatsapp] opened {label!r} from the chat list (click)")
        return label
    elements = _elements()
    print(f"[whatsapp] {label!r} is in the chat list but neither a press nor a click opened it; "
          f"{len(elements)} elements read (limit {MAX_NODES}); header buttons seen: "
          f"{[(round(x), lab[:20]) for x, lab, _ in _header_buttons(elements, field)][:6]}; field at {_frame(field)}; "
          f"named header anywhere: {[_frame(e) for e in _everything(30000) if ui_control._get(e, 'AXIdentifier') == 'NavigationBar_HeaderViewButton'][:2]}")
    return None


def _open(name: str) -> str:
    """Opens the chat from the chat list, else searches WhatsApp for it, presses it, and returns its name once
    its header shows it."""
    _activate()
    if label := _open_from_list(name):
        return label
    field, rows = _search(name)
    found = _pick(name, rows)
    if found is None and len(_norm(name)) > 3:
        # Speech-to-text may have misspelt it ("Advi" for "Advik"): search the first letters instead.
        field, rows = _search(_norm(name)[:3])
        found = _pick(name, rows)
    if found is None:
        _escape()
        raise LookupError(f"I couldn't find a chat called {name} in WhatsApp.")
    label, row = found
    ui_control._ax().AXUIElementPerformAction(row, "AXPress")
    time.sleep(0.5)
    if _norm(_header(_elements(), field)) != _norm(label):
        # WhatsApp 2.26 ignores both an Accessibility press and a synthetic click on a search result
        # (2026-12-11 live test), but takes the keyboard: arrow down from the search box to this row, counted
        # by its place among the results so it can't land on a group with the same name, then Return.
        place = sorted(r[1] for r in rows).index(_frame(row)[1]) if _frame(row)[1] in [r[1] for r in rows] else 0
        from jarvis import synthetic
        synthetic.mark()
        osascript(f'tell application "System Events"\nrepeat {place + 1} times\nkey code 125\ndelay 0.05\n'
                  f'end repeat\nkey code 36\nend tell')
        print(f"[whatsapp] press ignored; arrowed down {place + 1} to result {place + 1} and pressed Return")
    for i in range(30):
        time.sleep(0.1)
        if _norm(_header(_elements(), field)) == _norm(label):
            return label
        if i == 6:
            # WhatsApp 2.26 ignores an accessibility press on a search result (2026-12-11 live test): click the
            # row itself with the mouse, as the user would. The row is the personal chat _pick chose, not a group.
            from jarvis.tools import screen
            _activate()
            x, y, w, h = _frame(row)
            print(f"[whatsapp] pressing {label!r} didn't open it; clicking the row at {x + w * 0.75:.0f},{y + h / 2:.0f}")
            # The row starts under the sidebar (2026-12-11: a click 200 px in opened Media): click its right part.
            screen.click_point(x + w * 0.75, y + h / 2)
    raise RuntimeError(f"I pressed {label} in WhatsApp, but its chat didn't open.")


def _in_chat() -> bool:
    """WhatsApp is in front and shows the chat Jarvis opened."""
    if not whatsapp_in_front():
        return False
    elements = _elements()
    return _norm(_header(elements, _search_field(elements))) == _norm(_chat["name"])


def _message_box():
    box = next((e for e in _elements() if _is(e, "AXTextArea")), None)
    if box is None:
        raise LookupError("I can't find the message box in WhatsApp.")
    return box


def _box_text(box) -> str:
    value = ui_control._get(box, "AXValue")
    return value if isinstance(value, str) else ""


# ---- state the shortcuts read ------------------------------------------------------------------------

def _frontmost_bundle() -> str:
    from AppKit import NSWorkspace
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    return app.bundleIdentifier() if app else ""


def chat_open() -> bool:
    return bool(_chat) and time.monotonic() - _chat["opened"] < CHAT_MINUTES * 60


def whatsapp_in_front() -> bool:
    # Asked through Accessibility, which is answered live: NSWorkspace's frontmost app can lag behind in
    # Jarvis's worker threads, which have no run loop to receive its updates.
    try:
        from AppKit import NSRunningApplication
        AS = ui_control._ax()
        err, app = AS.AXUIElementCopyAttributeValue(AS.AXUIElementCreateSystemWide(), "AXFocusedApplication", None)
        if err == 0 and app is not None:
            err, pid = AS.AXUIElementGetPid(app, None)
            if err == 0:
                front = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
                return bool(front) and front.bundleIdentifier() == BUNDLE_ID
    except Exception as e:
        print(f"[whatsapp] couldn't ask Accessibility which app is in front: {e}")
    return _frontmost_bundle() == BUNDLE_ID


def draft_waiting() -> bool:
    return chat_open() and bool(_chat.get("draft") or _chat.get("file"))


def _box_has_cursor(box) -> bool:
    focused = ui_control._get(_app_element(), "AXFocusedUIElement")
    return focused is not None and _is(focused, "AXTextArea") and _frame(focused) == _frame(box)


def _focus_box(box):
    """Puts the cursor in the message box. WhatsApp 2.26 ignores Accessibility's focus request and the cursor
    stayed in the search box, so a message went into chat search (2026-12-11 live test): click the box as the
    user would, and never type unless the cursor is really there."""
    ui_control._ax().AXUIElementSetAttributeValue(box, "AXFocused", True)
    time.sleep(0.2)
    if _box_has_cursor(box):
        return
    from jarvis.tools import screen
    _activate()
    x, y, w, h = _frame(box)
    screen.click_point(x + min(w / 2, 150), y + h / 2)
    for _ in range(10):
        time.sleep(0.1)
        if _box_has_cursor(box):
            return
    raise RuntimeError("I couldn't put the cursor in WhatsApp's message box, so I typed nothing.")


_own: dict[str, str] = {}  # chat -> the last draft Jarvis put there
_shown: dict[str, str] = {}  # chat -> the draft the user asked to have changed


def _type_into_chat(message: str):
    box = _message_box()
    waiting = _box_text(box).strip()
    if waiting and not any(landing.whole(waiting, mine) for mine in (_chat.get("draft") or "", _own.get(_chat["name"], ""), _shown.get(_chat["name"], "")) if mine):
        raise LookupError(f"There's already unsent text in your chat with {_chat['name']}, so I haven't touched it. Send or clear it first.")
    _own[_chat["name"]] = message
    _focus_box(box)
    osascript('tell application "System Events" to keystroke "a" using command down')  # replaces an old draft
    send_text(message)
    for _ in range(20):
        if landing.whole(_box_text(box), message):
            return
        time.sleep(0.1)
    raise RuntimeError("WhatsApp's box doesn't show exactly that message, so I haven't sent anything.")


def _adopt_chat_on_screen() -> bool:
    """WhatsApp is in front showing a chat the user opened themself: treat it as the chat Jarvis opened, so
    typing replaces the draft there (and "send now" checks it) instead of adding to it at the cursor."""
    if not whatsapp_in_front():
        return False
    elements = _elements()
    field = next((e for e in elements if _is(e, "AXSearchField")), None)
    label = _header(elements, field) if field is not None else ""
    if not label:
        return False
    _chat.clear()
    _chat.update(name=label, opened=time.monotonic(), draft="", file="")
    return True


RECENT_SENT_SECONDS = 3600


def recent_sent() -> list[dict]:
    """Messages Jarvis sent within the last hour, newest first."""
    return [m for m in reversed(_sent) if time.time() - m["at"] < RECENT_SENT_SECONDS]


def current_draft() -> tuple[str, str] | None:
    """(chat name, text in its message box) when a chat is open in front or Jarvis used one in the last few
    minutes and something is waiting in the box; else None."""
    try:
        if not (chat_open() or whatsapp_in_front()) or not chat_on_screen():
            return None
        text = _box_text(_message_box()).strip()
    except (LookupError, RuntimeError, OSError) as e:
        print(f"[whatsapp] couldn't read the message box: {e}")
        return None
    if text:
        _shown.clear()
        _shown[_chat["name"]] = text
    return (_chat["name"], text) if text else None


def state_note() -> str:
    """One line for the model about WhatsApp right now: the open chat, what's in its message box, and what
    Jarvis sent lately. Empty unless a chat is open in front or Jarvis used one in the last few minutes."""
    try:
        if not (chat_open() or whatsapp_in_front()) or not chat_on_screen():
            return ""
        draft = _box_text(_message_box()).strip()
    except (LookupError, RuntimeError, OSError) as e:
        print(f"[whatsapp] couldn't read the chat for context: {e}")
        return ""
    note = (f"WhatsApp: the chat with {_chat['name']} is open; its message box "
            + (f'holds "{draft}" (unsent).' if draft else "is empty."))
    if sent := [m for m in recent_sent() if m["name"] == _chat["name"]][:3]:
        note += " Jarvis sent here lately: " + "; ".join(
            f'"{m["text"]}" ({int((time.time() - m["at"]) // 60)} min ago)' for m in sent) + "."
    return note + (" Words about \"it\" or \"the message\" mean this draft: to fix, change or rewrite it, call "
                   "type_chat_message with the whole new text; clear_chat_message empties it; send_chat_message sends "
                   "it; delete_sent_message unsends a message Jarvis sent.")


def chat_on_screen() -> bool:
    """A chat is showing in WhatsApp, in front (Jarvis's own or one the user opened)."""
    try:
        return (chat_open() and _in_chat()) or _adopt_chat_on_screen()
    except (LookupError, RuntimeError):
        return False


def known_names() -> list[str]:
    try:
        return json.loads(KNOWN_PATH.read_text())
    except (OSError, ValueError):
        return []


def _remember_name(label: str):
    names = known_names()
    if label and label not in names:
        KNOWN_PATH.parent.mkdir(exist_ok=True)
        KNOWN_PATH.write_text(json.dumps(names + [label], ensure_ascii=False, indent=1))


def likely_name(heard: str, said: str = "") -> str:
    """The known chat a misheard name most likely means ("Jar" or "Kabir Kabir" -> "Kabir"), else the name as
    heard. said: the whole request, whose words are tried when the name itself matches nothing ("send it to a
    jar" reached the model as recipient "Jarvis"). Used before Jarvis asks, so the question names the chat it
    will really use."""
    names = {_norm(n): n for n in known_names()}
    # "Jarvis" is never the recipient (it's the model mishearing "a jar"), so it isn't matched itself.
    not_a_name = _norm(heard) in NOT_NAMES
    found = None if not_a_name else _closest(heard, names)
    # The request's own words only stand in for a name the user didn't say ("Jarvis" for "a jar"): a name they
    # did say, like "Kabir Finance Limited", stays as said, not shortened to the "Kabir" inside it (2026-12-11).
    said_it = bool(said) and all(w in _norm(said).split() for w in _norm(heard).split())
    if found is None and said and not said_it:
        words = _norm(said).split()
        spans = [" ".join(words[i:i + n]) for n in (1, 2) for i in range(len(words) - n + 1)]
        scored = [(difflib.SequenceMatcher(None, span, n).ratio(), names[n]) for span in spans
                  if span not in COMMON_WORDS for n in names]
        if scored and (best := max(scored))[0] >= SAID_MATCH:
            found = best[1]
    if found is None and not_a_name:
        raise LookupError("Who should I send it to?")
    return found or heard


def _closest(heard: str, names: dict) -> str | None:
    wanted = " ".join(dict.fromkeys(_norm(heard).split()))  # "kabir kabir" -> "kabir"
    if not wanted or wanted in names:
        return names.get(wanted)
    scores = sorted(((difflib.SequenceMatcher(None, wanted, n).ratio(), n) for n in names), reverse=True)
    # A person's name that was said is someone else unless it is close: "Rohit" was taken to mean Nakul (2026-12-20).
    enough = NAME_MATCH if heard[:1].isupper() and len(wanted) > 3 else LIKELY_MATCH
    if scores and scores[0][0] >= enough and (len(scores) == 1 or scores[1][0] < scores[0][0] - 0.1):
        return names[scores[0][1]]
    return None


def _start(name: str) -> str:
    label = _open(name.strip())
    _remember_name(label)
    _chat.clear()
    _chat.update(name=label, opened=time.monotonic(), draft="", file="")
    return label


# ---- tools -------------------------------------------------------------------------------------------

@tool("open_chat", "Open someone's chat in WhatsApp, e.g. 'open my chat with Priya', 'open mom's chat'. "
                   "name: the person or group as the user said it.",
      {"name": {"type": "string"}}, ["name"], action=True, needs_accessibility=True,
      confirm=lambda a: f"Open your WhatsApp chat with {a['name']}?", direct=True)
def open_chat(name: str) -> str:
    # "Open WhatsApp" reaches here from the model with the app's own name: open the app, not a chat.
    if re.sub(r"[^a-z]", "", name.lower()) in ("", "whatsapp", "whatsappapp", "app"):
        run_cmd(["open", "-b", BUNDLE_ID])
        return "Opened WhatsApp."
    return f"Opened your chat with {_start(name)}. Tell me what to type."


QUESTION_START_RE = re.compile(r"^(?:are|is|am|do|does|did|can|could|will|would|should|shall|have|has|what|where|when|"
                               r"why|how|who|which|whose|wanna|u coming|you coming)\b", re.I)


def _punctuate(message: str) -> str:
    """Speech-to-text drops the question mark: "are you free tonight" -> "are you free tonight?"."""
    message = message.strip()
    return message + "?" if message and message[-1].isalnum() and QUESTION_START_RE.match(message) else message


def _message_question(a: dict) -> str:
    message = _punctuate(a["message"]).rstrip(".")
    end = "" if message.endswith(("?", "!")) else "?"  # not "What are you doing??"
    return f"Send {a['name']}: {message}{end}" if a.get("send") else f"Write to {a['name']}: {message}{end}"


def _app_in_front() -> tuple[str, int]:
    """(name, pid) of the app in front, asked of System Events: it answers live in Jarvis's worker threads."""
    front = osascript('tell application "System Events"\nset p to first application process whose frontmost is true\n'
                      'return (name of p) & "|" & (unix id of p)\nend tell')
    name, pid = front.rsplit("|", 1)
    return name, int(pid)


def _return_to(app: tuple[str, int]):
    """Back to the app the user was in before Jarvis went to WhatsApp ("tell Kabir I'll be late" from VS Code)."""
    from AppKit import NSApplicationActivateAllWindows, NSRunningApplication
    if "whatsapp" in app[0].lower():
        return
    if running := NSRunningApplication.runningApplicationWithProcessIdentifier_(app[1]):
        running.activateWithOptions_(NSApplicationActivateAllWindows)
        print(f"[whatsapp] back to {app[0]}")


@tool("message_chat", "Write a WhatsApp message to someone in one go: 'send a message to Kabir saying I'm late', 'tell "
                      "Advik I'll be 10 minutes late', 'let Kabir know the match is at 8', 'ask Kabir if he'll come to "
                      "play' (message: 'Will you come to play?'). send=true when the user wants it sent (send, tell, "
                      "ask, let know): Jarvis asks once and sends it. send=false when they only want it typed or "
                      "written for them to check. People are found in WhatsApp by name; there are no contacts on "
                      "this Mac, so don't ask who they are. name: the person or group; message: the words, written "
                      "as the user would write them to that person.",
      {"name": {"type": "string"}, "message": {"type": "string"}, "send": {"type": "boolean"}}, ["name", "message"],
      needs_accessibility=True, action=True, confirm=_message_question, direct=True)
def message_chat(name: str, message: str, send: bool = False) -> str:
    message = _punctuate(message)
    if not message:
        raise ValueError("The message is empty")
    before = _app_in_front()
    label = _start(name)
    _type_into_chat(message)
    _chat.update(draft=message, opened=time.monotonic())
    if send:
        sent = _send_draft()
        _return_to(before)
        return sent
    return f"I've typed it for {label}: {message.rstrip('.')}. Say send now when you're ready."


@tool("type_chat_message", "Put this text in the open WhatsApp chat's message box, replacing whatever is there, unsent. "
                           "Use it to type, fix or rewrite the draft: pass the whole new text (e.g. the draft with "
                           "a word changed, shortened, made politer, or with a line added).",
      {"message": {"type": "string"}}, ["message"], needs_accessibility=True,
      action=True, confirm=lambda a: f"Type this: {a['message']}?", direct=True)
def type_chat_message(message: str) -> str:
    message = message.strip()
    if not message:
        raise ValueError("The message is empty")
    if not chat_open() and not _adopt_chat_on_screen():
        raise LookupError("Open a chat first. Say, for example, open my chat with Priya.")
    _activate()
    if not _in_chat():
        _open(_chat["name"])  # the user moved to another chat: go back to the one Jarvis opened
    _type_into_chat(message)
    _chat.update(draft=message, file="", opened=time.monotonic())
    return f"I've typed it for {_chat['name']}: {message.rstrip('.')}. Say send now when you're ready."


def _call_button(video: bool):
    """The chat header's video or voice call button: by its label, else by place (WhatsApp shows video,
    then voice, then the menu, right of the chat's name)."""
    elements = _elements()
    buttons = _header_buttons(elements, _search_field(elements))[1:]
    want = re.compile(r"\bvideo\b" if video else r"\b(?:voice|audio)\b|^call$", re.I)
    for _, label, e in buttons:
        if want.search(label):
            return e
    if len(buttons) >= 2:
        print(f"[whatsapp] call buttons unlabelled ({[b[1] for b in buttons]}); using their place")
        return buttons[0 if video else 1][2]
    raise LookupError("I can't find WhatsApp's call buttons in this chat.")


@tool("call_chat", "Call someone on WhatsApp: a voice call, or a video call when the user says video. For "
                   "'call Kabir on WhatsApp', 'WhatsApp call mom', 'video call Advik'. name: the person or group.",
      {"name": {"type": "string"}, "video": {"type": "boolean"}}, ["name"], action=True, needs_accessibility=True,
      confirm=lambda a: f"{'Video call' if a.get('video') else 'Call'} {a['name']} on WhatsApp?", direct=True)
def call_chat(name: str, video: bool = False) -> str:
    label = _start(name)
    ui_control._ax().AXUIElementPerformAction(_call_button(bool(video)), "AXPress")
    return f"{'Video calling' if video else 'Calling'} {label} on WhatsApp."


END_CALL_RE = re.compile(r"\bend(?: call)?\b|hang ?up|\bleave\b|end_?call|EndCall|decline|cancel call", re.I)


def _end_call_button():
    for e in _everything(30000):
        if _is(e, "AXButton") and END_CALL_RE.search(_names(e)):
            return e
    return None


@tool("end_call", "Hang up the WhatsApp call: 'cut the call', 'hang up', 'end the call', 'cut it'.",
      {}, [], action=True, needs_accessibility=True, confirm=lambda a: "End the call?", direct=True)
def end_call() -> str:
    button = None
    for _ in range(30):  # a call just started may take a moment to show its window
        if (button := _end_call_button()) is not None:
            break
        time.sleep(0.1)
    if button is None:
        _describe_controls()
        raise LookupError("I can't find WhatsApp's end call button. Is a call going on?")
    name = _names(button)
    ui_control._ax().AXUIElementPerformAction(button, "AXPress")
    for i in range(20):
        time.sleep(0.1)
        if _end_call_button() is None:
            print(f"[whatsapp] ended the call ({name[:30]})")
            return "Call ended."
        if i == 5:  # the press was ignored: click it, as the user would
            from jarvis.tools import screen
            x, y, w, h = _frame(button)
            screen.click_point(x + w / 2, y + h / 2)
    _describe_controls()
    raise RuntimeError("I pressed end call, but the call is still on. Hang up in WhatsApp.")


@tool("clear_chat_message", "Delete the text waiting in the WhatsApp chat's message box, unsent: 'remove the text', "
                           "'clear the message', 'delete what you typed'.",
      {}, [], action=True, needs_accessibility=True, confirm=lambda a: "Clear the message box?", direct=True)
def clear_chat_message() -> str:
    if not chat_open() and not _adopt_chat_on_screen():
        raise LookupError("There's no WhatsApp chat open.")
    _activate()
    if not _in_chat():
        _open(_chat["name"])
    box = _message_box()
    _focus_box(box)
    osascript('tell application "System Events" to keystroke "a" using command down')
    osascript('tell application "System Events" to key code 51')  # delete
    for _ in range(10):
        if not _box_text(box).strip():
            _chat.update(draft="", opened=time.monotonic())
            return f"Cleared the message box in {_chat['name']}'s chat."
        time.sleep(0.1)
    raise RuntimeError("The text is still in WhatsApp's message box.")


def _pick_sent(text: str = "") -> dict:
    """The message Jarvis sent within the hour that the user means: the newest, or the newest containing text."""
    recent = recent_sent()
    if text.strip():
        wanted = _norm(text)
        recent = [m for m in recent if wanted in _norm(m["text"]) or _norm(m["text"]) in wanted]
    if not recent:
        raise LookupError("I haven't sent a message like that in the last hour, so there's nothing of mine to delete."
                          if text.strip() else "I haven't sent any WhatsApp message in the last hour.")
    return recent[0]


def _delete_question(a: dict) -> str:
    m = _pick_sent(a.get("text", ""))
    return f'Delete "{m["text"].rstrip(".")}" from your chat with {m["name"]}, for everyone?'


def _everything(limit: int = 4000) -> list:
    """Every element of WhatsApp, menus and sheets included (a context menu isn't inside the window)."""
    out, stack = [], [_app_element()]
    while stack and len(out) < limit:
        element = stack.pop()
        out.append(element)
        stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    return out


def _walk(root, limit: int) -> list:
    out, stack = [], [root]
    while stack and len(out) < limit:
        element = stack.pop()
        out.append(element)
        stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    return out


def _popups() -> list:
    """Menus, sheets and dialogs of WhatsApp, searched before the rest: the chat alone can hold thousands of
    elements, so a whole-app search ran out before reaching the "Delete for everyone" sheet."""
    app = _app_element()
    roots = []
    for window in ui_control._get(app, "AXWindows") or []:
        if ui_control._get(window, "AXSubrole") in ("AXDialog", "AXSystemDialog", "AXFloatingWindow"):
            roots.append(window)
        roots += [c for c in ui_control._get(window, "AXChildren") or []
                  if ui_control._get(c, "AXRole") in ("AXSheet", "AXMenu", "AXPopover")]
    roots += [c for c in ui_control._get(app, "AXChildren") or [] if ui_control._get(c, "AXRole") == "AXMenu"]
    found = []
    for root in roots:
        found += _walk(root, 400)
    return found


def _names(e) -> str:
    """Every name WhatsApp gives a control: its label, and its identifier and help text, which some dialogs
    use instead of a title."""
    return " | ".join(str(v) for v in (ui_control._label(e), ui_control._get(e, "AXIdentifier"),
                                       ui_control._get(e, "AXHelp")) if v)


def _press_labelled(pattern: str, roles: tuple, seconds: float = 2.0, popups_only: bool = False):
    """Waits for an element of one of these roles whose label matches, and presses it. popups_only: only menus
    and dialogs, so "Delete" can't be the menu bar's Edit > Delete (pressed instead on 2026-12-11)."""
    rx = re.compile(pattern, re.I)
    for i in range(int(seconds / 0.1)):
        pool = _popups() if i % 5 or popups_only else _popups() + _everything(15000)
        for e in pool:
            if ui_control._get(e, "AXRole") in roles and rx.search(_names(e)):
                ui_control._ax().AXUIElementPerformAction(e, "AXPress")
                return ui_control._label(e) or _names(e)
        time.sleep(0.1)
    # WhatsApp's own button names (not message text), so the next attempt can be fixed from the log.
    shown = [ui_control._label(e) for e in _popups() if ui_control._get(e, "AXRole") in roles and ui_control._label(e)]
    print(f"[whatsapp] no {pattern!r} among {shown[:15]}")
    return None


def _click_on_screen(pattern: str, seconds: float, what: str = "Delete for everyone") -> bool:
    """WhatsApp's "Delete for everyone" pop-up isn't exposed to Accessibility at all (2026-12-10: its window
    listed no dialog and no such button), so it's found the way the user finds it: read off the screen."""
    from jarvis.tools import screen
    for _ in range(int(seconds / 0.5)):
        if (point := screen.find_text_on_screen(pattern)) is not None:
            screen.click_point(*point)
            print(f"[whatsapp] pressed {what}, found on screen at {point[0]:.0f},{point[1]:.0f}")
            time.sleep(0.5)
            if screen.find_text_on_screen(pattern) is None:  # the pop-up closed: it took the click
                return True
        time.sleep(0.5)
    return False


def _press_bin(pane_left: float) -> bool:
    """Presses the bin WhatsApp shows at the bottom of the chat while messages are selected."""
    for _ in range(20):
        elements = _elements()
        if any(_is(e, "AXTextArea") for e in elements):
            # The message box still shows: not selecting yet, and bottom-right is the microphone. Wait.
            time.sleep(0.1)
            continue
        wx, wy, ww, wh = _frame(elements[0])
        bottom = wy + wh
        buttons = [(x, y, e) for e in elements if _is(e, "AXButton")
                   for x, y, w, h in [_frame(e)] if x > pane_left and y > bottom - 120]
        named = [b for b in buttons if re.search(r"delete|trash|bin", _names(b[2]), re.I)]
        if pick := (named or ([max(buttons, key=lambda b: (b[1], b[0]))] if buttons else [])):
            ui_control._ax().AXUIElementPerformAction(pick[0][2], "AXPress")
            print(f"[whatsapp] pressed the bin ({_names(pick[0][2])[:30] or 'unnamed'})")
            return True
        time.sleep(0.1)
    return False


def _leave_select_mode():
    """Escape twice: closes a pop-up, then WhatsApp's "select messages", so the chat is usable again."""
    _escape()
    time.sleep(0.2)
    _escape()


def _describe_controls():
    """After a failed delete, WhatsApp's windows and every button-like control's names go to the log, so the
    next fix can be made from what the real app shows. Control names only: never text from messages."""
    app = _app_element()
    for w in ui_control._get(app, "AXWindows") or []:
        print(f"[whatsapp] window: role {ui_control._get(w, 'AXRole')}, subrole {ui_control._get(w, 'AXSubrole')}, "
              f"{len(ui_control._get(w, 'AXChildren') or [])} children")
    seen = []
    for e in _popups() + _everything(30000):
        role = ui_control._get(e, "AXRole")
        # Short names only: a chat-list button is named after its chat and last message, which stays out of logs.
        if role in ("AXButton", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXSheet", "AXMenu", "AXPopover") \
                and (names := _names(e)) and len(names) <= 40 and (role, names) not in seen:
            seen.append((role, names))
    print(f"[whatsapp] controls on screen: {[f'{r}: {n}' for r, n in seen[:60]]}")


@tool("delete_sent_message", "Delete, for everyone, a WhatsApp message Jarvis sent within the last hour: 'delete that "
                             "message', 'unsend it', 'delete the message I sent Kabir'. text: words from that message "
                             "if the user named one, else empty for the last one sent.",
      {"text": {"type": "string"}}, [], action=True, needs_accessibility=True, confirm=_delete_question, direct=True)
def delete_sent_message(text: str = "") -> str:
    message = _pick_sent(text)
    _activate()  # on screen, so the Delete for everyone pop-up can be found by reading the screen
    if not chat_open() or _chat.get("name") != message["name"] or not _in_chat():
        _start(message["name"])
    elements = _elements()
    field = _search_field(elements)
    fx, _, fw, _ = _frame(field)
    box_y = _frame(_message_box())[1]
    wanted = _norm(message["text"])
    # The bubble's text, lowest on screen = newest (the same words may have been sent before).
    bubbles = []
    for e in elements:
        x, y, w, h = _frame(e)
        if x <= fx + fw or y >= box_y:
            continue
        for attribute in ("AXValue", "AXDescription", "AXTitle"):
            value = ui_control._get(e, attribute)
            # "??" or an emoji has nothing left after _norm: match those as sent.
            if isinstance(value, str) and (wanted in _norm(value) if wanted
                                           else message["text"].strip() in value):
                bubbles.append((y, e))
                break
    if not bubbles:
        raise LookupError(f'I can\'t see "{message["text"]}" in your chat with {message["name"]}, so I deleted nothing.')
    bubble = max(bubbles, key=lambda b: b[0])[1]
    # WhatsApp 2.26 ignores Accessibility's "show menu" (2026-12-11), so right-click the bubble as the user does.
    from jarvis.tools import screen
    _activate()
    x, y, w, h = _frame(bubble)
    screen.click_point(x + w / 2, y + h / 2, right=True)
    time.sleep(0.4)
    if not _press_labelled(r"^\W*delete\W*$", ("AXMenuItem", "AXButton"), 1.0, popups_only=True) \
            and not _click_on_screen(r"^\W*delete\W*$", 2.0, "Delete"):
        _escape()
        raise RuntimeError("That message's menu has no Delete, so I deleted nothing.")
    # WhatsApp 2.26: Delete starts "select messages" (this one ticked) and the choice comes from the bin at the
    # bottom of the chat (2026-12-11, shown by the user). Its bin is the bottom-right button of the chat pane.
    if not _press_bin(fx + fw):
        _leave_select_mode()
        raise RuntimeError("WhatsApp didn't show its bin to delete with, so I deleted nothing.")
    if not _press_labelled(r"(?:delete|remove) for everyone|for everyone|unsend|delete_for_everyone|revoke",
                           ("AXButton", "AXMenuItem", "AXCheckBox", "AXRadioButton", "AXCell", "AXStaticText"), 1.5) \
            and not _click_on_screen(r"^\W*delete for everyone\W*$", 4.0):
        _describe_controls()
        _leave_select_mode()
        raise RuntimeError("WhatsApp didn't offer Delete for everyone, so I deleted nothing.")
    _sent.remove(message)
    return f"Deleted it for everyone in your chat with {message['name']}."


CHECKS_DIR = Path(__file__).resolve().parents[2] / "logs" / "checks"


@tool("check_whatsapp", "Check that Jarvis can find WhatsApp's controls (sections, search, chat header, call buttons, "
                        "message box) without pressing anything, and save a report. For 'check WhatsApp', "
                        "'run a WhatsApp check'.", {}, [], needs_accessibility=True)
def check_whatsapp() -> str:
    """Read-only: looks, presses nothing, types nothing. The report holds WhatsApp's control names and what
    Jarvis made of them, never message text, so a change can be checked against the real app."""
    lines, ok = [], []

    def note(name: str, passed: bool, detail: str = ""):
        ok.append(passed)
        lines.append(f"{'PASS' if passed else 'FAIL'}  {name}{': ' + detail if detail else ''}")

    try:
        _activate()
        note("WhatsApp comes to the front", True)
    except RuntimeError as e:
        note("WhatsApp comes to the front", False, str(e))
    elements = _elements()
    field = next((e for e in elements if _is(e, "AXSearchField")), None)
    note("search box", field is not None)
    left = _frame(field)[0] if field is not None else 400
    sections = [t for e in elements if (t := ui_control._label(e) or ui_control._get(e, "AXValue"))
                and isinstance(t, str) and _frame(e)[0] + _frame(e)[2] <= left and len(t) < 30]
    note("Chats section button", any(re.match(r"chats?\b", _norm(t)) for t in sections), ", ".join(sections[:8]))
    if field is not None:
        buttons = _header_buttons(elements, field)
        labels = [b[1] for b in buttons]
        note("open chat's name in the header", bool(labels), labels[0] if labels else "no chat open")
        note("video call button", any(re.search(r"\bvideo\b", l, re.I) for l in labels[1:]), ", ".join(labels[1:]))
        note("voice call button", any(re.search(r"\b(?:voice|audio)\b|^call$", l, re.I) for l in labels[1:]))
    box = next((e for e in elements if _is(e, "AXTextArea")), None)
    note("message box", box is not None)
    report = (f"WhatsApp check {time.strftime('%Y-%m-%d %H:%M')}: {sum(ok)} of {len(ok)} passed\n"
              + "\n".join(lines) + "\n")
    CHECKS_DIR.mkdir(parents=True, exist_ok=True)
    (CHECKS_DIR / f"whatsapp-{time.strftime('%Y%m%d-%H%M')}.txt").write_text(report)
    print("[whatsapp] " + report.replace("\n", " | "))
    failed = [l[6:].split(":")[0] for l in lines if l.startswith("FAIL")]
    return (f"WhatsApp check: all {len(ok)} passed." if not failed else
            f"WhatsApp check: {len(failed)} of {len(ok)} failed: {', '.join(failed)}. The report is in logs/checks.")


def _copy_file(path: str) -> str:
    """Puts the file on the clipboard (as Finder's Copy does); returns the old clipboard text to put back."""
    from AppKit import NSPasteboard, NSPasteboardTypeString
    from Foundation import NSURL
    board = NSPasteboard.generalPasteboard()
    old = board.stringForType_(NSPasteboardTypeString) or ""
    board.clearContents()
    board.writeObjects_([NSURL.fileURLWithPath_(path)])
    return old


def _file_question(a: dict) -> str:
    return f"Send {_find_file(a['about'], a.get('kind', '')).name} to {a['name']} on WhatsApp?"


def _find_file(about: str, kind: str = ""):
    from jarvis.tools import finder
    hits = finder.search(about, kind)
    if not hits:
        raise LookupError(f"I couldn't find a file about {about}.")
    return hits[0]


@tool("send_file_chat", "Attach a file from the Mac to someone's WhatsApp chat, unsent until the user says send: "
                        "'send the Manufacturing Quality deck to Kabir'. name: the person or group; about: what "
                        "the file is (words in its name or text); kind: pdf, presentation, spreadsheet, image... or empty.",
      {"name": {"type": "string"}, "about": {"type": "string"}, "kind": {"type": "string"}}, ["name", "about"],
      needs_accessibility=True, action=True, confirm=_file_question, direct=True)
def send_file_chat(name: str, about: str, kind: str = "") -> str:
    path = _find_file(about, kind)
    label = _start(name)
    box = _message_box()
    _focus_box(box)
    old = _copy_file(str(path))
    try:
        osascript('tell application "System Events" to keystroke "v" using command down')
        time.sleep(1.5)  # WhatsApp shows the file's preview, with its own Send
    finally:
        if old:
            from AppKit import NSPasteboard, NSPasteboardTypeString
            board = NSPasteboard.generalPasteboard()
            board.clearContents()
            board.setString_forType_(old, NSPasteboardTypeString)
    _chat.update(file=str(path), draft="", opened=time.monotonic())
    return f"I've attached {path.name} for {label}. Say send now when you're ready."


@tool("send_chat_message", "Send the message or file waiting in the open WhatsApp chat's message box.",
      {}, [], action=True, confirm=lambda a: "Send it?", direct=True, needs_accessibility=True)
def send_chat_message() -> str:
    if not draft_waiting():
        raise LookupError("There's nothing typed or attached waiting to send.")
    _activate()
    if _chat.get("file"):
        # The file's preview covers the chat. If it was closed, Return would send whatever is typed in the box of
        # the chat on screen instead, so not while any text is waiting there (Jarvis typed none with the file).
        box = next((e for e in _elements() if _is(e, "AXTextArea")), None)
        if box is not None and _box_text(box).strip():
            raise RuntimeError("There's text waiting in WhatsApp's message box, so I didn't press send. "
                               "Check the chat and send the file yourself.")
        journal.dispatching()
        osascript('tell application "System Events" to key code 36')
        sent = Path(_chat["file"]).name
    else:
        return _send_draft()
    who = _chat["name"]
    _chat.update(draft="", file="", opened=time.monotonic())
    return ToolResult(f"I pressed send on {sent} for {who}. I can't see whether it went.", status="unconfirmed")


def _shown_in_chat(text: str, seconds: float = 2.0) -> bool:
    """Whether the message is now a bubble in the open chat."""
    end = time.monotonic() + seconds
    while True:
        try:
            if any(landing.count(text, line) for line in _chat_lines(_search_field(_elements()))[-6:]):
                return True
        except Exception as e:
            print(f"[whatsapp] can't read the chat: {type(e).__name__}")
            return False
        if time.monotonic() >= end:
            return False
        time.sleep(0.2)


def _send_draft() -> ToolResult:
    """Presses Return in the chat Jarvis opened, only with exactly the text it typed in the box and the cursor there."""
    box = _message_box()
    if not _in_chat():
        raise RuntimeError(f"WhatsApp isn't showing your draft to {_chat['name']} any more, so I didn't send it.")
    if not landing.whole(_box_text(box), _chat["draft"]):
        now, mine = _box_text(box).strip(), _chat["draft"]
        _chat.update(draft=now, opened=time.monotonic())  # asked for again, exactly this is sent
        if not now:
            raise RuntimeError("The message box is empty, so I sent nothing.")
        raise RuntimeError((f"There's other text in the box for {_chat['name']} too, so I haven't sent it. Say send it again to send all of it."
                            if landing.count(mine, now) else f"The message to {_chat['name']} isn't what I typed any more, so I haven't sent it. "
                            "Say send it again to send it as it is."))
    if twice := next((m for m in reversed(_sent) if m["name"] == _chat["name"] and m["text"] == _chat["draft"]
                      and time.time() - m["at"] < TWICE_SECONDS), None):
        raise RuntimeError(f"I already sent exactly that to {twice['name']} a moment ago, so I haven't sent it twice.")
    _focus_box(box)
    if not _in_chat():
        raise RuntimeError(f"The chat changed, so I didn't send your message to {_chat['name']}.")
    if not landing.whole(_box_text(box), _chat["draft"]):
        raise RuntimeError("The text changed just now, so I haven't sent it.")
    journal.dispatching()
    osascript('tell application "System Events" to key code 36')  # Return sends in WhatsApp
    for _ in range(20):
        if not landing.count(_chat["draft"], _box_text(box)):
            break
        time.sleep(0.1)
    else:
        raise journal.NotDone(f"I pressed send, but the message is still in the box for {_chat['name']}.")
    journal.accepted()
    _sent.append({"name": _chat["name"], "text": _chat["draft"], "at": time.time()})
    del _sent[:-20]
    who = _chat["name"]
    text = _chat["draft"]
    _chat.update(draft="", file="", opened=time.monotonic())
    if _shown_in_chat(text):
        return ToolResult(f"Sent to {who}.", status="verified")
    return ToolResult(f"It left the box, but I can't see it in the chat with {who}.", status="unconfirmed")


# ---- catching up on a chat ---------------------------------------------------------------------------

CATCH_UP_CHARS = 5000
UNREAD_RE = re.compile(r"^\d+ unread messages?$", re.I)


def _chat_lines(field) -> list[str]:
    """The text shown in the open chat, top to bottom: senders, messages, times."""
    fx, fy, fw, _ = _frame(field)
    box_y = _frame(_message_box())[1]
    lines = []
    for e in _elements():
        x, y, w, h = _frame(e)
        if x <= fx + fw or not (fy < y < box_y) or _is(e, "AXButton"):
            continue
        for attribute in ("AXValue", "AXDescription"):
            value = ui_control._get(e, attribute)
            if isinstance(value, str) and value.strip() and (not lines or lines[-1] != value.strip()):
                lines.append(" ".join(value.split()))
                break
    return lines


@tool("catch_up_chat", "Catch the user up on a WhatsApp chat or group: what they missed, deadlines, anything aimed "
                       "at them, questions waiting on them. For 'what did I miss in MU UG 30', 'catch me up on the "
                       "DSAI-B group', 'what did Priya say', 'what did he message me'. Not for 'this message', which is on the screen. name: the chat, person or group the user named.",
      {"name": {"type": "string"}}, ["name"], needs_accessibility=True,
      preamble=lambda a: f"Opening {a['name']}.")
def catch_up_chat(name: str) -> str:
    label = _start(name)
    time.sleep(1.0)  # WhatsApp scrolls to the first unread message
    field = _search_field(_elements())
    lines = _chat_lines(field)
    start = next((i for i, l in enumerate(lines) if UNREAD_RE.match(l)), None)
    unread = start is not None
    shown = lines[start + 1:] if unread else lines
    text = "\n".join(shown)[-CATCH_UP_CHARS:]
    if not text.strip():
        return f"Opened {label}, but I couldn't read any messages in it."
    return (f"WhatsApp chat \"{label}\", {'its unread messages' if unread else 'the latest messages on screen'} "
            f"(sender names, then their messages; read by Jarvis):\n{text}\n\n"
            "Answer in at most three short spoken sentences: any deadlines or dates, anything addressed to the "
            "user, and questions waiting for their reply. If nothing matters, say so in one sentence. "
            "Don't read the messages out one by one.")


# ---- sending things to your own phone ----------------------------------------------------------------
# WhatsApp's chat with yourself ("My notes (You)" here; "Message yourself" or "<your name> (You)" on some
# accounts) reaches the phone at once. The yes is the go-ahead: it's sent straight away, to you only.

SELF_SEARCHES = ("My notes", "Message yourself", "(You)")
BROWSERS = {"com.google.Chrome": "Google Chrome", "com.apple.Safari": "Safari"}
_outgoing: dict = {}  # what the yes question was about: {"kind": "text"|"link"|"file", "value", "label"}


def _is_self(label: str) -> bool:
    return "(you)" in label.lower() or _norm(label) in ("message yourself", "you")


def _open_self() -> str:
    _activate()
    from jarvis.tools import profile
    searches = list(SELF_SEARCHES) + ([profile.load()["full_name"]] if profile.load().get("full_name") else [])
    for words in searches:
        field, rows = _search(words)
        mine = [r for r in sorted(rows, key=lambda r: r[1]) if _is_self(r[0])]
        if mine:
            label, _, row = mine[0]
            ui_control._ax().AXUIElementPerformAction(row, "AXPress")
            for _ in range(20):
                time.sleep(0.1)
                if _is_self(_header(_elements(), field)):
                    _chat.clear()
                    _chat.update(name=label, opened=time.monotonic(), draft="", file="")
                    return label
            raise RuntimeError(f"I pressed {label} in WhatsApp, but it didn't open.")
    _escape()
    raise LookupError("I couldn't find your own chat in WhatsApp (the one marked You, like My notes).")


def _selected_text() -> str:
    try:
        element = ui_control.focused_element()
        text = ui_control._get(element, "AXSelectedText") if element is not None else None
        return text.strip() if isinstance(text, str) else ""
    except Exception:
        return ""


def _browser_link() -> tuple[str, str]:
    """(url, page title) of the front browser tab, or ("", "")."""
    bundle = _frontmost_bundle()
    if bundle == "com.google.Chrome":
        out = osascript('tell application "Google Chrome" to return (URL of active tab of front window) & '
                        'linefeed & (title of active tab of front window)')
    elif bundle == "com.apple.Safari":
        out = osascript('tell application "Safari" to return (URL of front document) & linefeed & '
                        '(name of front document)')
    else:
        return "", ""
    url, _, title = out.strip().partition("\n")
    return url.strip(), title.strip()


def _outgoing_for(what: str) -> dict:
    """What "this" is, read before WhatsApp comes to the front: the selected text, else the browser tab, else
    the document in front; or what was named ("my lecture notes", "that file", "the link")."""
    from jarvis.tools import files, finder
    what = (what or "").lower()
    if re.search(r"\bnotes?\b", what):
        from jarvis.lecture import LECTURE_DIR
        notes = sorted(LECTURE_DIR.glob("*.md")) if LECTURE_DIR.exists() else []
        if not notes:
            raise LookupError("There are no lecture notes yet.")
        return {"kind": "file", "value": str(notes[-1]), "label": f"your notes from {notes[-1].stem[16:] or 'the last lecture'}"}
    if re.search(r"\bthat (?:file|one)|found\b", what) and finder.recent():
        path = finder._last["paths"][0]
        return {"kind": "file", "value": str(path), "label": Path(path).name}
    if not re.search(r"\b(?:link|page|url|file|document|pdf|deck)\b", what) and (text := _selected_text()):
        return {"kind": "text", "value": text, "label": "the selected text" if len(text) > 60 else f'"{text}"'}
    if not re.search(r"\b(?:file|document|pdf|deck)\b", what):
        url, title = _browser_link()
        if url.startswith("http"):
            return {"kind": "link", "value": url, "label": f"the link to {title or url}"}
    _, doc, _ = files.front_document()
    if (path := files.file_from_url(doc)) and path.exists():
        return {"kind": "file", "value": str(path), "label": path.name}
    raise LookupError("I can't tell what to send. Select some text, or have the page or file in front.")


def _phone_question(a: dict) -> str:
    _outgoing.clear()
    _outgoing.update(_outgoing_for(a.get("what", "")))
    return f"Send {_outgoing['label']} to your phone?"


@tool("send_to_phone", "Send something to the user's own phone through their WhatsApp chat with themselves: the "
                       "selected text, the open web page's link, the file in front, or the last lecture notes. For "
                       "'send this to my phone', 'send me this link', 'put this on my phone'. what: what the user "
                       "named ('the link', 'this file', 'my lecture notes'), else empty.",
      {"what": {"type": "string"}}, [], action=True, confirm=_phone_question, direct=True, needs_accessibility=True)
def send_to_phone(what: str = "") -> str:
    if not _outgoing:
        _phone_question({"what": what})
    item = dict(_outgoing)
    _outgoing.clear()
    label = _open_self()
    if item["kind"] == "file":
        box = _message_box()
        _focus_box(box)
        old = _copy_file(item["value"])
        try:
            osascript('tell application "System Events" to keystroke "v" using command down')
            time.sleep(1.5)
        finally:
            if old:
                from AppKit import NSPasteboard, NSPasteboardTypeString
                board = NSPasteboard.generalPasteboard()
                board.clearContents()
                board.setString_forType_(old, NSPasteboardTypeString)
    else:
        _type_into_chat(item["value"])
        # (Not checked with a file: its preview covers the header, and it was pasted into this chat just now.)
        if not _is_self(_header(_elements(), _search_field(_elements()))):
            raise RuntimeError("WhatsApp moved away from your own chat, so I didn't send it.")
    journal.dispatching()
    osascript('tell application "System Events" to key code 36')  # Return sends, in the box or the file preview
    _chat.update(draft="", file="", opened=time.monotonic())
    return ToolResult(f"I pressed send on {item['label']} in your own chat. I can't see whether it went.", status="unconfirmed")
