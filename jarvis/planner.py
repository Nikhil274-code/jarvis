"""Planning: requests that need several things done ("plan my trip to Prague on the 18th", "check the weather
in Goa and find flights there for Friday, then tell me what's on my calendar").

Gemma 4B, choosing among ~100 tools, does one step and stops. So the plan is made outside it: known jobs
have recipes written in code; anything else is split by one narrow no-tool prompt (PLAN_PROMPT). Each
step then runs through the normal request path (shortcuts, tools, the yes/no for actions) on its own,
quietly, and one short briefing is written from all the results at the end (SUMMARY_PROMPT).

Used by Agent.handle (jarvis/agent.py).
"""

import re
from dataclasses import dataclass

MAX_STEPS = 5
FORECAST_DAYS = 6
MIN_WORDS = 6
# Words that join two separate jobs. Plain "and" is everywhere ("salt and pepper"), so it counts only
# when a verb follows it; the model then decides whether it's really several jobs (it answers ONE if not).
JOIN_RE = re.compile(r"\b(?:and then|then|after that|afterwards|and also|also|plus)\b|,\s*and\b|\band (?:open|close|quit|"
                     r"find|search|look|check|send|message|text|call|tell|show|play|set|remind|get|read|write|type|book|"
                     r"move|put|compare|add|make|give|list|summari[sz]e|email|start|turn|what|how|when|where|who)\b", re.I)

TRIP_RE = re.compile(r"\b(?:plan|organi[sz]e|prepare|sort out|set up) (?:my|a|the|our) (?:trip|holiday|vacation|visit|"
                     r"weekend) to (?P<place>[a-z][a-z .'-]*?)(?:,? (?:on|for|from|this|next) (?P<day>[\w .'-]+?))?"
                     r"(?: please)?\W*$", re.I)

PLAN_PROMPT = """You split a voice request to a Mac assistant into separate steps.
The request: "{said}"
If it asks for only one thing, answer exactly: ONE
Otherwise write each step on its own line as: short label | the step as a complete request on its own
Write every step so it makes sense alone (name the place, person or day again; never "it" or "there"), in the order
it should be done, at most {max_steps} steps, nothing else.
Example: "check the weather in Goa and find flights there for Friday, then what's on my calendar"
weather in Goa | what's the weather in Goa
flights to Goa | find flights to Goa on Friday
your calendar | what's on my calendar on Friday"""

SUMMARY_PROMPT = """You are Jarvis, a calm, dry, concise voice assistant. The user asked: "{said}"
You did these steps; their results:
{results}
Say the outcome to the user in at most 60 words: two to four short spoken sentences, plain words, no lists, no markdown. Give the key facts
and numbers exactly as in the results, say plainly what didn't work, and end with the one obvious next step if
there is one. Use only facts and numbers that appear in the results, copied exactly; never ask the user for anything.
Don't mention steps or results; just brief them."""


# Results that only say what the screen already shows.
OBVIOUS_RE = re.compile(r"^(?:Opened|Closed|Switched to|Moved|Scrolled|Pressed|Typed it|Done)\b", re.I)


@dataclass
class Step:
    label: str    # "flights to Prague"
    request: str  # "find flights to Prague on the 18th": run as if the user had said it


def recipe(said: str, home: str) -> list[Step] | None:
    """Known multi-step jobs, planned in code."""
    if m := TRIP_RE.search(said.strip()):
        place = m["place"].strip().title()
        day = (m["day"] or "").strip()
        date = None
        if day:
            from jarvis.tools.flights import flight_day
            try:
                date = flight_day(day)  # "the 18th" -> 18 December: the calendar didn't understand "the 18th"
            except ValueError:
                date = None
        when = f" on {date:%-d %B}" if date else ""
        # A forecast reaches about a week; further out, the usual weather for the month is the useful answer.
        far = date is not None and (date - __import__("datetime").date.today()).days > FORECAST_DAYS
        weather = (Step(f"weather in {place}", f"what's the usual weather in {place} in {date:%B}") if far
                   else Step(f"weather in {place}", f"what's the weather in {place}{when}"))
        steps = [Step(f"flights to {place}", f"find flights from {home} to {place}{when}") if date else None,
                 weather,
                 Step("your calendar", f"what's on my calendar{when}" if date else "what's on my calendar tomorrow"),
                 Step(f"what to do in {place}", f"top things to do in {place}")]
        return [s for s in steps if s]
    return None


def might_need(said: str) -> bool:
    """Cheap check before asking the model to split anything."""
    return len(said.split()) >= MIN_WORDS and bool(JOIN_RE.search(said))


def parse_plan(text: str) -> list[Step] | None:
    if not text or text.strip().upper().startswith("ONE"):
        return None
    steps = []
    for line in text.strip().splitlines():
        label, sep, request = line.partition("|")
        if sep and label.strip() and len(request.split()) >= 2:
            steps.append(Step(label.strip(" -*.0123456789"), request.strip().strip('"')))
    return steps[:MAX_STEPS] if len(steps) >= 2 else None


def announce(steps: list[Step]) -> str:
    labels = [s.label[:1].lower() + s.label[1:] for s in steps]
    joined = labels[0] if len(labels) == 1 else ", ".join(labels[:-1]) + " and " + labels[-1]
    return f"On it: {joined}."


def results_block(steps: list[Step], results: list[str]) -> str:
    return "\n".join(f"- {s.label}: {r}" for s, r in zip(steps, results))


def whole_sentences(text: str) -> str:
    """Drops a sentence cut off by the token limit ("Please provide a sp")."""
    text = text.strip()
    if text and text[-1] not in ".!?\"'":
        cut = max(text.rfind(". "), text.rfind("! "), text.rfind("? "))
        text = text[:cut + 1] if cut > 0 else text
    return text
