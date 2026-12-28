"""Teach the wake word your voice: only *you* saying "Jarvis" wakes Jarvis.

Jarvis talks you through it (no screen needed): about 12 "Jarvis" clips and 6 other phrases, ~3 minutes. It adds
synthetic voices (other people, and Jarvis's own) saying "Jarvis" and ordinary sentences as examples to reject,
trains a small detector on openWakeWord's speech embeddings, and reports how it does on clips it never trained on.

openWakeWord's own hey_jarvis model hears a plain "Jarvis" 6% of the time (95 of the user's clips, 2026-12-14), so
it doesn't decide: wakeword.verifier_threshold is 0, which hands every frame to this detector. "Hey Jarvis" still
wakes it, and older "hey jarvis" clips still train it, with the "hey" cut off by Whisper's word times.

Run:   uv run scripts/train_my_voice.py              record, then train
       uv run scripts/train_my_voice.py --retrain    train again on the clips already recorded
It turns itself on in config.yaml (wakeword.verifier).
"""

import argparse
import random
import subprocess
import sys
from pathlib import Path

import numpy as np
from scipy import signal
from scipy.io import wavfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.config import CONFIG_PATH, ROOT, load_config  # noqa: E402

SR = 16000
DATA = ROOT / "data" / "voice"
POS, NEG_USER, NEG_SYNTH = DATA / "positive", DATA / "negative_user", DATA / "negative_synth"
# Saved by Jarvis at each real wake-up that was followed by a request (jarvis/main.py): you, at
# your desk, as the live mic hears you. Your recorded clips alone scored only 0.3-0.6 live.
LIVE = DATA / "live"
CHIME = "/System/Library/Sounds/Tink.aiff"
# Spoken before each "Jarvis" clip: variety makes the verifier robust to how you'll really say it.
WAYS = ["normally", "normally", "a bit faster", "a bit slower", "quietly", "louder", "like a question",
        "lean back from the laptop and say it", "turn your head away and say it", "normally", "casually",
        "normally"]
PHRASES = ["What's the weather like today?", "Open Safari and play some music.",
           "Hey, are you there?", "Remind me to call my sister.",
           "Turn the volume down a little.", "Jar of jam, please."]
WAKE_LINES = ["Jarvis.", "Jarvis, what time is it?", "I asked Jarvis to open the app.", "Jarvis!"]
# Ordinary speech, some of it close to the name.
OTHER_LINES = """The service at the harvest festival was nervous but marvellous this year.
Travis and Marvin parked the car near the garage, just as we planned.
She carved the jar of jam on Thursday, and John was just as surprised.
The charter flight starves the budget, so the chart is never served.
Can you send me the file from yesterday's statistics lecture before dinner?
Markets fell sharply on Tuesday as investors weighed the latest inflation figures.
He scored a century at the stadium, and the crowd went absolutely wild.
Welcome back to the channel, today we are going to build something really fun.
I think the assignment is due on Friday, but let me check with the professor.
Turn left at the next signal, then continue straight for two kilometres.
Yeah, I was like, why would he even say that, you know what I mean?
The recipe needs two cups of flour, a pinch of salt, and some fresh coriander.
Scientists have discovered a new species of frog in the Western Ghats.
Just this, and then the service charges, obviously. Jars of it, honestly.
Harvard service, java's class, jar this, charge this, garbage, carve this.
Good evening. Here are the headlines at nine o'clock tonight.
Do you want to grab some food after class, or are you heading home?
The processor is faster, the battery lasts longer, and the screen is brighter.
Hey, what's up? Did you watch the match last night? It was crazy.
Open the window please, it is getting really hot in here.
One, two, three, four, five, six, seven, eight, nine, ten, eleven, twelve.
I don't know, man, the second half of the movie was kind of boring.
George's car is parked as far as the village. Jobs, jars, and jargon.
Please hold while we connect your call to the next available agent.""".split("\n")
LINES_PER_VOICE = 12
# The detector looks at this many of openWakeWord's 80 ms speech embeddings (each covers 0.76 s).
WINDOW = 5
NETWORKS = 3  # their scores are averaged
COPIES = 24  # of each clip, each with other sounds around it
FOLDS = 5
# How far (in log-odds) the waking point sits above the highest score any held-out voice or sentence got.
MARGIN = 0.5
MIN_HEARD = 0.95  # of your held-out tries (the user, 2026-12-14)


RETRIES = 2  # extra tries for a "Jarvis" that wasn't heard


class Capture:
    """Records one utterance at a time from an always-open mic: each clip starts when you start
    talking and ends when you stop (Jarvis's own speech detector), so timing doesn't matter.
    A fixed 2.2 s window after the chime missed 9 of 12 clips: words said over the chime or a beat
    late fell outside it."""

    def __init__(self, config: dict):
        from jarvis.audio.mic import Mic
        from jarvis.audio.recorder import Recorder
        self.mic = Mic(config)
        self.recorder = Recorder({**config, "recorder": {**config["recorder"], "end_silence_seconds": 0.5}},
                                 self.mic)
        self.mic.start()

    def take(self, max_wait: float = 8.0) -> np.ndarray | None:
        self.mic.drain()  # drop Jarvis's own prompt
        subprocess.Popen(["afplay", CHIME])  # not waited on: words said over the chime are kept
        audio = self.recorder.record(start_timeout=max_wait, drain=False)
        if audio is None:
            return None
        return (np.clip(audio, -1, 1) * 32767).astype(np.int16)


def find_name(config: dict, audio: np.ndarray) -> tuple[float, float] | None:
    """When "Jarvis" starts and ends in a clip, in seconds, or None if Whisper doesn't hear it."""
    import mlx_whisper
    heard = mlx_whisper.transcribe(audio.astype(np.float32) / 32768, path_or_hf_repo=str(ROOT / config["stt"]["model"]),
                                   language="en", word_timestamps=True, initial_prompt="Hey Jarvis.",
                                   condition_on_previous_text=False)
    words = [w for segment in heard["segments"] for w in segment["words"]]
    name = next((w for w in words if "arv" in w["word"].lower()), None)
    return (float(name["start"]), float(name["end"])) if name else None


def save(path: Path, audio: np.ndarray):
    path.parent.mkdir(parents=True, exist_ok=True)
    # The wake-word model needs ~1 s of lead-in before it scores anything.
    wavfile.write(path, SR, np.concatenate([np.zeros(SR, np.int16), audio, np.zeros(SR // 2, np.int16)]))


def record_user(config: dict):
    from jarvis.voice import make_speaker
    speaker = make_speaker(config)
    speaker.preload()
    say = speaker.say
    capture = Capture(config)
    for old in list(POS.glob("*.wav")) + list(NEG_USER.glob("*.wav")):
        old.unlink()  # a fresh session replaces the last one's clips
    say("Let's teach me your voice. After each chime, do what I ask. Take your time; "
        "I wait until you speak. This takes about three minutes.")
    for i, way in enumerate(WAYS):
        say(f"Say Jarvis, {way}." if not way.endswith("say it") else f"{way[0].upper()}{way[1:]}: Jarvis.")
        for attempt in range(RETRIES + 1):
            audio = capture.take()
            if audio is not None and find_name(config, audio):
                save(POS / f"jarvis_{i:02d}.wav", audio)
                print(f"  positive {i + 1}/{len(WAYS)}")
                break
            print(f"  positive {i + 1}: not heard, attempt {attempt + 1}")
            if attempt < RETRIES:
                say("I didn't catch that. Once more: Jarvis.")
        else:
            print(f"  positive {i + 1}: skipped")
            say("Let's skip that one.")
    say("Good. Now repeat a few sentences after me.")
    for i, phrase in enumerate(PHRASES):
        say(f"Say: {phrase}")
        audio = capture.take()
        if audio is None:
            print(f"  other speech {i + 1}: nothing heard, skipped")
            continue
        save(NEG_USER / f"phrase_{i:02d}.wav", audio)
        print(f"  other speech {i + 1}/{len(PHRASES)}")
    capture.mic.stop()
    say("All done. Training now; this takes a minute.")
    return speaker


def make_synthetic_negatives(config: dict):
    """Other voices, and Jarvis's own, saying the wake word and ordinary sentences."""
    from mlx_audio.tts.utils import load_model
    model = load_model(config["voice"]["kokoro_model"])
    voice_dir = next(Path.home().glob(".cache/huggingface/hub/models--mlx-community--Kokoro-82M-bf16/"
                                      "snapshots/*/voices"))
    voices = sorted(p.stem for p in voice_dir.glob("*.safetensors") if p.stem[:2] in ("af", "am", "bf", "bm"))
    NEG_SYNTH.mkdir(parents=True, exist_ok=True)
    for v in voices:
        rest = random.Random(v).sample(OTHER_LINES, LINES_PER_VOICE)
        lines = [(f"name{j}", t) for j, t in enumerate(WAKE_LINES)] + [(f"text{j}", t) for j, t in enumerate(rest)]
        for kind, line in lines:
            out = NEG_SYNTH / f"{v}_{kind}.wav"
            if out.exists():
                continue
            audio = np.concatenate([np.array(r.audio).reshape(-1) for r in
                                    model.generate(line, voice=v, lang_code=v[0])])
            audio = signal.resample_poly(audio, SR, 24000)
            save(out, (np.clip(audio, -1, 1) * 32767 * 0.8).astype(np.int16))
    print(f"  synthetic clips: {len(list(NEG_SYNTH.glob('*.wav')))} from {len(voices)} voices")


def train(config: dict) -> Path:
    from sklearn.neural_network import MLPClassifier
    from sklearn.preprocessing import StandardScaler
    from jarvis.audio.wakeword import NumpyDetector, load_wakeword_model
    oww, _ = load_wakeword_model({**config["wakeword"], "verifier": None})
    rng = np.random.default_rng(0)

    def windows(audio):  # row i: the WINDOW embeddings ending at embedding i + WINDOW - 1
        e = oww.preprocessor._get_embeddings(np.clip(audio, -32767, 32767).astype(np.int16))
        return np.stack([e[i:i + WINDOW].ravel() for i in range(len(e) - WINDOW + 1)])

    def hiss(seconds, level=5.0):
        return rng.normal(0, level, int(seconds * SR)).astype(np.float32)

    read = lambda p: wavfile.read(p)[1].astype(np.float32)  # noqa: E731
    mine = []
    for path in sorted(POS.glob("*.wav")) + sorted(LIVE.glob("*_request.wav")):
        audio = read(path)
        if found := find_name(config, audio):
            mine.append((audio, *found))
    print(f"  {len(mine)} clips of you saying it")
    if len(mine) < 20:
        raise SystemExit("Need at least 20 clips of you saying Jarvis; run without --retrain first.")
    synth = [(p.stem.rsplit("_", 1), read(p)) for p in sorted(NEG_SYNTH.glob("*_name*.wav")) + sorted(NEG_SYNTH.glob("*_text*.wav"))]
    synth = [(voice, kind.startswith("name"), audio, windows(np.concatenate([hiss(1), audio, hiss(.5)])))
             for (voice, kind), audio in synth]
    other = [read(p) for p in sorted(NEG_USER.glob("*.wav"))]
    other_rows = np.vstack([windows(np.concatenate([hiss(1), a])) for a in other])
    # What you said before the name ("hey") isn't the name.
    before = [windows(np.concatenate([hiss(1.25), a[:int((start + .12) * SR)]]))[-8:] for a, start, _ in mine]

    def said(clip, talk):
        """The name with quiet or talk before and after it, at another volume: (audio, when the name ends)."""
        audio, start, end = clip
        level = rng.uniform(1, 60)

        def around(seconds):
            if rng.random() < .5:
                return hiss(seconds, level)
            t, n = talk[rng.integers(len(talk))], int(seconds * SR)
            at = rng.integers(0, max(1, len(t) - n))
            return np.concatenate([t[at:at + n] * rng.uniform(.1, .6), hiss(rng.uniform(.05, .3), level)])
        lead = np.concatenate([around(1.6), hiss(rng.uniform(0, .08), level)])
        x = np.concatenate([lead, audio[int(start * SR):] * 10 ** rng.uniform(-.35, .35), around(1.0)])
        return x, len(lead) / SR + end - start

    def fit(clips, voices):
        talk = [a for v, name, a, _ in synth if v in voices and not name] + other
        rows, labels = [], []

        def add(r, label):
            rows.append(r)
            labels.extend([label] * len(r))
        for i in clips:
            for _ in range(COPIES):
                x, end = said(mine[i], talk)
                w = windows(x)
                t = (np.arange(len(w)) + WINDOW - 1) * .08 + .775  # when each row's audio ends
                add(w[(t >= end + .02) & (t <= end + .26)], 1)
                add(w[t < end - .35][-4:], 0)
            add(before[i], 0)
        for v, _, _, w in synth:
            if v in voices:
                add(w, 0)
        add(np.repeat(other_rows, 5, axis=0), 0)
        rows, labels = np.vstack(rows), np.array(labels)
        scaler = StandardScaler().fit(rows)
        nets = [MLPClassifier((64,), alpha=1.0, early_stopping=True, max_iter=60, learning_rate_init=5e-4,
                              random_state=seed).fit(scaler.transform(rows), labels) for seed in range(NETWORKS)]
        numbers = {"mean": scaler.mean_, "scale": scaler.scale_, "shift": np.array(0.0)}
        for i, net in enumerate(nets):
            numbers |= {f"w{i}": net.coefs_[0], f"b{i}": net.intercepts_[0],
                        f"v{i}": net.coefs_[1][:, 0], f"c{i}": net.intercepts_[1][0]}
        return numbers

    def best(numbers, rows):
        return NumpyDetector(numbers).log_odds(rows).max()

    # Checked on clips and voices left out of training, a fifth at a time.
    voices = sorted({v for v, *_ in synth})
    heard, names, speech, own = [], [], [], []
    for mine_out, voices_out in zip(np.array_split(rng.permutation(len(mine)), FOLDS), np.array_split(voices, FOLDS)):
        model = fit([i for i in range(len(mine)) if i not in mine_out], set(voices) - set(voices_out))
        talk = [a for v, name, a, _ in synth if v in voices_out and not name]
        heard += [best(model, windows(said(mine[i], talk)[0])) for i in mine_out for _ in range(8)]
        for v, name, _, w in synth:
            if v in voices_out:
                (names if name else speech).append(best(model, w))
                if v == config["voice"]["kokoro_voice"] and not name:
                    own.append(speech[-1])
    cut = max(names + speech) + MARGIN  # reads as 0.5
    heard, names, speech = (np.array(x) >= cut for x in (heard, names, speech))
    print(f"\n  hears you saying Jarvis:            {heard.mean():.1%} of {len(heard)} held-out tries")
    print(f"  other voices saying Jarvis wake it: {names.sum()} of {len(names)}")
    print(f"  ordinary sentences wake it:         {speech.sum()} of {len(speech)}")
    if own:
        print(f"  Jarvis's own voice, highest score:  {1 / (1 + np.exp(cut - max(own))):.2f} (not saying its name)")
    # Never switch on a detector that rejects you: Jarvis would stop waking up at all.
    if heard.mean() < MIN_HEARD:
        raise SystemExit("\n  It missed too many of your own clips, so it was NOT turned on. "
                         "Run the recording again (closer to the mic, in your normal voice).")

    model = fit(range(len(mine)), set(voices))
    model["shift"] = np.array(cut)
    out = ROOT / config["wakeword"]["model_dir"] / "my_jarvis.npz"
    np.savez(out, **model)
    return out


def enable_in_config(path: Path):
    rel = path.relative_to(ROOT)
    text = CONFIG_PATH.read_text()
    if "verifier:" not in text:
        raise SystemExit(f"config.yaml has no wakeword.verifier line; set it to {rel} by hand.")
    lines = [f"  verifier: {rel}" if line.startswith("  verifier:") else line for line in text.splitlines()]
    CONFIG_PATH.write_text("\n".join(lines) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--retrain", action="store_true", help="skip recording; train on saved clips")
    args = parser.parse_args()
    config = load_config()
    speaker = None if args.retrain else record_user(config)
    print("Making synthetic examples of other voices...")
    make_synthetic_negatives(config)
    print("Training...")
    path = train(config)
    enable_in_config(path)
    print(f"\nSaved {path} and turned it on in config.yaml (wakeword.verifier).")
    if speaker:
        speaker.say("Done. From now on I'll listen for your voice.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
