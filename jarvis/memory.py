"""Long-term memory: short facts about the user, kept in a JSON file and given to the brain every turn.

Explicit "remember that ..." / "forget ..." requests are handled here in code: the small model,
with facts in its prompt, tends to answer from them instead of calling the memory tools.
"""

import json
import os
import re
import threading
from datetime import date
from pathlib import Path

from jarvis.config import ROOT

DEFAULT_PATH = ROOT / "data" / "memory.json"
# Every fact is re-read on every model call, so the list is capped.
MAX_FACTS = 60
STOP_WORDS = {"the", "a", "an", "my", "i", "me", "that", "about", "is", "am", "are", "was", "to", "of",
              "and", "user", "you", "your", "in", "at", "on", "for", "it", "this", "what", "who", "where"}
# Words that say what kind of fact it is but not which one: "forget my sister's name" means the
# sister fact, not the user's own name.
WEAK_WORDS = {"name", "names", "called", "live", "lives", "like", "likes", "favorite", "favourite"}

# "Can you remember one thing for me that ..." keeps only what follows the lead-in.
REMEMBER_RE = re.compile(r"^(?:(?:just|okay|ok|so|and|also|now|hey jarvis|jarvis),? )*(?:please |can you |could you )?"
                         r"(?:just )?remember(?: (?:this|one thing|a thing|something))?"
                         r"(?: for me)?[,:]? (?:that |this[,:]? )?(?!to )(.+?)[.!]*$", re.I)
# "From now on, when I ask about weather, check Google": a standing preference. Not saved, the model said
# "I understand, I will" and nothing changed.
PREFERENCE_RE = re.compile(r"^(?:(?:just|okay|ok|so|and|also|now|jarvis),? )*(?:from now on|in future|going forward|"
                           r"whenever i|every time i|each time i|any time i)\b.{8,}", re.I)
FORGET_RE = re.compile(r"^(?:please |can you |could you )?forget (?:about |that )?(.+?)[.!?]*$", re.I)
# "Forget it" means "never mind", not "delete a memory".
FORGET_IGNORE = {"it", "that", "this", "it then", "about it"}
FIRST_PERSON = [(r"\bI don'?t\b|\bI do not\b", "the user doesn't"), (r"\bI haven'?t\b", "the user hasn't"), (r"\bI have\b|\bI've\b", "the user has"), (r"\bI am\b|\bI'm\b", "the user is"), (r"\bmy\b", "the user's"), (r"\bmine\b", "the user's"),
                (r"\bme\b", "the user"), (r"\bI\b", "the user")]


# Statements about oneself worth checking for a lasting fact. Questions and commands are skipped.
SELF_STATEMENT_RE = re.compile(r"^(?:actually,? |so,? |well,? |by the way,? |btw,? )?(?:i|i'm|i've|i'd|my|we|we're|our)\b",
                               re.I)
EXTRACT_PROMPT = """Decide if the user's message states a lasting fact about themselves worth remembering for weeks: name, home city, family, pets, job, diet, allergies, favourites and likes, habits. Moods and one-off plans are not lasting.
{facts}
Reply with exactly one line:
NONE
or
FACT: <the fact in third person, e.g. The user lives in Delhi.> | REPLACES: <a saved fact it makes wrong, or nothing>"""


def is_self_statement(text: str) -> bool:
    text = text.strip()
    return bool(SELF_STATEMENT_RE.match(text)) and not text.endswith("?")


def parse_extraction(reply: str) -> tuple[str, str] | None:
    m = re.search(r"FACT:\s*(.+?)\s*(?:\|\s*REPLACES:\s*(.*))?$", reply.strip(), re.I | re.M)
    if not m:
        return None
    replaces = (m.group(2) or "").strip()
    if replaces.lower().rstrip(".") in ("", "nothing", "none", "n/a"):
        replaces = ""
    return m.group(1).strip(), replaces


def _words(text: str) -> set[str]:
    text = re.sub(r"'s\b", "", text.lower())
    return {w.rstrip("s") if len(w) > 3 else w
            for w in re.findall(r"[a-z0-9']+", text) if w not in STOP_WORDS}


def _score(key: set[str], fact: str) -> float:
    return sum(0.5 if w in WEAK_WORDS else 1.0 for w in key & _words(fact))


# "The user's locker number is 12": one thing with one value. People come in several: a second sister doesn't replace the first.
VALUE_RE = re.compile(r"^the user's (?P<what>.+?) (?:is|are|was) (?P<value>.+)$", re.I)
SEVERAL_RE = re.compile(r"\b(?:sister|brother|friend|cousin|uncle|aunt|teacher|professor|son|daughter|kid|child|dog|cat|pet|colleague|flatmate|roommate|allerg\w+|hobby|exam)\b(?!'s)", re.I)


def same_thing(a: str, b: str) -> bool:
    """Both give the value of the same thing, so the newer one takes the older one's place."""
    x, y = VALUE_RE.match(a), VALUE_RE.match(b)
    return bool(x and y) and x["what"].lower() == y["what"].lower() and not SEVERAL_RE.search(x["what"])


def third_person(text: str) -> str:
    for pattern, repl in FIRST_PERSON:
        text = re.sub(pattern, repl, text, flags=re.I)
    return text[0].upper() + text[1:] if text else text


def second_person(fact: str) -> str:
    """'The user's sister is Priya' -> 'your sister is Priya', for reading a fact back."""
    for pattern, repl in [(r"\bthe user's\b", "your"), (r"\bthe user is\b", "you are"),
                          (r"\bthe user has\b", "you have"), (r"\bthe user (\w+?)s\b", r"you \1"),
                          (r"\bthe user\b", "you")]:
        fact = re.sub(pattern, repl, fact, flags=re.I)
    return fact


class Memory:
    def __init__(self, path: Path = DEFAULT_PATH):
        self.path = path
        self._lock = threading.Lock()
        self.facts: list[dict] = []
        if path.exists():
            data = json.loads(path.read_text())
            if not isinstance(data, list):
                raise ValueError(f"{path} must hold a JSON list of facts")
            self.facts = data

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.facts, indent=1, ensure_ascii=False))
        os.replace(tmp, self.path)  # a crash mid-write can't leave a half-written file

    def add(self, fact: str, replaces: str = "") -> str:
        fact = fact.strip().rstrip(".")
        if not fact:
            raise ValueError("Nothing to remember")
        if replaces.strip():
            self.forget(replaces)
        with self._lock:
            new = _words(fact)
            for f in self.facts:  # a near-repeat updates the old fact instead of adding a copy
                old = _words(f["text"])
                if new and len(new & old) / len(new | old) >= 0.8 or same_thing(fact, f["text"]):
                    f.update(text=fact, date=date.today().isoformat())
                    self._save()
                    return fact
            if len(self.facts) >= MAX_FACTS:
                raise ValueError(f"Memory is full ({MAX_FACTS} facts). Ask me to forget something first.")
            self.facts.append({"text": fact, "date": date.today().isoformat()})
            self._save()
        return fact

    def forget(self, about: str) -> list[str]:
        """Removes the best-matching fact(s) for `about`; "everything" clears all. Returns what was removed."""
        with self._lock:
            if about.strip().lower() in ("everything", "all", "all of it", "everything about me"):
                removed, self.facts = [f["text"] for f in self.facts], []
            else:
                key = _words(about)
                # "My brother's name" with no brother saved isn't the user's own name: it shares only the word "name" (2026-12-20).
                named = key - WEAK_WORDS
                scores = [_score(key, f["text"]) if not named or named & _words(f["text"]) else 0 for f in self.facts]
                best = max(scores, default=0)
                removed = [f["text"] for f, s in zip(self.facts, scores) if best and s == best]
                self.facts = [f for f in self.facts if f["text"] not in removed]
            if removed:
                self._save()
        if removed and len(about.strip()) > 3 and len(removed) <= 3:
            self._forget_elsewhere(about.strip())
        return removed

    def _forget_elsewhere(self, about: str):
        """What was forgotten isn't found again in the learning file or in "what did I tell you about ...?"."""
        from jarvis import day_log
        try:
            from jarvis import app_examples, learning
            print(f"[memory] also removed {learning.forget(about)} learning records and lessons, {day_log.forget(about)} past exchanges and "
                  f"{day_log.forget_in(app_examples.PATH, about)} examples")
        except Exception as e:
            print(f"[memory] couldn't clear older records: {type(e).__name__}: {e}")

    def handle_command(self, user_text: str) -> str | None:
        """Answers an explicit remember/forget request, or returns None to let the brain handle it."""
        text = user_text.strip()
        from jarvis import shortcuts
        if shortcuts.is_save_workspace(text.rstrip(".?! ")):
            return None  # "remember the tabs I have open" is save_workspace, not a fact
        if m := FORGET_RE.match(text):
            about = m.group(1).strip()
            if about.lower() in FORGET_IGNORE:
                return None
            removed = self.forget(about)
            if not removed:
                return f"I didn't have anything saved about {about}."
            if not self.facts and len(removed) > 1:
                return "Okay, I've forgotten everything I knew about you."
            return "Okay, I've forgotten that " + " and that ".join(map(second_person, removed)) + "."
        if m := REMEMBER_RE.match(text):
            self.add(third_person(m.group(1)))
            return "Got it, I'll remember that."
        if shortcuts.ADD_EXAM_RE.match(text.rstrip("!")):
            return None  # "remember my Statistics exam is on Friday" saves an exam with reminders (jarvis/tools/exams.py)
        if shortcuts._rule_call(text.rstrip(".!")):
            return None  # "whenever I open X, do Y" is a rule Jarvis acts on (jarvis/rules.py), not a fact to keep
        if PREFERENCE_RE.match(text):
            self.add("Preference: " + third_person(text.rstrip(".!")))
            return "Got it, I'll do that from now on."
        return None

    def recent_facts(self, limit=20):
        """Read the latest facts only when the user opens Memory."""
        with self._lock:
            return [item["text"] for item in reversed(self.facts[-limit:]) if isinstance(item.get("text"), str)]

    def prompt_block(self) -> str:
        if not self.facts:
            return ""
        return ("Saved facts about the user (follow any preference among them every time):\n"
                + "\n".join(f"- {f['text']}" for f in self.facts))
