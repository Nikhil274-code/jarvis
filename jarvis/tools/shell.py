import subprocess
from pathlib import Path

from jarvis.tools.registry import ToolResult, tool

MAX_OUTPUT = 4000


@tool("run_shell", "Run a zsh command, only if no other tool fits.",
      {"command": {"type": "string"}}, ["command"],
      action=True, confirm=lambda a: f"Run this command: {a['command']}?")
def run_shell(command: str) -> str:
    try:
        proc = subprocess.run(["/bin/zsh", "-c", command], capture_output=True, text=True,
                              timeout=60, cwd=Path.home())
    except subprocess.TimeoutExpired:
        return "The command was stopped after 60 seconds."
    out = (proc.stdout + proc.stderr).strip()
    if len(out) > MAX_OUTPUT:
        out = out[:MAX_OUTPUT] + f"\n... ({len(out) - MAX_OUTPUT} more characters cut)"
    return f"Exit code {proc.returncode}.\n{out or '(no output)'}"


RUN_SECONDS = 30
# launchd starts Jarvis with a bare PATH; these are where Homebrew and installers put python, node...
EXTRA_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
RUNNERS = {".py": ["python3"], ".js": ["node"], ".mjs": ["node"], ".sh": ["bash"], ".zsh": ["zsh"],
           ".rb": ["ruby"], ".pl": ["perl"], ".php": ["php"], ".swift": ["swift"], ".go": ["go", "run"],
           ".ts": ["npx", "--yes", "tsx"]}


def _runner(path: Path) -> list[str]:
    runner = RUNNERS.get(path.suffix.lower())
    if runner is None:
        raise ValueError(f"I don't know how to run {path.suffix or 'that'} files.")
    if runner == ["python3"]:
        # The project's own environment first, so its installed packages are there.
        for folder in [path.parent, *path.parents]:
            for venv in (".venv", "venv", "env"):
                if (folder / venv / "bin" / "python").exists():
                    return [str(folder / venv / "bin" / "python")]
            if folder == Path.home():
                break
    return runner


def _front_code_file() -> tuple[Path, str]:
    from jarvis.tools.files import EDITORS, file_from_url, front_document
    app, doc, title = front_document()
    path = file_from_url(doc)
    if app not in EDITORS or path is None or not path.is_file():
        raise LookupError("Open the file you want to run in your editor first, then say run this file.")
    if title.lstrip().startswith("●"):  # VS Code's mark for unsaved changes
        raise LookupError(f"{path.name} has unsaved changes. Save it first, so I run what you see.")
    return path, app


def _confirm_run(a: dict) -> str:
    path, _ = _front_code_file()
    a["_path"] = str(path)  # run exactly the file that was asked about, even if focus moves
    typed = [i for i in a.get("inputs", "").replace("\\n", "\n").splitlines() if i.strip()]
    given = f", typing {', then '.join(typed)}" if typed else ""
    return f"Run {path.name} with {Path(_runner(path)[0]).name}{given}?"


@tool("run_and_fix", "Run the code file open in the editor and, if it fails, fix the error (asking first) and run it "
                     "again: 'run it and fix it', 'run this and fix any errors', 'make it work'.")
def run_and_fix() -> str:
    raise RuntimeError("run_and_fix must go through the agent")  # jarvis/agent.py: _run_and_fix


@tool("run_file", "Run the code file open in the editor (Python, JavaScript, shell...) and get its output, to "
                  "explain results or errors. inputs: lines to type into the program if it asks for input, one "
                  "per line, e.g. '2\\n3'.",
      {"inputs": {"type": "string"}}, [], action=True, confirm=_confirm_run, needs_accessibility=True)
def run_file(inputs: str = "", _path: str = "") -> ToolResult:
    import os
    path = Path(_path) if _path else _front_code_file()[0]
    env = {**os.environ, "PATH": EXTRA_PATH + ":" + os.environ.get("PATH", "")}
    stdin = (inputs.replace("\\n", "\n").strip() + "\n") if inputs.strip() else None
    try:
        proc = subprocess.run(_runner(path) + [str(path)], cwd=path.parent, env=env, capture_output=True,
                              text=True, timeout=RUN_SECONDS, input=stdin,
                              stdin=None if stdin is not None else subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return ToolResult(f"{path.name} was still running after {RUN_SECONDS} seconds, so I stopped it.",
                          spoken=f"{path.name} was still running after {RUN_SECONDS} seconds, so I stopped it.")
    except FileNotFoundError as e:
        return ToolResult(f"Couldn't run it: {e.filename} isn't installed.",
                          spoken=f"I couldn't run it: {e.filename} isn't installed.")
    out = (proc.stdout + ("\n" if proc.stdout and proc.stderr else "") + proc.stderr).strip()
    if len(out) > MAX_OUTPUT:
        out = "...\n" + out[-MAX_OUTPUT:]  # the end has the error
    note = ""
    if "EOFError" in proc.stderr:
        note = ("\nIt stopped because it asks for typed input. Say what to type, e.g. 'run it with 2 and 3', "
                "or run it in the terminal yourself.")
    text = f"Ran {path.name}, exit code {proc.returncode}. Its exact output:\n{out or '(no output)'}{note}"
    # Spoken by Jarvis itself: the model, handed "Sum: 45", said "the sum is 9" (what the code was meant
    # to do, not what it did). It still sees the full output for follow-ups ("why is it 45?").
    if note:
        spoken = note.strip()
    elif proc.returncode != 0:
        last = (proc.stderr.strip() or out).splitlines()[-1] if (proc.stderr.strip() or out) else "no message"
        spoken = f"It failed with: {last[:200]}. Say fix this, and circle the error, if you want me to fix it."
    else:
        tail = [line for line in out.splitlines() if line.strip()][-2:]
        spoken = f"It printed: {' '.join(tail)[:300]}" if tail else "It ran without printing anything."
    return ToolResult(text, spoken=spoken)
