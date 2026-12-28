"""YouTube on the phone (ntfy, jarvis/tools/phone_alert.py): a Sunday-night weekly summary, and the daily report:
every day at 10 PM a notification with what the
user's channel gained that day: subscribers, views, likes and comments (the user, 2026-12-12; replaced alerts at
every 10 subscribers).

"That day" is 10 PM to 10 PM: the totals are noted each night and the report is the difference from the night
before. Subscribers and views come from the channel's public page; likes and comments need the free YouTube Data
API key in data/youtube.json ("api_key"), since YouTube shows them only per video and loads comments late. With
the key, every number comes from the API. The key is never logged or said.

Nothing can be sent while the Mac sleeps, so a report missed at 10 PM goes out within seconds of the next wake
(the user, 2026-12-14).
"""

import json
import re
import threading
import time
import urllib.parse
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta

from jarvis import power
from jarvis.config import ROOT
from jarvis.tools.registry import tool

PATH = ROOT / "data" / "youtube.json"
REPORT_AT = (22, 0)       # 10 PM
API = "https://www.googleapis.com/youtube/v3/"
_lock = threading.Lock()


def _load() -> dict:
    try:
        return json.loads(PATH.read_text())
    except (OSError, ValueError):
        return {}


def _save(state: dict):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(state, indent=1))


def channel_id() -> str:
    return _load().get("channel_id", "")


# "open my channel dashboard": YouTube Studio in the first (personal) Chrome profile (the user, 2026-12-12)
STUDIO_PAGES = {"dashboard": "", "analytics": "/analytics", "content": "/videos", "videos": "/videos",
                "comments": "/comments", "subtitles": "/translations", "monetisation": "/monetization",
                "monetization": "/monetization", "customisation": "/editing", "customization": "/editing"}


def studio_url(page: str = "dashboard") -> str:
    if not channel_id():
        raise LookupError("I don't know your channel yet. Paste me its YouTube Studio link once.")
    return f"https://studio.youtube.com/channel/{channel_id()}{STUDIO_PAGES.get(page, '')}"


def _parse_count(text: str) -> int:
    """'73', '1.2K', '3.4M', '1,234' -> a number."""
    text = text.replace(",", "").strip()
    scale = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(text[-1:].upper(), 1)
    return int(float(text.rstrip("KkMmBb")) * scale)


def _get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read().decode("utf-8", "replace")


def _page_stats(cid: str) -> dict:
    """Subscribers and total views from the public About page."""
    page = _get(f"https://www.youtube.com/channel/{cid}/about")
    # The page comes in more than one layout: "63 subscribers" or "63 subscribers, 54 videos" (2026-12-12).
    subs = re.search(r'"(?:content|accessibilityLabel|simpleText)":"([\d.,]+[KMB]?) subscribers?\b', page) or \
        re.search(r'(?<![\w.])([\d.,]+[KMB]?) subscribers?\b', page)
    views = re.search(r'"viewCountText":"([\d,]+) views?"', page)
    if not subs or not views:
        raise LookupError("YouTube's channel page didn't show the subscriber and view counts.")
    return {"subscribers": _parse_count(subs[1]), "views": _parse_count(views[1])}


def _api(path: str, key: str, **params) -> dict:
    query = urllib.parse.urlencode({**params, "key": key})
    try:
        return json.loads(_get(f"{API}{path}?{query}"))
    except urllib.error.HTTPError as e:
        reason = ""
        try:
            reason = json.loads(e.read().decode())["error"]["message"]
        except Exception:
            pass
        raise RuntimeError(f"The YouTube API refused: {reason or e.code}") from None


def _api_stats(cid: str, key: str) -> dict:
    """Every number from the YouTube Data API: about 3 of the free 10,000 units a day for a channel this size."""
    channel = _api("channels", key, part="statistics,contentDetails", id=cid)["items"][0]
    stats = channel["statistics"]
    uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while True:
        page = _api("playlistItems", key, part="contentDetails", playlistId=uploads, maxResults=50,
                    **({"pageToken": token} if token else {}))
        ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        if not (token := page.get("nextPageToken")):
            break
    likes = comments = 0
    for i in range(0, len(ids), 50):
        for video in _api("videos", key, part="statistics", id=",".join(ids[i:i + 50])).get("items", []):
            likes += int(video["statistics"].get("likeCount", 0))
            comments += int(video["statistics"].get("commentCount", 0))
    return {"subscribers": int(stats.get("subscriberCount", 0)), "views": int(stats.get("viewCount", 0)),
            "likes": likes, "comments": comments, "videos": len(ids)}


def totals() -> dict:
    cid = channel_id()
    if not cid:
        raise LookupError("I don't know your channel yet. Paste me its YouTube Studio link once.")
    key = _load().get("api_key")
    return _api_stats(cid, key) if key else _page_stats(cid)


def _report(now: dict, before: dict | None, late: bool = False) -> str:
    if before is None:
        parts = [f"{now['subscribers']} subscribers", f"{now['views']:,} views"]
        parts += [f"{now[k]:,} {k}" for k in ("likes", "comments") if k in now]
        return "YouTube: " + ", ".join(parts) + " in all. Daily gains start tomorrow."
    # Only what came in since the night before (the user, 2026-12-12).
    def plural(n, word):
        return f"{n:,} {word}{'' if n == 1 else 's'}"
    subs = now["subscribers"] - before["subscribers"]
    parts = [f"{plural(subs, 'new subscriber')}" if subs >= 0 else f"lost {plural(-subs, 'subscriber')}",
             plural(now["views"] - before["views"], "view")]
    parts += [plural(now[k] - before[k], k[:-1]) for k in ("likes", "comments") if k in now and k in before]
    line = f"YouTube {'since your last report' if late else 'today'}: " + ", ".join(parts) + "."  # no dates in it (the user, 2026-12-12)
    if "likes" not in now:
        line += " Likes and comments need the YouTube API key."
    return line


def snapshot(day: date | None = None) -> dict:
    """Notes the totals for that day's report, today's by default (the baseline for the next one)."""
    with _lock:
        now = totals()
        state = _load()
        state.setdefault("snapshots", {})[str(day or date.today())] = {**now, "at": time.time()}
        # A month of nights is plenty.
        state["snapshots"] = dict(sorted(state["snapshots"].items())[-31:])
        _save(state)
        return now


def _previous(state: dict, today: str) -> dict | None:
    earlier = sorted(d for d in state.get("snapshots", {}) if d < today)
    return state["snapshots"][earlier[-1]] if earlier else None


def _report_day(now: datetime) -> date:
    """The latest day whose 10 PM has passed."""
    return now.date() if (now.hour, now.minute) >= REPORT_AT else now.date() - timedelta(days=1)


def _last_reported(state: dict, now: datetime) -> date:
    # Never reported: start with the next 10 PM, not with one from before the channel was set up.
    return date.fromisoformat(state["reported"]) if state.get("reported") else now.date() - timedelta(days=1)


def daily_report(day: date, last: date) -> None:
    """Sends the report for `day`; `last` is the day of the report before it. Several missed nights make one report."""
    from jarvis.tools import phone_alert
    before = _previous(_load(), str(day))
    messages = [_report(snapshot(day), before, late=day != date.today())]
    sunday = day - timedelta(days=(day.weekday() + 1) % 7)
    if sunday > last and (weekly := weekly_report(day)):  # Sunday night: the week too, as its own notification
        messages.append(weekly)
    for message in messages:
        phone_alert.send(message, urgent=False)
    print(f"[youtube] report for {day} sent" + (" with the weekly one" if len(messages) > 1 else ""))


def weekly_report(day: date) -> str | None:
    """What the 7 nights up to `day` gained; None when the daily report already covers the same nights."""
    state = _load()
    snaps = state.get("snapshots", {})
    today = str(day)
    week_ago = str(day - timedelta(days=7))
    earlier = sorted(d for d in snaps if week_ago <= d < today)
    if len(earlier) < 2 or today not in snaps:
        return None
    base, now = snaps[earlier[0]], snaps[today]

    def plural(n, word):
        return f"{n:,} {word}{'' if n == 1 else 's'}"
    subs = now["subscribers"] - base["subscribers"]
    parts = [plural(subs, "new subscriber") if subs >= 0 else f"lost {plural(-subs, 'subscriber')}",
             plural(now["views"] - base["views"], "view")]
    parts += [plural(now[k] - base[k], k[:-1]) for k in ("likes", "comments") if k in now and k in base]
    label = "this week" if earlier[0] == week_ago else f"since {datetime.fromisoformat(earlier[0]):%A}"
    line = f"YouTube {label}: " + ", ".join(parts) + "."
    return line


@tool("youtube_today", "The user's YouTube channel today: subscribers, views, likes and comments gained since last "
                       "night's report. For 'how's my channel doing', 'youtube stats today'.", direct=True)
def youtube_today() -> str:
    state = _load()
    before = _previous(state, str(date.today())) or state.get("snapshots", {}).get(str(date.today()))
    with _lock:
        now = totals()
    return _report(now, before)


@tool("youtube_subscribers", "How many subscribers the user's YouTube channel has.", direct=True)
def youtube_subscribers() -> str:
    return f"{totals()['subscribers']} subscribers."


@tool("stop_youtube_alerts", "Stop the nightly YouTube report.", direct=True)
def stop_youtube_alerts() -> str:
    with _lock:
        state = _load()
        state["report"] = False
        _save(state)
    return "Stopped."


@tool("start_youtube_report", "Turn the nightly 10 PM YouTube report back on.", direct=True)
def start_youtube_report() -> str:
    with _lock:
        state = _load()
        state["report"] = True
        # Nights it was off aren't missed reports.
        state["reported"] = max(state.get("reported", ""), str(date.today() - timedelta(days=1)))
        _save(state)
    return "On. Every night at 10."


def _retry_after(e: Exception) -> int:
    """Seconds: soon if the network isn't up yet (just woken), later if YouTube refused or its page changed."""
    offline = isinstance(e, OSError) and not isinstance(e, urllib.error.HTTPError)
    return 15 if offline else 5 * 60


def _send_due_report() -> None:
    now = datetime.now()
    state = _load()
    day, last = _report_day(now), _last_reported(state, now)
    # "cloud": sent by GitHub at 10 PM whether or not the Mac is awake (cloud/youtube-report); not here as well.
    if not state.get("report", True) or state.get("sent_by") == "cloud" or day <= last:
        return
    daily_report(day, last)
    with _lock:
        state = _load()
        state["reported"] = str(day)
        _save(state)


def start():
    def loop():
        if channel_id() and not _load().get("snapshots"):
            try:
                snapshot()  # a baseline now, so the first report has something to compare against
            except Exception as e:
                print(f"[youtube] baseline failed: {type(e).__name__}: {e}")
        next_report = 0.0
        while True:
            if channel_id() and time.time() >= next_report:
                try:
                    _send_due_report()
                except Exception as e:  # offline or YouTube changed: say why in the log, then try again
                    print(f"[youtube] daily report failed: {type(e).__name__}: {e}")
                    next_report = time.time() + _retry_after(e)
            soon = next_report - time.time()  # a wake from sleep ends the wait too: a missed report goes out then
            power.pause(min(60, soon) if soon > 0 else 60)
    threading.Thread(target=loop, name="youtube-report", daemon=True).start()
