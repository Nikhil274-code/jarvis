"""Record your answers to Jarvis's yes/no questions, about 3 minutes: 40 short ones, one after each chime, as you would really say them (some from
across the room). There are no recordings of you saying "yes" yet, so nothing can be measured on them: neither how often "Jarvis, yes" gets through
the first time, nor whether your yes can be told from somebody else's. Nothing uses these recordings until that has been measured.

The way it goes is scripts/record_my_speech.py's: Jarvis is stopped while you record and started again at the end.

Run:   uv run scripts/record_my_answers.py            all of them, replacing an earlier set
       uv run scripts/record_my_answers.py --from 20  carry on from number 20
Saved: data/voice/answers/NN.wav and sentences.jsonl
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import record_my_speech as r  # noqa: E402

BARE = ["Yes.", "Yeah.", "Okay.", "Sure.", "Go ahead.", "Yes, do it.", "No.", "No, don't.", "Cancel.", "Wait, no."]
NAMED = ["Jarvis, yes.", "Jarvis, yes.", "Yes, Jarvis.", "Jarvis, go ahead.", "Jarvis, okay.", "Jarvis, do it.", "Jarvis, send it.", "Jarvis, no."]

if __name__ == "__main__":
    r.OUT = r.ROOT / "data" / "voice" / "answers"
    r.GENERAL = BARE + [f"{x}  (from across the room)" for x in BARE[:6]]
    r.COMMANDS = NAMED + [f"{x}  (quietly)" for x in NAMED] + [f"{x}  (from across the room)" for x in NAMED]
    r.SENTENCES = [("answer", x) for x in r.GENERAL] + [("named", x) for x in r.COMMANDS]
    sys.exit(r.main())
