"""Was that Jarvis's own voice? The recording is held against the sound that was just played, not against its words, so the user may well
say the very words Jarvis said: another voice has another waveform. Used for a yes, where being wrong matters (jarvis/confirm.py).

Compared by phase in the speech band: a room, a tinny loudspeaker or a headset change how loud each tone is far more than when it comes.
Plain correlation mixed up a faint, squashed echo with real people (20 December 2026, tmp/echo_variants.py).
"""

import numpy as np

RATE = 16000
WINDOW = int(0.4 * RATE)
STEP = int(0.1 * RATE)
BAND = (300, 3400)
# Measured on sound files, other voices being macOS's (tmp/echo_measures.py, 20 December 2026). First how well each piece matches somewhere in the
# question, then how well all pieces match at one and the same delay, which an echo has and another voice hasn't.
OWN, IN_STEP = 0.11, 0.16            # either one: asked once more
CERTAIN, CERTAIN_IN_STEP = 0.16, 0.26  # above every other voice measured: what it takes to turn down the answer to that second question
USER, USER_IN_STEP = 0.06, 0.09          # both under: clearly someone else. Faint echo tails reach 0.07 and 0.10 (22 Dec suite), as do most real voices
KEEP_SECONDS = 12


def compare(heard: np.ndarray, played: np.ndarray) -> tuple[float, float]:
    """How much the loud part of `heard` lines up with some part of `played`, both 16 kHz: (each piece by itself, all pieces at one delay).
    Two voices: about 0.1 for both. A clear echo: 0.4 and 1."""
    played = np.asarray(played, np.float32).ravel()[-KEEP_SECONDS * RATE:]
    heard = np.asarray(heard, np.float32).ravel()
    if len(heard) < WINDOW or len(played) < WINDOW:
        return 0.0, 0.0
    size = 1 << int(np.ceil(np.log2(len(played) + len(heard) + WINDOW)))
    tones = np.fft.rfftfreq(size, 1 / RATE)
    speech = (tones >= BAND[0]) & (tones <= BAND[1])
    spectrum = np.fft.rfft(played, size) * speech
    starts = range(0, len(heard) - WINDOW + 1, STEP)
    pieces = [np.fft.rfft(heard[s:s + WINDOW], size) * speech for s in starts]
    power = [float(np.sum(np.abs(p) ** 2)) for p in pieces]
    total = weight = 0.0
    in_step = np.zeros(size)
    for start, piece, loud in zip(starts, pieces, power):
        if loud <= 0 or loud < max(power) * 0.1:
            continue
        both = spectrum * np.conj(piece)
        match = np.fft.irfft(both / (np.abs(both) ** 0.8 + 1e-9), size)[:len(played)]
        total += loud * float(np.abs(match).max() / (np.sqrt(np.mean(match ** 2)) + 1e-12)) / 100
        weight += loud
        phase = np.fft.irfft(both / (np.abs(both) + 1e-9), size)
        in_step += loud * np.roll(phase / (np.sqrt(np.mean(phase ** 2)) + 1e-12), -start)  # place in the question less place in the answer
    if not weight:
        return 0.0, 0.0
    return total / weight, float(np.abs(in_step).max() / (np.sqrt(np.mean(in_step ** 2)) + 1e-12)) / 100


def likeness(heard: np.ndarray, played: np.ndarray) -> float:
    return compare(heard, played)[0]


def own_voice(heard: np.ndarray, played: np.ndarray | None, certain: bool = False) -> tuple[bool, str]:
    """(taken for Jarvis's own voice, the measures for the log). certain: only when no other voice comes near it.
    Too little sound to tell is in doubt, not the user: asked once more, and that second answer counts."""
    own, _, how = judge(heard, played, certain)
    return own, how


def judge(heard: np.ndarray, played: np.ndarray | None, certain: bool = False) -> tuple[bool, str, str]:
    """own_voice, plus whose voice it was: "own", "user" (well clear of every own-voice line), "near" (over the usual line but
    not the certain one) or "unsure". Faint echo tails that
    stay under the lines for asking again ("Amen.", "Test.") are "unsure", so an answer without a yes-word isn't taken on them."""
    if any(x is None or np.size(x) < WINDOW or not np.any(x) for x in (heard, played)):
        return not certain, "unsure", "can't tell"
    alone, in_step = compare(heard, played)
    own = alone >= (CERTAIN if certain else OWN) or in_step >= (CERTAIN_IN_STEP if certain else IN_STEP)
    voice = "own" if own else "near" if alone >= OWN or in_step >= IN_STEP else "user" if alone < USER and in_step < USER_IN_STEP else "unsure"
    return own, voice, f"{alone:.2f} and {in_step:.2f}"


def to_16k(audio: np.ndarray, rate: int) -> np.ndarray:
    audio = np.asarray(audio, np.float32).ravel()
    if int(rate) == RATE or not len(audio):
        return audio
    length = int(round(len(audio) * RATE / int(rate)))
    tones = np.fft.rfft(audio)[:length // 2 + 1]
    return (np.fft.irfft(np.pad(tones, (0, length // 2 + 1 - len(tones))), length) * length / len(audio)).astype(np.float32)
