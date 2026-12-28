"""Ordering and places: open a restaurant or product on the site you name, and directions from home.

    "open Burma Burma on Zomato"        Zomato's page for it, in your browser
    "order AirPods on Amazon"           Amazon's search for it
    "how far is Cyber Hub from my home" says the distance and drive time, read from Google Maps
    "open it in Maps"                   Google Maps directions from your saved address, in your browser

Shops with a search page (Amazon, Flipkart, Blinkit...) open that search. Restaurant sites have no search
link that works from outside, so those open Google's "I'm Feeling Lucky" jump for the place on that site,
which lands on its page (Google sometimes shows a one-click "redirect" notice first).

Your home address is saved on this Mac, in data/home.json. "How far" sends it, with the place, to Google
Maps from Jarvis's hidden browser (the user asked for the answer spoken rather than Maps opened).
"""

import json
import re
import time
import urllib.parse

from jarvis import settings
from jarvis.config import ROOT, load_config
from jarvis.tools.registry import run_cmd, tool

HOME_FILE = ROOT / "data" / "home.json"
q = urllib.parse.quote_plus

# Sites with their own search page: {query} is filled in.
SEARCH = {
    "amazon": "https://www.amazon.in/s?k={query}",
    "flipkart": "https://www.flipkart.com/search?q={query}",
    "blinkit": "https://blinkit.com/s/?q={query}",
    "zepto": "https://www.zeptonow.com/search?query={query}",
    "swiggy instamart": "https://www.swiggy.com/instamart/search?custom_back=true&query={query}",
    "instamart": "https://www.swiggy.com/instamart/search?custom_back=true&query={query}",
    "bigbasket": "https://www.bigbasket.com/ps/?q={query}",
    "myntra": "https://www.myntra.com/{query}",
    "ajio": "https://www.ajio.com/search/?text={query}",
    "nykaa": "https://www.nykaa.com/search/result/?q={query}",
    "croma": "https://www.croma.com/searchB?q={query}",
    "meesho": "https://www.meesho.com/search?q={query}",
    "youtube": "https://www.youtube.com/results?search_query={query}",
    "google maps": "https://www.google.com/maps/search/?api=1&query={query}",
    "maps": "https://www.google.com/maps/search/?api=1&query={query}",
}
# Sites with a page per place but no usable search link: reached through Google's first result.
PLACE_SITES = {"zomato": "zomato.com", "swiggy": "swiggy.com", "eazydiner": "eazydiner.com",
               "magicpin": "magicpin.in", "dineout": "dineout.co.in", "district": "district.in",
               "tripadvisor": "tripadvisor.in", "booking": "booking.com", "makemytrip": "makemytrip.com"}
SITE_NAMES = {"amazon": "Amazon", "flipkart": "Flipkart", "blinkit": "Blinkit", "zepto": "Zepto", "instamart": "Instamart",
              "swiggy instamart": "Instamart", "bigbasket": "BigBasket", "myntra": "Myntra", "ajio": "Ajio",
              "nykaa": "Nykaa", "croma": "Croma", "meesho": "Meesho", "youtube": "YouTube", "google maps": "Google Maps",
              "maps": "Google Maps", "zomato": "Zomato", "swiggy": "Swiggy", "eazydiner": "EazyDiner",
              "magicpin": "magicpin", "dineout": "Dineout", "district": "District", "tripadvisor": "Tripadvisor",
              "booking": "Booking.com", "makemytrip": "MakeMyTrip"}


def _site_key(site: str) -> str:
    s = re.sub(r"[^a-z ]", "", site.lower()).strip()
    s = re.sub(r"\b(app|website|site|dot com|com|in)\b", "", s).strip()
    if s in SEARCH or s in PLACE_SITES:
        return s
    for key in [*SEARCH, *PLACE_SITES]:
        if key.replace(" ", "") == s.replace(" ", "") or key in s:
            return key
    raise LookupError(f"I don't know {site}. I can open Zomato, Swiggy, Amazon, Flipkart, Blinkit, Zepto, "
                      f"Instamart, BigBasket, Myntra, YouTube or Google Maps.")


def _city() -> str:
    """The city to add to a restaurant's name, so "Burma Burma" finds the one near you."""
    home = home_address()
    if home:
        return home.split(",")[-2].strip() if home.count(",") >= 2 else home.split(",")[-1].strip()
    return (load_config().get("weather") or {}).get("location", "")


def link_for(name: str, site: str) -> tuple[str, str]:
    """(url, site's name) for a place or product on a site."""
    key = _site_key(site)
    if key in SEARCH:
        return SEARCH[key].format(query=q(name.strip()) if key != "myntra" else urllib.parse.quote(name.strip().replace(" ", "-"))), SITE_NAMES[key]
    city = _city()
    words = f"{name.strip()} {city}".strip() if city.lower() not in name.lower() else name.strip()
    return (f"https://www.google.com/search?q={q(words + ' site:' + PLACE_SITES[key])}&btnI=1",
            SITE_NAMES[key])


def _last_result_name(number: int) -> str:
    """ "Open the second one on Zomato": the name from the last research list."""
    from jarvis.tools import research
    items = research._last.get("items") or []
    if not items or not research.recent():
        raise LookupError("Say the name of the place or product, and where to open it.")
    n = max(1, int(number or 1))
    if n > len(items):
        raise LookupError(f"The last list only had {len(items)}.")
    return items[n - 1].short_title(8)


def _open_question(a: dict) -> str:
    name = a.get("name", "").strip() or _last_result_name(a.get("number", 1))
    return f"Open {name} on {SITE_NAMES[_site_key(a['site'])]}?"


@tool("open_on_site", "Open a restaurant, shop or product on the site or app the user names: Zomato, Swiggy, "
                      "Amazon, Flipkart, Blinkit, Zepto, Instamart, BigBasket, Myntra, Google Maps. e.g. 'open Burma "
                      "Burma on Zomato', 'order AirPods on Amazon'. name: the place or product; empty with number for "
                      "an item from the last list ('the second one').",
      {"name": {"type": "string"}, "site": {"type": "string"}, "number": {"type": "integer"}}, ["site"],
      action=True, confirm=_open_question, direct=True)
def open_on_site(site: str, name: str = "", number: int = 0) -> str:
    name = name.strip() or _last_result_name(number)
    url, shown = link_for(name, site)
    run_cmd(["open", url])
    return f"Opened {name} on {shown}."


# ---- home --------------------------------------------------------------------------------------------

def home_address() -> str:
    try:
        return json.loads(HOME_FILE.read_text()).get("address", "")
    except FileNotFoundError:
        return ""


@tool("set_home_address", "Save the user's home address (kept only on this Mac), for directions and distances "
                          "from home. address: as the user said it.",
      {"address": {"type": "string"}}, ["address"], direct=True)
def set_home_address(address: str) -> str:
    address = " ".join(address.split()).strip(" .")
    if len(address) < 5:
        raise ValueError("That address is too short. Say the full address, with the area and city.")
    HOME_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = HOME_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"address": address}, ensure_ascii=False))
    tmp.replace(HOME_FILE)
    return f"Saved your home address as: {address}. If I heard any of it wrong, just say it again."


# The place last asked about: "open it in Maps" right after "how far is Cyber Hub".
_last_place = {"place": "", "at": 0.0}
LAST_PLACE_SECONDS = 600
# Maps' route: "1 hr 22 min" / "33.3 km" / "via NH 48", the fastest first.
ROUTE_RE = re.compile(r"\n((?:\d+ days? ?)?(?:\d+ hr ?)?(?:\d+ min)?)\n([\d.,]+) (km|m)\nvia ([^\n]+)")
MAPS_WAIT = r"\d+ (?:min|hr)\n[\d.,]+ k?m\n|can't find|could not calculate"


def last_place() -> str:
    return _last_place["place"] if time.monotonic() - _last_place["at"] < LAST_PLACE_SECONDS else ""


def _destination(place: str) -> str:
    city = _city()
    return place.strip() if not city or city.lower() in place.lower() else f"{place.strip()}, {city}"


def _maps_url(home: str, place: str, add_city: bool = True) -> str:
    destination = _destination(place) if add_city else place.strip()
    return (f"https://www.google.com/maps/dir/?api=1&origin={q(home)}&destination={q(destination)}"
            f"&travelmode=driving&hl=en")


def _spoken_time(text: str) -> str:
    """ "1 hr 5 min" -> "1 hour 5 minutes"."""
    words = {"min": "minute", "hr": "hour", "day": "day", "days": "day"}
    return re.sub(r"\b(\d+) (min|hr|days?)\b",
                  lambda m: f"{m[1]} {words[m[2]]}{'s' if m[1] != '1' else ''}", text)


def route(page_text: str) -> dict | None:
    """{"time", "distance", "via"} of Maps' first (fastest) route, or None if the page shows none."""
    text = re.sub(r"[-]", "", page_text)  # Maps' icon-font characters
    m = ROUTE_RE.search(text)
    if not m or not m[1].strip():
        return None
    distance = f"{m[2]} {'kilometres' if m[3] == 'km' else 'metres'}"
    via = re.sub(r"\bRd\b", "Road", re.sub(r"\bSt\b", "Street", m[4].strip()))
    return {"time": _spoken_time(m[1].strip()), "distance": distance, "via": via}


@tool("distance_from_home", "How far a place is from the user's home and how long the drive takes: looks it up on "
                            "Google Maps and says it, without opening anything. For 'how far is Cyber Hub from my "
                            "home', 'how long to get to the airport'. place: the place as the user said it.",
      {"place": {"type": "string"}}, ["place"], direct=True,
      preamble=lambda a: f"Checking the route to {a['place']}.")
def distance_from_home(place: str) -> str:
    from jarvis.tools import research
    home = home_address()
    if not home:
        return "I don't know your home address yet. Say, for example, my home address is, and then the address."
    place = place.strip()
    _last_place.update(place=place, at=time.monotonic())
    if settings.get("distance") == "maps":  # the user chose Maps for "how far" (jarvis/settings.py)
        run_cmd(["open", _maps_url(home, place).removesuffix("&hl=en")])
        return f"I've opened directions from home to {place} in Google Maps."
    # The place as said first: Maps looks near the start, so "Jaipur" stays Jaipur. A name with several
    # branches ("Burma Burma") gives no single route; then again with the home city added.
    tries = [place] + ([_destination(place)] if _destination(place) != place else [])
    for destination in tries:
        try:
            page = research.read_page(_maps_url(home, destination, add_city=False), waitRegex=MAPS_WAIT)
        except research.Blocked:
            return "Google won't answer me just now. Say open it in Maps to see the route yourself."
        text = page.get("text", "")
        if route(text):
            break
    if m := re.search(r"can't find ([^\n]+)", text):
        missing = m[1].strip().lower()
        if missing and (missing in home.lower() or home.lower().startswith(missing.split(",")[0])):
            return ("Google Maps can't find your home address. Say my home address is, and add a landmark "
                    "or the PIN code.")
        return f"Google Maps can't find {place}. Try saying it with the area or city."
    found = route(text)
    if not found:
        return f"I couldn't get a driving route to {place}. Say open it in Maps to see it yourself."
    # The title names the place Maps settled on ("... to AMBIENCE MALL, GURUGRAM - Google Maps").
    m = re.search(r" to (.+?) - Google Maps$", page.get("title", ""))
    where = m[1].split(",")[0].strip().title() if m and m[1].isupper() else (m[1].split(",")[0].strip() if m else place)
    return (f"{where} is {found['distance']} from home, about {found['time']} by car right now, via "
            f"{found['via']}. Say open it in Maps for the route.")


@tool("directions_from_home", "Open Google Maps directions from the user's home in the browser. Only when the user "
                              "asks to open or show Maps or directions ('open it in Maps', 'show me directions to "
                              "Cyber Hub'); for 'how far is' use distance_from_home. place: the place as said.",
      {"place": {"type": "string"}}, ["place"], action=True, confirm=lambda a: f"Open directions to {a['place']}?",
      direct=True)
def directions_from_home(place: str) -> str:
    home = home_address()
    if not home:
        return "I don't know your home address yet. Say, for example, my home address is, and then the address."
    _last_place.update(place=place.strip(), at=time.monotonic())
    run_cmd(["open", _maps_url(home, place).removesuffix("&hl=en")])
    return f"I've opened directions from home to {place.strip()} in Google Maps."
