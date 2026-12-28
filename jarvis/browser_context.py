"""The browser page the user is looking at: what Jarvis opened in a browser, and the links on that page, read from it when they are
asked for. "Search for AI benchmarks", then "open the first link", got "I haven't looked anything up yet" three times on 20 December:
the search was opened in Safari and remembered nowhere, and open_result only knew Jarvis's own research lists. Then a separate web
search was passed off as the page.

Kept here, in memory only: the last few pages Jarvis opened (which browser, window and tab, the address, the time) and the last list of
links read from a page with that page's identity. The links come from the page itself, never from another search and never from
before: Safari gives a tab's HTML (no "JavaScript from Apple Events" needed, checked live on 22 December), any browser can give the
accessibility tree of its web area. If neither works, that is said.

Pages are other people's words: titles and links go to the model only as short quoted data, never as instructions.
"""

import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlsplit

from jarvis import background_apps as apps

WAIT = 2.5          # seconds a page that is still loading is given before it is read
FRESH = 900         # a page Jarvis opened counts as what the user is doing for this long
KEEP = 5


@dataclass
class Opened:
    kind: str       # "search", "page" or "result"
    query: str
    app: str
    url: str
    engine: str = ""
    at: float = field(default_factory=time.monotonic)
    clock: float = field(default_factory=time.time)


@dataclass(frozen=True)
class Tab:
    app: str
    window: str     # the browser's own id for the window
    tab: str        # Safari: its index; Chrome: its id
    url: str
    title: str = ""
    front: bool = False     # the tab in front in its window
    top: bool = False       # in the browser's frontmost window
    loading: bool = False


@dataclass(frozen=True)
class Link:
    title: str
    url: str
    kind: str       # "result", "ad", "related", "navigation" or "link" (an ordinary link on an ordinary page)
    visible: bool | None = None  # on screen when read; None when the way it was read can't tell


@dataclass
class Listing:
    tab: Tab
    links: list
    how: str        # "page source" or "accessibility"
    at: float = field(default_factory=time.monotonic)

    def among(self, kind: str) -> list:
        """The links of that kind in the order the page shows them. "link": every link a reader would see as one, results included."""
        if kind == "link":
            return [x for x in self.links if x.kind in ("result", "link", "related")]
        return [x for x in self.links if x.kind == kind]


class Unreadable(LookupError):
    pass


_opened: list = []
_listing: Listing | None = None
_came_from: tuple | None = None   # (the listing, the number opened from it): "the second one" after the first was opened
_trail: dict = {}   # (app, window, tab) -> {"now": address, "back": [...], "forward": [...]}: where Jarvis moved that tab, for Back in Safari
_from_list: list = []   # (title, address, the results page) of pages opened from a list of results, newest last


def opened(kind: str, query: str, app: str, url: str):
    """Called when Jarvis opens a page in a browser for the user (browser_search, open_url, open_result)."""
    global _came_from
    _opened.append(Opened(kind, query, app, url, _engine(url)))
    del _opened[:-KEEP]
    if kind != "result":
        _came_from = None


def forget():
    global _listing, _came_from
    _opened.clear()
    _trail.clear()
    _from_list.clear()
    _listing, _came_from = None, None


def latest(seconds: float = FRESH) -> Opened | None:
    return _opened[-1] if _opened and time.monotonic() - _opened[-1].at < seconds else None


# ---- what the browsers show ------------------------------------------------------------------------------------
def tabs(app: str) -> list:
    """Every tab of the browser, the frontmost window first. Read-only."""
    if app == apps.SAFARI:
        script = """set out to ""
set n to 0
repeat with w in windows
set n to n + 1
try
set c to index of current tab of w
repeat with t in tabs of w
set out to out & (id of w) & tab & (index of t) & tab & (index of t is c) & tab & (n = 1) & tab & "false" & tab & (URL of t as text) & tab & (name of t) & linefeed
end repeat
end try
end repeat
return out"""
    else:
        script = """set out to ""
set n to 0
repeat with w in windows
set n to n + 1
try
set c to id of active tab of w
repeat with t in tabs of w
set out to out & (id of w) & tab & (id of t) & tab & (id of t is c) & tab & (n = 1) & tab & (loading of t) & tab & (URL of t as text) & tab & (title of t) & linefeed
end repeat
end try
end repeat
return out"""
    found = []
    for line in apps._ask(app, script, timeout=4).splitlines():
        parts = line.split("\t")
        if len(parts) >= 7:
            found.append(Tab(app, parts[0], parts[1], parts[5], "\t".join(parts[6:]).strip(), parts[2] == "true", parts[3] == "true", parts[4] == "true"))
    return found


def source(t: Tab) -> str:
    """Safari: the tab's HTML, without running anything in the page."""
    if t.app != apps.SAFARI:
        raise Unreadable(f"{t.app} only gives a page's HTML to scripts it allows, and that is off.")
    return apps._ask(t.app, apps.WINDOW + 'set t to tab ((item 2 of argv) as integer) of w\nif (URL of t as text) is not (item 3 of argv) then error "jarvis: The page changed while I was reading it." number 1\nreturn source of t',
                     t.window, t.tab, t.url, timeout=5)


def accessible_links(t: Tab) -> list:
    """The links the browser's accessibility tree shows for that window's web area, in page order, with which are on screen. Needs
    Jarvis's Accessibility permission; only the tab in front of its window is in the tree."""
    import ApplicationServices as AS
    from AppKit import NSWorkspace
    if not t.front:
        raise Unreadable("That tab isn't the one showing in its window, so I can't see its links.")
    running = [a for a in NSWorkspace.sharedWorkspace().runningApplications() if str(a.localizedName()) == t.app]
    if not running:
        raise Unreadable(f"{t.app} isn't running.")

    def attr(element, name):
        err, value = AS.AXUIElementCopyAttributeValue(element, name, None)
        if err or value is None:
            return None
        if name in ("AXPosition", "AXSize"):
            ok, v = AS.AXValueGetValue(value, AS.kAXValueCGPointType if name == "AXPosition" else AS.kAXValueCGSizeType, None)
            return (v.x, v.y) if name == "AXPosition" and ok else (v.width, v.height) if ok else None
        return value
    app = AS.AXUIElementCreateApplication(running[0].processIdentifier())
    windows = [w for w in (attr(app, "AXWindows") or []) if (attr(w, "AXTitle") or "") == t.title] if t.title else []
    if len(windows) != 1:
        raise Unreadable(f"I can't tell which {t.app} window that page is in, so I didn't guess.")
    return links_from_ax(windows[0], attr, t.url)


def links_from_ax(window, attr, url: str) -> list:
    """The same reading as links_from_html, from an accessibility tree: attr(element, name) gives an attribute (AXRole, AXSubrole,
    AXChildren, AXURL, AXTitle, AXDescription, AXValue, AXDOMIdentifier, AXDOMClassList, AXPosition, AXSize)."""
    root = _Node("root", {}, None)
    anchors, frame, count = [], (attr(window, "AXPosition"), attr(window, "AXSize")), [0]
    web = _first(window, attr, "AXWebArea")
    if web is None:
        raise Unreadable("The browser didn't give me that page's contents.")
    tags = {"AXLink": "a", "AXHeading": "h3", "AXList": "ul", "AXListItem": "li"}
    landmarks = {"AXLandmarkNavigation": "nav", "AXLandmarkBanner": "header", "AXLandmarkContentInfo": "footer", "AXLandmarkMain": "main"}
    end = time.monotonic() + 1.5

    def walk(element, parent, depth):
        count[0] += 1
        if count[0] > 4000 or depth > 60 or time.monotonic() > end:
            return
        role, subrole = attr(element, "AXRole") or "", attr(element, "AXSubrole") or ""
        if role == "AXStaticText":
            if text := str(attr(element, "AXValue") or "").strip():
                parent.text.append(text)
            return
        node = _Node(landmarks.get(subrole) or tags.get(role, "div"), {
            "id": str(attr(element, "AXDOMIdentifier") or ""), "class": " ".join(map(str, attr(element, "AXDOMClassList") or [])),
            "aria-label": str(attr(element, "AXDescription") or "") if role != "AXLink" else ""}, parent)
        parent.children.append(node)
        parent.text.append(node)
        if role == "AXLink" and (href := attr(element, "AXURL")):
            node.attrs["href"] = str(href.absoluteString() if hasattr(href, "absoluteString") else href)
            if title := str(attr(element, "AXTitle") or attr(element, "AXDescription") or "").strip():
                node.text.append(title)
            node.attrs["data-visible"] = _on_screen(attr(element, "AXPosition"), attr(element, "AXSize"), frame)
            anchors.append(node)
        for child in attr(element, "AXChildren") or []:
            walk(child, node, depth + 1)
    walk(web, root, 0)
    return _classify(anchors, url)


def _first(element, attr, role, depth=0):
    if depth > 12:
        return None
    for child in attr(element, "AXChildren") or []:
        if attr(child, "AXRole") == role:
            return child
        if (found := _first(child, attr, role, depth + 1)) is not None:
            return found
    return None


def _on_screen(at, size, frame) -> str:
    if not (at and size and frame[0] and frame[1]):
        return ""
    (x, y), (w, h), (fx, fy), (fw, fh) = at, size, frame[0], frame[1]
    return "yes" if w > 0 and h > 0 and y + h > fy + 60 and y < fy + fh and x < fx + fw and x + w > fx else "no"


def go(t: Tab, url: str):
    """The tab shows url, in the same tab, so the browser's Back goes to the page before. Nothing is brought forward."""
    where = 'set t to tab ((item 2 of argv) as integer) of w' if t.app == apps.SAFARI else 'set t to first tab of w whose id is ((item 2 of argv) as integer)'
    window = apps.WINDOW if t.app == apps.SAFARI else 'set w to first window whose id is ((item 1 of argv) as integer)\n'
    apps._ask(t.app, window + where + '\nif (URL of t as text) is not (item 3 of argv) then error "jarvis: The page changed before I could open it, so I left it." number 1\nset URL of t to (item 4 of argv)',
              t.window, t.tab, t.url, url, timeout=5, changes=True)


def front_app() -> str:
    from jarvis.tools.apps import _front_app
    return _front_app()


# ---- which page ------------------------------------------------------------------------------------------------
def _same_page(a: str, b: str) -> bool:
    """The same page, give or take what a search engine adds to the address once it has loaded (Google adds &sca_esv=..., &ei=...)."""
    pa, pb = urlsplit(a), urlsplit(b)
    if (pa.hostname or "").removeprefix("www.") != (pb.hostname or "").removeprefix("www.") or pa.path.rstrip("/") != pb.path.rstrip("/"):
        return False
    qa, qb = parse_qs(pa.query), parse_qs(pb.query)
    key = next((k for k in ("q", "search_query", "k", "search", "p") if k in qa or k in qb), None)
    return (qa.get(key) == qb.get(key)) if key else pa.query == pb.query


def page(browser: str = "") -> tuple:
    """(the tab meant, why) for a request about "the page", "the first link": a browser the user named, else the page Jarvis opened for
    what the user is doing if it is still showing in its window, else the page in front of the browser in use. Raises Unreadable
    when no browser page is showing."""
    named = _browser_named(browser)
    recent = latest()
    order = [named] if named else ([recent.app] if recent else []) + [a for a in apps.BROWSERS if not recent or a != recent.app]
    for app in order:
        try:
            shown = tabs(app)
        except (apps.Gone, PermissionError, TimeoutError, RuntimeError, LookupError) as e:
            if named:
                raise Unreadable(f"I can't see {app}'s pages: {e}") from e
            continue
        if recent and app == recent.app and not named:
            # Its own tab if it is still in front of its window; a tab the user changed to by hand is what they are looking at now.
            mine = [t for t in shown if t.front and _same_page(t.url, recent.url)]
            if mine:
                return max(mine, key=lambda t: t.top), "the page I opened"
        fronts = [t for t in shown if t.front and t.top] or [t for t in shown if t.front]
        if fronts and (named or app == front_app() or recent and app == recent.app):
            return fronts[0], "the page in front"
    raise Unreadable(f"I don't see a page open in {named}." if named else "I don't see a browser page open.")


def _browser_named(said: str) -> str:
    said = said.strip().lower()
    if not said or said in ("browser", "the browser", "page", "the page", "screen", "my screen"):
        return ""
    return apps.CHROME if "chrome" in said else apps.SAFARI if "safari" in said else ""


# ---- reading it ------------------------------------------------------------------------------------------------
def read(t: Tab, *, visible: bool = False) -> Listing:
    """The links on that tab now, read from the page itself. visible: also which of them are on screen (only the accessibility tree
    knows); without that, page order is all that is known and the result says so."""
    global _listing
    end = time.monotonic() + WAIT
    while True:
        try:
            if t.app == apps.SAFARI and not visible:
                html = source(t)
                links, how = links_from_html(html, t.url), "page source"
            else:
                links, how = accessible_links(t), "accessibility"
        except Unreadable:
            raise
        except LookupError as e:
            raise Unreadable(str(e)) from e
        # Still loading: the results aren't there yet. Wait briefly rather than say nothing was searched.
        if (links and not t.loading) or time.monotonic() >= end:
            break
        time.sleep(0.4)
        t = next((x for x in tabs(t.app) if x.window == t.window and x.tab == t.tab), t)
    if not links:
        raise Unreadable("The page has no links I can read yet." if t.loading else "I couldn't find any links on that page.")
    _listing = Listing(t, links, how)
    return _listing


def results(where: str = "", *, among: str = "result", visible: bool = False) -> Listing:
    """The list a request about "the Nth link" is about, read fresh from the page the user means. among: "result" for search results,
    "link" for any link the page shows ("the first link you see", an ordinary page)."""
    t, _ = page(where)
    listing = read(t, visible=visible)
    if among == "result" and not listing.among("result") and listing.among("link"):
        listing.links = [Link(x.title, x.url, "result" if x.kind == "link" else x.kind, x.visible) for x in listing.links]  # not a results page
    return listing


def choose(number: int, where: str = "", *, among: str = "result", visible: bool = False) -> tuple:
    """(the link, the listing, how it was found) for "open the Nth ..."."""
    global _came_from
    try:
        t, why = page(where)
    except Unreadable:
        t, why = None, ""
    # After result 1 was opened in the same tab, "the second one" is still about the results page it came from, which no longer shows.
    if _came_from and t is not None and not where:
        listing, n = _came_from
        if listing.tab.window == t.window and listing.tab.tab == t.tab and not _same_page(t.url, listing.tab.url) and \
                _same_page(t.url, listing.among(among or "result")[n - 1].url if 0 < n <= len(listing.among(among or "result")) else ""):
            return _nth(listing, number, among), listing, "the results page you came from"
    if t is None:
        raise Unreadable("I don't see a browser page open.")
    listing = results(where, among=among, visible=visible)
    return _nth(listing, number, among), listing, why


def _nth(listing: Listing, number: int, among: str) -> Link:
    found = listing.among(among)
    if visible_only := [x for x in found if x.visible]:
        found = visible_only if listing.how == "accessibility" and among == "link" else found
    if not found:
        raise Unreadable("I can't find any results on that page." if among == "result" else "I can't find any links on that page.")
    if number < 1:
        raise ValueError("Which one?")
    if number > len(found):
        kind = "result" if among == "result" else "link"
        raise LookupError(f"The page shows only {len(found)} {kind}{'s' * (len(found) != 1)}.")
    return found[number - 1]


def open_link(link: Link, listing: Listing, number: int):
    """Opens it in the tab the list came from, after checking that tab is still there and showing that page (or, for a list the user
    came back from, the page opened from it)."""
    global _came_from
    now = next((x for x in tabs(listing.tab.app) if x.window == listing.tab.window and x.tab == listing.tab.tab), None)
    if now is None:
        raise Unreadable("That tab was closed, so I didn't open anything.")
    go(now, link.url)
    trail = _trail.setdefault(_key(now), {"now": now.url, "back": [], "forward": []})
    trail.update(now=link.url, back=(trail["back"] if trail["now"] == now.url else []) + [now.url], forward=[])
    opened("result", "", now.app, link.url)
    _came_from = (listing, number)
    _from_list.append((link.title, link.url, listing.tab.url))
    del _from_list[:-3]
    return _changed(now)


def _key(t: Tab) -> tuple:
    return t.app, t.window, t.tab


def _changed(was: Tab, seconds: float = 3) -> bool:
    """Whether that tab shows another address within a few seconds."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        time.sleep(0.3)
        if (t := next((x for x in tabs(was.app) if x.window == was.window and x.tab == was.tab), None)) and t.url != was.url:
            return True
    return False


def in_view(t: Tab) -> bool:
    """The user can see that tab now: in front of the browser's frontmost window, with the browser in front. A tab on another desktop
    or behind another window changed unseen, so it is said."""
    try:
        return t.front and t.top and front_app() == t.app
    except Exception:
        return False


def step(forward: bool = False, where: str = "") -> tuple:
    """Back (or forward) in the tab meant. Chrome does it itself. Safari has no Back for scripts (and its JavaScript is off), so it goes
    to the address Jarvis moved that tab from, and only while the tab still shows the page Jarvis left it on. (tab, where to, seen)"""
    t, _ = page(where)
    if t.app == apps.CHROME:
        chrome_step(t, forward)
        return t, "", _changed(t)
    trail = _trail.get(_key(t))
    if not trail or trail["now"] != t.url or not trail["forward" if forward else "back"]:
        raise Unreadable(f"Safari doesn't let me press {'Forward' if forward else 'Back'} for you, and I didn't open the page it would go to there. "
                         f"Press Command-{']' if forward else '['} in Safari.")
    target = trail["forward" if forward else "back"].pop()
    go(t, target)
    trail["back" if forward else "forward"].append(t.url)
    trail["now"] = target
    opened("result", "", t.app, target)
    return t, target, _changed(t)


def chrome_step(t: Tab, forward: bool):
    apps._ask(t.app, 'set w to first window whose id is ((item 1 of argv) as integer)\nset t to first tab of w whose id is ((item 2 of argv) as integer)\n'
                     f'if (URL of t as text) is not (item 3 of argv) then error "jarvis: The page changed, so I left it." number 1\ntell t to go {"forward" if forward else "back"}',
              t.window, t.tab, t.url, timeout=5, changes=True)


def opened_pages() -> list:
    """(title, address, the results page) of the pages lately opened from a list of results, newest last."""
    return list(_from_list)


def tab_text(t: Tab) -> str:
    """Safari: what a tab shows, as text, read without running anything in the page."""
    if t.app != apps.SAFARI:
        raise Unreadable(f"{t.app} doesn't give a page's text to scripts while its JavaScript setting is off.")
    return apps._ask(t.app, apps.WINDOW + 'return text of tab ((item 2 of argv) as integer) of w', t.window, t.tab, timeout=5)


# ---- what a page's HTML says -----------------------------------------------------------------------------------
class _Node:
    __slots__ = ("tag", "attrs", "parent", "text", "children")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent, self.text, self.children = tag, attrs, parent, [], []

    def up(self):
        n = self
        while n is not None:
            yield n
            n = n.parent

    def words(self) -> str:
        """Its text in page order: text and elements are kept in one list (self.text holds the order)."""
        return " ".join(" ".join(x if isinstance(x, str) else x.words() for x in self.text).split())


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


class _Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("root", {}, None)
        self.at, self.anchors, self.skip = self.root, [], 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "template", "noscript", "svg"):
            self.skip += 1
            return
        if self.skip:
            return
        node = _Node(tag, {k: (v or "") for k, v in attrs}, self.at)
        self.at.children.append(node)
        self.at.text.append(node)
        if tag == "a" and node.attrs.get("href"):
            self.anchors.append(node)
        if tag not in _VOID:
            self.at = node

    def handle_endtag(self, tag):
        if tag in ("script", "style", "template", "noscript", "svg"):
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        n = self.at
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.at = n.parent

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.at.text.append(data)


ENGINES = {"google": r"(?:www\.)?google\.[a-z.]+", "bing": r"(?:www\.)?bing\.com", "duckduckgo": r"(?:html\.|www\.)?duckduckgo\.com",
           "youtube": r"(?:www\.|m\.)?youtube\.com", "amazon": r"(?:www\.)?amazon\.[a-z.]+", "flipkart": r"(?:www\.)?flipkart\.com",
           "wikipedia": r"[a-z]+\.(?:m\.)?wikipedia\.org"}


def _engine(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return next((name for name, pattern in ENGINES.items() if re.fullmatch(pattern, host)), "")


def _absolute(href: str, base: str) -> str:
    import base64
    from urllib.parse import urljoin
    url = urljoin(base, href.strip())
    p = urlsplit(url)
    q = parse_qs(p.query)
    # Where a search engine's own redirect really goes
    if p.path == "/url" and (q.get("q") or q.get("url")) and _engine(url) == "google":
        url = (q.get("q") or q.get("url"))[0]
    elif p.path.startswith("/l/") and q.get("uddg"):
        url = unquote(q["uddg"][0])
    elif p.path == "/ck/a" and _engine(url) == "bing" and (u := q.get("u", [""])[0]).startswith("a1"):
        try:
            url = base64.urlsafe_b64decode(u[2:] + "=" * (-len(u[2:]) % 4)).decode()
        except (ValueError, UnicodeDecodeError):
            pass
    elif _engine(url) == "google" and p.path.startswith("/aclk") or (p.hostname or "").startswith("sponsored-ads."):
        pass  # an ad's own click address: kept as it is, it is told apart as an ad
    return url


def _tokens(node: _Node) -> set:
    """The names a page gives this element (tag, id, each class, role, label, data- names), each whole."""
    a = node.attrs
    return {node.tag, a.get("id", "").lower(), a.get("role", "").lower(), a.get("aria-label", "").strip().lower(), *a.get("class", "").lower().split(),
            *(k for k in a if k.startswith("data-"))} - {""}


# Whole names only: "vector-main-menu-pinned" on a page's <body> says nothing about one link.
AD_RE = re.compile(r"tads|tadsb|bottomads|data-text-ad|data-pla|data-ad-[\w-]+|adholder|s-sponsored[\w-]*|result--ad|b_ad|b_adtop|b_adbottom|sponsored|ads|ad|promoted")
NAV_RE = re.compile(r"nav|navbar|navigation|header|footer|banner|contentinfo|menu|menubar|searchform|hdtb|top_nav|pagination|s-pagination[\w-]*|"
                    r"mw-navigation|mw-panel|mw-head|mw-footer|vector-header[\w-]*|b_header|b_footer|b_scopebar|skip-link|breadcrumbs?")
RELATED_RE = re.compile(r"bres|brs|botstuff|related-question-pair|related-searches|related|b_rs|people-also-ask|data-initq|data-q")
MAIN_RE = re.compile(r"main|article|rso|search|center_col|b_results|links|react-layout|mw-search-results|s-search-results|s-main-slot|mw-content-text|"
                     r"bodycontent|content")


def _has(tokens: set, pattern) -> bool:
    return any(pattern.fullmatch(x) for x in tokens)


def links_from_html(html: str, url: str) -> list:
    """The links of a page in the order it shows them, each told apart as a result, an ad, a related search, the site's own navigation,
    or (on a page that isn't a list of results) an ordinary link. By the page's structure, not by its words."""
    if _engine(url) == "youtube":
        return _youtube(html)
    tree = _Tree()
    tree.feed(html)
    return _classify(tree.anchors, url)


def _classify(anchors: list, url: str) -> list:
    engine = _engine(url)
    out, blocks = [], set()
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    for a in anchors:
        href = _absolute(a.attrs["href"], url)
        if urlsplit(href).scheme not in ("http", "https"):
            continue
        up = [n for n in a.up() if n.tag not in ("html", "body", "root")]
        if any(n.attrs.get("aria-hidden") == "true" or "hidden" in n.attrs for n in up):
            continue
        names = [_tokens(n) for n in up]
        heading = next((c for c in _descendants(a) if c.tag in ("h1", "h2", "h3") or c.attrs.get("role") == "heading"), None) or \
            next((n for n in up if n.tag in ("h1", "h2", "h3") or n.attrs.get("role") == "heading"), None)
        title = (heading.words() if heading else a.words()) or a.attrs.get("aria-label", "") or a.attrs.get("title", "")
        if not title:
            continue
        own = (urlsplit(href).hostname or "").removeprefix("www.") == host or bool(engine) and _engine(href) == engine
        main = next((i for i, x in enumerate(names) if _has(x, MAIN_RE)), None)
        block = up[main - 1] if main else None  # the one item of the list this link belongs to
        if any(_has(x, AD_RE) for x in names) or re.search(r"googleadservices\.com|doubleclick\.net|/aclk\b|//sponsored-ads\.|/sspa/click", a.attrs["href"]):
            kind = "ad"
        elif any(_has(x, NAV_RE) for x in names):
            kind = "navigation"
        elif any(_has(x, RELATED_RE) for x in names):
            kind = "related"
        elif engine == "wikipedia":
            kind = "result" if any("mw-search-result-heading" in x for x in names) else "link" if main is not None else "navigation"
        elif engine in ("google", "bing", "duckduckgo", "amazon", "flipkart"):
            kind = "result" if heading is not None and main is not None and (not own or engine in ("amazon", "flipkart")) else \
                "related" if own and re.search(r"[?&](?:q|k)=", href) and main is not None else "navigation"
        else:
            kind = "link"
        if kind == "result":
            if block is not None and id(block) in blocks:
                kind = "link"  # a second link of the same result (its sitelinks, its picture, its price)
            elif block is not None:
                blocks.add(id(block))
        shown = a.attrs.get("data-visible")
        out.append(Link(" ".join(title.split())[:160], href, kind, {"yes": True, "no": False}.get(shown)))
    return out


def _descendants(node: _Node):
    for c in node.children:
        yield c
        yield from _descendants(c)


def _youtube(html: str) -> list:
    """YouTube draws its results with scripts; their order is in the ytInitialData the page carries."""
    out = []
    for m in re.finditer(r'"(videoRenderer|adSlotRenderer|promotedVideoRenderer|searchPyvRenderer)":\{"videoId":"([\w-]{11})".{0,1500}?"title":\{"runs":\[\{"text":"((?:[^"\\]|\\.)*)"'
                         r'|"(adSlotRenderer|promotedSparklesWebRenderer|searchPyvRenderer)":', html):
        if m[4]:
            out.append(Link("Sponsored", "https://www.youtube.com/", "ad"))
            continue
        title = re.sub(r"\\u([0-9a-fA-F]{4})", lambda u: chr(int(u[1], 16)), m[3]).replace('\\"', '"')
        out.append(Link(title, f"https://www.youtube.com/watch?v={m[2]}", "result" if m[1] == "videoRenderer" else "ad"))
    return out


# ---- for the model ---------------------------------------------------------------------------------------------
def note() -> str:
    """At most two short lines about the browser page in play, only when there is one. Titles are other people's words."""
    from jarvis import things
    if not latest():
        return ""
    recent = next(x for x in reversed(_opened) if x.kind != "result" or x is _opened[0])  # the search a result was opened from
    ago = int(time.monotonic() - recent.at)
    what = f'a {recent.engine.title() or "web"} search for "{things._plain(recent.query, 60)}"' if recent.kind == "search" else f"{urlsplit(recent.url).hostname}"
    lines = [f"In {recent.app}, I opened {what} {ago} s ago; its links are read from the page when asked (open_result), never from research_web."]
    if _came_from:
        listing, n = _came_from
        shown = listing.among("result")
        if 0 < n <= len(shown):
            lines.append(f"From it I opened result {n} of {len(shown)}: {things._plain(shown[n - 1].title, 60)}.")
    return "\n".join(lines)


SENSITIVE_RE = re.compile(r"(?:^|[./_-])(?:download|checkout|pay|payment|billing|bank|login|signin|sign-in|logout|unsubscribe|delete|"
                          r"install)(?:[./_?=-]|$)|\.(?:dmg|pkg|zip|exe|msi|apk|iso|tar|gz|rar|7z|mobileconfig|sh|command)(?:$|\?)", re.I)


def needs_yes(url: str) -> bool:
    """Only for a link that downloads something or goes to a payment, login or account step. An ordinary result the user asked to open
    is opened without a question."""
    p = urlsplit(url)
    return p.scheme not in ("http", "https") or bool(SENSITIVE_RE.search(unquote(p.path + ("?" + p.query if p.query else ""))))
