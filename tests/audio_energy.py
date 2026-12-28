"""Listening for "Jarvis" at a fraction of the work must hear what it heard before (jarvis/audio). The real models on made-up sound and,
where there are any, the user's own recordings; a pretend microphone. Nothing is recorded or played; under a minute.

    .venv/bin/python tests/audio_energy.py [folder with the recordings, else data/voice]
"""
import io
import math
import os
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from scipy.io import wavfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from openwakeword.model import Model  # noqa: E402

from jarvis.audio import mic as mic_module, power, wakeword  # noqa: E402
from jarvis.audio.mic import BLOCK, Mic  # noqa: E402
from jarvis.audio.recorder import Recorder  # noqa: E402
from jarvis.config import ROOT, load_config  # noqa: E402
from jarvis.ui import events  # noqa: E402

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:300]}]"), file=sys.__stdout__)


config = load_config()
ww = config["wakeword"]
rng = np.random.default_rng(7)
FRAME = wakeword.FRAME_SAMPLES
frames_of = lambda x: [x[i:i + FRAME] for i in range(0, len(x) - FRAME + 1, FRAME)]  # noqa: E731
hiss = lambda seconds, level=20: rng.normal(0, level, int(seconds * 16000))  # noqa: E731
int16 = lambda x: np.clip(x, -32768, 32767).astype(np.int16)  # noqa: E731
folder = Path(next((a for a in sys.argv[1:] if a != "-v"), ROOT / "data" / "voice"))
mine = [wavfile.read(p)[1].astype(float) for p in (sorted(folder.glob("live/*_request.wav"))[-160:][::16])]
others = [wavfile.read(p)[1].astype(float) for p in sorted(folder.glob("negative_synth/*.wav"))[::60]]
if not mine or not others:
    print(f"NOT TESTED on recordings: there are none in {folder}")

# ---- the same scores as openWakeWord's own code, with the same detector judging every frame
scorer, key = wakeword.load_wakeword_model(ww)
folder_ = ROOT / ww["model_dir"]
theirs = Model(wakeword_models=[str(folder_ / f"{ww['model']}.onnx")], inference_framework="onnx",
               melspec_model_path=str(folder_ / "melspectrogram.onnx"),
               embedding_model_path=str(folder_ / "embedding_model.onnx"), custom_verifier_threshold=0.0)
theirs.custom_verifier_models[key] = scorer._detector
check("the fast scorer is what this configuration uses", isinstance(scorer, wakeword.WakeScorer), type(scorer))
t = np.arange(4 * 16000) / 16000
SOUNDS = {"zeros": np.zeros(32000), "hiss": hiss(3), "loud noise": hiss(3, 9000), "clipping": hiss(2, 60000),
          "tones": 9000 * np.sin(2 * np.pi * (200 + 300 * t) * t), "a click": np.eye(1, 24000, 9000)[0] * 32000,
          "you": np.concatenate([hiss(1), *mine[:5]]), "others": np.concatenate([hiss(1), *others[:5]])}
worst = {}
for name, sound in SOUNDS.items():
    theirs.reset(), scorer.reset()
    a, b = (np.array([float(m.predict(f)[key]) for f in frames_of(int16(sound))]) for m in (theirs, scorer))
    worst[name] = np.abs(a - b).max()
check("every frame's score is openWakeWord's, to 0.001", max(worst.values()) < 1e-3, worst)
sound = int16(np.concatenate([hiss(2), *mine[:2], *others[:2], hiss(4), hiss(1, 3000)]))
for n in (1, 3, 12, 13, 14, 25):
    theirs.reset(), scorer.reset()
    f = frames_of(sound)
    for x in f[:20]:
        theirs.predict(x), scorer.predict(x)
    kept, after = f[30:30 + n], f[30 + n:30 + n + 12]  # frames 20-29 were dropped, as after a long silence
    for x in kept:
        theirs.predict(x)
    scorer.hear(kept)
    gap = max(abs(float(theirs.predict(x)[key]) - scorer.predict(x)[key]) for x in after)
    check(f"{n} kept frames taken in at once count as heard one by one", gap < 1e-3, gap)


# ---- the listener on a pretend microphone
class Over(Exception):
    pass


def fed(sound, listen=None, then=None, **mic_config):
    """wait() over the sound: (seconds until it woke or None, the listener, what then(mic) gave)."""
    mic = Mic({"audio": {"allow_sleep": False, **mic_config}})
    mic._stream, mic._on = object(), True
    blocks = iter(sound[:len(sound) // BLOCK * BLOCK].reshape(-1, BLOCK, 1))
    taken, read = [0], mic.read

    def feeding(n):
        while mic._have < n:
            block = next(blocks, None)
            if block is None:
                raise Over
            mic._on_audio(block, BLOCK, None, None)
            taken[0] += BLOCK
        return read(n)
    mic.read = feeding
    listen = listen or listener
    listen.mic = mic
    try:
        with redirect_stdout(io.StringIO()):
            listen.wait()
    except Over:
        return None, None
    return taken[0], then(mic) if then else None


listener = wakeword.WakeWordListener(config, None)
heard = [fed(int16(np.concatenate([hiss(12), clip, hiss(1)])))[0] for clip in mine]
check("your recorded wake-ups wake it out of a long silence", all(heard), heard)
check("other people don't", not any(fed(int16(np.concatenate([hiss(4), c, hiss(1)])))[0] for c in others))
real = listener.model


class Says:
    """In place of the model: "Jarvis" the first time a loud frame came `late` frames ago."""
    def __init__(self, late): self.late, self.loud, self.scored, self.took = late, None, 0, 0
    def reset(self): pass
    def hear(self, frames): self.took += len(frames)
    def predict(self, f):
        self.scored += 1
        if self.loud is None and wakeword._level(f) > .02: self.loud = self.scored
        return {key: 0.9 if self.loud and self.scored >= self.loud + self.late else 0.0}


spoken = int16(np.concatenate([hiss(6), hiss(3, 5000), hiss(1)]))
listener.model, listener.vad = Says(6), SimpleNamespace(predict=lambda f, frame_size=0: float(wakeword._level(f) > .02))
want = {}
at, after = fed(spoken, then=lambda mic: np.concatenate([mic.read(BLOCK) for _ in range(60)]))
start = next(i for i in range(len(spoken)) if np.array_equal(spoken[i:i + 400], after[:400]))
frames_read = at // FRAME * FRAME
check("the recorder gets every sample from half a second before the wake on, none lost or doubled",
      np.array_equal(after, spoken[start:start + len(after)]) and frames_read - start == 6 * FRAME, (at, start))
check("the silence kept before the first sound is taken in", listener.model.took == 25, listener.model.took)
asked = []
listener.model = Says(10 ** 9)
listener.vad = SimpleNamespace(predict=lambda f, frame_size=0: asked.append(1) or float(wakeword._level(f) > .02))
fed(int16(hiss(8, 5000)))
check("every loud frame goes to the speech detector, which remembers what it heard", len(asked) == 8 * 16000 // BLOCK * BLOCK // FRAME, len(asked))
listener.model = Says(10 ** 9)
fed(int16(np.concatenate([hiss(.4, 5000), hiss(8)])))
check("scoring stops 1.5 s after the last sound", 19 <= listener.model.scored <= 25, listener.model.scored)

# ---- the microphone's buffer
mic = Mic({"audio": {"allow_sleep": False}})
try:
    mic.read(1); check("read() before start() is an error", False)
except RuntimeError:
    check("read() before start() is an error", True)
mic._stream, mic._on = object(), True
stream, got, tapped = int16(hiss(20, 5000)), [], []
mic.taps.append(tapped.append)
woken, wait = [], mic._ready.wait
mic._ready.wait = lambda timeout=None: (wait(timeout), woken.append(1))[0]


def push():
    for i in range(0, len(stream), BLOCK):
        mic._on_audio(stream[i:i + BLOCK, None], BLOCK, None, None)
        time.sleep(0.0005)


pushing = threading.Thread(target=push)
pushing.start()
sizes = [1280, 480, 1280, 1, 4000, 1280] * 20
for n in sizes:
    got.append(mic.read(n))
check("read() gives exactly the stream, in any sizes", [len(g) for g in got] == sizes
      and np.array_equal(np.concatenate(got), stream[:sum(sizes)]))
check("and is woken when it has enough, not at every block", len(woken) <= len(sizes), len(woken))
mic.unread(got[-1])
check("unread() audio comes first", np.array_equal(mic.read(1280), got[-1]))
pushing.join()
check("a recording's tap gets every block at once", len(tapped[0]) == BLOCK and np.array_equal(np.concatenate(tapped), stream))
mic.drain()
check("drain() leaves nothing", mic._have == 0 and not mic._blocks)
levels, events._ui = [], SimpleNamespace(level=lambda *a: levels.append(a), send=lambda m: None)
for state, shown in (("asleep", 0), ("listening", 1), ("thinking", 0)):
    levels.clear(); events.state(state); mic._push(stream[:BLOCK])
    check(f"the level is worked out only when it is shown ({state})", len(levels) == shown, levels)
events._ui = None


# ---- a stream that dies
class PortAudio:
    """In place of sounddevice. Streams opened give audio while `alive`; refuse: how many openings fail."""
    PortAudioError = type("PortAudioError", (Exception,), {})

    def __init__(self): self.opened, self.closed, self.fresh, self.alive, self.refuse, self.latency = 0, 0, 0, True, 0, None
    def query_devices(self, device, kind): return {"default_samplerate": 48000.0, "default_low_input_latency": 2057 / 48000}
    def _terminate(self): self.fresh += 1
    def _initialize(self): pass

    def InputStream(self, callback, blocksize, latency, **k):  # noqa: N802
        if self.refuse:
            self.refuse -= 1
            raise self.PortAudioError("no such device")
        self.opened, self.latency, over = self.opened + 1, latency, threading.Event()

        def run():
            while not over.wait(.005):
                if self.alive:
                    callback(np.ones((blocksize, 1), np.int16), blocksize, None, None)
        end = lambda: (over.set(), setattr(self, "closed", self.closed + 1))  # noqa: E731
        return SimpleNamespace(start=threading.Thread(target=run, daemon=True).start, stop=over.set, abort=over.set, close=end)


mic_module.sd, real_sd = PortAudio(), mic_module.sd
pa = mic_module.sd
mic_module.DEAD_SECONDS, mic_module.RETRY_SECONDS, naps = .3, .6, mic_module.time
mic_module.time = SimpleNamespace(monotonic=time.monotonic, sleep=lambda s: time.sleep(min(s, .5)))
with redirect_stdout(io.StringIO()) as said:
    mic = Mic({"audio": {"allow_sleep": False}})
    mic.start(); mic.read(1280)
    check("a live microphone is left alone", not mic.revive(1) and pa.opened == 1)
    pa.alive = False; time.sleep(.05); mic.drain()
    threading.Timer(.5, lambda: setattr(pa, "alive", True)).start()
    began = time.monotonic()
    check("read() reopens a stream that died, and goes on", len(mic.read(1280)) == 1280 and pa.opened >= 2, pa.opened)
    check("soon", time.monotonic() - began < 2, time.monotonic() - began)
    check("closing each dead stream once", pa.closed == pa.opened - 1, (pa.closed, pa.opened))
    pa.alive = False; time.sleep(.05)
    check("revive() after a wake from sleep reopens it", mic.revive(.05) and not mic.revive.__self__.paused.is_set())
    fresh = pa.fresh
    check("one that stays silent is opened with a fresh device list", mic.revive(.05) and pa.fresh == fresh + 1, pa.fresh)
    pa.refuse, pa.alive = 3, True
    pa.alive = False
    check("no microphone at all: it says so and carries on", not mic.revive(.05) and mic._on, said.getvalue()[-200:])
    pa.alive = True; mic.drain()
    check("and the next read() finds the one plugged in since", len(mic.read(1280)) == 1280)
    mic.pause(); opened = pa.opened
    check("a paused microphone isn't revived", not mic.revive(.05) and pa.opened == opened)
    late = threading.Timer(.8, mic.resume); late.start(); mic.drain()
    check("read() waits out a pause, longer than a dead stream's limit", len(mic.read(1280)) == 1280 and pa.opened == opened + 1)
    mic.stop()
# What PortAudio makes of the latency asked for (pa_mac_core.c, CalculateOptimalBufferSize), and what fits a block.
fixed = 1993  # frames of the built-in microphone's own latency; its lowest is 64 more
buffer = max(1, math.ceil(math.ceil(pa.latency * 16000 - fixed) / BLOCK)) * BLOCK
check("the hardware's buffer is one block long: 30 ms, 1440 frames at 48 kHz", buffer == 1440, buffer)
pa.query_devices = lambda *a: {"default_samplerate": 16000.0, "default_low_input_latency": .01}
check("a 16 kHz headset is left as it was", mic._latency() == "high")
mic_module.sd, mic_module.time = real_sd, naps

# ---- sleep
check("sleep can be allowed and disallowed, and CoreAudio says so", power.allow_sleep(True) and not power.allow_sleep(False))


def held():
    out = subprocess.run(["pmset", "-g", "assertions"], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if f"pid {os.getpid()}(" in line and "PreventUserIdleSystemSleep" in line]


check("nothing held to begin with", not held(), held())
power.hold("a talk"); power.hold("a talk"); power.hold("a task")
one = held()
power.release("a talk"); power.release("a task")
two = held()
power.release("a talk")
check("held once while anything holds it, and let go after the last", (len(one), len(two), len(held())) == (1, 1, 0), (one, two, held()))
try:
    power.release("a talk"); check("a release too many is an error", False)
except ValueError:
    check("a release too many is an error", True)

print(f"{good} of {good + bad} hold\n" + ("ALL PASSED" if not bad else f"{bad} FAILED"))
sys.exit(bool(bad))
