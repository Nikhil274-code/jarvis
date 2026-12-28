"""Save this page: "remember this page" keeps the page in front (title, address, its text) in
data/saved_pages.json; later, "what was that article about EV batteries?" finds it by its words.

Saving reads the page's text from the browser window (as read_document does) and needs no model, so it's
instant. Nothing is sent anywhere. The search is word matching in code; the model answers from the
best matches and can open one with open_url.
"""

import json
import re
import threading
from datetime import date, datetime

from jarvis.config import ROOT
from jarvis.tools.registry import tool

SAVE_FILE = ROOT / "data" / "saved_pages.json"
TEXT_CHARS = 20000   # kept for searching; the start of the page says what it's about
SNIPPET_CHARS = 400
MAX_HITS = 3
_lock = threading.Lock()
FILLER = set("""a an the and or of in on at for to with about from by is are was were it its this that what which
who how page article site website link saved save remember bookmark i me my you that one thing""".split())


def _load() -> list[dict]:
    try:
        return json.loads(SAVE_FILE.read_text())
    except FileNotFoundError:
        return []


def _save(pages: list[dict]):
    SAVE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = SAVE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(pages, indent=1, ensure_ascii=False))
    tmp.replace(SAVE_FILE)


def _front_page() -> tuple[str, str, str]:
    """(title, url, text) of the page in the front browser window."""
    from jarvis.tools import files
    app, doc, title = files.front_document()
    if app not in files.BROWSERS:
        raise LookupError(f"{app} is in front. Open the page in your browser, then say remember this page.")
    url = doc if doc.startswith(("http://", "https://")) else (files._browser_url(app) if app != "Firefox" else "")
    if not url.startswith(("http://", "https://")):
        raise LookupError(f"I can't tell which page is open in {app}.")
    text = files._web_area_text()
    if len(text) < 200:
        text = files._page_text(url)  # the window didn't expose its text: download the page instead
    return title.strip() or url, url, re.sub(r"\s+", " ", text).strip()


def keep(title: str, url: str, text: str) -> bool:
    """Saves the page; False if that address was already saved (then its text is refreshed)."""
    entry = {"title": title, "url": url, "saved": datetime.now().strftime("%Y-%m-%d %H:%M"), "text": text[:TEXT_CHARS]}
    with _lock:
        pages = _load()
        old = next((p for p in pages if p["url"] == url), None)
        if old:
            old.update(entry)
        else:
            pages.append(entry)
        _save(pages)
    return old is None


@tool("save_page", "Remember the web page open in the browser, to find it later by what it was about. "
                   "For 'remember this page', 'save this article', 'bookmark this'.",
      {}, [], direct=True, needs_accessibility=True)
def save_page() -> str:
    title, url, text = _front_page()
    new = keep(title, url, text)
    return f"Saved {title}." if new else f"I already had {title}; I've updated it."


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in FILLER and len(w) > 1}


def find(about: str) -> list[dict]:
    query = _words(about)
    scored = []
    for n, page in enumerate(_load()):
        title_words, text_words = _words(page["title"]), _words(page["text"])
        # A word in the title counts double: it says what the page is about.
        score = sum(2 if q in title_words else 1 if q in text_words or any(t.startswith(q[:5]) for t in text_words
                                                                          if len(q) >= 4) else 0 for q in query)
        if score:
            scored.append((score, n, page))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    return [p for _, _, p in scored[:MAX_HITS]]


def _when(saved: str) -> str:
    day = datetime.strptime(saved, "%Y-%m-%d %H:%M").date()
    delta = (date.today() - day).days
    return "today" if delta == 0 else "yesterday" if delta == 1 else f"on {day:%A %-d %B}"


@tool("find_saved_page", "Find a web page the user saved earlier, by what it was about, e.g. 'what was that "
                         "article about EV batteries', 'find the page I saved about Prague hotels'. "
                         "about: the topic in a few words.",
      {"about": {"type": "string"}}, ["about"])
def find_saved_page(about: str) -> str:
    if not _load():
        return "You haven't saved any pages yet. Open one and say remember this page."
    hits = find(about)
    if not hits:
        return f"None of your saved pages is about {about}."
    lines = [f"\"{p['title']}\", saved {_when(p['saved'])}, address {p['url']}. It starts: "
             f"{p['text'][:SNIPPET_CHARS]}" for p in hits]
    return ("Saved pages that match (best first; say the title and when it was saved; open_url opens one):\n"
            + "\n".join(lines))
