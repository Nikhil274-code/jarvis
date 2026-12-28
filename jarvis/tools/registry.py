"""Tool registry. Every tool is either read-only (runs at once) or an action (needs a spoken yes)."""

import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class ToolResult:
    text: str  # what the model sees
    image_path: str | None = None
    # When set, Jarvis says this and skips the model's follow-up call (saves ~1 s).
    spoken: str | None = None
    declined: bool = False
    failed: bool = False  # an action that went wrong: its error is said as is and the request ends
    image_caption: str = "This is the screenshot of my screen, taken just now."  # sent with the image
    status: str = ""
    flight_summary: list[dict] = field(default_factory=list, repr=False, compare=False)

    def __post_init__(self):
        if self.declined:
            self.status = "declined"
        elif not self.status:
            self.status = "failed" if self.failed or self.text.startswith("Error:") else "returned"


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict  # JSON-schema "properties"
    required: list[str]
    action: bool
    run: Callable[..., ToolResult | str]
    # Builds the one-sentence question read out before an action runs.
    confirm: Callable[[dict], str] | None = None
    # The result is already a sentence worth saying as-is, so no second model call is needed.
    direct: bool = False
    # Uses System Events keystrokes; macOS refuses them unless Jarvis has Accessibility.
    needs_accessibility: bool = False
    # Called by Jarvis's own code only (e.g. the fix worked out for "fix this"); never shown to the model.
    hidden: bool = False
    # Said before a slow read-only tool runs ("Looking through Google Shopping..."), so 15 s isn't silence.
    preamble: Callable[[dict], str] | None = None
    # Read-only lookup for an action, started while Jarvis waits for the yes; its result reaches the
    # tool as _prepared after a yes and is thrown away after a no. Returns None when there's nothing to fetch.
    prepare: Callable[[dict], object] | None = None

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name,
            "description": self.description,
            "parameters": {"type": "object", "properties": self.parameters, "required": self.required},
        }}


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, parameters: dict | None = None, required: list[str] | None = None,
         action: bool = False, confirm: Callable[[dict], str] | None = None, direct: bool = False,
         needs_accessibility: bool = False, hidden: bool = False, preamble: Callable[[dict], str] | None = None,
         prepare: Callable[[dict], object] | None = None):
    if action and confirm is None:
        raise ValueError(f"Action tool {name!r} needs a confirm() sentence builder")

    def register(fn):
        if name in TOOLS:
            raise ValueError(f"Duplicate tool name {name!r}")
        TOOLS[name] = Tool(name, description, parameters or {}, required or [], action, fn, confirm, direct,
                           needs_accessibility, hidden, preamble, prepare)
        return fn
    return register


def schemas() -> list[dict]:
    """Tools the model may use now. Ones that need Accessibility are left out while it's off:
    offered, the model asks "Type this?" and the yes is followed by an error."""
    from jarvis.permissions import accessibility_granted
    allowed = accessibility_granted()
    return [t.schema() for t in TOOLS.values() if not t.hidden and (allowed or not t.needs_accessibility)]


class CommandError(RuntimeError):
    pass


def run_cmd(args: list[str], timeout: float = 15, input_text: str | None = None) -> str:
    """Run a command without a shell; raise CommandError with stderr on failure."""
    try:
        proc = subprocess.run(args, capture_output=True, text=True, timeout=timeout, input=input_text)
    except subprocess.TimeoutExpired as e:
        raise CommandError(f"{args[0]} timed out after {timeout:.0f} s") from e
    if proc.returncode != 0:
        raise CommandError((proc.stderr or proc.stdout).strip() or f"{args[0]} exited with {proc.returncode}")
    return proc.stdout.strip()


def osascript(script: str, *argv: str, timeout: float = 15) -> str:
    """Run AppleScript. Values go in via argv (`on run argv`), never spliced into the script text."""
    return run_cmd(["osascript", "-e", script, *argv], timeout=timeout)


def app_running(app: str) -> bool:
    # "application X is running" checks without launching the app.
    return osascript("on run argv\nreturn application (item 1 of argv) is running\nend run", app) == "true"


@contextmanager
def borrowed_app(app: str):
    """For scripting an app Jarvis only reads from: quits it afterwards if it wasn't already open."""
    was_running = app_running(app)
    try:
        yield
    finally:
        if not was_running:
            try:
                osascript("on run argv\ntell application (item 1 of argv) to quit\nend run", app)
            except CommandError as e:  # don't hide the real error, if any, behind a failed tidy-up
                print(f"[tools] couldn't quit {app}: {e}")
