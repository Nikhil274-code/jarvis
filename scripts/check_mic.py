"""Phase 1 check: record a few seconds from the mic, report the level, play it back.

Run:  uv run scripts/check_mic.py            (records 3 s, then plays it back)
      uv run scripts/check_mic.py --seconds 5 --no-playback
"""

import argparse
import sys
from pathlib import Path

import numpy as np
import sounddevice as sd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.config import load_config  # noqa: E402

# macOS hands a denied-permission process a stream of exact zeros instead of an error.
SILENT_PEAK = 1e-6
QUIET_RMS_DB = -60.0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=3.0)
    parser.add_argument("--no-playback", action="store_true")
    args = parser.parse_args()

    audio_cfg = load_config()["audio"]
    rate = audio_cfg["sample_rate"]
    device = audio_cfg.get("input_device")

    info = sd.query_devices(device, "input")
    print(f"Microphone: {info['name']}  ({rate} Hz mono)")
    print(f"Recording {args.seconds:.0f} s — say something now...")

    recording = sd.rec(int(args.seconds * rate), samplerate=rate, channels=1,
                       dtype="float32", device=device)
    sd.wait()
    samples = recording[:, 0]

    peak = float(np.max(np.abs(samples)))
    rms = float(np.sqrt(np.mean(samples**2)))
    rms_db = 20 * np.log10(rms) if rms > 0 else float("-inf")
    print(f"Peak: {peak:.4f}   Loudness: {rms_db:.1f} dBFS")

    if peak < SILENT_PEAK:
        print("\nFAIL: the microphone returned pure silence.")
        print("macOS is blocking mic access for the app running this script.")
        print("Open System Settings → Privacy & Security → Microphone and turn it on")
        print("for your terminal app (Terminal, iTerm, VS Code or Claude), then rerun.")
        return 1
    if rms_db < QUIET_RMS_DB:
        print("\nWARNING: very quiet. Mic works, but check the input level in "
              "System Settings → Sound → Input, or speak closer.")
    else:
        print("\nOK: microphone is working.")

    if not args.no_playback:
        print("Playing it back...")
        sd.play(samples, rate)
        sd.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
