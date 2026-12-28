"""Record a class or call: "record this lecture" saves what the microphone hears until "stop recording"; then
Jarvis writes it out with Whisper and turns it into notes (key points, anything assigned, dates), saved in
data/lectures/ as a Markdown file. "Read my lecture notes" reads the latest back.

Everything happens on this Mac. Wake word and questions keep working while recording. The writing-out runs
30 seconds of audio at a time, so a question asked meanwhile only waits for the piece in progress; the notes
are written when Jarvis isn't answering anyone. It's heavy work: an hour's lecture takes several minutes,
best on the charger. On a call, the microphone hears the other side only through the speakers (not
headphones). The recording itself is deleted once the transcript is saved.
"""

import queue
import re
import threading
import time
import wave
from datetime import datetime
from pathlib import Path

import numpy as np

from jarvis.audio.power import awake
from jarvis.config import ROOT
from jarvis.tools.registry import tool

LECTURE_DIR = ROOT / "data" / "lectures"
SAMPLE_RATE = 16000
CHUNK_SECONDS = 30
MAX_HOURS = 3
QUIET_LEVEL = 0.004    # a 30 s piece this quiet throughout is skipped, not written out
NOTES_WORDS = 2500     # transcript words per notes pass
NOTES_PROMPT = """These are lecture or meeting notes to write from a transcript (speech-to-text, so expect mistakes).
Write short Markdown bullet points under these headings, leaving out a heading if nothing fits:
## Key points
## Assigned / to do
## Dates and deadlines
Use the speaker's own terms. Don't invent anything that isn't in the transcript."""
COMBINE_PROMPT = """Merge these partial notes from one lecture into one set under the same headings (## Key points,
## Assigned / to do, ## Dates and deadlines). Remove repeats; keep every distinct point, task and date."""

_env: dict = {}            # mic, stt, brain, idle, speaker: set by configure() in voice mode
_rec: dict = {}            # the recording in progress
_lock = threading.Lock()


def configure(mic, stt, brain, idle, speaker):
    _env.update(mic=mic, stt=stt, brain=brain, idle=idle, speaker=speaker)


def recording() -> bool:
    return bool(_rec)


@awake("a recording")
def _writer(q: "queue.Queue[np.ndarray | None]", out: wave.Wave_write):
    while (frame := q.get()) is not None:
        out.writeframes(frame.astype(np.int16).tobytes())
    out.close()


def _slug(title: str) -> str:
    return re.sub(r"[^\w -]+", "", title).strip()[:60] or "Recording"


@tool("start_recording", "Record a lecture, class or call from the microphone until the user says stop recording, "
                         "then write notes from it. For 'record this lecture', 'record the class', 'record this "
                         "meeting'. title: what it is, if said (e.g. 'Statistics'), else empty.",
      {"title": {"type": "string"}}, [], direct=True)
def start_recording(title: str = "") -> str:
    if "mic" not in _env:
        raise RuntimeError("Recording only works in voice mode.")
    with _lock:
        if _rec:
            minutes = round((time.monotonic() - _rec["started"]) / 60)
            return f"I'm already recording {_rec['title']}, for {minutes} minutes so far. Say stop recording to finish."
        LECTURE_DIR.mkdir(parents=True, exist_ok=True)
        title = _slug(title.strip().title()) if title.strip() else "Lecture"
        path = LECTURE_DIR / f"{datetime.now():%Y-%m-%d %H%M} {title}.wav"
        out = wave.open(str(path), "wb")
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(SAMPLE_RATE)
        q: queue.Queue = queue.Queue()
        threading.Thread(target=_writer, args=(q, out), name="lecture-writer", daemon=True).start()
        _rec.update(title=title, path=path, queue=q, started=time.monotonic())
        _env["mic"].taps.append(q.put)
    print(f"[lecture] recording {path.name}")
    threading.Thread(target=_time_limit, args=(path,), name="lecture-limit", daemon=True).start()
    return f"Recording {title}. Say stop recording when it's over."


def _time_limit(path: Path):
    time.sleep(MAX_HOURS * 3600)
    if _rec.get("path") == path:
        print(f"[lecture] {MAX_HOURS} hours reached: stopping")
        _env["speaker"].say(f"I've been recording for {MAX_HOURS} hours, so I've stopped. " + _stop())


def _stop() -> str:
    with _lock:
        if not _rec:
            raise LookupError("I'm not recording anything.")
        _env["mic"].taps.remove(_rec["queue"].put)
        _rec["queue"].put(None)
        minutes = max(1, round((time.monotonic() - _rec["started"]) / 60))
        path, title = _rec["path"], _rec["title"]
        _rec.clear()
    threading.Thread(target=_process, args=(path, title), name="lecture-notes", daemon=True).start()
    return f"Stopped: {minutes} minute{'s' * (minutes != 1)} of {title}. I'll tell you when the notes are ready."


@tool("stop_recording", "Stop recording the lecture or call and start writing its notes. For 'stop recording'.",
      {}, [], direct=True)
def stop_recording() -> str:
    return _stop()


def transcribe_file(path: Path, transcribe, keep_alive=lambda: None) -> str:
    """The recording written out, 30 seconds at a time; quiet stretches skipped."""
    time.sleep(0.5)  # the writer thread closes the file
    with wave.open(str(path), "rb") as w:
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    step = CHUNK_SECONDS * SAMPLE_RATE
    parts = []
    for start in range(0, len(audio), step):
        piece = audio[start:start + step]
        if len(piece) < SAMPLE_RATE or np.sqrt(np.mean((piece / 32768.0) ** 2)) < QUIET_LEVEL:
            continue
        keep_alive()
        text = transcribe(piece.astype(np.float32) / 32768.0).strip()
        if text:
            parts.append(text)
    return " ".join(parts)


def write_notes(transcript: str, write) -> str:
    """Notes from the transcript, in passes of NOTES_WORDS words, merged if there was more than one."""
    words = transcript.split()
    pieces = [" ".join(words[i:i + NOTES_WORDS]) for i in range(0, len(words), NOTES_WORDS)]
    partial = [write([{"role": "system", "content": NOTES_PROMPT}, {"role": "user", "content": p}]) for p in pieces]
    if len(partial) == 1:
        return partial[0]
    return write([{"role": "system", "content": COMBINE_PROMPT}, {"role": "user", "content": "\n\n".join(partial)}])


@awake("notes")
def _process(path: Path, title: str):
    stt, brain, idle = _env["stt"], _env["brain"], _env["idle"]
    try:
        started = time.monotonic()
        transcript = transcribe_file(path, lambda audio: stt.transcribe(audio, prompt=""), idle.touch)
        md = path.with_suffix(".md")
        if not transcript.strip():
            _env["speaker"].say(f"I couldn't hear any speech in the recording of {title}.")
            return
        md.write_text(f"# {title}, {datetime.now():%-d %B %Y}\n\n## Transcript\n\n{transcript}\n")

        def write(messages):
            with idle.busy:  # not while Jarvis is answering someone
                idle.touch()
                return brain.write_text(messages, max_tokens=900)
        notes = write_notes(transcript, write)
        md.write_text(f"# {title}, {datetime.now():%-d %B %Y}\n\n{notes.strip()}\n\n## Transcript\n\n{transcript}\n")
        path.unlink(missing_ok=True)  # the transcript is kept; an hour of audio is ~115 MB
        print(f"[lecture] notes for {title} in {time.monotonic() - started:.0f} s: {md.name}")
        _env["speaker"].say(f"Your notes for {title} are ready. Say read my lecture notes to hear them.")
    except Exception as e:
        print(f"[lecture] writing notes failed (the recording is kept at {path}): {e}")
        _env["speaker"].say(f"I couldn't write the notes for {title}. The recording is saved in Jarvis's lectures folder.")


@tool("read_lecture_notes", "Read back the notes from a recorded lecture or call: the latest, or the one whose title "
                            "or notes match 'about'. For 'read my lecture notes', 'what was assigned in statistics'.",
      {"about": {"type": "string"}}, [])
def read_lecture_notes(about: str = "") -> str:
    files = sorted(LECTURE_DIR.glob("*.md")) if LECTURE_DIR.exists() else []
    if not files:
        return "There are no lecture notes yet. Say record this lecture at the start of one."
    words = [w for w in re.findall(r"[a-z0-9]+", about.lower()) if len(w) > 2]
    pick = files[-1]
    if words:
        matches = [f for f in files if any(w in f.read_text().lower() for w in words)]
        if not matches:
            return f"None of the lecture notes mention {about}."
        pick = matches[-1]
    text = pick.read_text()
    notes = text.split("## Transcript")[0].strip()
    return (f"Notes from {pick.stem[16:] or pick.stem}, recorded {pick.stem[:10]}:\n{notes[:4000]}\n"
            "Tell the user the main points, anything assigned and any dates, in a few short spoken sentences.")
