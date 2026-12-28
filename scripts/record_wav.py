"""Record the mic to a 16 kHz mono 16-bit WAV, for testing the other scripts with --file.

Run:  uv run scripts/record_wav.py out.wav --seconds 120
"""

import argparse
import sys
import wave
from pathlib import Path

import sounddevice as sd

SAMPLE_RATE = 16000


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("--seconds", type=float, default=60)
    args = parser.parse_args()
    print(f"Recording {args.seconds:.0f} s to {args.out} ...", flush=True)
    audio = sd.rec(int(args.seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    if not audio.any():
        print("FAIL: the microphone returned pure silence (mic permission blocked).")
        return 1
    with wave.open(str(args.out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(audio.tobytes())
    print(f"Saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
