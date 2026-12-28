"""What was shown, as data. A demonstration is a plain dict (it goes to the player's process and, only when saved, to disk):

    {"version", "app": {"name", "bundle"}, "windows": [...], "events": [...], "seconds"}

An event is a dict with "t" (seconds from the start), "k" and, by kind:
    move  x y (from the window's top left corner, in points), cx cy (how far the hand moved: a game that locks the pointer reads only that)
    down/up  b (0 left, 1 right, 2 other) n (1 click, 2 double...) x y; a: the control under it; v: its picture, when it has no name
    key/keyup  c (key code) s (what it types) r (the keyboard repeating a held key) u (a letter a program put in: typed as it is, whatever the key)
    scroll  dx dy x y
    app   from here on another app is in front (only when several apps were asked for)
    you   something private was typed here; it was not recorded, and the user does it themselves
    fill  text s is typed here, another one each round (only in what the player gets, never in a recording); name: what it is
"w" is the window it belongs to, an index into "windows".
"""

import re

VERSION = 1
PRESS, RELEASE = {"down", "key"}, {"up", "keyup"}
SHIFT, CTRL, OPTION, CMD, FN = {56, 60}, {59, 62}, {58, 61}, {55, 54}, {63}
MODIFIERS = SHIFT | CTRL | OPTION | CMD | FN
RETURN = {36, 76}
NAMES = {36: "return", 76: "enter", 48: "tab", 49: "space", 51: "delete", 117: "forward delete", 53: "escape", 123: "left arrow", 124: "right arrow",
         125: "down arrow", 126: "up arrow", 116: "page up", 121: "page down", 115: "home", 119: "end", 122: "F1", 120: "F2", 99: "F3", 118: "F4",
         96: "F5", 97: "F6", 98: "F7", 100: "F8", 101: "F9", 109: "F10", 103: "F11", 111: "F12",
         56: "shift", 60: "shift", 59: "control", 62: "control", 58: "option", 61: "option", 55: "command", 54: "command", 63: "fn"}
LETTERS = {0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v", 11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y", 17: "t",
           18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5", 24: "=", 25: "9", 26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "o", 32: "u", 33: "[",
           34: "i", 35: "p", 37: "l", 38: "j", 39: "'", 40: "k", 41: ";", 42: "\\", 43: ",", 44: "/", 45: "n", 46: "m", 47: ".", 50: "`"}
CLOSE = 1.5       # points: how far a shrunk mouse path may be from the one shown, at the same moment
HOLD = 0.6        # a key or button down this long is held, not pressed
JOINT = 0.5       # most time put between two rounds when nothing was said about it


def key_id(e: dict):
    """What is down: a key code, or a mouse button as "b0"."""
    return f"b{e['b']}" if e["k"] in ("down", "up") else e["c"]


def shrink(events: list[dict], close: float = CLOSE) -> list[dict]:
    """Drops mouse positions that the ones around them already imply, at the same moment. The presses and their places all stay."""
    out, run = [], []

    def flush():
        if len(run) > 2:
            keep, stack = {0, len(run) - 1}, [(0, len(run) - 1)]
            while stack:
                a, b = stack.pop()
                p, q = run[a], run[b]
                worst, at = close, None
                span = (q["t"] - p["t"]) or 1e-9
                for i in range(a + 1, b):
                    share = (run[i]["t"] - p["t"]) / span
                    off = max(abs(run[i][f] - (p[f] + (q[f] - p[f]) * share)) for f in ("x", "y", "cx", "cy"))
                    if off > worst:
                        worst, at = off, i
                if at is not None:
                    keep.add(at)
                    stack += [(a, at), (at, b)]
            out.extend(run[i] for i in sorted(keep))
        else:
            out.extend(run)
        run.clear()

    for e in events:
        if e["k"] == "move" and (not run or run[-1]["w"] == e["w"]):
            run.append(e)
        else:
            flush()
            (run if e["k"] == "move" else out).append(e)
    flush()
    return out


def tidy(events: list[dict]) -> list[dict]:
    """In order, every press with its release and the reverse, no waiting before the first or after the last thing done."""
    events = sorted((dict(e) for e in events), key=lambda e: e["t"])
    out, held = [], {}
    for e in events:
        if e["k"] in PRESS:
            if key_id(e) in held and not e.get("r"):
                continue
            if e.get("r") and key_id(e) not in held:
                continue
            held[key_id(e)] = e
        elif e["k"] in RELEASE:
            if key_id(e) not in held:  # it was already down when the watching began
                continue
            held.pop(key_id(e))
        out.append(e)
    # Still down at the end: "command" held while reaching for the microphone is no step of its own.
    last = out[-1]["t"] if out else 0
    for id, e in list(held.items()):
        if e["k"] == "key" and e["c"] in MODIFIERS and not any(o["t"] > e["t"] and o["k"] in PRESS for o in out):
            out.remove(e)
        else:
            out.append({**{k: v for k, v in e.items() if k not in ("r", "a", "v")}, "k": "up" if e["k"] == "down" else "keyup", "t": last})
    done = [i for i, e in enumerate(out) if e["k"] != "move"]
    if not done:  # only the mouse was moved: then that is what was shown
        done = [0, len(out) - 1] if out else []
    if not done:
        return []
    # The way to the first click belongs to it (a game may need it); wandering off after the last one doesn't.
    first = done[0]
    while first > 0 and out[done[0]]["t"] - out[first - 1]["t"] < 1.0:
        first -= 1
    out = out[first:done[-1] + 1]
    start = out[0]["t"]
    for e in out:
        e["t"] = round(e["t"] - start, 5)
    return out


def spans(events: list[dict]) -> list[tuple[int, int]]:
    """The smallest pieces that can be left out or stopped between: from nothing held to nothing held. (start, end), end not included."""
    out, held, start = [], set(), 0
    for i, e in enumerate(events):
        if e["k"] in PRESS:
            held.add(key_id(e))
        elif e["k"] in RELEASE:
            held.discard(key_id(e))
        if not held and e["k"] != "move":
            out.append((start, i + 1))
            start = i + 1
    if start < len(events):
        out.append((start, len(events)))
    return out


def _kind(events: list[dict]) -> dict:
    pressed = [e for e in events if e["k"] in PRESS and not e.get("r")]
    if not pressed:
        special = next((e for e in events if e["k"] in ("scroll", "app", "you", "fill")), None)
        return {"do": special["k"] if special else "move", "e": special or events[-1]}
    if mouse := next((e for e in pressed if e["k"] == "down"), None):
        up = next((e for e in reversed(events) if e["k"] == "up"), mouse)
        mods = [e["c"] for e in pressed if e["k"] == "key"]
        far = max((max(abs(e["x"] - mouse["x"]), abs(e["y"] - mouse["y"])) for e in events if e["k"] == "move" and e["t"] > mouse["t"]), default=0)
        do = "drag" if far > 4 else "hold" if up["t"] - mouse["t"] >= HOLD else "click"
        return {"do": do, "e": mouse, "mods": mods, "n": mouse.get("n", 1), "seconds": up["t"] - mouse["t"]}
    plain = [e for e in pressed if e["c"] not in MODIFIERS]
    mods = [e["c"] for e in pressed if e["c"] in MODIFIERS]
    seconds = events[-1]["t"] - pressed[0]["t"]
    if plain and not set(mods) & (CTRL | CMD | OPTION | FN) and all(len(e.get("s", "")) == 1 and e["s"].isprintable() for e in plain) and seconds < HOLD * max(1, len(plain)):
        return {"do": "type", "e": plain[0], "text": "".join(e["s"] for e in plain)}
    return {"do": "keys" if seconds < HOLD or set(mods) & CMD else "holdkeys", "e": (plain or pressed)[0], "keys": [e["c"] for e in pressed], "seconds": seconds}


def steps(events: list[dict]) -> list[dict]:
    """The steps a person would count: a double click is one, a word typed is one. Each knows its events: "from", "to"."""
    out = []
    for a, b in spans(events):
        step = {**_kind(events[a:b]), "from": a, "to": b}
        before = out[-1] if out else None
        same = before and all(before["e"].get(k) == step["e"].get(k) for k in ("o", "var"))   # what were two steps once stays two
        if before and before["do"] == step["do"] == "type" and same and events[a]["t"] - events[before["to"] - 1]["t"] < 2:
            before["text"] += step["text"]
            before["to"] = b
        elif before and before["do"] == step["do"] == "click" and step["n"] == before["n"] + 1 and before["e"]["b"] == step["e"]["b"]:
            before.update(n=step["n"], to=b)
        elif before and before["do"] == step["do"] == "scroll" and before["e"]["w"] == step["e"]["w"] and events[a]["t"] - events[before["to"] - 1]["t"] < 0.5:
            before["to"] = b
        elif step["do"] == "move" and before and out[-1]["do"] == "move":
            before["to"] = b
        else:
            out.append(step)
    return out


def key_words(codes) -> str:
    names = [NAMES.get(c) or LETTERS.get(c, "a key").upper() for c in sorted(dict.fromkeys(codes), key=lambda c: c not in MODIFIERS)]
    return " ".join(dict.fromkeys(names))


def words(step: dict, demo: dict) -> str:
    e, do = step["e"], step["do"]
    if do == "type":
        return f"type \u201c{step['text']}\u201d"
    if do in ("keys", "holdkeys"):
        return f"press {key_words(step['keys'])}" if do == "keys" else f"hold {key_words(step['keys'])} for {step['seconds']:.1f} seconds"
    if do == "app":
        return f"go to {demo['windows'][e['w']]['app']}"
    if do == "scroll":
        return f"scroll {'down' if sum(x.get('dy', 0) for x in demo['events'][step['from']:step['to']] if x['k'] == 'scroll') < 0 else 'up'}"
    if do == "fill":
        return f"type the {e['name']}"
    if do == "you":
        return "you fill in something private"
    if do == "move":
        return "move the mouse"
    label = (e.get("a") or {}).get("label") or ""
    what = f"{label}" if label else "a spot" + (f" in {demo['windows'][e['w']]['app']}" if len({w['app'] for w in demo['windows']}) > 1 else "")
    how = {"click": {1: "click", 2: "double click"}.get(step["n"], f"click {step['n']} times on"), "drag": "drag from", "hold": f"hold the mouse for {step['seconds']:.1f} seconds on"}[do]
    if e["b"] == 1:
        how = how.replace("click", "right click")
    return (f"hold {key_words(step['mods'])} and " if step.get("mods") else "") + f"{how} {what}"


def describe(demo: dict, most: int = 12) -> str:
    said = []
    for s in steps(demo["events"]):
        w = words(s, demo)
        if said and said[-1][0] == w:
            said[-1][1] += 1
        elif s["do"] != "move":
            said.append([w, 1])
    if not said:
        return "move the mouse"
    parts = [w + (f", {n} times" if n > 1 else "") for w, n in said]
    return "; ".join(parts[:most]) + (f"; and {len(parts) - most} more" if len(parts) > most else "")


# ---- what must not simply be repeated ----------------------------------------------------------------------------
# The button's own words. YOURS is never pressed by a replay: it waits while the user does it. ASK needs a yes that names it and how often.
YOURS_RE = re.compile(r"\b(?:pay|buy|purchase|checkout|check out|place (?:the |your )?order|order now|transfer|send money|donate|bid|trade|sell|wire|"
                      r"erase|empty (?:the )?(?:trash|bin)|delete (?:permanently|forever|immediately|account)|permanently|factory reset|reset all|"
                      r"password|passcode|log ?in|sign ?in|verify|authenticate|unlock|disable|turn off (?:firewall|filevault|protection))\b", re.I)
ASK_RE = re.compile(r"\b(?:send|delete|order|sign|allow|approve|remove|confirm|submit|publish|install|uninstall|discard|share|post|upload|subscribe|"
                    r"unsubscribe|reply|forward|move to (?:trash|bin)|accept|agree|call|invite|tweet|merge|deploy|book|reserve|format|overwrite|replace all)\b", re.I)
YOURS_APPS = {"com.apple.systempreferences", "com.apple.keychainaccess", "com.apple.Passwords", "com.1password.1password", "com.apple.DiskUtility",
              "com.apple.SecurityAgent", "com.apple.LocalAuthentication.UIAgent", "com.bitwarden.desktop", "com.apple.PassKit.PaymentAuthorizationUIExtension"}
GAMES = {"com.roblox.RobloxPlayer"}   # where clicks made by a program can cost the user their account; more in config.yaml, demonstrations: not_in
CHAT_APPS = {"com.apple.MobileSMS", "net.whatsapp.WhatsApp", "com.tinyspeck.slackmacgap", "com.hnc.Discord", "ru.keepcoder.Telegram", "org.telegram.desktop",
             "com.microsoft.teams2", "org.whispersystems.signal-desktop", "com.facebook.archon"}
SHELLS = {"com.apple.Terminal", "com.googlecode.iterm2", "dev.warp.Warp-Stable", "com.mitchellh.ghostty", "net.kovidgoyal.kitty", "org.alacritty"}
PRIVATE_RE = re.compile(r"\b(?:password|passcode|passphrase|one[- ]time|otp|2fa|two[- ]factor|verification code|security code|auth(?:entication|enticator)? code|"
                        r"cvv|cvc|card number|pin|ssn|social security|aadhaar|account number|secret|api key|recovery (?:code|key|phrase))\b", re.I)


def danger(step: dict, demo: dict) -> str:
    """"" | "ask" | "yours"."""
    e = step["e"]
    where = demo["windows"][e["w"]] if demo["windows"] else {}
    bundle = where.get("bundle", "")
    if step["do"] == "you" or bundle in YOURS_APPS:
        return "yours"
    if step["do"] in ("click", "drag", "hold"):
        label = (e.get("a") or {}).get("label") or e.get("says") or ""   # says: what can be read on a thing without a name
        if not label and bundle in CHAT_APPS:
            return "ask"  # an unnamed button there may well be the one that sends
        return "yours" if YOURS_RE.search(label) else "ask" if ASK_RE.search(label) else ""
    codes = set(step.get("keys") or [])
    if codes & RETURN and (bundle in CHAT_APPS or bundle in SHELLS):
        return "ask"  # sends the message, runs the command
    if step["do"] == "keys" and codes & CMD:
        if codes & {51, 117} and bundle == "com.apple.finder":
            return "yours" if codes & (OPTION | SHIFT) else "ask"
        if bundle == "com.apple.mail" and (2 in codes and codes & SHIFT or codes & RETURN):
            return "ask"
        if codes & RETURN:
            return "ask"  # sends in most apps that have it
    return ""


def dangers(demo: dict) -> list[tuple[int, str, str]]:
    """(which step, "ask" or "yours", its words)."""
    return [(i, d, words(s, demo)) for i, s in enumerate(steps(demo["events"])) if (d := danger(s, demo))]


def hide_cards(events: list[dict]) -> list[dict]:
    """A card number typed into a field with no name: 13 to 19 digits that add up like one. Taken out like any private field."""
    keys = [i for i, e in enumerate(events) if e["k"] == "key" and not e.get("r") and e.get("s", "").strip()]
    text = "".join(events[i]["s"][0] if events[i]["s"][0].isdigit() else "x" for i in keys)
    drop = {}
    for m in re.finditer(r"\d{13,19}", text):
        digits = [int(d) for d in reversed(m[0])]
        if sum(d if n % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2) for n, d in enumerate(digits)) % 10 == 0:
            a, b = keys[m.start()], keys[m.end() - 1]
            drop.update({i: i == a for i in range(a, b + 1) if events[i]["k"] in ("key", "keyup")})
    out = []
    for i, e in enumerate(events):
        if i not in drop:
            out.append(e)
        elif drop[i]:
            out.append({"t": e["t"], "k": "you", "w": e["w"]})
    return out


def joint(events: list[dict]) -> float:
    """The time between the last thing of one round and the first of the next, when nothing was said about it: the shortest the user left
    between two of their own steps. None at all would press a single shown click thousands of times a minute."""
    at = [events[a:b] for a, b in spans(events)]
    begins = [next((e["t"] for e in s if e["k"] != "move"), None) for s in at]
    ends = [s[-1]["t"] for s in at]
    gaps = [b - a for a, b in zip(ends, begins[1:]) if b is not None and b > a]
    lead = next((e["t"] for e in events if e["k"] != "move"), 0.0)
    return max(0.0, min(min(gaps, default=JOINT), JOINT) - lead)
