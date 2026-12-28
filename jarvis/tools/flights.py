"""Flight search: loads the search on Google Flights in Jarvis's own hidden browser (research.read_page),
presses "View more flights" until every flight is listed, reads them all, and ranks them in code.
Nothing appears on your screen, so it needs no yes. Prices, times and durations are copied from the page and spoken by Jarvis itself, never
restated by the model (it misreports numbers). It never books anything: you pick and pay yourself.

Each result on the page is a link whose label is a full sentence, e.g. "From 6551 Indian rupees.
Nonstop flight with IndiGo. Leaves Indira Gandhi International Airport at 3:30 AM on Sunday,
December 20 and arrives at ... at 5:55 AM on Sunday, December 20. Total duration 2 hr 25 min.
Select flight". The page's raw text is kept in tmp/flights-page.txt, to see what changed if
Google's layout ever breaks this.
"""

import re
import time
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime

from jarvis.config import ROOT
from jarvis.tools import research
from jarvis.tools.registry import ToolResult, tool

RAW_FILE = ROOT / "tmp" / "flights-page.txt"
SPOKEN = 3               # flights read out; the rest are kept for follow-ups

FLIGHT_RE = re.compile(
    r"From (?P<price>[\d,]+) (?P<currency>[A-Za-z ]+?)\.(?: [^.]*?(?:round trip|total)[^.]*\.)?"
    r" (?P<stops>Nonstop|\d+ stops?) flights? with (?P<airline>.+?)\."
    r"(?P<middle>.*?)Leaves (?P<origin>.+?) at (?P<dep>\d{1,2}:\d{2} [AP]M) on (?P<dep_day>[^.]+?)"
    r" and arrives at (?P<dest>.+?) at (?P<arr>\d{1,2}:\d{2} [AP]M) on (?P<arr_day>[^.]+?)\."
    r" Total duration (?P<duration>[^.]+?)\.(?P<rest>.*)$")
DURATION_RE = re.compile(r"(?:(\d+) hr)?\s*(?:(\d+) min)?")
LAYOVER_RE = re.compile(r"(?:Layover \(\d+ of \d+\) is a |)(\d+ hr(?: \d+ min)?|\d+ min)(?: overnight)? layover at (.+?)(?: in [^.]+)?\.")


@dataclass
class Flight:
    price: int
    currency: str
    airline: str
    stops: int
    dep: str        # "3:30 AM", as on the page
    arr: str
    dep_minutes: int  # minutes after midnight, for sorting and "after 6 PM"
    arr_minutes: int
    next_day: bool  # arrives a later day than it leaves
    minutes: int    # total duration
    duration: str   # "2 hr 25 min", as on the page
    layovers: str   # "2 hr layover at Hyderabad", "" when nonstop

    def spoken(self) -> str:
        stops = "nonstop" if self.stops == 0 else f"{self.stops} stop{'s' * (self.stops > 1)}"
        via = f" ({self.layovers})" if self.layovers else ""
        arrives = f"{self.arr}{' next day' if self.next_day else ''}"
        hours, mins = divmod(self.minutes, 60)
        length = f"{hours} hour{'s' * (hours != 1)}" + (f" {mins}" if mins else "")
        money = f"{self.price:,} {'rupees' if 'rupee' in self.currency.lower() else self.currency}"
        return f"{self.airline}, {self.dep} to {arrives}, {stops}{via}, {length}, {money}"


_last: dict = {"flights": [], "origin": "", "destination": "", "day": None, "at": 0.0, "url": ""}  # follow-ups ("only nonstop", "fastest") re-rank these


# ---- reading the page ----------------------------------------------------------------------

def _clock(text: str) -> int:
    t = datetime.strptime(text.replace(" ", " "), "%I:%M %p")
    return t.hour * 60 + t.minute


def _minutes(text: str) -> int:
    m = DURATION_RE.search(text)
    return int(m[1] or 0) * 60 + int(m[2] or 0) if m else 0


def parse_flight(label: str) -> Flight | None:
    m = FLIGHT_RE.search(" ".join(label.split()))
    if not m:
        return None
    layovers = "; ".join(f"{t} layover at {place}" for t, place in LAYOVER_RE.findall(m["middle"] + m["rest"]))
    return Flight(price=int(m["price"].replace(",", "")), currency=m["currency"].strip(),
                  airline=m["airline"].strip(), stops=0 if m["stops"] == "Nonstop" else int(m["stops"].split()[0]),
                  dep=m["dep"], arr=m["arr"], dep_minutes=_clock(m["dep"]), arr_minutes=_clock(m["arr"]),
                  next_day=m["dep_day"].strip() != m["arr_day"].strip(),
                  minutes=_minutes(m["duration"]), duration=m["duration"].strip(), layovers=layovers)


def collect(url: str) -> list[Flight]:
    """Every flight for the search, read in Jarvis's own hidden browser with the list fully opened."""
    page = research.read_page(url, labelRegex=r"^From\s",
                              moreRegex=r"^(view|show) more flights$|^more flights$")
    RAW_FILE.parent.mkdir(parents=True, exist_ok=True)
    RAW_FILE.write_text("\n".join(page["labels"]) + "\n\n" + page["text"])
    flights, keys = [], set()
    for label in page["labels"]:
        flight = parse_flight(label)
        key = flight and (flight.airline, flight.dep, flight.arr, flight.price)
        if flight and key not in keys:  # the same flight can be listed under "Top" and "Other"
            keys.add(key)
            flights.append(flight)
    return flights


# ---- ranking ---------------------------------------------------------------------------------

SORTS = {
    "cheapest": lambda f: (f.price, f.minutes),
    "fastest": lambda f: (f.minutes, f.price),
    "earliest": lambda f: (f.dep_minutes, f.price),
    "latest": lambda f: (-f.dep_minutes, f.price),
    "earliest arrival": lambda f: (f.arr_minutes + 1440 * f.next_day, f.price),
}


def _time_of(text: str) -> int | None:
    """ "6 PM", "18:00", "6:30 pm", "evening" -> minutes after midnight."""
    text = text.strip().lower()
    if not text:
        return None
    words = {"morning": 5 * 60, "noon": 12 * 60, "afternoon": 12 * 60, "evening": 17 * 60, "night": 20 * 60}
    if text in words:
        return words[text]
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", text)
    if not m:
        raise ValueError(f"I couldn't understand the time {text!r}.")
    hour, minute, half = int(m[1]), int(m[2] or 0), (m[3] or "").replace(".", "")
    if half == "pm" and hour < 12:
        hour += 12
    if half == "am" and hour == 12:
        hour = 0
    return hour * 60 + minute


def _airline_matches(wanted: str, airline: str, flights: list[Flight]) -> bool:
    """ "Air India" means Air India, not also Air India Express, when Air India itself is on offer."""
    wanted = wanted.lower().strip()
    if any(f.airline.lower() == wanted for f in flights):
        return airline.lower() == wanted
    return wanted in airline.lower()


def preferences(text: str) -> dict:
    """What a spoken request asks for: "cheapest", "time wise", "nonstop", "in the evening", "after 6 PM"."""
    t = text.lower()
    found = {}
    if re.search(r"\b(fastest|quickest|shortest|time ?wise|quick)\b", t):
        found["sort"] = "fastest"
    elif re.search(r"\b(best|overall|good balance|balanced)\b", t):
        found["sort"] = "best"
    elif re.search(r"\b(earliest|first flight)\b", t):
        found["sort"] = "earliest"
    elif re.search(r"\b(latest|last flight)\b", t):
        found["sort"] = "latest"
    elif re.search(r"\b(cheapest|cheaper|lowest price|price ?wise|budget)\b", t):
        found["sort"] = "cheapest"
    if m := re.search(r"\b(?:only |just )?(indigo|air india express|air india|akasa(?: air)?|spicejet|vistara|"
                      r"emirates|qatar(?: airways)?|etihad|lufthansa|british airways|singapore airlines)\b", t):
        found["airline"] = {"akasa": "Akasa Air", "qatar": "Qatar Airways"}.get(m[1], m[1].title().replace("Indigo", "IndiGo").replace("Spicejet", "SpiceJet"))
    if m := re.search(r"\b(?:read|tell|give|show|list) (?:me )?(?:the )?(?:top )?(\d+|five|ten|all)\b", t):
        found["count"] = {"five": 5, "ten": 10, "all": 25}.get(m[1]) or int(m[1])
    if re.search(r"\b(non ?-?stop|direct)\b", t):
        found["nonstop_only"] = True
    elif re.search(r"\b(with (?:a |one |)stops?|layovers?|connecting|one stop|1 stop)\b", t):
        found["with_stops"] = True
    times = {"morning": ("5 am", "12 pm"), "afternoon": ("12 pm", "5 pm"), "evening": ("5 pm", "9 pm"),
             "night": ("8 pm", "")}
    for word, (start, end) in times.items():
        if re.search(rf"\b(in the |at |this |tomorrow )?{word}\b", t):
            found["depart_after"] = start
            if end:
                found["depart_before"] = end
    clock = r"(\d{1,2}(?::\d{2})?\s*(?:am|pm|a\.m\.|p\.m\.)?)"
    if m := re.search(rf"\b(?:leaving |departing |that leaves? )?after {clock}", t):
        found["depart_after"] = m[1]
    if m := re.search(rf"\b(?:leaving |departing )before {clock}", t):
        found["depart_before"] = m[1]
    if m := re.search(rf"\b(?:arriving |arrive |reach(?:ing)? |land(?:ing)? )(?:by|before) {clock}", t):
        found["arrive_before"] = m[1]
    if m := re.search(r"\b(?:under|below|less than|within|max(?:imum)?) (?:rs\.? ?|₹ ?|inr ?)?([\d,]+)", t):
        found["max_price"] = int(m[1].replace(",", ""))
    if m := re.search(r"\bfor (\d+|two|three|four|five|six) (?:people|persons|adults|passengers|of us)", t):
        words = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6}
        found["adults"] = int(words.get(m[1], m[1]))
    return found


def _balanced(flights: list[Flight]):
    """'Best': price and duration weighed equally, each scaled to the range on offer."""
    lo_p, hi_p = min(f.price for f in flights), max(f.price for f in flights)
    lo_m, hi_m = min(f.minutes for f in flights), max(f.minutes for f in flights)
    return lambda f: ((f.price - lo_p) / ((hi_p - lo_p) or 1) + (f.minutes - lo_m) / ((hi_m - lo_m) or 1), f.price)


FILTER_KEYS = ("sort", "nonstop_only", "with_stops", "depart_after", "depart_before", "arrive_before", "airline",
               "max_price")


def rank(flights: list[Flight], sort: str = "cheapest", nonstop_only: bool = False, with_stops: bool = False,
         depart_after: str = "", depart_before: str = "", arrive_before: str = "", airline: str = "",
         max_price: int = 0) -> list[Flight]:
    after, before, arrive = _time_of(depart_after), _time_of(depart_before), _time_of(arrive_before)
    keep = [f for f in flights
            if (not nonstop_only or f.stops == 0)
            and (not with_stops or f.stops > 0)
            and (after is None or f.dep_minutes >= after)
            and (before is None or f.dep_minutes <= before)
            and (arrive is None or (not f.next_day and f.arr_minutes <= arrive))
            and (not airline or _airline_matches(airline, f.airline, flights))
            and (not max_price or f.price <= int(max_price))]
    sort = (sort or "cheapest").lower().strip()
    if not keep:
        return []
    key = _balanced(keep) if sort in ("best", "balanced", "overall") else SORTS.get(sort)
    if key is None:
        raise ValueError(f"I can sort by {', '.join(['best', *SORTS])}, not {sort!r}.")
    return sorted(keep, key=key)


def _filters_said(f: dict) -> str:
    parts = [p for p in ("nonstop" if f.get("nonstop_only") else "", "with a stop" if f.get("with_stops") else "",
                         f.get("airline") or "",
                         f"leaving after {f['depart_after']}" if f.get("depart_after") else "",
                         f"leaving before {f['depart_before']}" if f.get("depart_before") else "",
                         f"arriving by {f['arrive_before']}" if f.get("arrive_before") else "",
                         f"under {int(f['max_price']):,}" if f.get("max_price") else "") if p]
    return ", ".join(parts)


LISTED = 25  # flights handed to the model as text; all 300 made each follow-up take 40 s


def _say(flights: list[Flight], f: dict, count: int) -> ToolResult:
    sort = (f.get("sort") or "cheapest").lower()
    if not flights:
        text = ("I couldn't read any flights from the page. It may still be loading, or Google changed "
                "the layout; the page is open for you to look at.")
        return ToolResult(text, spoken=text)
    ranked = rank(flights, **{k: v for k, v in f.items() if k in FILTER_KEYS})
    filters = _filters_said(f)
    if not ranked:
        text = f"Of the {len(flights)} flights, none are {filters}."
        return ToolResult(text, spoken=text)
    shown = ranked[:max(1, int(count or SPOKEN))]
    label = {"best": "Best overall", "balanced": "Best overall", "overall": "Best overall"}.get(sort, sort.capitalize())
    head = f"I checked {len(flights)} flights" + (f"; {len(ranked)} are {filters}" if filters else "") + "."
    lines = [f"{label}: {shown[0].spoken()}."] + [f"Then {x.spoken()}." for x in shown[1:]]
    spoken = " ".join([head, *lines])
    listing = "\n".join(f"{i}. {x.spoken()}" for i, x in enumerate(ranked[:LISTED], 1))
    more = f"\n(and {len(ranked) - LISTED} more; rank_flights filters them)" if len(ranked) > LISTED else ""
    result = ToolResult(f"{spoken}\nMatching flights, in this order:\n{listing}{more}", spoken=spoken)
    result.flight_summary = [{"fares": [x.spoken() for x in ranked[:3]], "checked": len(flights)}]
    return result


def _with_route(result, origin, destination, when):
    if not result.flight_summary:
        result.flight_summary = [{"fares": [], "note": result.spoken or result.text}]
    result.flight_summary[0].update(route=f"{origin} → {destination}", date=when.isoformat() if when else "", source="Google Flights")
    return result


# ---- tools -----------------------------------------------------------------------------------

def flight_day(spoken: str) -> date:
    """events' day parser, plus "the 20th" (this month, or next month if that's past)."""
    spoken = re.sub(r"(\d)(?:st|nd|rd|th)? of ", r"\1 ", spoken)  # "16th of January" -> "16 January"
    from jarvis.tools.events import _parse_day
    m = re.fullmatch(r"(?:on )?(?:the )?(\d{1,2})(?:st|nd|rd|th)?", spoken.strip().lower())
    if m:
        today = date.today()
        d = date(today.year, today.month, int(m[1]))
        if d < today:
            d = date(today.year + (today.month == 12), today.month % 12 + 1, int(m[1]))
        return d
    d = _parse_day(re.sub(r"^(?:on )?the ", "", spoken.strip(), flags=re.I))  # "the 22nd December"
    if d < date.today():
        raise ValueError(f"{d:%-d %B} has already passed.")
    return d


def search_url(origin: str, destination: str, day: date, adults: int = 1) -> str:
    q = f"Flights from {origin} to {destination} on {day.isoformat()} one way"
    if adults > 1:
        q += f" for {adults} adults"
    return "https://www.google.com/travel/flights?" + urllib.parse.urlencode({"q": q, "hl": "en", "curr": "INR"})


FILTER_PARAMS = {
    "sort": {"type": "string", "description": "cheapest (default), fastest, best (price and time together), "
                                              "earliest, latest, earliest arrival"},
    "nonstop_only": {"type": "boolean"},
    "with_stops": {"type": "boolean", "description": "only flights with a stop"},
    "depart_after": {"type": "string", "description": "e.g. 6 PM, morning"},
    "depart_before": {"type": "string"},
    "arrive_before": {"type": "string"},
    "airline": {"type": "string"},
    "max_price": {"type": "integer"},
    "count": {"type": "integer", "description": "how many to read out, default 3"},
}


# "16th to 21st January", "16 January returning 21 January": the user's trip in one phrase. Given whole, it
# got "I need a specific day, not a range" four times running.
RANGE_RE = re.compile(r"^(?P<out>.+?)\s*(?:-|–|to|till|until|and|,?\s*(?:and )?(?:coming back|returning|back|return(?:ing)? on)(?: on)?)"
                      r"\s+(?:on )?(?P<back>(?:the )?\d{1,2}(?:st|nd|rd|th)?(?:\s+(?:of\s+)?\w+)?|\w+day)$", re.I)
MONTH_RE = re.compile(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)


def split_trip(day: str) -> tuple[str, str]:
    """ "16 to 21 January" -> ("16 January", "21 January"); a single day -> (day, "")."""
    m = RANGE_RE.match(day.strip())
    if not m:
        return day, ""
    out, back = m["out"].strip(), m["back"].strip()
    month = MONTH_RE.search(back) or MONTH_RE.search(out)
    if month and not MONTH_RE.search(out):
        out = f"{out} {month[0]}"
    if month and not MONTH_RE.search(back) and not back.lower().endswith("day"):
        back = f"{back} {MONTH_RE.search(out)[0]}"
    return out, back


@tool("find_flights", "Search every flight between two places on a day (Google Flights, read in the background) "
                      "and rank them. Ask for origin, destination and day if missing. day: e.g. December 20, "
                      "Friday, the 20th. return_day: the day back, for a return trip (both are searched).",
      {"origin": {"type": "string"}, "destination": {"type": "string"}, "day": {"type": "string"},
       "return_day": {"type": "string"}, "adults": {"type": "integer"}, **FILTER_PARAMS},
      ["origin", "destination", "day"])
def find_flights(origin: str, destination: str, day: str, adults: int = 1, count: int = SPOKEN, return_day: str = "",
                 **filters) -> ToolResult:
    day, back = split_trip(day)
    return_day = (return_day or back).strip()
    if return_day:
        going = find_flights(origin, destination, day, adults, count, **filters)
        coming = find_flights(destination, origin, return_day, adults, count, **filters)
        text = f"Going, {day}: {going.spoken or going.text} Coming back, {return_day}: {coming.spoken or coming.text}"
        return ToolResult(text, spoken=text, flight_summary=going.flight_summary + coming.flight_summary)
    when = flight_day(day)
    url = search_url(origin, destination, when, max(1, int(adults or 1)))
    research.remember(url, f"Google Flights from {origin} to {destination}")
    try:
        flights = collect(url)
    except research.Blocked:
        text = ("Google Flights isn't answering my searches right now: it thinks there have been too many from this "
                "Mac. That usually clears within an hour. Say 'open it' to see the search in your browser.")
        return _with_route(ToolResult(text, spoken=text), origin, destination, when)
    _last.update(flights=flights, origin=origin.lower(), destination=destination.lower(), day=when,
                 at=time.monotonic(), url=url)
    print(f"[flights] read {len(flights)} flights")
    return _with_route(_say(flights, filters, count), origin, destination, when)


@tool("rank_flights", "Re-sort or filter the flights from the last search, without searching again: 'which is "
                      "fastest', 'only nonstop', 'any with a stop', 'after 6 PM', 'only IndiGo', 'under 7000'.",
      {**FILTER_PARAMS, "origin": {"type": "string"}, "destination": {"type": "string"}, "day": {"type": "string"}}, [])
def rank_flights(count: int = SPOKEN, origin: str = "", destination: str = "", day: str = "", **filters) -> ToolResult:
    if not _last["flights"]:
        text = "I haven't searched for flights yet. Tell me where from, where to, and which day."
        return ToolResult(text, spoken=text)
    # The model repeats the trip with each follow-up; only a different trip needs a new search.
    different = ((origin and origin.lower() not in _last["origin"] and _last["origin"] not in origin.lower())
                 or (destination and destination.lower() not in _last["destination"]
                     and _last["destination"] not in destination.lower()))
    if not different and day:
        try:
            different = flight_day(day) != _last["day"]
        except ValueError:
            pass
    if different:
        return ToolResult("That's a different trip from the last search: call find_flights for it.")
    return _with_route(_say(_last["flights"], filters, count), _last["origin"], _last["destination"], _last["day"])


FOLLOWUP_WORDS = set("""which what what's whats is are the a an any only just show me read give tell list sort by now and
about with without stop stops stopping leave leaves leaving depart departing departs after before in at by under below
less than within one ones flight flights option options those them it of cheapest cheaper cheap fastest quickest
shortest quick best overall earliest latest first last nonstop non direct layover layovers connecting morning
afternoon evening night arrive arriving arrival reach reaching land landing am pm price time wise rupees rs inr top
five ten all please jarvis how about instead there do you have indigo air india express akasa spicejet vistara
emirates qatar airways etihad lufthansa british singapore airlines""".split())


def is_followup(text: str) -> bool:
    """ "Which ones leave after 6 PM?" is about the flights; "what's the fastest car?" isn't."""
    words = re.findall(r"[a-z']+|\d+(?::\d+)?", text.lower())
    if "flight" in words or "flights" in words:
        return True
    return bool(words) and all(w in FOLLOWUP_WORDS or w[0].isdigit() for w in words)


def recent_search(seconds: float = 900) -> bool:
    """A search in the last 15 minutes: "which is fastest?" is about it."""
    return bool(_last["flights"]) and time.monotonic() - _last.get("at", 0) < seconds
