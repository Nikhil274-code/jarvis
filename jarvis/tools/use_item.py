"""Acting on something found a moment ago. The model says which (an id from jarvis/things.py) and what to do; the link
or file opened is the stored one."""

from pathlib import Path
from urllib.parse import urlparse

from jarvis import things
from jarvis.tools.registry import run_cmd, tool

ACTIONS = ("open", "read", "show_in_finder", "note")  # read: the agent hands a file to read_found or read_file


def _browser(app: str) -> str:
    """The user's searches stay in Safari unless they name another browser for this one."""
    from jarvis.tools.apps import installed_app
    return installed_app(app) if app.strip() else "Safari"


@tool("use_item", "Act on one thing from the lists found lately, by its id: the third result, that article, the cheaper one, "
                  "the PDF. action: open (the usual one), read (only a file, when asked what it says), show_in_finder (only when asked where a file is or for its folder) or note (save it to the user's notes). app: only a browser "
                  "or app the user named for this one.",
      {"item": {"type": "string", "description": "the id from the list, e.g. A3. Asked for a number the list doesn't have, give that number anyway, e.g. A9: the user is then told"},
       "action": {"type": "string", "enum": list(ACTIONS)}, "app": {"type": "string"}},
      ["item"], action=True, direct=True, confirm=lambda a: f"Open {things.get(a['item']).title}?")
def use_item(item: str, action: str = "open", app: str = "") -> str:
    thing = things.get(item)
    if action not in ACTIONS:
        raise ValueError("I can open it, show it in Finder or add it to your notes.")
    if action == "note":
        from jarvis.tools import notes
        where = thing.url or thing.path
        if any(where in n["text"] for n in notes._all()):
            return "It's already in your notes."
        notes.note_to_self(f"{thing.title}{f' ({thing.detail})' if thing.detail else ''} {where}")
        return "Noted."
    if thing.path:
        path = Path(thing.path)
        if not path.exists():
            raise FileNotFoundError(f"{path.name} isn't there any more.")
        run_cmd(["open", "-R", str(path)] if action == "show_in_finder" else
                ["open", *(["-a", _browser(app)] if app.strip() else []), str(path)])
    elif action == "show_in_finder":
        raise ValueError("That's a web page, not a file.")
    elif urlparse(thing.url).scheme not in ("http", "https"):
        raise ValueError("That link isn't a web page, so I left it.")
    else:
        run_cmd(["open", "-a", _browser(app), thing.url])
    return f"Opened {thing.title}."
