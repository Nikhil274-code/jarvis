"""Saves the ElevenLabs API key you just copied, then speaks one line in the new voice.

Copy the key on elevenlabs.io first, then run: .venv/bin/python scripts/save_voice_key.py
The key goes from the clipboard to data/elevenlabs.json and is never printed.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd

from jarvis.config import load_config
from jarvis.voice.elevenlabs import KEY_PATH, RATE, ElevenLabsSpeaker

key = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout.strip()
if not re.fullmatch(r"sk_[A-Za-z0-9]{20,}", key):
    sys.exit("The clipboard doesn't hold an ElevenLabs key (they start with sk_). Copy the key, then run this again.")

try:
    audio = ElevenLabsSpeaker(load_config()["voice"])._eleven("Good evening, sir. The new voice is ready.", key)
except (OSError, ValueError) as e:
    sys.exit(f"ElevenLabs did not accept it, so nothing was saved: {e}")

KEY_PATH.write_text(json.dumps({"api_key": key}))
os.chmod(KEY_PATH, 0o600)
subprocess.run(["pbcopy"], input="", text=True)  # don't leave the key on the clipboard
print("Key saved. Jarvis uses the new voice from his next sentence.")
sd.play(audio, RATE)
sd.wait()
