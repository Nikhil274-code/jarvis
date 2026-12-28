"""Spotify / Music playback through their AppleScript interfaces (no Accessibility needed)."""

import json
import time

from jarvis.config import ROOT
from jarvis.tools.registry import app_running, osascript, tool

PLAYERS = ("Spotify", "Music")
COMMANDS = {"play": "play", "pause": "pause", "toggle": "playpause",
            "next": "next track", "previous": "previous track",
            # "play this song from the start" (Spotify's previous only restarts a song a few seconds in)
            "restart": "set player position to 0"}


def _player() -> str | None:
    return next((p for p in PLAYERS if app_running(p)), None)


@tool("media_control", "Play, pause, skip or go back in Spotify or Music.",
      {"action": {"type": "string", "enum": list(COMMANDS)}}, ["action"],
      action=True, confirm=lambda a: {"play": "Play music?", "pause": "Pause the music?",
                                      "toggle": "Play or pause the music?", "next": "Skip to the next song?",
                                      "previous": "Go back a song?", "restart": "Start this song again?"}.get(a["action"], f"{a['action']} the music?"),
      direct=True)
def media_control(action: str) -> str:
    action = {"stop": "pause", "resume": "play", "skip": "next"}.get(action, action)
    if action not in COMMANDS:
        raise ValueError(f"Unknown media action {action!r}; use one of {', '.join(COMMANDS)}")
    player = _player()
    if player is None:
        if action != "play":
            return "No music app is open."
        player = PLAYERS[0]  # nothing open: "play" starts Spotify
    # The app name must be literal for AppleScript to know its commands; it comes from PLAYERS only.
    osascript(f'tell application "{player}" to {COMMANDS[action]}')
    return {"play": f"Playing in {player}.", "pause": "Paused.", "toggle": "Done.",
            "next": "Skipped.", "previous": "Went back a song.", "restart": "From the top."}[action]


def _track_id(player: str) -> str:
    return osascript(f'tell application "{player}" to id of current track')


def _wait_for_change(player: str, before: str, timeout: float = 1.5) -> str:
    """The track id after a skip: Spotify takes ~0.2-0.5 s to change it. The same id after the timeout means the
    skip went nowhere (already at the start of the list)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(0.15)
        now = _track_id(player)
        if now != before:
            return now
    return before


MAX_BACK = 60  # longest playlist walked back through to reach its first song (~0.4 s a song)


@tool("play_song_number", "Play a song by its place in the playlist or album that's playing: 1 = the first song, "
      "'play this playlist from the start' = 1, 'the third song' = 3.",
      {"number": {"type": "integer"}}, ["number"], action=True, confirm=lambda a: f"Play song {a['number']}?",
      direct=True)
def play_song_number(number: int) -> str:
    """Spotify's scripting has no 'play item N of this playlist', so it goes back to the first song one skip at a
    time (until a skip back stays on the same song), then forward. "Play the third song" was a single skip and
    "play this playlist from the start" just pressed play (2026-12-17)."""
    number = int(number)
    if number < 1:
        raise ValueError(f"Song number must be 1 or more, got {number}")
    player = _player()
    if player is None:
        return "No music app is open."
    tell = f'tell application "{player}" to '
    note = ""
    if osascript(tell + "shuffling") == "true":
        osascript(tell + "set shuffling to false")  # with shuffle on there is no first or third song
        note = "Shuffle is off now. "
    current = _track_id(player)
    for _ in range(MAX_BACK):
        osascript(tell + "set player position to 0")  # else "previous" only restarts the song
        osascript(tell + "previous track")
        back = _wait_for_change(player, current)
        if back == current:
            break
        current = back
    else:
        raise RuntimeError(f"Didn't reach the first song after going back {MAX_BACK} songs")
    for n in range(1, number):
        osascript(tell + "next track")
        ahead = _wait_for_change(player, current)
        if ahead == current:
            return f"{note}The list has only {n} songs; playing the last one."
        current = ahead
    osascript(tell + "set player position to 0")
    osascript(tell + "play")
    return note + now_playing()


@tool("now_playing", "The song playing now in Spotify or Music: its name and who sings it. For 'who sings this?', 'what's this song?', 'who is this by?'.", direct=True)
def now_playing() -> str:
    player = _player()
    if player is None:
        return "No music app is open."
    out = osascript(
        f'tell application "{player}"\n'
        'if player state is stopped then return "stopped"\n'
        'return (player state as text) & "|" & name of current track & "|" & artist of current track\n'
        'end tell')
    if out == "stopped":
        return f"Nothing is playing in {player}."
    state, name, artist = out.split("|", 2)
    verb = "Playing" if state == "playing" else "Paused on"
    return f"{verb} {name} by {artist}."


# While Jarvis listens, playing music is turned down: with Spotify on, the noise under the user's voice rose from
# ~0.0006 to 0.015 (speech only 17 dB above it, 30-40 dB normally) and requests were misheard (2026-12-17).
DUCK_TO = 0.2  # share of the player's volume kept while listening
DUCKED_PATH = ROOT / "data" / "ducked.json"  # the volume to restore, kept on disk in case Jarvis stops mid-way


def duck():
    """Turn the playing music down (call on wake). Does nothing when no player is playing."""
    player = _player()
    if player is None or osascript(f'tell application "{player}" to player state as string') != "playing":
        return
    volume = int(osascript(f'tell application "{player}" to sound volume'))
    DUCKED_PATH.write_text(json.dumps({"player": player, "volume": volume}))
    osascript(f'tell application "{player}" to set sound volume to {max(1, round(volume * DUCK_TO))}')


def unduck():
    """Put the music back to the volume duck() saved (call on sleep, and at start-up after a crash)."""
    if not DUCKED_PATH.exists():
        return
    saved = json.loads(DUCKED_PATH.read_text())
    DUCKED_PATH.unlink()
    if saved["player"] in PLAYERS and app_running(saved["player"]):
        osascript(f'tell application "{saved["player"]}" to set sound volume to {int(saved["volume"])}')
