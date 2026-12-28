"""Rules for ending a voice conversation."""

import re

# Short replies that mean "I'm done"; Jarvis goes back to sleep without answering.
DISMISS_RE = re.compile(
    r"^(ok(ay)?,? )?(stop|never ?mind|that'?s (all|it)|thanks?( you)?( jarvis)?|no,? thanks?( you)?|"
    r"cancel|good ?bye|bye|nothing|shut up|be quiet|quiet)( jarvis)?$",
    re.IGNORECASE,
)


# The wake-word listener hands its last half-second back to the recorder, so a request often
# starts with the tail of the wake word: "Jarvis, what time is it?" (or a cut-off "...vis,").
WAKE_PREFIX_RE = re.compile(r"^\s*(?:(?:hey|hi|okay|ok)[,.!]?\s+)?(?:jarvis|arvis|rvis|vis)\b[\s,.!?]*", re.IGNORECASE)


def strip_wake_word(text: str) -> str:
    """The request without a leading "(hey) Jarvis"; empty if that was all that was said."""
    rest = WAKE_PREFIX_RE.sub("", text, count=1).strip()
    return rest[:1].upper() + rest[1:] if rest else ""


# "Jarvis" as Whisper writes it, misheard spellings included ("Jarus", "Service", "Carbis").
NAME_RE = re.compile(r"\b(?:jar|char|shar|jav|gar|tar|har|car)\w*[vbfw]\w*|\bjar\w*|arvi|\bservice\b", re.I)


def has_name(text: str) -> bool:
    # Hinted with the name, Whisper fills some background noise with it over and over.
    return 0 < len(NAME_RE.findall(text)) <= 3


def is_dismissal(text: str) -> bool:
    cleaned = re.sub(r"[^\w' ]", "", text).strip().lower()
    cleaned = re.sub(r"^(hey )?jarvis,? ", "", cleaned)
    return len(cleaned.split()) <= 4 and bool(DISMISS_RE.match(cleaned))


# "Hmm.", "Okay.", "Not yet." between requests: thinking aloud, not a request. Answered, they got "Is there
# anything else I can assist you with?". Jarvis keeps listening instead (unless it had just asked something).
# Hesitation sounds are never an answer, even right after a question ("hmm" got "do you want me to watch it?").
HESITATION_RE = re.compile(r"^(?:hmm+|hm+|mm+|uh+|um+|ah+|er+|erm+)(?: (?:hmm+|mm+|uh+|um+))*$", re.I)
ACK_RE = re.compile(r"^(?:hmm+|hm+|mm+|uh+ ?huh|uh+|um+|ah+|oh+|ok(?:ay)?|alright|all right|right|cool|fine|nice|"
                    r"great|got it|i see|sure|yeah|yep|wow|interesting|not yet|one sec(?:ond)?|wait|hold on|"
                    r"let me (?:see|think)|ok(?:ay)? (?:cool|got it|then|so))$", re.I)
# Whisper's average log-probability below this means it was guessing: background talk or TV, garbled
# ("Donald Trump already ate my Хветскому ginger language"). Whisper itself treats -1.0 as unreliable.
NOISE_LOGPROB = -1.0
NON_LATIN_RE = re.compile(r"[^\x00-ɏ -⁯₹]")  # letters outside Latin, e.g. Cyrillic


def is_ack(text: str) -> bool:
    return bool(ACK_RE.match(re.sub(r"[^\w' ]", "", text).strip()))


def is_hesitation(text: str) -> bool:
    return bool(HESITATION_RE.match(re.sub(r"[^\w' ]", "", text).strip()))


def _looping(text: str) -> bool:
    """Whisper's loop on unclear audio: one sentence over and over ("It's as if you can't do it." x17)."""
    sentences = [s.strip().lower() for s in re.split(r"[.!?]+", text) if s.strip()]
    return len(sentences) >= 4 and max(sentences.count(s) for s in sentences) >= 3


def is_noise(text: str, logprob: float) -> bool:
    """Speech that wasn't meant for Jarvis, or that Whisper couldn't make out: "!" is no word at all."""
    return not re.search(r"\w", text) or logprob < NOISE_LOGPROB or bool(NON_LATIN_RE.search(text)) or _looping(text)
