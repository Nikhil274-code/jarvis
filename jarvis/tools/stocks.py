"""Stock watch: keeps an eye on a stock against a baseline price you give, and says in the morning briefing
how far it is from it, in percent ("Reliance Industries closed at 1,341.60 rupees on Friday, up 2.1% from
your 1,314 baseline"). Prices come from Yahoo Finance's public chart data (no key); the briefing names the
day of the close, since markets are shut at 6 AM and over the weekend. It only reports: it never trades.

Watches are kept in data/stock_watch.json.
"""

import json
import re
import threading
import urllib.parse
import urllib.request
from datetime import date, datetime

from jarvis.config import ROOT
from jarvis.tools.registry import ToolResult, tool

WATCH_FILE = ROOT / "data" / "stock_watch.json"
TIMEOUT = 8
MAX_WATCHES = 20
# Yahoo answers a browser's name with "Too Many Requests"; a plain client name is let through.
HEADERS = {"User-Agent": "jarvis-assistant"}
CURRENCY_WORDS = {"INR": "rupees", "USD": "dollars", "EUR": "euros", "GBP": "pounds", "JPY": "yen"}
KINDS = ("EQUITY", "ETF", "INDEX", "MUTUALFUND")
# Indian listings first (NSE, then BSE) unless the user names another market.
EXCHANGE_ORDER = ("NSI", "BSE")
US_RE = re.compile(r"\b(us|usa|american|nasdaq|nyse|wall street)\b", re.I)
_lock = threading.Lock()


def _get_json(url: str, params: dict) -> dict:
    req = urllib.request.Request(f"{url}?{urllib.parse.urlencode(params)}", headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.load(r)
    except OSError as e:
        raise RuntimeError(f"couldn't reach Yahoo Finance: {e}") from e


def find_symbol(name: str, market: str = "") -> dict:
    """{"symbol", "name", "exchange"} for a spoken name ("Reliance", "Tata Motors", "Apple", "Nifty")."""
    wanted = name.strip()
    if re.fullmatch(r"\^[A-Z0-9]{2,12}|[A-Z0-9&-]{1,15}\.[A-Z]{1,3}", wanted):  # a full ticker: ^NSEI, TCS.NS
        candidates = [{"symbol": wanted, "shortname": wanted, "exchange": "", "quoteType": "EQUITY"}]
    else:
        quotes = _get_json("https://query2.finance.yahoo.com/v1/finance/search",
                           {"q": wanted, "quotesCount": 8, "newsCount": 0}).get("quotes", [])
        candidates = [q for q in quotes if q.get("quoteType") in KINDS]
    if not candidates:
        raise LookupError(f"I couldn't find a stock called {name}.")
    if not US_RE.search(market or ""):
        for exchange in EXCHANGE_ORDER:
            if indian := [q for q in candidates if q.get("exchange") == exchange]:
                candidates = indian + candidates
                break
    best = candidates[0]
    return {"symbol": best["symbol"], "name": spoken_name(best.get("longname") or best.get("shortname") or best["symbol"]),
            "exchange": best.get("exchDisp") or best.get("exchange") or ""}


def spoken_name(name: str) -> str:
    """ "Reliance Industries Limited" -> "Reliance Industries": the suffix is noise when read out."""
    return re.sub(r",?\s+(?:limited|ltd\.?|inc\.?|incorporated|corporation|corp\.?|plc|co\.?)$", "", name.strip(), flags=re.I)


def quote(symbol: str) -> dict:
    """The latest price, the close before it, and when the latest was traded."""
    data = _get_json(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}",
                     {"range": "5d", "interval": "1d"})
    result = (data.get("chart") or {}).get("result") or []
    if not result:
        raise LookupError(f"Yahoo Finance has no prices for {symbol}.")
    meta = result[0]["meta"]
    closes = [c for c in (result[0].get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
    price = meta["regularMarketPrice"]
    # The day before the latest: the last close that isn't the latest price's own day.
    previous = closes[-2] if len(closes) >= 2 else meta.get("chartPreviousClose")
    return {"price": float(price), "previous": float(previous) if previous else None,
            "currency": meta.get("currency", ""), "time": datetime.fromtimestamp(meta["regularMarketTime"]),
            "name": spoken_name(meta.get("longName") or meta.get("shortName") or symbol),
            "exchange": meta.get("fullExchangeName", "")}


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


def find_watch(name: str) -> dict | None:
    """The watch meant by "Reliance", "the Tata one", "RELIANCE.NS"."""
    words = set(re.findall(r"\w+", name.lower())) - {"the", "a", "my", "stock", "share", "shares", "price", "of", "one"}
    best, score = None, 0
    for w in _load():
        have = set(re.findall(r"\w+", f"{w['name']} {w['symbol']} {w.get('said', '')}".lower()))
        if (hit := len(words & have)) > score:
            best, score = w, hit
    return best


def _money(amount: float, currency: str, exact: bool = True) -> str:
    """A price as quoted (1,341.60); a baseline as said (1,300)."""
    number = f"{amount:,.2f}" if exact or amount != int(amount) else f"{amount:,.0f}"
    return f"{number} {CURRENCY_WORDS.get(currency, currency)}".strip()


def _pct(new: float, old: float) -> str:
    change = (new - old) / old * 100
    if abs(change) < 0.005:
        return "level with"
    return f"{'up' if change > 0 else 'down'} {abs(change):.2f}%"


def _when(q: dict) -> str:
    """ "now" while the market is trading, else the day of the close: markets are shut at 6 AM."""
    traded, now = q["time"], datetime.now()
    if traded.date() == now.date() and (now - traded).total_seconds() < 20 * 60:
        return f"is at {{price}} right now ({traded:%-I:%M %p})"
    day = "today" if traded.date() == now.date() else "yesterday" if (now.date() - traded.date()).days == 1 \
        else f"on {traded:%A}"
    return f"closed at {{price}} {day}"


def line(watch: dict, q: dict) -> str:
    """ "Reliance Industries closed at 1,341.60 rupees on Friday, up 2.1% from your 1,314 baseline,
    and up 0.44% on the day." """
    price = _money(q["price"], q["currency"])
    text = f"{watch['name']} " + _when(q).format(price=price)
    change, base = _pct(q["price"], watch["baseline"]), _money(watch["baseline"], q["currency"], exact=False)
    text += f", level with your {base} baseline" if change == "level with" else f", {change} from your {base} baseline"
    if q["previous"]:
        day = _pct(q["price"], q["previous"])
        text += f", and {'unchanged' if day == 'level with' else day} on the day"
    return text + "."


def briefing_part() -> str:
    watches = _load()
    if not watches:
        return ""
    lines = []
    for w in watches:
        try:
            lines.append(line(w, quote(w["symbol"])))
        except Exception as e:  # one bad symbol mustn't drop the others; say which
            print(f"[stocks] couldn't check {w['symbol']}: {e}")
            lines.append(f"I couldn't get {w['name']}'s price today.")
    return "Stocks: " + " ".join(lines)


# ---- tools -------------------------------------------------------------------------------------

def _plan(a: dict) -> dict:
    """Looks the stock up once for the question, and hands the answer to the tool through _symbol."""
    found = find_symbol(a["name"], a.get("market", ""))
    a["_symbol"], a["_name"] = found["symbol"], found["name"]
    a["_exchange"] = found["exchange"]
    return found


def _confirm_watch(a: dict) -> str:
    found = _plan(a)
    where = f" on {found['exchange']}" if found["exchange"] else ""
    baseline = a.get("baseline")
    base = f"against a baseline of {float(baseline):,g}" if baseline else "with today's price as the baseline"
    return (f"Watch {found['name']} ({found['symbol']}{where}) {base}, and tell you each morning how far it is "
            f"from it?")


@tool("watch_stock", "Keep an eye on a company's stock (or an index or fund) against the user's baseline price; a "
                     "company's name with a price (Lodha, Reliance) means its share price. Says in the "
                     "morning briefing how many percent it is up or down from it. name: as the user said it "
                     "(Reliance, Tata Motors, Apple, Nifty, or a ticker). baseline: the price the user gave. "
                     "market: only if they named one (e.g. US, NSE). Reports only; never trades.",
      {"name": {"type": "string"}, "baseline": {"type": "number"}, "market": {"type": "string"}}, ["name"],
      action=True, confirm=_confirm_watch, prepare=lambda a: quote(a["_symbol"]) if a.get("_symbol") else None)
def watch_stock(name: str, baseline: float | None = None, market: str = "", _symbol: str = "", _name: str = "",
                _exchange: str = "", _prepared: dict | None = None) -> ToolResult:
    if not _symbol:
        found = find_symbol(name, market)
        _symbol, _name = found["symbol"], found["name"]
    q = _prepared or quote(_symbol)  # _prepared: fetched while the user answered (Prefetch in agent.py)
    note = ""
    if not baseline:
        baseline, note = q["price"], " Say 'set the baseline for it to' a price to change that."
    with _lock:
        watches = [w for w in _load() if w["symbol"] != _symbol]  # watching it again just sets a new baseline
        if len(watches) >= MAX_WATCHES:
            text = f"I'm already watching {MAX_WATCHES} stocks. Stop one first."
            return ToolResult(text, spoken=text)
        watch = {"symbol": _symbol, "name": _name or q["name"], "said": name, "baseline": float(baseline),
                 "added": date.today().isoformat()}
        _save(watches + [watch])
    text = "Done. " + line(watch, q) + " I'll tell you every morning in your briefing." + note
    return ToolResult(text, spoken=text)


def _confirm_baseline(a: dict) -> str:
    watch = find_watch(a["name"])
    if watch is None:
        raise LookupError(f"I'm not watching a stock called {a['name']}.")
    return f"Change {watch['name']}'s baseline from {watch['baseline']:,g} to {float(a['baseline']):,g}?"


@tool("set_stock_baseline", "Change the baseline price of a stock Jarvis is already watching.",
      {"name": {"type": "string"}, "baseline": {"type": "number"}}, ["name", "baseline"],
      action=True, confirm=_confirm_baseline, direct=True)
def set_stock_baseline(name: str, baseline: float) -> str:
    with _lock:
        watches = _load()
        watch = next((w for w in watches if w["symbol"] == (find_watch(name) or {}).get("symbol")), None)
        if watch is None:
            raise LookupError(f"I'm not watching a stock called {name}.")
        watch["baseline"] = float(baseline)
        _save(watches)
    return f"{watch['name']}'s baseline is now {float(baseline):,g}."


@tool("check_stocks", "How the stocks the user is watching are doing against their baselines, right now. "
                      "For 'how are my stocks', 'how's Reliance doing', and any one stock by name, watched or not.",
      {"name": {"type": "string", "description": "one watched stock; leave out for all"}}, [])
def check_stocks(name: str = "") -> ToolResult:
    watches = _load()
    if not watches:
        text = "You're not watching any stocks. Say, for example, watch Reliance with a baseline of 1300."
        return ToolResult(text, spoken=text)
    if name.strip():
        if one := find_watch(name):
            watches = [one]
        else:
            # "How's Apple doing" when Apple isn't watched: its own price. (It answered with every watched
            # stock instead, 2026-12-11.)
            found = find_symbol(name)
            q = quote(found["symbol"])
            text = f"{found['name']} " + _when(q).format(price=_money(q["price"], q["currency"]))
            if q["previous"]:
                day = _pct(q["price"], q["previous"])
                text += f", {'unchanged' if day == 'level with' else day} on the day"
            return ToolResult(text + ".", spoken=text + ".")
    lines = []
    for w in watches:
        try:
            lines.append(line(w, quote(w["symbol"])))
        except Exception as e:
            print(f"[stocks] couldn't check {w['symbol']}: {e}")
            lines.append(f"I couldn't get {w['name']}'s price just now.")
    text = " ".join(lines)
    return ToolResult(text, spoken=text)


def _confirm_stop(a: dict) -> str:
    watch = find_watch(a.get("name", ""))
    if watch is None:
        raise LookupError(f"I'm not watching a stock called {a.get('name') or 'that'}.")
    return f"Stop watching {watch['name']}?"


@tool("stop_watching_stock", "Stop keeping an eye on a stock.", {"name": {"type": "string"}}, ["name"],
      action=True, confirm=_confirm_stop, direct=True)
def stop_watching_stock(name: str) -> str:
    with _lock:
        watch = find_watch(name)
        if watch is None:
            raise LookupError(f"I'm not watching a stock called {name}.")
        _save([w for w in _load() if w["symbol"] != watch["symbol"]])
    return f"I've stopped watching {watch['name']}."
