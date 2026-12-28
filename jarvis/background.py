"""Requests Jarvis runs on its own: a rule's "do" ("play some music" when VS Code opens), the study guard's
"close YouTube?". Each is a sentence run through the same agent, tools and safety rules as one the user says,
only when no conversation is going on (busy is held for the whole of one), so it never talks over anyone.
"""

import threading
import time

from jarvis import power

BEAT = 0.5  # seconds after a conversation before anything else starts: a wake word said right behind it goes first

_queue: list[tuple[str, str]] = []  # (sentence, why)
_lock = threading.Lock()
_work = power.Signal()
_run = None  # set by start(): runs one sentence, holding the conversation lock


def submit(sentence: str, why: str):
    """Queues a sentence; the same one waiting already is dropped (a rule firing twice before a pause)."""
    with _lock:
        if any(s == sentence for s, _ in _queue):
            return
        _queue.append((sentence, why))
    _work.set()
    print(f"[auto] queued ({why}): {sentence}")


def pending() -> int:
    with _lock:
        return len(_queue)


def wait_free(busy: threading.Lock):
    """Sleeps until nobody holds the conversation lock, plus BEAT. Doesn't take it."""
    busy.acquire()
    busy.release()
    time.sleep(BEAT)


def start(busy: threading.Lock, run):
    """run(sentence, why): does it, with busy already held."""
    global _run
    _run = run

    def loop():
        while True:
            _work.wait()
            _work.clear()
            while _queue:
                if not busy.acquire(blocking=False):
                    wait_free(busy)
                    continue
                try:
                    with _lock:
                        sentence, why = _queue.pop(0)
                    print(f"[auto] running ({why}): {sentence}")
                    run(sentence, why)
                except Exception as e:  # one failed request mustn't stop the rest
                    print(f"[auto] failed ({why}): {e}")
                finally:
                    busy.release()
                time.sleep(BEAT)

    threading.Thread(target=loop, name="background-requests", daemon=True).start()
