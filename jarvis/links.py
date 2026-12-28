"""Links the model made up. Asked for "the JBL one in Chrome" it wrote a Flipkart address ending in XXXXXXXXXX, though the
real link was in the list. A model can know a site's address ("github.com/trending") but not a page's id, so a link whose
id was never in anything Jarvis was told or found is invented, and isn't opened."""

import re
from urllib.parse import unquote, urlparse

URL_TOOLS = {"open_url": "", "open_chrome_profile": "Google Chrome", "research_web": ""}  # tool -> browser it means
PLACEHOLDER_RE = re.compile(r"x{4,}|example|(?:your|some|video|product|item|page|article)[-_]?(?:id|link|url|name)|placeholder|1234\d*", re.I)


def _ids(url: str) -> list[str]:
    """The parts of a link nobody can guess: letters and digits mixed, or long numbers."""
    parsed = urlparse(url)
    words = re.findall(r"[A-Za-z0-9]+", unquote(f"{parsed.path} {parsed.query}"))
    return [w for w in words if len(w) >= 6 and any(c.isdigit() for c in w)]


def invented(url: str, known: str) -> bool:
    """known: everything said, found or remembered so far."""
    if not url or url in known:
        return False
    parsed = urlparse(url if "://" in url else "https://" + url)
    parts = [p for p in re.split(r"[/&=?]", unquote(f"{parsed.path}/{parsed.query}")) if p]
    if any(PLACEHOLDER_RE.fullmatch(p) and p.lower() not in known.lower() for p in parts):
        return True
    return any(i.lower() not in known.lower() for i in _ids(url if "://" in url else "https://" + url))


def browser_named(request: str) -> str:
    """The browser the user asked for in so many words, else "" (Safari)."""
    said = request.lower()
    return next((name for word, name in (("chrome", "Google Chrome"), ("firefox", "Firefox"), ("brave", "Brave Browser")) if word in said.split() or f"{word}." in said), "")


def front_page(url: str) -> str:
    """The site's name ("ndtv") when the link is only its front page, else ""."""
    parsed = urlparse(url if "://" in url else "https://" + url)
    host = (parsed.hostname or "").removeprefix("www.")
    if parsed.path.strip("/") or parsed.query or not host.count("."):
        return ""
    return host.split(".")[-3 if host.endswith((".co.in", ".co.uk")) and host.count(".") > 1 else -2]


def listed_for(url: str, request: str) -> str | None:
    """The id of the listed thing a made-up link stood for: the one from that site, or the one the request names."""
    from jarvis import things
    if not things.live():
        return None
    latest = things.live()[0]
    host = (urlparse(url if "://" in url else "https://" + url).hostname or "").removeprefix("www.")
    site = host.split(".")[-2] if host.count(".") else host
    said = set(re.findall(r"[a-z0-9]{3,}", request.lower()))
    same = [(n, t) for n, t in enumerate(latest["found"], 1)
            if site and site in re.sub(r"\W", "", f"{urlparse(t.url).hostname or ''} {t.detail}".lower())]
    if len(same) != 1:  # several from that site, or none: the title has to settle it
        pool = same or list(enumerate(latest["found"], 1))
        scores = sorted(((len(said & set(re.findall(r"[a-z0-9]{3,}", t.title.lower()))), n) for n, t in pool), reverse=True)
        if not scores[0][0] or (len(scores) > 1 and scores[1][0] == scores[0][0]):
            return None
        return f"{latest['id']}{scores[0][1]}"
    return f"{latest['id']}{same[0][0]}"
