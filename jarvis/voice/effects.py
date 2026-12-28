"""Light "AI assistant" polish for synthesized speech: crisp tone, faint shimmer, small bright room."""

import numpy as np

TAIL_SECONDS = 0.12  # lets the room ring out instead of cutting at the sentence end


def polish(x: np.ndarray, sr: int) -> np.ndarray:
    from scipy import signal  # 64 MB: only once Jarvis first speaks, not while it waits for "hey jarvis"
    peak = float(np.abs(x).max())
    if peak == 0:
        return x
    padded = np.zeros(len(x) + int(TAIL_SECONDS * sr), dtype=np.float64)
    padded[:len(x)] = x
    x = padded
    del padded
    # Remove rumble, then lift the presence band for a close-mic sound.
    b, a = signal.butter(2, 90 / (sr / 2), "highpass")
    x = signal.lfilter(b, a, x)
    b, a = signal.iirpeak(3200 / (sr / 2), Q=0.9)
    x += 0.25 * signal.lfilter(b, a, x)
    # Faint copy with a slowly wobbling 11 ms delay: the slightly synthetic sheen.
    # interp needs float64 positions. Reuse the delay buffer for the read positions.
    n = np.arange(len(x), dtype=np.float64)
    delay = (0.011 + 0.002 * np.sin(2 * np.pi * 0.6 * n / sr)) * sr
    np.subtract(n, delay, out=delay)
    np.clip(delay, 0, len(x) - 1, out=delay)
    x += 0.18 * np.interp(delay, n, x)
    del n, delay
    # Short decaying-noise impulse response = small bright room.
    t = np.arange(int(0.3 * sr)) / sr
    ir = np.random.default_rng(0).standard_normal(len(t)) * np.exp(-t / 0.06)
    wet = signal.fftconvolve(x, ir)[: len(x)]
    wet_peak = np.abs(wet).max()
    wet *= 0.10
    wet /= wet_peak
    wet *= np.abs(x).max()
    x += wet
    del wet
    # Keep the original loudness so sentences don't jump in volume.
    output_peak = np.abs(x).max()
    x *= peak
    x /= output_peak
    return x.astype(np.float32)


def cool(x: np.ndarray, sr: int) -> np.ndarray:
    """About 4 dB less around 220 Hz, where a voice's warmth sits; loudness kept."""
    from scipy import signal
    peak = float(np.abs(x).max())
    if peak == 0:
        return x
    b, a = signal.iirpeak(220 / (sr / 2), Q=0.8)
    y = x - 0.37 * signal.lfilter(b, a, x)
    return (y * peak / np.abs(y).max()).astype(np.float32)
