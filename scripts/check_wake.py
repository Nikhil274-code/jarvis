"""Phase 2 check: say "Jarvis" and watch it wake.

Run:  uv run scripts/check_wake.py             live; prints AWAKE on each detection (Ctrl+C to quit)
      uv run scripts/check_wake.py --scores    also prints a live score bar, for tuning the threshold
      uv run scripts/check_wake.py --file x.wav   score a 16 kHz mono 16-bit WAV instead of the mic
"""

import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.audio.mic import Mic  # noqa: E402
from jarvis.audio.wakeword import FRAME_SAMPLES, SAMPLE_RATE, WakeWordListener, load_wakeword_model  # noqa: E402
from jarvis.config import load_config  # noqa: E402


def score_file(config: dict, path: Path) -> int:
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError(f"{path} must be 16 kHz mono 16-bit; got "
                             f"{w.getframerate()} Hz, {w.getnchannels()} ch, {8 * w.getsampwidth()}-bit")
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    # Pad with a second of silence each side: the model needs context before and after.
    pad = np.zeros(SAMPLE_RATE, dtype=np.int16)
    audio = np.concatenate([pad, audio, pad])
    model, key = load_wakeword_model(config["wakeword"])
    scores = [float(model.predict(audio[i:i + FRAME_SAMPLES])[key])
              for i in range(0, len(audio) - FRAME_SAMPLES + 1, FRAME_SAMPLES)]
    peak = max(scores)
    woke = peak >= config["wakeword"]["threshold"]
    print(f"{path.name}: peak score {peak:.3f} -> {'WAKES' if woke else 'no wake'}")
    return 0


def live(config: dict, show_scores: bool) -> int:
    mic = Mic(config)
    listener = WakeWordListener(config, mic)
    print(f"Listening for 'Jarvis' (threshold {listener.threshold}, "
          f"{listener.patience} frames). Ctrl+C to quit.")

    def bar(score: float):
        if score >= 0.02:
            print(f"  {score:5.3f} {'#' * int(score * 40)}")

    try:
        mic.start()
        while True:
            score = listener.wait(on_score=bar if show_scores else None)
            print(f"[{time.strftime('%H:%M:%S')}] AWAKE  (score {score:.2f})")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        mic.stop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scores", action="store_true")
    parser.add_argument("--file", type=Path, nargs="+")
    args = parser.parse_args()
    config = load_config()
    if args.file:
        for f in args.file:
            score_file(config, f)
        return 0
    return live(config, args.scores)


if __name__ == "__main__":
    sys.exit(main())
