"""The sealed sets about several showings and about rows of data, scored: python scripts/check_learning.py FOLDER [showings tables]
Showings are made on the pretend Mac of tests/learning.py and go through the session itself; only the player is left out, and what it would have
been given is what counts. No model."""
import json, re, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.demo import data, place, saved, session, steps
from jarvis.demo.read import Wish
from tests.demonstrations import Agent, El, tree
from tests.learning import DELETE, RETURN, TAB, Showing, World

saved.progress = lambda: Path(tempfile.mkdtemp(prefix="jarvis-check-"))


class Screen(World):
    """A window with these buttons and a sheet, or a form with these fields."""
    def __init__(self, spots=(), fields=()):
        self.spots = spots
        super().__init__("form" if fields else "screen", fields)

    def draw(self):
        if self.kind == "form":
            return super().draw()
        kids = [El(role, label, box) for label, role, box in self.spots]
        kids.append(El("AXTable", "Entries", (0, 200, 1200, 1200), [El("AXRow", "", (0, 200 + 30 * r, 1200, 30), [El("AXCell", "", (150 * c, 200 + 30 * r, 150, 30), value=self.cells.get(f"{r},{c}", "")) for c in range(8)]) for r in range(40)]))
        self.trees[1] = tree(*kids, size=(1200, 1400))
        self.w[0]["box"] = (100, 100, 1200, 1400)
        self.link(self.trees[1])

    def els(self):
        if self.kind == "form":
            return super().els()
        return {f"{(e.box[1] - 200) // 30},{e.box[0] // 150}": e for e in self.walk(self.trees[1]) if e.role == "AXCell"}

    def click(self, x, y):
        if self.kind == "form":
            return super().click(x, y)
        el = self.at(100, x, y)
        self.cursor, self.fresh = next((k for k, v in self.els().items() if v is el), None), True

    def key(self, code, char):
        if self.kind == "form":
            return super().key(code, char)
        kind, self.kind = self.kind, "sheet"
        super().key(code, char)
        self.kind = kind


def spots(showings):
    """A place for every button; a label that takes the turn of one it never stands beside is the same place renamed."""
    out, at = {}, {}
    for one in showings:
        for i, s in enumerate(one):
            if (label := s.get("click")) is None or s.get("role") == "AXCell" or label in out:
                continue
            twin = next((o[i]["click"] for o in showings if len(o) == len(one) and o is not one and o[i].get("click") in out and o[i].get("role") == s.get("role")
                         and not any(x.get("click") == o[i]["click"] for x in one) and not any(x.get("click") == label for x in o)), None)
            out[label] = (label, s.get("role", "AXButton"), out[twin][2] if twin else (20 + 130 * (len(at) % 9), 10 + 45 * (len(at) // 9), 110, 30))
            at[out[label][2]] = 1
    return out


def make(s, world, do):
    show = Showing(world)
    do(show)
    s.recorder = show.r
    s.recorder.stop = getattr(s.recorder, "stop", lambda *a: None)
    s.wish = getattr(s, "wish", None) or Wish()
    s.earlier = (s.demo, s.wish, s.name) if s.demo else None
    s.demo = {**show.r.result(), "id": "d%d" % id(show)}
    return s._another() if s.earlier else ""


def begin(s, wish):
    played = []
    s.play = lambda demo, w, agent, name="", **k: played.append((demo, w, k)) or ""
    said = s._begin(s.demo, wish, Agent(), "", "go on")
    return said, played[0] if played else None


def texts_of(demo, values):
    """What is typed in a round with these values in it."""
    return [next((v for i, v in values.items() if x["from"] <= int(i) < x["to"]), x.get("text", "")) for x in steps.steps(demo["events"]) if x["do"] == "type" or x["e"]["k"] == "fill"]


def showings(q):
    where, s = spots(q["showings"]), session.Session()
    alone, order = [], ""
    for n, one in enumerate(q["showings"]):
        world = Screen([v for k, v in where.items() if any(x.get("click") == k for x in one)])
        def do(show):
            for x in one:
                if x.get("role") == "AXCell":
                    show.click(150 * x["col"] + 40, 200 + 30 * x["row"] + 12)
                elif "click" in x:
                    b = where[x["click"]][2]
                    show.click(b[0] + 40, b[1] + 12)
                elif "type" in x:
                    show.type(x["type"])
                else:
                    show.press({"tab": TAB, "return": RETURN, "delete": DELETE}[x["press"]])
        order = make(s, world, do) or order
        alone.append(len((s.demo or {}).get("showings", [0])) == n + 1)
    want, bad, got = q["expect"], [], {}
    got["same_task"] = all(alone) and not order
    learned = s.demo.get("learned") or {}
    said, played = ("", None) if order else begin(s, Wish(do="go", times=1))
    got["asks"] = bool(order or played is None)
    got["said"] = order or said
    got["rows"] = None if not learned else {"step": learned["by"]} if learned["rows"] and learned["by"] not in (1, None) else bool(learned["rows"])
    texts = [v["texts"] for v in (learned.get("vars") or {}).values() if v["kind"] == "text" and len(set(v["texts"])) > 1]
    got["varies"] = sorted(t[0] for t in texts)
    maybe = [x for x in steps.steps(s.demo["events"]) if x["e"].get("maybe") or x["e"].get("opt")]
    got["optional"] = len([x for x in maybe if x["do"] != "move"])
    got["next"] = texts_of(played[0], played[2]["fill"]["rounds"][0]) if played and played[2].get("fill") else None
    if got["same_task"] != want["same_task"] and not (not want["same_task"] and want["asks"] and got["asks"]):
        bad.append("same_task")
    if want["same_task"] and got["same_task"]:
        if want.get("rows") is not None and got["rows"] != want["rows"]: bad.append("rows")
        first = q["showings"][0]
        if got["varies"] != sorted(first[i].get("type", "") for i in want.get("varies") or []): bad.append("varies")
        if got["optional"] != len(want.get("optional") or []): bad.append("optional")
        if want.get("next") and not want["asks"] and got["next"] != want["next"]: bad.append("next")
        if got["asks"] != want["asks"]: bad.append("asks")
    return bad, got


def tables(q):
    path = Path(tempfile.mkdtemp(prefix="jarvis-check-")) / f"data.{q['format']}"
    path.write_text(q["file"])
    fields = [f"Field {chr(65 + i)}" for i in range(len(q["shown"][0]))]
    s = session.Session()
    for one in q["shown"]:
        def do(show):
            for f, text in zip(fields, one):
                show.field(f)
                show.type(text)
            show.add()
        make(s, Screen(fields=fields), do)
    left, wrong = [], data.wrong
    data.wrong = lambda *a: left.append(wrong(*a)) or left[-1]
    mac, place.Mac = place.Mac, lambda: Screen(fields=fields)
    try:
        wish = Wish(do="go")
        wish.known = {"source": {"kind": "file", "path": str(path)}}
        said, played = begin(s, wish)
    finally:
        data.wrong, place.Mac = wrong, mac
    got = {"said": said, "asks": played is None and said.endswith("?"), "rounds": [], "problems": sorted(r + 1 for r in left[-1]) if left else []}
    if played:
        demo, _, more = played
        for values in more["fill"]["rounds"]:
            got["rounds"].append(texts_of(demo, values))
    want = q["expect"]
    bad = ["asks"] if got["asks"] != want["asks"] else []
    if not want["asks"]:
        bad += [k for k in ("rounds", "problems") if got[k] != want[k]]
    return bad, got


def main():
    folder, out = Path(sys.argv[1]), {}
    for name in sys.argv[2:] or ("showings", "tables"):
        rows, right = [json.loads(l) for l in open(folder / f"{name}.jsonl") if l.strip()], 0
        out[name] = []
        for q in rows:
            try:
                bad, got = globals()[name](q)
            except Exception as e:  # a crash is a wrong answer
                bad, got = [f"{type(e).__name__}: {e}"], {}
            right += not bad
            out[name].append({"q": q, "wrong": bad, "got": got})
            if bad:
                print(f"  {q['id']} {q['why']}: {bad}\n      wanted {q['expect']}\n      got {got}")
        print(f"== {name}: {right}/{len(rows)}")
    Path("tmp/results").mkdir(parents=True, exist_ok=True)
    Path(f"tmp/results/learning-{folder.name}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
