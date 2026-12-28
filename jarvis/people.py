"""Who "my brother" is. "Kabir is my brother" is saved as a fact; after that "message my brother hi" goes to Kabir,
in every tool, because the request itself is rewritten before anything reads it."""

import re

RELATIONS = (r"brother|sister|mom|mum|mother|dad|father|wife|husband|girlfriend|boyfriend|partner|fiancee?|son|"
             r"daughter|cousin|uncle|aunt|grandma|grandmother|grandpa|grandfather|best friend|friend|boss|manager|"
             r"roommate|flatmate|colleague|teacher|doctor|landlord|bro|sis")
_NAME = r"(?P<name>[A-Z][\w'.-]*(?: [A-Z][\w'.-]*){0,3})"
# "Kabir is my brother", "Kabir is the user's brother", "The user's brother is Kabir", "My brother's name is Kabir"
FACT_RES = [re.compile(rf"\b{_NAME} is (?:my|the user'?s|his|her|their) (?P<rel>{RELATIONS})\b", re.I),
            re.compile(rf"\b(?:my|the user'?s) (?P<rel>{RELATIONS})(?:'s name)? is (?:called |named )?{_NAME}", re.I)]
TEACH_RE = re.compile(rf"^(?:(?:hey )?jarvis,? )?(?:remember,? )?(?:that )?{_NAME} is my (?P<rel>{RELATIONS})[.!]?$")
MY_RE = re.compile(rf"\bmy (?P<rel>{RELATIONS})\b(?P<s>'s)?", re.I)
SAME = {"mum": "mom", "mother": "mom", "father": "dad", "bro": "brother", "sis": "sister", "fiancee": "fiance",
        "grandmother": "grandma", "grandfather": "grandpa"}


def _rel(word: str) -> str:
    word = word.lower()
    return SAME.get(word, word)


def aliases(facts: list[str]) -> dict[str, str]:
    out = {}
    for fact in facts:
        for rx in FACT_RES:
            for m in rx.finditer(fact):
                name = m["name"].strip().rstrip(".'-")
                if name.lower() not in ("the user", "user", "he", "she", "they", "my", "his", "her"):
                    out[_rel(m["rel"])] = name
    return out


def resolve(text: str, facts: list[str]) -> str:
    """ "Message my brother hi" -> "Message Kabir hi", when a fact says who that is."""
    known = aliases(facts)
    if not known or TEACH_RE.match(text.strip()):
        return text

    def swap(m):
        name = known.get(_rel(m["rel"]))
        return (name + (m["s"] or "")) if name else m[0]
    new = MY_RE.sub(swap, text)
    if new != text:
        print(f"[people] {', '.join(f'my {r}' for r in known if re.search(rf'\bmy {r}', text, re.I))} -> known name")
    return new


def teach(text: str) -> tuple[str, str] | None:
    """(fact, reply) for "Kabir is my brother"."""
    if m := TEACH_RE.match(text.strip()):
        name, rel = m["name"].strip().rstrip(".'-"), _rel(m["rel"])
        return f"The user's {rel} is {name}.", f"Got it. {name} is your {rel}."
    return None
