"""Explain the error in my terminal: "why did that fail?" reads the last error in Terminal, iTerm or VS Code's
terminal, says what went wrong, and when the error names a file of yours, works out the fix; "fix it" then
changes those lines (jarvis/agent.py: _explain_error).

Terminal and iTerm hand over their text through AppleScript (macOS asks once to let Jarvis control them).
VS Code's terminal doesn't share its text, so its window is read off a screenshot instead.
"""

import re
from pathlib import Path

from jarvis.tools.registry import osascript, tool

ERROR_RE = re.compile(r"Traceback \(most recent call last\)|\b\w*(?:Error|Exception)\b:|\berror\b[:\[]|^E\s|\bFAILED\b|"
                      r"npm ERR!|\bfatal:|Segmentation fault|command not found|No such file or directory|"
                      r"Cannot find module|panicked at", re.I | re.M)
BLOCK_BEFORE = 12
MAX_CHARS = 3000
# 'File "/Users/me/app.py", line 12' (Python); 'src/app.ts:12:5' or 'app.c:12:5: error' (most others).
PY_FRAME_RE = re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)')
PATH_LINE_RE = re.compile(r"(?P<path>(?:[~/.]|[\w-]+/)[\w./~-]*\.\w+):(?P<line>\d+)(?::\d+)?")


def _terminal_text(app: str) -> str:
    if app == "Terminal":
        return osascript('tell application "Terminal" to get contents of selected tab of front window', timeout=8)
    if app in ("iTerm2", "iTerm"):
        return osascript('tell application "iTerm2" to tell current session of current window to get contents',
                         timeout=8)
    # VS Code, Cursor and the rest: read the window off a screenshot, then keep what's under the TERMINAL tab.
    from jarvis.tools.meetings import _screen_text
    text = _screen_text()
    for marker in ("TERMINAL", "Terminal"):
        if marker in text:
            text = text[text.rindex(marker):]
            break
    return text


def last_error(text: str) -> str:
    """The last error block in the terminal's text, or ""."""
    lines = text.rstrip().splitlines()
    hits = [i for i, line in enumerate(lines) if ERROR_RE.search(line)]
    if not hits:
        return ""
    end = hits[-1]
    start = max(0, end - BLOCK_BEFORE)
    for i in range(end, max(-1, end - 80), -1):  # a Python traceback: from its first line
        if lines[i].startswith("Traceback (most recent call last)"):
            start = i
            break
    block = "\n".join(lines[start:end + 4]).strip()
    return block[-MAX_CHARS:]


def failing_file(error: str, folder: Path | None = None) -> tuple[Path, int] | None:
    """The user's own file and line the error points at: the last one that isn't inside a library."""
    found = [(m["path"], int(m["line"])) for m in PY_FRAME_RE.finditer(error)]
    found += [(m["path"], int(m["line"])) for m in PATH_LINE_RE.finditer(error)]
    for raw, line in reversed(found):
        path = Path(raw).expanduser()
        if not path.is_absolute() and folder:
            path = folder / path
        text = str(path)
        if any(part in text for part in ("site-packages", "/lib/python", "node_modules", "/Library/", "<frozen")):
            continue
        if path.is_file() and path.is_relative_to(Path.home()):
            return path.resolve(), line
    return None


def read_error() -> tuple[str, str]:
    """(app, error block) for the terminal in front."""
    from jarvis.tools.activity import front_app
    app = front_app()
    return app, last_error(_terminal_text(app))


@tool("explain_error", "Explain the last error in the terminal in front (Terminal, iTerm or VS Code) and offer the "
                       "fix. For 'why did that fail', 'what's this error', 'explain the error in my terminal'.",
      {}, [])
def explain_error() -> str:
    raise RuntimeError("explain_error must go through the agent")  # jarvis/agent.py: _explain_error
