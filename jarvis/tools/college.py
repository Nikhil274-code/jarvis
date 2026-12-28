"""Filing college work from Downloads into Desktop/College/<subject> (the user, 2026-12-11).

There were no subject folders, so the subjects come from the files themselves: the agent shows Gemma each file's
name and opening text (jarvis/agent.py: _plan_college) and it names a subject or says it isn't college work.
Nothing moves before a yes, and "undo the college filing" puts every file back.
"""

import json
import re
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

from jarvis.config import ROOT
from jarvis.tools.registry import tool

DOWNLOADS = Path.home() / "Downloads"
COLLEGE = Path.home() / "Desktop" / "College"
UNDO_FILE = ROOT / "data" / "college_moves.json"
# Documents, slides, sheets and code: what coursework comes as. Not photos, installers or zips.
KINDS = {".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".csv", ".txt", ".md", ".c", ".cpp", ".h",
         ".py", ".ipynb", ".java", ".js", ".r", ".sql", ".twb", ".twbx", ".pages", ".key", ".numbers"}
MAX_AGE_DAYS = 120
MAX_FILES = 40
SAMPLE_CHARS = 300
NOT_COLLEGE = "NOT_COLLEGE"
_lock = threading.Lock()


def candidates() -> list[Path]:
    """Loose files in Downloads that may be college work, newest first."""
    cutoff = time.time() - MAX_AGE_DAYS * 86400
    found = [p for p in DOWNLOADS.iterdir()
             if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in KINDS and p.stat().st_mtime >= cutoff]
    return sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_FILES]


def _xml_text(path: Path, prefix: str) -> str:
    with zipfile.ZipFile(path) as z:
        parts = [z.read(n).decode("utf-8", "ignore") for n in sorted(z.namelist()) if n.startswith(prefix)][:3]
    return re.sub(r"<[^>]+>", " ", " ".join(parts))


def sample(path: Path) -> str:
    """The first words of the file, for telling its subject; "" when they can't be read."""
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from Foundation import NSURL
            from Quartz import PDFDocument
            doc = PDFDocument.alloc().initWithURL_(NSURL.fileURLWithPath_(str(path)))
            text = (doc.pageAtIndex_(0).string() or "") if doc and doc.pageCount() else ""
        elif ext == ".docx":
            text = _xml_text(path, "word/document")
        elif ext == ".pptx":
            text = _xml_text(path, "ppt/slides/slide")
        elif ext in (".xlsx",):
            text = _xml_text(path, "xl/sharedStrings")
        elif ext in (".c", ".cpp", ".h", ".py", ".java", ".js", ".r", ".sql", ".txt", ".md", ".csv", ".ipynb"):
            text = path.read_text(errors="ignore")
        else:
            text = ""
    except Exception as e:  # one unreadable file is judged by its name alone
        print(f"[college] couldn't read {path.name}: {e}")
        text = ""
    return re.sub(r"\s+", " ", text).strip()[:SAMPLE_CHARS]


SUBJECTS_FILE = ROOT / "data" / "college_subjects.json"


def subjects_now() -> list[str]:
    """Subject folders this filing made: not every folder in College ("ID20260001_ALEX_MORGAN" and "old term papers"
    were offered as subjects and 30 files went to them, 2026-12-11)."""
    try:
        names = json.loads(SUBJECTS_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return []
    return sorted(n for n in names if (COLLEGE / n).is_dir())


def _remember_subjects(names: set[str]):
    SUBJECTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SUBJECTS_FILE.write_text(json.dumps(sorted(set(subjects_now()) | names), indent=1))


def _free(target: Path) -> Path:
    """target, or "name (2).ext" when that's taken: nothing is ever overwritten."""
    n = 2
    while target.exists():
        target = target.with_name(f"{target.stem.rsplit(' (', 1)[0]} ({n}){target.suffix}")
        n += 1
    return target


def _question(a: dict) -> str:
    moves = a.get("_moves") or []
    if not moves:
        raise LookupError("I didn't find any college work in your Downloads to file.")
    by_subject: dict[str, int] = {}
    for m in moves:
        by_subject[m["subject"]] = by_subject.get(m["subject"], 0) + 1
    parts = [f"{n} to {subject}" for subject, n in sorted(by_subject.items(), key=lambda x: -x[1])]
    listed = ", ".join(parts[:-1]) + f" and {parts[-1]}" if len(parts) > 1 else parts[0]
    return f"Move {len(moves)} file{'s' * (len(moves) != 1)} from Downloads into your College folder: {listed}?"


@tool("file_college_work", "Move (tidy away, not find) college work from Downloads (assignments, notes, slides, code) into subject "
                           "folders in Desktop/College, by what each file is about: 'file my college stuff', "
                           "'sort my assignments into subjects', 'organise my college downloads'.",
      {}, [], action=True, confirm=_question, direct=True)
def file_college_work(_moves: list | None = None) -> str:
    moves = _moves or []
    done = []
    with _lock:
        for m in moves:
            src = Path(m["path"])
            if not src.is_file():
                continue
            target = _free(COLLEGE / m["subject"] / src.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            src.rename(target)
            done.append({"from": str(src), "to": str(target)})
        UNDO_FILE.parent.mkdir(parents=True, exist_ok=True)
        UNDO_FILE.write_text(json.dumps({"when": datetime.now().isoformat(timespec="minutes"), "moves": done}))
        _remember_subjects({Path(d["to"]).parent.name for d in done})
    folders = len({Path(d["to"]).parent for d in done})
    return (f"Filed {len(done)} file{'s' * (len(done) != 1)} into {folders} subject folder{'s' * (folders != 1)} "
            f"in College. Say undo the college filing to put them back.")


def _undo_question(a: dict) -> str:
    try:
        moves = json.loads(UNDO_FILE.read_text())["moves"]
    except FileNotFoundError:
        raise LookupError("There's no college filing to undo.")
    return f"Put the {len(moves)} files from the last college filing back in Downloads?"


@tool("undo_college_filing", "Undo the last college filing: put the files back in Downloads.",
      {}, [], action=True, confirm=_undo_question, direct=True)
def undo_college_filing() -> str:
    with _lock:
        moves = json.loads(UNDO_FILE.read_text())["moves"]
        back = 0
        for m in moves:
            src = Path(m["to"])
            if src.exists():
                src.rename(_free(Path(m["from"])))
                back += 1
        for folder in {Path(m["to"]).parent for m in moves}:
            try:
                folder.rmdir()  # only the ones left empty, never one that holds other files
            except OSError:
                pass
        UNDO_FILE.unlink()
    return f"Put {back} file{'s' * (back != 1)} back in Downloads."
