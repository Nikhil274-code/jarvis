"""Learning a task from several showings, and doing it with other values each time (jarvis/demo: align, data, task, session). Demonstrations are made
on a pretend Mac with a sheet and a form in it that take what is typed; what counts is what stands in them afterwards. The recorder, the player, its
process and the files are the real ones; nothing real is pressed.

    .venv/bin/python tests/learning.py [rows typed data resume sometimes another inserted order correct keep things running old pieces]
"""
import csv
import json
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.demo import align, data, edits, know, place, play, read, record, saved, session, steps, task  # noqa: E402
from jarvis.demo.read import Wish  # noqa: E402
from tests.demonstrations import SAFARI, Agent, Desk, El, tree, until, win  # noqa: E402

good = bad = 0
HOME = Path(tempfile.mkdtemp(prefix="jarvis-learning-"))
CODES = {v: k for k, v in steps.LETTERS.items()} | {" ": 49}
TAB, RETURN, DELETE = 48, 36, 51


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}", flush=True)


class World(Desk):
    """A sheet of 14 rows and 3 columns, a page of text, or a form with fields and an Add button that files what stands in them. Typing in a cell just chosen replaces it."""
    def __init__(self, kind="sheet", fields=("Name", "Email", "Amount"), popups=(), shift=0, file=None, spoil=None, unreadable=False):
        self.kind, self.fields, self.popups, self.shift, self.file, self.spoil, self.unreadable = kind, list(fields), list(popups), shift, file, spoil, unreadable
        self.cells, self.records, self.pressed, self.cursor, self.fresh, self.held = {}, [], [], None, True, set()
        super().__init__(win(1, app="Sheet", tree=tree()))
        self.draw()

    # what is on the screen
    def draw(self):
        value = lambda k: None if self.unreadable else self.cells.get(k, "")
        if self.kind == "sheet":
            kids = [El("AXTable", "Entries", (0, 40, 600, 560), [El("AXRow", "", (0, 40 + 40 * r, 600, 40), [El("AXCell", "", (200 * c, 40 + 40 * r, 200, 40), value=value(f"{r},{c}")) for c in range(3)]) for r in range(14)])]
        elif self.kind == "page":
            self.cursor = "page"
            self.page = self.page or El("AXTextArea", "", (0, 0, 800, 500))   # the same one for as long as the page is open
            self.page.value = value("page")
            kids = [self.page]
        elif self.kind == "cards":
            kids = [El("AXGroup", "", (0, 90 * i, 600, 80), [El("AXStaticText", f, (10, 90 * i + 10, 200, 20)), El("AXButton", "Open", (400, 90 * i + 10, 80, 30))]) for i, f in enumerate(self.fields)]
        else:
            kids = [El("AXTextField", f, (50, 60 + self.shift + 60 * i, 300, 30), value=value(f)) for i, f in enumerate(self.fields)]
            kids.append(El("AXButton", "Add", (50, 400 + self.shift, 80, 30)))
        if len(self.records) in self.popups and "Skip" not in self.pressed[-1:]:
            kids.append(El("AXButton", "Skip", (500, 500, 80, 30)))
        self.trees[1] = tree(*kids)
        self.link(self.trees[1])

    def els(self):
        out = {}
        for el in self.walk(self.trees[1]):
            if el.role == "AXCell":
                out[f"{(el.box[1] - 40) // 40},{el.box[0] // 200}"] = el
            elif el.role == "AXTextField":
                out[el.label] = el
            elif el.role == "AXTextArea":
                out["page"] = el
        return out

    def get(self, el, attribute): return self.document if attribute == "AXDocument" else None

    document = page = None

    def walk(self, el):
        yield el
        for k in el.kids:
            yield from self.walk(k)

    def focused(self, pid): return self.els().get(self.cursor)

    # what is done to it
    def click(self, x, y):
        el = self.at(100, x, y)
        if el.role == "AXButton":
            self.pressed.append(el.label + (f" {el.up.kids[0].label}" if self.kind == "cards" else ""))
            if el.label == "Add":
                self.records.append([self.cells.get(f, "") for f in self.fields])
                self.cells, self.cursor = {}, None
        elif self.kind == "cards":
            self.pressed.append(el.label)
        else:
            self.cursor, self.fresh = next((k for k, v in self.els().items() if v is el), None), True

    def key(self, code, char):
        k = self.cursor
        if self.kind == "page" and code == RETURN:
            self.cells[k] = self.cells.get(k, "") + "\n"
        elif code == TAB or code == RETURN:
            if k and self.kind == "sheet":
                r, c = map(int, k.split(","))
                self.cursor = f"{r},{c + 1}" if code == TAB else f"{r + 1},0"
            elif k and code == TAB:
                self.cursor = self.fields[(self.fields.index(k) + 1) % len(self.fields)]
            self.fresh = True
        elif k:
            was = "" if self.fresh and self.kind == "sheet" and code != DELETE else self.cells.get(k, "")
            self.cells[k] = was[:-1] if code == DELETE else was + (self.spoil or {}).get(char, char)
            self.fresh = False

    def post(self, e, x, y, keys, buttons):
        if e["k"] == "down":
            self.click(x, y)
        elif e["k"] == "key" and e["c"] not in steps.MODIFIERS:
            self.key(e["c"], e.get("u") or ("a" if self.kind == "page" and e["c"] == 0 else e.get("s")) or "")
        elif e["k"] not in ("down", "key"):
            return
        self.draw()
        if self.file:
            self.save()

    def save(self):
        new = Path(self.file + ".new")
        new.write_text(json.dumps({k: getattr(self, k) for k in ("kind", "fields", "popups", "shift", "cells", "records", "pressed", "cursor", "fresh", "file", "spoil", "unreadable")}))
        os.replace(new, self.file)

    def load(self):
        for k, v in json.loads(Path(self.file).read_text()).items():
            setattr(self, k, v)
        self.draw()
        return self

    def column(self, c, n=14): return [self.cells.get(f"{r},{c}", "") for r in range(n)]


class Showing:
    """The user's hands: what they do reaches the pretend app and the recorder."""
    def __init__(self, world, recorder=None):
        self.world, self.t, self.r = world, 1.0, recorder or record.Recorder({"pid": 100, "app": "Sheet", "bundle": SAFARI, "id": 1}, world)

    def take(self, kind, **k):
        self.r.take(record.Raw(kind, self.t, pid=100, **k))

    def click(self, x, y, wait=0.1):
        self.t += wait
        self.take("down", x=100 + x, y=100 + y)
        self.world.click(100 + x, 100 + y)
        self.world.draw()
        self.t += 0.02
        self.take("up", x=100 + x, y=100 + y)
        return self

    def cell(self, r, c, dx=0): return self.click(200 * c + 60 + dx, 40 + 40 * r + 20)
    def field(self, name, dx=0): return self.click(100 + dx, 75 + self.world.shift + 60 * self.world.fields.index(name))
    def add(self): return self.click(80, 415 + self.world.shift)

    def press(self, code, char="", wait=0.03):
        self.t += wait
        self.take("key", code=code, text=char)
        self.world.key(code, char)
        self.world.draw()
        self.t += 0.01
        self.take("keyup", code=code)
        return self

    def type(self, text):
        for c in text:
            self.press(CODES.get(c, 50), c)
        return self

    def tab(self): return self.press(TAB)
    def enter(self): return self.press(RETURN)
    def back(self, n):
        for _ in range(n):
            self.press(DELETE)
        return self

    def wander(self):
        for i in range(30):
            self.t += 0.02
            self.take("move", x=300 + i * 3, y=300 + i, mx=3, my=1)
        return self


jobs = []


class Pretend(session.Replay):
    """The real player in its real process, over the pretend app."""
    def __init__(self, job, *a, **k):
        jobs.append(job)
        super().__init__(job, *a, **k, command=lambda file: [sys.executable, __file__, "player", World.now.file, file])


def player(world_file, state_file):
    world = World()
    world.file = world_file
    world.load()
    play.Events = play.Mac = lambda: world
    play.Watch.start = lambda self: True
    play.main(state_file)


def fresh(**k):
    """A session, and the pretend app it works in."""
    world = World(file=tempfile.mkstemp(dir=HOME)[1], **k)
    world.save()
    World.now = world
    place.Mac = lambda: world
    return session.Session(), world


def show(s, world, does, said=None, wish=None):
    """ "Watch me", what the user does, "that's it" (or "that's it, start" with a wish)."""
    do(s, Wish(do="watch"))
    hands = Showing(world, s.recorder)
    does(hands)
    world.save()
    return do(s, wish or Wish(do="done"), said or "that's it")


def do(s, wish, said="do it", yes=True):
    agent = Agent(yes=yes)
    reply = s._do(wish, s.state(), saved.every(), said, agent, s._asker(agent), saved)
    s.told = agent.confirmer.asked
    return reply


def answer(s, said, yes=True):
    """Goes the way every sentence goes; no model is there, so only an open question can take it."""
    return s.command(said, Agent(yes=yes))


def ended(s, seconds=20):
    if s.replay is None or not s.replay.over.wait(seconds):
        return None
    return World.now.load()


def table(name, *rows):
    path = HOME / name
    with open(path, "w", newline="") as f:
        csv.writer(f).writerows(rows)
    return str(path)


# ---- which row comes next -------------------------------------------------------------------------------------------------------
def test_rows():
    one = lambda r, text="ok": lambda h: h.cell(r, 1).type(text)
    s, w = fresh()
    show(s, w, one(1))
    show(s, w, lambda h: h.wander().cell(2, 1, dx=31).wander().type("ok"))
    show(s, w, one(3))
    check("three showings of one task are taken for that", s.demo.get("learned", {}).get("n") == 3 and s.demo["learned"]["by"] == 1, s.demo.get("learned"))
    check("each showing is kept as it was recorded", len(s.demo["showings"]) == 3 and all("learned" not in d for d in s.demo["showings"]), "")
    reply = do(s, Wish(do="go", times=4))
    w = ended(s)
    check("rows 1, 2, 3 shown: it goes on with 4 to 7, without a question", reply is not None and w.column(1) == [""] + ["ok"] * 7 + [""] * 6, (reply, w.column(1)))
    do(s, Wish(do="go", times=2))
    w = ended(s)
    check("two more: 8 and 9, none done over", w.column(1) == [""] + ["ok"] * 9 + [""] * 4 and w.pressed == [], w.column(1))

    s, w = fresh()
    for r in (1, 3, 5):
        show(s, w, one(r))
    do(s, Wish(do="go", times=3))
    w = ended(s)
    check("every second row, shown three times: 7, 9, 11", [r for r, x in enumerate(w.column(1)) if x] == [1, 3, 5, 7, 9, 11], w.column(1))
    s, w = fresh()
    for r in (1, 3):
        show(s, w, one(r))
    asked = do(s, Wish(do="go", times=2))
    check("shown only twice: one question", "leave out" in asked and s.replay is None, asked)
    answer(s, "every row please")
    w = ended(s)
    check("and the answer is what it does", [r for r, x in enumerate(w.column(1)) if x] == [1, 3, 4, 5], w.column(1))
    s, w = fresh()
    for r in (4, 1, 9):
        show(s, w, one(r))
    asked = do(s, Wish(do="go", times=2))
    check("no pattern in the rows: asked, nothing pressed", asked == s.ASK["row"] and s.replay is None, asked)
    s, w = fresh()
    for r in (13, 12, 11):
        show(s, w, one(r))
    do(s, Wish(do="go", times=30))
    w = ended(s)
    check("upwards: to the first row, and no further", w.column(1) == ["ok"] * 14 and "no more rows" in s.replay.why, (w.column(1), s.replay.why))


def test_typed():
    s, w = fresh()
    for r, n in ((0, "1"), (1, "2"), (2, "3")):
        show(s, w, lambda h: h.cell(r, 0).type(n))
    do(s, Wish(do="go", times=3))
    w = ended(s)
    check("1, 2, 3 in rows one to three: 4, 5, 6 below them", w.column(0, 7) == ["1", "2", "3", "4", "5", "6", ""], w.column(0))
    s, w = fresh()
    show(s, w, lambda h: [h.cell(r, 0).type(d) for r, d in enumerate(("30/01/2026", "31/01/2026", "01/02/2026"))])
    do(s, Wish(do="go", times=2))
    w = ended(s)
    check("dates go on by the day, written as they were", w.column(0, 6) == ["30/01/2026", "31/01/2026", "01/02/2026", "02/02/2026", "03/02/2026", ""], w.column(0))
    s, w = fresh()
    show(s, w, lambda h: [h.cell(r, 0).type(d) for r, d in enumerate(("7", "8"))])
    asked = do(s, Wish(do="go", times=2))
    check("7 and 8 only: asked whether that goes on", asked == s.ASK["go_on"] and s.replay is None, asked)
    answer(s, "Yes.")
    w = ended(s)
    check("yes: 9 and 10", w.column(0, 5) == ["7", "8", "9", "10", ""], w.column(0))
    s, w = fresh()
    show(s, w, lambda h: [h.cell(r, 0).type(d) for r, d in enumerate(("tea", "milk"))])
    asked = do(s, Wish(do="go", times=2))
    check("two words with nothing between them: asked where the next come from", asked == s.ASK["values"] and s.replay is None, asked)
    answer(s, "from this list: rice, salt and oil")
    w = ended(s)
    check("a list said as the answer: twice was said, so two of them", w.column(0, 6) == ["tea", "milk", "rice", "salt", "", ""], w.column(0))


PEOPLE = [["Name", "Email", "Amount"], ["Ann", "ann@x.com", "12"], ["Bob", "bob@x.com", "7"], ["", "", ""], ["Cid", "cid@x.com", "30"], ["Bob", "bob@x.com", "7"],
          ["Dan", "", "5"], ["Eve", "eve@x.com", "lots"], ["Fay", "fay@x.com", "1,250.50"], ["Gus", "gus@x.com", "9"]]
RIGHT = [["Ann", "ann@x.com", "12"], ["Bob", "bob@x.com", "7"], ["Cid", "cid@x.com", "30"], ["Fay", "fay@x.com", "1,250.50"], ["Gus", "gus@x.com", "9"]]
fill_in = lambda *row: lambda h: h.field("Name").type(row[0]).tab().type(row[1]).tab().type(row[2]).add()


def test_data():
    s, w = fresh(kind="form")
    path = table("people.csv", *PEOPLE)
    show(s, w, fill_in(*PEOPLE[1]))
    reply = do(s, Wish(do="go", source=path))
    w = ended(s)
    check("the rest of the file, an empty row passed over, the wrong ones left out, none twice", w.records == RIGHT, w.records)
    check("what is wrong with the file is said before it starts, by row and not by what is in it",
          "Row 7 has no Email" in reply and "row 8 has something else than a number in Amount" in reply and "Row 6 is the same as row 3" in reply and not any(x in reply for x in ("Dan", "Eve", "lots", "bob")), reply)
    lines = next(saved.progress().glob("*.jsonl")).read_text()
    check("the ledger holds no values and only the user can read it", not any(x in lines for x in ("Bob", "cid@", "1,250")) and oct(next(saved.progress().glob("*.jsonl")).stat().st_mode)[-3:] == "600", lines[:300])
    reply = do(s, Wish(do="go", source=path), yes=False)
    check("the same file once more: asked first, and a no enters nothing", "already" in s.told[0] and World.now.load().records == RIGHT, (reply, s.told))

    s, w = fresh(kind="form", fields=("Amount", "Email", "Name"))
    show(s, w, lambda h: h.field("Amount").type("12").field("Email").type("ann@x.com").field("Name").type("Ann").add())
    do(s, Wish(do="go", source=path, times=2))
    w = ended(s)
    check("fields in another order than the columns; twice is two rows", w.records == [["12", "ann@x.com", "Ann"], ["7", "bob@x.com", "Bob"], ["30", "cid@x.com", "Cid"]], w.records)

    from openpyxl import Workbook
    book = Workbook()
    for r in (["When", "Who", "Paid"], ["x", "Ann", 5], ["y", "Bob", 1200.5], ["z", "Cid", 80]):
        book.active.append(r)
    book.save(HOME / "paid.xlsx")
    s, w = fresh(kind="form", fields=("Who", "Paid"))
    show(s, w, lambda h: h.field("Who").type("ANN").tab().type("5").add())
    do(s, Wish(do="go", source=str(HOME / "paid.xlsx")))
    w = ended(s)
    check("a workbook, and names in capitals as they were shown", w.records == [["ANN", "5"], ["BOB", "1200.5"], ["CID", "80"]], w.records)

    book.create_sheet("Prices")
    for r in (["Item", "Phone"], ["pen", "11"], ["cup", "12"], ["jar", "13"]):
        book["Prices"].append(r)
    book.save(HOME / "budget.xlsx")
    s, w = fresh(kind="form", fields=("What",))
    show(s, w, lambda h: h.field("What").type("0").add())
    had, data.FOLDERS = data.FOLDERS, [HOME]
    try:
        do(s, Wish(do="go", source="the phone column in the prices tab of my budget workbook"))
        w = ended(s)
        found = data.find("budget workbook", None, whole="go down the prices tab in my budget workbook and use each figure")
        check("the tab is known from the rest of the sentence too", found.get("tab") == "Prices", found)
        check("the tab and the column they named, though what was shown stands in neither", w.records == [["0"], ["11"], ["12"], ["13"]], w.records)
        try:
            data.find("the costs tab of my budget workbook", None)
            asked = ""
        except data.Which as e:
            asked = str(e)
        check("a tab it hasn't got: asked, not another one taken", "Which tab" in asked, asked)
    finally:
        data.FOLDERS = had
    check("lists as they are spoken", [data.items(x) for x in ("onions, then leeks, then garlic", "ann, one for ben, one for chloe", "tea, coffee and sugar", "one, two and three")] ==
          [["onions", "leeks", "garlic"], ["ann", "ben", "chloe"], ["tea", "coffee", "sugar"], ["one", "two", "three"]],
          [data.items(x) for x in ("onions, then leeks, then garlic", "ann, one for ben, one for chloe", "tea, coffee and sugar", "one, two and three")])

    s, w = fresh(kind="form", fields=("City",))
    show(s, w, lambda h: h.field("City").type("Rome").add())
    do(s, Wish(do="go", source="Berlin, Paris and Oslo"))
    w = ended(s)
    check("a list that was said, without the one shown in it", w.records == [["Rome"], ["Berlin"], ["Paris"], ["Oslo"]], w.records)

    s, w = fresh()
    show(s, w, lambda h: h.cell(2, 0).type("Ann").tab().type("12"))
    data._clipboard = lambda: "Name\tAmount\nAnn\t12\nBob\t7\nCid\t30\n"
    do(s, Wish(do="go", source="the table I copied"))
    w = ended(s)
    check("copied rows into a sheet: each in the row below", (w.column(0, 6), w.column(1, 6)) == (["", "", "Ann", "Bob", "Cid", ""], ["", "", "12", "7", "30", ""]), (w.column(0), w.column(1)))

    s, w = fresh(kind="form", fields=("One", "Two"))
    same = table("same.csv", ["Cost", "Price"], ["5", "5"], ["6", "8"], ["7", "9"])
    show(s, w, lambda h: h.field("One").type("5").tab().type("x").add())
    asked = do(s, Wish(do="go", source=same))
    check("two columns it could be: one question that names them", "Cost or Price" in asked and s.replay is None, asked)
    asked = answer(s, "the price")
    check("what isn't in the file is asked about too", asked and "same each time" in asked and s.replay is None, asked)
    answer(s, "the same each time")
    w = ended(s)
    check("then it enters the right column", w and w.records == [["5", "x"], ["8", "x"], ["9", "x"]], w and w.records)

    fruit = table("fruit.csv", ["Fruit"], ["apple"], ["pear"])
    for said, want in (("yes, that's a heading", [["milk"], ["apple"], ["pear"]]), ("no, do it too", [["milk"], ["Fruit"], ["apple"], ["pear"]])):
        s, w = fresh(kind="form", fields=("Name",))
        show(s, w, lambda h: h.field("Name").type("milk").add())
        asked = do(s, Wish(do="go", source=fruit))
        check("one column that begins with a word nobody typed: is it a heading?", "heading" in asked and s.replay is None, asked)
        answer(s, said)
        w = ended(s)
        check(f"told {said!r}", w and w.records == want, w and w.records)

    s, w = fresh(kind="form", fields=("Name",), spoil={"b": "#"})
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    do(s, Wish(do="go", source="abc and aac"))
    check("a field that takes something else than was typed: it stops there and says so", until(lambda: s.state() == "paused") and "isn't the Name" in s.replay.why and World.now.load().records == [["Ann"]], s.replay.why)
    s.stop()
    s.replay.over.wait(3)
    s, w = fresh(kind="form", fields=("Password",))
    show(s, w, lambda h: h.field("Password").type("Ann").add())
    check("nothing from a list goes into a password field", "type anything" in (do(s, Wish(do="go", source="abc and aac")) or "") and s.replay is None, "")
    s, w = fresh(kind="form", fields=("Name",), unreadable=True)
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    do(s, Wish(do="go", source="abc and aac"))
    w = ended(s)
    check("a field that can't be read back: entered, and counted as not checked", w.records[1:] == [["abc"], ["aac"]] and s.replay.told["status"]["checked"] == [0, 2], (w.records, s.replay.told))


def test_resume():
    path = table("long.csv", ["Name", "Email", "Amount"], *[[f"P{i}", f"p{i}@x.com", str(i)] for i in range(1, 9)])
    want = [[f"P{i}", f"p{i}@x.com", str(i)] for i in range(1, 9)]
    clicks = lambda h: h.field("Name").type("P1").field("Email").type("p1@x.com").field("Amount").type("1").add()

    def stopped_at(does, records, cells, **k):
        s, w = fresh(kind="form", **k)
        show(s, w, does)
        do(s, Wish(do="go", source=path))
        check("(it got that far)", until(lambda: len(w.load().records) == records and cells(w.cells), 20))
        s.stop()
        s.replay.over.wait(3)
        return s, w.load()
    s, w = stopped_at(clicks, 3, lambda c: c.get("Name") == "P4" and c.get("Email") == "p4@x.com")
    check("stopped in the third round", len(w.records) == 3 and w.cells.get("Name") == "P4", (w.records, w.cells))
    reply = do(s, Wish(do="resume"), "continue from where you stopped")
    if reply and "middle" in reply:  # it was stopped in the middle of a value
        check("the stop fell inside a value, and it asks", False, reply)
    w = ended(s, 30)
    check("goes on inside that row: every row once, no value twice", w.records == want, w.records)

    s, w = stopped_at(fill_in("P1", "p1@x.com", "1"), 3, lambda c: c.get("Email", "").startswith("p4"))
    half = dict(w.cells)
    w.cells, w.cursor = {}, None  # the user clears the form
    w.save()
    asked = do(s, Wish(do="resume"), "continue from where you stopped")
    check("stopped inside a value: it asks about that one row and presses nothing", "middle of row 5" in asked and not s.replay.live, (asked, half))
    answer(s, "that one again from the start")
    w = ended(s, 30)
    check("then every row stands there once", w.records == want, w.records)

    # Jarvis is gone and comes back: only the files are left.
    s, w = fresh(kind="form")
    show(s, w, clicks)
    do(s, Wish(do="save", name="guest list"))
    do(s, Wish(do="go", source=path))
    check("(it got that far)", until(lambda: len(w.load().records) == 3 and w.cells.get("Name") == "P4" and "Email" in w.cells and w.cells["Email"] == "p4@x.com", 20))
    os.kill(s.replay.proc.pid, 9)
    s.replay.over.wait(3)
    s = session.Session()
    w.load().cells, w.cursor = {}, None
    w.save()
    asked = answer(s, "Continue where you left off")
    check("after a crash of the player and a restart: it knows the routine and the row, and asks about the half one", asked and "middle of row 5" in asked, asked)
    check("asked first, by its name", s.command("Continue where you left off", Agent(yes=False)) is None and World.now.load().records == want[:3], "")
    check("the same words about something else aren't taken", answer(s, "Continue the story where you left off") is None and answer(s, "go on, where is the station") is None, "")
    asked = answer(s, "Continue where you left off")
    answer(s, "Do that one again")
    w = ended(s, 30)
    check("every row once", w and w.records == want, w and w.records)

    s, w = fresh(kind="form")
    show(s, w, clicks)
    do(s, Wish(do="go", source=path, times=2))
    ended(s)
    table("long.csv", ["Name", "Email", "Amount"], *want, ["New", "new@x.com", "99"])
    reply = do(s, Wish(do="go", source=path))
    w = ended(s, 30)
    check("the file grew meanwhile: said, and only what wasn't entered is", "changed since" in reply and w.records == want + [["New", "new@x.com", "99"]], (reply, w.records))

    s, w = fresh()
    show(s, w, lambda h: h.cell(1, 0).type("a").cell(1, 1).type("b"))
    show(s, w, lambda h: h.cell(2, 0).type("a").cell(2, 1).type("b"))
    do(s, Wish(do="go", times=5))
    check("(it got that far)", until(lambda: w.load().cells.get("5,0") == "a", 20))
    s.stop()
    s.replay.over.wait(3)
    do(s, Wish(do="resume"), "carry on from where you stopped")
    w = ended(s)
    check("without a file: goes on in the row it was in", w.column(0, 9) == ["", *["a"] * 7, ""] and w.column(1, 9) == ["", *["b"] * 7, ""], (w.column(0), w.column(1)))

    # Stopped at any moment at all, and told to go on: nothing lost, nothing twice.
    import random
    chance, wrong, asks = random.Random(7), [], 0
    for turn in range(4):
        s, w = fresh(kind="form")
        show(s, w, clicks if turn % 2 else fill_in("P1", "p1@x.com", "1"))
        do(s, Wish(do="go", source=path))
        for _ in range(3):
            until(lambda: s.replay.state == "playing" or not s.replay.live)
            time.sleep(chance.uniform(0, .6))
            if not s.replay.live:
                break
            s.stop()
            s.replay.over.wait(3)
            if not s.replay.broken_off():
                break
            asked = do(s, Wish(do="resume"), "continue from where you stopped")
            if s.asked:
                asks += 1
                w.load().cells, w.cursor = {}, None
                w.save()
                answer(s, "that one again")
        w = ended(s, 30)
        if not w or w.records != want + [["New", "new@x.com", "99"]]:
            wrong.append((turn, w and w.records))
    check("stopped up to three times each at any moment: every row once", not wrong, (len(wrong), asks, wrong[:2]))
    print(f"  asked about a half-entered row {asks} times")


def test_sometimes():
    path = table("four.csv", ["Name"], ["Ann"], ["Bob"], ["Cid"], ["Dan"], ["Eve"])
    s, w = fresh(kind="form", fields=("Name",), popups=(1, 3))
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    show(s, w, lambda h: h.click(540, 515).field("Name").type("Bob").add())
    asked = do(s, Wish(do="go", source=path))
    check("a click that was there only once: one question that names it", "Skip" in asked and "only when it is there" in asked and s.replay is None, asked)
    answer(s, "only when it's there")
    w = ended(s)
    check("pressed when it is there, passed over when it isn't", w.records == [["Ann"], ["Bob"], ["Cid"], ["Dan"], ["Eve"]] and w.pressed == ["Add", "Skip", "Add", "Add", "Skip", "Add", "Add"], (w.records, w.pressed))

    s, w = fresh()
    show(s, w, lambda h: h.cell(1, 0).type("tea").back(2).type("wo").back(2).type("ea"))
    d = s.demo
    show(s, w, lambda h: h.wander().cell(2, 0).type("tea"))
    check("letters taken back and typed anew are the same text", s.demo["learned"]["n"] == 2 and not task.varying(s.demo) and not align.open_steps(s.demo), s.demo.get("learned"))
    check("the recording keeps them", d["events"] == s.demo["showings"][0]["events"] and sum(e.get("c") == DELETE for e in d["events"]) == 8, "")
    do(s, Wish(do="go", times=1))
    w = ended(s)
    check("and what is played is the text as it ended", w.column(0, 5) == ["", "tea", "tea", "tea", ""], w.column(0))


def test_another():
    """Something else shown after a task was repeated, in the same window: text and Return are in every task, they don't make it a further showing."""
    page = lambda w: w.cells.get("page", "").split("\n")[:-1]
    s, w = fresh(kind="page")
    show(s, w, lambda h: h.click(400, 250).type("test").enter())
    do(s, Wish(do="go", times=3))
    w = ended(s)
    check("a line typed on a page, three times more", page(w) == ["test"] * 4, page(w))
    show(s, w, lambda h: h.type("zoe").enter())
    asked = do(s, Wish(do="go", known={"source": {"kind": "list", "text": "Anna, Ben and Chloe"}}), "do the same for Anna, Ben and Chloe")
    w = ended(s)
    check("another line without the click: the names, with no question about the click before", not asked and page(w)[4:] == ["zoe", "Anna", "Ben", "Chloe"], (asked, page(w)))

    for clicks in (True, False):
        s, w = fresh(kind="page")
        does = lambda text: lambda h: (h.click(400, 250) if clicks else h).type(text).enter()
        show(s, w, does("hello"))
        do(s, Wish(do="go", times=2))
        w = ended(s)
        show(s, w, does("bye"))
        asked = do(s, Wish(do="go", times=2))
        w = ended(s)
        check(f"shown, repeated, then another text shown the same way ({clicks=}): that one is repeated", not asked and page(w) == ["hello"] * 3 + ["bye"] * 3, (asked, page(w)))

    s, w = fresh(kind="page")
    show(s, w, does("tea"))
    show(s, w, does("jam"))
    asked = do(s, Wish(do="go", times=2))
    check("two showings with nothing played between them: still asked what to type next", asked == s.ASK["values"], asked)
    s, w = fresh(kind="page")
    show(s, w, does("INV-1041"))
    do(s, Wish(do="go", times=1))
    w = ended(s)
    show(s, w, does("INV-1042"))
    do(s, Wish(do="go", times=2))
    w = ended(s)
    check("a number that goes on is a further showing, played between or not", page(w)[-2:] == ["INV-1043", "INV-1044"], page(w))


def test_inserted():
    """Text another program puts in: whole phrases or letters on one key event, whatever that key would type itself."""
    page = lambda w: w.cells.get("page", "")
    def put_in(h, *texts, gap=.05):
        for text in texts:
            h.t += gap
            h.take("key", code=0, text=text, given=True)
            for c in text:
                h.world.key(RETURN if c == "\n" else 0, c)
            h.world.draw()
            h.take("keyup", code=0)
        return h
    for name, texts in (("a phrase", ["hello jarvis"]), ("letter by letter", list("hello")), ("accents and another script", ["café नमस्ते"]), ("two lines", ["one\ntwo"]), ("two phrases at once", ["hello ", "you"])):
        s, w = fresh(kind="page")
        show(s, w, lambda h: put_in(h, *texts, gap=.002).enter())
        times = 1 if name == "two lines" else 2   # for more, two lines are two rounds, as when they are typed: it asks what comes next
        do(s, Wish(do="go", times=times))
        w = ended(s)
        check(f"{name}: repeated as it was", page(w) == ("".join(texts) + "\n") * (times + 1), repr(page(w)))
    s, w = fresh(kind="page")
    show(s, w, lambda h: put_in(h, "hello jarviss").back(1).enter())
    check("one letter of a phrase taken back", steps.describe(align.clean(s.demo)) == "type \u201chello jarvis\u201d; press return", steps.describe(align.clean(s.demo)))
    s, w = fresh(kind="page")
    show(s, w, lambda h: put_in(h, "4111 1111 1111 1111").enter())
    check("a card number put in at once isn't kept", "4" not in json.dumps([e.get("s", "") + e.get("u", "") for e in s.demo["events"]]) and any(e["k"] == "you" for e in s.demo["events"]), s.demo["events"])
    s, w = fresh(kind="page")
    w.w[0]["bundle"] = "net.whatsapp.WhatsApp"
    show(s, w, lambda h: put_in(h, "hi\n"))
    check("a line end inside it is a Return: in a chat it sends, so it is asked about", [d for _, d, _ in steps.dangers(s.demo)] == ["ask"], steps.describe(s.demo))
    OPTION, SHIFT, CAPS = 0x80000, 0x20000, 0x10000
    check("what the key itself types is left to the key", not any(record.given(*x) for x in (("a", "a", 0), ("A", "a", SHIFT), ("A", "a", CAPS), ("@", "2", SHIFT), ("å", "a", OPTION), ("", "e", 0), ("\r", "\r", 0), ("\x01", "a", 0x40000), ("é", "e", 0, True))), "")
    check("what it doesn't is known", all(record.given(*x) for x in (("hello", "a", 0), ("h", "a", 0), ("H", "a", 0), ("H", "a", SHIFT), ("@", "a", 0), ("अ", "a", 0), ("\n", "a", 0))), "")


def test_slips():
    """A click made twice by an impatient hand, a pop-up closed once, a button with a count in its name."""
    b = lambda label, x, role="AXButton": {"role": role, "label": label, "dx": 5, "dy": 5, "w": 80, "h": 30, "x": x}
    from tests.demonstrations import shown
    def one(*what):
        return shown(*[("click", i, 100 + a["x"], 115, {k: v for k, v in a.items() if k != "x"}) for i, a in enumerate(what)])
    learn = lambda *all_: align.learn([one(*x) for x in all_])["demo"]
    names = lambda d: [s["e"]["a"]["label"] for s in steps.steps(d["events"]) if s["do"] == "click"]
    A, B, C = b("Refresh", 10), b("Copy", 200), b("Not Now", 400)
    d = learn((A, B), (A, A, B), (A, B))
    check("a click made twice once is a slip", names(d) == ["Refresh", "Copy"] and not align.open_steps(d), names(d))
    d = learn((A, A, B), (A, A, B), (A, B))
    check("made twice more often than not, it is a step to ask about", len(align.open_steps(d)) == 1, names(d))
    T = b("Urgent", 10, "AXCheckBox")
    d = learn((T, B), (T, T, B), (T, B))
    check("a switch turned back is no slip", len(align.open_steps(d)) == 1, names(d))
    d = learn((A, B), (A, C, B), (A, B))
    check("a pop-up closed once: closed when it is there, without a question", "Not Now" in names(d) and not align.open_steps(d) and any(e.get("opt") for e in d["events"]), names(d))
    d = learn((A, b("Next (2 of 9)", 200)), (A, b("Next (3 of 9)", 200)))
    check("a count in the name doesn't make it another button", not d["learned"]["vars"], d["learned"])
    check("other numbers are names, and nothing that sends counts as the same",
          [know.counted(*x) for x in (("Basket $4.50", "Basket $9.00"), ("Invoice 101", "Invoice 102"), ("Delete (3)", "Delete (4)"), ("(3)", "(4)"))] == [True, False, False, False], "")


def test_order():
    s, w = fresh(kind="form")
    show(s, w, lambda h: h.field("Name").type("a").field("Email").type("b").field("Amount").type("c").add())
    asked = show(s, w, lambda h: h.field("Amount").type("c").field("Email").type("b").field("Name").type("a").add())
    check("another order isn't made into one task: it asks", asked == s.ASK["order"] and "learned" not in s.demo, asked)
    answer(s, "the way I did it first")
    check("and takes the one that was said", steps.words(steps.steps(s.demo["events"])[0], s.demo) == "click Name", steps.describe(s.demo))
    s, w = fresh(kind="form")
    show(s, w, lambda h: h.field("Name").type("a").tab().type("b").add())
    show(s, w, lambda h: h.click(540, 300).enter().click(300, 550))
    check("two tasks that have nothing to do with each other stay two", "learned" not in s.demo and len(steps.steps(s.demo["events"])) == 3, steps.describe(s.demo))


def test_correct():
    s, w = fresh(kind="form")
    path = table("three.csv", *PEOPLE[:3], ["Cid", "cid@x.com", "30"])
    show(s, w, fill_in(*PEOPLE[1]))
    show(s, w, fill_in(*PEOPLE[2]))
    whole = steps.describe(s.demo)
    do(s, Wish(do="edit", for_now=True, edits=({"op": "remove", "steps": [4, 5]},)))
    do(s, Wish(do="go", source=path))
    w = ended(s)
    until(lambda: steps.describe(s.demo) == whole, 2)
    check("left out for this run only: gone in that run, there again after it", w.records[2:] == [["Cid", "30", ""]] and steps.describe(s.demo) == whole and "learned" in s.demo, (w.records, steps.describe(s.demo)))

    s, w = fresh()
    show(s, w, lambda h: h.cell(1, 0).type("a").cell(1, 2).type("z"))
    show(s, w, lambda h: h.cell(2, 0).type("a").cell(2, 2).type("z"))
    do(s, Wish(do="edit", edits=({"op": "redo", "steps": [4]},)))
    Showing(w, s.recorder).type("q")
    w.save()
    do(s, Wish(do="done"))
    do(s, Wish(do="go", times=2))
    w = ended(s)
    check("one step of joined showings done differently: the others stay", w.column(0, 6) == ["", "a", "a", "a", "a", ""] and w.column(2, 6)[3:5] == ["q", "q"], (w.column(0), w.column(2)))
    do(s, Wish(do="undo"))
    check("and taken back", [x["text"] for x in steps.steps(s.demo["events"]) if x["do"] == "type"] == ["a", "z"], steps.describe(s.demo))
    do(s, Wish(do="undo"))
    check("taken back once more: the first showing alone", "learned" not in s.demo and len(steps.steps(s.demo["events"])) == 4, s.demo.keys())

    s, w = fresh(kind="form", fields=("Name",))
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    s.demo["events"] = [{**e, "a": {**e["a"], "label": "Send"}} if (e.get("a") or {}).get("label") == "Add" else e for e in s.demo["events"]]
    do(s, Wish(do="go", source="Bob and Cid"), yes=False)
    check("what sends asks first, with how often, also from a list", s.told and "2 times" in s.told[0] and s.replay is None, s.told)


def test_keep():
    s, w = fresh()
    show(s, w, lambda h: h.cell(1, 0).type("a"))
    do(s, Wish(do="save", name="marks"))
    show(s, w, lambda h: h.cell(2, 0).type("a"))
    do(s, Wish(do="save"), "remember that")
    r = saved.exact("marks")
    check("another showing of a kept routine is a new version of it, with both showings", r["version"] == 2 and len(r["demo"]["showings"]) == 2 and r["demo"]["learned"]["by"] == 1 and r["task"]["each_time"] == "the next row", r["version"])
    check("back to the version before", saved.back("marks") and "learned" not in saved.exact("marks")["demo"], "")
    check("which keeps the joined one among the older", "learned" in saved.exact("marks")["older"][0]["demo"], "")
    s2 = session.Session()
    w.load().cells = {}
    w.save()
    saved.back("marks")
    s2.wish = s2._take_up(saved.exact("marks"))
    do(s2, Wish(do="go", times=2))
    w = ended(s2)
    check("run from the file it does what was learned", w.column(0, 6) == ["", "", "", "a", "a", ""], w.column(0))


    # The same routine with next week's file.
    s, w = fresh(kind="form")
    show(s, w, fill_in(*PEOPLE[1]))
    show(s, w, fill_in(*PEOPLE[2]))
    do(s, Wish(do="go", source=table("week1.csv", *PEOPLE[:3], ["Cid", "cid@x.com", "30"])))
    ended(s)
    do(s, Wish(do="save", name="weekly entry"))
    s = session.Session()
    do(s, Wish(do="run", name="weekly entry", source=table("week2.csv", ["Amount", "Name", "Email"], ["1", "Hal", "hal@x.com"], ["2", "Ida", "ida@x.com"])), "run my weekly entry with week2.csv")
    w = ended(s)
    check("next week's file, its columns in another order: known by their names, from its first row on", w.records[-2:] == [["Hal", "hal@x.com", "1"], ["Ida", "ida@x.com", "2"]] and len(w.records) == 5, w.records)
    check("its own file stays the one it had", saved.exact("weekly entry")["how"]["known"]["source"]["path"].endswith("week1.csv") and saved.exact("weekly entry")["version"] == 1, saved.exact("weekly entry")["how"])


def test_things():
    names = ("Ann", "Bob", "Cid", "Dan", "Eve")
    s, w = fresh(kind="cards", fields=names)
    for i in (0, 1):
        show(s, w, lambda h: h.click(440, 90 * i + 25))
    do(s, Wish(do="go", times=9))
    w = ended(s)
    check("the button in the first card, then in the second: the others in turn, and it ends", w.pressed == [f"Open {n}" for n in names] and s.replay.why.startswith("finished"), (w.pressed, s.replay.why))
    s, w = fresh(kind="cards", fields=names)
    for i in (0, 2):
        show(s, w, lambda h: h.click(50, 90 * i + 20))
    asked = do(s, Wish(do="go", times=3))
    check("other names clicked each time, without a pattern: asked", asked == s.ASK["target"] and s.replay is None, asked)
    s, w = fresh(kind="cards", fields=names)
    for i in (0, 2):
        show(s, w, lambda h: h.click(50, 90 * i + 20))
    do(s, Wish(do="go", source=table("who.csv", ["Id", "Who"], ["1", "Ann"], ["2", "Cid"], ["3", "Eve"], ["4", "Bob"])))
    w = ended(s)
    check("or taken from a file that says which", w.pressed == ["Ann", "Cid", "Eve", "Bob"], w.pressed)
    s, w = fresh(kind="form", fields=("Name", "City", "Email"), popups=(0,))
    show(s, w, lambda h: h.click(540, 515).field("Name").type("a").field("City").type("c").wander().click(300, 550).add())
    show(s, w, lambda h: h.field("Name").type("a").field("City").type("c").field("Email").type("b").click(300, 550).add())
    asked = do(s, Wish(do="go", times=2))
    check("each did something the other didn't: both are asked about at once", "Skip" in asked and "click Email" in asked, asked)
    answer(s, "every time")
    check("and are both in it, in their places", [steps.words(x, s.demo) for x in edits.listed(s.demo)][:7] == ["click Skip", "click Name", "type \u201ca\u201d", "click City", "type \u201cc\u201d", "click Email", "type \u201cb\u201d"], steps.describe(s.demo))
    s.stop()
    s.replay.over.wait(3)

    # What is open on the screen.
    s, w = fresh(kind="form", fields=("Name",))
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    rows = [El("AXRow", "", (0, 20 * i, 100, 20), [El("AXStaticText", t, (0, 20 * i, 100, 20))]) for i, t in enumerate(("Ann", "Bob", "Cid"))]
    other = win(2, 200, "Numbers", "com.apple.Numbers", (950, 100, 300, 300), "Guests")
    w.w.append({k: v for k, v in other.items() if k != "tree"})
    w.trees[2] = El("AXWindow", "Guests", (0, 0, 300, 300), [El("AXTable", "", (0, 0, 300, 300), rows)])
    do(s, Wish(do="go", source="the spreadsheet I have open"))
    w = ended(s)
    check("the table in the other window", w.records == [["Ann"], ["Bob"], ["Cid"]], w.records)
    w.document = "file://" + table("guests of mine.csv", ["Ann"], ["Zoe"]).replace(" ", "%20")
    check("or the file that window shows", data.opened(w, {1})[2] == "guests of mine.csv", "")


def test_running():
    path = table("ten.csv", ["Name"], *[[f"N{i}"] for i in range(10)])
    s, w = fresh(kind="form", fields=("Name", "Note"))
    show(s, w, lambda h: h.field("Name").type("N0").tab().type("x").add())
    do(s, Wish(do="go", source=path))
    if s.asked:
        answer(s, "the same each time")
    until(lambda: len(w.load().records) == 4, 20)
    asked = do(s, Wish(do="edit", edits=({"op": "remove", "steps": [4]},)), "leave out the note")
    if asked:
        answer(s, "that one again from the start")
    w = ended(s, 30)
    names = [r[0] for r in w.records]
    check("a step left out while it runs: the rows after go on without it, none lost, none twice", names[:4] == ["N0", "N1", "N2", "N3"] and w.records[-1] == ["N9", ""] and len({n[-2:] for n in names}) == 10 == len(names), w.records)

    s, w = fresh()
    show(s, w, lambda h: h.cell(1, 0).type("a").cell(1, 1).type("b"))
    show(s, w, lambda h: h.cell(2, 0).type("a").cell(2, 1).type("b"))
    do(s, Wish(do="go", times=4, speed=0.3))
    until(lambda: w.load().cells.get("4,0") == "a", 20)
    do(s, Wish(do="edit", edits=({"op": "rows", "steps": []},)), "do the next row instead")
    w = ended(s)
    check("the next row instead: this one is left as it is", w.column(0, 8) == ["", "a", "a", "a", "a", "a", "a", ""] and w.column(1, 8) == ["", "b", "b", "b", "", "b", "b", ""], (w.column(0), w.column(1)))

    s, w = fresh(kind="form", fields=("Name",))
    show(s, w, lambda h: h.field("Name").type("Ann").add())
    do(s, Wish(do="go", times=50))
    until(lambda: s.replay.state == "playing")
    s.replay.order("pause")
    until(lambda: s.state() == "paused")
    now = s.replay.ask()
    s.replay.ask = lambda: {**now, "rounds": 1, "stuck": {"step": 2, "why": "There's more than one Add now.", "looking for": "the Add button"}}
    said = s._status("paused", "waiting")
    check("where it is stuck, in one sentence: which step, why, and what it looks for", said == "Step 3 of 3, click Add: There's more than one Add now. I'm looking for the Add button.", said)
    s.stop()
    s.replay.over.wait(3)


def test_old():
    """A routine as the version before this one wrote it: loaded, listed and played as it was."""
    s, w = fresh()
    h = Showing(w)
    h.cell(3, 0).type("old")
    demo = h.r.result()
    w.cells = {}
    w.save()
    saved.FOLDER.mkdir(parents=True, exist_ok=True)
    old = {"format": 1, "name": "old one", "task": {"app": "Sheet"}, "description": "types", "app": demo["app"], "demo": demo, "how": {"times": 3, "forever": False, "exact": False, "rows": True}, "taught": 1.0, "version": 1,
           "older": [], "needs": ["Accessibility"], "dangers": [], "last_worked": None, "runs": 0, "failures": []}
    (saved.FOLDER / "old-one.json").write_text(json.dumps(old))
    do(s, Wish(do="run", name="old one"))
    w = ended(s)
    check("an old routine plays as before, from the row it was shown in", w.column(0, 8) == ["", "", "", "old", "old", "old", "", ""], w.column(0))
    check("and its file is still one", until(lambda: saved.exact("old one")["runs"] == 1) and saved.exact("old one")["demo"] == demo, "")


def test_pieces():
    b = lambda label, x=10: ({"role": "AXButton", "label": label}, (x, 10, (800, 600)))
    like = lambda p, q: align._like(p[0], q[0], p[1], q[1]) >= align.SURE
    check("a button renamed where it stood is the same one; elsewhere, or when only one of them sends, it isn't",
          [like(b("Save"), b("Save entry")), like(b("Save"), b("Save entry", 300)), like(b("Save"), b("Save and send")), like(b("Next"), b("Print"))] == [True, False, False, False], "")
    check("a value goes on: numbers, codes, dates, months; not a list of words",
          [f and f(1) for f in map(data.going_on, (["1", "2", "3"], ["INV-009", "INV-010"], ["5 Nov 2026", "5 Dec 2026"], ["31/12/2026", "01/01/2027"], ["1.5", "2.0"], ["tea", "jam"], ["1", "2", "4"], ["a", "b"], ["Y", "Z"], ["Fri", "Sat"], ["June", "August"]))]
          == ["4", "INV-011", "5 Jan 2027", "02/01/2027", "2.5", None, None, "c", None, "Sun", "October"], "")
    check("two values that settle it, and two that may be chance", [data.sure(v) for v in (["INV-1041", "INV-1042"], ["7", "8"], ["Mon", "Tue"], ["a", "b"], ["10", "20"])] == [True, False, True, False, False], "")
    check("what a field says after typing", [data.landed(*x) for x in (("", "Berlin", "Berlin"), ("", "Berlin", "Ber"), ("10", "110", "1"), ("5", "5", "5"), ("old", "new", "new"), ("", "", "x"))] == [True, False, True, True, True, False], "")
    check("a list as it is spoken", [data.items(x) for x in ("use this list: a, b and c", "Berlin and Rome")] == [["a", "b", "c"], ["Berlin", "Rome"]], "")
    data.FOLDERS = [HOME]
    table("guest list.csv", ["a"], ["b"])
    check("a file by its name", data.find("the guest list csv", World.now)["path"].endswith("guest list.csv"), "")


if __name__ == "__main__":
    if sys.argv[1:2] == ["player"]:
        player(*sys.argv[2:4])
        sys.exit()
    from jarvis import commitments, permissions
    saved.FOLDER, commitments.DB = HOME / "routines", HOME / "a.sqlite3"
    permissions.accessibility_granted = lambda: True
    record.Recorder.start = lambda self: True
    session.Replay = Pretend
    parts = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_")}
    for name in sys.argv[1:] or parts:
        began, was = time.monotonic(), good
        parts[name]()
        print(f"{name}: {good - was} right, {time.monotonic() - began:.0f} s", flush=True)
    print(f"{good} passed, {bad} failed")
    sys.exit(bool(bad))
