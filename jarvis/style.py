"""How a reply sounds, fixed in code: every sentence the model writes passes through here before it's spoken.

Told in its instructions not to, Gemma still opened with "The search results point to...", "It seems...", "The
system indicated that...", and read lists out item by item ("1." ... "2." ...). Each is a habit of written chat;
a person saying it out loud doesn't talk like that (log of 2026-12-10).
"""

import re

# Openers that only say where an answer came from. Dropped; the rest of the sentence stands on its own.
DROP_OPENERS = [
    r"(?:based on|according to|from) (?:the |my |these |those |what )?(?:search(?:es)? |web |lookup )?"
    r"(?:results?|information|info|data|sources|search(?:es)?|research|lookup|i (?:found|see|can see))[^,]{0,40},\s*",
    r"(?:the |my )?(?:search |web |lookup )?results? (?:show|shows|say|says|suggest|suggests|indicate|indicates|"
    r"mention|mentions|confirm|confirms) that\s+",
    r"(?:the )?(?:system|tool|app|lookup|search) (?:indicated|indicates|reported|reports|returned|returns|said|says|"
    r"showed|shows)(?: that)?\s+",
    r"it (?:seems|appears|looks)(?: like| as if| as though| that)?\s+",
    r"(?:certainly|of course|absolutely|sure thing|great question|good question|alright|all right)[,!.]\s+",
    r"(?:as an ai(?: language model)?|as a (?:voice |virtual |digital )?assistant|as jarvis)(?: on your mac)?,?\s+",
    r"i (?:can|could) (?:confirm|tell you|say) that\s+",
    r"(?:it is|it's) (?:important|worth) (?:to note|noting) that\s+",
]
DROP_OPENER_RE = re.compile(r"^(?:" + "|".join(DROP_OPENERS) + r")", re.I)
# "The search results point to Ollama and..." has no clause after it to keep: said the way a person would.
POINT_TO_RE = re.compile(r"^(?:the |my )?(?:search |web )?results? (?:point to|show|include|list|mention|cover)\s+", re.I)
REWORDS = [
    (re.compile(r"\bI (?:have )?attempted to\b", re.I), "I tried to"),
    (re.compile(r"\bI was unable to\b", re.I), "I couldn't"),
    (re.compile(r"\bI am unable to\b", re.I), "I can't"),
    (re.compile(r"\bin order to\b", re.I), "to"),
    (re.compile(r"\bplease note that\s+", re.I), ""),
    (re.compile(r"\bit seems (?:that )?", re.I), ""),
]
MARKDOWN_RE = re.compile(r"\*\*|__|`|^#+\s*|\[(?:[^\]]*)\]\([^)]*\)")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*•]|\d{1,2}[.)]|[a-h][.)])\s+(?P<item>.+)$", re.I | re.S)
# "Agentic Workflow: planning tasks, running tools" -> "agentic workflow": the item's name is enough out loud.
ITEM_HEAD_RE = re.compile(r"^(?P<head>[^:]{2,40}):\s+\S")
# "I don't have any context on Verstappen": said before looking anything up.
DODGE_RE = re.compile(r"^(?:i (?:don't|do not) (?:have|know) (?:any |enough |much )?(?:[\w-]+ ){0,2}(?:context|information|info|details|"
                      r"data|knowledge|real-time|up-to-date|current)|i'?m not (?:sure|aware) (?:what|who|which|about|of)|"
                      r"i (?:don't|do not) know (?:who|what|which|about)|i (?:can't|cannot) (?:access|browse|check)|"
                      # "I can search for race summaries if you tell me which race": asking instead of looking
                      r"i (?:can|could) (?:search|look|check|find)\b|"
                      # "Searching for Opus 5.5 vs GPT 6.3.", and nothing was searched
                      r"(?:searching (?:for|the)|looking (?:up|into|for|that up)|let me (?:search|look|check)|i(?:'ll| will) (?:search|look up))\b|(?:could|can) you (?:tell me|specify|"
                      r"clarify|be more specific)|which [\w ]{1,20} (?:are you referring to|do you mean)|i(?:'d)? need (?:to know|more "
                      r"(?:details|context|information))|i'?m not sure which|[\w ]{0,30}(?:you are|you're) referring to)", re.I)


def tidy(sentence: str) -> str:
    """One sentence as it should be said; "" when nothing worth saying is left."""
    s = MARKDOWN_RE.sub("", sentence).strip()
    if m := LIST_ITEM_RE.match(s):
        s = m["item"].strip()
    for _ in range(2):  # "Based on the results, it seems the site is down" has two
        trimmed = DROP_OPENER_RE.sub("", s)
        if trimmed == s:
            break
        s = trimmed
    if POINT_TO_RE.match(s):
        rest = POINT_TO_RE.sub("", s)
        s = "Top results: " + rest[:1].lower() + rest[1:]
    for pattern, new in REWORDS:
        s = pattern.sub(new, s)
    s = re.sub(r"\s{2,}", " ", s).strip(" ,;")
    if len(re.sub(r"\W", "", s)) < 2:
        return ""
    return s[0].upper() + s[1:]


def is_list_item(sentence: str) -> bool:
    return bool(LIST_ITEM_RE.match(MARKDOWN_RE.sub("", sentence).strip()))


def item_name(sentence: str) -> str:
    s = tidy(sentence).rstrip(".!?")
    if m := ITEM_HEAD_RE.match(s):
        s = m["head"]
    else:
        s = re.split(r"[,;(]| - | — ", s)[0]
    words = s.split()
    s = " ".join(words[:8])
    # "Local Execution" -> "local execution"; names like "Ollama" and "WhatsApp" keep their capitals.
    return " ".join(w.lower() if w.istitle() and w.lower() in COMMON_WORDS else w for w in s.split())


COMMON_WORDS = set("""a an the and or of for to in on with by local execution agentic workflow workflows integration
planning tasks tools memory privacy speed price cost safety support performance design quality security
battery camera display storage weather news update updates features feature model models agents agent
better faster cheaper easier open source free paid""".split())


def spoken_list(head: str | None, items: list[str]) -> str:
    """"The top repos focus on:" + three items -> "The top repos focus on agentic workflow, local execution
    and integration." """
    names = [n for n in (item_name(i) for i in items) if n]
    if not names:
        return tidy(head) if head else ""
    joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    if head:
        h = tidy(head).rstrip(":").rstrip()
        return f"{h} {joined}." if re.search(r"\b(?:on|are|is|include|includes|like|:)$", h) else f"{h}: {joined}."
    return joined[0].upper() + joined[1:] + "."


def is_dodge(sentence: str) -> bool:
    """ "I don't know who that is", also after a softening start ("I can check things on Earth, but I don't have
    information on the distance to the moon")."""
    s = tidy(sentence)
    return bool(DODGE_RE.match(s) or any(DODGE_RE.match(part.strip()) for part in re.split(r",\s*(?:but|though|however)\s+", s)[1:]))


def may_dodge(clause: str) -> bool:
    """A first clause that could still turn into "I don't know": not started early, so the whole sentence is seen."""
    return bool(re.match(r"^(?:i\b|i'm|unfortunately|sorry|as an|my (?:knowledge|information|data))", clause.strip(), re.I))
