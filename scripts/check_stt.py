"""Phase 3 check: wake word -> record until you stop talking -> transcript.

Run:  uv run scripts/check_stt.py               live: say "hey jarvis", then your request
      uv run scripts/check_stt.py --file x.wav  run the recorder + Whisper on a 16 kHz mono WAV
"""

import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.audio.recorder import FRAME_SAMPLES, SAMPLE_RATE, Recorder  # noqa: E402
from jarvis.audio.stt import Transcriber  # noqa: E402
from jarvis.config import load_config  # noqa: E402


def wav_frames(path: Path, lead_silence: float, tail_silence: float):
    with wave.open(str(path)) as w:
        if (w.getframerate(), w.getnchannels(), w.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError(f"{path} must be 16 kHz mono 16-bit")
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    audio = np.concatenate([np.zeros(int(lead_silence * SAMPLE_RATE), np.int16), audio,
                            np.zeros(int(tail_silence * SAMPLE_RATE), np.int16)])
    for i in range(0, len(audio) - FRAME_SAMPLES + 1, FRAME_SAMPLES):
        yield audio[i:i + FRAME_SAMPLES]


def run(recorder: Recorder, stt: Transcriber, frames=None):
    t = time.time()
    audio = recorder.record(drain=False) if frames is None else recorder.capture(frames)
    if audio is None:
        print("No speech heard.")
        return
    print(f"Captured {len(audio) / SAMPLE_RATE:.1f} s of speech")
    t = time.time()
    text = stt.transcribe(audio)
    print(f"Transcript ({time.time() - t:.2f} s): {text!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", type=Path, nargs="+")
    args = parser.parse_args()
    config = load_config()
    stt = Transcriber(config)
    stt.preload()

    if args.file:
        recorder = Recorder(config)
        for f in args.file:
            print(f"\n== {f.name}")
            run(recorder, stt, wav_frames(f, lead_silence=1.0, tail_silence=2.0))
        return 0

    from jarvis.audio.mic import Mic
    from jarvis.audio.wakeword import WakeWordListener
    mic = Mic(config)
    listener, recorder = WakeWordListener(config, mic), Recorder(config, mic)
    try:
        mic.start()
        while True:
            print("\nSay 'hey jarvis'... (Ctrl+C to quit)")
            listener.wait()
            print("Awake — speak now.")
            run(recorder, stt)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        mic.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
