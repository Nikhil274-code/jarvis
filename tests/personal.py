"""Learning from the user, from the complaint to the lesson and back out again: the real modules on files of their own, no model.

    .venv/bin/python -m tests.personal
"""
import io, json, sys, tempfile, time
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis import corrections, experience as x, learned, learning, taught  # noqa: E402

HOME = Path(tempfile.mkdtemp())
failed = done = 0


def check(what, ok, got=""):
    global failed, done
    done += 1
    if not ok:
        failed += 1
        print(f"FAILED {what}: {got}")


def fresh():
    import shutil
    shutil.rmtree(HOME, ignore_errors=True)
    HOME.mkdir()
    x.FOLDER, x.TESTS, learned.PATH, taught.PATH, corrections.PATH = HOME / "learning", HOME / "tests", HOME / "learned.jsonl", HOME / "taught.jsonl", HOME / "corrections.jsonl"
    x._recent.clear()
    x._again = None
    learned._shown = learned._followed = ("", [])


def quiet(fn, *a, **k):
    with redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def did(said, tool=None, status="returned", source="model", reply="Done.", **args):
    calls = [{"tool": tool, "args": args, "status": status}] if tool else []
    i = quiet(x.record, said, calls, source, ["apps"], "m", reply=reply)
    quiet(learned.outcome, said, calls)
    return i


def row(i):
    return next(e for e in x.load() if e["id"] == i)


# ---- what is worth a look at all
fresh()
a = did("do it three times", source="code", reply="(Done, without a word.)")
b = did("What time is it?", reply="It is 6:46 PM.")
c = did("Nice shot.", reply="Always.")
d = did("Open Notes.", "open_app", "verified", name="Notes")
check("a demonstration order, the time and small talk teach nothing", [x.standing(row(i))[0] for i in (a, b, c)] == ["no"] * 3)
check("a tool that worked is no proof: it waits", x.standing(row(d))[0] == "review" and x.examples() == ([], []))

# ---- the second try
fresh()
a = did("Kabir, open Safari.", "open_chat", name="Kabir")
quiet(corrections.add, "said again", "Kabir, open Safari.", "...", said="Open Safari.")
b = did("Open Safari.", "open_app", "verified", name="Safari")
state, lesson = x.standing(row(a))
check("said again: what the second try did is offered for the first", state == "review" and lesson["calls"] == [{"tool": "open_app", "args": {"name": "Safari"}}], (state, lesson))
check("and waits for the user all the same", x.examples() == ([], []))
fresh()
a = did("Next.", "media_control", action="next")
quiet(corrections.add, "said again", "Next.", "...", said="Next.")
did("Next.", "media_control", action="next")
check("the same thing done twice shows nothing", x.standing(row(a))[0] == "no")
fresh()
a = did("Open the board.", "open_app", "failed", name="Board")
quiet(corrections.add, "said again", "Open the board.", "...", said="Open the board!")
x._again = (x._again[0], time.monotonic() - x.AGAIN_SECONDS - 1)
did("Open Trello.", "open_app", "verified", name="Trello")
check("a later request isn't taken for the second try", "second_try" not in row(a))

# ---- kinds of correction
check("the letter is read", [learned.kind_of(r) for r in ("A", "b.", "Answer: C", "D", "E", "I think", "")] == ["lasting", "hearing", "tool", "once", "none", "", ""], "")
fresh()
quiet(learned.record, "Open the board.", "open_app", {"name": "Trello"}, "verified", "lasting")
quiet(learned.record, "Paul Nakul.", "call_chat", {"name": "Nakul"}, "verified", "hearing")
check("a lesson helps with other words for the same", learned.note("Bring up the board.").count("Trello") == 1)
check("a misheard word helps only with the same words", not learned.similar("Paul Nakul Smith and son") and learned.similar("Paul Nakul."))
quiet(learned.record, "Take me to the usual site.", "open_url", {"url": "https://www.cricbuzz.com"})
quiet(learned.record, "Open the bank.", "open_url", {"url": "https://bank.example/in?token=abc"})
check("an address is a lesson, one with something behind the ? isn't", [e["said"] for e in learned.load()][-1] == "Take me to the usual site." and "token" not in learned.PATH.read_text())
quiet(learned.record, "Text Mom I failed.", "message_chat", {"name": "Mom", "message": "I failed"})
check("a message isn't", "failed" not in learned.PATH.read_text() + "".join(p.read_text() for p in x.FOLDER.glob("*.jsonl")))

# ---- contradiction, replacement, doubt, expiry
fresh()
quiet(learned.record, "Open the browser.", "open_app", {"name": "Safari"})
quiet(learned.record, "Open the browser.", "open_app", {"name": "Google Chrome"})
check("the newest lesson for the same words wins, the older is kept", [e["args"]["name"] for e in learned.load()] == ["Google Chrome"] and len(learned.every()) == 2)
learned.note("Open the browser.")
did("Open the browser.", "open_app", "verified", name="Google Chrome")
check("use is counted when the lesson was followed", learned.load()[0].get("used") == 1, learned.load())
quiet(corrections.add, "stopped", "Open the browser.")
check("silence asked for is no complaint", len(learned.load()) == 1)
learned.note("Open the browser.")
did("Open the browser.", "open_app", "verified", name="Google Chrome")
quiet(corrections.add, "told it was wrong", "Open the browser.", "")
check("a lesson that led to a complaint stops at once", not learned.load() and not learned.note("Open the browser.") and learned.every()[-1]["against"] == 1, learned.every())
g = learning.groups()[0]
check("and comes first in the review", g["key"] == "doubted" and g["rows"][0]["said"] == "Open the browser.", g)
quiet(learning.decide, g["rows"][0]["ids"], "right")
check("the user can put it back", len(learned.load()) == 1)
learned.note("Open the browser.")
did("Close it.", "quit_app", "verified", name="Safari")
quiet(corrections.add, "said again", "Close it.", "")
check("a complaint about something else doesn't touch it", len(learned.load()) == 1)
every = learned.every(); every[-1]["last"] = every[-1]["when"] = (datetime.now() - timedelta(days=learned.UNUSED_DAYS + 1)).strftime("%Y-%m-%d %H:%M"); learned.save(every)
check("unused for half a year: no longer offered, still there", not learned.load() and len(learned.every()) == 2)

# ---- the review
fresh()
ids = [did(s, "scroll", direction="down") for s in ("Scroll down.", "Keep going down.", "Scroll down.")] + [did("Open the notes app.", "open_app", "verified", name="Notes")]
g = learning.groups()
check("like with like, the same words on one line", [(y["title"], [r["times"] for r in y["rows"]]) for y in g] == [("Scroll", [2, 1]), ("Open app", [1])], g)
one = quiet(learning.decide, ids[:3], "right")
check("a whole group at once", [x.standing(row(i))[0] for i in ids] == ["proven"] * 3 + ["review"])
check("proven ones are examples, each once", sum(map(len, x.examples())) == 2, x.examples())
check("and serve requests like them", any("scroll" == e["tool"] for _, e in learned.similar("Keep going down please")))
two = quiet(learning.decide, ids[3:], "wrong")
check("rejected: neither example nor lesson", x.standing(row(ids[3]))[0] == "no" and not learned.similar("Open the notes app."))
learning.undo()
check("the last step taken back", x.standing(row(ids[3]))[0] == "review" and x.standing(row(ids[0]))[0] == "proven")
learning.undo()
check("and the one before it, with its lessons", [x.standing(row(i))[0] for i in ids] == ["review"] * 4 and not learned.load(), learned.load())
check("then there is nothing left to take back", learning.undo() is False)
quiet(learning.decide, ids[:1], "wrong"); quiet(learning.decide, ids[:1], "right")
check("the latest look counts", x.standing(row(ids[0]))[0] == "proven")
quiet(learning.decide, ids[3:], "meant", "Open Apple Notes in full screen")
check("what they meant is taught, the request itself is no example", taught.meant("open the notes app") == "Open Apple Notes in full screen" and x.standing(row(ids[3]))[0] == "no")
learning.undo()
check("taken back too", taught.meant("open the notes app") == "open the notes app")
try:
    learning.decide(ids, "meant"); check("an empty 'meant' is refused", False)
except ValueError:
    check("an empty 'meant' is refused", True)
quiet(taught.save, "deep work", means="Open Notes"); quiet(taught.save, "deep work", means="Open Books", batch="z")
taught.undo("z")
check("the lesson a review replaced counts again", taught.meant("deep work") == "Open Notes", taught._every())

fresh()
a, b = did("Open the board.", "open_app", "verified", name="Trello"), did("Open the board.", "open_app", "verified", name="Miro")
did("Open Mail.", "open_app", "verified", name="Mail")
g = learning.groups()
check("two answers to the same words are shown first, as a contradiction", g[0]["conflict"] and len(g[0]["rows"]) == 2 and not g[1]["conflict"], g)

# ---- forgetting
fresh()
a = did("Open Trello.", "open_app", "verified", name="Trello")
quiet(learning.decide, [a], "right"); quiet(taught.save, "the board", means="Open Trello"); quiet(corrections.add, "said again", "Open Trello.", "")
check("forgotten everywhere, for good", learning.forget("trello") >= 3 and "trello" not in "".join(p.read_text().lower() for p in HOME.rglob("*.jsonl")), [p.read_text() for p in HOME.rglob("*.jsonl")])
a = did("Open Mail.", "open_app", "verified", name="Mail")
learning.decide([a], "forget")
check("forget in the review deletes the record", not x.load())
a = did("Open Mail.", "open_app", "verified", name="Mail"); b = did("Open Notes.", "open_app", "verified", name="Notes")
quiet(learning.decide, [b], "right")
old = (datetime.now() - timedelta(days=x.KEEP_DAYS + 1)).isoformat(timespec="seconds")
for p in x.FOLDER.glob("*.jsonl"):
    p.write_text("".join(json.dumps({**e, "time": old}) + "\n" for e in map(json.loads, p.read_text().splitlines())))
check("after four months only what was approved is left", x.prune() == 1 and [e["request"] for e in x.load()] == ["Open Notes."])

# ---- does it help
fresh()
quiet(learned.record, "Open the board.", "open_app", {"name": "Trello"})
every = learned.every(); every[0]["when"] = (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M"); learned.save(every)
learned.note("Bring up the board."); did("Bring up the board.", "open_app", "verified", name="Trello")
learned.note("Get the board."); did("Get the board.", "open_app", "verified", name="Board"); quiet(corrections.add, "said again", "Get the board.", "")
m = learning.measure()
check("later requests like a lesson, and how many went wrong again", (m["like_a_lesson_later"], m["wrong_again"], m["used"], m["against"]) == (2, 1, 2, 1), m)
check("the summary can be read", "wrong again: 1" in learning.stats(), learning.stats())
check("files are only the user's to read", all(oct(p.stat().st_mode)[-2:] == "00" for p in [learned.PATH, *x.FOLDER.glob("*.jsonl")]))

print(f"{done - failed} of {done} right")
sys.exit(bool(failed))
