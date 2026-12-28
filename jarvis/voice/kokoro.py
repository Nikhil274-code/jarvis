"""Kokoro-82M on the Apple GPU via mlx-audio: natural voice, ~0.2 s per sentence. Synthesis runs in
the model process (jarvis/model_host.py); playback stays here."""

import numpy as np

from jarvis import model_host
from jarvis.voice.base import StreamingSpeaker


class KokoroSpeaker(StreamingSpeaker):
    def _load(self):
        model_host.preload("tts", "preload")

    def _unload(self):
        model_host.stop("tts")

    def synthesize(self, text: str) -> tuple[np.ndarray, int]:
        return model_host.call("tts", "synthesize", text).result()


# The model process's side.
def load_kokoro(voice_config: dict):
    from mlx_audio.tts.utils import load_model

    from jarvis.voice import kokoro_lowmem
    kokoro_lowmem.install()  # working memory per sentence 1.4 GB -> 0.76 GB, same speed (2026-12-11)
    model = load_model(voice_config["kokoro_model"])
    # The first generate also builds the phonemizer (~3 s); do it now, not mid-reply.
    voice = voice_config["kokoro_voice"]
    for _ in model.generate(text="Hi.", voice=voice, lang_code=voice[0]):
        pass
    return model


PIECE_WORDS = 15  # Keep short replies continuous while bounding Kokoro's working memory on longer ones.
SPLIT_BEFORE = {"and", "but", "so", "or", "which", "because", "while", "where", "when", "that", "then", "since",
                "although", "though", "until", "unless", "after", "before", "with", "without", "from", "to", "of",
                "at", "in", "on", "into", "through", "by", "for", "over", "under", "about"}


def pieces(text: str) -> list[str]:
    """A long sentence in parts of about PIECE_WORDS words, cut where a speaker pauses anyway: at commas,
    semicolons and dashes first, then before a joining word ("and", "which", "because"), and only as a last
    resort between any two words. Kept to the 8 GB memory budget; short sentences are left whole."""
    import re
    if len(text.split()) <= PIECE_WORDS:
        return [text]
    out = []
    for clause in re.split(r"(?<=[,;:])\s+|\s+(?=[—–-]\s)", text):
        words = clause.split()
        while len(words) > PIECE_WORDS:
            # the latest joining word that leaves both parts at least 3 words long, else a plain cut
            cut = next((i for i in range(PIECE_WORDS, 2, -1) if words[i].lower().strip(",.") in SPLIT_BEFORE
                        and len(words) - i >= 3), PIECE_WORDS)
            out.append(" ".join(words[:cut]))
            words = words[cut:]
        if words:
            if out and len(out[-1].split()) + len(words) <= PIECE_WORDS:
                out[-1] += " " + " ".join(words)
            else:
                out.append(" ".join(words))
    return out


def synthesize(model, voice_config: dict, text: str) -> tuple[np.ndarray, int]:
    from jarvis.voice.effects import cool, polish  # scipy: kept out of the main process
    voice = voice_config["kokoro_voice"]
    # Voice names start with their accent: a = American, b = British.
    parts = [np.array(r.audio, dtype=np.float32).reshape(-1)
             for piece in pieces(text)
             for r in model.generate(text=piece, voice=voice, speed=float(voice_config.get("kokoro_speed", 1.0)),
                                     lang_code=voice[0])]
    if not parts:
        raise RuntimeError(f"Kokoro produced no audio for {text!r}")
    audio = parts[0] if len(parts) == 1 else np.concatenate(parts)
    del parts
    sr = model.sample_rate
    if voice_config.get("effect", False):
        audio = polish(audio, sr)
    if voice_config.get("cool_tone", False):
        audio = cool(audio, sr)
    return audio, sr
