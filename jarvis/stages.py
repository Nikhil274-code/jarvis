"""How long each part of a spoken request took: one line in the log, without a word of what was said.

    [stages] 1.92 s to the first sound: endpoint 0.60, transcription 0.21, demonstration 0.01, context 0.02, routing 0.31 (1 question), ...

main.py begins and ends it. Outside a request, and on any other thread than the one that answers it, every call here returns at once.
"""

import threading
import time
from contextlib import contextmanager

_request = None


class _Request:
    def __init__(self, endpoint: float):
        self.thread, self.began = threading.get_ident(), time.perf_counter() - endpoint
        self.took: dict[str, float] = {"endpoint": endpoint} if endpoint else {}
        self.asked: dict[str, int] = {}
        self.stage, self.since, self.sounded = "other", time.perf_counter(), None


def _mine():
    r = _request
    return r if r is not None and r.thread == threading.get_ident() else None


def begin(endpoint: float = 0.0):
    """endpoint: how long it was quiet before the sentence counted as finished."""
    global _request
    _request = _Request(endpoint)


def at(stage: str) -> str:
    """From here on the time counts for this stage. Returns the one before it."""
    if (r := _mine()) is None:
        return ""
    now, before = time.perf_counter(), r.stage
    r.took[before] = r.took.get(before, 0.0) + now - r.since
    r.stage, r.since = stage, now
    return before


@contextmanager
def part(stage: str):
    before = at(stage)
    try:
        yield
    finally:
        at(before or "other")


def question():
    """The language model is asked something."""
    if (r := _mine()) is not None:
        r.asked[r.stage] = r.asked.get(r.stage, 0) + 1


def sound():
    """The first of the reply is heard. Comes from the thread that plays it."""
    if (r := _request) is not None and r.sounded is None:
        r.sounded = time.perf_counter()


def end() -> str:
    global _request
    if (r := _mine()) is None:
        return ""
    at("other")
    _request = None
    parts = ", ".join(f"{k} {v:.2f}" + (f" ({n} question{'s' * (n > 1)})" if (n := r.asked.get(k)) else "") for k, v in r.took.items() if k != "other" and (v >= .005 or r.asked.get(k)))
    whole = (r.sounded or time.perf_counter()) - r.began
    line = f"[stages] {whole:.2f} s {'to the first sound' if r.sounded else 'and no sound'}: {parts}"
    print(line)
    return line
