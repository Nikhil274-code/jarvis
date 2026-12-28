"""Pick up where you left off: what you had open (VS Code projects, Chrome and Safari tabs by window, documents in
Word, PowerPoint, Excel, Preview...) is noted every 30 minutes and on "save my workspace", in data/workspace.json.
"Pick up where I left off" reopens the last one from before today (or a newer one you saved), after one yes,
skipping whatever is already open. Private and incognito windows are never noted. It stays on this Mac.
"""

import json
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import unquote, urlparse

from jarvis.config import ROOT
from jarvis.tools.registry import osascript, tool

WORKSPACE_FILE = ROOT / "data" / "workspace.json"
AUTOSAVE_MINUTES = 30
KEEP_DAYS = 7
CHROME, SAFARI, VSCODE = "com.google.Chrome", "com.apple.Safari", "com.microsoft.VSCode"
# Apps whose windows aren't "work you'd reopen" (or are handled above).
SKIP_APPS = {CHROME, SAFARI, VSCODE, "net.whatsapp.WhatsApp", "com.apple.finder", "com.apple.systempreferences",
             "com.apple.ActivityMonitor", "com.apple.Terminal"}
PROJECT_MARKERS = (".git", ".vscode", "pyproject.toml", "package.json", "requirements.txt")
_lock = threading.Lock()
_pending: dict = {}  # the snapshot and what's missing, from the yes question


def _running() -> dict:
    from AppKit import NSWorkspace
    return {a.bundleIdentifier(): a for a in NSWorkspace.sharedWorkspace().runningApplications()
            if a.bundleIdentifier() and a.activationPolicy() == 0}


def _chrome_windows() -> list[list[str]]:
    out = osascript('''tell application "Google Chrome"
    set out to ""
    repeat with w in windows
        if mode of w is "normal" then
            set out to out & "--window--" & linefeed
            repeat with t in tabs of w
                set out to out & (URL of t) & linefeed
            end repeat
        end if
    end repeat
    return out
end tell''', timeout=20)
    return _split_windows(out)


def _safari_windows() -> list[list[str]]:
    out = osascript('''tell application "Safari"
    set out to ""
    repeat with w in windows
        try
            set out to out & "--window--" & linefeed
            repeat with t in tabs of w
                set out to out & (URL of t) & linefeed
            end repeat
        end try
    end repeat
    return out
end tell''', timeout=20)
    return _split_windows(out)


def _split_windows(out: str) -> list[list[str]]:
    windows, current = [], None
    for line in out.splitlines():
        line = line.strip()
        if line == "--window--":
            current = []
            windows.append(current)
        elif current is not None and line.startswith(("http://", "https://")):
            current.append(line)
    return [w for w in windows if w]


def _window_documents(app) -> list[str]:
    """Files the app's windows show (AXDocument), as paths."""
    from ApplicationServices import AXUIElementCreateApplication

    from jarvis.tools import ui_control
    element = AXUIElementCreateApplication(app.processIdentifier())
    paths = []
    for window in ui_control._get(element, "AXWindows") or []:
        doc = ui_control._get(window, "AXDocument")
        if isinstance(doc, str) and doc.startswith("file://"):
            path = Path(unquote(urlparse(doc).path))
            if path.exists() and "/Library/" not in str(path):
                paths.append(str(path))
    return paths


def _project_of(path: str) -> str:
    """The project folder a file belongs to: the nearest folder above it with .git, .vscode or a project file."""
    p = Path(path)
    home = Path.home()
    for folder in [p] + list(p.parents) if p.is_dir() else list(p.parents):
        if folder == home or folder == folder.parent:
            break
        if any((folder / m).exists() for m in PROJECT_MARKERS):
            return str(folder)
    return str(p if p.is_dir() else p.parent)


def _vscode_projects(app) -> list[str]:
    projects = [_project_of(p) for p in _window_documents(app)]
    # VS Code also records its open folders when it quits.
    try:
        state = json.loads((Path.home() / "Library/Application Support/Code/User/globalStorage/storage.json").read_text())
        windows = state.get("windowsState", {})
        for w in [windows.get("lastActiveWindow") or {}] + list(windows.get("openedWindows") or []):
            if (uri := w.get("folder", "")).startswith("file://"):
                projects.append(unquote(urlparse(uri).path))
    except (OSError, ValueError):
        pass
    return list(dict.fromkeys(p for p in projects if Path(p).exists()))


def snapshot() -> dict:
    """What's open now. Each part is optional: an app that won't answer must not lose the rest."""
    snap = {"saved": datetime.now().isoformat(timespec="minutes"), "vscode": [], "chrome": [], "safari": [], "docs": []}
    running = _running()
    for key, bundle, read in (("chrome", CHROME, _chrome_windows), ("safari", SAFARI, _safari_windows),
                              ("vscode", VSCODE, lambda: _vscode_projects(running[VSCODE]))):
        if bundle in running:
            try:
                snap[key] = read()
            except Exception as e:
                print(f"[workspace] {key}: {e}")
    for bundle, app in running.items():
        if bundle not in SKIP_APPS:
            try:
                snap["docs"] += _window_documents(app)
            except Exception as e:
                print(f"[workspace] {bundle}: {e}")
    snap["docs"] = list(dict.fromkeys(snap["docs"]))
    return snap


def _empty(snap: dict) -> bool:
    return not (snap["vscode"] or snap["chrome"] or snap["safari"] or snap["docs"])


def _load() -> dict:
    try:
        return json.loads(WORKSPACE_FILE.read_text())
    except FileNotFoundError:
        return {"manual": None, "days": {}}


def _store(data: dict):
    cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
    data["days"] = {d: s for d, s in data["days"].items() if d >= cutoff}
    WORKSPACE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = WORKSPACE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(WORKSPACE_FILE)


def _note(manual: bool = False) -> dict | None:
    snap = snapshot()
    if _empty(snap):
        return None
    with _lock:
        data = _load()
        data["days"][date.today().isoformat()] = snap
        if manual:
            data["manual"] = snap
        _store(data)
    return snap


def start_autosave(is_away=lambda: False):
    """Notes what's open every AUTOSAVE_MINUTES while someone's using the Mac (the last note of a day is what
    "pick up where I left off" reopens the next day)."""
    def loop():
        while True:
            time.sleep(AUTOSAVE_MINUTES * 60)
            if is_away():
                continue
            try:
                _note()
            except Exception as e:
                print(f"[workspace] autosave failed: {e}")
    threading.Thread(target=loop, name="workspace-autosave", daemon=True).start()


def _counts(snap: dict) -> str:
    parts = []
    if n := len(snap["vscode"]):
        parts.append(f"{n} VS Code project{'s' * (n != 1)}")
    for key, name in (("chrome", "Chrome"), ("safari", "Safari")):
        if snap[key]:
            tabs, windows = sum(map(len, snap[key])), len(snap[key])
            parts.append(f"{tabs} {name} tab{'s' * (tabs != 1)}" + (f" in {windows} windows" if windows > 1 else ""))
    if n := len(snap["docs"]):
        parts.append(f"{n} document{'s' * (n != 1)}")
    return ", ".join(parts[:-1]) + (" and " if len(parts) > 1 else "") + parts[-1] if parts else "nothing"


@tool("save_workspace", "Note what's open now (VS Code projects, browser tabs, documents) so 'pick up where I left off' "
                        "can reopen it later. For 'save my workspace', 'remember what I have open'.",
      {}, [], direct=True)
def save_workspace() -> str:
    snap = _note(manual=True)
    if snap is None:
        return "There's nothing open for me to save: no VS Code projects, browser tabs or documents."
    return f"Saved: {_counts(snap)}. Say pick up where I left off to reopen them."


def _pick() -> dict | None:
    """Your saved one if it's newer than the end of your last day; else the last note from before today."""
    data = _load()
    today = date.today().isoformat()
    earlier = [s for d, s in sorted(data["days"].items()) if d < today]
    candidates = ([earlier[-1]] if earlier else []) + ([data["manual"]] if data.get("manual") else [])
    if not candidates:
        candidates = [data["days"][today]] if today in data["days"] else []
    return max(candidates, key=lambda s: s["saved"]) if candidates else None


def _missing(saved: dict, now: dict) -> dict:
    """What's in the saved one but not open now."""
    open_urls = {u for w in now["chrome"] + now["safari"] for u in w}
    return {"saved": saved["saved"],
            "vscode": [p for p in saved["vscode"] if p not in now["vscode"] and Path(p).exists()],
            "chrome": [w2 for w in saved["chrome"] if (w2 := [u for u in w if u not in open_urls])],
            "safari": [w2 for w in saved["safari"] if (w2 := [u for u in w if u not in open_urls])],
            "docs": [p for p in saved["docs"] if p not in now["docs"] and Path(p).exists()]}


def _when(iso: str) -> str:
    saved = datetime.fromisoformat(iso)
    days = (date.today() - saved.date()).days
    day = ("today" if days == 0 else "last night" if days == 1 and saved.hour >= 18 else
           "yesterday" if days == 1 else f"{saved:%A}")
    return f"{day} at {saved:%-I:%M %p}".replace(":00 ", " ")


def _question(a: dict) -> str:
    saved = _pick()
    if saved is None:
        raise LookupError("I haven't saved a workspace yet. Say save my workspace at the end of your day.")
    todo = _missing(saved, snapshot())
    if _empty(todo):
        raise LookupError(f"Everything from {_when(saved['saved'])} is already open.")
    _pending.clear()
    _pending.update(todo)
    return f"Reopen your work from {_when(saved['saved'])}: {_counts(todo)}?"


@tool("restore_workspace", "Reopen the VS Code projects, browser tabs and documents from the end of the last working "
                           "day (or the last 'save my workspace'). For 'pick up where I left off', 'restore my "
                           "workspace', 'reopen yesterday's work'.",
      {}, [], action=True, confirm=_question, direct=True)
def restore_workspace() -> str:
    if not _pending:
        _question({})
    todo = dict(_pending)
    _pending.clear()
    failed = []
    for folder in todo["vscode"]:
        if subprocess.run(["open", "-a", "Visual Studio Code", folder], timeout=20).returncode:
            failed.append(Path(folder).name)
    for urls in todo["chrome"]:
        # One Chrome window per saved window, its tabs in order.
        if subprocess.run(["open", "-na", "Google Chrome", "--args", "--new-window", *urls], timeout=20).returncode:
            failed.append("Chrome tabs")
    for urls in todo["safari"]:
        for url in urls:
            subprocess.run(["open", "-a", "Safari", url], timeout=20)
    for path in todo["docs"]:
        if subprocess.run(["open", path], timeout=20).returncode:
            failed.append(Path(path).name)
    done = f"Reopened {_counts(todo)}."
    return done + (f" These didn't open: {', '.join(failed)}." if failed else "")
