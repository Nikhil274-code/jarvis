"""Record one spoken request: start when speech begins, stop when it ends (Silero VAD)."""

import collections
import threading
import time
from collections.abc import Iterable

import numpy as np
from openwakeword.vad import VAD

from jarvis.audio.mic import Mic
from jarvis.config import ROOT
from jarvis.ui import events

SAMPLE_RATE = 16000
FRAME_SAMPLES = 480  # 30 ms, the frame size openWakeWord's Silero VAD is tuned for
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE
UNKNOWN_WAIT = 0.25  # longest extra pause while the early transcription that decides it is still running


class Recorder:
    def __init__(self, config: dict, mic: Mic | None = None):
        rc = config["recorder"]
        self.mic = mic  # None is fine for capture() on files
        # Set to speaker.is_speaking so Jarvis never records its own voice (e.g. a timer going off
        # during a follow-up window). Time spent muted doesn't count towards start_timeout.
        self.is_muted = lambda: False
        self.speech_threshold = float(rc["speech_threshold"])
        self.start_timeout = float(rc["start_timeout_seconds"])
        self.end_silence = float(rc["end_silence_seconds"])
        self.max_seconds = float(rc["max_seconds"])
        # Audio kept from just before speech is detected, so the first syllable isn't clipped.
        self.preroll_frames = int(0.3 / FRAME_SECONDS)
        vad_path = ROOT / config["wakeword"]["model_dir"] / "silero_vad.onnx"
        if not vad_path.exists():
            raise FileNotFoundError(f"VAD model missing: {vad_path}. Run: uv run scripts/download_models.py")
        self.vad = VAD(model_path=str(vad_path))
        # Called with the audio so far at the first short pause (Transcriber.speculate), or None.
        self.on_pause = None
        self.speculate_after = float(rc.get("speculate_after_seconds", 0.3))
        # True when what was said so far trails off ("send it to Kabir and"): the pause is held open longer.
        self.sounds_unfinished = lambda: False
        self.unfinished_extra = float(rc.get("unfinished_extra_seconds", 0.9))
        self.typed = threading.Event()  # someone typed a request and waits for the follow-up window to end (jarvis/main.py)

    def record(self, start_timeout: float | None = None, drain: bool = True, give_up=None) -> np.ndarray | None:
        """Record from the shared mic. Returns float32 audio, or None if nobody spoke in time.

        drain=False keeps audio already buffered; used right after the wake word so the first
        words aren't lost. drain=True (e.g. for a yes/no answer) drops Jarvis's own question.
        give_up: an event that ends the wait for speech, not speech that has begun.
        """
        if self.mic is None:
            raise RuntimeError("Recorder was built without a Mic; use capture() for files")
        if drain:
            self.mic.drain()

        def mic_frames():
            while True:
                if self.is_muted():
                    while self.is_muted():
                        time.sleep(0.02)
                    time.sleep(0.15)  # let the room's echo die down
                    self.mic.drain()
                    continue
                yield self.mic.read(FRAME_SAMPLES)

        events.state("listening")
        audio = self.capture(mic_frames(), start_timeout, give_up)
        if audio is not None:
            events.state("thinking")
        return audio

    def _unfinished(self) -> bool | None:
        try:
            return self.sounds_unfinished()
        except Exception as e:  # only a refinement of when to stop listening
            print(f"[recorder] couldn't tell if the sentence was finished: {e}")
            return False

    def capture(self, frames: Iterable[np.ndarray], start_timeout: float | None = None, give_up=None) -> np.ndarray | None:
        """Core endpointing logic over any stream of 30 ms int16 frames (mic or file)."""
        start_timeout = self.start_timeout if start_timeout is None else start_timeout
        self.vad.reset_states()
        self.last_speech_seconds = self.last_wait = 0.0  # last_wait: listened this long before the speech began
        preroll: collections.deque[np.ndarray] = collections.deque(maxlen=self.preroll_frames)
        speech: list[np.ndarray] = []
        waited = silent = 0.0
        started = paused = False
        held = 0  # frames recorded when the end-of-speech pause was reached

        for frame in frames:
            if len(frame) != FRAME_SAMPLES:
                continue
            is_speech = self.vad.predict(frame, frame_size=FRAME_SAMPLES) >= self.speech_threshold
            if not started:
                preroll.append(frame)
                waited += FRAME_SECONDS
                if is_speech:
                    started = True
                    self.last_wait = waited
                    self.last_speech_seconds = FRAME_SECONDS
                    speech.extend(preroll)
                elif waited >= start_timeout or give_up is not None and give_up.is_set():
                    return None
                continue
            speech.append(frame)
            if is_speech:
                self.last_speech_seconds += FRAME_SECONDS
            if is_speech:
                paused = False
            silent = 0.0 if is_speech else silent + FRAME_SECONDS
            if len(speech) * FRAME_SECONDS >= self.max_seconds:
                break
            if silent >= self.end_silence:
                held = held or len(speech)
                unfinished = self._unfinished()
                # Still being transcribed: wait a little for it rather than guess.
                limit = self.unfinished_extra if unfinished else UNKNOWN_WAIT if unfinished is None else 0.0
                if silent >= self.end_silence + limit:
                    # Nothing more was said while held open: drop the extra silence, so the early
                    # transcription of this same audio still counts (Transcriber.transcribe).
                    speech = speech[:held]
                    break
            else:
                held = 0
            if self.on_pause and not paused and silent >= self.speculate_after:
                paused = True  # once per pause: a later pause after more speech speculates again
                try:
                    self.on_pause(np.concatenate(speech).astype(np.float32) / 32768.0)
                except Exception as e:  # only a head start; the recording goes on regardless
                    print(f"[recorder] early transcription failed to start: {e}")

        self.last_hold = silent  # A: how long it was quiet before the sentence counted as finished (jarvis/stages.py)
        if not started:
            return None
        return np.concatenate(speech).astype(np.float32) / 32768.0
