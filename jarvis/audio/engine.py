"""Microphone and speaker through one macOS audio engine with voice processing (echo cancellation).

With the plain microphone, Jarvis's own voice from the speakers reached the mic, and a "hey jarvis" said over
a long reply was never heard. Voice processing subtracts what this engine is playing from what the mic
hears: in a test the reply came through 35 dB quieter (tmp/aec_test.py), while the user's voice is left in.
It only knows about audio played through this engine, so Jarvis's speech is played here too.

Switched on by `audio.echo_cancel: true` in config.yaml. Used by jarvis/audio/mic.py (the input) and
jarvis/voice/base.py (the output).
"""

import threading
import time

import numpy as np

MIC_RATE = 16000
PLAY_RATE = 24000          # Kokoro's rate; other rates are resampled to it
TAP_FRAMES = 4800          # 0.1 s at 48 kHz per input callback

_engine = None
_lock = threading.Lock()


def _resample(audio: np.ndarray, rate: int, to: int) -> np.ndarray:
    if rate == to or not len(audio):
        return audio.astype(np.float32)
    if rate % to == 0:  # 48 kHz -> 16 kHz: average each group, a cheap low-pass before dropping samples
        k = rate // to
        n = len(audio) // k * k
        return audio[:n].reshape(-1, k).mean(axis=1).astype(np.float32)
    n = int(len(audio) * to / rate)
    return np.interp(np.linspace(0, len(audio) - 1, n), np.arange(len(audio)), audio).astype(np.float32)


class VoiceEngine:
    def __init__(self, on_mic):
        """on_mic(int16 frames at 16 kHz) is called from the audio thread for every input buffer."""
        import AVFoundation as AV
        self.AV = AV
        engine = AV.AVAudioEngine.alloc().init()
        # Both must exist before voice processing is switched on, or the engine fails to start (-10875).
        engine.outputNode()
        engine.mainMixerNode()
        inp = engine.inputNode()
        ok, err = inp.setVoiceProcessingEnabled_error_(True, None)
        if not ok:
            raise RuntimeError(f"macOS refused voice processing: {err}")
        # Raw levels, like the plain mic the wake word and voice check were trained on.
        inp.setVoiceProcessingAGCEnabled_(False)
        # Voice processing turns other apps' sound down while it runs; keep that to the minimum.
        inp.setVoiceProcessingOtherAudioDuckingConfiguration_(AV.AVAudioVoiceProcessingOtherAudioDuckingConfiguration(
            False, AV.AVAudioVoiceProcessingOtherAudioDuckingLevelMin))
        self.player = AV.AVAudioPlayerNode.alloc().init()
        engine.attachNode_(self.player)
        self.format = AV.AVAudioFormat.alloc().initStandardFormatWithSampleRate_channels_(PLAY_RATE, 1)
        engine.connect_to_format_(self.player, engine.mainMixerNode(), self.format)
        in_format = inp.outputFormatForBus_(0)
        in_rate = int(in_format.sampleRate())

        self.on_mic = on_mic
        self.last_tap = self.last_sound = time.monotonic()

        def tap(buffer, when):
            n = buffer.frameLength()
            first = np.frombuffer(buffer.floatChannelData()[0].as_buffer(n), dtype=np.float32)
            self.last_tap = time.monotonic()
            if n and np.any(first):
                self.last_sound = self.last_tap
            on_mic((np.clip(_resample(first, in_rate, MIC_RATE), -1, 1) * 32767).astype(np.int16))

        inp.installTapOnBus_bufferSize_format_block_(0, TAP_FRAMES, in_format, tap)
        ok, err = engine.startAndReturnError_(None)
        if not ok:
            raise RuntimeError(f"the audio engine didn't start: {err}")
        self.engine = engine
        self.started = time.monotonic()
        self.playing = False
        self.player.play()
        print(f"[audio] echo cancelling on (mic {in_rate} Hz, voice played at {PLAY_RATE} Hz)")

    def play(self, audio: np.ndarray, rate: int, cancelled) -> int:
        """Plays float audio and waits for it to finish. cancelled() is checked every 50 ms; when it turns
        true, playback stops. Returns how many samples (at `rate`) were played."""
        audio = _resample(np.asarray(audio, dtype=np.float32).reshape(-1), rate, PLAY_RATE)
        buf = self.AV.AVAudioPCMBuffer.alloc().initWithPCMFormat_frameCapacity_(self.format, len(audio))
        buf.setFrameLength_(len(audio))
        np.frombuffer(buf.floatChannelData()[0].as_buffer(len(audio)), dtype=np.float32)[:] = audio
        done = threading.Event()
        self.playing = True  # the watchdog leaves the engine alone mid-sentence
        self.player.scheduleBuffer_completionHandler_(buf, done.set)
        seconds = len(audio) / PLAY_RATE
        waited = 0.0
        try:
            return self._wait(done, waited, seconds, audio, rate, cancelled)
        finally:
            self.playing = False
            self.last_sound = time.monotonic()

    def _wait(self, done, waited, seconds, audio, rate, cancelled) -> int:
        while not done.wait(0.05):
            waited += 0.05
            if cancelled():
                self.player.stop()  # drops what's scheduled; the completion handler then fires
                self.player.play()
                return int(min(waited, seconds) / seconds * len(audio) * rate / PLAY_RATE) if seconds else 0
        return int(len(audio) * rate / PLAY_RATE)

    def stop(self):
        self.engine.inputNode().removeTapOnBus_(0)
        self.engine.stop()


DEAD_SECONDS = 5  # no input buffers, or nothing but exact zeros, for this long: the mic is dead


def _watch():
    """Sometimes the engine starts and hands over nothing but silence (2026-12-10: Jarvis heard nothing for
    two minutes after a restart, while the plain mic always heard the room). A real mic is never exactly 0."""
    global _engine
    while True:
        time.sleep(DEAD_SECONDS)
        old = _engine
        quiet = time.monotonic() - max(old.last_sound, old.started)
        if quiet < DEAD_SECONDS or old.playing:
            continue
        print(f"[audio] mic gave no sound for {quiet:.0f} s; restarting the audio engine")
        with _lock:
            try:
                old.stop()
            except Exception as e:
                print(f"[audio] stopping the old engine failed: {e}")
            try:
                _engine = VoiceEngine(old.on_mic)
            except RuntimeError as e:
                print(f"[audio] restart failed: {e}; trying again in {DEAD_SECONDS} s")
                _engine = old
                old.started = time.monotonic()


def start(on_mic) -> VoiceEngine:
    global _engine
    with _lock:
        if _engine is None:
            _engine = VoiceEngine(on_mic)
            threading.Thread(target=_watch, name="audio-watch", daemon=True).start()
        return _engine


def get() -> VoiceEngine | None:
    return _engine
