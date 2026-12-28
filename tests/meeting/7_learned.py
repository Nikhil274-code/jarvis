"""Learned lessons: a private link kept; forgetting the newest one does not bring back the one it replaced."""
from pretend import *
from jarvis import learned, taught, experience, corrections
T = Path(tempfile.mkdtemp())
learned.PATH, taught.PATH, corrections.PATH, experience.FOLDER = T/"learned.jsonl", T/"taught.jsonl", T/"corrections.jsonl", T/"learning"
learned.record("Open my shared sheet.", "open_url", {"url":"https://docs.example/d/1AbCSecretId/edit"}, "verified")
learned.record("Join the call.", "open_url", {"url":"https://meet.example/abc-defg-hij"}, "verified")
print("kept links:", [e["args"] for e in learned.load()])
learned.record("Open the music one.", "open_app", {"name":"Spotify"}, "verified")
learned.record("Open the music one.", "open_app", {"name":"Music"}, "verified")
print("before:", [(e["args"], e.get("off")) for e in map(__import__("json").loads, learned.PATH.read_text().splitlines()) if "music" in e["said"]])
print(taught.forget_last())
print("in use after:", [e["args"] for e in learned.load() if "music" in e["said"]])
print("links in the learning folder:", [l for p in experience.FOLDER.glob("*.jsonl") for l in p.read_text().splitlines() if "example/" in l] if experience.FOLDER.exists() else "none")
