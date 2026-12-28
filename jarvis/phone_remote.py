"""Control Jarvis by typing on the phone (the user, 2026-12-14): a message sent to a second private ntfy topic is
handled like a typed request, and the reply comes back on the same topic. Nothing is said aloud on the Mac.

Whoever knows the topic's name can send requests, so it is long, random and separate from the alerts one, and the
phone can't do what would hand over the Mac: BLOCKED. A question Jarvis would ask ("Delete that?") is sent to the
phone and waits for a yes there. Messages pass through ntfy.sh, which keeps them for 12 hours.

A request sent while the Mac slept isn't run when it wakes: "lock my Mac" hours late would be a surprise.
"""

import json
import os
import queue
import secrets
import socket
import threading
import time
import urllib.request

from jarvis import power
from jarvis.confirm import correction, is_yes
from jarvis.config import ROOT
from jarvis.tools.phone_alert import SERVER, SETTINGS_FILE

SEEN_FILE = ROOT / "data" / "phone_remote.json"  # the last message handled, so a restart doesn't run it again
TITLE = "Jarvis"  # on Jarvis's own messages, which come back on the topic like any other
MAX_AGE = 120     # seconds
ANSWER_SECONDS = 120
MAX_BYTES = 3800  # ntfy turns anything over 4,096 into an attachment
WAIT_MOST = 60     # seconds between tries while there is a network
WAIT_OFFLINE = 600  # while there is none: its return ends the wait
READ_TIMEOUT = 70  # ntfy sends a keepalive every 45 s; none for this long means the connection died (sleep, Wi-Fi)

# Commands and code, typing and keys (a Terminal may be in front), listening through the microphone, and rules,
# which run later as if said at the Mac.
BLOCKED = frozenset({"run_shell", "run_applescript", "run_file", "run_and_fix", "fix_code", "apply_code_fix",
                     "write_code", "create_file", "type_text", "type_in_app", "press_keys", "hold_keys", "repeat_input",
                     "paste_earlier_copy", "start_recording", "start_dictation", "start_form_mode", "add_rule",
                     "save_learned_routine"})


_changed = power.Signal()  # turned on or off, or the network is back: look again now


def _settings() -> dict:
    try:
        return json.loads(SETTINGS_FILE.read_text())
    except (FileNotFoundError, ValueError):
        return {}


def topic() -> str | None:
    """None while phone control is off."""
    return _settings().get("commands")


def turn_on() -> str:
    """A new topic every time, so turning it off and on again shuts out anyone who had the old one."""
    name = "jarvis-do-" + secrets.token_hex(12)
    SETTINGS_FILE.write_text(json.dumps({**_settings(), "commands": name}, indent=1))
    SETTINGS_FILE.chmod(0o600)
    _changed.set()
    return name


def turn_off():
    SETTINGS_FILE.write_text(json.dumps({k: v for k, v in _settings().items() if k != "commands"}, indent=1))
    _changed.set()


def reply(text: str, to: str | None = None):
    body = text.strip().encode()
    if len(body) > MAX_BYTES:
        body = body[:MAX_BYTES].decode("utf-8", "ignore").encode() + "…".encode()
    request = urllib.request.Request(f"{SERVER}/{to or topic()}", data=body, method="POST", headers={"Title": TITLE})
    urllib.request.urlopen(request, timeout=15).close()


class PhoneConfirmer:
    """Asks on the phone; the next message sent is the answer."""

    def __init__(self, send, seconds: float = ANSWER_SECONDS):
        self.send, self.seconds = send, seconds
        self.answers: queue.Queue = queue.Queue()
        self.waiting = threading.Event()
        self.last_question = self.last_answer = ""
        self._correction = None

    def take_correction(self):
        text, self._correction = self._correction, None
        return text

    def ask(self, question: str) -> bool:
        self.last_question, self.last_answer = question, ""
        while not self.answers.empty():
            self.answers.get()  # a "yes" that came too late for the last question isn't one to this
        self.waiting.set()
        try:
            self.send(f"{question} (yes or no)")
            answer = self.answers.get(timeout=self.seconds)
        except queue.Empty:
            print("[phone] no answer -> cancelled")
            return False
        finally:
            self.waiting.clear()
        self.last_answer = answer
        if is_yes(answer):
            return True
        self._correction = correction(answer)
        return False


class Remote:
    def __init__(self, handle, send=reply):
        self.handle, self.send = handle, send  # handle(text, confirmer) -> reply
        self.requests: queue.Queue = queue.Queue()
        self.confirmer = PhoneConfirmer(send)
        self._line: socket.socket | None = None  # the open connection, to hang up from another thread
        self._line_lock = threading.Lock()

    def reconnect(self):
        """After sleep, or on another network, the old connection is dead without knowing it: that took up to READ_TIMEOUT to notice."""
        _changed.set()
        with self._line_lock:
            if self._line is not None:
                try:
                    self._line.shutdown(socket.SHUT_RDWR)
                except OSError:  # dead already
                    pass

    def take(self, message: dict, now: float):
        """One line of the topic's stream."""
        if message.get("event") != "message" or message.get("title") == TITLE:
            return
        text = (message.get("message") or "").strip()
        if not text:
            return
        if now - message["time"] > MAX_AGE:
            print("[phone] a request arrived too late; not run")
            self.send(f"Your Mac was asleep when you sent “{text[:100]}”, so I didn't do it. Send it again if you still want it.")
        elif self.confirmer.waiting.is_set():
            self.confirmer.answers.put(text)
        else:
            self.requests.put(text)

    def work(self):
        while True:
            text = self.requests.get()
            try:
                self.send(self.handle(text, self.confirmer) or "Done.")
            except Exception as e:
                print(f"[phone] request failed: {type(e).__name__}: {e}")
                try:
                    self.send(f"That didn't work: {e}")
                except OSError as offline:
                    print(f"[phone] couldn't reply: {offline}")

    def listen(self):
        wait, began = 2, {}
        while True:
            _changed.clear()
            name = topic()
            if not name:
                _changed.wait()
                continue
            try:
                seen = json.loads(SEEN_FILE.read_text())
            except (FileNotFoundError, ValueError):
                seen = {}
            since = seen["id"] if seen.get("topic") == name else began.setdefault(name, int(time.time()))
            opened = time.monotonic()
            try:
                with urllib.request.urlopen(f"{SERVER}/{name}/json?since={since}", timeout=READ_TIMEOUT) as stream:
                    with self._line_lock:
                        self._line = socket.socket(fileno=os.dup(stream.fileno()))
                    for line in stream:
                        if topic() != name:  # turned off, or on again with a new one
                            break
                        message = json.loads(line)
                        if message.get("event") == "message":
                            # Noted before it runs: a request that crashes Jarvis must not run again at each start.
                            SEEN_FILE.write_text(json.dumps({"topic": name, "id": message["id"]}))
                        self.take(message, time.time())
                why = "closed"
            except (OSError, ValueError) as e:
                why = "" if isinstance(e, TimeoutError) else type(e).__name__
            finally:
                with self._line_lock:
                    line, self._line = self._line, None
                    if line is not None:
                        line.close()
            if time.monotonic() - opened > WAIT_MOST:  # it had worked
                wait = 2
            if _changed.is_set():  # hung up on purpose
                wait = 2
                continue
            if power.online() is False:
                wait = WAIT_OFFLINE
            if why:
                print(f"[phone] connection lost ({why}); trying again in {wait} s")
            if _changed.wait(wait):
                wait = 2
            else:
                wait = min(wait * 2, WAIT_MOST)


def start(handle):
    remote = Remote(handle)
    power.on("woke", remote.reconnect)
    power.on("network", lambda up: remote.reconnect() if up else None)
    threading.Thread(target=remote.work, name="phone-requests", daemon=True).start()
    threading.Thread(target=remote.listen, name="phone-listen", daemon=True).start()
    print(f"[phone] control from the phone is {'on' if topic() else 'off'}")
