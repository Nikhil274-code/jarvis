"""One microphone stream, open for as long as Jarvis runs.

The wake-word listener and the recorder both read from it, so the words you say right after
"hey jarvis" are already buffered when recording starts (closing and reopening the stream
between them lost the first half-second: "What time is it?" was heard as "What I miss it.").
"""

import collections
import threading
import time

import numpy as np
import sounddevice as sd

from jarvis import power as mac
from jarvis.audio import power
from jarvis.ui import events

SAMPLE_RATE = 16000
BLOCK = 480  # 30 ms per callback
# An open microphone hands over a block every 30 ms, silence or not: none for this long means the stream has died.
DEAD_SECONDS = 5.0
RETRY_SECONDS = 60.0  # with no microphone to be had, tries come further and further apart, up to this
# A live microphone is never exactly 0: nothing but zeros for this long is a stream that broke, or a microphone muted by hand.
SILENT_SECONDS = 15.0
DEAD, SILENT = "no audio is coming from", "only silence is coming from"
SILENT_TRIES = 2  # openings to tell the two apart; then it is left alone until the Mac wakes or listening is resumed
CURED_SECONDS = 2.0  # sound this soon after an opening: that was the cure. Later: a microphone that hands over zeros in a quiet room


class Mic:
    def __init__(self, config: dict):
        self.device = config["audio"].get("input_device")
        # Echo cancelling: the mic comes from jarvis/audio/engine.py, which also plays Jarvis's voice.
        self.echo_cancel = bool(config["audio"].get("echo_cancel", False))
        self._engine_on = False
        # false: the open microphone keeps the Mac from ever going to sleep by itself (jarvis/audio/power.py).
        self.allow_sleep = bool(config["audio"].get("allow_sleep", False))
        self._blocks: collections.deque[np.ndarray] = collections.deque()
        self._have = 0  # samples in _blocks
        self._need = 0  # samples read() is waiting for: it is woken once, when they are there, not at every block
        self._ready = threading.Condition(threading.Lock())
        self._arrived = self._sound = self._opened = 0.0  # when the latest block came, the latest with sound in it, and when the stream was opened
        self._since = 0.0  # silence is counted from here at the earliest: a wake, or a try that found no microphone
        self._silent_tries = 0
        self._stream: sd.InputStream | None = None
        self._on = False
        self._dead_after = DEAD_SECONDS
        self._changing = threading.RLock()  # opening and closing: the menu, the main loop and a wake from sleep all do
        # Set to speaker.is_speaking: reading the device list afresh ends every open stream, Jarvis's voice included.
        self.is_speaking = lambda: False
        self.paused = threading.Event()
        self.taps: list = []  # called with every block as it arrives (jarvis/lecture.py records through one)
        mac.on("woke", self._woke)

    def _woke(self):
        """Counting starts anew: what a dark wake used up of the patience mustn't leave the day deaf for a minute."""
        self._since, self._dead_after, self._silent_tries = time.monotonic(), DEAD_SECONDS, 0

    def _trouble(self) -> str:
        """What is wrong with the stream, "" if nothing. The clock stops while the Mac sleeps: waking up isn't a dead stream."""
        if not self._on or self.echo_cancel:  # the echo-cancelling engine watches itself
            return ""
        now = time.monotonic()
        dead = now - max(self._arrived, self._since) >= self._dead_after
        silent = self._silent_tries <= SILENT_TRIES and now - max(self._sound, self._since) >= SILENT_SECONDS
        # In a dark wake no microphone gives audio, however often it is opened: on 26 December two openings in 16 s, both dead.
        if not (dead or silent) or mac.asleep():
            return ""
        return DEAD if dead else SILENT

    def _on_audio(self, indata, frames, time_info, status):
        if status:
            print(f"[mic] {status}")
        self._push(indata[:, 0].copy())

    def _on_engine(self, frame: np.ndarray):
        if self._engine_on:
            self._push(frame)

    def _push(self, frame: np.ndarray):
        with self._ready:
            self._arrived = time.monotonic()
            if frame.any():
                self._sound = self._arrived
                if self._sound - self._opened < CURED_SECONDS:
                    self._silent_tries = 0
            self._blocks.append(frame)
            self._have += len(frame)
            if self._have >= self._need:
                self._ready.notify_all()
        for tap in self.taps:
            tap(frame)
        if events.wants_level("mic"):
            events.level("mic", float(np.sqrt(np.mean((frame / 32768.0) ** 2))))

    def start(self):
        with self._changing:
            if self.allow_sleep:
                try:
                    power.allow_sleep()
                except OSError as e:
                    print(f"[mic] the Mac can't go to sleep by itself while I listen: {e}")
            if self.echo_cancel:
                from jarvis.audio import engine
                engine.start(self._on_engine)  # started once; pausing only stops taking its audio
                self._engine_on = True
            elif self._stream is None:
                self._stream = self._open()
            self._on = True
        with self._ready:  # a read() that waited out the pause waits without a limit: from now on it must notice a dead stream
            self._ready.notify_all()

    def _latency(self) -> float | str:
        """The latency to ask PortAudio for so that the hardware, too, hands audio over once per block.
        It sizes the hardware's buffer as BLOCK frames at the hardware's own rate: 10 ms at 48 kHz, so Jarvis was woken
        100 times a second to fill 33 blocks. The buffer is the latency asked for (counted at SAMPLE_RATE) less the
        device's own (counted at its rate), rounded up to whole BLOCKs; this lands it on the most that fit in a block."""
        device = sd.query_devices(self.device, "input")
        rate = device["default_samplerate"]
        frames = int(rate * BLOCK / SAMPLE_RATE) // BLOCK * BLOCK
        if frames <= BLOCK:
            return "high"
        return (device["default_low_input_latency"] * rate + frames - 140) / SAMPLE_RATE

    def _open(self) -> sd.InputStream:
        # Reopening after "Pause listening" failed with PortAudio -9986 and left Jarvis deaf (2026-12-17):
        # PortAudio keeps the device list from startup, so on a failure it is restarted to read it afresh.
        # ValueError: the microphone named in config.yaml isn't plugged in.
        for attempt in range(3):
            try:
                stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                        blocksize=BLOCK, device=self.device, latency=self._latency(),
                                        callback=self._on_audio)
                stream.start()
                self._arrived = self._sound = self._opened = time.monotonic()
                return stream
            except (sd.PortAudioError, ValueError) as e:
                print(f"[mic] couldn't open the microphone ({e}); retrying with a fresh device list")
                if attempt == 2:
                    raise
                self._fresh_devices()
                time.sleep(1)

    def _fresh_devices(self):
        while self.is_speaking():
            time.sleep(0.1)
        sd._terminate()
        sd._initialize()

    def stop(self):
        with self._changing:
            self._on = self._engine_on = False
            if self._stream is not None:
                self._stream.stop()
                self._stream.close()
                self._stream = None

    def revive(self, wait: float = 1.0) -> bool:
        """Reopen the microphone if no sound comes from it for `wait` seconds; True if it was reopened. For after the
        Mac wakes from sleep (it takes `wait` seconds: call it from a thread). A microphone that is live, paused or
        stopped is left alone; the echo-cancelling engine watches itself."""
        with self._changing:
            if not self._on or self.echo_cancel:
                return False
            if self._stream is not None:
                before = self._sound
                time.sleep(wait)
                if self._sound != before:
                    return False
            return self._reopen(DEAD)

    def _check(self):
        """For read(): a stream that stopped by itself, as when its microphone was unplugged, is opened again. PortAudio
        doesn't say so, and read() would wait for ever."""
        with self._changing:
            trouble = self._trouble()  # asked again: a wake's revive() may have opened it while this waited its turn
            if trouble == SILENT:
                self._silent_tries += 1
                if self._silent_tries > SILENT_TRIES:
                    print("[mic] still only silence: it is muted, or Jarvis isn't allowed to hear it. Left alone until there is sound")
                    return
            if trouble:
                self._reopen(trouble)

    def _reopen(self, trouble: str) -> bool:
        if self._stream is not None:
            print(f"[mic] {trouble} the microphone; opening it again")
            self._stream.abort()  # stop() would wait for buffers a dead stream never hands over
            self._stream.close()
            self._stream = None
            if self._sound != self._opened:
                self._dead_after = DEAD_SECONDS
            else:  # the last opening gave nothing either
                self._fresh_devices()
        self._dead_after = min(self._dead_after * 2, RETRY_SECONDS)
        try:
            self._stream = self._open()
        except (sd.PortAudioError, ValueError) as e:
            self._since = time.monotonic()
            print(f"[mic] still no microphone ({e}); trying again in {self._dead_after:.0f} s")
        return self._stream is not None

    def pause(self):
        """Close the microphone (the menu bar's "Pause listening"); read() waits until resume()."""
        self.paused.set()
        self.stop()
        print("[mic] paused")  # a closed microphone must be told from a dead one in the log

    def resume(self):
        self.drain()
        try:
            self.start()
        except (sd.PortAudioError, ValueError) as e:
            print(f"[mic] still paused: the microphone wouldn't open ({e})")
            raise
        self.paused.clear()
        print("[mic] listening again")

    def drain(self):
        """Discard everything buffered so far (e.g. Jarvis's own voice while it was speaking)."""
        with self._ready:
            self._blocks.clear()
            self._have = 0

    def unread(self, audio: np.ndarray):
        """Put audio back in front of the stream, to be read again next."""
        with self._ready:
            self._blocks.appendleft(audio.astype(np.int16))
            self._have += len(audio)

    def read(self, n: int) -> np.ndarray:
        """Block until exactly n int16 samples are available and return them."""
        while True:
            with self._ready:
                if not self._on and not self.paused.is_set():
                    raise RuntimeError("Mic.read() called before Mic.start()")
                if self._have < n:
                    self._need = n
                    # Paused, or the echo-cancelling engine: resume(), or the engine's own watch, brings the audio back.
                    counted = self._on and not self.echo_cancel
                    left = max(self._arrived, self._since) + self._dead_after - time.monotonic()
                    self._ready.wait((left if left > 0 else self._dead_after) if counted else None)
                    self._need = 0
                if self._have >= n and not self._trouble():
                    return self._take(n)
            self._check()

    def _take(self, n: int) -> np.ndarray:
        self._have -= n
        taken = []
        while n:
            block = self._blocks.popleft()
            if len(block) > n:
                self._blocks.appendleft(block[n:])
                block = block[:n]
            taken.append(block)
            n -= len(block)
        return taken[0] if len(taken) == 1 else np.concatenate(taken)
