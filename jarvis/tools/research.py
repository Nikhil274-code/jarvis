"""Looks things up on the web in Jarvis's own hidden browser (jarvis/tools/page_reader.py) and compares the
results in code: products and prices (Google Shopping), hotels (Google Hotels), any Google search, or a
page you name. Nothing appears on your screen. Prices, ratings and review counts are read off the page and
spoken by Jarvis itself, never restated by the model (it misreports numbers). It never buys or books:
"open number 2" opens that result in your browser, and you take it from there.
"""

import json
import math
import random
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from jarvis import things
from jarvis import tasks
from jarvis.config import ROOT
from jarvis.tools.registry import ToolResult, run_cmd, tool

READ_SECONDS = 170       # the reader gives up at 150
SPOKEN = 3               # results read out; the rest are kept for follow-ups
LISTED = 25              # results handed to the model as text
PAGE_CHARS = 6000        # of a plain page's text, for the model to answer from
RAW_FILE = ROOT / "tmp" / "research-page.json"


def read_page(url: str, **opts) -> dict:
    """{"title", "url", "text", "labels", "cards"} for the page, read in the hidden browser."""
    tasks.check_cancelled()  # a cancelled background lookup starts no more page reads
    proc = subprocess.Popen([sys.executable, "-m", "jarvis.tools.page_reader", url, json.dumps(opts)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)
    tasks.track(proc)
    try:
        stdout, stderr = proc.communicate(timeout=READ_SECONDS)
    except subprocess.TimeoutExpired as e:
        proc.kill()
        proc.communicate()
        raise RuntimeError("the page didn't load in time") from e
    finally:
        tasks.untrack(proc)
    tasks.check_cancelled()  # killed by "cancel that": its failed exit isn't an error to report
    if proc.returncode != 0:
        raise RuntimeError(f"couldn't read the page: {stderr.strip()[-300:] or proc.returncode}")
    page = json.loads(stdout)
    if page.get("blocked"):
        raise Blocked(page["url"])
    RAW_FILE.parent.mkdir(parents=True, exist_ok=True)
    RAW_FILE.write_text(json.dumps(page, indent=1, ensure_ascii=False))  # to see what changed if a site breaks this
    return page


# What "open it" opens: the last page searched (flights included), and its numbered results.
# "all" is every result read; "items" is the last list read out, in its order, for "open number 2".
# "expanded": the list was read with "more results" pressed (see research_web).
_last = {"url": "", "what": "", "all": [], "items": [], "kind": "", "at": 0.0, "expanded": False}


def remember(url: str, what: str, items: list | None = None, kind: str = "", expanded: bool = False):
    _last.update(url=url, what=what, all=items or [], items=items or [], kind=kind, filters={}, at=time.monotonic(),
                 expanded=expanded)


# ---- results ----------------------------------------------------------------------------------

PRICE = r"(?:₹|Rs\.?\s?|INR\s?|US\$|\$|€|£)\s?\d[\d,]*(?:\.\d+)?"
PRICE_LINE_RE = re.compile(rf"(?:from\s+|now\s+)?({PRICE})(?:\s*(?:/\s*night|per night|a night|total|each))?", re.I)
RATING_REVIEWS_RE = re.compile(r"(?<![\d.])([1-5](?:\.\d)?)\s*(?:/\s*5|out of 5(?: stars)?|★)?\s*\(\s*([\d.,]+\s*[KkM]?)\s*\)")
RATING_RE = re.compile(r"(?<![\d.])([1-5](?:\.\d)?)\s*(?:/\s*5|out of 5|★|stars?\b)")
# Lines on a result that aren't its name.
NOT_TITLE_RE = re.compile(r"^(also nearby|nearby(?:, [\d.]+ k?m)?|on sale|sale|sponsored|ad|ads|deal|great deal|"
                          r"best ?seller|popular|top rated|new|used|refurbished|price drop|low price|\d+% off|"
                          r"free delivery.*|free shipping.*|in stock|\d+ stores?|compare prices.*|visit site|"
                          r"view (?:prices|deal|more).*|.*\bkm\b.*)$", re.I)
CURRENCY_WORDS = {"₹": "rupees", "rs": "rupees", "inr": "rupees", "$": "dollars", "us$": "dollars", "€": "euros",
                  "£": "pounds"}


@dataclass
class Item:
    title: str
    price: float
    currency: str      # "rupees", "dollars", ...
    rating: float | None
    reviews: int | None
    source: str        # the shop or the booking site
    details: str
    href: str
    stars: int | None = None  # a hotel's class

    def price_said(self) -> str:
        amount = f"{self.price:,.0f}" if self.price == int(self.price) else f"{self.price:,.2f}"
        return f"{amount} {self.currency}"

    def short_title(self, words: int = 9) -> str:
        parts = self.title.split()
        return " ".join(parts[:words]) + ("..." if len(parts) > words else "")

    def spoken(self, per_night: bool = False) -> str:
        bits = [self.short_title(), self.price_said() + (" a night" if per_night else "")]
        if self.source:
            bits[-1] += f" at {self.source}"
        if self.rating:
            bits.append(f"rated {self.rating:g}" + (f" from {self.reviews:,} review{'s' * (self.reviews != 1)}"
                                                      if self.reviews else ""))
        return ", ".join(bits)

    def listed(self) -> str:
        rating = f"; rated {self.rating:g}" + (f" ({self.reviews:,} reviews)" if self.reviews else "") if self.rating else ""
        return f"{self.title}: {self.price_said()}{f' at {self.source}' if self.source else ''}{rating}" + (
            f"; {self.details}" if self.details else "")


def _count(text: str) -> int:
    t = text.replace(",", "").strip().upper()
    scale = 1000 if t.endswith("K") else 1_000_000 if t.endswith("M") else 1
    return int(float(t.rstrip("KM").strip()) * scale)


def _currency(price: str) -> str:
    symbol = re.match(r"(₹|Rs|INR|US\$|\$|€|£)", price, re.I)
    return CURRENCY_WORDS.get(symbol[1].lower() if symbol else "", "")


def parse_card(text: str, href: str = "") -> Item | None:
    """A result block's text ("Radisson Hotel Goa\\n₹15,045\\nRadissonhotels.com\\n4.3/5\\n(2.4K)") as an Item.
    Blocks that are filters ("Under ₹6,000") or ranges ("₹6,000 - ₹15,000") have no price line of their own."""
    lines = [" ".join(l.replace("\xa0", " ").split()).strip(" ·•") for l in text.splitlines()]
    lines = [l for l in lines if l]
    price_at = next((i for i, l in enumerate(lines) if PRICE_LINE_RE.fullmatch(l)), None)
    if price_at is None:
        return None
    price_text = PRICE_LINE_RE.fullmatch(lines[price_at])[1]
    title = next((l for l in lines[:price_at] if len(re.findall(r"[A-Za-z]", l)) >= 3
                  and not NOT_TITLE_RE.match(l) and not re.search(PRICE, l)), None)
    if title is None:
        return None
    title = title.rstrip("…. -,(").strip()  # Bing cuts long names off with "…"
    joined = "\n".join(lines)
    rating = reviews = None
    if m := RATING_REVIEWS_RE.search(joined):
        rating, reviews = float(m[1]), _count(m[2])
    elif m := RATING_RE.search(joined):
        rating = float(m[1])
    rest = [l for l in lines[price_at + 1:] if not PRICE_LINE_RE.fullmatch(l)]
    condition = [l for l in rest if re.fullmatch(r"pre-?owned|used|refurbished|renewed|open box", l, re.I)]
    rest = [l for l in rest if l not in condition and l != "& more"]
    source = ""
    if rest and re.search(r"[A-Za-z]{2}", rest[0]) and not RATING_RE.search(rest[0]) \
            and not RATING_REVIEWS_RE.search(rest[0]) and not re.match(r"(free|delivery|get it|\d)", rest[0], re.I) \
            and not rest[0][0].islower():  # "for a four-star hotel", "45% less than usual" aren't shops
        source = rest.pop(0)
    details = condition + [l for l in rest if not RATING_RE.search(l) and not RATING_REVIEWS_RE.search(l)
                           and not re.fullmatch(r"\(?[\d.,]+\s*[KkM]?\)?", l) and 2 < len(l) <= 80]
    details = details[:3]
    amount = float(re.sub(r"[^\d.]", "", price_text.split(None, 1)[-1] if " " in price_text else
                          re.sub(r"^(₹|Rs\.?|INR|US\$|\$|€|£)", "", price_text, flags=re.I)))
    return Item(title=title, price=amount, currency=_currency(price_text), rating=rating, reviews=reviews,
                source=source, details=" · ".join(details), href=href,
                stars=int(m[1]) if (m := STARS_RE.search(joined)) else None)


def items_from(cards: list[dict], kind: str = "") -> list[Item]:
    """Each result once: the same one shows up in two lists, and a hotel also as an ad at a higher price
    (kept at its lowest). The same product at different shops stays: that's the comparison."""
    items: dict[tuple, Item] = {}
    for card in cards:
        item = parse_card(card["text"], card.get("href", ""))
        if not item:
            continue
        key = (item.title.lower(),) if kind == "hotels" else (item.title.lower(), item.price, item.source.lower())
        if key not in items or item.price < items[key].price:
            items[key] = item
    return list(items.values())


# ---- ranking ----------------------------------------------------------------------------------

def _best(item: Item) -> tuple:
    """Rated well by enough people, and not overpriced: rating counts most, then value for money."""
    if item.rating is None:
        return (1, item.price)
    trust = min(1.0, math.log10((item.reviews or 1) + 1) / 3)  # 1,000+ reviews count fully
    return (0, -(item.rating * trust), item.price)


SORTS = {
    "cheapest": lambda i: i.price,
    "priciest": lambda i: -i.price,
    # A 5.0 from two people isn't "best rated": items with few reviews go after the rest.
    "best rated": lambda i: (i.rating is None, (i.reviews or 0) < FEW_REVIEWS, -(i.rating or 0), -(i.reviews or 0), i.price),
    "most reviewed": lambda i: (-(i.reviews or 0), i.price),
    "best": _best,
}
FEW_REVIEWS = 20
SORT_NAMES = {"cheapest": "Cheapest", "priciest": "Most expensive", "best rated": "Best rated",
              "most reviewed": "Most reviewed", "best": "Best overall", "relevance": "Top results"}
FILTER_KEYS = ("sort", "max_price", "min_price", "min_rating", "min_stars", "include", "exclude")
STARS_RE = re.compile(r"\b([1-5])-star\b", re.I)


def _sort_name(sort: str) -> str:
    s = (sort or "").lower().replace("_", " ").replace("-", " ").strip()
    aliases = {"lowest price": "cheapest", "price": "cheapest", "cheap": "cheapest", "expensive": "priciest",
               "most expensive": "priciest", "highest rated": "best rated", "top rated": "best rated",
               "rating": "best rated", "rated": "best rated", "popular": "most reviewed", "reviews": "most reviewed",
               "overall": "best", "best value": "best", "value": "best", "": "relevance"}
    s = aliases.get(s, s)
    return s if s in SORTS or s == "relevance" else "relevance"


def rank(items: list[Item], sort: str = "", max_price: float | None = None, min_price: float | None = None,
         min_rating: float | None = None, min_stars: int | None = None, include: str = "",
         exclude: str = "") -> list[Item]:
    def has(item: Item, words: str) -> bool:
        hay = f"{item.title} {item.source} {item.details}".lower()
        return all(w in hay for w in words.lower().split())

    kept = [i for i in items
            if (not max_price or i.price <= float(max_price))
            and (not min_price or i.price >= float(min_price))
            and (not min_rating or (i.rating or 0) >= float(min_rating))
            and (not min_stars or (i.stars or 0) >= int(min_stars))
            and (not include or has(i, include))
            and (not exclude or not has(i, exclude))]
    name = _sort_name(sort)
    return kept if name == "relevance" else sorted(kept, key=SORTS[name])


def _filters_said(f: dict, currency: str) -> str:
    parts = []
    if f.get("max_price"):
        parts.append(f"under {float(f['max_price']):,.0f} {currency}")
    if f.get("min_price"):
        parts.append(f"over {float(f['min_price']):,.0f} {currency}")
    if f.get("min_rating"):
        parts.append(f"rated {float(f['min_rating']):g} or more")
    if f.get("min_stars"):
        parts.append(f"{int(f['min_stars'])}-star or better")
    if f.get("include"):
        parts.append(f"matching {f['include']}")
    if f.get("exclude"):
        parts.append(f"without {f['exclude']}")
    return " and ".join(parts)


OUTLIER_SHARE = 0.3  # a shopping result under 30% of the typical price is likely a fake or an accessory


def _too_few(items: list[Item], f: dict, count: int, kind: str) -> bool:
    """Whether the filters leave fewer results than will be read out, so the full list is worth reading."""
    ranked = rank(items, **{k: v for k, v in f.items() if k in FILTER_KEYS})
    if kind == "shopping" and not f.get("keep_all"):
        ranked, _ = split_outliers(ranked)
    return len(ranked) < max(int(count or SPOKEN), SPOKEN)


def split_outliers(items: list[Item]) -> tuple[list[Item], list[Item]]:
    """(kept, set aside): shopping results far below the typical price are usually copies or accessories."""
    if len(items) < 6:
        return items, []
    typical = sorted(i.price for i in items)[len(items) // 2]
    return ([i for i in items if i.price >= OUTLIER_SHARE * typical],
            [i for i in items if i.price < OUTLIER_SHARE * typical])


def _say(items: list[Item], f: dict, count: int, what: str, kind: str) -> ToolResult:
    per_night = kind == "hotels"
    currency = items[0].currency if items else "rupees"
    ranked = rank(items, **{k: v for k, v in f.items() if k in FILTER_KEYS})
    filters = _filters_said(f, currency)
    set_aside = []
    sort = _sort_name(f.get("sort", ""))
    note = ""
    if sort in ("best rated", "most reviewed", "best") and ranked and not any(i.rating for i in ranked):
        # Ranking unrated results "by rating" would put whatever came first on top.
        note, sort = " None of them show ratings on this site, so here they are cheapest first.", "cheapest"
        ranked = rank(items, **{**{k: v for k, v in f.items() if k in FILTER_KEYS}, "sort": "cheapest"})
    if kind == "shopping" and not f.get("keep_all"):
        ranked, set_aside = split_outliers(ranked)
    noun = "results"
    if not ranked:
        text = f"Of the {len(items)} {noun} for {what}, none are {filters or 'a match'}."
        _last["filters"] = {k: v for k, v in f.items() if k in FILTER_KEYS + ("keep_all",)}
        return ToolResult(text, spoken=text)
    shown = ranked[:max(1, int(count or SPOKEN))]
    label = SORT_NAMES[sort]
    head = f"I looked through {len(items)} {noun} for {what}" + (f"; {len(ranked) + len(set_aside)} are {filters}" if filters else "") + "."
    if set_aside:
        head += (f" I've left out {len(set_aside)} listed far below the usual price, from "
                 f"{set_aside[0].price_said()}: likely copies or accessories. Say 'include those' to hear them.")
    spoken = f"{head}{note} {label}: {shown[0].spoken(per_night)}." + "".join(
        f" Then {i.spoken(per_night)}." for i in shown[1:])
    listing = "\n".join(f"{n}. {i.listed()}" for n, i in enumerate(ranked[:LISTED], 1))
    text = (f"{spoken}\nRanked {label.lower()}{' (per night)' if per_night else ''}, numbered for open_result "
            f"(the top {min(LISTED, len(ranked))} of {len(ranked)}):\n{listing}")
    things.remember(f"{what} results", [things.Thing(i.short_title(), ", ".join(filter(None, (i.price_said(), i.source))), _link(i)) for i in ranked], "research")
    _last["items"], _last["filters"] = ranked, {k: v for k, v in f.items() if k in FILTER_KEYS + ("keep_all",)}
    return ToolResult(text, spoken=spoken)


# ---- what the user asked for -------------------------------------------------------------------

def criteria(text: str, hotels: bool = False) -> dict:
    """How a spoken request wants results ranked: "cheapest", "best rated", "under 20k", "4 stars and up".
    For hotels, "4 star" is the hotel's class; "rated 4.5" is what guests gave it."""
    t = text.lower()
    hotels = hotels or bool(re.search(r"\b(hotels?|resorts?|stays?)\b", t))
    found = {}
    if re.search(r"\b(best rated|highest rated|top rated|best reviewed|highest rating|best rating|rating wise)\b", t):
        found["sort"] = "best rated"
    elif re.search(r"\b(most reviewed|most popular|popular)\b", t):
        found["sort"] = "most reviewed"
    elif re.search(r"\b(most expensive|priciest|costliest|premium|high end)\b", t):
        found["sort"] = "priciest"
    elif re.search(r"\b(cheapest|cheaper|lowest price|least expensive|price ?wise|budget|affordable|cheap)\b", t):
        found["sort"] = "cheapest"
    elif re.search(r"\b(best|good|value for money|worth it|overall)\b", t):
        found["sort"] = "best"
    amount = r"(?:rs\.? ?|₹ ?|inr ?|\$ ?)?([\d,.]+)\s*(k|thousand|lakh|lakhs)?(?: rupees| dollars| bucks)?"

    def money(m) -> float:
        value = float(m[1].replace(",", ""))
        return value * {"k": 1000, "thousand": 1000, "lakh": 100000, "lakhs": 100000}.get(m[2] or "", 1)

    if m := re.search(rf"\b(?:under|below|less than|within|max(?:imum)?|up to|upto|not more than) {amount}", t):
        found["max_price"] = money(m)
    if m := re.search(rf"\b(?:over|above|more than|at least|minimum) {amount}(?! stars?| rating)", t):
        if not re.match(r"[1-5](?:\.\d)?$", m[1]) or m[2]:
            found["min_price"] = money(m)
    # "4 star hotels" is a hotel's class; "rated 4.5", "4.5 and up", "4+ rating" is what people gave it.
    for m in re.finditer(r"\b(?P<rated>rated (?:at least |over |above )?)?(?P<n>[1-5](?:\.\d)?)"
                         r"(?P<how> ?(?:-? ?stars?(?! rating)|\+|(?:stars? )?rating|and (?:up|above)|or (?:more|higher|above)))", t):
        value = float(m["n"])
        if hotels and not m["rated"] and "star" in m["how"] and value == int(value):
            found["min_stars"] = int(value)
        else:
            found["min_rating"] = value
    if m := re.search(r"\brated (?:at least |over |above )?([1-5](?:\.\d)?)\b", t):
        found["min_rating"] = float(m[1])
    if "sort" not in found and re.search(r"\b(compare prices|prices? (?:of|for))\b", t):
        found["sort"] = "cheapest"
    if m := re.search(r"\b(?:from|on|at|sold by|only on|only from) (amazon|flipkart|croma|reliance digital|apple|myntra|"
                      r"ajio|tata cliq|vijay sales|nykaa|meesho|booking\.?com|agoda|makemytrip|goibibo|expedia|"
                      r"hotels\.?com|airbnb|zepto|blinkit|swiggy instamart|bigbasket|jiomart)\b", t):
        found["include"] = m[1]
    if re.search(r"\b(include (?:those|them|the cheap ones)|show (?:me )?(?:those|the cheap ones)|even the cheap ones|keep all)\b", t):
        found["keep_all"] = True
    if m := re.search(r"\b(?:read|tell|give|show|list) (?:me )?(?:the )?(?:top )?(\d+|five|ten|all)\b", t):
        found["count"] = {"five": 5, "ten": 10, "all": LISTED}.get(m[1]) or int(m[1])
    return found


class Blocked(RuntimeError):
    """Google answered with its robot check: too many searches from this Mac for now."""


def search_url(query: str, kind: str, site: str = "google") -> str:
    q = urllib.parse.quote_plus(query.strip())
    if site == "bing":
        return f"https://www.bing.com/shop?q={q}" if kind == "shopping" else f"https://www.bing.com/search?q={q}"
    if kind == "hotels":
        return f"https://www.google.com/travel/search?q={q}&hl=en"
    if kind == "shopping":
        return f"https://www.google.com/search?q={q}&udm=28&hl=en"
    return f"https://www.google.com/search?q={q}&hl=en"


def _kind(kind: str, query: str) -> str:
    k = (kind or "").lower().strip()
    if k in ("shopping", "hotels", "web", "page"):
        return k
    if re.search(r"\b(hotels?|stays?|resorts?|hostels?|homestays?|villas?|airbnbs?|accommodation|place to stay)\b",
                 query, re.I):
        return "hotels"
    return "shopping" if k in ("product", "products", "buy", "price", "prices") else "web"


def _page_text(text: str) -> str:
    """The useful part of a page: Google's menus and filters come first, so start at the results."""
    for marker in ("Search Results\n", "Search results", "Main content"):
        if (at := text.find(marker)) != -1:
            text = text[at:]
            break
    return re.sub(r"\n{3,}", "\n\n", text)[:PAGE_CHARS]


RESEARCH_PARAMS = {
    "sort": {"type": "string", "description": "cheapest, best rated, most reviewed, priciest, best (rating and "
                                              "price together); leave out to keep the site's own order"},
    "max_price": {"type": "number"},
    "min_price": {"type": "number"},
    "min_rating": {"type": "number", "description": "guest rating out of 5, e.g. 4.5 for 'rated 4.5 and up'"},
    "min_stars": {"type": "integer", "description": "hotels only: the hotel's class, e.g. 4 for '4-star hotels'"},
    "include": {"type": "string", "description": "words a result must have: a brand, a shop, a feature"},
    "exclude": {"type": "string"},
    "count": {"type": "integer", "description": "how many to read out, default 3"},
    "keep_all": {"type": "boolean", "description": "true when the user wants the very cheap listings too"},
}


def _preamble(a: dict) -> str:
    kind = _kind(a.get("kind", ""), a.get("query", ""))
    where = {"shopping": "Google Shopping", "hotels": "Google Hotels"}.get(kind, "the web")
    if a.get("url"):
        return "Reading that page."
    return random.choice([f"Checking {where}.", f"Looking through {where} for {a.get('query', 'that')}.",
                          "One moment.", "Let me look."])


def fetch(url: str, kind: str, query: str = "", more: bool = False) -> tuple[dict, str]:
    """(page, the URL it came from). Shopping and web searches move to Bing when Google sends its robot
    check; Bing is only a second choice because Google lists more. Raises Blocked otherwise.
    more: press "more results" until the list is complete (~6 s more on Google Shopping, ~56 -> ~120 results)."""
    opts = {"cards": kind in ("shopping", "hotels"), "results": kind == "web",
            "moreRegex": r"^(more results|show more|view more|more hotels|more products|load more)$" if more else ""}
    try:
        return read_page(url, **opts), url
    except Blocked:
        if kind not in ("shopping", "web") or "google." not in url or not query:
            raise
    print("[research] Google sent its robot check; using Bing")
    url = search_url(query, kind, "bing")
    return read_page(url, **opts), url


# ---- quick web answers -------------------------------------------------------------------------
# A question (kind=web) is answered from Bing's plain results feed and the top pages read directly: ~2 s
# against ~9 s for Google in the hidden browser, whose results page gives little text to answer from.
# Google is still used when Bing's results don't share the question's words.

QUICK_RESULTS = 8
QUICK_PAGES = 3
QUICK_SKIP = set("""the a an of to in on for and or is are was were what whats how why when where which who whom best
top my me i you your do does did can could should would with about from at by vs versus tell give find search look up
google bing online web internet please jarvis steps step way ways""".split())


def _bing_results(query: str) -> list[tuple[str, str, str]]:
    from jarvis.tools.web import BROWSER_UA, _strip_tags
    url = "https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "format": "rss", "setlang": "en",
                                                                   "cc": "IN"})
    req = urllib.request.Request(url, headers={"User-Agent": BROWSER_UA, "Accept-Language": "en"})
    with urllib.request.urlopen(req, timeout=5) as r:
        root = ET.fromstring(r.read())
    return [(" ".join(_strip_tags(i.findtext("title") or "").split()), i.findtext("link") or "",
             " ".join(_strip_tags(i.findtext("description") or "").split()))
            for i in root.findall(".//item")][:QUICK_RESULTS]


def _page_words(query: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", query.lower()) if w not in QUICK_SKIP and len(w) > 1}


def _read_article(link: str, query: str) -> str:
    from jarvis.tools.web import _article_text
    try:
        return _article_text(link, query)
    except (OSError, ValueError) as e:
        print(f"[research] couldn't read {urllib.parse.urlparse(link).netloc}: {e}")
        return ""


def quick_web(query: str) -> str | None:
    """Text for the model to answer from, or None when Bing has nothing that matches (then Google is used)."""
    try:
        results = _bing_results(query)
    except (OSError, ET.ParseError) as e:
        print(f"[research] Bing's results feed failed ({e}); using Google")
        return None
    words = _page_words(query)
    # Every word of a short question ("renew passport india" matched a company called ReNew in India).
    need = len(words) if len(words) <= 3 else math.ceil(len(words) * 0.7)
    relevant = [r for r in results if sum(w in f"{r[0]} {r[2]}".lower() for w in words) >= need]
    if len(relevant) < 2:
        print(f"[research] Bing's results don't match {query!r} ({len(relevant)} of {len(results)}); using Google")
        return None
    with ThreadPoolExecutor(QUICK_PAGES) as pool:
        articles = list(pool.map(tasks.carry(lambda r: _read_article(r[1], query)), relevant[:QUICK_PAGES]))
    site = lambda link: urllib.parse.urlparse(link).netloc.removeprefix("www.")  # noqa: E731
    things.remember(f"web results for {query}", [things.Thing(t, site(l), l) for t, l, _ in relevant], "web")
    lines = [f"- {t} ({site(l)}): {d}" for t, l, d in relevant]
    text = (f"Web results for {query!r}, read just now. Answer from them, quoting numbers exactly as written:\n"
            + "\n".join(lines))
    for (title, link, _), article in zip(relevant, articles):
        if article:
            text += f"\nFrom \"{title}\" ({site(link)}): {article}"
    return text[:PAGE_CHARS + 3000]


@tool("research_web", "Look something up on the web in the background and compare the results: products and prices "
                      "(kind=shopping), hotels and stays (kind=hotels, put place and dates in query), or any other "
                      "question that needs a web page (kind=web), including 'search Google for X and tell me'. "
                      "Or read a page: url. Use it for 'find me the "
                      "cheapest X', 'best rated hotels in Goa under 5000', 'compare prices of X'. Flights: use "
                      "find_flights. Not for arithmetic: use calculate. It never buys or books.",
      {"query": {"type": "string"}, "kind": {"type": "string", "enum": ["shopping", "hotels", "web", "page"]},
       "url": {"type": "string"}, **RESEARCH_PARAMS},
      [], preamble=_preamble)
def research_web(query: str = "", kind: str = "", url: str = "", count: int = SPOKEN, **filters) -> ToolResult:
    if not query.strip() and not url.strip():
        return ToolResult("Error: say what to look up (query) or which page (url).")
    kind = "page" if url.strip() else _kind(kind, query)
    url = url.strip() or search_url(query, kind)
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    what = query.strip() or urllib.parse.urlparse(url).netloc
    if kind == "web" and (quick := quick_web(query)):
        remember(url, what, [], kind)  # "open it" still opens the Google search
        return ToolResult(quick)
    try:
        page, url = fetch(url, kind, query)
    except Blocked:
        remember(url, what, [], kind)
        text = (f"Google isn't answering my searches right now: it thinks there have been too many from this "
                f"Mac. That usually clears within an hour. Say 'open it' to see the {what} search in your browser.")
        return ToolResult(text, spoken=text)
    items = items_from(page["cards"], kind) if kind in ("shopping", "hotels") else []
    expanded = False
    if items and _too_few(items, filters, count, kind):
        # The first page of results is usually enough to read out three; only a narrow ask needs the rest.
        try:
            more_page, url = fetch(url, kind, query, more=True)
            page, items, expanded = more_page, items_from(more_page["cards"], kind) or items, True
        except (Blocked, RuntimeError) as e:
            print(f"[research] couldn't read more results: {e}")
    remember(page.get("url") or url, what, items, kind, expanded)
    print(f"[research] {kind}: {len(page['cards'])} blocks, {len(items)} results from {page.get('title', '')!r}")
    if items:
        return _say(items, filters, count, what, kind)
    things.remember(f"web results for {what}", [
        things.Thing(r["title"], r["site"].removeprefix("www."), r["href"])
        for r in page.get("results") or []], "web")
    # A question rather than a list (or a page with no prices): the model answers from the text.
    return ToolResult(f"Page \"{page['title']}\" ({page.get('url') or url}), read just now. Answer from it, "
                      f"quoting numbers exactly as written:\n{_page_text(page['text'])}")


@tool("rank_results", "Re-sort or filter the results of the last research_web search without searching again: "
                      "'which is best rated', 'only under 10000', 'any from Amazon', 'read me five'.",
      {**RESEARCH_PARAMS, "query": {"type": "string"}, "kind": {"type": "string"}}, [])
def rank_results(count: int = SPOKEN, query: str = "", kind: str = "", **filters) -> ToolResult:
    if not _last["all"]:
        text = "I haven't looked anything up yet. Tell me what to search for."
        return ToolResult(text, spoken=text)
    if query and query.lower() not in _last["what"].lower() and _last["what"].lower() not in query.lower():
        return ToolResult("That's a different search from the last one: call research_web for it.")
    # Follow-ups narrow the last list: "under 20k" then "best rated" keeps the 20k limit.
    wanted = {**_last.get("filters", {}), **filters}
    if not _last["expanded"] and _last["kind"] in ("shopping", "hotels") and _too_few(_last["all"], wanted, count,
                                                                                      _last["kind"]):
        try:
            page, url = fetch(_last["url"], _last["kind"], _last["what"], more=True)
            if items := items_from(page["cards"], _last["kind"]):
                _last.update(all=items, url=page.get("url") or url, expanded=True)
        except (Blocked, RuntimeError) as e:
            print(f"[research] couldn't read more results: {e}")
    return _say(_last["all"], wanted, count, _last["what"], _last["kind"])


def _link(item: Item) -> str:
    if not item.href or "support.google.com" in item.href:  # Shopping's links in the card are help pages
        return search_url(f"{item.title} {item.source}".strip(), "shopping")
    return item.href


def _other_list(n: int) -> str:
    """Number n's id when the latest list is news, web pages or files: "the second article" after the news must not open the
    second pair of headphones from before."""
    return f"{things.live()[0]['id']}{n}" if n and things.newest_source() not in ("", "research") else ""


def _browser_meant(a: dict) -> bool:
    """Whether "open the first link" is about a page in the user's browser rather than a list Jarvis read out. A browser or page the
    user named decides; else whichever came last: a page Jarvis opened in the browser (browser_search), a research list, or another
    list (news, files). With none of those, a browser page in front."""
    from jarvis import browser_context
    if str(a.get("browser") or "").strip() or a.get("links"):
        return True
    page = browser_context.latest()
    lists = [x["at"] for x in things.live()] + ([_last["at"]] if _last["url"] and recent_page() else [])
    if page:
        return page.at > max(lists, default=0)
    if lists:
        return False
    try:
        return browser_context.front_app() in browser_context.apps.BROWSERS
    except Exception:
        return False


def _confirm_open(a: dict) -> str:
    n = int(a.get("number") or 0)
    if _browser_meant(a):
        return f"Open result {n} on that page?" if n else "Open that page?"
    if other := _other_list(n):
        return f"Open {things.get(other).title}?"
    if n and 0 < n <= len(_last["items"]):
        item = _last["items"][n - 1]
        return f"Open {item.short_title(6)}, {item.price_said()}, in your browser?"
    if not _last["url"]:
        raise LookupError("I haven't looked anything up yet.")
    return f"Open the {_last['what']} page in your browser?"


@tool("open_result", "Open link number N of the search page the user is looking at in their browser, or of the last list Jarvis read "
                     "out when that is what was being talked about; leave number out for the last search's page. Never web_search for it.",
      {"number": {"type": "integer", "description": "which one, counted as the page or list shows them: 1 for the first"},
       "browser": {"type": "string", "description": "a browser, window or page the user named (Safari, Chrome, the page on my screen); else empty"},
       "links": {"type": "boolean", "description": "true when the user means any link the page shows ('the first link you see'), not its search results"}},
      [], action=True, direct=True, confirm=_confirm_open)  # direct: else the model was asked again and opened it twice
def open_result(number: int = 0, browser: str = "", links: bool = False) -> str | ToolResult:
    n = int(number or 0)
    if _browser_meant({"browser": browser, "links": links}):
        return _open_on_page(n, browser, links)
    if other := _other_list(n):
        from jarvis.tools.use_item import use_item
        return use_item(other)
    if n and 0 < n <= len(_last["items"]):
        item = _last["items"][n - 1]
        run_cmd(["open", _link(item)])
        return f"I've opened {item.short_title(6)}."
    if n and _last["items"]:  # it opened the whole search page instead, as if that were number 7
        raise LookupError(f"The last list only had {len(_last['items'])}.")
    run_cmd(["open", _last["url"]])
    return f"I've opened the {_last['what']} page."


def _open_on_page(n: int, browser: str, links: bool) -> ToolResult:
    """Link n of the page the user means, read from that page just now, opened in the same tab. A page that can't be read is said
    so; it is never swapped for a search of Jarvis's own."""
    from jarvis import browser_context
    if not n:
        raise LookupError("Which one should I open?")
    try:
        link, listing, how = browser_context.choose(n, browser, among="link" if links else "result")
    except browser_context.Unreadable as e:
        raise LookupError(f"{e} So I haven't opened anything.") from e
    if browser_context.needs_yes(link.url):
        raise LookupError(f"Link {n} there may download something or start a payment or login, so open it yourself: {link.title}.")
    seen = browser_context.open_link(link, listing, n)
    said = f"Opened {link.title}." if seen else f"I asked {listing.tab.app} to open {link.title}, but I couldn't see the page change."
    # Opened where the user is looking: nothing to say when it worked (the page shows it). Anywhere else it is said, with where.
    result = ToolResult(f"{said} ({'result' if not links else 'link'} {n}, read from {how}, {listing.how}.)", spoken=said, status="verified" if seen else "unverified")
    result.hushed = seen and browser_context.in_view(listing.tab)
    return result


FOLLOWUP_WORDS = set("""which what what's whats is are the a an any only just show me read give tell list sort by now and
about with without one ones those them it of cheapest cheaper cheap best rated rating ratings top highest most reviewed
reviews popular priciest expensive costliest under below less than within over above more at least stars star and up
or higher price prices rupees rs inr k thousand lakh from on sold amazon flipkart croma reliance digital apple myntra
ajio nykaa booking agoda makemytrip goibibo expedia airbnb zepto blinkit five ten all please jarvis how about instead
there do you have include those keep cheap ones value for money good option options result results hotel hotels product products deal deals""".split())


def is_followup(text: str) -> bool:
    """ "Which is best rated?" is about the last results; "what's the best phone?" is a new search."""
    words = re.findall(r"[a-z']+|\d+(?:\.\d+)?", text.lower())
    return bool(words) and all(w in FOLLOWUP_WORDS or w[0].isdigit() for w in words)


def recent_page(seconds: float = 900) -> bool:
    """A search (flights included) in the last 15 minutes: "open it" means its page."""
    return bool(_last["url"]) and time.monotonic() - _last["at"] < seconds


def recent(seconds: float = 900) -> bool:
    return bool(_last["all"]) and time.monotonic() - _last["at"] < seconds
