"""Find a file by describing it: "find the PDF about my car insurance from last month".

Spotlight (mdfind) already indexes the words inside your documents, on this Mac. Jarvis asks it for files
holding all the words, keeps documents, images and media (not code or app files), applies the kind and the
date you said, and reads out the best few. "Open the first one" or "show it in Finder" acts on that list.
Screenshot search (screenshots.py) puts its matches in the same list.
"""

import re
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from jarvis import things
from jarvis.tools.registry import ToolResult, run_cmd, tool

HOME = Path.home()
SAY_AT_MOST = 3
KINDS = {
    "pdf": {".pdf"},
    "word": {".doc", ".docx", ".pages", ".rtf"},
    "document": {".pdf", ".doc", ".docx", ".pages", ".rtf", ".txt", ".odt"},
    "spreadsheet": {".xls", ".xlsx", ".numbers", ".csv"},
    "presentation": {".ppt", ".pptx", ".key"},
    "image": {".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".tiff"},
    "video": {".mp4", ".mov", ".m4v", ".mkv", ".avi"},
    "audio": {".mp3", ".m4a", ".wav", ".aac", ".flac"},
    "archive": {".zip", ".rar", ".7z", ".tar", ".gz"},
}
SPOKEN_KINDS = {"pdfs": "pdf", "pdf": "pdf", "word": "word", "word file": "word", "doc": "word", "docx": "word",
                "document": "document", "documents": "document", "doc file": "word", "letter": "document",
                "excel": "spreadsheet", "excel sheet": "spreadsheet", "sheet": "spreadsheet", "spreadsheet": "spreadsheet",
                "csv": "spreadsheet", "presentation": "presentation", "slides": "presentation", "deck": "presentation",
                "ppt": "presentation", "powerpoint": "presentation", "keynote": "presentation", "image": "image",
                "photo": "image", "picture": "image", "pic": "image", "video": "video", "recording": "video",
                "audio": "audio", "song": "audio", "voice note": "audio", "zip": "archive", "archive": "archive"}
SEARCHED = set().union(*KINDS.values())
SKIP_PARTS = ("/Library/", "/.", "/node_modules/", "/site-packages/", ".app/", "/.venv/", "/venv/", "/Desktop/J/")
FILLER = set("""a an the and or of in on at for to with about from by my me i is was that this which file files
folder thing one some any find search look show get where where's whats what's made got downloaded saved created
wrote sent received had kept""".split())
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
          "november", "december"]
KIND_NAMES = {".pdf": "a PDF", ".docx": "a Word file", ".doc": "a Word file", ".pages": "a Pages file",
              ".xlsx": "an Excel sheet", ".xls": "an Excel sheet", ".csv": "a CSV sheet", ".numbers": "a Numbers sheet",
              ".pptx": "a PowerPoint", ".ppt": "a PowerPoint", ".key": "a Keynote", ".txt": "a text file",
              ".png": "an image", ".jpg": "a photo", ".jpeg": "a photo", ".heic": "a photo", ".mp4": "a video",
              ".mov": "a video", ".zip": "a zip file", ".mp3": "an audio file", ".m4a": "an audio file"}

# The list "open the first one" acts on: finder and screenshot results.
_last: dict = {"paths": [], "at": 0.0}


def remember(paths: list[Path], what: str = "files found"):
    _last.update(paths=list(paths), at=time.monotonic())
    things.remember(what, [things.Thing(p.name, p.parent.name, path=str(p)) for p in paths], "files")


def recent(seconds: float = 600) -> bool:
    return bool(_last["paths"]) and time.monotonic() - _last["at"] < seconds


def kind_of(spoken: str) -> str:
    s = (spoken or "").strip().lower()
    return SPOKEN_KINDS.get(s) or SPOKEN_KINDS.get(s.rstrip("s"), "")


def _words(about: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", about.lower()) if w not in FILLER and len(w) > 1]


def _days(when: str) -> tuple[date, date] | None:
    from jarvis.tools.past import _days_wanted
    text = (when or "").strip().lower()
    if text == "this month":
        return date.today().replace(day=1), date.today()
    if text == "today":
        return date.today(), date.today()
    if text in MONTHS:  # the latest one that has started: "November" in January is last year's
        today = date.today()
        n = MONTHS.index(text) + 1
        year = today.year if n <= today.month else today.year - 1
        last = (date(year + (n == 12), n % 12 + 1, 1) - timedelta(days=1))
        return date(year, n, 1), last
    return _days_wanted(text) if text else None


def search(about: str, kind: str = "", when: str = "") -> list[Path]:
    words = _words(about)
    if not words and not kind:
        raise ValueError("Say what the file is about, for example the PDF about car insurance.")
    allowed = KINDS.get(kind_of(kind), SEARCHED) if kind else SEARCHED
    span = _days(when)
    if words:
        out = run_cmd(["mdfind", "-onlyin", str(HOME), " ".join(words)], timeout=15)
    else:  # "the presentation I made yesterday": every file of that kind, then the date picks
        query = " || ".join(f'kMDItemFSName == "*{ext}"c' for ext in sorted(allowed))
        out = run_cmd(["mdfind", "-onlyin", str(HOME), query], timeout=15)
    hits = []
    for line in out.splitlines():
        if not line.startswith("/") or any(s in line for s in SKIP_PARTS):
            continue
        p = Path(line)
        if p.suffix.lower() not in allowed or not p.is_file():
            continue
        changed = datetime.fromtimestamp(p.stat().st_mtime).date()
        if span and not span[0] <= changed <= span[1]:
            continue
        # Words in the name say most about what the file is; then the newest first.
        in_name = sum(w in p.name.lower() for w in words)
        hits.append((in_name, p.stat().st_mtime, p))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return [p for _, _, p in hits]


def describe(p: Path) -> str:
    where = p.parent.name if p.parent != HOME else "your home folder"
    day = datetime.fromtimestamp(p.stat().st_mtime).date()
    delta = (date.today() - day).days
    when = "today" if delta == 0 else "yesterday" if delta == 1 else f"from {day:%-d %B}"
    return f"{re.sub(r'[_-]+', ' ', p.stem)}, {KIND_NAMES.get(p.suffix.lower(), 'a file')} in {where}, {when}"


@tool("find_document", "Find a file on the Mac by what it is about or what's in it, e.g. 'find the PDF about my car "
                       "insurance from last month', 'where's the Excel sheet with the flat expenses'. about: the "
                       "topic words; kind: pdf, word, document, spreadsheet, presentation, image, video, audio or "
                       "empty; when: today, yesterday, last week, this month, last month, a date, or empty.",
      {"about": {"type": "string"}, "kind": {"type": "string"}, "when": {"type": "string"}}, ["about"], direct=True)
def find_document(about: str, kind: str = "", when: str = "") -> str | ToolResult:
    hits = search(about, kind, when)
    what = f"{kind_of(kind) or 'file'}" + (f" about {about.strip()}" if about.strip() else "")
    if not hits:
        span = f" {when.strip()}" if when.strip() else ""
        remember([])
        return ToolResult(f"I couldn't find a {what}{span}.", status="blocked")
    remember(hits[:10], f"files about {about}")
    shown = hits[:SAY_AT_MOST]
    if len(shown) == 1:
        return f"I found one: {describe(shown[0])}. Say open it, or show it in Finder."
    listed = " ".join(f"{n}: {describe(p)}." for n, p in enumerate(shown, 1))
    more = f" There are {len(hits) - len(shown)} more." if len(hits) > len(shown) else ""
    return f"I found {len(hits)}. {listed}{more} Say open the first one, or show it in Finder."


def _pick(number: int) -> Path:
    if not _last["paths"]:
        raise LookupError("I haven't found any files yet. Say, for example, find the PDF about car insurance.")
    n = max(1, int(number or 1))
    if n > len(_last["paths"]):
        raise LookupError(f"The last list only had {len(_last['paths'])}.")
    p = _last["paths"][n - 1]
    if not p.exists():
        raise FileNotFoundError(f"{p.name} isn't there any more.")
    return p


@tool("read_found", "Read the file just found (number N of the list) without opening it: 'read the found file', 'what does it "
                    "say'.",
      {"number": {"type": "integer"}}, [])
def read_found(number: int = 1) -> str:
    from jarvis.tools.files import DOC_CHARS, _file_text
    p = _pick(number)
    text = re.sub(r"\n{3,}", "\n\n", _file_text(p)).strip()
    if not text:
        raise ValueError(f"{p.name} has no text I can read; it may be scanned images.")
    return f"Contents of {p.name}:\n{text[:DOC_CHARS]}"


@tool("open_found", "Open file number N from the last list of found files or screenshots, or show it in Finder "
                    "(reveal true).",
      {"number": {"type": "integer"}, "reveal": {"type": "boolean"}}, [], action=True, direct=True, hidden=True,
      confirm=lambda a: f"{'Show' if a.get('reveal') else 'Open'} {_pick(a.get('number', 1)).name}?")
def open_found(number: int = 1, reveal: bool = False) -> str:
    p = _pick(number)
    run_cmd(["open", "-R", str(p)] if reveal else ["open", str(p)])
    return f"{'Showing' if reveal else 'Opened'} {p.stem}{' in Finder' if reveal else ''}."
