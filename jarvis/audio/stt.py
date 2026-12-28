"""Speech to text with mlx-whisper on the Apple GPU, in the model process (jarvis/model_host.py)."""

import json
import re

import numpy as np

from jarvis import model_host
from jarvis.config import ROOT

STOCKS_PATH = ROOT / "data" / "stock_watch.json"
HINT_NAMES = 12  # Whisper's hint text is short (about 220 tokens), so only the newest chats


# The longest stretch the recording may grow by after the early transcription and still use it: the rest of
# the end-of-speech silence (recorder.end_silence_seconds 0.6 - SPECULATE_AFTER 0.3) plus a frame.
SPECULATION_SLACK = 0.36
# A sentence ending like this is probably not finished ("open WhatsApp and", "send it to").
TRAILING_RE = re.compile(r"(?:\b(?:and|or|but|so|then|the|a|an|to|of|for|with|my|your|his|her|their|is|are|was|"
                         r"that|this|because|if|um|uh|like|in|on|at|about|from|by|me|also|um+|uh+|er+)|,|-)\W*$", re.I)


class Transcriber:
    def __init__(self, config: dict):
        sc = config["stt"]
        # A folder in the project (the 8-bit copy) is given relative to it; launchd doesn't start Jarvis there.
        self.model = str(ROOT / sc["model"]) if (ROOT / sc["model"]).exists() else sc["model"]
        self.language = sc.get("language")
        # Biases Whisper toward spelling the assistant's name right.
        self.initial_prompt = sc.get("initial_prompt")
        self._speculation = None  # (audio, prompt, future) from speculate()
        self.on_early = None  # called with the words at the first short pause, before the sentence counts as finished
        # The hint words the coming recording will be transcribed with (a yes/no answer's), so the early
        # transcription uses the same ones; reset by transcribe().
        self.next_prompt: str | None = None
        # Whisper's confidence in the last transcript (see model_host.stt_transcribe).
        self.last_logprob = self.last_no_speech = 0.0

    def _hints(self) -> str:
        """The configured hint words plus the names the user says most: WhatsApp chats and watched stocks.
        Without them "Kabir" was heard as "a jar" and "stock" as "talk"."""
        # Only names, not phrases: with "How is the Lodha stock doing?" in the hints, background talk came out as
        # "Take care of the Lodha stock".
        names = []
        try:
            from jarvis.tools import whatsapp
            names = whatsapp.known_names()[-HINT_NAMES:]
            watched = json.loads(STOCKS_PATH.read_text()) if STOCKS_PATH.exists() else []
            names += [s.get("said") or s.get("name") for s in watched if s.get("said") or s.get("name")]
        except (OSError, ValueError) as e:
            print(f"[stt] couldn't read the hint names: {e}")
        return (self.initial_prompt or "") + (f" {', '.join(names)}." if names else "")

    def plain_hints(self) -> str:
        """The configured hint words without the names, for follow-up windows, where background talk is likely."""
        return self.initial_prompt or ""

    def preload(self):
        """Start loading the model in the background (call right after the wake word)."""
        # Every Whisper call runs on one thread of the model process: MLX ties a model's arrays to the
        # GPU stream of the thread that created them.
        model_host.preload("stt", "preload", self.model)

    def unload(self):
        model_host.stop("stt")

    def speculate(self, audio: np.ndarray):
        """Called by the recorder at the first short pause: starts transcribing what was said so far. If the
        recording then ends with nothing but that pause added, transcribe() returns this result instead of
        starting over, saving the transcription time (~0.4-1.0 s) after the user stops talking."""
        audio, prompt = audio.copy(), self.next_prompt
        future = self._submit(audio, prompt)
        self._speculation = (audio, prompt, future)
        if self.on_early:
            future.add_done_callback(self._heard_early)

    def _heard_early(self, future):
        try:
            self.on_early(future.result()["text"].strip())
        except Exception as e:  # only a head start; the whole sentence is still made out as usual
            print(f"[stt] early words not used: {e}")

    def _submit(self, audio: np.ndarray, prompt: str | None):
        return model_host.call("stt", "transcribe", dict(
            audio=audio,
            path_or_hf_repo=self.model,
            language=self.language,
            initial_prompt=self._hints() if prompt is None else prompt,
            condition_on_previous_text=False,
            verbose=None,
        ))

    def sounds_unfinished(self) -> bool | None:
        """At the end-of-speech pause: whether the early transcription trails off; None while it isn't ready
        yet. Never waits."""
        spec = self._speculation
        if spec is None:
            return False
        if not spec[2].done():
            return None
        try:
            text = spec[2].result()["text"].strip()
        except Exception:
            return False
        return bool(text) and bool(TRAILING_RE.search(text))

    def transcribe(self, audio: np.ndarray, prompt: str | None = None) -> str:
        """prompt replaces the configured hint words, e.g. for a yes/no answer."""
        spec, self._speculation = self._speculation, None
        prompt = self.next_prompt if prompt is None else prompt  # set before recording (follow-ups, yes/no)
        self.next_prompt = None
        if spec is not None and spec[1] == prompt:
            early, _, future = spec
            added = len(audio) - len(early)
            # Only the trailing pause was added (speech that resumed would add more), and it's the same audio.
            if 0 <= added <= SPECULATION_SLACK * 16000 and np.array_equal(audio[:len(early)], early):
                return self._keep(future.result())
        return self._keep(self._submit(audio, prompt).result())

    def _keep(self, result: dict) -> str:
        self.last_logprob, self.last_no_speech = result.get("logprob", 0.0), result.get("no_speech", 0.0)
        return result["text"].strip()

