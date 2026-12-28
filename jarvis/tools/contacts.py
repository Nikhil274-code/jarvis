"""Looks up people in Contacts (read-only) so messages and emails can go to a name.

As Jarvis.app this reads Contacts directly (jarvis/apple_data.py); run any other way, macOS refuses
that to a plain script, so it scripts the Contacts app instead."""

import re

from jarvis import apple_data
from jarvis.tools.registry import borrowed_app, osascript, tool

PHONE_RE = re.compile(r"^\+?[\d\s\-().]{7,}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# AppleScript rather than the Contacts framework: macOS refuses framework access to a plain script
# without showing a prompt, while scripting the app uses the Automation permission.
FIND_SCRIPT = """on run argv
set out to ""
tell application "Contacts"
    repeat with p in (every person whose name contains (item 1 of argv))
        set out to out & "P" & tab & (name of p) & linefeed
        repeat with ph in phones of p
            set out to out & "T" & tab & (label of ph as text) & tab & (value of ph) & linefeed
        end repeat
        repeat with em in emails of p
            set out to out & "E" & tab & (value of em) & linefeed
        end repeat
    end repeat
end tell
return out
end run"""


def find_people(name: str) -> list[dict]:
    """[{name, phones: [(label, number)], emails: [address]}] for contacts whose name contains `name`."""
    if apple_data.in_app():
        return apple_data.find_people(name.strip())
    with borrowed_app("Contacts"):
        out = osascript(FIND_SCRIPT, name.strip(), timeout=20)
    people = []
    for line in out.splitlines():
        kind, _, rest = line.partition("\t")
        if kind == "P":
            people.append({"name": rest, "phones": [], "emails": []})
        elif kind == "T" and people:
            label, _, number = rest.partition("\t")
            people[-1]["phones"].append((label, number))
        elif kind == "E" and people:
            people[-1]["emails"].append(rest)
    return people


def _one_person(name: str) -> dict:
    people = find_people(name)
    if not people:
        raise LookupError(f"I couldn't find {name} in your contacts.")
    exact = [p for p in people if p["name"].lower() == name.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(people) > 1:
        raise LookupError(f"Several contacts match {name}: {', '.join(p['name'] for p in people[:5])}. Which one?")
    return people[0]


def resolve_phone(to: str) -> tuple[str, str]:
    """(display name, phone number or iMessage email) for a name, number or email."""
    to = to.strip()
    if PHONE_RE.match(to) or EMAIL_RE.match(to):
        return to, to
    person = _one_person(to)
    # Prefer a mobile number; iMessage also works with an Apple ID email.
    phones = sorted(person["phones"], key=lambda p: 0 if re.search(r"mobile|iphone|cell", p[0], re.I) else 1)
    if phones:
        return person["name"], phones[0][1]
    if person["emails"]:
        return person["name"], person["emails"][0]
    raise LookupError(f"{person['name']} has no phone number or email in your contacts.")


def resolve_email(to: str) -> tuple[str, str]:
    """(display name, email address) for a name or address."""
    to = to.strip()
    if EMAIL_RE.match(to):
        return to, to
    person = _one_person(to)
    if not person["emails"]:
        raise LookupError(f"{person['name']} has no email address in your contacts.")
    return person["name"], person["emails"][0]


ADD_SCRIPT = """on run argv
tell application "Contacts"
    set p to make new person with properties {first name:(item 1 of argv), last name:(item 2 of argv)}
    if (item 3 of argv) is not "" then make new phone at end of phones of p with properties {label:"mobile", value:(item 3 of argv)}
    if (item 4 of argv) is not "" then make new email at end of emails of p with properties {label:"home", value:(item 4 of argv)}
    save
end tell
end run"""


def _confirm_add(a: dict) -> str:
    details = " and ".join(d for d in (a.get("phone", ""), a.get("email", "")) if d)
    if not details:
        raise ValueError("A new contact needs a phone number or an email address.")
    return f"Add {a['name']} to your contacts, with {details}?"


@tool("add_contact", "Save a new contact with a phone number and/or email, e.g. from a circled area.",
      {"name": {"type": "string"}, "phone": {"type": "string"}, "email": {"type": "string"}}, ["name"],
      action=True, confirm=_confirm_add, direct=True)
def add_contact(name: str, phone: str = "", email: str = "") -> str:
    # "Dr. Meera Kapoor": the title isn't her first name.
    name = re.sub(r"^(?:dr|mr|mrs|ms|miss|prof|sir)\.?\s+", "", name.strip(), flags=re.I)
    first, _, last = name.partition(" ")
    if apple_data.in_app():
        apple_data.add_contact(first, last, phone.strip(), email.strip())
    else:
        with borrowed_app("Contacts"):
            osascript(ADD_SCRIPT, first, last, phone.strip(), email.strip(), timeout=20)
    return f"Added {name} to your contacts."
