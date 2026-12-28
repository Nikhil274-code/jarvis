"""ElevenLabs voice (the user's designed "Jarvis Butler", 2026-12-18), with Kokoro on this Mac as the backup.

Each sentence is sent to ElevenLabs and comes back as raw audio (~0.3-0.5 s with the flash model). With no key,
no internet or any API error, that sentence and the next minute's are spoken by Kokoro instead, so Jarvis never
goes quiet. The API key is read from data/elevenlabs.json ({"api_key": "..."}), which the user fills in.
"""

import json
import time
import urllib.error
import urllib.request

import numpy as np

from jarvis.config import ROOT
from jarvis.voice.kokoro import KokoroSpeaker

KEY_PATH = ROOT / "data" / "elevenlabs.json"
RATE = 22050
TIMEOUT = 8.0
BACKUP_FOR = 60.0  # after a failure, seconds of Kokoro before ElevenLabs is tried again


class ElevenLabsSpeaker(KokoroSpeaker):
    def __init__(self, voice_config: dict):
        super().__init__()
        self.voice_id = voice_config["elevenlabs_voice_id"]
        self.model = voice_config.get("elevenlabs_model", "eleven_flash_v2_5")
        self.speed = float(voice_config.get("elevenlabs_speed", 1.0))
        self._backup_until = 0.0

    def _key(self) -> str | None:
        if not KEY_PATH.exists():
            return None
        key = json.loads(KEY_PATH.read_text()).get("api_key") or ""
        return None if not key or key.startswith("PASTE_") else key  # the placeholder left for the user

    def _load(self):
        # Kokoro (~0.8 GB) is loaded only when it's needed as the backup.
        if self._key() is None:
            print(f"[voice] no ElevenLabs key in {KEY_PATH}; using Kokoro")
            super()._load()

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        key = self._key()
        if key and time.monotonic() >= self._backup_until:
            try:
                return self._eleven(text, key), RATE
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                self._backup_until = time.monotonic() + BACKUP_FOR
                print(f"[voice] ElevenLabs failed ({e}); Kokoro for the next {BACKUP_FOR:.0f} s")
        return super().synthesize(text)

    def _eleven(self, text: str, key: str) -> np.ndarray:
        body = json.dumps({"text": text, "model_id": self.model,
                           "voice_settings": {"speed": self.speed}}).encode()
        request = urllib.request.Request(
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.voice_id}?output_format=pcm_{RATE}",
            data=body, method="POST",
            headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/pcm"})
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                pcm = response.read()
        except urllib.error.HTTPError as e:
            # 401 bad key, 402/429 out of credits or rate-limited: the reason is in the body.
            raise ValueError(f"HTTP {e.code}: {e.read()[:200].decode(errors='replace')}") from e
        if len(pcm) < 2:
            raise ValueError("ElevenLabs returned no audio")
        return np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype=np.int16).astype(np.float32) / 32768.0
