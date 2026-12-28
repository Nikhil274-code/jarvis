"""Alerts on the user's phone through ntfy (the user, 2026-12-12): free, no account, no phone number. Jarvis posts to
a private topic on ntfy.sh; the ntfy app on the phone, subscribed to that topic, shows it as an urgent notification.
"Call me" / "alert me" sends one, and a rule can too ("when the battery drops below 10, call me").

The topic name is the only secret: anyone who knows it can read the alerts and send to it. It's made once at random
and kept in data/ntfy.json. Alerts pass through ntfy.sh, so keep them short and not sensitive.
"""

import json
import secrets
import urllib.request

from jarvis.config import ROOT
from jarvis.tools.registry import tool

SETTINGS_FILE = ROOT / "data" / "ntfy.json"
SERVER = "https://ntfy.sh"
MAX_CHARS = 300


def topic() -> str:
    try:
        return json.loads(SETTINGS_FILE.read_text())["topic"]
    except (FileNotFoundError, ValueError, KeyError):
        name = "jarvis-" + secrets.token_hex(8)
        SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SETTINGS_FILE.write_text(json.dumps({"topic": name}, indent=1))
        return name


def send(message: str, urgent: bool = True) -> None:
    body = message.strip()[:MAX_CHARS].encode()
    request = urllib.request.Request(f"{SERVER}/{topic()}", data=body, method="POST", headers={
        "Title": "Jarvis", "Priority": "urgent" if urgent else "default", "Tags": "rotating_light"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        if reply.status != 200:
            raise RuntimeError(f"ntfy answered {reply.status}")


@tool("alert_me", "Alert the user on their phone with an urgent notification (through the ntfy app): 'call me', "
                  "'alert me', 'ping my phone saying the download finished'. Also what a rule does when it says call "
                  "me. message: what the alert says; empty for a plain alert.",
      {"message": {"type": "string"}}, [], direct=True)
def alert_me(message: str = "") -> str:
    send(message or "Jarvis needs you.")
    print("[alert] sent to the phone")  # never the text
    return "Sent an alert to your phone."


@tool("phone_control_on", "Turn on controlling Jarvis by typing on the phone: 'how do I control you from my phone', "
                          "'set up phone control'.", direct=True)
def phone_control_on() -> str:
    from jarvis import phone_remote
    name = phone_remote.topic() or phone_remote.turn_on()
    request = urllib.request.Request(f"{SERVER}/{topic()}", data=(
        f"Control me from here: open {SERVER}/{name} and type what you want. In the ntfy app, subscribe to {name} to "
        "get my replies. Keep the name private: anyone who has it can control me.").encode(), method="POST",
        headers={"Title": "Jarvis phone control", "Click": f"{SERVER}/{name}"})
    urllib.request.urlopen(request, timeout=10).close()
    return "Phone control is on. I've sent the link to your phone."


@tool("phone_control_off", "Turn off controlling Jarvis from the phone.", direct=True)
def phone_control_off() -> str:
    from jarvis import phone_remote
    phone_remote.turn_off()
    return "Phone control is off."


@tool("phone_alert_setup", "How to get Jarvis's phone alerts: 'how do I set up phone alerts', 'what's my alert "
                           "topic'.", direct=True)
def phone_alert_setup() -> str:
    return (f"Install the free ntfy app on your phone, tap plus, and subscribe to the topic {topic()} on ntfy.sh. "
            "Then say call me to test it.")
