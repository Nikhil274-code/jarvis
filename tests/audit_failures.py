"""The failures an outside audit found on 19 December 2026, kept as regression tests. No model, no Mac, no network: the last
step out to the Mac is a spy, and each test says what must and must not reach it.

    .venv/bin/python tests/audit_failures.py
"""
import io
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import dictation, experience, intent, landing, shortcuts, things, verify  # noqa: E402
from jarvis.tools import apps, registry, ui_control  # noqa: E402
from jarvis.tools.registry import ToolResult  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, got=""):
    results.append((name, bool(ok), str(got)))


class Mac:
    """A pretend text box and keyboard. takes: what happens to typed text; readable: whether the box can be read."""

    def __init__(self, value="", takes=lambda t: t, readable=True, front="Notes"):
        self.value, self.takes, self.readable, self.front, self.box = value, takes, readable, front, "box 1"
        self.keys, self.typed, self.deleted = [], [], 0

    def script(self, script, *argv, timeout=15):
        if "name of first application process" in script:
            return self.front
        if "key code 51" in script:
            import re
            n = int(m[1]) if (m := re.search(r"repeat (\d+)", script)) else 1
            self.deleted += n
            self.value = self.value[:-n]
        elif 'keystroke "v"' in script or ("keystroke (item 1 of argv)" in script and "using" not in script and len(argv[0]) > 1):
            self.typed.append(argv[0])
            self.value += self.takes(argv[0])
        else:
            self.keys.append(argv[0] if argv else script[-40:])
        return ""

    def install(self):
        for m in (apps, registry, dictation):
            m.osascript = self.script
        apps._typed.update(app="", text="")
        landing._focused = lambda: self.box
        landing._reliable = lambda e: self.readable
        landing._read = lambda e: (self.value, len(self.value), 0) if self.readable else (None, None, 0)
        landing.WAIT = 0.05
        landing._owner = lambda e: self.front
        landing._frame = lambda e: e
        ui_control.focused_element = lambda app="": self.box
        ui_control.is_secure = lambda e: False
        ui_control._get = lambda e, a: {"AXRole": "AXTextArea", "AXValue": self.value if self.readable else None}.get(a)
        return self

    def sent(self):
        return any(k in ("36", "76") for k in self.keys)


def dictate(mac, *pieces):
    said, left = [], list(pieces)
    with redirect_stdout(io.StringIO()):
        dictation.DictationSession(lambda prompt: left.pop(0) if left else None, said.append).run()
    return " ".join(said)


# ---- typing and sending (directive 6)
mac = Mac(takes=lambda t: t[:len(t) // 2]).install()
said = dictate(mac, "Please pay the plumber on Friday morning.", "Send it.")
check("part of a dictated message: not sent", not mac.sent(), said)
check("part of a dictated message: not called sent", "Sent." not in said, said)

mac = Mac(readable=False).install()
said = dictate(mac, "Meet me at the north gate.", "Send it.")
check("unreadable box: asks before sending", not mac.sent(), said)
mac = Mac(readable=False).install()
said = dictate(mac, "Meet me at the north gate.", "Send it.", "Yes, send it.")
check("unreadable box: sends after an informed yes", mac.sent(), said)
check("unreadable box: never says it was sent", "Sent." not in said, said)
mac = Mac(readable=False).install()
said = dictate(mac, "Meet me at the north gate.", "Send it.", "No.")
check("unreadable box: a no sends nothing", not mac.sent(), said)
mac = Mac().install()
said = dictate(mac, "Meet me at the north gate.", "Send it.")
check("text seen in the box: sends at once", mac.sent(), said)

mac = Mac().install()
left = ["First half of it.", "Second half of it.", None]


def hear(prompt):
    piece = left.pop(0)
    if piece and piece.startswith("Second"):
        mac.box, mac.front = "box 2", "Safari"  # the user clicked into another app's box
    return piece


said = []
with redirect_stdout(io.StringIO()):
    dictation.DictationSession(hear, said.append).run()
check("focus moves during dictation: nothing typed in the new box", len(mac.typed) == 1, mac.typed)
mac = Mac().install()
left = ["First half of it.", "Send it.", None]


def hear2(prompt):
    piece = left.pop(0)
    if piece and piece.startswith("Send"):
        mac.box, mac.front = "box 2", "Safari"
    return piece


with redirect_stdout(io.StringIO()):
    dictation.DictationSession(hear2, said.append).run()
check("focus moves before the send: no Return in the new box", not mac.sent(), said)


def judged(text, shown):
    return landing.judge(landing.Spot("box", "", 0, 0, True), shown, text)


for text, shown in (("Pay 1000 rupees to the landlord before Friday evening please", "Pay 10000 rupees to the landlord before Friday evening please"),
                    ("Transfer 1500 to the savings account after lunch today please", "Transfer 9500 to the savings account after lunch today please"),
                    ("Write to alex.sharma@example.com about the booking for the summer", "Write to alex.sharna@example.com about the booking for the summer"),
                    ("Call the office on 98765 43210 and ask for the manager on duty", "Call the office on 98765 43211 and ask for the manager on duty"),
                    ("The form is at https://example.com/a/b12 and it closes very soon now", "The form is at https://example.com/a/b13 and it closes very soon now"),
                    ("The meeting moved to 14/02 so please tell everyone on the team today", "The meeting moved to 14/03 so please tell everyone on the team today"),
                    ("The price is 12.50 for each one and there are plenty of them left", "The price is 1250 for each one and there are plenty of them left"),
                    ("Run it with total = price * count and then print the total at the end", "Run it with total = price + count and then print the total at the end"),
                    ("I owe them fifteen hundred rupees for the tickets we bought last week", "I owe them fifty hundred rupees for the tickets we bought last week"),
                    ("Please do not send the parcel to the old house in the village again", "Please do send the parcel to the old house in the village again")):
    check(f"a changed value is not 'landed': {text[:34]}", judged(text, shown) != "landed", judged(text, shown))
for text, shown in (("It's the \"last\" one -- really", "It\u2019s the \u201clast\u201d one \u2014 really"), ("see you tomorrow at the cafe then", "See you tomorrow at the caf\u00e9 then"),
                    ("Pay 1000 rupees - it's due", "Pay 1000 rupees \u2013 it\u2019s due")):
    check(f"harmless typography is still 'landed': {text[:30]}", judged(text, shown) == "landed", judged(text, shown))

# ---- what was opened
things.clear()
things.remember("videos", [things.Thing("Cat video", "youtube.com", "https://www.youtube.com/watch?v=AAAAAAAAAAA")], "web")
item, verify.WAIT = things.live()[0]["id"] + "1", 0.05


def opened(url):
    registry.osascript = lambda *a, **k: url
    with redirect_stdout(io.StringIO()):
        return verify.inspect_result("use_item", {"item": item, "action": "open"}, "Opened Cat video.")[0]


verify._poll.__defaults__ = (0.05,)
check("another video on the same site is not verified", opened("https://www.youtube.com/watch?v=BBBBBBBBBBB") != "verified", opened("https://www.youtube.com/watch?v=BBBBBBBBBBB"))
check("the same video is verified, with extras in its address", opened("https://youtube.com/watch?v=AAAAAAAAAAA&t=3s") == "verified", opened("https://youtube.com/watch?v=AAAAAAAAAAA&t=3s"))

# ---- deleting
for name, setup in (("the box can't be read", dict(value="my own words hello", readable=False)), ("the words aren't there", dict(value="my own words"))):
    mac = Mac(**setup).install()
    apps._typed.update(app="Notes", text="hello")
    try:
        with redirect_stdout(io.StringIO()):
            out = apps.delete_typed_text()
    except Exception as e:
        out = e
    check(f"delete what you typed, {name}: deletes nothing", mac.deleted == 0, out)
mac = Mac().install()
left = ["Hello there.", "Scratch that.", None]


def hear3(prompt):
    piece = left.pop(0)
    if piece and piece.startswith("Scratch"):
        mac.value += " and my own words"
    return piece


with redirect_stdout(io.StringIO()):
    dictation.DictationSession(hear3, said.append).run()
check("scratch that, after the user typed more: deletes nothing", mac.deleted == 0, mac.value)

# ---- context and learning (directives 7 and 8)
from jarvis.agent import Agent  # noqa: E402
things.clear()
things.remember("files about tax", [things.Thing("Tax 2026.pdf", "Documents", "", "/x/Tax 2026.pdf")], "files")
agent = Agent(None, None, 6, None, "", None)
agent.reset()
check("a list from an ended conversation can't be pointed at", not things.live(), things.prompt_block()[:60])

with tempfile.TemporaryDirectory() as t:
    experience.FOLDER = Path(t)
    experience.TESTS = Path(t) / "none"
    experience._recent.clear()
    experience.record("Is Spotify open?", [{"tool": "open_app", "args": {"name": "Spotify"}, "status": "verified"}], "model", ["apps"], "m")
    check("'Is Spotify open?' answered by opening it is no lesson", experience.standing(experience.load()[-1])[0] != "proven", experience.standing(experience.load()[-1]))
    experience.record("Open Notes.", [{"tool": "open_app", "args": {"name": "Notes"}, "status": "verified"}], "model", ["apps"], "m",
                      "\nFound lately.\nList A, files about tax:\nA1: Tax 2026.pdf (Documents)")
    check("an unrelated file name isn't kept with a request", "Tax 2026" not in "".join(p.read_text() for p in Path(t).glob("*.jsonl")))

# ---- keywords against meaning (directive 3)
for q in ("Are you saying RAM is causing my battery to drain?", "So RAM is eating my memory, sorry, my battery?", "Why is RAM usage so important for games?",
          "I didn't ask about RAM usage.", "Don't check the RAM, tell me why it's slow.", "Is the memory usage the reason my Mac is hot?"):
    # The keyword may still match; what counts is that it isn't obeyed before the sentence has been read (Agent._read).
    call = shortcuts.match(q)
    check(f"read first, not obeyed: {q}", call is None or intent.conflict(q, [call], False), call)
for q in ("Check the RAM usage.", "What's my memory usage?", "How much RAM am I using?", "What's eating my memory?"):
    check(f"still instant: {q}", (call := shortcuts.match(q)) and call.name == "memory_use" and not intent.conflict(q, [call], False), call)

# ---- WhatsApp: exactly the words, in the right chat, once
from jarvis.tools import whatsapp as wa  # noqa: E402


def whatsapp_send(box_shows, draft="Pay 1000 to Ravi", in_chat=lambda: True, cleared=True, bubble=True):
    state = {"box": box_shows, "returns": 0}

    def script(text, *a, **k):
        if "key code 36" in text:
            state["returns"] += 1
            if cleared:
                state["box"] = ""
        return ""
    wa.osascript, wa._message_box, wa._box_text, wa._in_chat, wa._focus_box = script, lambda: "b", lambda b: state["box"], in_chat, lambda b: None
    wa._shown_in_chat = lambda text, seconds=0: bubble
    wa._chat.clear()
    wa._chat.update(name="Ravi", draft=draft, opened=__import__("time").monotonic(), file="")
    try:
        out = wa._send_draft()
        return state["returns"], out.status, out.text
    except RuntimeError as e:
        return state["returns"], "refused", str(e)


wa._sent.clear()
r = whatsapp_send("Pay 10000 to Ravi")
check("WhatsApp: the amount in the box differs: not sent", r[0] == 0 and r[1] == "refused", r)
wa._sent.clear()
r = whatsapp_send("Pay 1000 to Ravi", in_chat=lambda: False)
check("WhatsApp: another chat is open: not sent", r[0] == 0, r)
wa._sent.clear()
r = whatsapp_send("Pay 1000 to Ravi")
check("WhatsApp: seen in the chat: sent", r[:2] == (1, "verified"), r)
r = whatsapp_send("Pay 1000 to Ravi")
check("WhatsApp: the same words again at once: not sent twice", r[0] == 0, r)
wa._sent.clear()
r = whatsapp_send("Pay 1000 to Ravi", bubble=False)
check("WhatsApp: not seen in the chat: doesn't claim it was sent", r[1] == "unconfirmed" and not r[2].startswith("Sent"), r)

# ---- "send it" in an app without a send tool
for name, setup, front, yes, want in (("its words are there", dict(value="see you at nine"), "Notes", False, True), ("another app came to the front", dict(value="see you at nine", front="Safari"), "Notes", True, False),
                                      ("the words changed", dict(value="see you at ten"), "Notes", True, False), ("unreadable, and you say no", dict(readable=False), "Notes", False, False),
                                      ("unreadable, and you say yes", dict(readable=False), "Notes", True, True)):
    mac = Mac(**setup).install()
    apps._typed.update(app=front, text="see you at nine")
    try:
        with redirect_stdout(io.StringIO()):
            out = apps.send_by_return(lambda q: yes)
    except Exception as e:
        out = e
    check(f"send it, {name}: {'Return' if want else 'no Return'}", mac.sent() == want, out)

# ---- speaking up (directive 10)
from jarvis import attention as at  # noqa: E402
open_q, free = at.Moment(question_open=True, last_spoke_up=-1e9), at.Moment(last_spoke_up=-1e9)
check("briefing waits while a question is open", at.decide("briefing-1", 0, open_q, 1000)[0] == at.DEFER)
check("briefing in a free moment", at.decide("briefing-1", 0, free, 1000)[0] == at.SPEAK_NOW)
check("a nearly empty battery doesn't wait", at.decide("battery-5-1", 0, open_q, 1000)[0] == at.SPEAK_NOW)
check("in a call it is shown, not spoken", at.decide("battery-5-1", 0, at.Moment(in_call=True), 1000)[0] == at.SHOW_NOTIFICATION)
check("old news is dropped", at.decide("screen-x", 4000, free, 1000)[0] == at.NO_RESPONSE)
check("two announcements in a row: the second waits", at.decide("clash-1", 0, at.Moment(last_spoke_up=950), 1000)[0] == at.DEFER)

# ---- the battery conversation of 19 December, with a model that answers as a small one would
from jarvis.brain.base import BrainReply, ToolCall  # noqa: E402
from jarvis.tools import TOOLS  # noqa: E402


class Brain:
    """Reads purposes from a table; looks when told to; then gives the prepared answer."""
    def __init__(self, acts, says):
        self.acts, self.says, self.prompts = acts, says, []

    def write_text(self, messages, max_tokens=0):
        text = messages[-1]["content"]
        if text.startswith("You read what a person means"):
            said = text.split('The person now says: "')[1].split('"\n')[0]
            return f"{self.acts.get(said, 'command')}|the cause of the battery draining|same"
        if text.startswith("A person asked"):
            return "open | what used power over the last hours"
        return "mac"

    def chat(self, messages, tools=None, images=None, on_text=None, force_tool=False):
        self.prompts.append(messages[0].get("volatile", ""))
        if force_tool:
            return BrainReply("", [ToolCall("mac_checkup", {})])
        if on_text:
            on_text(self.says)
        return BrainReply(self.says, [])


ran = []
for tool in ("mac_checkup", "memory_use", "get_battery"):
    TOOLS[tool].run = lambda _t=tool: ran.append(_t) or {"mac_checkup": "Battery: 22%. Using the most energy: Roblox 40."}.get(_t, "10 of 16 gigabytes are in use.")
talk = Agent(Brain({"Why is the battery draining so quickly?": "diagnose", "Are you saying RAM is causing my battery to drain?": "challenge", "Check the RAM usage.": "lookup"},
                   "Roblox is using the most power right now, so it's the likely cause."), None, 6, None, "", None)
talk._learn = talk._learn_correction = lambda *a, **k: None
experience.record = lambda *a, **k: None
from jarvis import agent as ag  # noqa: E402
ag._app_meant = lambda text: ""
talk.awareness.context = lambda text: ""
talk.awareness.command = lambda text, a: None
trace = io.StringIO()
with redirect_stdout(trace):
    first = talk.handle("Why is the battery draining so quickly?")
    looked, open_now = list(ran), bool(talk.objective and talk.objective.active())
    ran.clear()
    second = talk.handle("Are you saying RAM is causing my battery to drain?")
check("why is it draining: looks for evidence and answers from it", looked == ["mac_checkup"] and "Roblox" in first, (looked, first))
check("the question stays open until it is answered", open_now and talk.objective.status == "PARTIALLY_COMPLETED", talk.objective)
check("a doubt about the answer doesn't read the RAM out", "memory_use" not in ran and "gigabytes" not in second, (ran, second))
check("the doubt and the evidence reach the model", "didn't accept" in talk.brain.prompts[-1] and "Roblox 40" in talk.brain.prompts[-1], talk.brain.prompts[-1][-300:])
at.configure(talk)
check("and the briefing would wait for it", at.decide("briefing-1", 0, at.moment(), 1e9)[0] == at.DEFER)
with redirect_stdout(io.StringIO()):
    third = talk.handle("Check the RAM usage.")
check("a plain order in between still runs at once", "gigabytes" in third, third)

if __name__ == "__main__":
    if "--trace" in sys.argv:
        print(trace.getvalue())
    for name, ok, got in results:
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f"   [{got[:110]}]"))
    wrong = sum(not ok for _, ok, _ in results)
    print(f"\n{len(results) - wrong} of {len(results)} hold" + ("" if wrong else "\nALL PASSED"))
    sys.exit(bool(wrong))
