"""remember / forget: the brain's handle on long-term memory (jarvis/memory.py), and the window for what Jarvis may learn (jarvis/learning.py)."""

import subprocess
import sys

from jarvis.config import ROOT
from jarvis.memory import Memory
from jarvis.tools.registry import tool

_memory: Memory | None = None


def configure(memory: Memory):
    global _memory
    _memory = memory


def _mem() -> Memory:
    if _memory is None:
        raise RuntimeError("Memory is not set up")
    return _memory


@tool("remember", "Save a lasting fact about the user, e.g. their name, home, likes, people in their life. "
      "Write it in third person: 'The user's sister is Priya.'",
      {"fact": {"type": "string"}, "replaces": {"type": "string", "description": "saved fact this updates"}},
      ["fact"], direct=True)
def remember(fact: str, replaces: str = "") -> str:
    _mem().add(fact, replaces)
    return "Got it, I'll remember that."


@tool("forget", "Delete saved facts about a topic, or 'everything'.",
      {"about": {"type": "string"}}, ["about"], direct=True)
def forget(about: str) -> str:
    removed = _mem().forget(about)
    if not removed:
        return f"I didn't have anything saved about {about}."
    return f"Forgotten: {'; '.join(removed)}."


_review: subprocess.Popen | None = None


@tool("review_lessons", "Open the window where the user goes through what Jarvis did lately and says what was right or wrong, so it can learn from it.", direct=True)
def review_lessons() -> str:
    global _review
    from jarvis import learning
    if not (waiting := learning.groups()):
        return "There's nothing to go through."
    if _review is None or _review.poll() is not None:
        _review = subprocess.Popen([sys.executable, "-m", "jarvis.ui.review"], cwd=ROOT)
    lines = sum(len(g["rows"]) for g in waiting)
    return f"{lines} to go through, in {len(waiting)} groups." if lines > 1 else "One to go through."
