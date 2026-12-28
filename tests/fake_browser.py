"""A pretend Safari and Chrome for scripts/replay.py: the pages Jarvis opens (browser_search, open_url through `open -a`), the browser windows
of the pretend Mac (tests/fake_desktops.py, where there_web opens its tabs), results pages to read, opening a link, Back and Forward.
Only the calls of jarvis/browser_context.py that reach a browser are replaced; choosing the page, reading its links and every check are
the real code.

install(world) once, after fake_desktops.install(). world: .effects (gets "page:Safari URL" for every page shown), .url, .front, .state.
world.state["browser"], all optional:
  "results": {query: [[title, url], ...]}  what a search for it shows (made up from the query if not given)
  "pages":   {url: [[link title, url], ...]}  the links of an ordinary page
  "text":    {url: "words"}  what a page says (for read_opened_pages); "" means it can't be read
  "chrome":  true  the pages Jarvis opens go to Chrome instead of Safari"""

import html
import re
from urllib.parse import parse_qs, quote_plus, urlsplit

from jarvis import browser_context as bc, background_apps as apps
from jarvis.tools import research

try:
    import fake_desktops as fd
except ImportError:
    fd = None

W = None
OWN = 1           # the window the pages Jarvis opens with `open` go to, on the desktop the user is on
_own: dict = {}   # app -> [address, ...] of that window's tabs, the last in front
_moved: dict = {}  # (app, window, tab) -> {"back": [...], "forward": [...]} for Chrome's own Back


def _query(url):
    q = parse_qs(urlsplit(url).query)
    return next((q[k][0] for k in ("q", "search_query", "k", "search") if k in q), "")


def results_page(url: str) -> str:
    """A results page built as Google builds one: an ad on top, results with headings, "People also ask", related searches, menus."""
    query = _query(url)
    found = (W.state.get("browser", {}).get("results", {}) or {}).get(query) or \
        [[f"{query.title()} guide {i}", f"https://{re.sub(r'[^a-z0-9]+', '-', query.lower()).strip('-') or 'page'}-{i}.example/"] for i in (1, 2, 3, 4)]
    e = html.escape
    items = "".join(f'<div class="MjjYud"><div class="g"><a href="{e(u)}"><h3>{e(t)}</h3></a><a href="{e(u)}more">More from this site</a></div></div>' for t, u in found[:2])
    items += f'<div class="MjjYud"><div class="related-question-pair"><a href="/search?q={quote_plus("what is " + query)}"><div role="heading">What is {e(query)}?</div></a></div></div>'
    items += "".join(f'<div class="MjjYud"><div class="g"><a href="{e(u)}"><h3>{e(t)}</h3></a></div></div>' for t, u in found[2:])
    return (f'<html><body><div role="navigation"><a href="/search?q={quote_plus(query)}&tbm=isch">Images</a></div>'
            f'<div id="tads"><div data-text-ad="1"><a href="https://www.googleadservices.com/pagead/aclk?adurl=https://ad.example/"><div role="heading">Sponsored {e(query)} deal</div></a></div></div>'
            f'<div id="rso">{items}</div><div id="bres"><a href="/search?q={quote_plus(query + " 2026")}">{e(query)} 2026</a></div>'
            f'<footer><a href="https://policies.google.com/privacy">Privacy</a></footer></body></html>')


def ordinary_page(url: str) -> str:
    links = (W.state.get("browser", {}).get("pages", {}) or {}).get(url) or [["Read more", url.rstrip("/") + "/more"], ["Pricing", url.rstrip("/") + "/pricing"]]
    return "<html><body><nav><a href='/'>Home</a></nav><main><p>" + " ".join(f'<a href="{html.escape(u)}">{html.escape(t)}</a>' for t, u in links) + "</p></main></body></html>"


def _sync():
    """Pages the replay opened with `open -a Safari URL` since the last look: a new tab of Jarvis's window, in front."""
    app = apps.CHROME if W.state.get("browser", {}).get("chrome") else apps.SAFARI
    shown = [e.split(" ", 1)[1] for e in W.effects if e.startswith(f"page:{app} ") or e.startswith("page:Safari ") and app == apps.SAFARI]
    tabs = _own.setdefault(app, [])
    for url in shown[_own.get(f"{app}:seen", 0):]:
        if url not in tabs[-1:]:
            tabs.append(url)
    _own[f"{app}:seen"] = len(shown)


def tabs(app):
    if app not in set(W.running) | ({w.app for w in fd.D.windows} if fd else set()):
        raise apps.Gone(f"{app} isn't running any more, so I stopped.")
    _sync()
    out, own = [], _own.get(app, [])
    windows = sorted((w for w in (fd.D.windows if fd else []) if w.app == app), key=lambda w: (not any(s.current for s in fd.D.spaces if s.id in w.spaces), w.layer))
    top_is_own = bool(own) and W.front == app
    if own:
        out += [bc.Tab(app, str(OWN), str(i + 1), u, f"page {u}", i == len(own) - 1, top_is_own) for i, u in enumerate(own)]
    for n, w in enumerate(windows):
        pages = getattr(w, "tabs", []) or []
        out += [bc.Tab(app, str(w.id), str(i + 1), u, t, i == len(pages) - 1, not top_is_own and n == 0) for i, (t, u) in enumerate(pages)]
    return out


def source(t):
    return results_page(t.url) if bc._engine(t.url) and _query(t.url) else ordinary_page(t.url)


def _set(t, url):
    if t.window == str(OWN):
        _own[t.app][int(t.tab) - 1] = url
    else:
        w = fd.D.get(int(t.window))
        w.tabs[int(t.tab) - 1] = (f"page {url}", url)
    W.effects.append(f"page:{t.app} {url}")
    W.url = url


def go(t, url):
    now = next((x for x in tabs(t.app) if x.window == t.window and x.tab == t.tab), None)
    if now is None or now.url != t.url:
        raise LookupError("The page changed before I could open it, so I left it.")
    moved = _moved.setdefault((t.app, t.window, t.tab), {"back": [], "forward": []})
    moved["back"].append(t.url)
    moved["forward"].clear()
    _set(t, url)


def chrome_step(t, forward):
    moved = _moved.get((t.app, t.window, t.tab), {"back": [], "forward": []})
    if not moved["forward" if forward else "back"]:
        return  # nothing to go to: the page stays, and the check says so
    target = moved["forward" if forward else "back"].pop()
    moved["back" if forward else "forward"].append(t.url)
    _set(t, target)


def tab_text(t):
    if t.app != apps.SAFARI:
        raise bc.Unreadable(f"{t.app} doesn't give a page's text to scripts while its JavaScript setting is off.")
    return _text(t.url)


def cleared():
    """Call right before replay empties world.effects between turns: what was shown becomes tabs first, and counting starts again."""
    _sync()
    for key in [k for k in _own if k.endswith(":seen")]:
        _own[key] = 0


def _text(url):
    said = (W.state.get("browser", {}).get("text", {}) or {})
    if url in said:
        return said[url]
    return f"The page at {urlsplit(url).hostname} says what {urlsplit(url).hostname.split('.')[0].replace('-', ' ')} is about."


def install(world):
    """Call once per case, after the world is made (and after fake_desktops.use for that case)."""
    global W
    W = world
    _own.clear()
    _moved.clear()
    bc.forget()
    bc.tabs, bc.source, bc.go, bc.chrome_step, bc.tab_text = tabs, source, go, chrome_step, tab_text
    bc.front_app = lambda: W.front
    bc.accessible_links = lambda t: bc.links_from_html(source(t), t.url)
    bc.WAIT = 0.5
    research.read_page = lambda url, **k: {"title": url, "url": url, "text": _text(url)}
