"""Always-on "Jarvis" detector built on openWakeWord (ONNX, CPU)."""

import collections
import threading
import time
from pathlib import Path

import numpy as np
from openwakeword.model import Model
from openwakeword.utils import AudioFeatures
from openwakeword.vad import VAD

from jarvis.audio import echo
from jarvis.audio.mic import Mic
from jarvis.audio.wake_stream import WakeScorer
from jarvis.config import ROOT

# openWakeWord scores audio in 80 ms frames at 16 kHz.
FRAME_SAMPLES = 1280
SAMPLE_RATE = 16000
NEAR_MISS = 0.1
# The model fires 0.1-0.4 s after "hey jarvis" ends; words said straight after it in that gap would
# be lost ("What time is it?" heard as "What is it?"), so this much is handed back to the recorder.
HANDBACK_SECONDS = 0.5
# Audio kept from just before each wake-up (last_wake): long enough to hold all of "hey jarvis".
WAKE_CLIP_SECONDS = 2.0
# Loudest 80 ms frame (RMS, full scale 1.0) a wake-up needs in that clip. Your quietest recorded
# "hey jarvis" peaked at 0.029; a false wake on a near-silent room peaked at 0.005.
MIN_WAKE_LEVEL = 0.01
# Below this level (well under MIN_WAKE_LEVEL, which any real wake-up must reach) a frame is room silence
# and isn't scored: scoring every frame cost ~10% of a CPU core all day. Skipped frames are kept, and the
# first louder frame has the last SKIP_KEEP_SECONDS scored before it, so the model hears all of
# "hey jarvis" exactly as before. Scoring then carries on until SKIP_AFTER_SECONDS of silence.
SILENCE_LEVEL = 0.006
# Above that level, a frame still counts as quiet when the speech detector (Silero, ~0.1 ms a frame) hears
# no voice in it: a fan or typing kept the wake model running all day. Low on purpose: every recorded
# wake-up that passes MIN_WAKE_LEVEL scored at least 0.3 somewhere in it.
SPEECH_GATE = 0.2
# Every frame above SILENCE_LEVEL goes to the speech detector, even in the middle of speech: it remembers what it heard.
# Asking it only twice a second while voice went on lost 4 of 718 wake-ups in noise and music (2026-12-24).
SKIP_KEEP_SECONDS = 2.0
SKIP_AFTER_SECONDS = 1.5
STATS_EVERY_SECONDS = 1800


class _PCMBuffer:
    """openWakeWord's raw-audio history as one numpy array instead of a deque of 160,000 Python ints.
    Its own code turned the whole deque into a list on every 80 ms frame to use the last 1,760 samples:
    about half of Jarvis's idle CPU. The samples handed on are the same, so scores don't change."""

    def __init__(self, maxlen: int):
        self.maxlen = maxlen
        self.samples = np.empty(0, dtype=np.int16)

    def extend(self, x):
        x = np.asarray(x).astype(np.int16)
        self.samples = np.concatenate((self.samples[-(self.maxlen - len(x)):] if len(x) < self.maxlen
                                       else self.samples[:0], x[-self.maxlen:]))

    def clear(self):
        self.samples = self.samples[:0]

    def __len__(self):
        return len(self.samples)

    def tail(self, n: int) -> np.ndarray:
        return self.samples[-n:]


def _buffer_raw_data(self, x):
    if not isinstance(self.raw_data_buffer, _PCMBuffer):
        self.raw_data_buffer = _PCMBuffer(self.raw_data_buffer.maxlen)
    self.raw_data_buffer.extend(x)


def _streaming_melspectrogram(self, n_samples):
    """openWakeWord's own, reading the array's tail rather than copying the whole history."""
    if len(self.raw_data_buffer) < 400:
        raise ValueError("The number of input frames must be at least 400 samples @ 16khz (25 ms)!")
    self.melspectrogram_buffer = np.vstack(
        (self.melspectrogram_buffer, self._get_melspectrogram(self.raw_data_buffer.tail(n_samples + 160 * 3))))
    if self.melspectrogram_buffer.shape[0] > self.melspectrogram_max_len:
        self.melspectrogram_buffer = self.melspectrogram_buffer[-self.melspectrogram_max_len:, :]


AudioFeatures._buffer_raw_data = _buffer_raw_data
AudioFeatures._streaming_melspectrogram = _streaming_melspectrogram


def _level(frame: np.ndarray) -> float:
    return float(np.sqrt(np.mean((frame.astype(np.float32) / 32768) ** 2)))


class NumpyVerifier:
    """The voice verifier (flatten -> StandardScaler -> LogisticRegression) worked out with numpy. Loading
    the trained scikit-learn pipeline imported scikit-learn, 64 MB kept for as long as Jarvis runs, to do
    one multiply-add per frame. Its numbers are saved next to the .pkl as a .npz, made from it once."""

    def __init__(self, pkl_path: Path):
        npz = pkl_path.with_suffix(".npz")
        if not npz.exists() or npz.stat().st_mtime < pkl_path.stat().st_mtime:
            import pickle  # once per retraining: this load imports scikit-learn
            pipeline = pickle.load(open(pkl_path, "rb"))
            scaler, clf = pipeline.named_steps["standardscaler"], pipeline.named_steps["logisticregression"]
            np.savez(npz, mean=scaler.mean_, scale=scaler.scale_, coef=clf.coef_[0], intercept=clf.intercept_[0])
            print(f"[wakeword] saved the voice verifier's numbers to {npz.name}")
        v = np.load(npz)
        self.mean, self.scale, self.coef, self.intercept = v["mean"], v["scale"], v["coef"], float(v["intercept"])

    def predict_proba(self, x) -> np.ndarray:
        flat = np.stack([np.asarray(i).flatten() for i in x])
        z = ((flat - self.mean) / self.scale) @ self.coef + self.intercept
        p = 1.0 / (1.0 + np.exp(-z))
        return np.stack([1 - p, p], axis=1)


class NumpyDetector:
    """The "Jarvis" detector trained on the user's voice (scripts/train_my_voice.py): a few small networks over
    openWakeWord's latest speech embeddings, averaged, in numpy for the same reason as NumpyVerifier."""

    def __init__(self, numbers):
        self.mean, scale = numbers["mean"], numbers["scale"]
        count = sum(1 for k in numbers if k.startswith("w"))
        # Side by side as one network, the scaling folded into its weights: a sixth of the time per frame.
        w, b, v, c = ([numbers[f"{k}{i}"] for i in range(count)] for k in "wbvc")
        self.w = np.hstack(w) / scale[:, None]
        self.b = np.concatenate(b) - self.mean @ self.w
        self.v = np.concatenate(v) / count
        self.c = np.mean(c) - float(numbers["shift"])

    def log_odds(self, rows: np.ndarray) -> np.ndarray:
        return np.maximum(rows @ self.w + self.b, 0) @ self.v + self.c

    def predict_proba(self, x) -> np.ndarray:
        # openWakeWord passes its last 16 embeddings; the detector was trained on the latest few.
        rows = np.stack([np.asarray(i).flatten()[-len(self.mean):] for i in x])
        p = 1.0 / (1.0 + np.exp(-np.clip(self.log_odds(rows), -50, 50)))
        return np.stack([1 - p, p], axis=1)


class _OpenWakeWord(Model):
    def hear(self, frames):
        for frame in frames:
            self.predict(frame)


def load_wakeword_model(cfg: dict) -> tuple[Model | WakeScorer, str]:
    """Build the wake-word model from config. Returns (model, score key)."""
    model_dir = ROOT / cfg["model_dir"]
    model_path = model_dir / f"{cfg['model']}.onnx"
    needed = [model_path, model_dir / "melspectrogram.onnx", model_dir / "embedding_model.onnx"]
    missing = [p.name for p in needed if not p.exists()]
    if missing:
        raise FileNotFoundError(
            f"Wake-word files missing from {model_dir}: {', '.join(missing)}. "
            f"Run: uv run scripts/download_models.py"
        )
    key = Path(model_path).stem
    verifier = None
    if cfg.get("verifier"):
        verifier_path = ROOT / cfg["verifier"]
        if not verifier_path.exists():
            raise FileNotFoundError(f"Voice verifier {verifier_path} is missing. "
                                    f"Run: uv run scripts/train_my_voice.py, or set wakeword.verifier: null")
        verifier = (NumpyDetector(dict(np.load(verifier_path))) if verifier_path.suffix == ".npz"
                    else NumpyVerifier(verifier_path))
    threshold = float(cfg.get("verifier_threshold", 0.2))
    if isinstance(verifier, NumpyDetector) and threshold <= 0:
        return WakeScorer(model_dir / "melspectrogram.onnx", model_dir / "embedding_model.onnx", verifier, key), key
    model = _OpenWakeWord(
        wakeword_models=[str(model_path)],
        inference_framework="onnx",
        melspec_model_path=str(model_dir / "melspectrogram.onnx"),
        embedding_model_path=str(model_dir / "embedding_model.onnx"),
        # Frames the stock model scores above this go to the verifier, whose score replaces it.
        custom_verifier_threshold=threshold,
    )
    if verifier is not None:
        model.custom_verifier_models[key] = verifier
    return model, key


class WakeWordListener:
    """Reads the shared mic and blocks in wait() until the wake word is heard."""

    def __init__(self, config: dict, mic: Mic):
        ww = config["wakeword"]
        if config["audio"]["sample_rate"] != SAMPLE_RATE:
            raise ValueError(f"openWakeWord needs {SAMPLE_RATE} Hz audio, "
                             f"config has {config['audio']['sample_rate']}")
        self.threshold = float(ww["threshold"])
        # Consecutive frames above threshold required; filters one-frame blips like coughs.
        self.patience = int(ww["patience_frames"])
        self.mic = mic
        self.model, self.key = load_wakeword_model(ww)
        # Its own speech detector: the recorder's keeps state between its own frames.
        self.vad = VAD(model_path=str(ROOT / ww["model_dir"] / "silero_vad.onnx"))
        self.last_wake: np.ndarray | None = None  # int16 audio of the latest wake-up
        # What Jarvis played in the last few seconds (StreamingSpeaker.recent_sound), or None. Set by the app.
        self.own_sound = lambda: None
        self._frames = self._skipped = 0
        self._stats_from = time.monotonic()

    def _count(self, skipped: bool):
        """Every half hour, how much of the time the check was skipped: shows the saving is real."""
        self._frames += 1
        self._skipped += skipped
        if time.monotonic() - self._stats_from >= STATS_EVERY_SECONDS:
            print(f"[wakeword] skipped {self._skipped / self._frames:.0%} of the last "
                  f"{STATS_EVERY_SECONDS // 60} min as silence")
            self._frames = self._skipped = 0
            self._stats_from = time.monotonic()

    def _own(self, clip: np.ndarray) -> bool:
        """Jarvis's own voice, which woke it while it spoke unasked: "Okay, I won't." scored 0.75, and what followed was
        answered as a request (2026-12-21). Only when nothing but its voice is in the clip, as clear as no other voice was
        measured; barge-in in a conversation (wait(until=...)) is left alone."""
        played = self.own_sound()
        if played is None:
            return False
        own, how = echo.own_voice(clip.astype(np.float32) / 32768, played, certain=True)
        if own:
            print(f"[wakeword] woken by my own voice ({how}); not a wake")
        return own

    def wait(self, on_score=None, until: threading.Event | None = None,
             threshold: float | None = None) -> float | None:
        """Block until the wake word is detected. Returns the triggering score.
        Audio from before this call (e.g. Jarvis talking) is discarded first.

        on_score(score) is called for every 80 ms frame, for tuning/debug output.
        until: stop listening and return None once this event is set (checked every frame).
        threshold: overrides the configured threshold for this call.
        """
        threshold = self.threshold if threshold is None else threshold
        self.mic.drain()
        self.model.reset()
        recent = collections.deque(maxlen=round(WAKE_CLIP_SECONDS * SAMPLE_RATE / FRAME_SAMPLES))
        handback_frames = round(HANDBACK_SECONDS * SAMPLE_RATE / FRAME_SAMPLES)
        streak = 0
        peak = 0.0  # highest score this call, logged when listening over Jarvis's own voice
        near_miss = 0.0  # highest score in the current run of frames above NEAR_MISS
        skipped = collections.deque(maxlen=round(SKIP_KEEP_SECONDS * SAMPLE_RATE / FRAME_SAMPLES))
        quiet_frames, after = 0, round(SKIP_AFTER_SECONDS * SAMPLE_RATE / FRAME_SAMPLES)
        while until is None or not until.is_set():
            frame = self.mic.read(FRAME_SAMPLES)
            recent.append(frame)
            quiet = _level(frame) < SILENCE_LEVEL or self.vad.predict(frame, frame_size=640) < SPEECH_GATE
            quiet_frames = quiet_frames + 1 if quiet else 0
            self._count(quiet_frames > after)
            if quiet_frames > after:
                streak = 0
                skipped.append(frame)
                if on_score:
                    on_score(0.0)
                continue
            # Sound after silence: score the kept silence first, so the model's window is what it
            # would have been, then this frame. Only this frame's score counts.
            if skipped:
                self.model.hear(list(skipped))
                skipped.clear()
            score = float(self.model.predict(frame)[self.key])
            peak = max(peak, score)
            if on_score:
                on_score(score)
            # Log attempts that didn't make it, so the threshold can be tuned from real use.
            if score >= NEAR_MISS:
                near_miss = max(near_miss, score)
            elif near_miss:
                print(f"[wakeword] near miss (peak {near_miss:.2f}, needs {threshold})")
                near_miss = 0.0
            streak = streak + 1 if score >= threshold else 0
            if streak >= self.patience:
                # Clear the model's audio buffer so the same utterance can't re-trigger.
                self.model.reset()
                level = max(_level(f) for f in recent)
                if level < MIN_WAKE_LEVEL:
                    print(f"[wakeword] ignored a wake too quiet to be you (score {score:.2f}, level {level:.3f})")
                    streak, near_miss = 0, 0.0
                    continue
                if until is None and self._own(np.concatenate(recent)):
                    streak, near_miss = 0, 0.0
                    continue
                self.last_wake = np.concatenate(recent)
                self.mic.unread(np.concatenate(list(recent)[-handback_frames:]))
                return score
        if until is not None:
            # Barge-in over Jarvis's voice: how close "hey jarvis" got (scores under 0.2 are the stock model's,
            # above it the voice check's). Near 0 means the speaker drowns the mic and needs echo cancelling.
            print(f"[wakeword] while Jarvis spoke: highest score {peak:.2f} (needs {threshold})")
        return None
