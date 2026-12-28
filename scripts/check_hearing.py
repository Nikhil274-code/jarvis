"""How well Jarvis hears you: transcribes your recorded test set (scripts/record_my_speech.py) the way Jarvis does
and scores it against what you were asked to say.

Score: word error rate (WER), the share of words wrong, missing or extra, after ignoring case, punctuation and
how numbers are written ("ten" = "10"). Lower is better. Every sentence heard wrong is listed.

Run:   uv run scripts/check_hearing.py                        Jarvis's current settings
       uv run scripts/check_hearing.py --no-hints             without the hint words (stt.initial_prompt)
       uv run scripts/check_hearing.py --model mlx-community/whisper-large-v3-mlx
The report is also saved to tmp/results/<date>-hearing-<label>.txt to compare settings later.
"""

import argparse
import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
from scipy.io import wavfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.config import ROOT, load_config  # noqa: E402

SET = ROOT / "data" / "voice" / "test_set"
RESULTS = ROOT / "tmp" / "results"
NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}
NUMBER_WORDS.update({"thirty": "30", "forty": "40", "fifty": "50", "hundred": "100", "percent": "%"})


def words(text: str) -> list[str]:
    text = text.lower().replace("%", " percent").replace("’", "'")
    text = re.sub(r"(\d),(\d)", r"\1\2", text)  # 2,450 = 2450
    text = re.sub(r"(\d)[:.](\d)", r"\1 \2", text)  # 7:10 = 7.10 = 7 10
    text = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)  # 16th = 16
    text = re.sub(r"[^\w' ]+", " ", text)
    out = [NUMBER_WORDS.get(w, w) for w in text.replace("p m", "pm").replace("a m", "am").split()]
    return [w for w in out if w not in ("uh", "um")]


def errors(ref: list[str], hyp: list[str]) -> int:
    """Word-level edit distance."""
    row = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, row[0] = row[0], i
        for j, h in enumerate(hyp, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (r != h))
    return row[-1]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="a Whisper model to try instead of stt.model")
    parser.add_argument("--no-hints", action="store_true", help="transcribe without the hint words")
    parser.add_argument("--label", help="name for the saved report (default: from the settings)")
    args = parser.parse_args()
    index = SET / "sentences.jsonl"
    if not index.exists():
        print(f"No test set yet ({index}). Record one first: uv run scripts/record_my_speech.py")
        return 1
    items = [json.loads(line) for line in index.read_text().splitlines() if line.strip()]

    import mlx_whisper

    from jarvis.audio.stt import Transcriber
    config = load_config()
    stt = Transcriber(config)  # only its settings and hint words; nothing is loaded here
    model = args.model or stt.model
    prompt = None if args.no_hints else stt._hints()
    label = args.label or ("hints" if prompt else "no-hints") + "-" + Path(model).name

    lines, total_err, total_words, times = [], 0, 0, []
    by_set: dict[str, list[int]] = {}  # set -> [errors, words]
    for item in items:
        sr, audio = wavfile.read(SET / item["file"])
        if sr != 16000:
            raise ValueError(f"{item['file']} is {sr} Hz; expected 16000")
        start = time.monotonic()
        heard = mlx_whisper.transcribe(audio.astype(np.float32) / 32768, path_or_hf_repo=model,
                                       language=stt.language, initial_prompt=prompt,
                                       condition_on_previous_text=False, verbose=None)["text"].strip()
        times.append(time.monotonic() - start)
        ref, hyp = words(item["text"]), words(heard)
        err = errors(ref, hyp)
        total_err += err
        total_words += len(ref)
        tally = by_set.setdefault(item.get("set", "all"), [0, 0])
        tally[0] += err
        tally[1] += len(ref)
        if err:
            lines.append(f"  {item['file']} ({item.get('set', '')})  said: {item['text']}\n          heard: {heard}")
    wer = total_err / max(total_words, 1)
    wrong = len(lines)
    report = [f"Hearing check {date.today()}  model={model}  hints={'on' if prompt else 'off'}",
              f"{len(items)} sentences, {total_words} words: WER {wer:.1%}, {wrong} sentences with a mistake, "
              f"median {np.median(times[1:] or times):.2f} s each (first, with loading: {times[0]:.1f} s)"]
    # "command" sentences are held out: tune on "general" only, judge on "command".
    report += [f"  {name}: WER {e / max(n, 1):.1%} over {n} words" for name, (e, n) in sorted(by_set.items())] + [""]
    report += lines or ["  Every sentence heard right."]
    text = "\n".join(report)
    print(text)
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{date.today()}-hearing-{label}.txt"
    path.write_text(text + "\n")
    print(f"\nSaved {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
