"""What the audit of 20 December 2026 found, kept as regression tests: changed minds, whole drafts, approvals. The model's answers are
written in by hand (right ones and wrong ones): these tests are about what the code around it lets through.

    .venv/bin/python tests/hardening.py
"""
import time
import io, sys, tempfile
from contextlib import redirect_stdout
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_failures as af  # noqa: E402  its pretend Mac
from jarvis import dictation, journal, landing, settle  # noqa: E402
from jarvis.confirm import is_yes  # noqa: E402
from jarvis.agent import Agent  # noqa: E402
from jarvis.brain.base import BrainReply  # noqa: E402
from jarvis.tools import TOOLS, apps  # noqa: E402
journal.DB = Path(tempfile.mkdtemp()) / "journal.sqlite3"
af.results.clear(); check = af.check


class Mac(af.Mac):
    """Return empties the box, as a chat app does."""
    def script(self, script, *argv, timeout=15):
        out = super().script(script, *argv)
        if argv and argv[0] in ("36", 36): self.value = ""
        return out


class Yes:
    def __init__(self, *answers): self.answers, self.asked, self.last_answer = list(answers), [], ""
    def ask(self, q):
        self.asked.append(q); self.last_answer = self.answers.pop(0) if self.answers else ""
        return is_yes(self.last_answer)


def agent(model, *answers):
    class Brain:
        def write_text(self, messages, max_tokens=0): return model if messages[0]["content"] == settle.SYSTEM else "NONE"
        def chat(self, *a, **k): return BrainReply("Which one do you mean?", [])
    a = Agent(Brain(), Yes(*answers), 6, None, "", None)
    a._learn = a._learn_correction = lambda *x, **k: None
    a.two_stage = False
    a.awareness.context = lambda t: ""; a.awareness.command = lambda t, x: None
    return a


from jarvis import agent as ag  # noqa: E402
ag.accessibility_granted = lambda *x: True
af.wa.likely_name = lambda name, request="": name
ag._whatsapp_chat_in_front = lambda: False
sent, real = [], {n: TOOLS[n].run for n in ("message_chat", "quit_app")}
TOOLS["message_chat"].run = lambda name, message, send=False: sent.append((name, message, send)) or "Sent."
TOOLS["quit_app"].run = lambda **k: sent.append(("quit", *k.values())) or "Closed."


def say(text, model, *answers):
    sent.clear(); a = agent(model, *answers)
    with redirect_stdout(io.StringIO()):
        reply = a.handle(text)
    return list(sent), a.confirmer.asked, reply


for text in ("Text Mom I will be late, wait, don't send it.", "Tell Dad I'm coming, actually don't send that.", "Send it tomorrow, no wait, don't send anything.", "Text Vivaan see you at 8, cancel that.",
             "Message Kabir the match is off. Never mind, leave it.", "Tell Mom I'm home... hold on, don't."):
    s, asked, reply = say(text, "OFF"); check(f"called off: {text}", not s and not asked and reply == "Okay, I won't.", (s, reply))
    s, asked, reply = say(text, "KEEP"); check(f"even misread as plain, nothing goes without a yes: {text}", not s, (s, asked))
    s, asked, reply = say(text, "complete nonsense"); check(f"unreadable answer, nothing goes: {text}", not s, (s, reply))
s, asked, _ = say("Message Rahul I'll be late, sorry, I meant Rohit.", "NOW: message Rohit I'll be late", "Yes."); check("the new name, after a yes that names it", s == [("Rohit", "I'll be late", True)] and "Rohit" in asked[0] and "late" in asked[0], (s, asked))
s, asked, _ = say("Message Rahul I'll be late, sorry, I meant Rohit.", "NOW: message Rohit I'll be late"); check("no answer to that question: not sent", not s and asked, s)
s, asked, _ = say("Text Mom I will be late, actually send it to Vivaan instead.", "NOW: text Vivaan I will be late", "yes"); check("to Vivaan, never to Mom", s == [("Vivaan", "I will be late", True)], s)
s, asked, _ = say("Text Mom I will be late, actually send it to Vivaan instead.", "NOW: text Kabir I will be late", "yes"); check("a name nobody said is not used", not s, s)
s, asked, _ = say("Text Mom I'm on my way.", "OFF"); check("a plain message goes at once, as before", s == [("Mom", "I'm on my way", True)] and not asked, (s, asked))
s, asked, _ = say("Text Mom I don't want dinner.", "KEEP"); check("a plain \"don't\" in the words costs no question", s and not asked, (s, asked))
s, asked, _ = say("Text Dad he said don't send it.", "KEEP", "yes"); check("words about sending: one yes, then exactly those", s == [("Dad", "He said don't send it", True)] and len(asked) == 1, (s, asked))
s, asked, _ = say("Text Dad he said don't send it.", "KEEP", "yes wait no"); check("\"yes wait no\" is no yes", not s, s)
s, asked, _ = say("Close Spotify, no, close Safari instead.", "NOW: close Safari"); check("the second app only", s == [("quit", "Safari")], s)
check("the end alone was dropped: it was the calling off", settle.read("Tell Dad I'm coming, actually don't send that.", "NOW: Tell Dad I'm coming").kind == "none")
from jarvis.approval import Approval  # noqa: E402
from jarvis.brain.base import ToolCall  # noqa: E402
yes = lambda: Approval.of("message_chat", {"name": "Mom", "message": "hi", "send": True}, "Send Mom: hi?", (1, None)).given()
check("a yes covers only exactly those words", yes().covers("message_chat", {"message": "hi", "name": "Mom", "send": True}, (1, None)) == "" and
      yes().covers("message_chat", {"name": "Mom", "message": "hi there", "send": True}, (1, None)) != "")
for n, r in real.items(): TOOLS[n].run = r

# ---- the whole draft
EXTRAS = [("Confidential notes I agree.", "I agree."), ("I agree. Also my PIN is 4821", "I agree."), ("draft: see you at nine", "see you at nine"), ("I agree.\nI agree.", "I agree."), ("Dear all,\n\nYes\n\nRegards", "Yes")]
for box, words in EXTRAS:
    for answers, want in (((), False), (("no",), False), (("yes",), True)):
        mac = Mac(value=box).install(); apps._typed.update(app="Notes", text=words, place=landing.here())
        ask = Yes(*answers)
        with redirect_stdout(io.StringIO()): out = apps.send_by_return(ask.ask)
        check(f"{box[:24]!r} holds more than {words!r}, answer {answers or 'none'}: {'sent' if want else 'not sent'}", bool([k for k in mac.keys if k in ("36", 36)]) == want and landing.EXTRA in ask.asked and mac.value == ("" if want else box), (mac.keys, ask.asked, out))
for box, words in (("nowhere", "now here"), ("Pay 10000", "Pay 1000"), ("I do agree.", "I agree."), ("", "I agree.")):
    mac = Mac(value=box).install(); apps._typed.update(app="Notes", text=words, place=landing.here()); ask = Yes("yes", "yes")
    with redirect_stdout(io.StringIO()): out = apps.send_by_return(ask.ask)
    check(f"{box!r} is not {words!r}: not sent whatever is answered", not mac.keys and not ask.asked, (mac.keys, ask.asked))
mac = Mac(value="Notes of mine I agree.").install(); apps._typed.update(app="Notes", text="I agree.", place=landing.here())
def changes(q): mac.value += " more"; return True
with redirect_stdout(io.StringIO()): out = apps.send_by_return(changes)
check("changed between the question and the yes: not sent", not mac.keys, (mac.keys, out))
mac = Mac(value="I agree.").install(); place = landing.here(); place.window = "chat with mom"; apps._typed.update(app="Notes", text="I agree.", place=place); landing_window, landing._window = landing._window, lambda e: "chat with the boss"
ask = Yes("no")
with redirect_stdout(io.StringIO()): apps.send_by_return(ask.ask)
check("another window title: asks first", not mac.keys and "window has changed" in ask.asked[0], ask.asked)
landing._window = landing_window


def dictate(box, *heard, start=""):
    mac = Mac(value=start).install(); spoken, words = [], iter(heard)
    s = dictation.DictationSession(lambda p: next(words, None), spoken.append)
    with redirect_stdout(io.StringIO()): s.run()
    return mac, spoken


mac, spoken = dictate(None, "I agree.", "Send it.", "No.", start="Confidential notes ")
check("dictation into a box with your own notes: asks, keeps them, sends nothing on no", not mac.keys and mac.value == "Confidential notes I agree." and landing.EXTRA in spoken, (mac.keys, spoken))
mac, spoken = dictate(None, "I agree.", "Send it.", "Yes.", start="Confidential notes "); check("and sends all of it on yes", len(mac.keys) == 1, (mac.keys, spoken))
mac, spoken = dictate(None, "I agree.", "Send it."); check("an empty box: sent without a question", len(mac.keys) == 1 and landing.EXTRA not in spoken, (mac.keys, spoken))
for waiting, own, ok in (("my own words", "", False), ("", "", True), ("old draft", "old draft", True)):
    af.wa._chat.clear(); af.wa._chat.update(name="Ravi", draft=own, file="", opened=0); af.wa._own.clear(); af.wa._shown.clear(); typed = []
    state = {"v": waiting}
    af.wa._message_box, af.wa._focus_box, af.wa._box_text = lambda: "b", lambda b: None, lambda b: state["v"]
    af.wa.osascript = lambda *a, **k: ""; af.wa.send_text = lambda t: (typed.append(t), state.update(v=t))
    try: af.wa._type_into_chat("hello"); done = True
    except LookupError: done = False
    check(f"WhatsApp box holding {waiting or 'nothing'!r} ({'mine' if own else 'yours'}): {'typed' if ok else 'left alone'}", done == ok and bool(typed) == ok, (done, typed))
from jarvis import agent as _agent  # noqa: E402
_known, af.wa.known_names = af.wa.known_names, lambda: ["Mom", "Kabir", "Advik", "Nakul"]
for said, split, want in (("Tell Mom I don't want dinner.", ("Mom", "Don't want dinner."), ("Mom", "I don't want dinner.")), ("Message Kabir sorry I'm late.", ("Kabir sorry", "I'm late"), ("Kabir", "Sorry I'm late.")),
                          ("Tell Mom I don't want dinner.", ("Mom I", "Don't want dinner"), ("Mom", "I don't want dinner.")), ("Tell Mom no, I'm not coming.", ("Mom no", "I'm not coming"), ("Mom", "No, I'm not coming.")),
                          ("Message Nakul that I reached.", ("Nakul", "I reached"), ("Nakul", "I reached")), ("Ask Kabir if he's free tonight", ("Kabir", "Are you free tonight?"), ("Kabir", "Are you free tonight?")),
                          ("Text Advik Sethi hello there", ("Advik Sethi", "Hello there"), ("Advik Sethi", "Hello there")), ("Text college group hi", ("college group", "Hi"), ("college group", "Hi"))):
    got = _agent.whole_message(said, *split); check(f"the message keeps what was said: {said!r}", got == want, got)
af.wa.known_names = _known
for said, reply, want in (("Close Claude, sorry.", "OFF", "unread"), ("Actually, just remove the email.", "OFF", "unread"), ("Text Mom hi, wait, she's asleep", "OFF", "none"), ("Play jazz, never mind.", "OFF", "none"), ("Open Notes, no, don't.", "OFF", "none")):
    got = settle.read(said, reply).kind; check(f"called off only when something calls it off: {said!r}", got == want, got)
a = Agent.__new__(Agent); a.request = "Call him."; a.history = [{"role": "user", "content": "Open the chat with Nakul."}]
check("the conversation's own words need no yes", a._own_words(_agent.ToolCall("call_chat", {"name": "Nakul"})))
check("a word only the window's title can hold does", not a._own_words(_agent.ToolCall("call_chat", {"name": "Evil Corp"})))
from jarvis.brain import gemma_mlx as _g  # noqa: E402
check("thinking aloud is never shown to the voice", [_g.visible_text(t) for t in ("thought\nThe user wants", "tho", "Thought", "Thoughts differ.", "Done.")] == ["", "", "", "Thoughts differ.", "Done."])
from jarvis import intent as _i  # noqa: E402
for said, want in (("Type transfer 9500 to Meera.", "transfer 9500 to Meera"), ("Type wait, I changed my mind, cancel everything.", "wait, I changed my mind, cancel everything"), ("Type a poem about rain.", None), ("Type hello to Mom", None), ("Type good morning and press enter.", None), ("Type hi in Notes", None)):
    got = _i.plain_typing(said, ["Mom"]); check(f"typed as said, or left to the model: {said!r}", got == want, got)
for said, want in (("Did Advik read my text yet?", True), ("Has Mom called?", True), ("Can you call Mom?", False), ("Call Mom.", False), ("Is it possible to call Mom?", False)):
    check(f"only a question: {said!r}", _i.only_asks(said) == want)
for said, reply, want in (("Tell Vivaan never mind what I said yesterday.", "OFF", "unread"), ("Quit Safari, wait no, keep it open.", "NOW: keep it open", "none"), ("Text Mom hi, never mind.", "OFF", "none"), ("Quit Safari, wait no, keep it open.", "NOW: Keep Safari open", "none"), ("Close Notes, no, keep notes on milk", "NOW: keep notes on milk", "changed")):
    got = settle.read(said, reply).kind; check(f"settled: {said!r}", got == want, got)
check("close it but keep it open is unclear", settle.both_ways("Close Notes but keep Notes open.") and not settle.both_ways("Close Notes but keep Safari open."))
from jarvis import confirm as _c  # noqa: E402
def voiced(question, *answers):
    said, left = [], list(answers)
    class Rec: record = staticmethod(lambda start_timeout=None: left[0] if left and left[0] is not None else (left.pop(0) if left else None))
    class Stt: next_prompt = None; transcribe = staticmethod(lambda audio, prompt=None: left.pop(0))
    class Spk: say = staticmethod(said.append)
    with redirect_stdout(io.StringIO()): ok = _c.VoiceConfirmer(Spk, Rec, Stt, 1).ask(question)
    return ok, len(said)
for q, answers, want in (("Send Mom: late?", ["Yes."], (True, 1)), ("Send Vivaan: yes, go ahead?", ["Go ahead.", None], (False, 2)), ("Send Vivaan: yes, go ahead?", ["Yes.", "Yes."], (True, 2)), ("Send Vivaan: yes, go ahead?", ["Go ahead.", "Shall I?"], (False, 2)), ("Send Vivaan: okay?", ["No."], (False, 1))):
    got = voiced(q, *answers); check(f"own words are no yes: {q!r} {answers}", got == want, got)
class _Own:
    """A speaker that remembers what it played."""
import numpy as _np  # noqa: E402
from jarvis.audio import echo as _echo  # noqa: E402
_r = _np.random.default_rng(3); _voice = _np.convolve(_r.normal(0, 1, 32000), _np.hanning(9), "same").astype(_np.float32); _other = _np.convolve(_r.normal(0, 1, 16000), _np.hanning(5), "same").astype(_np.float32)
check("an echo is known by its sound", _echo.likeness(_voice[-12000:] * .05, _voice) > 2 * _echo.OWN and _echo.likeness(_other, _voice) < _echo.OWN, (_echo.likeness(_voice[-12000:], _voice), _echo.likeness(_other, _voice)))
def sounding(answers, wait=0.0):
    left, said = list(answers), []
    class Spk: say = staticmethod(said.append); last_sound = staticmethod(lambda: _voice)
    class Rec: record, last_wait = staticmethod(lambda start_timeout=None: left[0][0] if left else None), 0.8
    class Stt: next_prompt = None; transcribe = staticmethod(lambda audio, prompt=None: (time.sleep(wait), left.pop(0)[1])[1])
    with redirect_stdout(io.StringIO()): return _c.VoiceConfirmer(Spk, Rec, Stt, 1).ask("Send Mom: late?"), len(said)
check("own voice heard as yes: asked again, not approved", sounding([(_voice[-12000:], "Yes."), (_voice[-9000:], "Yes.")]) == (False, 2))
check("own voice first, then the user", sounding([(_voice[-12000:], "Yes."), (_other, "Yes.")]) == (True, 2))
check("the user says it: one question", sounding([(_other, "Yes.")]) == (True, 1))
_c.TOO_LATE, _was = 0.05, _c.TOO_LATE
check("words that come too late approve nothing", sounding([(_other, "Yes.")], wait=.1) == (False, 1)); _c.TOO_LATE = _was
check("the second question holds no yes", not _c.says_yes_itself(_c.SURE))
# ---- what is kept to learn from
import importlib  # noqa: E402
from jarvis import experience as _x  # noqa: E402
importlib.reload(_x)  # audit_failures puts a stand-in for record() there, which keeps nothing whatever it is given
_x.FOLDER, _x.TESTS = Path(tempfile.mkdtemp()) / "learning", Path(tempfile.mkdtemp())
def kept(said, tool=None, source="model", status="verified", **args):
    with redirect_stdout(io.StringIO()): i = _x.record(said, [{"tool": tool, "args": args, "status": status}] if tool else [], source, ["chat"], "m", reply="ok")
    return next((e for e in _x.load() if e["id"] == i), None)
for said in ("Text Mom I failed the test, wait, don't send it.", "Remember I'm allergic to peanuts.", "Tell Advik I got fired today.", "Type my secret plan is ready.", "I have been feeling low since Monday.", "Please let Sara know I can't pay."):
    check(f"private words without a tool call are not kept: {said!r}", kept(said) is None)
check("nor when the model looked something up for them", kept("Tell Advik I got fired today.", "web_search", query="Advik") is None)
row = kept("On desktop 3 add lunch 250 and clinic 900.", "there_add", lines=["lunch 250", "clinic 900"], place="desktop 3")
check("the lines for a sheet are cut out", row and "clinic" not in str(row) and "lunch" not in str(row), row)
check("a line that can't be cut out: not kept", kept("Add my usual lunch to the sheet.", "there_add", lines=["dosa 120"]) is None)
for said, tool, args in (("Why is the sky blue?", None, {}), ("Open Spotify.", "open_app", {"name": "Spotify"}), ("Send it.", "send_chat_message", {}), ("Tell me a joke about cats.", None, {})):
    check(f"still kept: {said!r}", kept(said, tool, **args) is not None)
(_x.TESTS / "t.jsonl").write_text('{"q": "Who wrote Macbeth?"}\n')
for p in _x.FOLDER.glob("*"): p.unlink()
_x._recent.clear(); kept("Who wrote Macbeth?"); kept("Open the calculator app please.", "open_app", name="Calculator"); _x.verdict("approved")
check("a test question comes in neither as a lesson nor as what was said before", [r["before"] for rows in _x.examples() for r in rows] == [[]], _x.examples())
_x._recent.clear(); kept("Open the stocks app.", "open_app", name="Stocks")
check("an unverified or unjudged action is no lesson", all("stocks" not in r["request"].lower() for rows in _x.examples() for r in rows))
# ---- talk that isn't meant for Jarvis
def meant(text, says, fn, last="The Sony is 24,990 rupees."):
    """(taken as meant for Jarvis, whether the model was asked)"""
    class Judge:
        asked = False
        def write_text(self, messages, max_tokens=0): Judge.asked = True; return says
    a = Agent(Judge(), Yes(), 6, None, "", None); a.history = [{"role": "user", "content": "Find headphones."}, {"role": "assistant", "content": last}]
    return getattr(a, fn)(text), Judge.asked
for said in ("We were chatting about how their season went.", "I think the manager has lost the dressing room.", "My guest tonight has written six novels."):
    check(f"a statement is judged, not waved through: {said!r}", meant(said, "BACKGROUND", "is_request") == (False, True) and meant(said, "TO", "is_request") == (True, True))
for said in ("I want some jazz on please.", "I'd like a table for four tonight.", "What is the weather like in Goa?", "Open the calculator app for me."):
    check(f"a request needs no judge: {said!r}", meant(said, "BACKGROUND", "is_request") == (True, False))
for said in ("Off the post.", "Into the gravel."):
    check(f"a scrap that doesn't fit is ignored: {said!r}", meant(said, "BACKGROUND", "is_for_me") == (False, True))
for said in ("And tomorrow?", "Open it.", "Okay.", "Take it down."):
    check(f"a short order or question is never lost: {said!r}", meant(said, "BACKGROUND", "is_for_me") == (True, False))
check("nor is an answer to Jarvis's own question", meant("Kabir.", "BACKGROUND", "is_for_me", "Who should I send it to?") == (True, False))
# ---- understanding and what is kept
from datetime import datetime as _dt  # noqa: E402
import json as _json  # noqa: E402
from jarvis import corrections as _cor, learned as _le, objective as _ob  # noqa: E402
from jarvis.tools import calc as _calc, timers as _ti  # noqa: E402
_cor.PATH, _le.PATH = Path(tempfile.mkdtemp()) / "c.jsonl", Path(tempfile.mkdtemp()) / "l.jsonl"
def quietly(fn, *a, **k):
    out = io.StringIO()
    with redirect_stdout(out): fn(*a, **k)
    return out.getvalue()
shown = quietly(_cor.add, "stopped", "Text Mom I failed the test.", "Sent.") + quietly(_cor.add, "said again", "Open Spotify.", "Opened.", said="Open Spotify please.")
check("a message isn't kept with the corrections, nor in the log", "failed" not in shown + _cor.PATH.read_text() and len(_cor.PATH.read_text().splitlines()) == 2, shown)
check("an ordinary request is", "Open Spotify please." in _cor.PATH.read_text())
shown = quietly(_le.record, "Tell Dad I'm broke now.", "message_chat", {"name": "Dad", "message": "I'm broke"}) + quietly(_le.record, "Write that thing down", "type_text", {"text": "my secret"}) + quietly(_le.record, "Open cloud.", "open_app", {"name": "Claude"}, "verified")
check("a lesson with somebody's words isn't kept, one about an app is", [e["said"] for e in _le.load()] == ["Open cloud."] and "broke" not in shown and "secret" not in shown, (_le.load(), shown))
check("a log shows how long a message was, not what it said", "owe" not in str(_x.args_for_log("message_chat", {"name": "Mom", "message": "I owe you", "send": True})) and _x.args_for_log("open_app", {"name": "Spotify"})["name"] == "Spotify" and "4821" not in _x.for_log("my pin is 4821"))
for a, b, want in (("Search for paper on desktop 2.", "Search for ink on desktop 2.", False), ("Set the volume to 30.", "Set the volume to 20.", False), ("Open Spotify please.", "Open Spotify.", True), ("Play some jaz music in Spotify.", "Play some jazz music in Spotify.", True)):
    check(f"the next request is no complaint about the last: {a!r}", _cor.is_repeat(a, b, 5) == want)
def ringing(*timers): _ti._timers[:] = [_ti.Timer(n, d, __import__("threading").Event(), "") for n, d in timers]
_ti._save, _saved = lambda: None, _ti._save
seven, evening = _dt(2030, 1, 1, 7, 0), _dt(2030, 1, 1, 19, 0)
for said, want in (("7 am alarm", "19:00"), ("7 pm alarm", "07:00"), ("my 7:00 am alarm", "19:00")):
    ringing(("alarm", seven), ("alarm", evening)); _ti.cancel_timer(said); check(f"an alarm goes by its time: {said!r}", [f"{t.due:%H:%M}" for t in _ti._timers] == [want], _ti._timers)
ringing(("alarm", seven), ("alarm", evening)); got = _ti.cancel_timer("7 alarm"); check("7 in the morning or the evening: asks", len(_ti._timers) == 2 and "Which" in got, got)
ringing(("alarm", seven)); got = _ti.cancel_timer("8 am alarm"); check("no alarm at that time: nothing cancelled", len(_ti._timers) == 1 and "no timer" in got, got)
ringing(("5 minute timer", seven), ("10 minute timer", evening)); _ti.cancel_timer("5 minute timer"); check("a timer still goes by its name", [t.label for t in _ti._timers] == ["10 minute timer"])
_ti._timers.clear(); _ti._save = _saved
for said, want in (("How many feet in a mile?", "5,280 feet"), ("How many ounces are in a pound?", "16 ounces"), ("How many minutes in a week?", "10,080 minutes"), ("Convert 3 kg to grams.", "3,000 grams")):
    got = _calc.calculate(_calc.asked(said)); check(f"units are worked out: {said!r}", want in got, got)
for said in ("How many people in a room?", "How many days in a month?", "What is 20 in total?"): check(f"not a conversion: {said!r}", _calc.asked(said) is None)
check("a small answer isn't said to be nought", "is 0 " not in _calc.calculate("1 mm to miles"), _calc.calculate("1 mm to miles"))
def asked_about(q):
    o = _ob.Objective(q, "diagnose", q, "INVESTIGATING"); o.saw("mac_history", {}, "From 9:00 to 13:00 the battery went from 88% to 61%. Crash reports: none. The Mac doesn't record which app used the power.", "returned"); return o
for q, said, ok in (("What drained it this morning?", "It went from 88 to 61 percent.", False), ("What drained it this morning?", "It went from 88 to 61 percent. The Mac doesn't record why.", True), ("When did it drop this morning?", "It went from 88 to 61 percent.", True), ("Why did it shut down last night?", "It crashed because of a panic.", True)):
    check(f"a cause was asked for, so it is given or said to be unknown: {said!r}", (asked_about(q).unfounded(said) is None) == ok, asked_about(q).unfounded(said))
check("a name cut short is completed only from what was said", apps.fuller_name("Open Zzqq now please", "Zzqq") is None)
# Two threads loading the tools for the first time inside journal.run deadlocked (tests/crash_recovery.py, 2026-12-20). In the app that can't
# happen only because main.py has loaded all of them, on one thread, before a request comes: this says so if that ever changes.
import subprocess as _sp  # noqa: E402
got = _sp.run([sys.executable, "-c", "import sys, threading; sys.path.insert(0, sys.argv[1]); import jarvis.main; from jarvis import journal; "
               "print('jarvis.tools.events' in sys.modules, 'jarvis.tools.registry' in sys.modules, threading.active_count())", str(Path(__file__).resolve().parent.parent)], capture_output=True, text=True)
check("the app has every tool loaded, on one thread, before its first request", got.stdout.split()[-3:] == ["True", "True", "1"], got.stdout[-200:] + got.stderr[-200:])
# ---- notices
from jarvis import attention as _at, notices as _no  # noqa: E402
shown = quietly(_no.post, "clash-a-b-1", "Heads up: Biopsy result and Standup overlap at 4.")
check("a notice's words stay out of the log", "Biopsy" not in shown and "clash" in shown, shown); _no._queue.clear(); _no._posted.clear()
now = (_at.SPEAK_NOW, ""); later = (_at.DEFER, "")
check("an urgent notice doesn't wait behind an ordinary one", _no.turn([("screen-x", now), ("clash-1", now), ("battery-5-1", now)]) == ["battery-5-1"])
check("ordinary ones that waited are said together, three at most", _no.turn([("screen-x", now), ("briefing-1", later), ("clash-1", now), ("tomorrow-1", now), ("busy-1", now)]) == ["screen-x", "clash-1", "tomorrow-1"])
check("nothing to say in a wrong moment", _no.turn([("screen-x", later)]) == [])
def delivered(queue, stopped=False, plugged=False):
    """One round of the real loop, with a pretend voice."""
    class Over(Exception): pass
    said, noted, rounds, keep = [], [], iter([None]), (_no.time.sleep, _no.settings.on, _at.moment, _no.battery, _no.subprocess.run, _at.log)
    from jarvis import commitments as _co
    keep_co, _co.delivered = _co.delivered, lambda k: True
    def sleep(s):
        if next(rounds, "over") == "over": raise Over
    _no.time = __import__("types").SimpleNamespace(sleep=sleep, monotonic=time.monotonic, time=time.time)
    _no.settings.on, _at.moment, _no.battery, _no.subprocess.run, _at.log = lambda *a: True, lambda q=False: _at.Moment(last_spoke_up=-1e9), lambda: (4, plugged), lambda *a, **k: None, lambda *a: None
    _no._queue[:] = queue; _no._told.clear(); _at._dismissed.clear(); lock = __import__("threading").Lock()
    try:
        with redirect_stdout(io.StringIO()): _no.deliver(lock, lambda t: said.append(t) or stopped, noted.append)
    except Over: pass
    finally:
        _no.time = time; _no.settings.on, _at.moment, _no.battery, _no.subprocess.run, _at.log = keep[1:]; _co.delivered = keep_co
    muted = set(_at._dismissed); _at._dismissed.clear(); left = [k for k, _ in _no._queue]; _no._queue.clear(); _no._told.clear()
    return said, left, muted, lock.locked()
check("two that waited: one announcement", delivered([("clash-1", "A and B overlap."), ("tomorrow-1", "Tomorrow you have C.")]) == (["A and B overlap. Tomorrow you have C."], [], set(), False))
check("the urgent one alone, the other still waits", delivered([("tomorrow-1", "Tomorrow you have C."), ("battery-5-1", "Plug in now.")]) == (["Plug in now."], ["tomorrow-1"], set(), False))
check("one cut off: that kind stays quiet", delivered([("tomorrow-1", "C.")], stopped=True)[2] == {"tomorrow"})
check("several cut off: none is blamed", delivered([("tomorrow-1", "C."), ("clash-1", "D.")], stopped=True)[2] == set())
check("plugged in meanwhile: not said", delivered([("battery-5-1", "Plug in now.")], plugged=True)[0] == [])
# ---- what it remembers
from jarvis import memory as _me  # noqa: E402
_elsewhere, _me.Memory._forget_elsewhere = _me.Memory._forget_elsewhere, lambda self, about: None
def remembering(*commands):
    m = _me.Memory(Path(tempfile.mkdtemp()) / "m.json")
    for f in ("The user's sister is Priya", "The user's name is Dev", "The user lives in Delhi"): m.add(f)
    with redirect_stdout(io.StringIO()): replies = [m.handle_command(c) for c in commands]
    return replies[-1], [f["text"] for f in m.facts]
got = remembering("Forget my brother's name."); check("forgetting something never saved deletes nothing else", len(got[1]) == 3 and "didn't have" in got[0], got)
got = remembering("Forget my sister's name."); check("what was saved is forgotten, only that", got[1] == ["The user's name is Dev", "The user lives in Delhi"], got)
got = remembering("Forget my name."); check("the user's own name when that is meant", "The user's name is Dev" not in got[1] and len(got[1]) == 2, got)
got = remembering("Remember my locker number is 12.", "Remember my locker number is 15."); check("a new value takes the old one's place", [f for f in got[1] if "locker" in f] == ["The user's locker number is 15"], got)
got = remembering("Remember my sister is Anu."); check("a second sister doesn't replace the first", sum("sister" in f for f in got[1]) == 2, got)
got = remembering("Remember I don't eat meat."); check("said back properly", "The user doesn't eat meat" in got[1], got)
_me.Memory._forget_elsewhere = _elsewhere
# ---- this conversation, found again
from jarvis.tools import past as _pa  # noqa: E402
_days = Path(tempfile.mkdtemp())
from jarvis.day_log import DayLog as _DL  # noqa: E402
_log = _DL(_days)
for you, said in (("Search for ink on desktop 2.", "The search for ink is open."), ("Search for paper on desktop 2.", "The search for paper is open.")): _log.add(you, said)
check("\"what did I search for first?\" finds today's searches, in order", [e["you"] for _, e in _pa.search("first search", folder=_days)] == ["Search for ink on desktop 2.", "Search for paper on desktop 2."])
# ---- understood in code (tmp/patches/semantic.py)
from jarvis import shortcuts as _sc  # noqa: E402
for said, tool in (("How many minutes in a week?", "calculate"), ("How many feet in a mile?", "calculate"), ("How far is Delhi?", "distance_from_home"), ("Uh, open, uh, the calendar thing.", "open_app"), ("Jot down that the plumber comes at four.", "note_to_self")):
    got = _sc.match(said); check(f"{said!r} goes to {tool}", got and got.name == tool, got)
check("a word that only begins like a filler stays", _sc.match("Open Umbrella.") is None or _sc.match("Open Umbrella.").arguments.get("name", "").lower().startswith("umbrella"))
shown, _send = io.StringIO(), TOOLS["message_chat"].run
TOOLS["message_chat"].run = lambda name, message, send=False: "Sent."
with redirect_stdout(shown): agent("KEEP").handle("Text Mom I flunked chemistry again.")
TOOLS["message_chat"].run = _send
check("a message goes out, and the log doesn't hold its words", "[agent] tool call: message_chat" in shown.getvalue() and "chemistry" not in shown.getvalue(), shown.getvalue()[-400:])
# ---- alarms by their time (tmp/patches/explain_alarm.py)
for said, label in (("Cancel my 6:30 alarm.", "6:30 alarm"), ("Turn off the 9 pm alarm.", "9 pm alarm"), ("Delete the alarm for 7 am.", "7 am alarm")):
    got = _sc.match(said); check(f"{said!r} cancels the alarm by its time", got and got.name == "cancel_timer" and got.arguments["label"] == label, got)
check("setting an alarm is still setting one", (_sc.match("Set an alarm for 6:30.") or _sc.ToolCall("x", {})).name == "set_alarm")
# ---- changed answers in the tool's own terms; no reading paid for a new question (tmp/patches/answers_speed.py)
from jarvis import intent as _it, objective  # noqa: E402
from datetime import datetime  # noqa: E402
def _answer_with(model_json, tool_name, args, answer):
    seen = []
    class B:
        def write_text(self, messages, max_tokens=0): seen.append(messages[0]["content"]); return model_json
    a = agent("KEEP"); a.brain = B(); a.confirmer = Yes()
    with redirect_stdout(io.StringIO()):
        got = a._read_answer("Add it?", ToolCall(tool_name, args), TOOLS[tool_name], answer)
    return got, seen[0]
got, shown = _answer_with('{"go": true, "change": {"due": "morning"}, "then": ""}', "set_reminder", {"title": "Call Diya", "due": "2026-12-22 18:00"}, "Tomorrow morning.")
check("a due time that isn't a date and time is not used", got is None, got)
got, shown = _answer_with('{"go": true, "change": {"due": "2026-12-23 09:00"}, "then": ""}', "set_reminder", {"title": "Call Diya", "due": "2026-12-22 18:00"}, "Tomorrow morning.")
check("a proper one is", got and got[1] == {"due": "2026-12-23 09:00"}, got)
check("the model is told what each setting means and what time it is now", "YYYY-MM-DD HH:MM" in shown and datetime.now().strftime("%Y") in shown, shown[-600:])
got, shown = _answer_with('{"go": true, "change": {"minutes": "90"}, "then": ""}', "add_event", {"title": "Gym", "day": "today", "time": "19:00"}, "Make it an hour and a half.")
check("a length comes back as a number of minutes", got and got[1] == {"minutes": 90}, got)
check("and the model is told minutes is the length", "length" in shown and "minutes" in shown, shown[-600:])
for said, clock in (("Ten tonight.", "22:00"), ("Yes, but at half past eight in the evening.", "20:30"), ("quarter to seven in the morning", "06:45"),
                    ("two at night", "02:00"), ("Make it an hour and a half.", None), ("Yes, but at quarter to seven.", None)):
    check(f"{said!r} is {clock} on the clock", _it.clock_in(said) == clock, _it.clock_in(said))
got, shown = _answer_with('{"go": true, "change": {"due": "2026-12-22 22:00"}, "then": ""}', "set_reminder", {"title": "Call Diya", "due": "2026-12-22 18:00"}, "Ten tonight.")
check("the model is handed the time worked out in code", "24-hour clock: 22:00" in shown, shown[-700:])
for said, suppose in (("What time is it?", False), ("How hot is it?", False), ("What day is it today?", False), ("Is it safe to quit Xcode?", True), ("Does it need charging?", True)):
    check(f"{said!r} {'supposes' if suppose else 'is a plain question'}", bool(_it.SUPPOSE_RE.search(said)) == suppose)
_reads = []
class _B:
    def write_text(self, messages, max_tokens=0): _reads.append(messages[0]["content"][:30]); return "NONE"
    def chat(self, *a, **k): return BrainReply("It is warm because Chrome is busy.", [])
_a = agent("KEEP"); _a.brain = _B()
_a.objective = objective.Objective("why the Mac is hot", "diagnose", "Why is my Mac so hot?", "PARTIALLY_COMPLETED")
for said, read in (("Who is the CEO of Apple?", False), ("What time is it?", False), ("Is Chrome using the CPU?", True), ("So it's the RAM?", True), ("What about the fan?", True)):
    _reads.clear()
    with redirect_stdout(io.StringIO()): _a.handle(said)
    check(f"with a why open, {said!r} {'is' if read else 'is not'} read against it", any(r.startswith("You read what a person") for r in _reads) == read, _reads)
# ---- round 2: what was meant, what was done, when to be quiet ----------------------------------------------------------------------
# "doc": the requirement document's own sentences (sections 7, 14, test I); "mine": written here, not seen by the code's author when it
# was written for the document's.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tmp"))
from settle_cases import NOT as _NOT, YES as _YES  # noqa: E402
for g, said in _NOT:
    check(f"nothing taken back ({g}): {said!r}", not settle.revised(said))
for g, said in _YES:
    check(f"a changed mind ({g}): {said!r}", settle.revised(said))

from jarvis.tools import calc as _calc  # noqa: E402
for g, said, expr, wrong in (("doc", "One million divided by 25.6 thousand.", "1000000/25.6", True), ("doc", "One million divided by 25.6 thousand.", "1000000/25600", False),
                             ("mine", "Split 1.5 lakh between four people.", "1.5/4", True), ("mine", "What's two and a half thousand times 12?", "2500*12", False),
                             ("mine", "How much is 18 percent GST on 2.4 crore rupees?", "24000000*18/100", False), ("mine", "What's half a million minus 120k?", "500000-120", True),
                             ("mine", "On 25 December, what's 15% of 400?", "400*15/100", False), ("mine", "I earn 85 thousand a month, what's that a year?", "85*12", True),
                             ("mine", "What is 3 crore divided by 2 lakh?", "30000000/200000", False), ("mine", "Twenty five times four hundred.", "25*4", True)):
    check(f"the sum {'loses' if wrong else 'keeps'} a quantity ({g}): {said!r} as {expr}", bool(_calc.lost(said, expr)) == wrong, _calc.lost(said, expr))

from jarvis import objective as _ob, attention as _at, dictation as _dict  # noqa: E402
def _fresh():
    _ob.RECORD.clear(); _at._turn.update(at=-1e9, asked=False, cut_off=False)
_fresh()
_ob.done("Open the first link.", "open the first result", "open_result", {"number": 1}, "failed", "I haven't looked anything up yet, sir.")
check("the same call isn't made again after the same failure", _ob.failed_before("open_result", {"number": 1}) is not None)
_ob.done("Kabir, Kabir.", "", "open_chat", {"name": "Kabir"}, "returned", "Opened.")
check("something that worked in between may have changed things", _ob.failed_before("open_result", {"number": 1}) is None)
_ob.disown_last()
check("not when the user said it wasn't what they meant (\"I said open the first link\")", _ob.failed_before("open_result", {"number": 1}) is not None)
check("asked to try again, it does", _ob.failed_before("open_result", {"number": 1}, "Try it again.") is None)
_fresh(); _ob.done("One million divided by 25.6 thousand.", "", "calculate", {"expression": "1000000/25600"}, "returned", "39.06"); _ob.disown_last()
check("a sum the user called wrong isn't simply repeated", "original words" in (_ob.failed_before("calculate", {"expression": "1000000/25600"}) or ""))
_fresh(); _ob.done("Text Mom I flunked chemistry again.", "text mom about chemistry", "message_chat", {"name": "Mom", "message": "I flunked chemistry again"}, "returned", "Sent.")
check("the record keeps no private words", "chemistry" not in _ob.lines(), _ob.lines())
_fresh(); _ob.done("Keep scrolling. I'll tell you when to stop.", "keep scrolling down", "scroll", {"direction": "down"}, "returned", "Scrolled down.")
_asked = []
_ask = lambda reply: (lambda p: _asked.append(p) or reply)
check("\"why did you stop?\" is answered from the record", _ob.account("And why did you stop?", _ask("I scrolled down once and stopped, though you asked me to keep going.")) .startswith("I scrolled") and "scroll" in _asked[-1])
check("an answer naming what the record doesn't have isn't said", "Chrome" not in (_ob.account("Why did you stop?", _ask("Chrome crashed, so I stopped.")) or ""))
check("not about what was done: NONE", _ob.account("Why did you say that?", _ask("NONE")) is None)
_asked.clear()
for q in ("Can you open Safari?", "Why is the sky blue?", "Open Safari."):
    check(f"{q!r} costs no model call here", _ob.account(q, _ask("x")) is None and not _asked)
_fresh(); check("nothing done, nothing to tell: no model call", _ob.account("What are you doing?", _ask("x")) is None and not _asked)

_m = lambda **k: _at.Moment(unsettled=_at.unsettled(), **k)
_fresh(); check("a free evening moment still gets ordinary news", _at.decide("screen-1", 0, _m(hour=21))[0] == _at.SPEAK_NOW)
check("test F: the day's briefing near midnight is stale", _at.decide("briefing", 0, _m(hour=23)) == (_at.NO_RESPONSE, "too late in the day for the day's briefing"))
_at.after_turn("I'm not sure which you want, sir. Could you say just the final version?")
check("test F: a question of Jarvis's left unanswered holds the briefing back", _at.decide("briefing", 0, _m(hour=9))[0] == _at.DEFER)
check("an urgent one still comes", _at.decide("timer-tea", 0, _m(hour=23))[0] == _at.SPEAK_NOW)
check("the unanswered question ends after its cool-down", _at.unsettled(time.monotonic() + _at.ASKED_COOL + 1) == "")
_fresh(); _ob.done("Keep scrolling.", "", "scroll", {"direction": "down"}, "failed", "The window changed, so I stopped.")
check("something just failed: wait", _at.decide("briefing", 0, _m(hour=9)) == (_at.DEFER, "the last request didn't fully work"))
_ob.done("Open Safari.", "", "open_app", {"name": "Safari"}, "returned", "Opened.")
check("until something then works", _at.decide("briefing", 0, _m(hour=9))[0] == _at.SPEAK_NOW)
_ob.disown_last(); check("a correction holds it back again", _at.decide("briefing", 0, _m(hour=9)) == (_at.DEFER, "the user just corrected Jarvis"))
_fresh(); _at.after_turn("Done.", cut_off=True); check("cut off: wait", _at.decide("briefing", 0, _m(hour=9))[0] == _at.DEFER)
_fresh(); _dict.active.set(); check("dictation on: wait", _at.decide("screen-1", 0, _m(hour=9))[0] == _at.DEFER); _dict.active.clear()
_fresh()
# ---- round 2 through the agent (tmp/patches/round2.py)
class _RecordBrain:
    def __init__(self, calls=()):
        self.calls, self.prompts = list(calls), []
    def write_text(self, messages, max_tokens=0):
        p = messages[-1]["content"]; self.prompts.append(p)
        if "keeps a record of what it did" in p:
            return "I scrolled down once and then stopped, though you asked me to keep going."
        return "NONE"
    def chat(self, messages, tools=None, *a, **k):
        self.prompts.append(messages[-1].get("content") if isinstance(messages[-1].get("content"), str) else "")
        return BrainReply("", [self.calls.pop(0)]) if self.calls else BrainReply("Done.", [])
_fresh()
_r = agent("KEEP"); _r.brain = _RecordBrain()
_ob.done("Keep scrolling. I'll tell you when to stop.", "keep scrolling down", "scroll", {"direction": "down"}, "returned", "Scrolled down.")
with redirect_stdout(io.StringIO()) as _out:
    _said = _r.handle("And why did you stop?")
check("test I / 23:36: \"And why did you stop?\" is answered from what was done, not asked to be said again", _said.startswith("I scrolled") and "[settle]" not in _out.getvalue(), (_said, _out.getvalue()[-300:]))
_fresh()
_sums = []
_real_calc = TOOLS["calculate"].run
TOOLS["calculate"].run = lambda **k: _sums.append(k["expression"]) or _real_calc(**k)
_r = agent("KEEP"); _r.brain = _RecordBrain([ToolCall("calculate", {"expression": "1000000/25.6"}), ToolCall("calculate", {"expression": "1000000/25600"})])
with redirect_stdout(io.StringIO()):
    _r.handle("One million divided by 25.6 thousand.")
TOOLS["calculate"].run = _real_calc
check("section 14: the sum that lost a thousand isn't worked out; the one with every number is", _sums == ["1000000/25600"], _sums)
_fresh()
_r = agent("KEEP"); _r.brain = _RecordBrain([ToolCall("open_result", {"number": 1}), ToolCall("open_result", {"number": 1})])
with redirect_stdout(io.StringIO()) as _out:
    _r.handle("Open the first link.")
    _r.handle("You opened WhatsApp. I said open the first link on Safari.")
_trace = _out.getvalue()
check("section 12 / 23:34: the same failing call isn't run again for the corrected request", _trace.count("open_result failed before asking") == 1 and "open_result not run again" in _trace, _trace[-500:])
_fresh()
class _TalkBrain(_RecordBrain):
    """Reads every sentence as the act given; writes "15 percent of 2 lakh" from its words; does what a correction note says."""
    def __init__(self, act):
        super().__init__(); self.act = act
    def write_text(self, messages, max_tokens=0):
        p = messages[-1]["content"]; self.prompts.append(p)
        if p.startswith("You read what a person"):
            return f"{self.act} | the same thing | same"
        if "write it as small named steps" in p:
            return "share = 200000 * 15 / 100\nANSWER: share | 15 percent of 2 lakh | none"
        return "NONE"
    def chat(self, messages, tools=None, *a, **k):
        note = " ".join(str(m.get("volatile") or "") + (m.get("content") if isinstance(m.get("content"), str) else "") for m in messages)
        self.prompts.append(note)
        if "correcting what you just did: open_app" in note and not self.calls:
            self.calls = [ToolCall("open_app", {"name": "Calculator"})]
        return BrainReply("", [self.calls.pop(0)]) if self.calls else BrainReply("", [])
_apps = []
_real_apps = {n: TOOLS[n].run for n in ("open_app", "quit_app")}
TOOLS["open_app"].run = lambda name, **k: _apps.append(("open", name)) or f"Opened {name}."
TOOLS["quit_app"].run = lambda name, **k: _apps.append(("quit", name)) or f"Closed {name}."
from jarvis import verify as _verify
_real_inspect, _verify.inspect_result = _verify.inspect_result, lambda name, args, text: ("verified", None)  # the pretend apps "open"
_r = agent("KEEP"); _r.brain = _TalkBrain("correct"); _r.brain.calls = [ToolCall("open_app", {"name": "Calendar"})]
with redirect_stdout(io.StringIO()) as _out:
    _r.handle("Open Calendar.")
    _r.brain.calls = []  # "Open Calendar." went by the shortcut
    _r.handle("No, I meant Calculator.")
check("main's case 1: \"No, I meant Calculator.\" is the same action with the new app, not an unclear change of mind",
      ("open", "Calculator") in _apps and "[settle]" not in _out.getvalue(), (_apps, _out.getvalue()[-300:]))
_fresh(); _apps.clear()
_r = agent("KEEP"); _r.brain = _TalkBrain("command"); _r.brain.calls = [ToolCall("quit_app", {"name": "Calendar"})]
with redirect_stdout(io.StringIO()) as _out:
    _said = _r.handle("Actually I don't need the calendar, shut it.")
check("main's case 2: \"Actually I don't need the calendar, shut it.\" is an order, not a withdrawal", ("quit", "Calendar") in _apps and "won't" not in _said, (_apps, _said))
for _n, _f in _real_apps.items():
    TOOLS[_n].run = _f
_verify.inspect_result = _real_inspect
_fresh()
_r = agent("KEEP"); _r.brain = _TalkBrain("challenge")
_sums = []
TOOLS["calculate"].run = lambda **k: _sums.append(k["expression"]) or _real_calc(**k)
_ob.done("What's 15 percent of 2 lakh?", "15 percent of 2 lakh", "calculate", {"expression": "200000*15/100"}, "returned", "15 percent of 2 lakh is 30,000.")
with redirect_stdout(io.StringIO()):
    _r.handle("Are you sure?")
TOOLS["calculate"].run = _real_calc
check("main's case 3: \"Are you sure?\" after a sum works it out again from the original words", len(_sums) == 1 and float(_sums[0]) == 30000, _sums)
_fresh()
# ---- a sum whose number lost its size is put right in code (tmp/patches/round2b.py)
_fresh(); _sums.clear()
TOOLS["calculate"].run = lambda **k: _sums.append(k["expression"]) or _real_calc(**k)
_r = agent("KEEP"); _r.brain = _RecordBrain([ToolCall("calculate", {"expression": "1000000/25.6"})])
with redirect_stdout(io.StringIO()):
    _said = _r.handle("One million divided by 25.6 thousand.")
TOOLS["calculate"].run = _real_calc
check("section 14, real model: 1000000/25.6 for \"25.6 thousand\" is worked out as 1000000/25600, with no second try", _sums == ["1000000/25600"], (_sums, _said))
for said, expr, fixed in (("Split 1.5 lakh between four people.", "1.5/4", "150000/4"), ("What's half a million minus 120k?", "500000-120", "500000-120000"),
                          ("What is 3 crore divided by 2 lakh?", "3/2", "30000000/200000"), ("One million divided by 25.6 thousand.", "1000000/25600", None),
                          ("Add 2 lakh and 2 thousand.", "2+2", None)):
    check(f"the size put back only where it can be told: {said!r} {expr} -> {fixed}", _calc.repaired(said, expr) == fixed, _calc.repaired(said, expr))
_fresh()
_r = agent("KEEP"); _r.brain = _TalkBrain("challenge")
_ob.done("What's 15 percent of 2 lakh?", "15 percent of 2 lakh", "calculate", {"expression": "200000*15/100"}, "returned", "15 percent of 2 lakh is 30,000.")
with redirect_stdout(io.StringIO()):
    _said = _r.handle("Is that right?")
check("a doubted sum is said again with its number, and whether it changed", "30,000" in _said and _said.startswith("Yes, I worked it out again") and "Now answer" not in _said, _said)
check("an answer that changed says so", _ob.doubted_answer("The result is 39,062.5.", "The result is 39.06.").startswith("I worked it out again, and it's different"))
_fresh()
if __name__ == "__main__":
    bad = [r for r in af.results if not r[1]]
    for name, ok, got in af.results if "-v" in sys.argv else bad: print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{got[:300]}]"))
    print(f"{len(af.results) - len(bad)} of {len(af.results)} hold\n" + ("ALL PASSED" if not bad else f"{len(bad)} FAILED")); sys.exit(bool(bad))
