"""Speakers. To add a voice: subclass StreamingSpeaker with synthesize(text) -> (audio, rate),
then add it to make_speaker() in __init__.py."""

import os
import queue
import re
import subprocess
import tempfile
import threading
import time
import traceback
import wave
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Protocol

import numpy as np

from jarvis import stages
from jarvis.ui import events
from jarvis.voice.numbers import for_speech

# A sentence ends at . ! ? (optionally followed by a closing quote/bracket) and whitespace, or a newline.
SENTENCE_END_RE = re.compile(r"[.!?…][\"')\]]*\s+|\n+")
MARKDOWN_RE = re.compile(r"[*_`#>]")
LIST_MARK_RE = re.compile(r"^(?:\d{1,2}|[a-z])[.)]$", re.I)
PLAY_CHUNK_SECONDS = 0.05  # how often playback checks for an interruption


def split_sentences(text: str) -> tuple[list[str], str]:
    """Complete sentences in text, plus the unfinished tail."""
    sentences, start = [], 0
    for m in SENTENCE_END_RE.finditer(text):
        if LIST_MARK_RE.match(text[start:m.end()].strip()):
            continue  # "1." is the start of a list item, not a sentence: said with the item, not alone
        sentences.append(text[start:m.end()].strip())
        start = m.end()
    return [s for s in sentences if s], text[start:]


class Speaker(Protocol):
    def preload(self) -> None: ...
    def unload(self) -> None: ...

    def feed(self, text: str, log: bool = True) -> None:
        """Queue text to be spoken after everything already queued. Returns at once.
        log=False keeps it out of the log (what's dictated into a form)."""

    def mark(self) -> threading.Event:
        """An event set once everything queued so far has been spoken (or cancelled)."""

    def cancel(self) -> None:
        """Stop speaking now and drop everything queued."""

    def say(self, text: str, interrupt: threading.Event | None = None) -> bool:
        """Queue text and wait until it is spoken. Returns True if interrupt cut it off."""

    def is_speaking(self) -> bool:
        """True while audio is playing or queued to play."""


class SilentSpeaker:
    def preload(self): pass
    def unload(self): pass
    def cancel(self): pass

    def is_speaking(self) -> bool:
        return False

    def feed(self, text: str, log: bool = True):
        if text.strip():  # printing is this speaker's only output, so it prints either way
            print(f"Jarvis: {text.strip()}")

    def mark(self) -> threading.Event:
        done = threading.Event()
        done.set()
        return done

    def say(self, text: str, interrupt: threading.Event | None = None) -> bool:
        self.feed(text)
        return False


URL_RE = re.compile(r"https?://(?:www\.)?(?P<site>[\w.-]+?\.[a-z]{2,})(?:[/?#]\S*?)?(?=[\s.,!?)]*(?:\s|$))", re.I)


class StreamingSpeaker:
    """Speaks queued sentences in order. The next sentence is synthesized while the current one
    plays, so a long reply starts after its first sentence instead of after all of it."""

    def __init__(self):
        # One thread does all synthesis: MLX models are tied to the thread that uses them.
        self._synth = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tts")
        self._queue: queue.Queue = queue.Queue()  # (epoch, Future[(audio, rate)]) or threading.Event
        self._epoch = 0  # bumped by cancel(); queued audio from an older epoch is skipped
        self._lock = threading.Lock()
        self._speaking = threading.Event()
        # Sentences that finished playing, and the one cut off mid-way, since take_played() was last called.
        self.played: list[str] = []
        self._sounds: list = []  # (audio, rate) of what the last say() played, for telling its echo from an answer
        self._ended = -1e9  # time.monotonic() when the last sound ended
        self._latency = 0.0  # seconds the output device takes to play what it was last handed (PortAudio's figure)
        threading.Thread(target=self._play_loop, name="tts-play", daemon=True).start()

    # Engines implement these. synthesize() and _load()/_unload() run on the synthesis thread.
    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        raise NotImplementedError

    def _load(self): pass
    def _unload(self): pass

    def preload(self):
        self._synth.submit(self._load)

    def unload(self):
        self._synth.submit(self._unload).result()

    def feed(self, text: str, log: bool = True):
        sentences, tail = split_sentences(text)
        for sentence in sentences + ([tail.strip()] if tail.strip() else []):
            # "Opened https://www.google.com/flights." is said "Opened google.com."
            spoken = URL_RE.sub(lambda m: m["site"], MARKDOWN_RE.sub("", sentence)).strip()
            if not spoken:
                continue
            if log:
                print(f"Jarvis: {spoken}")
                events.said(spoken)
            with self._lock:
                self._queue.put((self._epoch, self._synth.submit(self.synthesize, for_speech(spoken)), spoken))

    def mark(self) -> threading.Event:
        done = threading.Event()
        self._queue.put(done)
        return done

    def cancel(self):
        with self._lock:
            self._epoch += 1

    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def take_played(self) -> list[str]:
        played, self.played = self.played, []
        return played

    def last_sound(self):
        """What the last say() played, at 16 kHz; None when nothing was."""
        from jarvis.audio.echo import to_16k
        sounds = list(self._sounds)
        return np.concatenate([to_16k(audio, rate) for audio, rate in sounds]) if sounds else None

    def sound_out_at(self) -> float:
        """time.monotonic() when the last sound has left the speaker: the stream hands it over earlier, by the device's latency
        (15-25 ms on a MacBook's own speakers, far more on some Bluetooth and AirPlay ones)."""
        return self._ended + self._latency

    def recent_sound(self, seconds: float = 3.0):
        """last_sound() while it is still playing or ended at most `seconds` ago; None otherwise: an older one has no echo left."""
        return self.last_sound() if self._speaking.is_set() or time.monotonic() - self._ended < seconds else None

    def say(self, text: str, interrupt: threading.Event | None = None) -> bool:
        self._sounds = []
        self.feed(text)
        done = self.mark()
        while not done.wait(0.05):
            if interrupt is not None and interrupt.is_set():
                self.cancel()
                done.wait()
                return True
        return False

    def _play_loop(self):
        import sounddevice as sd
        while True:
            item = self._queue.get()
            if isinstance(item, threading.Event):
                # The end-of-reply marker sits behind the last sentence, so the queue isn't empty
                # when that sentence ends; clear "speaking" here, before waking whoever waits.
                self._stop_speaking_if_idle()
                item.set()
                continue
            if not self._speaking.is_set():
                self._speaking.set()
                events.speaking(True)
                stages.sound()  # A: how long the first of it took (jarvis/stages.py)
            try:
                self._play(item, sd)
            except Exception:
                # The thread must outlive a failed sentence: when it died (2026-12-18), "speaking" never cleared,
                # every reply waited forever for its end marker and Jarvis stopped listening.
                traceback.print_exc()
            finally:
                self._stop_speaking_if_idle()

    def _play_afplay(self, audio: np.ndarray, rate: int, epoch: int, text: str):
        """Play one sentence with macOS's afplay, stopped early if the reply is cancelled."""
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            path = f.name
        try:
            with wave.open(path, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
            events.level("voice", float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0)
            started = time.monotonic()
            proc = subprocess.Popen(["afplay", path])
            while proc.poll() is None:
                if epoch != self._epoch:
                    proc.terminate()
                    proc.wait()
                    words = text.split()
                    share = min(1.0, (time.monotonic() - started) * rate / max(len(audio), 1))
                    self.played.append(" ".join(words[:round(len(words) * share)]) + "…")
                    return
                time.sleep(PLAY_CHUNK_SECONDS)
            if proc.returncode != 0:
                raise RuntimeError(f"afplay failed with exit code {proc.returncode}")
            self.played.append(text)
        finally:
            os.unlink(path)

    def _stop_speaking_if_idle(self):
        self._ended = time.monotonic()
        if self._queue.empty() and self._speaking.is_set():
            self._speaking.clear()
            events.speaking(False)

    def _play(self, item, sd):
        epoch, future, text = item
        if epoch != self._epoch:
            return
        try:
            audio, rate = future.result()
        except Exception as e:  # one bad sentence must not silence the rest
            print(f"[voice] synthesis failed: {e}")
            return
        if epoch != self._epoch:  # cancelled while it was being synthesized: don't open the device
            return
        self._sounds = self._sounds[-3:] + [(audio, rate)]
        from jarvis.audio import engine
        if (voice := engine.get()) is not None:
            # Echo cancelling is on: play through the same engine as the mic, so the mic can subtract it.
            events.level("voice", float(np.sqrt(np.mean(audio ** 2))) if len(audio) else 0.0)
            played = voice.play(audio, rate, lambda: epoch != self._epoch)
            if played < len(audio):
                words = text.split()
                self.played.append(" ".join(words[:round(len(words) * played / len(audio))]) + "…")
            else:
                self.played.append(text)
            return
        chunk = int(rate * PLAY_CHUNK_SECONDS)
        try:
            out_stream = sd.OutputStream(samplerate=rate, channels=1, dtype="float32")
        except sd.PortAudioError as e:
            # PortAudio keeps the output devices from start-up: after headphones came or went, opening failed with
            # -9986 (2026-12-18). afplay always plays on the current output.
            print(f"[voice] couldn't open the speaker ({e}); playing through afplay")
            self._play_afplay(audio, rate, epoch, text)
            return
        with out_stream as out:
            self._latency = float(out.latency or 0.0)
            for i in range(0, len(audio), chunk):
                if epoch != self._epoch:
                    # Roughly the words that got out before the cut.
                    words = text.split()
                    self.played.append(" ".join(words[:round(len(words) * i / len(audio))]) + "…")
                    return
                piece = audio[i:i + chunk]
                events.level("voice", float(np.sqrt(np.mean(piece ** 2))) if len(piece) else 0.0)
                out.write(piece.reshape(-1, 1))
        self.played.append(text)
