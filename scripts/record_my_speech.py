"""Record your voice: random sentences to tune on, and your real commands kept apart to check the result
(scripts/check_hearing.py).

Nothing is read aloud: each sentence shows as a notification (and all of them are numbered in
data/voice/test_set/SENTENCES.md); after the chime, say it the way you'd normally talk. Funk = not heard, say it
again; Basso = skipped; Glass = finished. 45 random sentences, then 20 of your usual commands: ~8 minutes. Tuning on the same
commands it's tested on would only look better without hearing you better (the user, 2026-12-18), so the
commands are never used for tuning.

Jarvis itself is stopped while you record (it would answer the sentences) and started again at the end; the
watchdog is silenced meanwhile so your phone gets no "Jarvis stopped" alert.

Run:   uv run scripts/record_my_speech.py            record all, replacing an earlier set
       uv run scripts/record_my_speech.py --from 20  carry on from sentence 20 (keeps 1-19)
       uv run scripts/record_my_speech.py --count 10 then --from 11 --count 10 ...   in sets of 10
Saved: data/voice/test_set/NN.wav (16 kHz mono) and data/voice/test_set/sentences.jsonl
"""

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from scipy.io import wavfile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.config import ROOT, load_config  # noqa: E402

SR = 16000
OUT = ROOT / "data" / "voice" / "test_set"
CHIME = "/System/Library/Sounds/Tink.aiff"  # say the sentence now
RETRY_SOUND = "/System/Library/Sounds/Funk.aiff"  # nothing heard: same sentence again after the next chime
SKIP_SOUND = "/System/Library/Sounds/Basso.aiff"  # nothing heard twice: moving to the next sentence
DONE_SOUND = "/System/Library/Sounds/Glass.aiff"  # finished
AGENT = "com.jarvis.agent"
PLIST = Path.home() / "Library" / "LaunchAgents" / f"{AGENT}.plist"
WATCHDOG_OFF = ROOT / "data" / "watchdog.off"
RETRIES = 1

# Random sentences, nothing like Jarvis commands: what any tuning or fine-tuning learns from. Varied sounds
# (th/t, v/w, r, z, clusters), Indian and English names and places, numbers, tech words, questions.
GENERAL = [
    "The old bridge near the river was painted bright green last winter.",
    "My cousin Priyanka moved from Jaipur to Bengaluru for her new job.",
    "Three thick thorns were stuck in the thumb of the gardener.",
    "We waited at the very last bus stop for nearly forty minutes.",
    "Could you pass the chutney and the extra papad, please?",
    "The cricket match was washed out after only eleven overs.",
    "She bought a vintage violin with a velvet case in Vienna.",
    "Rajat thinks the new metro line will open sometime in March.",
    "A sudden thunderstorm knocked out the power across the whole sector.",
    "Our flight to Hyderabad leaves at a quarter past six tomorrow morning.",
    "The recipe needs two cups of rice and a pinch of saffron.",
    "Zebras and giraffes rarely drink at the same watering hole.",
    "I accidentally deleted the spreadsheet with all the quarterly numbers.",
    "Twenty-seven students signed up for the photography workshop.",
    "The library closes early on Sundays and stays shut on public holidays.",
    "Would you rather live by the mountains or right next to the sea?",
    "Ananya's grandmother still writes long letters in beautiful handwriting.",
    "The graphics card overheated while rendering the three-dimensional scene.",
    "Please don't forget to water the tulsi plant on the balcony.",
    "Exactly eight hundred and fifty rupees were left in the envelope.",
    "The documentary about deep sea creatures was surprisingly calming.",
    "Vikram's startup builds software for small textile factories in Surat.",
    "He sprinted through the crowded station, clutching a crumpled ticket.",
    "Strawberries grow best in cool weather with plenty of sunlight.",
    "My laptop battery drains really quickly when the screen is too bright.",
    "The auto driver took a shortcut through a narrow lane behind the market.",
    "Nobody expected the quiet kid in the back row to win the debate.",
    "Thursday's meeting has been pushed to the second week of February.",
    "Fresh jalebis taste best when they're hot and slightly crispy.",
    "The museum in Kolkata has a huge collection of old maps and coins.",
    "Wireless earphones keep disconnecting whenever I walk past the microwave.",
    "A flock of parrots landed on the neem tree outside my window.",
    "Shreya practised the guitar solo until her fingers were sore.",
    "The price of onions jumped by almost thirty percent this month.",
    "Which programming language should a complete beginner learn first?",
    "Grey clouds rolled over the hills just as the trek began.",
    "He measured the room twice, but the sofa still didn't fit through the door.",
    "The shopkeeper in Chandni Chowk gave us a discount on the second scarf.",
    "Sixteen thousand people watched the final in the packed stadium.",
    "If it rains on Saturday, we'll postpone the picnic to next weekend.",
    "The scientist explained black holes using a bowl of water and a marble.",
    "Rohan's dog chews through every single cable it can find.",
    "Freshly ground coffee smells much stronger than the instant kind.",
    "The train from Delhi to Amritsar was delayed by nearly two hours.",
    "I'd like a window seat, a vegetarian meal, and an extra blanket.",
]

# Your real commands (from your day logs): kept apart, never tuned on, only used to check the result.
COMMANDS = [
    "Open my chat with Kabir.",
    "Call Nakul on WhatsApp.",
    "How is the Lodha stock doing?",
    "Open Claude.",
    "Open ChatGPT.",
    "Open VS Code.",
    "Put Chrome on the left and VS Code on the right.",
    "Type a message.",
    "Delete that message for everyone.",
    "Send it.",
    "Pause the music.",
    "Play the third song.",
    "Remind me at 7:10 PM to turn off the gas.",
    "What is 18 percent of 2450?",
    "How much battery do I have?",
    "Clean up my downloads.",
    "Fix the bug in my code.",
    "What's the weather like today?",
    "Never mind.",
    "You know my YouTube channel. Should I use Blender for it?",
]

SENTENCES = [("general", x) for x in GENERAL] + [("command", x) for x in COMMANDS]


def jarvis_running() -> bool:
    out = subprocess.run(["launchctl", "list", AGENT], capture_output=True, text=True).stdout
    return '"PID" =' in out


def stop_jarvis():
    WATCHDOG_OFF.touch()
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{AGENT}"], capture_output=True)
    for _ in range(50):
        if not jarvis_running():
            return
        time.sleep(0.2)
    raise RuntimeError("Jarvis didn't stop; not recording over it")


def start_jarvis():
    subprocess.run(["launchctl", "bootstrap", f"gui/{os.getuid()}", str(PLIST)], capture_output=True)
    WATCHDOG_OFF.unlink(missing_ok=True)
    for _ in range(25):
        if jarvis_running():
            print("Jarvis started again.")
            return
        time.sleep(0.2)
    raise RuntimeError(f"Jarvis didn't start again: run  launchctl bootstrap gui/$UID {PLIST}")


class Capture:
    """One utterance per call from an always-open mic: starts when you start talking, ends when you stop."""

    def __init__(self, config: dict):
        from jarvis.audio.mic import Mic
        from jarvis.audio.recorder import Recorder
        self.mic = Mic(config)
        # A little longer than Jarvis's 0.6 s, so a pause mid-sentence doesn't cut a test clip short.
        self.recorder = Recorder({**config, "recorder": {**config["recorder"], "end_silence_seconds": 1.0,
                                                         "max_seconds": 25}}, self.mic)
        self.recorder.preroll_frames *= 2  # keep the first syllable even if the detector is late
        self.mic.start()

    def take(self) -> np.ndarray | None:
        self.mic.drain()  # drop anything said before the chime
        subprocess.Popen(["afplay", CHIME])  # not waited on: words said over the chime are kept
        audio = self.recorder.record(start_timeout=8.0, drain=False)
        return None if audio is None else (np.clip(audio, -1, 1) * 32767).astype(np.int16)


def show(i: int, sentence: str):
    """The sentence on screen as a notification; nothing is read aloud (the user, 2026-12-18: they read it)."""
    subprocess.run(["osascript", "-e", "on run argv\ndisplay notification (item 2 of argv) with title (item 1 of argv)"
                    "\nend run", f"{i}/{len(SENTENCES)}", sentence], check=True)


def write_list():
    """All the sentences, numbered, for reading along: data/voice/test_set/SENTENCES.md."""
    lines = ["# Say these after each chime", "", "Random sentences:", ""]
    for i, (kind, sentence) in enumerate(SENTENCES, 1):
        if i == len(GENERAL) + 1:
            lines += ["", "Your usual commands:", ""]
        lines.append(f"{i}. {sentence}")
    (OUT / "SENTENCES.md").write_text("\n".join(lines) + "\n")


def record(config: dict, start: int, count: int):
    OUT.mkdir(parents=True, exist_ok=True)
    write_list()
    index = OUT / "sentences.jsonl"
    kept = []
    if start > 1 and index.exists():
        kept = [json.loads(line) for line in index.read_text().splitlines() if line.strip()]
        kept = [k for k in kept if int(k["file"].split(".")[0]) < start]
    else:
        for old in OUT.glob("*.wav"):
            old.unlink()  # a fresh set replaces the last one
    capture = Capture(config)
    last = min(len(SENTENCES), start + count - 1)
    for i, (kind, sentence) in enumerate(SENTENCES, 1):
        if i < start:
            continue
        if i > last:
            break
        show(i, sentence)
        for attempt in range(RETRIES + 1):
            audio = capture.take()  # chimes, then records until you stop talking
            if audio is not None and len(audio) > 0.3 * SR:
                break
            print(f"  {i:02d}: nothing heard (try {attempt + 1})")
            if attempt < RETRIES:
                subprocess.run(["afplay", RETRY_SOUND])  # say the same sentence again after the next chime
        else:
            print(f"  {i:02d}: skipped")
            subprocess.run(["afplay", SKIP_SOUND])
            continue
        name = f"{i:02d}.wav"
        wavfile.write(OUT / name, SR, audio)
        kept.append({"file": name, "text": sentence, "set": kind})
        index.write_text("".join(json.dumps(k) + "\n" for k in kept))  # saved as it goes, in case it's stopped
        print(f"  {i:02d}/{len(SENTENCES)} {sentence}")
    capture.mic.stop()
    subprocess.run(["afplay", DONE_SOUND])
    nxt = f"uv run scripts/record_my_speech.py --from {last + 1} --count {count}" if last < len(SENTENCES) \
        else "uv run scripts/check_hearing.py"
    print(f"\nSaved {len(kept)} sentences so far to {OUT}. Next: {nxt}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--from", dest="start", type=int, default=1, help="sentence number to start at")
    parser.add_argument("--count", type=int, default=len(SENTENCES), help="how many sentences to record this time")
    args = parser.parse_args()
    was_running = jarvis_running()
    if was_running:
        print("Stopping Jarvis while you record...")
        stop_jarvis()
    try:
        record(load_config(), args.start, args.count)
    finally:
        if was_running:
            start_jarvis()
    return 0


if __name__ == "__main__":
    sys.exit(main())
