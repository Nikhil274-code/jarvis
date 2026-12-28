"""Type a request to the running Jarvis (jarvis/inbox.py) and see what it says and does.

    .venv/bin/python scripts/tell_jarvis.py "open WhatsApp"
    .venv/bin/python scripts/tell_jarvis.py "delete that for everyone" --answer yes

Without --answer, Jarvis's yes/no questions are asked here and answered from the keyboard.
"""

import json
import socket
import sys
from pathlib import Path

PATH = Path(__file__).resolve().parent.parent / "data" / "inbox" / "jarvis.sock"


def tell(text: str, answers: list[str] | None = None, show=print) -> dict:
    """Sends one request; returns {"said": [...], "asked": [...], "reply": ...}. answers are used in order for
    Jarvis's questions; None asks at the keyboard."""
    out = {"said": [], "asked": [], "reply": None}
    answers = list(answers) if answers is not None else None
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(240)
        s.connect(str(PATH))
        s.sendall((json.dumps({"say": text}) + "\n").encode())
        reader = s.makefile("r", encoding="utf-8")
        for line in reader:
            msg = json.loads(line)
            if "jarvis" in msg:
                out["said"].append(msg["jarvis"])
                show(f"   Jarvis: {msg['jarvis']}")
            elif "asks" in msg:
                out["asked"].append(msg["asks"])
                answer = (answers.pop(0) if answers else "no") if answers is not None else input(f"   Jarvis asks: {msg['asks']} > ")
                show(f"   Jarvis asks: {msg['asks']}\n   You (typed): {answer}")
                s.sendall((json.dumps({"answer": answer}) + "\n").encode())
            elif "done" in msg:
                out["reply"] = msg["done"]
                break
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    answers = None
    if "--answer" in args:
        i = args.index("--answer")
        answers = [args[i + 1]]
        args = args[:i] + args[i + 2:]
    print(f"You (typed): {' '.join(args)}")
    tell(" ".join(args), answers)
