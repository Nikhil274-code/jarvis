"""Price watch: keeps an eye on the price of things you name, checks once a day in the background, and
tells you in the morning briefing how each one moved. Each check is a research search (Google Shopping, or
Bing when Google refuses), narrowed to results whose name has every word you said ("AirPods Pro 3" won't
count Boat Airdopes), with suspiciously cheap copies set aside. The lowest price left is the day's price.

Watches and their price history are kept in data/price_watch.json.
"""

import json
import re
import threading
import time
from datetime import date, datetime

from jarvis.config import ROOT
from jarvis.tools import research
from jarvis.tools.registry import ToolResult, tool

WATCH_FILE = ROOT / "data" / "price_watch.json"
CHECK_FROM_HOUR = 6        # the daily check runs from 6 AM, so the morning briefing has today's price
CHECK_EVERY_SECONDS = 1800
MAX_WATCHES = 10
_lock = threading.Lock()   # the background check and a spoken request can both touch the file


def _load() -> list[dict]:
    try:
        return json.loads(WATCH_FILE.read_text())
    except FileNotFoundError:
        return []


def _save(watches: list[dict]):
    WATCH_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = WATCH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(watches, indent=1, ensure_ascii=False))
    tmp.replace(WATCH_FILE)


def _find(watches: list[dict], name: str) -> dict | None:
    """The watch the user means: "the AirPods" finds "AirPods Pro 3"."""
    words = set(re.findall(r"\w+", name.lower())) - {"the", "a", "an", "my", "price", "of", "for"}
    best, score = None, 0
    for w in watches:
        have = set(re.findall(r"\w+", w["query"].lower()))
        hit = len(words & have)
        if hit > score:
            best, score = w, hit
    return best


def _relevant(items: list, query: str) -> list:
    """Results whose name has every word of the query, as a word start ("3" matches "3rd")."""
    words = [w for w in re.findall(r"\w+", query.lower()) if w not in {"the", "a", "an", "for", "with"}]
    return [i for i in items if all(re.search(rf"\b{re.escape(w)}", i.title.lower()) for w in words)]


def check(watch: dict) -> dict:
    """Today's price for one watch, as a history entry. Raises if the search fails or finds nothing."""
    page, url = research.fetch(research.search_url(watch["query"], "shopping"), "shopping", watch["query"])
    items = _relevant(research.items_from(page["cards"], "shopping"), watch["query"])
    if watch.get("include"):
        items = research.rank(items, include=watch["include"])
    items, _ = research.split_outliers(items)
    if not items:
        raise LookupError(f"no listings named {watch['query']} on {url.split('/')[2]}")
    low = min(items, key=lambda i: i.price)
    return {"date": date.today().isoformat(), "price": low.price, "currency": low.currency,
            "title": low.title, "source": low.source, "listings": len(items),
            "site": url.split("/")[2]}


def _record(query: str, entry: dict):
    with _lock:
        watches = _load()
        if (w := next((w for w in watches if w["query"] == query), None)) is not None:
            w["history"] = [h for h in w["history"] if h["date"] != entry["date"]] + [entry]
            _save(watches)


def refresh_due() -> int:
    """Checks every watch that has no price for today yet. Returns how many were checked."""
    today, done = date.today().isoformat(), 0
    for watch in _load():
        if any(h["date"] == today for h in watch["history"]):
            continue
        try:
            _record(watch["query"], check(watch))
            done += 1
            print(f"[prices] checked {watch['query']}")
        except Exception as e:  # one failed check mustn't stop the others; the briefing says so
            print(f"[prices] couldn't check {watch['query']}: {e}")
        time.sleep(5)  # gently: many searches in a row is what makes Google refuse
    return done


def start_daily_checks():
    """Background thread: from 6 AM, each watch is checked once a day, so the briefing has the price ready."""
    def loop():
        while True:
            if datetime.now().hour >= CHECK_FROM_HOUR:
                try:
                    refresh_due()
                except Exception as e:
                    print(f"[prices] daily check failed: {e}")
            time.sleep(CHECK_EVERY_SECONDS)
    threading.Thread(target=loop, name="price-watch", daemon=True).start()


def _site_name(host: str) -> str:
    return "Bing" if "bing." in host else "Google" if "google." in host else host


def _money(amount: float, currency: str) -> str:
    return f"{amount:,.0f} {currency}"


def _change(watch: dict) -> str:
    """ "AirPods Pro 3: 23,900 rupees at Reliance Digital, down 1,000 since yesterday." """
    history = watch["history"]
    today = history[-1]
    line = f"{watch['query']}: {_money(today['price'], today['currency'])}"
    if today.get("source"):
        line += f" at {today['source']}"
    if len(history) >= 2:
        before = history[-2]
        diff = today["price"] - before["price"]
        when = "yesterday" if (date.fromisoformat(today["date"]) - date.fromisoformat(before["date"])).days == 1 \
            else f"{date.fromisoformat(before['date']):%-d %B}"
        if abs(diff) < 1:
            line += f", the same as {when}"
        else:
            line += f", {'down' if diff < 0 else 'up'} {_money(abs(diff), today['currency'])} since {when}"
        if diff < 0 and today["price"] <= min(h["price"] for h in history):
            line += ", the lowest since you started watching"
        if before.get("site") and today.get("site") and before["site"] != today["site"]:
            # Google refused one day and Bing answered: two sites' lists, not a real price move.
            line += (f" (today's price is from {_site_name(today['site'])} and {when}'s from "
                     f"{_site_name(before['site'])}, so part of that may just be the different site)")
    else:
        line += ", the first price I've noted"
    return line + "."


def briefing_part() -> str:
    """For the morning briefing: each watched price and how it moved; checked now if the background
    check hasn't got to it yet."""
    if not _load():
        return ""
    refresh_due()
    today, lines, missed = date.today().isoformat(), [], []
    for watch in _load():
        if watch["history"] and watch["history"][-1]["date"] == today:
            lines.append(_change(watch))
        else:
            missed.append(watch["query"])
    if missed:
        lines.append(f"I couldn't check {', '.join(missed)} today.")
    return "Prices: " + " ".join(lines)


# ---- tools -------------------------------------------------------------------------------------

def _confirm_watch(a: dict) -> str:
    shop = f" from {a['include']}" if a.get("include") else ""
    return f"Keep an eye on the price of {a['query']}{shop}, and tell you each morning in your briefing?"


def _prepare_watch(a: dict) -> dict | None:
    """Today's price, searched while the user answers the question. None when watch_price won't need it."""
    query = " ".join(a["query"].split())
    watches = _load()
    if any(w["query"].lower() == query.lower() for w in watches) or len(watches) >= MAX_WATCHES:
        return None
    return check({"query": query, "include": (a.get("include") or "").strip()})


@tool("watch_price", "Keep an eye on the price of one product sold in shops (a gadget, shoes, a TV) and report it "
                     "daily in the morning briefing. Never for a company, stock or share: that is watch_stock. "
                     "query: the product as specifically as the user said it (e.g. AirPods Pro 3). "
                     "include: a shop or brand the results must have, if the user named one.",
      {"query": {"type": "string"}, "include": {"type": "string"}}, ["query"],
      action=True, confirm=_confirm_watch, prepare=_prepare_watch)
def watch_price(query: str, include: str = "", _prepared: dict | None = None) -> ToolResult:
    query = " ".join(query.split())
    with _lock:
        watches = _load()
        if any(w["query"].lower() == query.lower() for w in watches):
            text = f"I'm already watching {query}."
            return ToolResult(text, spoken=text)
        if len(watches) >= MAX_WATCHES:
            text = f"I'm already watching {MAX_WATCHES} prices. Stop one first."
            return ToolResult(text, spoken=text)
        watches.append({"query": query, "include": include.strip(), "added": date.today().isoformat(),
                        "history": []})
        _save(watches)
    try:
        entry = _prepared or check({"query": query, "include": include.strip()})
    except Exception as e:
        print(f"[prices] first check of {query} failed: {e}")
        text = f"I'm watching {query} now, but I couldn't get today's price ({e}). I'll try again for your briefing."
        return ToolResult(text, spoken=text)
    _record(query, entry)
    text = (f"I'm watching {query}. Lowest today: {_money(entry['price'], entry['currency'])}"
            f"{' at ' + entry['source'] if entry['source'] else ''}, out of {entry['listings']} listings. "
            f"I'll tell you every morning how it changes.")
    return ToolResult(text, spoken=text)


@tool("check_watched_prices", "Say the current price of what the user is watching (all, or the one named), with "
                              "how it changed. For 'what's the price of my AirPods today', 'what prices am I watching'.",
      {"name": {"type": "string", "description": "which watched product; leave out for all"}}, [],
      preamble=lambda a: "Checking the prices. One moment.")
def check_watched_prices(name: str = "") -> ToolResult:
    watches = _load()
    if not watches:
        text = "You're not watching any prices. Say, for example, keep an eye on the price of AirPods Pro 3."
        return ToolResult(text, spoken=text)
    chosen = [_find(watches, name)] if name.strip() and _find(watches, name) else watches
    for watch in chosen:
        try:
            _record(watch["query"], check(watch))
        except Exception as e:
            print(f"[prices] couldn't check {watch['query']}: {e}")
    fresh = {w["query"]: w for w in _load()}
    today = date.today().isoformat()
    lines = [_change(fresh[w["query"]]) if fresh[w["query"]]["history"] and
             fresh[w["query"]]["history"][-1]["date"] == today else f"I couldn't check {w['query']} just now."
             for w in chosen]
    text = " ".join(lines)
    return ToolResult(text, spoken=text)


def _confirm_stop(a: dict) -> str:
    watch = _find(_load(), a.get("name", ""))
    if watch is None:
        raise LookupError(f"I'm not watching the price of {a.get('name') or 'anything'}.")
    return f"Stop watching the price of {watch['query']}?"


@tool("stop_watching_price", "Stop keeping an eye on a product's price.",
      {"name": {"type": "string"}}, ["name"], action=True, confirm=_confirm_stop, direct=True)
def stop_watching_price(name: str) -> str:
    with _lock:
        watches = _load()
        watch = _find(watches, name)
        if watch is None:
            raise LookupError(f"I'm not watching the price of {name}.")
        _save([w for w in watches if w is not watch])
    return f"I've stopped watching {watch['query']}."
