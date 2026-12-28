"""Teach Jarvis how the user may talk to each app installed on this Mac.

For every installed app that Jarvis has tools for (WhatsApp, Spotify, Chrome, VS Code...), and every app whose menus
Jarvis has read (data/app_menus/, jarvis/app_menus.py), Gemma writes the different ways a person might ask for each
action. Code keeps only phrasings that carry the action's details (a name, the message), and saves them with the
action in data/app_examples.jsonl, which Jarvis shows the model as examples (jarvis/app_examples.py).

    .venv/bin/python scripts/learn_apps.py            # write the examples
    .venv/bin/python scripts/learn_apps.py --test     # also write a separate test set with other names and words
"""

import glob
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PER_ACTION = 12
# (app, tool, arguments, what it does, arguments for the test set: other names and words, so a test phrasing can't
# match an example word for word)
ACTIONS = [
    ("WhatsApp", "open_chat", {"name": "Kabir"}, "open the WhatsApp chat with Kabir", {"name": "Advik"}),
    ("WhatsApp", "message_chat", {"name": "Kabir", "message": "I'll be late", "send": True},
     "send Kabir the WhatsApp message \"I'll be late\"", {"name": "Vivaan", "message": "see you at 8", "send": True}),
    ("WhatsApp", "message_chat", {"name": "Kabir", "message": "are you coming", "send": False},
     "type \"are you coming\" in Kabir's WhatsApp chat without sending it", {"name": "Mom", "message": "call me back", "send": False}),
    ("WhatsApp", "type_chat_message", {"message": "on my way"}, "type \"on my way\" into the open WhatsApp chat's message box",
     {"message": "running late"}),
    ("WhatsApp", "send_chat_message", {}, "send the message that's already typed in the open WhatsApp chat", {}),
    ("WhatsApp", "clear_chat_message", {}, "clear the unsent text in the WhatsApp message box", {}),
    ("WhatsApp", "delete_sent_message", {}, "delete for everyone the WhatsApp message Jarvis just sent", {}),
    ("WhatsApp", "call_chat", {"name": "Kabir"}, "start a WhatsApp voice call with Kabir", {"name": "Vivaan"}),
    ("WhatsApp", "call_chat", {"name": "Kabir", "video": True}, "start a WhatsApp video call with Kabir",
     {"name": "Advik", "video": True}),
    ("WhatsApp", "catch_up_chat", {"name": "Kabir"}, "read out the latest WhatsApp messages from Kabir", {"name": "Mom"}),
    ("WhatsApp", "check_whatsapp", {}, "check which WhatsApp chats have unread messages", {}),
    ("WhatsApp", "send_file_chat", {"name": "Kabir", "about": "resume"}, "send Kabir the resume file on WhatsApp",
     {"name": "Vivaan", "about": "invoice"}),
    ("Spotify", "media_control", {"action": "pause"}, "pause the music", {"action": "pause"}),
    ("Spotify", "media_control", {"action": "play"}, "play or resume the music", {"action": "play"}),
    ("Spotify", "media_control", {"action": "next"}, "skip to the next song", {"action": "next"}),
    ("Spotify", "media_control", {"action": "previous"}, "go back to the previous song", {"action": "previous"}),
    ("Spotify", "now_playing", {}, "say which song is playing", {}),
    ("Calendar", "get_events", {"day": "tomorrow"}, "say what's on the calendar tomorrow", {"day": "Friday"}),
    ("Calendar", "add_event", {"title": "dentist", "day": "Monday", "time": "5 PM"},
     "add a dentist appointment to the calendar on Monday at 5 PM", {"title": "team sync", "day": "Thursday", "time": "11 AM"}),
    ("Reminders", "set_reminder", {"title": "pay the electricity bill", "due": "tomorrow 9 AM"},
     "remind the user tomorrow at 9 AM to pay the electricity bill", {"title": "call the plumber", "due": "today 6 PM"}),
    ("Notes", "note_to_self", {"text": "buy milk and eggs"}, "write down a quick note: buy milk and eggs",
     {"text": "book the car service"}),
    ("Notes", "read_notes", {}, "read out the user's recent notes", {}),
    ("Google Chrome", "browser_search", {"query": "best pizza in sector 72"},
     "search Google for best pizza in sector 72 in the browser on screen", {"query": "cheap flights to Goa"}),
    ("Google Chrome", "open_url", {"url": "https://www.youtube.com"}, "open YouTube in the browser",
     {"url": "https://github.com"}),
    ("Visual Studio Code", "write_code", {"description": "a function that reverses a string", "language": "Python"},
     "write Python code for a function that reverses a string into the open editor",
     {"description": "a loop that prints 1 to 10", "language": "JavaScript"}),
    ("Visual Studio Code", "explain_error", {}, "explain why the code that just ran failed (the error in the terminal)", {}),
    ("Visual Studio Code", "fix_code", {}, "fix the error the user points at in the open code file", {}),
    ("Claude", "type_text", {"text": "make it faster"}, "type \"make it faster\" into the message box of the app in front",
     {"text": "add dark mode"}),
    ("Claude", "press_keys", {"keys": "return"}, "press Enter to send what's typed in the app in front", {"keys": "return"}),
    ("Finder", "find_document", {"about": "passport scan"}, "find the user's passport scan file", {"about": "rent agreement"}),
    ("Clock", "set_timer", {"minutes": 10}, "set a 10 minute timer", {"minutes": 25}),
    ("Clock", "set_alarm", {"time": "7 AM"}, "set an alarm for 7 AM", {"time": "6:30 AM"}),
    ("Clock", "cancel_timer", {}, "cancel the running timer", {}),
    ("Weather", "get_weather", {"day": "tomorrow"}, "say tomorrow's weather forecast", {"day": "today"}),
    ("Stocks", "check_stocks", {"name": "Lodha"}, "check the price of Lodha stock", {"name": "Tata Motors"}),
    ("Calculator", "calculate", {"expression": "2450 * 0.18", "what": "18 percent of 2450"},
     "work out 18 percent of 2450", {"expression": "1200 / 3", "what": "1200 split three ways"}),
    ("Microsoft Outlook", "send_email", {"to": "Rahul", "subject": "leave", "body": "I'm on leave tomorrow"},
     "email Rahul that they're on leave tomorrow, subject leave",
     {"to": "Priya", "subject": "report", "body": "the report is ready"}),
]

PROMPT = """Write {n} different ways a person might say this to Jarvis, the voice assistant on their Mac, out loud:
{what}
Make them sound like real speech: some short ("{short}"), some casual with filler ("no, just...", "can you...", "bro"),
some with the app's name, some without, some as questions. Keep every detail exactly as given ({details}).
One per line, no numbering, no quotes, nothing else."""

MENU_PROMPT = """These are menu items of the app {app} on a Mac:
{items}
For each, write one way a person would ask a voice assistant to do it, out loud, in plain words (not the menu's words
exactly). Reply with one line per item, as: menu item | what the person says"""


def installed() -> set[str]:
    folders = ["/Applications", "/System/Applications", "/System/Applications/Utilities", "~/Applications"]
    return {os.path.basename(p)[:-4] for f in folders for p in glob.glob(os.path.expanduser(f) + "/*.app")}


def details(args: dict) -> list[str]:
    """The words a phrasing must contain: names, messages, titles (not flags, keys or URLs)."""
    keep = []
    for k, v in args.items():
        if isinstance(v, str) and k not in ("url", "keys", "expression", "language", "action", "due", "day", "time") and v:
            keep.append(v)
    return keep


def has(phrase: str, words: list[str]) -> bool:
    low = phrase.lower()
    return all(re.sub(r"[^a-z0-9 ]", "", w.lower()) in re.sub(r"[^a-z0-9 ]", "", low) for w in words)


def phrasings(brain, what: str, args: dict, n: int) -> list[str]:
    words = details(args)
    text = brain.write_text([{"role": "user", "content": PROMPT.format(
        n=n, what=what, short=what.split(" ")[0] + "...", details=", ".join(words) or "none")}], max_tokens=600)
    out = []
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*\d.)]+\s*)", "", line).strip().strip('"')
        if 3 <= len(line.split()) <= 30 and has(line, words):
            out.append(line)
    return list(dict.fromkeys(out))


def main():
    from jarvis import model_host
    from jarvis.app_menus import FOLDER
    from jarvis.brain import make_brain
    from jarvis.config import load_config
    config = load_config()
    model_host.configure(config)
    brain = make_brain(config)
    apps = installed()
    rows, tests = [], []
    for app, tool, args, what, test_args in ACTIONS:
        if app not in apps:
            print(f"  (skipped: {app} isn't installed)")
            continue
        found = phrasings(brain, what, args, PER_ACTION)
        rows += [{"said": s, "tool": tool, "args": args, "app": app} for s in found]
        print(f"{app:20} {tool:20} {len(found):2} phrasings, e.g. {found[0]!r}" if found else f"{app:20} {tool:20} none kept")
        if "--test" in sys.argv:
            test_what = what
            for k, v in args.items():
                if isinstance(v, str) and k in test_args and isinstance(test_args[k], str):
                    test_what = test_what.replace(v, test_args[k])
            t = phrasings(brain, test_what, test_args, 3)
            tests += [{"q": s, "expect": [tool], "args": {k: v for k, v in test_args.items() if k in ("name", "message")
                                                         and isinstance(v, str)}, "app": app} for s in t]
    for path in sorted(FOLDER.glob("*.json")) if FOLDER.exists() else []:
        menu = json.loads(path.read_text())
        items = [i for i in menu["items"] if not re.search(r"\b(?:quit|delete|remove|erase|close)\b", i, re.I)][:60]
        if not items:
            continue
        reply = brain.write_text([{"role": "user", "content": MENU_PROMPT.format(app=menu["app"], items="\n".join(items))}],
                                 max_tokens=1500)
        kept = 0
        for line in reply.splitlines():
            item, bar, said = (p.strip().strip('"') for p in line.partition("|"))
            if bar and item in items and 2 <= len(said.split()) <= 20:
                rows.append({"said": said, "tool": "click", "args": {"target": item, "app": menu["app"]}, "app": menu["app"]})
                kept += 1
        print(f"{menu['app']:20} menus               {kept:2} phrasings")
    out = ROOT / "data/app_examples.jsonl"
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    print(f"\n{len(rows)} examples for {len({r['app'] for r in rows})} apps -> {out}")
    if tests:
        test_out = ROOT / "data/tests/app_phrasings.jsonl"
        test_out.write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tests), encoding="utf-8")
        print(f"{len(tests)} test phrasings (other names and words) -> {test_out}")


if __name__ == "__main__":
    main()
