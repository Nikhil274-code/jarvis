"""Downloads clean-up: "clean up my downloads" sorts the loose files in ~/Downloads into folders by type
(PDFs, Images, Documents...) and moves installers you've already opened to the Bin, after one yes.
"Undo the downloads clean-up" puts everything back, the Bin ones included.

Folders already in Downloads are left alone, and so are files still downloading or changed in the last
10 minutes. Once a week, if 15 or more loose files have piled up, Jarvis mentions it.
"""

import json
import subprocess
import threading
import time
from collections import Counter
from datetime import date, datetime
from pathlib import Path

from jarvis import settings
from jarvis.config import ROOT
from jarvis.tools.registry import tool

DOWNLOADS = Path.home() / "Downloads"
UNDO_FILE = ROOT / "data" / "downloads_undo.json"
STATE_FILE = ROOT / "data" / "downloads_offer.json"
RECENT_SECONDS = 600
OFFER_AT = 15
OFFER_EVERY_DAYS = 7
CHECK_EVERY_SECONDS = 3600
IN_PROGRESS = {".crdownload", ".download", ".part", ".partial", ".tmp", ".opdownload"}
INSTALLERS = {".dmg", ".pkg", ".mpkg"}
FOLDERS = {
    "PDFs": {".pdf"},
    "Images": {".png", ".jpg", ".jpeg", ".heic", ".gif", ".webp", ".svg", ".tiff", ".bmp"},
    "Videos": {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"},
    "Audio": {".mp3", ".m4a", ".wav", ".aac", ".flac", ".ogg"},
    "Documents": {".doc", ".docx", ".pages", ".rtf", ".txt", ".md", ".odt", ".epub"},
    "Spreadsheets": {".xls", ".xlsx", ".numbers", ".csv", ".tsv"},
    "Presentations": {".ppt", ".pptx", ".key"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz", ".tgz"},
    "Installers": INSTALLERS,
    "Code": {".py", ".js", ".ts", ".c", ".cpp", ".h", ".java", ".html", ".css", ".json", ".ipynb", ".sh", ".mjs"},
}
FOLDER_OF = {ext: name for name, exts in FOLDERS.items() for ext in exts}
_lock = threading.Lock()


def _opened(p: Path) -> bool:
    """macOS notes when a file was last opened; an installer that has been opened was used."""
    try:
        out = subprocess.run(["mdls", "-raw", "-name", "kMDItemLastUsedDate", str(p)],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return False
    return bool(out) and out != "(null)"


def loose_files() -> list[Path]:
    now = time.time()
    return [p for p in DOWNLOADS.iterdir()
            if p.is_file() and not p.name.startswith(".") and p.suffix.lower() not in IN_PROGRESS
            and now - p.stat().st_mtime > RECENT_SECONDS]


def plan() -> tuple[list[tuple[Path, str]], list[Path]]:
    """([(file, folder name)], [installers to bin])."""
    moves, binned = [], []
    for p in sorted(loose_files()):
        ext = p.suffix.lower()
        if ext in INSTALLERS and _opened(p):
            binned.append(p)
        else:
            moves.append((p, FOLDER_OF.get(ext, "Other")))
    return moves, binned


def _free(target: Path) -> Path:
    """target, or "name (2).ext" if that name is taken."""
    n = 2
    out = target
    while out.exists():
        out = target.with_name(f"{target.stem} ({n}){target.suffix}")
        n += 1
    return out


def _trash(p: Path) -> Path:
    """Moves p to the Bin the way Finder does (so Put Back works); returns where it went."""
    from Foundation import NSFileManager, NSURL
    ok, url, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
        NSURL.fileURLWithPath_(str(p)), None, None)
    if not ok:
        raise OSError(f"Couldn't move {p.name} to the Bin: {error}")
    return Path(str(url.path()))


def _question(a: dict) -> str:
    moves, binned = plan()
    if not moves and not binned:
        raise LookupError("Your Downloads folder is already tidy: no loose files to sort.")
    top = [name for name, _ in Counter(f for _, f in moves).most_common(3)]
    parts = []
    if moves:
        parts.append(f"sort {len(moves)} file{'s' * (len(moves) != 1)} in Downloads into folders like "
                     f"{' and '.join(top[:2]) if len(top) > 1 else top[0]}")
    if binned:
        parts.append(f"move {len(binned)} installer{'s' * (len(binned) != 1)} you've already opened to the Bin")
    text = ", and ".join(parts) + "?"
    return text[0].upper() + text[1:]


@tool("clean_downloads", "Tidy the Downloads folder: sort its loose files into folders by type and move "
                         "already-opened installers to the Bin. For 'clean up my downloads'.",
      {}, [], action=True, confirm=_question, direct=True)
def clean_downloads() -> str:
    with _lock:
        moves, binned = plan()
        done = []
        for p, folder in moves:
            target = _free(DOWNLOADS / folder / p.name)
            target.parent.mkdir(exist_ok=True)
            p.rename(target)
            done.append({"from": str(p), "to": str(target)})
        for p in binned:
            done.append({"from": str(p), "to": str(_trash(p)), "bin": True})
        UNDO_FILE.parent.mkdir(parents=True, exist_ok=True)
        UNDO_FILE.write_text(json.dumps({"when": datetime.now().isoformat(timespec="minutes"), "moves": done}))
        _mark_offered()
    folders = len({f for _, f in moves})
    text = (f"Done: {len(moves)} file{'s' * (len(moves) != 1)} sorted into {folders} folder{'s' * (folders != 1)}"
            if moves else "Done")
    if binned:
        text += f", and {len(binned)} installer{'s' * (len(binned) != 1)} in the Bin"
    return text + ". Say undo the downloads clean-up to put them back."


def _undo_question(a: dict) -> str:
    try:
        moves = json.loads(UNDO_FILE.read_text())["moves"]
    except FileNotFoundError:
        raise LookupError("There's no downloads clean-up to undo.")
    return f"Put the {len(moves)} files from the last clean-up back in Downloads?"


@tool("undo_downloads_cleanup", "Undo the last Downloads clean-up: put the files back where they were.",
      {}, [], action=True, confirm=_undo_question, direct=True)
def undo_downloads_cleanup() -> str:
    with _lock:
        moves = json.loads(UNDO_FILE.read_text())["moves"]
        back, missing = 0, 0
        for m in moves:
            src, dest = Path(m["to"]), Path(m["from"])
            if not src.exists():
                missing += 1
                continue
            src.rename(_free(dest))
            back += 1
        for folder in {Path(m["to"]).parent for m in moves if not m.get("bin")}:
            try:
                folder.rmdir()  # only if now empty
            except OSError:
                pass
        UNDO_FILE.unlink()
    note = f" {missing} had been moved or deleted since, so I left those." if missing else ""
    return f"Put {back} file{'s' * (back != 1)} back in Downloads.{note}"


def _mark_offered():
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"last": date.today().isoformat()}))


def _offer_due() -> bool:
    try:
        last = date.fromisoformat(json.loads(STATE_FILE.read_text())["last"])
    except (FileNotFoundError, KeyError, ValueError):
        _mark_offered()  # start counting the week from the first run, not nag on day one
        return False
    return (date.today() - last).days >= OFFER_EVERY_DAYS


def start_watch(speaker):
    """Background thread (voice mode): once a week, mention a cluttered Downloads folder while you're at the Mac."""
    def loop():
        from jarvis.tools import activity
        while True:
            time.sleep(CHECK_EVERY_SECONDS)
            try:
                if (not settings.on("downloads_reminder") or not (9 <= datetime.now().hour < 21)
                        or activity._away() or not _offer_due()):
                    continue
                n = len(loose_files())
                if n >= OFFER_AT:
                    _mark_offered()
                    print(f"[downloads] {n} loose files: offering a clean-up")
                    speaker.say(f"Your Downloads folder has {n} loose files. Say clean up my downloads "
                                f"and I'll sort them into folders.")
            except Exception as e:
                print(f"[downloads] check failed: {e}")

    threading.Thread(target=loop, name="downloads", daemon=True).start()
