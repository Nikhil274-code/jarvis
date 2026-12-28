"""Fill my details: your name, email, phone, college, LinkedIn and the like, saved once in data/profile.json, and
typed into the matching boxes of any form in front (an internship application, a sign-up page) on "fill my
details". Only empty boxes are filled, password boxes are never touched, and nothing is submitted.

Saving is by voice ("save my LinkedIn as linkedin.com/in/...", "my phone number is 98765 43210") or by editing
data/profile.json. It stays on this Mac. These sentences are handled before memory (jarvis/agent.py), so they
fill the profile rather than becoming a remembered fact.
"""

import json
import re
import threading
import time

from jarvis.config import ROOT
from jarvis.tools.registry import ToolResult, tool

PROFILE_FILE = ROOT / "data" / "profile.json"
_lock = threading.Lock()

# key: (spoken name, how a form labels the box). Order matters: first and last name before full name.
FIELDS = {
    "college_email": ("college email", r"(?:college|university|institut\w*|student|official|\bmu\b)\s*e-?\s?mail"),
    "first_name": ("first name", r"first\s*name|given\s*name|forename"),
    "last_name": ("last name", r"last\s*name|surname|family\s*name"),
    "full_name": ("name", r"\bfull\s*name|\byour\s*name|\bapplicant\s*name|\bcandidate\s*name|^\s*name\b"),
    "email": ("email", r"e-?\s?mail"),
    "phone": ("phone number", r"phone|mobile|contact\s*(?:no|number)|whatsapp"),
    "college": ("college", r"college|university|institut|school"),
    "degree": ("degree", r"degree|programme|program\b|course|major|specialization"),
    "grad_year": ("graduation year", r"graduat|passing\s*year|year\s*of\s*passing|batch"),
    "city": ("city", r"\bcity\b|current\s*location|^\s*location"),
    "linkedin": ("LinkedIn", r"linked\s*in"),
    "github": ("GitHub", r"git\s*hub"),
    "website": ("portfolio", r"portfolio|website|personal\s*site"),
}
SPOKEN = {
    "first name": "first_name", "last name": "last_name", "surname": "last_name", "full name": "full_name",
    "name": "full_name", "college email": "college_email", "student email": "college_email", "email": "email", "email address": "email", "e-mail": "email", "phone": "phone",
    "phone number": "phone", "mobile": "phone", "mobile number": "phone", "number": "phone", "college": "college",
    "university": "college", "college name": "college", "degree": "degree", "course": "degree", "program": "degree",
    "graduation year": "grad_year", "batch": "grad_year", "city": "city", "linkedin": "linkedin",
    "linkedin profile": "linkedin", "linked in": "linkedin", "github": "github", "git hub": "github",
    "portfolio": "website", "website": "website",
}
_KEYS = "|".join(sorted(map(re.escape, SPOKEN), key=len, reverse=True))
# Without "save ... as", only words that can't mean anything else: "my program is crashing" or "my phone is at
# 20%" are not profile details.
BARE = ("full name", "first name", "last name", "surname", "college email", "student email", "email", "email address", "e-mail", "phone number",
        "mobile number", "linkedin", "linkedin profile", "linked in", "github", "git hub", "college", "college name",
        "university", "graduation year")
_BARE_KEYS = "|".join(sorted(map(re.escape, BARE), key=len, reverse=True))
SET_RE = re.compile(rf"^(?:(?:hey )?jarvis,? )?(?:please )?(?:(?:save|set|update|change|put) my (?P<k1>{_KEYS})"
                    rf"(?: in my profile)? (?:as|to|is)[:,]? |(?:for (?:forms|my profile),? )?my (?P<k2>{_BARE_KEYS}) is[:,]? )"
                    r"(?P<value>.+?)[.!]?$", re.I)
VALID = {
    "email": lambda v: re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v, re.I),
    "college_email": lambda v: re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", v, re.I),
    "phone": lambda v: len(re.sub(r"\D", "", v)) >= 8,
    "linkedin": lambda v: "linkedin" in v.lower(),
    "github": lambda v: "github" in v.lower(),
    "website": lambda v: "." in v and " " not in v,
    "grad_year": lambda v: re.fullmatch(r"(?:19|20)\d\d", v),
}
NAME_KEYS = ("full_name", "first_name", "last_name")
def is_detail(text: str) -> bool:
    """A sentence that saves or reads profile details: kept out of the logs."""
    from jarvis.tools import snippets
    return bool(SHOW_RE.match(text.strip()) or SET_RE.match(text.strip()) or snippets.is_snippet(text))


SHOW_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:what(?:'s| is) in |read |show me )(?:my )?(?:form )?profile\??$", re.I)


def load() -> dict:
    try:
        data = json.loads(PROFILE_FILE.read_text())
        return {k: v for k, v in data.items() if k in FIELDS and isinstance(v, str) and v.strip()}
    except FileNotFoundError:
        return {}


def _save(profile: dict):
    PROFILE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = PROFILE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({k: profile.get(k, "") for k in FIELDS}, indent=1, ensure_ascii=False))
    tmp.replace(PROFILE_FILE)


def _clean(key: str, value: str) -> str:
    from jarvis.form_mode import dictation
    value = value.strip().strip("\"'")
    if key in ("email", "college_email"):
        return dictation(value).replace(" ", "")
    if key == "phone":
        return re.sub(r"[^\d+]", "", value)
    if key in ("linkedin", "github", "website"):
        return dictation(re.sub(r"\s+dot\s+", ".", value, flags=re.I)).replace(" slash ", "/").replace(" ", "")
    return value[0].upper() + value[1:] if value else value


def handle_command(user_text: str) -> str | None:
    """Saves a profile detail the user said, or reads the profile; None if the sentence is neither."""
    text = user_text.strip()
    if SHOW_RE.match(text):
        profile = load()
        if not profile:
            return "Your form profile is empty. Say, for example, save my email as, and then the address."
        return "Your form profile: " + "; ".join(f"{FIELDS[k][0]} {v}" for k, v in profile.items()) + "."
    m = SET_RE.match(text)
    if not m:
        return None
    key = SPOKEN[(m["k1"] or m["k2"]).lower()]
    value = _clean(key, m["value"])
    if len(value) < 2 or (key in VALID and not VALID[key](value)) or (
            key in NAME_KEYS + ("college",) and (len(value.split()) > 6 or re.search(r"[?\d]", value))):
        return None
    with _lock:
        profile = load()
        profile[key] = value
        if key == "full_name" and " " in value:  # a full name fills the separate first and last boxes too
            first, _, last = value.partition(" ")
            profile.setdefault("first_name", first)
            profile.setdefault("last_name", last)
        _save(profile)
    print(f"[profile] saved {key}")  # never the value
    return f"Saved your {FIELDS[key][0]} as {value}."


# A college form (the page title or address says so) gets the college email in a plain "Email" box;
# anything else, internship applications included, gets the personal one.
COLLEGE_FORM_RE = re.compile(r"masters\s*union|mastersunion|\bmu\b|college|universit|campus|student|semester|attendance|"
                             r"enrol|admission|faculty|\bexams?\b|\.edu\b|\.ac\.in\b", re.I)


def _form_context(ui_control, app: str) -> str:
    """The front window's title and, in a browser, the page address."""
    _, app_element = ui_control._app(app)
    window = ui_control._get(app_element, "AXFocusedWindow") or ui_control._get(app_element, "AXMainWindow")
    parts, stack, seen = [], [(window, 0)] if window is not None else [], 0
    for attribute in ("AXTitle", "AXDocument"):
        value = ui_control._get(window, attribute) if window is not None else None
        if isinstance(value, str):
            parts.append(value)
    while stack and seen < 400:
        element, depth = stack.pop()
        seen += 1
        if ui_control._get(element, "AXRole") == "AXWebArea":
            url = ui_control._get(element, "AXURL")
            parts += [str(url or ""), str(ui_control._get(element, "AXTitle") or "")]
            break
        if depth < 8:
            stack.extend((c, depth + 1) for c in reversed(ui_control._get(element, "AXChildren") or []))
    return " ".join(parts)


def _key_for(label: str) -> str | None:
    for key, (_, pattern) in FIELDS.items():
        if re.search(pattern, label, re.I):
            return key
    return None


@tool("fill_my_details", "Fill the form in front with the user's saved details (name, email, phone, college, "
                         "LinkedIn...). Only empty boxes; never submits. For 'fill my details', 'fill this form with "
                         "my info'. For ONE of them, in its box or at the cursor ('fill in my number', 'put my email there'), pass detail. "
                         "They are saved already: never ask for a value or make one up. A value the user says out loud is type_text.",
      {"detail": {"type": "string", "enum": list(FIELDS), "description": "the one detail asked for; left out for the whole form"},
       "app": {"type": "string", "description": "the app the user named, if any"}}, [], action=True, direct=True, needs_accessibility=True,
      confirm=lambda a: "Fill in your details?")  # asked only if the rules say so; they don't (2026-12-12)
def fill_my_details(detail: str = "", app: str = ""):
    if detail.strip():
        return type_saved_detail(detail, app)
    from jarvis.tools import ui_control
    from jarvis.tools.apps import send_text
    profile = load()
    if not profile:
        return ("Your form profile is empty. Say, for example, save my email as, and then the address. "
                "Or fill in data slash profile dot json in the Jarvis folder.")
    if "full_name" not in profile and profile.get("first_name"):
        profile["full_name"] = f"{profile['first_name']} {profile.get('last_name', '')}".strip()
    app, fields = ui_control.text_fields()
    college_form = bool(COLLEGE_FORM_RE.search(_form_context(ui_control, app)))
    both = bool(profile.get("email") and profile.get("college_email"))
    if college_form and profile.get("college_email") and not both:
        profile["email"] = profile["college_email"]
    filled, missing, unsure, already = [], [], [], 0
    _pending_email.clear()
    _filled_boxes.clear()
    for label, element in fields:
        key = _key_for(label)
        if key is None or ui_control.is_secure(element):
            continue
        value = ui_control._get(element, "AXValue")
        if isinstance(value, str) and value.strip():
            already += 1
            continue  # already filled in
        if key == "college_email" and key not in profile:
            key = "email"
        if key == "email" and both:
            # Two emails saved: the user picks ("which email do you want", 2026-12-12); the box waits.
            _pending_email.update(element=element)
            continue
        if key not in profile:
            missing.append(FIELDS[key][0])
            continue
        _cursor_in(element)
        send_text(profile[key])
        _filled_boxes[key] = element
        if not _shows(element, profile[key]):
            unsure.append(FIELDS[key][0])
            continue
        filled.append("college email" if key == "email" and college_form and profile.get("college_email")
                      else FIELDS[key][0])
    _form.update(at=time.time(), last=None, undo=[])
    if not filled and not missing and not unsure and not _pending_email:
        return f"I can't find boxes for your details in {app}'s window."
    names = list(dict.fromkeys(filled))
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""
    said = (f"Filled {len(names)} box{'es' * (len(names) != 1)}: {listed}." if names
            else "Those boxes are already filled." if already else "I didn't fill anything.")
    if unsure:
        said += f" Check {', '.join(dict.fromkeys(unsure))}: I couldn't confirm {'it' if len(set(unsure)) == 1 else 'them'}."
    if missing:
        said += f" Not in your profile: {', '.join(dict.fromkeys(missing))}."
    if _pending_email:
        return said + " Which email, personal or college?"
    return said + " Check it and tell me to submit."


def saved() -> str:
    """The names of the details that are saved, for the model: never what they are."""
    return ", ".join(FIELDS[k][0] for k in FIELDS if k in load())


def asked_for(request: str) -> bool:
    """Whether the request speaks of a saved detail as the user's own: "my phone number"."""
    have = load()
    return any(SPOKEN[m.lower()] in have for m in re.findall(rf"\bmy (?:own )?({_KEYS})\b", request, re.I))


def _named(detail: str) -> str | None:
    """The profile key for a detail as the model or the user names it."""
    said = " ".join(re.findall(r"[a-z-]+", detail.lower().replace("_", " ")))
    return next((k for k in FIELDS if k.replace("_", " ") == said), None) or SPOKEN.get(said)


# What a model writes for a detail it can't see: "[Your Phone Number]", "<phone number>", "my phone number".
STAND_IN_RE = re.compile(r"\s*(?:[\[<]+\s*(?:(?:insert|enter)\s+)?(?:(?:your|my|the user['\u2019]?s?|user['\u2019]?s?)\s+)?(?P<a>[\w -]+?)(?:\s+here)?\s*[\]>]+|"
                         r"(?:your|my|the user['\u2019]?s|user['\u2019]?s)\s+(?P<b>[\w -]+?))[\s.]*", re.I)


def stand_in(text: str) -> str | None:
    """The detail a text only stands in for. It is never what the user wants in the box: 19 characters went into a form where a phone
    number belonged (2026-12-26)."""
    m = STAND_IN_RE.fullmatch(text or "")
    return _named(m["a"] or m["b"]) if m else None


def type_saved_detail(detail: str, app: str = ""):
    """One detail, in its own box or where the cursor is."""
    from jarvis import landing
    from jarvis.tools import apps, ui_control
    key = _named(detail)
    if key is None:
        raise LookupError(f"I don't keep a {detail} in your profile.")
    name, value = FIELDS[key][0], load().get(key)
    if not value:
        raise LookupError(f"Your {name} isn't in your profile. Say, my {name} is, and then the {name}.")
    wanted = apps.to_front(app) if app.strip() else apps._front_app_name()
    wanted = {"Visual Studio Code": "VS Code"}.get(wanted, wanted)  # as the front app is named
    now = landing.focused()
    boxes = [el for label, el in _form_boxes() if _key_for(label) == key]
    box = next((el for el in boxes if el == now), None)
    if box is None and boxes:
        empty = [el for el in boxes if not _value(el).strip()]
        if len(empty) > 1:
            raise LookupError(f"There's more than one {name} box. Click into the one you mean and ask again.")
        box = empty[0] if empty else boxes[0]
    if box is not None:
        if landing.same(_value(box), value):
            return f"Your {name} is already in there."
        if _value(box).strip():
            raise LookupError(f"The {name} box already has something else in it. Say clear the box first.")
        _cursor_in(box)
    elif now is None:
        # Never blind: the user had gone back to another app, and the number went wherever its cursor was (2026-12-27).
        raise LookupError(f"I can't see a text box in {apps._front_app_name()}, so I haven't typed your {name}. Click into the box and ask again.")
    else:
        if ui_control.is_secure(now):
            raise PermissionError("That's a password box; I'll leave it alone.")
        address_bar = apps._front_app_name() in apps.BROWSERS and not _in_page(now)
        if address_bar or (ui_control._get(now, "AXRole") or "") not in ui_control.TEXT_ROLES:
            raise LookupError(f"I can't find a {name} box, and the cursor isn't in a text box on the page. Click into it and ask again.")
        if label := ui_control._field_label(now):  # a box with a name of its own is for something else
            raise LookupError(f"The cursor is in {label.strip(' *:')}, and I can't find a {name} box, so I haven't typed it.")
    if (front := apps._front_app_name()) != wanted:
        raise LookupError(f"{front} came to the front, so I haven't typed your {name}.")
    result = apps.type_text(value)
    if box is not None:
        _filled_boxes[key] = box
        _form.update(at=time.time())
    if result.status == "verified":
        result.text = f"Typed your {name}."
    return result


_pending_email: dict = {}  # the email box left for the user to choose personal or college
# Editing the form after "fill my details": change, remove, undo, on any box in the form (the user found filled
# boxes couldn't be changed, then couldn't be emptied, 2026-12-12). Every edit is read back from the box, so
# "Changed." is only said when the box really changed.
_filled_boxes: dict = {}   # profile key -> the box Jarvis filled
_form = {"at": 0.0, "last": None, "undo": []}  # when the form was last touched; last box edited; (box, old text)
FORM_MINUTES = 20          # edits are understood this long after the last fill or edit


def can_change() -> bool:
    return bool(_filled_boxes or _pending_email) and time.time() - _form["at"] < FORM_MINUTES * 60


def _in_page(element) -> bool:
    """Inside a web page's content, not the browser's own address or search bar."""
    from jarvis.tools import ui_control
    for _ in range(40):
        element = ui_control._get(element, "AXParent")
        if element is None:
            return False
        if ui_control._get(element, "AXRole") == "AXWebArea":
            return True
    return False


def _form_boxes() -> list:
    """[(label, box)] of the form in front. In a browser, only boxes in the page: "clear everything" once
    emptied Safari's address bar (2026-12-12)."""
    from jarvis.tools import ui_control
    _, fields = ui_control.text_fields()
    fields = [(label, el) for label, el in fields if not ui_control.is_secure(el)
              and ui_control._get(el, "AXSubrole") != "AXSearchField"]
    page = [(label, el) for label, el in fields if _in_page(el)]
    return page if page else fields


def _value(element) -> str:
    from jarvis.tools import ui_control
    value = ui_control._get(element, "AXValue")
    return value if isinstance(value, str) else ""


def _cursor_in(element):
    """Puts the cursor in this box, and raises if it is certainly in another one: the next keys would land there."""
    from jarvis import landing
    from jarvis.tools import ui_control
    ui_control._ax().AXUIElementSetAttributeValue(element, "AXFocused", True)
    for _ in range(10):
        time.sleep(0.05)
        now = landing.here()
        if now is None or now.element == element or now.frame == landing._frame(element):
            return
    raise RuntimeError("The cursor didn't go into that box, so I typed nothing.")


def _shows(element, text: str) -> bool:
    from jarvis import landing
    for _ in range(12):
        if landing.same(_value(element), text):
            return True
        time.sleep(0.05)
    return False


def _write(element, text: str):
    """Puts text in the box in place of what's there, and checks it took."""
    from jarvis.tools import ui_control
    from jarvis.tools.apps import press_keys, send_text
    ax = ui_control._ax()
    _cursor_in(element)
    if _value(element):
        press_keys("cmd+a")  # in a focused text box this selects only the box's text
        time.sleep(0.1)
        press_keys("delete")
        time.sleep(0.1)
        if _value(element):  # some boxes ignore select-all: empty it directly
            ax.AXUIElementSetAttributeValue(element, "AXValue", "")
            time.sleep(0.1)
    if text:
        send_text(text)
        time.sleep(0.2)
    now = _value(element)
    if now.strip() != text.strip() and not (text and now.replace(" ", "") == text.replace(" ", "")):
        raise RuntimeError("The box didn't take it" + (": it isn't empty." if not text else "."))


def _box(field: str):
    """(profile key or None, label to say, box) for a spoken field: a box Jarvis filled, else any box in the form
    whose label matches, so boxes the user filled and custom questions work too."""
    from jarvis.tools import ui_control
    spoken = re.sub(r"^(?:the |my |that |this )+|(?: (?:box|field|section|one|address|id))+$", "",
                    field.strip().lower()).strip()
    # A known name exactly, or a short one; "name test name and the phone" once matched the name box.
    key = SPOKEN.get(spoken) or (_key_for(spoken) if len(spoken.split()) <= 3 else None)
    if key in _filled_boxes:
        box = _filled_boxes[key]
        if ui_control._get(box, "AXRole"):  # still on screen
            return key, FIELDS[key][0], box
    for label, element in _form_boxes():
        if (key and _key_for(label) == key) or (spoken and spoken in label.lower()):
            return key, (FIELDS[key][0] if key else label.strip(" *:")), element
    raise LookupError(f"I can't find a {spoken or field} box in this form.")


def _edit(key, label, box, text):
    _form["undo"].append((box, _value(box), label))
    _write(box, text)
    _form.update(at=time.time(), last=(key, label, box))
    if key:
        _filled_boxes[key] = box


def _value_for(key, value: str) -> str:
    """'my college email' / 'my number' -> the saved detail; otherwise what was said, cleaned for the box."""
    saved = load()
    v = value.strip().strip(" .").lower()
    v = re.sub(r"^(?:the |my )", "", v)
    named = SPOKEN.get(re.sub(r"(?: one)$", "", v))
    if named and saved.get(named) and (key is None or key in (named, "email", "college_email") or v != value):
        return saved[named]
    return _clean(key, value) if key else value.strip().strip("\"'")


@tool("change_detail", "Internal: change a box in the form just filled: 'change the phone number to 98...', "
                       "'the name should be ...', 'put ... in the city box', 'change it to ...'. field: the box's "
                       "name ('it' = the last one changed); value: the new text.",
      {"field": {"type": "string"}, "value": {"type": "string"}}, ["field", "value"], direct=True,
      needs_accessibility=True)
def change_detail(field: str, value: str) -> str:
    if re.fullmatch(r"\s*(?:it|that|this)\s*", field, re.I):
        if not _form["last"]:
            raise LookupError("I haven't changed a box yet. Say which one, like change the phone to ...")
        key, label, box = _form["last"]
    else:
        key, label, box = _box(field)
    if key in ("email", "college_email") and re.fullmatch(
            r"(?:the |my )?(?:personal|normal|gmail|other|college|student|university|uni|official)(?: one| email| mail| id)?",
            value.strip(" ."), re.I):
        return choose_email(value)
    _edit(key, label, box, _value_for(key, value))
    print(f"[profile] changed the {label} box")  # never the value
    return f"Changed the {label}."


@tool("clear_detail", "Internal: empty boxes in the form just filled: 'remove the email', 'clear email and phone', "
                      "'remove it', 'clear everything'. fields: box names joined by commas, 'it' for the last one "
                      "changed, or 'all'.", {"fields": {"type": "string"}}, ["fields"], direct=True,
      needs_accessibility=True)
def clear_detail(fields: str) -> str:
    wanted = [f.strip() for f in re.split(r",|\band\b|&", fields) if f.strip()]
    if any(re.fullmatch(r"(?:all|everything|all of (?:it|them)|(?:the )?(?:whole )?form|(?:all )?(?:the )?(?:boxes|fields)|"
                        r"(?:everything |all |what )?(?:that )?(?:you |jarvis )?(?:filled|typed|wrote|put)(?: in)?|(?:all )?(?:my )?details)", w, re.I)
           for w in wanted):
        if any(re.search(r"\b(?:filled|typed|wrote|put|details)\b", w, re.I) for w in wanted):
            boxes = [(k, FIELDS[k][0], b) for k, b in _filled_boxes.items()]  # only what Jarvis filled
        else:  # "clear everything" / "clear the form": every box with text in it
            boxes = [(_key_for(label), label.strip(" *:"), el) for label, el in _form_boxes() if _value(el).strip()]
        if not boxes:
            raise LookupError("There's nothing to clear in this form.")
    else:
        boxes = []
        for w in wanted:
            if re.fullmatch(r"it|that|this", w, re.I):
                if not _form["last"]:
                    raise LookupError("Say which box to clear, like remove the email.")
                boxes.append(_form["last"])
            else:
                boxes.append(_box(w))
    done = []
    for key, label, box in boxes:
        _edit(key, label, box, "")
        _filled_boxes.pop(key, None)
        done.append(label)
    print(f"[profile] cleared {len(done)} box(es)")
    if len(done) > 3:
        return f"Cleared all {len(done)} boxes."
    return "Cleared " + (done[0] if len(done) == 1 else ", ".join(done[:-1]) + " and " + done[-1]) + "."


@tool("undo_detail", "Internal: undo the last change to a form box: 'undo that', 'put it back'.", direct=True,
      needs_accessibility=True)
def undo_detail() -> str:
    if not _form["undo"]:
        raise LookupError("There's no form change to undo.")
    box, old, label = _form["undo"].pop()
    _write(box, old)
    _form["at"] = time.time()
    return f"Put the {label} back."


def pending_email() -> bool:
    return bool(_pending_email)


@tool("choose_email", "Internal: the user's answer to 'which email, personal or college?' after filling a form. "
                      "which: personal or college.", {"which": {"type": "string"}}, ["which"], direct=True,
      needs_accessibility=True)
def choose_email(which: str) -> str:
    key = "college_email" if re.search(r"college|student|uni|official|edu", which, re.I) else "email"
    address = load().get(key)
    if not address:
        raise LookupError(f"You haven't saved a {'college' if key == 'college_email' else 'personal'} email.")
    element = _pending_email.get("element") or _filled_boxes.get("email") or _filled_boxes.get("college_email")
    if element is None:
        element = _box("email")[2]
    _edit("email", "email", element, address)
    _pending_email.clear()
    print(f"[profile] filled the {key.replace('_', ' ')}")  # never the address
    return f"Filled your {'college' if key == 'college_email' else 'personal'} email. Check it and tell me to submit."


SUBMIT_LABELS = ("Submit", "Submit application", "Apply", "Send", "Sign up", "Register", "Continue", "Next", "Save")


@tool("submit_form", "Press the form's submit button (Submit, Apply, Send, Sign up, Register, Continue, Next) in the "
                     "app in front: 'submit it', 'submit the form'.", action=True, direct=True, needs_accessibility=True,
      confirm=lambda a: "Submit the form?")  # asked only where a direct action is: after "no, ..." or for somebody else's words
def submit_form():
    from jarvis.tools import ui_control
    for label in SUBMIT_LABELS:
        try:
            _, found, element = ui_control._find(label)
        except LookupError:
            continue
        if err := ui_control._ax().AXUIElementPerformAction(element, "AXPress"):  # a slow page answers late: it may have gone all the same
            print(f"[form] pressing {found}: error {err}")
            return ToolResult(f"I pressed {found}, but couldn't see whether it went through.", status="unconfirmed")
        return f"Submitted ({found})."
    raise LookupError("I can't find a submit button in the window in front.")
