"""What each app on this Mac can do, learned from its menu bar.

When Jarvis opens an app (or finds one in front), it reads the app's menus in the background with its own
Accessibility permission and keeps them in data/app_menus/<app>.json. Every menu item is something `click`
can press ("Chat > New Chat", "File > New Window"). With a request about an app, the menu items whose words
match the request go to the model, so "start a new group in WhatsApp" can find "Chat > New Group" without a tool
written for it. Apps are never opened just to read their menus.
"""

import json
import re
import threading
import time

from jarvis.config import ROOT

FOLDER = ROOT / "data" / "app_menus"
REFRESH_DAYS = 7
MAX_SHOWN = 8
SKIP = re.compile(r"^(?:Window|Help)\b|> (?:Services|Hide|Show All|Bring All to Front|Minimi[sz]e|Zoom|Enter Full Screen)\b"
                  r"|Open Recent >", re.I)
WORD_RE = re.compile(r"[a-z]+")
COMMON = set("file edit view window help the a an and or of to in on for with new open close show hide actually".split())
_busy: set[str] = set()


def _path(app: str):
    return FOLDER / f"{re.sub(r'[^A-Za-z0-9 ._-]', '', app).strip() or 'app'}.json"


def cached(app: str) -> list[str]:
    try:
        return json.loads(_path(app).read_text())["items"]
    except (OSError, ValueError, KeyError):
        return []


def fresh(app: str) -> bool:
    try:
        return time.time() - json.loads(_path(app).read_text())["read"] < REFRESH_DAYS * 86400
    except (OSError, ValueError, KeyError):
        return False


def read_now(app: str = "") -> tuple[str, list[str]]:
    """(app name, menu item paths) of a running app, or of the one in front. Needs Accessibility."""
    from jarvis.tools.ui_control import _app, _menu_items
    name, element = _app(app)
    items = [label for label, role, _ in _menu_items(element) if role == "AXMenuItem" and not SKIP.search(label)]
    return name, list(dict.fromkeys(items))


def save(app: str, items: list[str]):
    FOLDER.mkdir(parents=True, exist_ok=True)
    _path(app).write_text(json.dumps({"app": app, "read": time.time(), "items": items}, ensure_ascii=False, indent=0))


def learn_later(app: str = "", delay: float = 3.0):
    """Reads an app's menus on a background thread, after it has had time to start; quietly skipped without
    Accessibility or when the menus were read this week."""
    def run():
        time.sleep(delay)
        try:
            from jarvis.permissions import accessibility_granted
            if not accessibility_granted():
                return
            name, items = read_now(app)
            if items and not fresh(name):
                save(name, items)
                print(f"[apps] learned {len(items)} menu items of {name}")
        except Exception as e:  # learning is a bonus; a failure changes nothing
            print(f"[apps] couldn't read the menus of {app or 'the front app'}: {e}")
        finally:
            _busy.discard(app)
    if app in _busy or (app and fresh(app)):
        return
    _busy.add(app)
    threading.Thread(target=run, name="learn-menus", daemon=True).start()


def matching(app: str, request: str, items: list[str] | None = None) -> list[str]:
    """Menu items whose own words appear in the request, best first. A word that many items share ("chat" in
    WhatsApp) counts for little, so "mute this chat" finds Mute, not every chat item."""
    wanted = {w for w in WORD_RE.findall(request.lower()) if w not in COMMON and len(w) > 2}
    items = items if items is not None else cached(app)
    if not wanted or not items:
        return []
    words_of = {item: {w for w in WORD_RE.findall(item.split(">")[-1].lower()) if w not in COMMON} for item in items}
    share = {}
    for ws in words_of.values():
        for w in ws:
            share[w] = share.get(w, 0) + 1
    scored = []
    for item, ws in words_of.items():
        score = sum(1 / share[w] for w in ws for x in wanted if w == x or (len(x) > 3 and (w.startswith(x) or x.startswith(w))))
        if score:
            scored.append((score, item))
    if not scored:
        return []
    best = max(score for score, _ in scored)
    return [item for score, item in sorted(scored, key=lambda p: (-p[0], len(p[1]))) if score >= best / 2][:MAX_SHOWN]


def _only_an_app(item: str, request: str) -> bool:
    """ "And Notes too" names the app Notes, not the menu item Maths Notes."""
    from jarvis.tools.apps import _find_app
    said, own = set(WORD_RE.findall(request.lower())), set(WORD_RE.findall(item.split(">")[-1].lower())) - COMMON
    if own <= said:
        return False
    try:
        return all(_find_app(w).lower() == w for w in own & said)
    except (LookupError, ValueError):
        return False


def note(request: str, app: str) -> str:
    """Prompt lines naming the app's menu items that fit the request; "" when none do."""
    found = [item for item in matching(app, request) if not _only_an_app(item, request)]
    if not found:
        return ""
    return (f"Menu items {app} has that may fit (press one with click, target exactly as written, app "
            f"\"{app}\"): " + "; ".join(found))
