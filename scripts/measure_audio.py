"""What listening for "Jarvis" costs, on made-up sound. Never opens the microphone and plays nothing.

    .venv/bin/python scripts/measure_audio.py                      CPU time per hour of audio, fed as fast as it is taken
    .venv/bin/python scripts/measure_audio.py --real-time 20       CPU and thread switches at the speed of a real mic
    .venv/bin/python scripts/measure_audio.py --against FOLDER     the same for another copy of Jarvis's code, in turn

The Mac is never idle, so copies are compared by turns and the median round is given. The hardware's own wake-ups
aren't in it: they depend on the buffer Mic asks for (Mic._latency).
"""

import argparse
import json
import resource
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

RATE, BLOCK = 16000, 480
ROOT = Path(__file__).resolve().parent.parent
VOICES = Path("data/voice/negative_synth")  # other people's sentences (scripts/train_my_voice.py)


def sounds(seconds: int, voices: Path) -> dict[str, np.ndarray]:
    from scipy.io import wavfile
    rng = np.random.default_rng(0)
    n = seconds * RATE
    t = np.arange(n) / RATE
    room = rng.normal(0, 30, n)
    hum = np.convolve(rng.normal(0, 1, n + 63), np.hanning(64), "valid")
    fan = hum / hum.std() * 500
    said, clips = np.zeros(0), sorted(voices.glob("*_text*.wav"))
    for i in rng.permutation(len(clips)):
        if len(said) >= n:
            break
        said = np.concatenate([said, wavfile.read(clips[i])[1].astype(float), np.zeros(RATE // 4)])
    if len(said) < n:
        raise SystemExit(f"not enough speech in {voices}; --voices FOLDER")
    chord = 220 * 2 ** (np.array([0, 3, 7, 12])[:, None] / 12 + np.floor(t / 2) % 4 / 6)
    notes = np.sin(2 * np.pi * np.cumsum(chord, axis=1) / RATE).sum(0) * (0.4 + 0.6 * np.exp(-(t % .5) * 5))
    drum = rng.normal(0, 1, n) * np.exp(-(t % .5) * 40)
    music = notes * 1200 + drum * 4000
    return {k: np.clip(v[:n] + room, -32768, 32767).astype(np.int16)
            for k, v in {"silence": 0 * t, "fan": fan, "speech": said, "music": music}.items()}


class Over(Exception):
    pass


def listener(code: Path):
    """This code's WakeWordListener on a mic that is fed by hand: (listener, mic)."""
    sys.path.insert(0, str(code))
    from jarvis.audio.mic import Mic
    from jarvis.audio.wakeword import WakeWordListener
    from jarvis.config import load_config
    config = load_config()
    mic = Mic(config)
    mic._stream, mic._on = object(), True
    return WakeWordListener(config, mic), mic


def feed(listen, mic, audio: np.ndarray, real_time: bool = False) -> tuple[list[tuple[float, float]], float]:
    """Runs wait() over the audio, block by block as the microphone hands it over: ([(second, score) of each wake],
    share of the frames skipped as silence)."""
    blocks = iter(audio[:len(audio) // BLOCK * BLOCK].reshape(-1, BLOCK, 1))
    read, wakes, taken = type(mic).read, [], [0]
    listen._frames = listen._skipped = 0

    def fed(n):
        have = 0
        while have < n:  # at least as much as is asked for, whatever is still buffered
            block = next(blocks, None)
            if block is None:
                raise Over
            mic._on_audio(block, BLOCK, None, None)
            taken[0] += BLOCK
            have += BLOCK
        return read(mic, n)

    def by_the_clock():
        due = time.monotonic()
        for block in blocks:
            due += BLOCK / RATE
            time.sleep(max(0, due - time.monotonic()))
            mic._on_audio(block, BLOCK, None, None)
        over.set()
        mic._on_audio(np.zeros((RATE, 1), np.int16), RATE, None, None)  # lets the last read() return

    over = threading.Event()
    if real_time:
        threading.Thread(target=by_the_clock, daemon=True).start()
        listen.wait(until=over)
    else:
        mic.read = fed
        try:
            while True:
                score = listen.wait()
                wakes.append((taken[0] / RATE, score))
        except Over:
            pass
        finally:
            del mic.read
    return wakes, listen._skipped / max(1, listen._frames)


def measure(code: Path, seconds: int, real_time: int, voices: Path) -> dict:
    import contextlib
    listen, mic = listener(code)
    out = {}
    with contextlib.redirect_stdout(sys.stderr):
        for name, audio in sounds(real_time or seconds, voices).items():
            feed(listen, mic, audio[:RATE * 3])  # warm up
            mic.drain()
            before = resource.getrusage(resource.RUSAGE_SELF)
            _, skipped = feed(listen, mic, audio, bool(real_time))
            after = resource.getrusage(resource.RUSAGE_SELF)
            length = len(audio) / RATE
            cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
            switches = after.ru_nvcsw + after.ru_nivcsw - before.ru_nvcsw - before.ru_nivcsw
            out[name] = {"cpu": cpu / length, "switches": switches / length, "skipped": skipped}
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=int, default=120, help="of each sound")
    parser.add_argument("--real-time", type=int, default=0, metavar="SECONDS")
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--against", type=Path)
    parser.add_argument("--voices", type=Path, default=ROOT / VOICES)
    parser.add_argument("--one", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.one:
        print(json.dumps(measure(args.one, args.seconds, args.real_time, args.voices)))
        return
    codes = [c.resolve() for c in (args.against, ROOT) if c]
    rounds: dict[Path, list[dict]] = {c: [] for c in codes}
    for _ in range(args.rounds):
        for code in codes:
            done = subprocess.run([sys.executable, __file__, "--one", str(code), "--seconds", str(args.seconds),
                                   "--real-time", str(args.real_time), "--voices", str(args.voices)],
                                  cwd=code, stdout=subprocess.PIPE, text=True, check=True)
            rounds[code].append(json.loads(done.stdout.splitlines()[-1]))
    for code in codes:
        print(code)
        for name in rounds[code][0]:
            of = {k: statistics.median(r[name][k] for r in rounds[code]) for k in ("cpu", "switches", "skipped")}
            low, high = (f(r[name]["cpu"] for r in rounds[code]) for f in (min, max))
            print(f"  {name:8} {of['cpu'] * 3600:6.1f} s CPU per hour ({of['cpu']:.2%}; rounds {low:.2%}-{high:.2%})"
                  + (f"  {of['switches']:5.0f} thread switches a second" if args.real_time else "")
                  + f"  skipped {of['skipped']:.0%}")


if __name__ == "__main__":
    main()
