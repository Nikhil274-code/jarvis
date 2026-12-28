"""Things shown by a picture (jarvis/demo/given.py, refs.py, library.py), from the panel's answer to the press. Nothing real is pressed or looked at: the
panel and the window are stand-ins; the helper process, the learning, the library and the watcher are the real ones.

    .venv/bin/python tests/references.py
"""
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.watching import H, W, Run, check, d, gem, ground, near, twice  # noqa: E402
from tests.demonstrations import Agent, until  # noqa: E402
from jarvis.demo import given, library, read, refs, session, sight, steps  # noqa: E402
from jarvis.demo.read import Wish  # noqa: E402
from jarvis.ui.show_me_freeze import save_picture  # noqa: E402

home = Path(tempfile.mkdtemp())
library.FOLDER = home / "references"
SAFARI = {"app": "Safari", "bundle": d.SAFARI, "title": "Page", "w": W, "h": H, "id": 1, "pid": 100, "box": [100, 100, W, H]}


def say(yes=True, demo=None, **got):
    """An agent whose model answers the question about pictures with got, and the one about showings with demo (or got)."""
    a = Agent(yes=yes)
    a.brain.write_text = lambda messages, max_tokens=0: json.dumps((got or {"do": "none"}) if messages[0]["content"].startswith(given.QUESTION[:60]) else demo or got) \
        if "with one word" not in messages[0]["content"] else "DEMONSTRATE, REPEAT, ACT"
    return a


def drawn(x=200, y=200, kind="is", **k):
    """A picture of the window as the panel hands it over, the thing marked."""
    f = Path(tempfile.mkstemp(suffix=".png", dir=home)[1])
    save_picture(refs.Picture(twice(gem(ground(), x, y, **k)), None, 2.0), f)
    return {"file": str(f), "box": [2 * (x - 26), 2 * (y - 24), 104, 100], "point": None, "kind": kind, "dots": 2.0, "from": "paste"}


class FakePanel:
    made = []

    def __init__(self, first, heard, over):
        self.first, self.heard, self.over, self.sent, self.open, self.took = first, heard, over, [], True, False
        self.proc = type("P", (), {"pid": -5})
        FakePanel.made.append(self)

    def send(self, m): self.sent.append(m)
    def close(self): self.end()

    def done(self, *examples, name=""):
        self.heard(self, {"done": {"name": name, "examples": list(examples)}})
        self.end()

    def end(self):
        self.open = False
        self.over(self)


class FakeReplay:
    """The player's side is tested with the real watcher in test_points_out and test_presses."""
    made, sees = [], []

    def __init__(self, job, about, changed, name="", guarded=False, command=None):
        self.job, self.about, self.changed, self.name, self.guarded, self.live, self.state = job, about, changed, name, guarded, True, "playing"
        self.why, self.trouble, self.failed, self.stopping, self.found, self.ended, self.started = "", "", "", 0, 0, 0.0, time.monotonic()
        self.over, self.proc = type("O", (), {"wait": lambda _s, _t=0: True}), type("P", (), {"pid": 1})
        FakeReplay.made.append(self)

    def order(self, do, **k):
        if do == "stop":
            self.live = False

    def ask(self): return {"step": 0}
    def pointed(self): return FakeReplay.sees
    def broken_off(self): return False


def fresh():
    s = session.Session()
    FakePanel.made.clear()
    FakeReplay.made.clear()
    return s


def test_library():
    a = refs.make("", [drawn()])
    library.save(a, "golden button")
    b = library.save({**library.load("golden button"), "exact": True}, "golden button")
    check("a second version, the first is kept", b["version"] == 2 and b["older"][0]["exact"] is False, b["version"])
    check("only the user can read it", (library.FOLDER / "golden-button.json").stat().st_mode & 0o777 == 0o600 and library.FOLDER.stat().st_mode & 0o777 == 0o700)
    check("only the marked part is kept, with a little around it", refs.shown(b["examples"][0]).pixels.shape[:2] == (196, 200), refs.shown(b["examples"][0]).pixels.shape)
    check("the version before it again", library.back("golden button")["exact"] is False and library.back("golden button")["exact"] is True)
    library.rename("golden button", "bonus coin")
    check("another name; the old one still finds it", [r["name"] for r in library.named("press the golden button")] == ["bonus coin"] and library.load("bonus coin")["id"] == a["id"])
    check("not found inside another word", library.named("my bonus coins") == [] and library.exact("coin") is None)
    now = time.time()
    check("the day it was given", len(library.on_day("the one I showed you today")) == 1 and not library.on_day("the one from yesterday") and len(library.on_day("the one from yesterday", now + 86400)) == 1)
    check("gone when deleted", library.delete("bonus coin") and not library.every() and not list(library.FOLDER.glob("*")))


def test_colours():
    e = refs.keep(drawn())
    f = home / "again.png"
    save_picture(refs.shown(e), f)
    apart = abs(refs.open_image(f).pixels.astype(int) - refs.shown(e).pixels.astype(int)).max()
    check("a kept picture opened again in the panel has the same colours", apart <= 1, apart)


def test_give():
    s = fresh()
    check("a new picture: the panel, without a word", s.command("Let me give you a reference image", say(do="give", **{"from": "panel"})) == "" and FakePanel.made[-1].first["open"] == "panel")
    FakePanel.made[-1].done(drawn())
    check("it is what was shown now", s.state() == "shown" and s.demo["events"][0]["of"] == s.given.ref["id"] and not s.replay)
    check("nothing is said, and nothing pressed", s.take_trouble() == "" and not FakeReplay.made)
    check("what to do is asked, not assumed", s.command("Look for this", say(demo={"do": "go", "each": "click"})) == s.ASK["each"] and not FakeReplay.made)
    check("... and the answer is taken", s.command("Just tell me", Agent()) == "" and FakeReplay.made[-1].job["each"] == "tell", FakeReplay.made and FakeReplay.made[-1].job["each"])
    s.stop()
    check("said outright: begun", s.command("Click this whenever it appears", say(demo={"do": "go", "each": "click"})) == "" and FakeReplay.made[-1].job["each"] == "click")
    job = FakeReplay.made[-1].job
    check("in the window in front", job["demo"]["app"]["name"] == "Safari" and job["demo"]["windows"][0]["id"] == 1)
    s.stop()
    s = fresh()
    s.command("Here's a picture, tap it whenever it shows up", say(do="give", each="click", **{"from": "clipboard"}))
    check("from the clipboard", FakePanel.made[-1].first["open"] == "paste")
    FakePanel.made[-1].done(drawn(), name="ruby")
    check("told along with the picture: begun when the panel has gone", FakeReplay.made and FakeReplay.made[-1].job["each"] == "click" and library.exact("ruby"))
    s.stop()
    s = fresh()
    s.command("Here's a picture, tap it whenever it shows up", say(do="give", each="click", **{"from": "panel"}))
    FakePanel.made[-1].end()
    check("cancelled: nothing begins", not FakeReplay.made and s.state() == "" and s.given.panel is None)
    s = fresh()
    check("a picture, or how you do it?", s.command("Jarvis, I want to show you something", say(do="give", **{"from": "unclear"})).startswith("A picture") and not FakePanel.made)
    check("... a picture", s.command("What it looks like", Agent()) == "" and FakePanel.made)
    s = fresh()
    phone = say(do="give", **{"from": "panel"})
    phone.from_phone = True
    check("not from the phone", "at the Mac" in s.command("Remember this picture", phone) and not FakePanel.made)


def test_later():
    s = fresh()
    check("a kept one is found by its name", s.command("Tell me whenever the ruby shows up", say(do="look", of="ruby", each="tell")) == "" and FakeReplay.made[-1].job["each"] == "tell")
    s.stop()
    s = fresh()
    check("by its day", s.command("Count the object I showed you today", say(do="look", of="today", each="count")) == "" and FakeReplay.made[-1].job["each"] == "count", FakeReplay.made)
    s.stop()
    check("one that isn't there", "no picture called emerald" in s.command("Look for the emerald I gave you", say(do="look", of="emerald")))
    check("which there are", s.command("Which pictures do you know?", say(do="list")) == "I know ruby.")
    s = fresh()
    check("shown again", s.command("Show me the ruby picture", say(do="see", of="ruby")) == "" and len(FakePanel.made[-1].first["examples"]) == 1 and Path(FakePanel.made[-1].first["examples"][0]["file"]).exists())
    p, folder = FakePanel.made[-1], Path(FakePanel.made[-1].first["examples"][0]["file"]).parent
    p.done(*p.first["examples"], drawn(300, 220, kind="not", colour=(60, 200, 60)), name="ruby")
    r = library.load("ruby")
    check("changed there: the same one, a new version", len(r["examples"]) == 2 and len(r["not"]) == 1 and r["version"] == 2, (r["version"], len(r["not"])))
    check("nothing is left behind of it", not folder.exists())
    check("taken back", s.command("Take that last example back", say(do="undo")) == "" and len(library.load("ruby")["examples"]) == 1)
    check("another name", s.command("Rename the ruby picture to red gem", say(do="rename", of="ruby", name="red gem")) == "" and library.exact("red gem"))
    check("deleting asks first", "keep it" in s.command("Delete the red gem", Agent('{"do": "forget", "of": "red gem"}', yes=False)) and library.exact("red gem"))
    s.command("Delete the red gem", say(do="forget", of="red gem"))
    check("... and is done on a yes", not library.exact("red gem"))


def test_examples():
    s = fresh()
    s.command("Use this image", say(do="give", **{"from": "panel"}))
    FakePanel.made[-1].done(drawn())
    s.command("Remember this as the golden button", say(do="name", name="golden button"))
    check("kept under a name, without a word", library.exact("golden button") and s.take_trouble() == "")
    s.command("Here's another example of it", say(do="more", kind="is"))
    check("the panel knows there are some already", FakePanel.made[-1].first["kept"] == 1)
    FakePanel.made[-1].done(drawn(colour=(60, 200, 60)))
    r = library.load("golden button")
    check("both colours are it now", len(r["looks"]) == 2 and len(r["examples"]) == 2, len(r["looks"]))
    s.command("This one looks similar, but ignore it", say(do="more", kind="not"))
    check("the next is one to ignore", FakePanel.made[-1].first["kind"] == "not")
    FakePanel.made[-1].done(drawn(kind="not", colour=(200, 60, 60)))
    check("one to ignore", len(library.load("golden button")["not"]) == 1)
    s.command("Only recognize this exact version", say(do="strict"))
    check("only this version", library.load("golden button")["exact"] is True)
    s.command("Undo that", say(do="undo"))
    check("and back", library.load("golden button")["exact"] is False)
    s.command("Use this other image", say(do="give", **{"from": "panel"}))
    FakePanel.made[-1].done(drawn(kind="is"), name="golden button")
    check("another thing under a name that's taken: not written over", "already have" in s.take_trouble() and len(library.load("golden button")["examples"]) == 3)
    library.delete("golden button")


def test_feedback():
    s = fresh()
    s.command("Use this image", say(do="give", **{"from": "panel"}))
    FakePanel.made[-1].done(drawn())
    s.command("Can you recognise it?", say(do="try"))
    check("only pointing out", FakeReplay.made[-1].job["each"] == "show")
    other = refs.keep(drawn(kind="is", colour=(60, 200, 60)))
    FakeReplay.sees = [{"example": other, "box": [400, 300, 50, 50], "sure": False}]
    check("no, that's wrong: learnt as one to ignore, and it goes on", s.command("No, that's wrong", say(do="wrong")) == "" and len(s.given.ref["not"]) == 1 and FakeReplay.made[-1].job["each"] == "show" and len(FakeReplay.made) == 2)
    check("the player has it too", len(FakeReplay.made[-1].job["demo"]["events"][0]["not"]) == 1)
    s.command("Undo", say(do="undo"))
    check("yes, that one: learnt as another example", s.command("Yes, that's the one", say(do="right")) == "" and len(s.given.ref["examples"]) == 2 and not s.given.ref["not"])
    FakeReplay.sees = [{**FakeReplay.sees[0], "sure": True}, {**FakeReplay.sees[0], "box": [10, 10, 40, 40]}]
    given.pointer = lambda: (0, 0)
    check("two of them: which one is asked", "more than one" in s.command("Ignore this one", say(do="wrong")) and not s.given.ref["not"])
    given.pointer = lambda: (420, 320)
    check("... unless the mouse is on it", s.command("Ignore this one", say(do="wrong")) == "" and len(s.given.ref["not"]) == 1)
    check("from pointing out to pressing only when told to", all(r.job["each"] == "show" for r in FakeReplay.made))
    s.command("Good, now click it every time", say(demo={"do": "change", "each": "click"}))
    check("... and then it does", FakeReplay.made[-1].job["each"] == "click", FakeReplay.made[-1].job["each"])
    s.stop()


def test_limits():
    was = given.front, session.given_front
    s = fresh()
    s.command("Use this image", say(do="give", **{"from": "panel"}))
    FakePanel.made[-1].done(drawn())
    session.given_front = lambda: ({**SAFARI, "app": "Roblox", "bundle": next(iter(steps.GAMES))}, "")
    check("a picture opens no way to click in a game", "account" in (s.command("Click it whenever it appears", say(demo={"do": "go", "each": "click"})) or "") and not FakeReplay.made)
    session.given_front = lambda: (None, "I don't look in Passwords. That one stays yours.")
    check("nor in an app that stays theirs", "stays yours" in (s.command("Tell me whenever this appears", say(demo={"do": "go", "each": "tell"})) or "") and not FakeReplay.made)
    given.front, session.given_front = was
    shown = s.demo
    s.demo = {**shown, "events": [{**shown["events"][0], "says": "Pay now"}, *shown["events"][1:]]}
    check("one that says Pay stays theirs", "stays yours" in (s.command("Click it whenever it appears", say(demo={"do": "go", "each": "click"})) or "") and not FakeReplay.made)
    s.demo = {**shown, "events": [{**shown["events"][0], "says": "Send"}, *shown["events"][1:]]}
    check("one that says Send: only so many times, and asked first", "how many times" in (s.command("Click it whenever it appears", say(demo={"do": "go", "each": "click"})) or "") and not FakeReplay.made)
    s = fresh()
    s.command("Use this image", say(do="give", **{"from": "panel"}))
    bad = home / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 400)
    p = FakePanel.made[-1]
    p.heard(p, {"test": {"examples": [{**drawn(), "file": str(bad)}]}})
    check("a damaged file: said in the panel", "note" in p.sent[-1], p.sent)
    p.end()


def reference(*examples, **more):
    return refs.make("", list(examples), **more)


def test_points_out():
    demo = refs.demo(reference(drawn()), SAFARI)
    r = Run((1.0, 9.0, 420, 300), (1.0, 9.0, 120, 330, {"colour": (60, 200, 60)}), see=demo["events"][0]["see"], each="show")
    there = lambda: next((t["there"] for t in reversed(r.told) if "there" in t), [])
    ok = until(lambda: there() and there()[0][4], 5)
    x, y, w, h, _ = there()[0] if there() else [0] * 5
    check("the frame is round it, in points of the screen", ok and near((0, x + w / 2 - 100, y + h / 2 - 100), 420, 300), there())
    r.order("piece")
    until(lambda: any("piece" in t for t in r.told), 2)
    got = next(t["piece"] for t in r.told if "piece" in t)
    check("a piece of the screen that can be learnt from", got and got[0]["sure"] and len(refs.build({**reference(drawn()), "examples": [got[0]["example"]]})["looks"]) >= 1, got and got[0]["box"])
    r.wait(10.5)
    check("gone: no frame", there() == [], there())
    r.stop()
    check("nothing was pressed", not r.presses() and not r.app.got, r.app.got)


def test_part():
    """A dark switch with a red knob, marked on a light page and on one as dark as the switch, where only the knob stands out: it is the switch all the same."""
    import cv2
    import numpy as np

    def page(ground):
        a = np.full((300, 400, 3), ground, np.uint8)
        cv2.rectangle(a, (140, 110), (259, 169), (45, 36, 33), -1)
        cv2.rectangle(a, (202, 116), (253, 163), (49, 49, 224), -1)
        cv2.rectangle(a, (225, 130), (230, 149), (255, 255, 255), -1)
        f = Path(tempfile.mkstemp(suffix=".png", dir=home)[1])
        save_picture(refs.Picture(a, None, 2.0), f)
        return {"file": str(f), "box": [134, 104, 132, 72], "point": None, "kind": "is", "dots": 2.0, "from": "paste"}
    wide = lambda *pages: sorted(int(np.ptp(np.nonzero(sight.unpack(k)["mask"])[1])) for k in refs.build(refs.make("switch", list(map(page, pages))))["looks"])
    alone, both, order = wide((42, 34, 31)), wide((236, 238, 240), (42, 34, 31)), wide((42, 34, 31), (236, 238, 240))
    check("on the dark page alone only its knob can be told", alone and alone[0] < 32, str(alone))
    check("with a picture on another page it is all of the switch", both and both[0] > 50 and order and order[0] > 50, f"{both} {order}")


def test_presses():
    demo = refs.demo(reference(drawn()), SAFARI)
    r = Run((1.2, 3.3, 420, 300), (5.4, 7.5, 90, 120), (5.0, 7.0, 300, 330, {"colour": (60, 200, 60)}), see=demo["events"][0]["see"]).wait(8.5).stop()
    p = r.presses()
    check("known from a picture alone: pressed once each time, and nothing like it", len(p) == 2 and near(p[0], 420, 300) and near(p[1], 90, 120), p)


def test_panel_process():
    """The real process: opened by a message, closed again; its folder goes."""
    over = []
    p = REAL_PANEL({"note": "never on the screen"}, lambda *_: None, over.append)
    folder = p.folder
    check("its folder is private", folder.stat().st_mode & 0o777 == 0o700, oct(folder.stat().st_mode))
    p.close()
    check("it ends when told, and its folder is gone", until(lambda: over, 8) and p.proc.poll() is not None and not folder.exists(), (p.proc.poll(), folder.exists()))


REAL_PANEL = given.Panel

if __name__ == "__main__":
    from jarvis import commitments, permissions
    commitments.DB, permissions.accessibility_granted, permissions.screen_recording_granted = home / "a.sqlite3", lambda: True, lambda: True
    given.Panel, session.Replay = FakePanel, FakeReplay
    session.Session._first_time = lambda *_: ""   # said once ever; tested in demonstrations.py
    given.front = session.given_front = lambda *_: (SAFARI, "")
    began = time.monotonic()
    for name, test in list(globals().items()):
        if name.startswith("test_") and (len(sys.argv) < 2 or name[5:] in sys.argv[1:]):
            try:
                test()
            except Exception:
                import traceback
                check(name, False, traceback.format_exc()[-900:])
    print(f"references: {d.good} passed, {d.bad} failed, {time.monotonic() - began:.0f} s")
    sys.exit(bool(d.bad))
