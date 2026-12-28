import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np

from jarvis.voice.base import StreamingSpeaker

RATE = 22050


class MacSaySpeaker(StreamingSpeaker):
    """The built-in macOS voice, rendered to audio so it plays through the same queue as Kokoro."""

    def __init__(self, voice_config: dict):
        super().__init__()
        self.voice = voice_config.get("macos_voice")
        self.rate = voice_config.get("rate")

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "s.wav"
            args = ["say", "-o", str(out), f"--data-format=LEI16@{RATE}"]
            if self.voice:
                args += ["-v", self.voice]
            if self.rate:
                args += ["-r", str(self.rate)]
            subprocess.run(args + ["--", text], check=True)
            with wave.open(str(out)) as w:
                audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        return audio.astype(np.float32) / 32768.0, RATE
