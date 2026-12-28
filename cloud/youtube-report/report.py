"""The nightly YouTube report, run by GitHub at 10 PM India time so it arrives with the laptop closed (the user,
2026-12-14). The same numbers and words as jarvis/tools/youtube_subs.py; standard library only.

Needs CHANNEL_ID and NTFY_TOPIC; YOUTUBE_API_KEY (optional) adds likes and comments. Each night's totals are kept in
state.json, which the workflow commits. --dry-run prints the report without sending or saving it.
"""

import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

INDIA = timezone(timedelta(hours=5, minutes=30))
STATE = Path(__file__).with_name("state.json")
REPORT_HOUR = 22
API = "https://www.googleapis.com/youtube/v3/"


def get(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9",
                                                   "Cookie": "SOCS=CAI"})  # no consent page in place of the channel
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read().decode("utf-8", "replace")


def count(text: str) -> int:
    scale = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(text[-1:].upper(), 1)
    return round(float(text.replace(",", "").rstrip("KkMmBb")) * scale)


def page_totals(channel: str) -> dict:
    page = get(f"https://www.youtube.com/channel/{channel}/about")
    subs = re.search(r'"(?:content|accessibilityLabel|simpleText)":"([\d.,]+[KMB]?) subscribers?\b', page) or \
        re.search(r"(?<![\w.])([\d.,]+[KMB]?) subscribers?\b", page)
    views = re.search(r'"viewCountText":"([\d,]+) views?"', page)
    if not subs or not views:
        raise LookupError("YouTube's channel page didn't show the subscriber and view counts.")
    return {"subscribers": count(subs[1]), "views": count(views[1])}


def api_totals(channel: str, key: str) -> dict:
    def api(path, **params):
        return json.loads(get(f"{API}{path}?{urllib.parse.urlencode({**params, 'key': key})}"))
    found = api("channels", part="statistics,contentDetails", id=channel)["items"][0]
    ids, token = [], None
    while True:
        page = api("playlistItems", part="contentDetails", maxResults=50,
                   playlistId=found["contentDetails"]["relatedPlaylists"]["uploads"], **({"pageToken": token} if token else {}))
        ids += [i["contentDetails"]["videoId"] for i in page.get("items", [])]
        if not (token := page.get("nextPageToken")):
            break
    likes = comments = 0
    for i in range(0, len(ids), 50):
        for video in api("videos", part="statistics", id=",".join(ids[i:i + 50])).get("items", []):
            likes += int(video["statistics"].get("likeCount", 0))
            comments += int(video["statistics"].get("commentCount", 0))
    stats = found["statistics"]
    return {"subscribers": int(stats.get("subscriberCount", 0)), "views": int(stats["viewCount"]), "likes": likes, "comments": comments}


def gains(now: dict, before: dict) -> str:
    def plural(n, word):
        return f"{n:,} {word}{'' if n == 1 else 's'}"
    subs = now["subscribers"] - before["subscribers"]
    parts = [plural(subs, "new subscriber") if subs >= 0 else f"lost {plural(-subs, 'subscriber')}",
             plural(now["views"] - before["views"], "view")]
    parts += [plural(now[k] - before[k], k[:-1]) for k in ("likes", "comments") if k in now and k in before]
    return ", ".join(parts) + "."


def messages(nights: dict, day: str, now: dict) -> list[str]:
    earlier = sorted(d for d in nights if d < day)
    if not earlier:
        return [f"YouTube: {now['subscribers']} subscribers, {now['views']:,} views in all. Daily gains start tomorrow."]
    yesterday = str(datetime.fromisoformat(day).date() - timedelta(days=1))
    out = [f"YouTube {'today' if earlier[-1] == yesterday else 'since your last report'}: " + gains(now, nights[earlier[-1]])]
    week_ago = str(datetime.fromisoformat(day).date() - timedelta(days=7))
    week = [d for d in earlier if d >= week_ago]
    if datetime.fromisoformat(day).weekday() == 6 and len(week) > 1:  # with one night it would repeat the daily one
        label = "this week" if week[0] == week_ago else f"since {datetime.fromisoformat(week[0]):%A}"
        out.append(f"YouTube {label}: " + gains(now, nights[week[0]]))
    return out


def main():
    dry = "--dry-run" in sys.argv
    start = datetime.now(INDIA)
    # GitHub starts jobs late, so this one starts early and waits. One starting after midnight is still last night's.
    day = str((start - timedelta(hours=6)).date())
    nights = json.loads(STATE.read_text()) if STATE.exists() else {}
    if not dry:
        if day in nights:
            print("already sent tonight")
            return
        ten = datetime.fromisoformat(day).replace(hour=REPORT_HOUR, tzinfo=INDIA)
        time.sleep(max(0, (ten - start).total_seconds()))
    channel, key = os.environ["CHANNEL_ID"], os.environ.get("YOUTUBE_API_KEY")
    now = api_totals(channel, key) if key else page_totals(channel)
    for text in messages(nights, day, now):
        if dry:
            print("would send:", text)
            continue
        request = urllib.request.Request(f"https://ntfy.sh/{os.environ['NTFY_TOPIC']}", data=text.encode(), method="POST",
                                         headers={"Title": "Jarvis"})
        urllib.request.urlopen(request, timeout=20).close()
    if not dry:
        nights[day] = now
        STATE.write_text(json.dumps(dict(sorted(nights.items())[-31:]), indent=1) + "\n")
        print("sent")


if __name__ == "__main__":
    main()
