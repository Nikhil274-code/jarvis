"""Movie showtimes from BookMyShow, read in Jarvis's hidden browser: "what 3D shows of Avengers Doomsday are there
at Ambience Mall on the 20th?" Jarvis says the times itself; it never books (say "open it" to book yourself).

BookMyShow pages are found by their codes: the movie's from the city's movie list (/movies/<region>/<slug>/ET...),
a cinema's from the links on that movie's showtimes page (/cinemas/<region>/<slug>/buytickets/<CODE>/...).
Cinema codes are kept in data/cinemas.json, so a cinema asked about before takes one page read (~10 s).
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

from jarvis import tasks
from jarvis.config import ROOT, load_config
from jarvis.tools.registry import tool

CINEMAS_FILE = ROOT / "data" / "cinemas.json"
# BookMyShow pages that don't depend on each other are read at the same time, each in its own hidden browser.
_POOL = ThreadPoolExecutor(max_workers=3, thread_name_prefix="bms")
BMS = "https://in.bookmyshow.com"
REGIONS = {"national-capital-region-ncr": ("delhi", "new delhi", "gurugram", "gurgaon", "noida", "greater noida",
                                           "faridabad", "ghaziabad", "ncr"),
           "mumbai": ("mumbai", "thane", "navi mumbai"), "bengaluru": ("bengaluru", "bangalore"),
           "hyderabad": ("hyderabad",), "chennai": ("chennai",), "pune": ("pune",), "kolkata": ("kolkata",),
           "chandigarh": ("chandigarh", "mohali", "panchkula"), "jaipur": ("jaipur",), "ahmedabad": ("ahmedabad",)}
REGION_CODES = {"national-capital-region-ncr": "ncr", "mumbai": "mumbai", "bengaluru": "bang", "hyderabad": "hyd",
                "chennai": "chen", "pune": "pune", "kolkata": "kolk", "chandigarh": "chd", "jaipur": "jaip",
                "ahmedabad": "ahd"}
LANG_CODES = {"ENG", "HIN", "TAM", "TEL", "MAL", "KAN", "BEN", "MAR", "PUN", "GUJ", "ODI"}
TIME_LINE = re.compile(r"^(\d{1,2}):(\d\d) ?([AP]M)$")
RATING = re.compile(r"\((?:U|UA|A|S)[^)]*\)\s*$")
# Words that don't tell cinemas apart ("Ambience Mall Delhi NCR" is about the Ambience part).
FILLER = {"mall", "cinema", "cinemas", "the", "multiplex", "theatre", "theater", "and", "ncr", "delhi", "in", "at",
          "of", "near", "me"}
FORMATS = re.compile(r"\b(3d|2d|imax|4dx|ice|gold|insignia|dolby|screenx|director'?s cut)\b", re.I)

_movies: dict = {}  # region -> {"at": monotonic, "links": [...]}
_last: dict = {}    # the last question, for "what about 3D?" right after
FOLLOW_UP_SECONDS = 600


def pick_from_tie(text: str) -> str | None:
    """After "There's more than one: A, or B. Which one?": the cinema the answer names ("the Gurugram one")."""
    # Only as the answer to that question: soon after it, and not "open the first one" (a file or web result).
    if not (_last.get("tied") and time.monotonic() - _last.get("tied_at", 0) < 120) or re.match(
            r"\s*(?:please )?(?:open|play|click|read|send|show me|delete|close)\b", text, re.I):
        return None
    order = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "last": len(_last["tied"]) - 1}
    words = _words(text)
    if len(words) <= 4 and (n := next((order[w] for w in words if w in order), None)) is not None \
            and n < len(_last["tied"]):
        return _last["tied"][n].replace("-", " ")
    words = [w for w in words if w not in ("one", "that", "the", "please", "mall", "cinema", "at", "in")]
    if not words:
        return None
    hits = [slug for slug in _last["tied"] if any(_like(w, part) for w in words for part in slug.split("-")
                                                   if part not in "-".join(t for t in _last["tied"] if t != slug).split("-"))]
    return hits[0].replace("-", " ") if len(hits) == 1 else None


def recent() -> dict | None:
    """The last showtimes question's movie, cinema and day, if it was asked in the last 10 minutes."""
    if _last and time.monotonic() - _last["at"] < FOLLOW_UP_SECONDS:
        return {k: _last[k] for k in ("movie", "cinema", "day", "format")}
    return None


def _region() -> str:
    city = str(load_config().get("weather", {}).get("location") or "").lower()
    return next((r for r, names in REGIONS.items() if city in names), "national-capital-region-ncr")


def _read(url: str, **opts) -> dict:
    from jarvis.tools.research import read_page
    return read_page(url, **opts)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))


def _like(a: str, b: str) -> bool:
    """Same word, or one starts the other (Whisper hears "Ambience" as "Ambien")."""
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


def _filler(word: str) -> bool:
    """Whisper splits "Ambience Mall" into "Ambien small": "small" is the filler "mall" misheard."""
    from difflib import SequenceMatcher
    return word in FILLER or (len(word) >= 4 and any(SequenceMatcher(None, word, f).ratio() >= 0.85 for f in FILLER
                                                     if len(f) >= 4))


def _score(wanted: list[str], slug: str) -> int:
    have = slug.split("-")
    return sum(any(_like(w, h) for h in have) for w in wanted)


def _movie_links(region: str) -> list[str]:
    cached = _movies.get(region)
    if cached and time.monotonic() - cached["at"] < 6 * 3600:
        return cached["links"]
    page = _read(f"{BMS}/explore/movies-{region}", linkRegex=r"/movies/.*/ET\d+")
    links = page.get("links", [])
    if links:
        _movies[region] = {"at": time.monotonic(), "links": links}
    return links


def _find_movies(movie: str, region: str) -> list[tuple[str, str]]:
    """[(slug, ET code)] for the movie, its plain version first, then its format versions (3D, IMAX...)."""
    wanted = [w for w in _words(movie) if w not in ("the", "movie", "film")]
    found = {}
    for link in _movie_links(region):
        m = re.search(r"/movies/(?:[^/]+/)?([^/]+)/(ET\d+)", link)
        if m:
            found[m[1]] = m[2]
    scored = [(s, slug, code) for slug, code in found.items() if (s := _score(wanted, slug)) == len(wanted)]
    if not scored:
        return []
    # The plain slug is the shortest of those that match every word ("avengers-doomsday" before "-3d").
    scored.sort(key=lambda t: len(t[1]))
    return [(slug, code) for _, slug, code in scored]


def _day(when: str, today: date) -> date:
    from jarvis.tools.deadlines import DATE_RE, _date
    m = DATE_RE.search(when or "")
    if not m:
        if m := re.search(r"\b([0-3]?\d)(?:st|nd|rd|th)\b", when or ""):  # "the 20th": this month, or the next
            day, year, month = int(m[1]), today.year, today.month
            for _ in range(3):
                if _valid(year, month, day) and date(year, month, day) >= today:
                    return date(year, month, day)
                year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return today
    return _date(m, today) or today


def _valid(y: int, m: int, d: int) -> bool:
    try:
        date(y, m, d)
        return True
    except ValueError:
        return False


def _load_cinemas() -> dict:
    try:
        return json.loads(CINEMAS_FILE.read_text())
    except FileNotFoundError:
        return {}


def _save_cinemas(cinemas: dict):
    CINEMAS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CINEMAS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(cinemas, indent=1))
    tmp.replace(CINEMAS_FILE)


def _cinema_url(region: str, slug: str, code: str, day: date) -> str:
    return f"{BMS}/cinemas/{region}/{slug}/buytickets/{code}/{day:%Y%m%d}"


def _movie_page(slug: str, code: str, region: str, day: date) -> dict:
    url = f"{BMS}/buytickets/{slug}-{region}/movie-{REGION_CODES[region]}-{code}-MT/{day:%Y%m%d}"
    return _read(url, linkRegex=r"/cinemas/[^/]+/[^/]+/buytickets/")


def _pick_cinema(cinema: str, cinemas: dict) -> tuple[str, list[str]]:
    """(the one cinema every word said matches, or ""; the several that all match, to ask which).
    A cinema matching only some words isn't taken: "Wave Cinemas Sector 18 Noida" is not "Wave Urbana Sector 67"."""
    wanted = [w for w in _words(cinema) if not _filler(w)] or _words(cinema)
    full = [slug for slug in cinemas if _score(wanted, slug) == len(wanted)]
    if len(full) == 1:
        return full[0], []
    return "", full


def _closest(cinema: str, cinemas: dict) -> str:
    wanted = [w for w in _words(cinema) if not _filler(w)] or _words(cinema)
    scored = sorted(((_score(wanted, slug), slug) for slug in cinemas), reverse=True)
    return scored[0][1] if scored and scored[0][0] else ""


def _misheard(cinema: str, slug: str) -> bool:
    """Every word said is in the cinema's name, or one letter off a word of it (Whisper's "PBR" for "PVR")."""
    import difflib
    have = slug.split("-")
    wanted = [w for w in _words(cinema) if not _filler(w)] or _words(cinema)
    return bool(wanted) and all(w in have or any(len(w) == len(h) and difflib.SequenceMatcher(None, w, h).ratio() >= 0.66
                                                 for h in have) for w in wanted)


def _spoken_format(fmt: str) -> str:
    """BookMyShow's screen labels, said plainly: "MS InfVsn ICE 3D" -> "ICE 3D", "MS - Infinity Vision" stays."""
    fmt = re.sub(r"^MS\s*-?\s*", "", fmt).strip()
    rest = re.sub(r"\bInf\.? ?Vsn\b", "", fmt).strip()
    return rest or "Infinity Vision"


def _spoken_time(t: str) -> str:
    m = TIME_LINE.match(t)
    h, mi, ap = int(m[1]), m[2], m[3]
    return f"{h} {ap}" if mi == "00" else f"{h}:{mi} {ap}"


def _cinema_shows(text: str, wanted: list[str]) -> list[tuple[str, list[str]]]:
    """[(format, [times])] for the movie on a cinema's page, in page order; times with extras ("GOLD") are
    their own format line."""
    lines = [l.strip() for l in text.split("\n") if l.strip()]
    groups: dict[str, list[str]] = {}
    in_movie, fmt, last = False, "", None
    for i, line in enumerate(lines):
        if RATING.search(line):
            in_movie = _score(wanted, "-".join(_words(RATING.sub("", line)))) == len(wanted)
            nxt = lines[i + 2] if i + 2 < len(lines) else ""
            fmt = nxt.lstrip(", ").strip() if nxt.startswith(",") else "2D"
            last = None
            continue
        if not in_movie:
            continue
        if TIME_LINE.match(line):
            last = (fmt, line)
            groups.setdefault(fmt, []).append(line)
        elif last and line.isupper() and line not in LANG_CODES and len(line) <= 20 and line not in fmt.upper():
            fmt_extra = f"{last[0]} {line.title() if line.isalpha() else line}"
            groups[last[0]].remove(last[1])
            groups.setdefault(fmt_extra, []).append(last[1])
            last = (fmt_extra, last[1])
    return [(f, t) for f, t in groups.items() if t]


AVAIL = {"0": "sold out", "1": "almost full", "2": "filling fast"}  # BookMyShow's "3" is plenty left


def _state_shows(state, wanted: list[str]) -> list[tuple[str, list[dict]]]:
    """From the data BookMyShow's cinema page carries: [(format, [{"time", "avail", "seats": [(type, rupees,
    avail)]}])] for the movie, in page order. Seat prices differ by show (mornings are cheaper)."""
    def events(o):
        if isinstance(o, dict):
            if isinstance(o.get("Event"), list) and o["Event"] and "ChildEvents" in o["Event"][0]:
                yield o["Event"]
            for v in o.values():
                yield from events(v)
        elif isinstance(o, list):
            for v in o:
                yield from events(v)
    groups: dict[str, list[dict]] = {}
    for event in next(events(state), []):
        if _score(wanted, "-".join(_words(event.get("EventTitle", "")))) != len(wanted):
            continue
        for child in event.get("ChildEvents", []):
            dimension = child.get("EventDimension") or "2D"
            for show in child.get("ShowTimes", []):
                attr = (show.get("Attributes") or "").strip()
                label = dimension
                if attr and attr.upper() not in dimension.upper():
                    label = f"{dimension} {attr.title() if attr.isalpha() else attr}"
                seats = [(c.get("PriceDesc", "").title(), round(float(c.get("CurPrice") or 0)), c.get("AvailStatus", ""))
                         for c in show.get("Categories", [])]
                groups.setdefault(label, []).append({"time": show.get("ShowTime", ""), "avail": show.get("AvailStatus", ""),
                                                     "seats": seats})
    return list(groups.items())


def _price_line(shows: list[dict]) -> str:
    """Each seat type's price across these shows, cheapest first: "Classic 440 rupees, Superior 510 to 560"."""
    prices: dict[str, list[int]] = {}
    for show in shows:
        for name, rupees, _ in show["seats"]:
            if rupees:
                prices.setdefault(name, []).append(rupees)
    parts = []
    for name, p in sorted(prices.items(), key=lambda kv: min(kv[1])):
        parts.append(f"{name} {min(p)}" if min(p) == max(p) else f"{name} {min(p)} to {max(p)}")
    return (", ".join(parts) + " rupees") if parts else ""


def _time_matches(show_time: str, asked: str) -> bool:
    m = re.search(r"(\d{1,2})(?:[:.](\d\d))?\s*([ap])?", asked.lower())
    s = TIME_LINE.match(show_time)
    if not m or not s:
        return False
    if int(m[1]) % 12 != int(s[1]) % 12 or (m[2] or "00") != s[2] and m[2] is not None:
        return False
    return not m[3] or m[3] == s[3][0].lower()


def _format_wanted(fmt: str, wanted: str) -> bool:
    wanted = wanted.lower().replace(" ", "")
    have = fmt.lower().replace(" ", "")
    if not wanted:
        return True
    if wanted == "2d":
        return "3d" not in have
    return wanted in have


@tool("movie_showtimes", "Movie show times from BookMyShow: which shows of a movie are on, at a cinema or across the "
                         "city, on a day, optionally in a format (3D, IMAX, 4DX). For 'what shows of X are there at "
                         "Ambience Mall on the 20th', 'X showtimes tomorrow', 'book my show for X'. It never books; "
                         "'open it' afterwards opens the page to book. movie: the film's name. cinema: cinema or mall "
                         "if said, else empty. day: as said ('20th December', 'tomorrow'), else empty. format: '3D', "
                         "'IMAX', '4DX', '2D' if said, else empty. prices: true when ticket or seat prices are "
                         "asked. show_time: one show's time ('7:15 PM') for its seat prices and what's left.",
      {"movie": {"type": "string"}, "cinema": {"type": "string"}, "day": {"type": "string"},
       "format": {"type": "string"}, "prices": {"type": "boolean"}, "show_time": {"type": "string"}},
      ["movie"], direct=True, preamble=lambda a: "Checking BookMyShow.")
def movie_showtimes(movie: str, cinema: str = "", day: str = "", format: str = "", prices: bool = False,
                    show_time: str = "") -> str:
    from jarvis.tools import research
    _last.update(movie=movie, cinema=cinema, day=day, format=format, at=time.monotonic(), tied=[])
    region = _region()
    when = _day(day, date.today())
    spoken_day = f"{when:%A} {when.day} {when:%B}" if when != date.today() else "today"
    cinemas = _load_cinemas()
    # A cinema read before has its code saved: its page is read while the movie list is (~5 s saved).
    known, known_tied = _pick_cinema(cinema, cinemas) if cinema else ("", [])
    early = None
    if known and not known_tied:
        early = _POOL.submit(tasks.carry(_read), _cinema_url(region, known, cinemas[known], when), stateVar="__INITIAL_STATE__")
    try:
        versions = _find_movies(movie, region)
    except RuntimeError as e:
        return f"I couldn't read BookMyShow just now ({e})."
    if not versions:
        return f"I can't find {movie} on BookMyShow's list of movies showing near you."
    if format and (fv := [v for v in versions if format.lower().replace(" ", "") in v[0].replace("-", "")]):
        versions = fv + [v for v in versions if v not in fv]
    slug = ""
    if cinema:
        slug, tied = known, known_tied
        if not slug:
            # Not known yet (or ambiguous among known ones): the movie's showtimes pages link every cinema showing it.
            pages = list(_POOL.map(tasks.carry(lambda v: _movie_page(v[0], v[1], region, when)), versions[:3]))
            for page in pages:
                for link in page.get("links", []):
                    if m := re.search(r"/cinemas/[^/]+/([^/]+)/buytickets/([A-Z0-9]+)", link):
                        cinemas[m[1]] = m[2]
            _save_cinemas(cinemas)
            slug, tied = _pick_cinema(cinema, cinemas)
        if tied:
            _last.update(tied=tied[:3], tied_at=time.monotonic())
            names = [t.replace("-", " ").title() for t in tied[:3]]
            return f"There's more than one: {', or '.join(names)}. Which one?"
        if not slug and (near := _closest(cinema, cinemas)) and _misheard(cinema, near):
            slug = near  # "PBR Ambience" is PVR Ambience: one letter off in every unmatched word
        if not slug:
            near = _closest(cinema, cinemas)
            hint = f" The closest I know is {near.replace('-', ' ').title()}; say that name if it's the one." if near else ""
            return f"I can't find a cinema called {cinema} showing {movie} on {spoken_day}.{hint}"
        url = _cinema_url(region, slug, cinemas[slug], when)
        page = early.result() if early and slug == known else _read(url, stateVar="__INITIAL_STATE__")
        if not re.search(rf"/{when:%Y%m%d}(?:[/?#]|$)", page.get("url", "")):
            return f"BookMyShow has no shows listed at that cinema for {spoken_day} yet."
        name = page["title"].split(" | ")[0].strip() or slug.replace("-", " ").title()
        research.remember(page.get("url") or url, f"{movie} at {name}", [], "page")
        title_words = [w for w in _words(movie) if w not in ("the", "movie", "film")]
        detailed = _state_shows(page.get("state"), title_words)
        if not detailed:  # the page's data changed shape: times from the visible text, without prices
            detailed = [(f, [{"time": t, "avail": "", "seats": []} for t in times])
                        for f, times in _cinema_shows(page["text"], title_words)]
        shows = [(f, s) for f, s in detailed if _format_wanted(f, format)]
        if not shows:
            what = f"{format} shows of {movie}" if format else movie
            return f"There are no {what} at {name} on {spoken_day}. Say open it to see what is on."
        if show_time:
            picked = [(f, s) for f, group in shows for s in group if _time_matches(s["time"], show_time)]
            if not picked:
                return f"There's no {show_time} show of {movie} at {name} on {spoken_day}."
            said = []
            for f, s in picked:
                seats = "; ".join(f"{n} {r} rupees" + (f", {AVAIL[a]}" if a in AVAIL else "") for n, r, a in s["seats"])
                state = f", {AVAIL[s['avail']]}" if s["avail"] == "0" else ""
                said.append(f"The {_spoken_time(s['time'])} {_spoken_format(f)} show{state}: {seats or 'no prices listed'}")
            return f"{movie.title()} at {name}, {spoken_day}. " + ". ".join(said) + ". Say open it to book."
        parts = []
        for f, group in shows:
            times = ", ".join(_spoken_time(s["time"]) + (" (sold out)" if s["avail"] == "0" else "") for s in group)
            line = f"{_spoken_format(f)}: {times}"
            if prices and (p := _price_line(group)):
                line += f". Seats: {p}"
            parts.append(line)
        return (f"{movie.title()} at {name}, {spoken_day}. " + ". ".join(parts) +
                (". Name a show time for what's left in it" if prices else "") + ". Say open it to book.")
    # No cinema: the first cinemas on the movie's page for that day.
    v_slug, v_code = versions[0]
    page = _movie_page(v_slug, v_code, region, when)
    research.remember(page.get("url") or "", f"{movie} showtimes", [], "page")
    # BookMyShow moves a day with no shows to the first day that has some, without saying so.
    served = re.search(r"/(\d{8})(?:[/?#]|$)", page.get("url", ""))
    note = ""
    if served and served[1] != f"{when:%Y%m%d}":
        first = datetime.strptime(served[1], "%Y%m%d").date()
        note = f"There are no shows {spoken_day if spoken_day == 'today' else 'on ' + spoken_day}. "
        spoken_day = f"{first:%A} {first.day} {first:%B}"
    lines = [l.strip() for l in page["text"].split("\n") if l.strip()]
    listing, current = [], None
    for i, line in enumerate(lines):
        if line.startswith("TOP CINEMAS"):
            break
        nxt = next((l for l in lines[i + 1:i + 3] if l), "")
        if not TIME_LINE.match(line) and TIME_LINE.match(nxt) and line.upper() != line:
            current = [line.replace("Cancellation available", "").strip(), []]
            listing.append(current)
        elif current and TIME_LINE.match(line):
            current[1].append(_spoken_time(line))
    listing = [c for c in listing if c[1]]
    if not listing:
        return f"BookMyShow has no shows of {movie} listed for {spoken_day} yet."
    said = "; ".join(f"{n}: {', '.join(t[:5])}" for n, t in listing[:4])
    more = f" and {len(listing) - 4} more cinemas" if len(listing) > 4 else ""
    return f"{note}{movie.title()}, {spoken_day}: {said}{more}. Name a cinema for all its times, or say open it."
