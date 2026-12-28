"""Was "Jarvis" really said in this recording, and was something said after it? The wake word's own detector, run once over an answer (jarvis/confirm.py).
It is not a speaker check: other people pass it too, though fewer than the user (eval/peak.py). Built when needed and let go again, so it costs nothing in between."""

from collections.abc import Callable
from typing import NamedTuple

import numpy as np

LEAD, TAIL = 1.6, 0.6         # seconds of near-silence around it: the detector looks 1.1 s back, and is surest up to 0.4 s after the name
HISS = 15                     # how loud that is, of 32768: a quiet room
BEFORE, AFTER = 0.3, 0.15     # seconds of speech before and after the surest moment, when it is a name with an answer behind it


class Name(NamedTuple):
    sure: float        # 0 to 1
    placed: bool       # a name's length of speech before that moment, and more speech after it. A bare "okay" that sounds like it has nothing after


def name_finder(cfg: dict) -> Callable[[np.ndarray], Name] | None:
    """cfg: the wakeword section of config.yaml. None when there is no detector for the plain name (the stock model only knows "hey Jarvis")."""
    if not str(cfg.get("verifier") or "").endswith(".npz"):
        return None

    def find(audio: np.ndarray) -> Name:
        from jarvis.audio.wakeword import FRAME_SAMPLES, SAMPLE_RATE, load_wakeword_model
        model, key = load_wakeword_model(cfg)
        rng = np.random.default_rng(0)
        pcm = np.concatenate([rng.normal(0, HISS, int(LEAD * SAMPLE_RATE)), np.clip(audio, -1, 1) * 32767, rng.normal(0, HISS, int(TAIL * SAMPLE_RATE))]).astype(np.int16)
        scores = [float(model.predict(pcm[i:i + FRAME_SAMPLES])[key]) for i in range(0, len(pcm) - FRAME_SAMPLES + 1, FRAME_SAMPLES)]
        surest = int(np.argmax(scores))
        at = (surest + 1) * FRAME_SAMPLES / SAMPLE_RATE - LEAD
        loud = np.sqrt(np.convolve(np.asarray(audio, np.float64) ** 2, np.ones(480) / 480, "same"))
        spoken = np.nonzero(loud > .12 * loud.max())[0] / SAMPLE_RATE
        return Name(scores[surest], bool(len(spoken) and at - spoken[0] >= BEFORE and spoken[-1] - at >= AFTER))
    return find
