"""What Jarvis tells the UI (state, speaking, sound levels) and what the UI asks of Jarvis
(pause listening, quit). Everything here is a no-op until connect() is called, so the audio
and voice code can report freely whether or not a UI is running."""

import itertools
import json
import queue
import subprocess
import sys
import threading
import time
from contextlib import contextmanager

from jarvis import power
from jarvis.config import ROOT

STATES = ("asleep", "listening", "thinking")
LEVEL_INTERVAL = 1 / 30  # the orb needs no more than ~30 level updates a second

_ui = None
_state = "asleep"
_handlers: dict[str, callable] = {}
_take_message: set[str] = set()  # commands whose handler gets the whole message


class OrbProcess:
    def __init__(self):
        self.proc = subprocess.Popen([sys.executable, "-m", "jarvis.ui.app"], cwd=ROOT, text=True,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=1)
        # Levels come from the mic's audio callback, which must never wait on a pipe; a writer
        # thread drains this queue, and if the UI stops reading, messages are dropped instead.
        self._out: queue.Queue = queue.Queue(maxsize=200)
        self._last_level = {}
        self.alive, self.closing = True, False
        self.window_up = False  # Jarvis's own window or the quick command can be seen (jarvis/ui/desk.py)
        self.aside: dict[int, threading.Event] = {}
        threading.Thread(target=self._write, name="ui-writer", daemon=True).start()
        threading.Thread(target=self._read_commands, name="ui-commands", daemon=True).start()

    def send(self, msg: dict):
        if self.alive:
            try:
                self._out.put_nowait(msg)
            except queue.Full:
                pass

    def _write(self):
        while self.alive:
            msg = self._out.get()
            try:
                self.proc.stdin.write(json.dumps(msg) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError) as e:
                # The UI is optional: Jarvis carries on without it, but says so.
                self.alive = False
                print(f"[ui] the orb window stopped ({e}); Jarvis keeps running without it")

    def level(self, source: str, rms: float):
        now = time.monotonic()
        if now - self._last_level.get(source, 0) >= LEVEL_INTERVAL:
            self._last_level[source] = now
            self.send({"level": round(rms, 4), "source": source})

    def _read_commands(self):
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
                if "mac" in message:  # what macOS told the orb's process (jarvis/ui/mac_watch.py)
                    power.from_orb(message)
                    continue
                cmd = message["cmd"]
                if cmd == "window":
                    self.window_up = bool(message["up"])
                    continue
                if cmd == "aside":
                    if waiting := self.aside.get(message["n"]):
                        waiting.set()
                    continue
            except (ValueError, KeyError, TypeError):
                print(f"[ui] {line.rstrip()}")  # anything else the UI prints is a log line
                continue
            handler = _handlers.get(cmd)
            if handler is None:
                print(f"[ui] no handler for command {cmd!r}")
            else:
                try:
                    handler(message) if cmd in _take_message else handler()
                except Exception as e:  # one failed command mustn't stop the menu from working
                    print(f"[ui] {cmd!r} failed: {e!r}")
        if self.alive:
            self.alive = False
            print(f"[ui] the orb window exited (code {self.proc.wait()}); Jarvis keeps running without it")
        if not self.closing:
            power.orb_gone()

    def close(self):
        self.alive, self.closing = False, True
        self.proc.terminate()


def start() -> OrbProcess:
    global _ui
    _ui = OrbProcess()
    return _ui


def on(cmd: str, handler, message: bool = False):
    """Run handler() when the UI sends cmd ("mute", "unmute", "quit"); handler(message) with message=True."""
    _handlers[cmd] = handler
    (_take_message.add if message else _take_message.discard)(cmd)


def state(name: str):
    global _state
    if name not in STATES:
        raise ValueError(f"unknown UI state {name!r}")
    _state = name
    if _ui:
        _ui.send({"state": name})


def moving(on: bool):
    """Something scrolls by itself (jarvis/motion.py): Esc stops it then too."""
    if _ui:
        _ui.send({"moving": on})


def demo(state: str, text: str, pid: int | None):
    """The sign while Jarvis watches ("watching") or plays what it was shown ("playing", "paused"); "" takes it away. pid: the player, which the
    sign's stop button ends directly, without waiting for Jarvis (jarvis/demo/play.py)."""
    if _ui:
        _ui.send({"demo": state, "text": text, "pid": pid})


def outline(found: list):
    """Frames round what is being pointed out ([x, y, width, height, sure] in points of the screen); none takes them away."""
    if _ui:
        _ui.send({"outline": found})


def speaking(on_air: bool):
    if _ui:
        _ui.send({"speaking": on_air})


def wants_level(source: str = "mic") -> bool:
    """Whether anything shows this level now: asked before working it out, 33 times a second."""
    return _ui is not None and (source == "voice" or _state == "listening")


def level(source: str, rms: float):
    """source "mic" (only shown while listening) or "voice" (Jarvis speaking); rms in 0..1."""
    if wants_level(source):
        _ui.level(source, rms)


# -- Jarvis's window (jarvis/console.py, jarvis/ui/desk.py) -------------------------------------------------------
_request = None          # the typed request being handled, for what is spoken in answer to it
_asked_at = _latency = None


def desk(**message):
    """Something for the window and the quick command to show."""
    if _ui:
        _ui.send({"desk": message})


def ui_pid() -> int:
    """The process that shows Jarvis's own window, which is never the app the user means; 0 without one."""
    return _ui.proc.pid if _ui and _ui.alive else 0


def asked(request):
    """A request begins (its number, or "voice"); None: it is over."""
    global _request, _asked_at
    _request, _asked_at = request, time.monotonic() if request else None


def answered():
    """Its first words are there, or it is done without any: what the window shows as latency."""
    global _latency, _asked_at
    if _asked_at is not None:
        _latency, _asked_at = time.monotonic() - _asked_at, None


def latency() -> float | None:
    return _latency


def said(text: str):
    """What is being spoken, for the transcript."""
    if _request:
        answered()
    if _ui:
        desk(turn={"who": "jarvis", "text": text, **({"id": _request} if _request and _request != "voice" else {})})


_aside_numbers = itertools.count(1)


@contextmanager
def clear_way(hide: bool = False):
    """While keys are pressed or (hide) the screen is photographed, Jarvis's own window is out of the way: it takes no keys, and with hide it
    can't be seen. Without a window up this costs nothing."""
    ui = _ui
    if ui is None or not ui.alive or not ui.window_up:
        yield
        return
    n, ready = next(_aside_numbers), threading.Event()
    ui.aside[n] = ready
    ui.send({"aside": n, "hide": hide})
    try:
        if not ready.wait(1.5) and ui.alive:
            raise RuntimeError("my own window didn't get out of the way, so I didn't do it")
        yield
    finally:
        ui.aside.pop(n, None)
        ui.send({"aside_over": n})


def answer_box(text: str, seconds: float = 0, code: bool = False):
    """The box at the top middle of the screen (jarvis/screen_answer.py). Stays up long enough to read it (a long
    answer until Esc, up to 10 minutes); Esc puts it away sooner. code: shown in a fixed-width font."""
    if _ui:
        _ui.send({"answer": text, "code": code,
                  "seconds": seconds or (600 if len(text) > 600 else min(60, max(12, len(text) / 12)))})
