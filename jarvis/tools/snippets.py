"""Voice snippets (the user, 2026-12-11): "save my roll number as ID20260001", then "type my roll number" types it
at the cursor. Saved form-profile details (jarvis/tools/profile.py) count too: "type my college email".

Like profile details, these sentences are handled before memory and the model (jarvis/agent.py), so the saved
text never reaches the log, the history or the model: the log shows only the snippet's name.
"""

import json
import re
import threading

from jarvis.config import ROOT
from jarvis.tools.registry import tool

SNIPPETS_FILE = ROOT / "data" / "snippets.json"
_lock = threading.Lock()

_NAME = r"(?P<name>[a-z][\w '-]{1,30}?)"
SAVE_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:please )?(?:save|store|keep) (?:my |the )?" + _NAME +
                     r" (?:as|is)[:,]? (?P<value>.+?)\.?$", re.I)
TYPE_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:please |can you |could you )?(?:type|paste|put|enter|fill in|write) "
                     r"(?:in )?(?:my |the )" + _NAME + r"(?: here| in| in there| there| for me)?\.?$", re.I)
LIST_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:what|which) snippets do i have\??$|^(?:list|show) my snippets\.?$", re.I)
DELETE_RE = re.compile(r"^(?:(?:hey )?jarvis,? )?(?:delete|remove|forget) (?:my |the )?" + _NAME + r" snippet\.?$", re.I)
# "save this as report.pdf", "save my tabs as research": other tools' sentences, not snippets.
SKIP_WORDS = ("profile", "workspace", "tabs", "tab", "work", "file", "files", "screenshot", "notes", "note", "progress",
              "game", "this", "it", "that", "page", "document", "doc", "image", "photo", "pdf", "song", "playlist",
              "routine", "window", "windows", "code", "project", "folder", "draft", "contact", "price")


def load() -> dict[str, str]:
    try:
        return json.loads(SNIPPETS_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def _save(snippets: dict[str, str]):
    SNIPPETS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SNIPPETS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(snippets, indent=1, ensure_ascii=False))
    tmp.replace(SNIPPETS_FILE)


def _key(name: str) -> str:
    name = re.sub(r"\b(?:no|num)\b\.?", "number", name.lower())
    return " ".join(re.findall(r"[a-z0-9]+", name))


def find(name: str) -> tuple[str, str] | None:
    """(spoken name, text) for a saved snippet or profile detail; close names count ("roll no" -> roll number)."""
    import difflib
    from jarvis.tools import profile
    wanted = _key(name)
    found = {k: v for k, v in load().items()}
    for spoken, field in profile.SPOKEN.items():
        if (value := profile.load().get(field)) and spoken not in found:
            found[spoken] = value
    if wanted in found:
        return wanted, found[wanted]
    close = difflib.get_close_matches(wanted, list(found), n=1, cutoff=0.8)
    return (close[0], found[close[0]]) if close else None


def is_snippet(text: str) -> bool:
    """A sentence that saves a snippet: kept out of the logs."""
    m = SAVE_RE.match(text.strip())
    return bool(m) and _key(m["name"]) not in SKIP_WORDS  # "save my code as x.py" skipped; "my test code" isn't


def _type(text: str) -> str:
    """What to say if it isn't certain the text landed, else ""."""
    from jarvis.tools import apps
    try:
        result = apps.type_text(text)
    except RuntimeError as e:
        return str(e)
    return "" if result.status == "verified" else result.text


def handle_command(user_text: str) -> str | None:
    """Saves, types or lists snippets; None if the sentence is none of these (or names no saved snippet)."""
    text = user_text.strip()
    if LIST_RE.match(text):
        names = list(load())
        if not names:
            return "You have no snippets yet. Say, for example, save my roll number as, and then the number."
        return f"You have {len(names)} snippet{'s' * (len(names) != 1)}: {', '.join(names)}."
    if is_snippet(text):
        m = SAVE_RE.match(text)
        name, value = _key(m["name"]), m["value"].strip().strip("\"'")
        if not value:
            return None
        with _lock:
            snippets = load()
            snippets[name] = value
            _save(snippets)
        print(f"[snippets] saved {name}")  # never the value
        return "Saved."
    if m := TYPE_RE.match(text):
        hit = find(m["name"])
        if not hit:
            return None  # "type my essay" isn't a snippet: normal typing handles it
        name, value = hit
        problem = _type(value)
        print(f"[snippets] typed {name}")
        return problem or f"Typed your {name}."
    return None


def _delete_question(a: dict) -> str:
    name = _key(a.get("name", ""))
    if name not in load():
        raise LookupError(f"I don't have a snippet called {name}.")
    return f"Delete your {name} snippet?"


@tool("delete_snippet", "Delete a saved snippet: 'delete my roll number snippet'. name: the snippet's name.",
      {"name": {"type": "string"}}, ["name"], action=True, confirm=_delete_question, direct=True)
def delete_snippet(name: str) -> str:
    name = _key(name)
    with _lock:
        snippets = load()
        if name not in snippets:
            raise LookupError(f"I don't have a snippet called {name}.")
        del snippets[name]
        _save(snippets)
    return f"Deleted your {name} snippet."
