"""Typed requests to the running Jarvis, for when the user can't talk (or for live tests).

A Unix socket at data/inbox/jarvis.sock, in a folder only the user's account can open. A client sends one JSON line
{"say": "..."}; Jarvis handles it exactly as a spoken request (same agent, same tools, same screen effects, the
reply spoken aloud too, unless the line also has "aloud": false) and sends back JSON lines: {"jarvis": text} for each part of the reply, {"asks": question}
when it needs a yes or no (the client answers with {"answer": "..."}), and {"done": reply} at the end.

    .venv/bin/python scripts/tell_jarvis.py "open WhatsApp"
"""

import json
import os
import queue
import socket
import threading

from jarvis import experience
from jarvis.config import ROOT
from jarvis.confirm import correction, is_yes

FOLDER = ROOT / "data" / "inbox"
PATH = FOLDER / "jarvis.sock"
ANSWER_SECONDS = 60


class _Client:
    def __init__(self, conn: socket.socket):
        self.conn = conn
        self.reader = conn.makefile("r", encoding="utf-8")

    def send(self, **message):
        try:
            self.conn.sendall((json.dumps(message, ensure_ascii=False) + "\n").encode())
        except OSError:
            pass  # the client left; Jarvis carries on

    def read(self) -> dict | None:
        line = self.reader.readline()
        return json.loads(line) if line.strip() else None


class TypedConfirmer:
    """Asks the typed client instead of listening; says the question aloud as well."""

    def __init__(self, client: _Client, speaker):
        self.client, self.speaker = client, speaker
        self._correction = None
        self.last_question = self.last_answer = ""

    def take_correction(self):
        text, self._correction = self._correction, None
        return text

    def ask(self, question: str) -> bool:
        self.last_question, self.last_answer = question, ""
        if self.speaker is not None:  # not asked aloud
            self.speaker.say(question)
        self.client.send(asks=question)
        result: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: result.put(self.client.read()), daemon=True).start()
        try:
            message = result.get(timeout=ANSWER_SECONDS) or {}
        except queue.Empty:
            message = {}
        answer = str(message.get("answer", ""))
        print(f"[inbox] answer: {answer!r}" if answer else "[inbox] no answer -> cancelled")
        self.last_answer = answer
        if is_yes(answer):
            return True
        self._correction = correction(answer) if answer else None
        return False


def serve(handle_typed):
    """Accepts typed requests on a background thread. handle_typed(text, client, TypedConfirmer) runs each."""
    FOLDER.mkdir(parents=True, exist_ok=True)
    os.chmod(FOLDER, 0o700)  # only this user's processes can reach the socket
    PATH.unlink(missing_ok=True)
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(PATH))
    os.chmod(PATH, 0o600)
    server.listen(2)

    def loop():
        while True:
            conn, _ = server.accept()
            client = _Client(conn)
            try:
                message = client.read() or {}
                text = str(message.get("say", "")).strip()
                if text:
                    from jarvis.tools import profile
                    print(f"[inbox] typed: {'(a profile detail, not logged)' if profile.is_detail(text) else experience.for_log(text)}")
                    handle_typed(text, client, aloud=message.get("aloud", True) is not False)
            except Exception as e:
                print(f"[inbox] request failed: {type(e).__name__}: {e}")
                client.send(done=f"Error: {e}")
            finally:
                conn.close()
    threading.Thread(target=loop, name="inbox", daemon=True).start()
    print(f"[inbox] typed requests on {PATH}")
