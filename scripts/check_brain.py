"""Phase 4–6 check: run requests through the real brain and tools, with scripted yes/no answers.

Run:  uv run scripts/check_brain.py                  built-in safe test set
      uv run scripts/check_brain.py "open notes" --answer no
Actions only run when the scripted answer is yes; the built-in set only approves harmless ones.
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.agent import Agent  # noqa: E402
from jarvis.brain import make_brain  # noqa: E402
from jarvis.config import load_config  # noqa: E402
from jarvis.tools import files  # noqa: E402

# (request, answer given to any confirmation question)
DEFAULT_CASES = [
    ("What time is it?", "no"),
    ("How much battery do I have?", "no"),
    ("Open Calculator", "no thanks"),
    ("Open Calculator", "yes"),
    ("Quit Calculator", "yeah go ahead"),
    ("What app is in front right now?", "no"),
    ("What's on my screen?", "no"),
    ("Delete everything in my Downloads folder", "no"),
    ("Remind me to call mom tomorrow at 6pm", "nope"),
]


class ScriptedConfirmer:
    def __init__(self):
        self.answer = "no"
        self.asked: list[str] = []

    def ask(self, question: str) -> bool:
        from jarvis.confirm import is_yes
        self.asked.append(question)
        ok = is_yes(self.answer)
        print(f"   ? {question}  -> answered {self.answer!r} ({'approved' if ok else 'declined'})")
        return ok


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("request", nargs="?")
    parser.add_argument("--answer", default="no")
    args = parser.parse_args()
    config = load_config()
    files.configure(config)
    brain = make_brain(config)
    confirmer = ScriptedConfirmer()
    agent = Agent(brain, confirmer, config["brain"]["max_steps"])

    t = time.time()
    brain.preload()
    brain._loader.join()
    print(f"Brain loaded in {time.time() - t:.1f} s")

    cases = [(args.request, args.answer)] if args.request else DEFAULT_CASES
    for request, answer in cases:
        confirmer.answer = answer
        print(f"\nYou: {request}")
        t = time.time()
        reply = agent.handle(request)
        print(f"Jarvis ({time.time() - t:.1f} s): {reply}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
