"""Did typed text land? The box with the cursor is read before and after, and the two are compared.

  landed   the words are in the box
  part     only some of them went in
  changed  something else went in: a digit, a word or a letter isn't what was said
  missing  the box didn't change at all, and it's one the Mac reads reliably
  unknown  the box can't be read, or may report old text

Only "missing" is called a failure. A box that stays the same proves nothing in Chrome-based apps (they can report old
text) or in a Terminal (a password prompt shows nothing), so those are "unknown". Password boxes are never read, and
what a box holds is never logged or kept.

The safeguards every path that types, sends or deletes goes through are here too: the same box as before (moved), the
words the whole of the box before it is sent (clear_to_send) or taken out (take_out), and what is known after Return (press_return).
"""

import re
import time
import unicodedata
from dataclasses import dataclass

WAIT = 1.0  # seconds the box gets to show the text; a box that shows it at once costs no wait


@dataclass
class Spot:
    element: object = None
    value: str | None = None  # None: can't be read
    start: int | None = None  # the selection, in UTF-16 units as macOS counts
    length: int = 0
    reliable: bool = False


def _read(element) -> tuple[str | None, int | None, int]:
    from jarvis.tools import ui_control
    value = ui_control._get(element, "AXValue")
    if not isinstance(value, str):
        return None, None, 0
    AS = ui_control._ax()
    chosen = ui_control._get(element, "AXSelectedTextRange")
    ok, place = AS.AXValueGetValue(chosen, AS.kAXValueCFRangeType, None) if chosen is not None else (False, None)
    return (value, int(place[0]), int(place[1])) if ok else (value, None, 0)


def _focused():
    """Where the keys go: the whole Mac's focus first, so Spotlight over an app counts as Spotlight."""
    from jarvis.tools import ui_control
    AS = ui_control._ax()
    _, front = ui_control._app()  # Chrome names the box in its page only once it was asked for its pages
    anywhere = AS.AXUIElementCreateSystemWide()
    AS.AXUIElementSetMessagingTimeout(anywhere, 1.0)
    while True:
        element = ui_control._get(anywhere, "AXFocusedUIElement") or ui_control._get(front, "AXFocusedUIElement")
        if ui_control._get(element, "AXRole") in ui_control.TEXT_ROLES or not ui_control.page_building(front):
            return element
        time.sleep(0.1)


def focused():
    """The box the keys go to, or None."""
    return _focused()


def changed(spot: Spot, wait: float = WAIT) -> bool:
    """Whether the box is seen to hold something else than it did."""
    end = time.monotonic() + wait
    while (value := _read(spot.element)[0]) == spot.value and time.monotonic() < end:
        time.sleep(0.05)
    return value is not None and value != spot.value


def emptied(element, wait: float = WAIT) -> bool | None:
    """Whether the box is empty now. None when that can't be told: it can't be read, or may report old text."""
    end = time.monotonic() + wait
    while (value := _read(element)[0]):
        if time.monotonic() >= end:
            return False if _reliable(element) else None
        time.sleep(0.05)
    return None if value is None else True


def _reliable(element) -> bool:
    from jarvis.tools import ui_control
    AS = ui_control._ax()
    err, names = AS.AXUIElementCopyAttributeNames(element, None)
    if err != 0 or any(str(n).startswith("Chrome") for n in names or []):
        return False
    err, settable = AS.AXUIElementIsAttributeSettable(element, "AXValue", None)
    return err == 0 and bool(settable)


def look() -> Spot:
    """The box the cursor is in now. Never raises: not being able to look must not stop the typing."""
    from jarvis.tools import ui_control
    try:
        element = _focused()
        if element is None or ui_control.is_secure(element):
            return Spot()
        value, start, length = _read(element)
        return Spot(element, value, start, length, value is not None and _reliable(element))
    except Exception as e:
        print(f"[landing] can't read the box: {type(e).__name__}: {e}")
        return Spot()


def _cut(text: str, start: int, length: int) -> tuple[str, str]:
    raw = text.encode("utf-16-le")
    return raw[:start * 2].decode("utf-16-le", "ignore"), raw[(start + length) * 2:].decode("utf-16-le", "ignore")


def _plain(text: str) -> str:
    """Without what apps change by themselves: spaces and indents, smart quotes, dashes."""
    text = re.sub("[\u2018\u2019]", "'", re.sub("[\u201c\u201d]", '"', text))
    return re.sub(r"\s+", "", re.sub("[\u2013\u2014]|--", "-", text).replace("\u2026", "..."))


CODE_RE = re.compile(r"[{}\[\]<>=;|\\_`]|\w\(")


def _word(shown: str, said: str, exact: bool) -> bool:
    """One word as typed against the same word as shown. Only what apps do to plain words by themselves is let through: a
    capital, an accent, two letters swapped back. Anything with a digit or a symbol in it must be the same."""
    if shown == said:
        return True
    bare = [w.strip("'\".,!?;:()-") for w in (shown, said)]
    if exact or not all(w.isalpha() for w in bare) or shown.lower().replace(bare[0].lower(), "", 1) != said.lower().replace(bare[1].lower(), "", 1):
        return False
    a, b = ("".join(c for c in unicodedata.normalize("NFD", w.lower()) if not unicodedata.combining(c)) for w in bare)
    if a == b:
        return True
    wrong = [i for i in range(min(len(a), len(b))) if a[i] != b[i]]  # "recieved" -> "received"
    return (len(a) == len(b) > 5 and len(wrong) == 2 and wrong[1] == wrong[0] + 1 and a[wrong[0]] == b[wrong[1]] and a[wrong[1]] == b[wrong[0]]
            and said.islower())


def same(shown: str, said: str) -> bool:
    """Whether the words shown are the words said, whatever the spaces, quotes and dashes look like."""
    return _plain(shown) == _plain(said) or whole(shown, said)


def whole(shown: str, said: str) -> bool:
    """Word for word the same and nothing else: what a message has to be before it goes out. "now here" is not "nowhere"."""
    words = [re.sub("[\u2018\u2019]", "'", re.sub("[\u201c\u201d]", '"', re.sub("\\s[\u2013\u2014]\\s|\\s--?\\s", " - ", t))).replace("\u2026", "...").split()
             for t in (shown, said)]
    return len(words[0]) == len(words[1]) and all(_word(a, b, bool(CODE_RE.search(said))) for a, b in zip(*words))


def count(text: str, inside: str) -> int:
    """How often the text stands in there as whole words: 1000 is not in 10000, nor b12 in b123."""
    letters = _plain(text)
    if not letters:
        return 0
    before = r"(?<![\w@])(?<!\d[.,])" if re.match(r"\w", letters) else ""
    after = r"(?![\w@])(?![.,]\d)" if re.search(r"\w$", letters) else ""
    spaced = re.sub("[\u2018\u2019]", "'", re.sub("[\u201c\u201d]", '"', inside)).replace("\u2026", "...")
    spaced = re.sub("[\u2013\u2014]|--", "-", spaced)
    return len(re.findall(before + r"\s*".join(map(re.escape, letters)) + after, spaced))


def went_in(spot: Spot, after: str) -> str | None:
    """What is in the box now that wasn't before; None when the rest of it changed too."""
    if spot.start is not None:
        head, tail = _cut(spot.value, spot.start, spot.length)
        if after.startswith(head) and after.endswith(tail) and len(after) >= len(head) + len(tail):
            return after[len(head):len(after) - len(tail)]
    if after.startswith(spot.value):
        return after[len(spot.value):]
    return None


def judge(spot: Spot, after: str | None, text: str) -> str:
    if spot.value is None or after is None:
        return "unknown"
    wanted = _plain(text)
    if not wanted:
        return "landed" if after != spot.value else "unknown"
    if after == spot.value:
        head, tail = _cut(spot.value, spot.start or 0, spot.length)
        chosen = _plain(spot.value[len(head):len(spot.value) - len(tail)])
        # The same words typed over themselves also leave the box as it was.
        return "missing" if spot.reliable and chosen != wanted else "unknown"
    new = went_in(spot, after)
    # An editor closes brackets and quotes by itself, after what was typed.
    if new and (same(new, text) or re.sub(r"[)\]}\"'`>\s]+$", "", new) == re.sub(r"[)\]}\"'`>\s]+$", "", text)):
        return "landed"
    if new is None or not _plain(new):
        return "landed" if count(text, after) > count(text, spot.value) else "unknown"
    if count(text, new):  # in there whole, with something the app added
        return "landed"
    return "part" if wanted.startswith(_plain(new)) or wanted.endswith(_plain(new)) else "changed"


def check(spot: Spot, text: str, wait: float = WAIT) -> tuple[str, str | None]:
    """(one of the four words above, what went in when that's known)."""
    if spot.value is None:
        return "unknown", None
    end = time.monotonic() + wait
    while True:
        try:
            after = _read(spot.element)[0]
        except Exception as e:
            print(f"[landing] can't read the box: {type(e).__name__}: {e}")
            return "unknown", None
        found = judge(spot, after, text)
        if found == "landed" or after is None or time.monotonic() >= end:
            return found, went_in(spot, after) if after is not None else None
        time.sleep(0.05)


def before_cursor(spot: Spot, text: str) -> bool | None:
    """Whether text stands right before the cursor; None when that can't be read. Seeing it there is proof in any box; not
    seeing it is only proof in a box that doesn't show old text."""
    if spot.value is None or spot.start is None or spot.length:
        return None
    there = bool(text) and _cut(spot.value, spot.start, 0)[0].endswith(text)
    return True if there else False if spot.reliable else None


# ---- the same box as before -----------------------------------------------------------------------------------------
def _owner(element) -> int | str | None:
    """Which app the box belongs to."""
    from jarvis.tools import ui_control
    err, pid = ui_control._ax().AXUIElementGetPid(element, None)
    return pid if err == 0 else None


@dataclass
class Place:
    owner: object
    element: object
    frame: object = None
    window: str = ""


def _frame(element):
    from jarvis.tools import ui_control
    return ui_control._get(element, "AXRole"), str(ui_control._get(element, "AXPosition") or "")[-60:]


def _window(element) -> str:
    """The title of the window or page, without counters like "(3)" that change by themselves."""
    from jarvis.tools import ui_control
    title = ui_control._get(ui_control._get(element, "AXWindow"), "AXTitle")
    return re.sub(r"[\W\d_]+", " ", title).strip().lower() if isinstance(title, str) else ""


def here() -> Place | None:
    """Where the keys go now; None when that can't be told."""
    try:
        element = _focused()
        return Place(_owner(element), element, _frame(element), _window(element)) if element is not None else None
    except Exception as e:
        print(f"[landing] can't tell which box has the cursor: {type(e).__name__}")
        return None


def moved(place: Place | None) -> bool:
    """Whether the cursor is certainly somewhere else now. A web page may rebuild its box while you type, so another element
    in the same app, of the same kind and at the same place, is still that box."""
    now = here()
    if place is None or now is None:
        return False
    return now.owner != place.owner or (now.element != place.element and now.frame != place.frame)


# ---- taking words out, and sending ----------------------------------------------------------------------------------
NOT_THERE = "I can't see what I typed right before the cursor, so I haven't deleted anything. Select it and say delete."


def take_out(text: str, press):
    """Backspaces exactly the words Jarvis typed, only when they are seen right before the cursor; else raises."""
    if before_cursor(look(), text) is not True:
        raise LookupError(NOT_THERE)
    press(f'tell application "System Events"\nrepeat {len(text)} times\nkey code 51\nend repeat\nend tell')


@dataclass
class Draft:
    state: str               # "same", "extra" (the words, and others), "changed" or "unreadable"
    value: str | None = None  # the whole box as it was read


def draft(text: str, approved: str | None = None) -> Draft:
    """The whole box against the whole message. approved: other contents the user said yes to, exactly."""
    spot = look()
    value = spot.value
    if value is None:
        return Draft("unreadable")
    if whole(value, text) or approved is not None and value == approved:
        return Draft("same", value)
    said, shown = text.split(), value.split()
    if any(whole(" ".join(shown[i:i + len(said)]), text) for i in range(len(shown) - len(said) + 1)) or count(text, value) and len(said) == 1:
        return Draft("extra", value)
    return Draft("changed" if spot.reliable else "unreadable", value if spot.reliable else None)


EXTRA = "There's other text in the box too. Send all of it?"
MOVED_AWAY = "You've moved to another box, so I haven't sent it."


def clear_to_send(text: str, place: Place | None, ask) -> tuple[bool, str, str | None]:
    """(may Return be pressed, what to say if not, the exact contents it may be pressed on). Every path that sends with Return comes
    through here. Nothing is ever deleted to make it fit; ask(question) -> bool decides about anything that isn't just the message."""
    if moved(place):
        return False, MOVED_AWAY, None
    now = here()
    if place and now and place.window and now.window and place.window != now.window and not ask("The window has changed since I typed that. Send it here?"):
        return False, "Okay, not sent.", None
    found = draft(text)
    if found.state == "changed":
        return False, "What's in the box isn't what you said, so I haven't sent it. Check it and press Return.", None
    if found.state != "same":
        if not ask(EXTRA if found.state == "extra" else "I can't see what's in that box. Send it anyway?"):
            return False, "Okay, I've left it as it is. Nothing is sent.", None
        if moved(place):
            return False, MOVED_AWAY, None
        if found.value is not None and draft(text, found.value).value != found.value:  # the yes was for what was there then
            return False, "The text changed while you answered, so I haven't sent it.", None
    return True, "", found.value


def press_return(text: str, press, wait: float = 2.0, expect: str | None = None) -> str:
    """Return, then what is known: "left" (the words went out of the box), "still" (they are still in it) or "unknown". None of
    them proves that anyone received it."""
    spot = look()
    seen = spot.value is not None and (same(spot.value, text) or count(text, spot.value) > 0)
    if expect is not None and spot.value != expect:
        raise LookupError("The text changed just now, so I haven't sent it.")
    press("return")
    if not seen:
        return "unknown"
    end = time.monotonic() + wait
    while True:
        try:
            value = _read(spot.element)[0]
        except Exception:
            return "unknown"
        if value is None:
            return "unknown"
        if not count(text, value) and not same(value, text):
            return "left"
        if time.monotonic() >= end:
            return "still" if spot.reliable else "unknown"
        time.sleep(0.05)
