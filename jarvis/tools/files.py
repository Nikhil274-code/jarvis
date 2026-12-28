import re
from pathlib import Path

from jarvis.tools.registry import ToolResult, osascript, run_cmd, tool

MAX_CHARS = 20000
# Set from config.yaml (tools.allowed_read_folders) by configure().
_allowed: list[Path] = []


def configure(config: dict):
    _allowed.clear()
    _allowed.extend(Path(p).expanduser().resolve() for p in config["tools"]["allowed_read_folders"])


@tool("read_file", "Read a text file, e.g. ~/Desktop/notes.txt.",
      {"path": {"type": "string"}}, ["path"])
def read_file(path: str) -> str:
    p = Path(path).expanduser().resolve()
    if not any(p.is_relative_to(folder) for folder in _allowed):
        allowed = ", ".join(str(f) for f in _allowed)
        return f"Not allowed: {p} is outside the readable folders ({allowed})."
    if not p.is_file():
        return f"No such file: {p}"
    try:
        text = p.read_text()
    except UnicodeDecodeError:
        return f"{p.name} is not a text file."
    if len(text) > MAX_CHARS:
        text = text[:MAX_CHARS] + f"\n... (file continues; {len(text) - MAX_CHARS} characters not shown)"
    return text


HOME = Path.home()


def _home_path(path: str) -> Path:
    """Resolve a spoken path ("Downloads", "~/Desktop/a.pdf") inside the home folder."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = HOME / p
    p = p.resolve()
    if not p.is_relative_to(HOME):
        raise ValueError(f"{p} is outside your home folder")
    return p


@tool("find_files", "Find files or folders in the home folder by name.",
      {"name": {"type": "string"}}, ["name"])
def find_files(name: str) -> str:
    out = run_cmd(["mdfind", "-onlyin", str(HOME), "-name", name], timeout=10)
    hits = [Path(line) for line in out.splitlines()
            if line and "/Library/" not in line and "/." not in line and "/node_modules/" not in line]
    if not hits:
        return f"No files named like {name!r}."
    # Shallow paths first: ~/Documents/report.pdf before a copy deep inside a project.
    hits.sort(key=lambda p: (len(p.parts), str(p)))
    from jarvis.tools import finder
    finder.remember(hits[:10], f"files named {name}")
    lines = [f"~/{p.relative_to(HOME)}" for p in hits[:10]]
    more = f"\n... and {len(hits) - 10} more" if len(hits) > 10 else ""
    if len(hits) == 1:
        # Said whole: the model turned "~/Desktop/College/old term papers" into "a file on your Desktop" (2026-12-11).
        p = hits[0]
        parts = p.parent.relative_to(HOME).parts
        top = f"{'on' if parts and parts[0] == 'Desktop' else 'in'} your {parts[0]}" if parts else "in your home folder"
        where = f"in the {parts[-1]} folder {top}" if len(parts) > 1 else top
        kind = "folder" if p.is_dir() else "file"
        text = f"{p.name} is a {kind} {where}."
        return ToolResult(text, spoken=text)
    return "\n".join(lines) + more


@tool("open_path", "Open a file or folder in its app or Finder, e.g. ~/Downloads.",
      {"path": {"type": "string"}}, ["path"],
      action=True, confirm=lambda a: f"Open {Path(a['path']).name or a['path']}?", direct=True)
def open_path(path: str) -> str:
    p = _home_path(path)
    if not p.exists():
        raise FileNotFoundError(f"No such file or folder: ~/{p.relative_to(HOME)}")
    run_cmd(["open", str(p)])
    return f"Opened {p.name}."


# Apps that count as "the editor in front": a new file opens there, next to the file it shows.
EDITORS = {"Code", "Visual Studio Code", "Cursor", "Xcode", "TextEdit", "Sublime Text", "BBEdit", "Zed",
           "PyCharm", "Nova", "Windsurf"}
VSCODE = "/Applications/Visual Studio Code.app"
SPOKEN_FOLDERS = {"desktop": "Desktop", "documents": "Documents", "downloads": "Downloads", "home": "",
                  "my home folder": "", "home folder": ""}


def front_document() -> tuple[str, str, str]:
    """(app name, document, window title) for the window in front. The document is what the window
    says it shows (AXDocument): a file:// or https:// URL, or "" if it doesn't say. Needs Accessibility."""
    from jarvis.tools import ui_control
    # The app in front as Accessibility sees it, live: NSWorkspace's answer is stale in Jarvis's worker threads,
    # and "fix the bug in my code" took Claude for the app in front while VS Code was (2026-12-11).
    # System Events answers live, as for browser_new_tab; the system-wide AX element answered nothing here.
    front = osascript('tell application "System Events"\nset p to first application process whose frontmost is true\n'
                      'return (name of p) & "|" & (unix id of p)\nend tell')
    name, pid = front.rsplit("|", 1)  # VS Code's process is "Code", which EDITORS lists
    pid = int(pid)
    AS = ui_control._ax()
    element = AS.AXUIElementCreateApplication(pid)
    AS.AXUIElementSetMessagingTimeout(element, 1.0)
    window = ui_control._get(element, "AXFocusedWindow")
    if window is None:
        return name, "", ""
    doc, title = ui_control._get(window, "AXDocument"), ui_control._get(window, "AXTitle")
    return name, doc if isinstance(doc, str) else "", title if isinstance(title, str) else ""


def file_from_url(url: str) -> Path | None:
    from urllib.parse import unquote, urlparse
    return Path(unquote(urlparse(url).path)) if url.startswith("file://") else None


def _front_editor() -> tuple[str | None, str | None, Path | None]:
    """(name, app bundle path, folder of the file it shows) for the editor in front, else Nones.
    The folder comes from the window's AXDocument, so it needs Accessibility; without it, None."""
    from AppKit import NSWorkspace
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    name = app.localizedName()
    if name not in EDITORS:
        return None, None, None
    folder = None
    try:
        path = file_from_url(front_document()[1])
        folder = path.parent if path else None
    except Exception as e:  # no Accessibility, or the app doesn't say: fall back to the Desktop
        print(f"[files] couldn't read the editor's file: {e}")
    return name, app.bundleURL().path(), folder


def _folder(spoken: str, default: Path | None) -> Path:
    """A spoken folder ("Desktop", "J", "~/Projects/site") inside the home folder."""
    spoken = spoken.strip().strip(".").removeprefix("the ").removesuffix(" folder").strip()
    if not spoken:
        return default or HOME / "Desktop"
    if spoken.lower() in SPOKEN_FOLDERS:
        return HOME / SPOKEN_FOLDERS[spoken.lower()]
    if "/" in spoken or spoken.startswith("~"):
        p = _home_path(spoken)
        if not p.is_dir():
            raise LookupError(f"There's no folder at ~/{p.relative_to(HOME)}.")
        return p
    name = spoken.replace('"', "").replace("\\", "")
    out = run_cmd(["mdfind", "-onlyin", str(HOME),
                   f'kMDItemFSName == "{name}"c && kMDItemContentType == "public.folder"'], timeout=10)
    hits = sorted((Path(line) for line in out.splitlines()
                   if line and "/Library/" not in line and "/." not in line and "/node_modules/" not in line),
                  key=lambda p: (len(p.parts), str(p)))
    if not hits:
        raise LookupError(f"I couldn't find a folder called {spoken}.")
    if len(hits) > 1:
        where = ", ".join(f"~/{p.relative_to(HOME)}" for p in hits[:4])
        raise LookupError(f"There are several folders called {spoken}: {where}. Say the one you mean.")
    return hits[0]


def file_name(spoken: str) -> str:
    """ "add dot py" -> "add.py"; refuses anything that would leave the folder."""
    name = re.sub(r"\s+dot\s+", ".", spoken.strip().strip("\"'"), flags=re.I).rstrip(".").strip()
    if not name or "/" in name or name.startswith(".") or ".." in name:
        raise ValueError(f"{spoken!r} isn't a file name I can create.")
    stem, dot, ext = name.rpartition(".")
    if dot and ext.lower() not in ("txt", "md", "rtf", "html", "css") and " " in stem:
        name = f"{stem.replace(' ', '_')}.{ext}"  # "math tools.py" can't be imported; math_tools.py can
    return name


def _where(folder: Path) -> str:
    if folder == HOME:
        return "in your home folder"
    if folder == HOME / "Desktop":
        return "on your Desktop"
    return f"in the {folder.name} folder"


def _plan(a: dict) -> dict:
    """Works out once, when the question is built, where the file goes and what opens it; run()
    gets the same dict, so it acts on exactly what was asked about."""
    if not a.get("_path"):
        editor, bundle, editor_folder = _front_editor()
        if bundle is None and Path(VSCODE).exists():
            editor, bundle = "VS Code", VSCODE
        folder = _folder(a.get("folder") or "", editor_folder)
        a["_path"] = str(folder / file_name(a["name"]))
        a["_app"] = bundle or ""
        a["_app_name"] = {"Code": "VS Code", "Visual Studio Code": "VS Code"}.get(editor or "", editor or "")
    return a


def _confirm_create(a: dict) -> str:
    a = _plan(a)
    path, opener = Path(a["_path"]), f" in {a['_app_name']}" if a["_app_name"] else ""
    if path.exists():
        return f"{path.name} already exists {_where(path.parent)}. Open it{opener}, without changing it?"
    lines = len(a.get("_content", "").splitlines())
    code = f" with {lines} lines of code" if lines else ""
    return f"Create {path.name}{code} {_where(path.parent)} and open it{opener}?"


@tool("create_file", "Create a new file by name and open it in the editor, e.g. 'make a new file called add.py'. "
                     "folder: where, e.g. Desktop or a folder's name (empty: next to the file open in the editor). "
                     "code_description: what code to put in it, if the user said; never the code itself.",
      {"name": {"type": "string", "description": "File name with extension, e.g. add.py"},
       "folder": {"type": "string"}, "code_description": {"type": "string"}}, ["name"],
      action=True, confirm=_confirm_create, direct=True)
def create_file(name: str, folder: str = "", code_description: str = "", _path: str = "", _app: str = "",
                _app_name: str = "", _content: str = "") -> str:
    a = _plan({"name": name, "folder": folder, "_path": _path, "_app": _app, "_app_name": _app_name})
    path = Path(a["_path"])
    existed = path.exists()
    if not existed:
        with path.open("x") as f:  # "x": never overwrite a file that appeared since the question
            f.write(_content)
    run_cmd(["open", "-a", a["_app"], str(path)] if a["_app"] else ["open", str(path)])
    in_app = f" in {a['_app_name']}" if a["_app_name"] else ""
    if existed:
        return f"{path.name} was already there, so I opened it{in_app} without changing it."
    lines = len(_content.splitlines())
    return f"Created {path.name}{f' with {lines} lines of code' if lines else ''} {_where(path.parent)} and opened it{in_app}."


BACKUP_DIR = Path(__file__).resolve().parents[2] / "tmp" / "backups"


def _confirm_fix(a: dict) -> str:
    numbers = [str(n) for n, _, _ in a["_changes"]]
    which = f"line {numbers[0]}" if len(numbers) == 1 else f"lines {', '.join(numbers[:-1])} and {numbers[-1]}"
    return f"{a['_explanation']} Change {which} of {Path(a['_path']).name} to fix it?"


@tool("apply_code_fix", "Applies the fix worked out after 'fix this' (jarvis/agent.py: _fix_code).",
      action=True, confirm=_confirm_fix, direct=True, hidden=True)
def apply_code_fix(_path: str = "", _changes: list | None = None, _explanation: str = "") -> str:
    import shutil
    import time
    path = Path(_path)
    text = path.read_text()
    lines = text.splitlines()
    for n, old, _ in _changes:
        if n > len(lines) or lines[n - 1] != old:  # the file changed since the fix was worked out
            raise RuntimeError(f"{path.name} changed since I looked at it, so I didn't touch it. Say fix this again.")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, BACKUP_DIR / f"{path.name}.{time.strftime('%Y%m%d-%H%M%S')}")  # the editor's undo may not reach this
    for n, _, new in _changes:
        lines[n - 1] = new
    path.write_text("\n".join(lines) + ("\n" if text.endswith("\n") else ""))
    numbers = " and ".join(str(n) for n, _, _ in _changes)
    return f"Fixed line{'s' * (len(_changes) > 1)} {numbers} of {path.name}. The old version is in Jarvis's backups."


DOC_CHARS = 12000  # handed to the model: about 3,000 tokens, a few seconds to read on this Mac
BROWSERS = {"Safari", "Google Chrome", "Arc", "Brave Browser", "Microsoft Edge", "Firefox"}
TEXTUTIL_TYPES = {".doc", ".docx", ".rtf", ".rtfd", ".odt", ".html", ".htm", ".webarchive", ".wordml"}


def _pdf_text(path: Path) -> str:
    from Foundation import NSURL
    from Quartz import PDFDocument
    doc = PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
    if doc is None:
        raise ValueError(f"{path.name} isn't a PDF I can open.")
    return str(doc.string() or "")


def _file_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return _pdf_text(path)
    if suffix in TEXTUTIL_TYPES:
        return run_cmd(["textutil", "-convert", "txt", "-stdout", str(path)], timeout=20)
    data = path.read_bytes()[:2_000_000]
    if b"\0" in data[:4000]:
        raise ValueError(f"I can't read {path.name}: it isn't a text document.")
    return data.decode("utf-8", "replace")


def _page_text(url: str) -> str:
    """A web page's readable text: headings, paragraphs and list items, in order."""
    import html as html_lib
    import urllib.request

    from jarvis.tools.web import BROWSER_UA
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=8) as r:
        page = r.read(3_000_000).decode(r.headers.get_content_charset() or "utf-8", "replace")
    page = re.sub(r"(?is)<(script|style|noscript|nav|footer|header|form|svg)[^>]*>.*?</\1>", " ", page)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
    blocks = [" ".join(html_lib.unescape(re.sub(r"<[^>]+>", " ", b)).split())
              for b in re.findall(r"(?is)<(?:h[1-3]|p|li|pre|td)[^>]*>(.*?)</(?:h[1-3]|p|li|pre|td)>", page)]
    text = "\n".join(b for b in blocks if len(b) > 1)
    head = " ".join(html_lib.unescape(title[1]).split()) if title else ""
    return f"{head}\n{text}" if head else text


WEB_NODES = 20000  # elements visited in a page's accessibility tree; a long article has thousands


def _web_area_text() -> str:
    """The text of the page in the front browser window, read from the page already on screen through
    Accessibility: no second download (sites block those, and logged-in pages can't be fetched)."""
    from jarvis.tools import ui_control
    _, app = ui_control._app()
    window = ui_control._get(app, "AXFocusedWindow")
    if window is None:
        return ""
    # Find the page itself (AXWebArea), then gather its text in reading order.
    stack, area, seen = [window], None, 0
    while stack and area is None and seen < WEB_NODES:
        element = stack.pop()
        seen += 1
        if ui_control._get(element, "AXRole") == "AXWebArea":
            area = element
        else:
            stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    if area is None:
        return ""
    parts, stack, seen = [], [area], 0
    while stack and seen < WEB_NODES and sum(map(len, parts)) < DOC_CHARS * 2:
        element = stack.pop()
        seen += 1
        if ui_control._get(element, "AXRole") == "AXStaticText":
            value = ui_control._get(element, "AXValue")
            if isinstance(value, str) and value.strip():
                parts.append(" ".join(value.split()))
            continue
        stack.extend(reversed(ui_control._get(element, "AXChildren") or []))
    return "\n".join(parts)


def _browser_url(app: str) -> str:
    """The front tab's address, for browsers whose windows don't report it to Accessibility.
    Uses Automation: the first time, macOS asks you to allow Jarvis to control the browser."""
    script = ('tell application "Safari" to get URL of front document' if app == "Safari" else
              f'tell application "{app}" to get URL of active tab of front window')
    return osascript(script, timeout=10)


@tool("read_document", "Read the document open in front: a PDF, Word or text file, code in an editor, or the "
                       "web page in the browser. For 'summarise this PDF', 'what does this page say'.",
      needs_accessibility=True)
def read_document() -> str:
    app, doc, title = front_document()
    path = file_from_url(doc)
    page = _web_area_text() if app in BROWSERS and path is None else ""
    if path is not None and path.is_file():
        what, text = path.name, _file_text(path)
    elif len(page) > 200:
        what, text = title or "the page", page
    else:
        if not doc and app in BROWSERS and app != "Firefox":
            doc = _browser_url(app)
        if not doc.startswith(("http://", "https://")):
            return (f"I can't tell which document is open in {app}. "
                    "Say what's this and circle the part you want instead.")
        what, text = doc, _page_text(doc)  # the page didn't expose its text: download it instead
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return f"{what} has no text I can read; it may be scanned images. Circling a part of it works for those."
    cut = f"\n(Only the first {DOC_CHARS} of {len(text)} characters are shown.)" if len(text) > DOC_CHARS else ""
    return f"Contents of {what}, open in {app}:\n{text[:DOC_CHARS]}{cut}"
