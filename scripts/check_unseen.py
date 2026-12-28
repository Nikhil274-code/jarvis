"""The sealed sets, scored: python scripts/check_unseen.py [FOLDER] [instructions amounts endings status unrelated corrections layouts]
Sentences are read by the real model (through tmp/with_models.sh); layouts need none. Writes every answer to tmp/results/, wrong or right."""
import json, sys, time
from collections import Counter
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.demo import edits, read, session, steps
from jarvis.demo.place import Place, Trouble, Wait, Finished
from tests.demonstrations import Desk, El, SAFARI, shown, win

folder = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/unseen")
SETS = [a for a in sys.argv[2:] if a[:2] != "--"] or ["layouts", "instructions", "amounts", "endings", "status", "unrelated", "corrections"]
R = ["inventory", "export photos", "weekly timesheet"] if folder.name in ("author2", "author3") else ["inventory update", "photo export", "weekly timesheet"]  # as the set's README says


def five():
    b = lambda label: {"role": "AXButton", "label": label, "dx": 5, "dy": 5, "w": 80, "h": 30}
    d = shown(("click", 0, 110, 115, b("New Entry")), ("key", 1, 46), ("key", 1.2, 34), ("key", 1.4, 37), ("key", 1.6, 40), ("key", 2.6, 48), ("click", 3.6, 210, 115, b("Next")), ("click", 4.6, 310, 115, b("Done")))
    for i, s in enumerate(edits.listed(d), 1):
        for e in d["events"][s["from"]:s["to"]]:
            e["o"] = i
    assert [steps.words(s, d) for s in edits.listed(d)] == ["click New Entry", "type \u201cmilk\u201d", "press tab", "click Next", "click Done"]
    return d


FIVE = five()
ABOUT = {"": "nothing is being watched or played.", "watching": "Jarvis is watching them show something.", "playing": "Jarvis is playing back what they showed.",
         "paused": "Jarvis is playing back what they showed, paused because: they asked.", "shown": f"they showed Jarvis something a moment ago ({steps.describe(FIVE, 4)[:160]}); it isn't being played."}
order = lambda d: [d["events"][s["from"]]["o"] for s in edits.listed(d)]


def near(a, b): return a is not None and abs(a - b) <= .02 * max(1, abs(b))


JUDGED = {"do", "each", "end", "seconds", "times", "gap", "speed", "extra", "pace", "op", "step", "aspect", "source", "for_now", "name"}


def same_span(want, got):
    """The same words, a little more or less of them (at least half): the sets' own rule for a source."""
    want, got = (s.replace(" dot ", ".") for s in (want, got))  # a file's name, written out or not
    return want in got or bool(got) and got in want and 2 * len(got.split()) >= len(want.split())


def judge(w, want) -> list[str]:
    if isinstance(want.get("op"), list):  # any of these will do
        return min((judge(w, {**want, "op": op}) for op in want["op"]), key=len)
    do = want["do"] if isinstance(want["do"], list) else [want["do"]]
    bad = [] if w.do in do else [f"do {w.do}"]
    if bad or w.do == "none":
        return bad
    if end := want.get("end"):
        k = end["kind"]
        got = "unclear" if w.unclear else w.until["kind"] if w.until else "duration" if w.seconds else "count" if w.times else "user" if w.forever else "nothing"
        if k == "user" and (w.until or w.unclear or w.do in ("go", "watch", "run") and not w.forever) or k not in ("user", got) and not (k in ("duration", "count") and getattr(w, {"duration": "seconds", "count": "times"}[k])) and not (k == "appears" and got in ("enabled", "text")):
            bad.append(f"end {got}")
        elif k not in ("user", "unclear", "duration", "count") and end.get("what") and w.until.get("what") and not (end["what"].lower() in w.until["what"].lower() or w.until["what"].lower() in end["what"].lower()):
            bad.append(f"what {w.until.get('what')}")
    for k in ("seconds", "times", "gap"):
        if k in want and not near(getattr(w, k) if k != "seconds" or not w.edits or w.seconds else w.edits[0].get("seconds"), want[k]):
            bad.append(f"{k} {getattr(w, k)}")
    if "speed" in want and not (near(w.speed, want["speed"]) or near(w.faster, want["speed"])):
        bad.append(f"speed {w.speed} {w.faster}")
    if "extra" in want and bool(w.extra) != want["extra"]:
        bad.append(f"extra {w.extra}")
    if "pace" in want and ((w.faster or w.speed or 1) > 1) != (want["pace"] == "up") or "pace" in want and (w.faster or w.speed or 1) == 1:
        bad.append(f"pace {w.faster}")
    if isinstance(want.get("op"), list):  # either is right
        want = {**want, "op": w.edits[0]["op"] if w.edits and w.edits[0]["op"] in want["op"] else want["op"][0]}
    if "op" in want and w.do != "skip":
        e = w.edits[0] if w.edits else {"op": "nothing", "steps": []}
        if want["op"] in ("rows", "same", "redo", "longer", "shorter", "wait"):
            if e["op"] != want["op"] or "step" in want and (5 if want["step"] == -1 else want["step"]) not in e["steps"]:
                bad.append(f"change {e}")
        elif e["op"] in ("nothing", "rows", "same", "redo", "longer", "shorter", "wait") or not e["steps"] or order(edits.apply(FIVE, e["op"], e["steps"])) != order(edits.apply(FIVE, want["op"], [len(edits.listed(FIVE)) if want["step"] == -1 else want["step"]] if isinstance(want["step"], int) else want["step"])):
            bad.append(f"change {e}")
    if "aspect" in want and w.do == "status" and w.aspect not in (want["aspect"] if isinstance(want["aspect"], list) else [want["aspect"]]):
        bad.append(f"aspect {w.aspect}")
    if "source" in want and not same_span(want["source"].lower(), w.source.lower()):
        bad.append(f"source {w.source!r}")
    if "each" in want and w.each != want["each"]:
        bad.append(f"each {w.each!r}")
    if want.get("for_now") and not w.for_now:
        bad.append("not for now")
    if "name" in want and w.do != "none" and want["name"].lower() not in (w.name or "").lower():
        bad.append(f"name {w.name}")
    return bad


def cause(seen, raw, want, bad) -> str:
    """Whose mistake it was: the net let it pass unread, the model misread it, or the code after it turned a right reading round."""
    if not bad:
        return ""
    do = want["do"] if isinstance(want["do"], list) else [want["do"]]
    return "net" if not seen else "after" if raw and read.parse(raw[0]).get("do", "none") in do and bad[0].startswith("do ") else "model" if bad[0].startswith("do ") else "detail"


def sentences(rows, model):
    raw = []
    ask = lambda p: (raw.append(model(p)), raw[-1])[1]
    for q in rows:
        raw.clear()
        said, state = q["said"], {"idle": ""}.get(q["state"], q["state"])
        t = time.monotonic()
        seen = bool(read.quick(said, state)) or read.might(said, state, R, FIVE if state in ("shown", "playing", "paused") else None, fresh=True)
        demo = FIVE if state in ("shown", "playing", "paused") else None
        w = read.understand(said, state, ABOUT[state], R, ask, demo, 3 if state in ("playing", "paused") else None) if seen else read.Wish()
        if w.do == "edit" and state == "" and "op" in q["expect"] and (e := edits.read(said, FIVE, None, ask)):  # of a saved routine: session._edit asks this next
            w.edits = (e,)
        bad = judge(w, q["expect"])
        yield q, bad, {"seen": seen, "cause": cause(seen, raw, q["expect"], bad), "raw": list(raw), **{k: v for k, v in vars(w).items() if v not in (None, "", False, ())}}, time.monotonic() - t


def corrections(rows, brain):
    class Agent:
        from_phone = False
        confirmer = type("Yes", (), {"ask": staticmethod(lambda q: True)})()
    Agent.brain = brain
    for q in rows:
        s, played, redo = session.Session(), [], []
        s.demo, s.demo_at = FIVE, time.monotonic()
        def play(demo, wish, agent, name="", rounds=0, paused=False, **k):
            played.append(demo)
            s.demo = demo  # what is playing is what the next sentence changes
            return ""
        s.play = play
        def watch(wish, replacing=None):
            redo.append(replacing[1] if replacing else None)
            return "Watching."
        s.watch = watch
        t, said = time.monotonic(), []
        for turn in q["turns"]:
            played.clear()
            said.append(s.command(turn, Agent()))
        demo, want, bad = played[-1] if played else s.demo or {**FIVE, "events": []}, q["expect"], []
        o = order(demo)
        pause = lambda d: {d["events"][x["from"]]["o"]: edits._pause(d, x) for x in edits.listed(d)}
        was, now = pause(FIVE), pause(demo)
        longer = sorted(i for i in o if o.index(i) and o[o.index(i) - 1] == i - 1 and now[i] > was[i] + .3)
        if o != want.get("order", o): bad.append(f"order {o}")
        if "longer" in want and longer != sorted({2 if i == 1 else i for i in want["longer"]}): bad.append(f"longer {longer}")
        if "rows" in want and bool(s.wish.rows) != want["rows"]: bad.append(f"rows {s.wish.rows}")
        if "redo" in want and want["redo"] and want["redo"] not in redo: bad.append(f"redo {redo}")
        if redo and not want.get("redo"): bad.append(f"redo {redo}")
        yield q, bad, {"said": said, "order": o, "longer": longer, "rows": s.wish.rows, "redo": redo}, time.monotonic() - t


def layouts(rows):
    from jarvis.demo import record
    def build(w):
        ids = {}
        def el(d):
            e = El(d["role"], d.get("label") or "", tuple(d["box"]), [el(k) for k in d.get("elements") or []], on=d.get("enabled", True), id=d.get("identifier") or "")
            ids[e] = d["id"]
            return e
        root = El("AXWindow", w.get("title") or "", (0, 0, *w["box"][2:]), [el(d) for d in w["elements"]])
        return Desk(win(1, box=tuple(w["box"]), title=w.get("title") or "", tree=root)), ids
    sheet = lambda desk: next((k.label for k in desk.trees[1].kids if k.role in ("AXSheet", "AXDialog")), None)
    for q in rows:
        t = time.monotonic()
        desk, ids = build(q["shown"])
        desk.ax_window(100, 1)
        el = next(e for e, i in ids.items() if i == q["click"])
        x, y, w, h = desk.frame(el)
        rec = record.Recorder({"pid": 100, "app": "Safari", "bundle": SAFARI, "id": 1}, desk)
        for kind, at in (("down", 1), ("up", 1.03)):
            rec.take(record.Raw(kind, at, x + w / 2, y + h / 2, pid=100))
        demo, had = rec.result(), sheet(desk)
        stages, at = [(0, q["now"])], 0
        for l in q.get("later") or []:
            at += l["after"]
            stages.append((at, l["now"]))
        now, place, hit, why, clock, n = None, None, None, "", 0.0, -1
        while clock <= 10.0 and hit is None:
            if n + 1 < len(stages) and clock >= stages[n + 1][0]:
                n += 1
                now, ids = build(stages[n][1])
                if (s := sheet(now)) is not None and s != had:
                    now.dialog = (-1, s)
                if place is None:
                    place = Place(demo, now)
                place.mac = now
                now.ax_window(100, 1)
            place._asked = (0.0, None)  # the clock here runs faster than the real one, which that answer is kept by
            try:
                px, py = place.ready(demo["events"][0])
                hit = now.at(100, px, py)
            except Wait as e:
                why = str(e)
            except (Trouble, Finished) as e:
                why = f"stopped: {e}"
                break
            clock += .1
        chain, e = [], hit
        while e is not None and e in ids:
            chain.append(ids[e])
            e = e.up
        ok = q["expect"] in chain if q["expect"] is not None else hit is None
        kind = [] if ok else ["pressed nothing"] if hit is None else ["PRESSED THE WRONG THING"]
        yield q, kind, {"pressed": chain[:1], "why": why, "known": demo["events"][0].get("a")}, time.monotonic() - t


def main():
    brain = ask = None
    out, table = {}, {}
    for name in SETS:
        rows = [json.loads(l) for l in open(folder / f"{name}.jsonl") if l.strip()]
        if name != "layouts" and brain is None:
            from jarvis.brain import make_local_brain
            from jarvis.config import load_config
            brain = make_local_brain(load_config()); brain.preload()
            ask = lambda p: brain.write_text(read.messages(p), max_tokens=90)
            ask("Say yes.")
        if part := next((a for a in sys.argv if a.startswith("--part=")), ""):  # --part=2/3: the second third of each file
            n, of = map(int, part[7:].split("/"))
            rows = rows[n - 1::of]
        got = list(layouts(rows) if name == "layouts" else corrections(rows, brain) if name == "corrections" else sentences(rows, ask))
        table[name] = (sum(not b for _, b, _, _ in got), len(got))
        took = sorted(t for *_, t in got)
        print(f"== {name}: {table[name][0]}/{table[name][1]}   middle {took[len(took) // 2]:.2f} s, 95% within {took[int(len(took) * .95)]:.2f} s", flush=True)
        if causes := Counter(g["cause"] for _, b, g, _ in got if b and "cause" in g):
            print(f"  wrong by cause: {dict(causes)}   questions a sentence {sum(len(g.get('raw', ())) for *_, g, _ in got) / max(1, len(got)):.2f}", flush=True)
        if "--totals" in sys.argv:   # a part kept back: only how many, so that nothing can be learned from it
            continue
        if left := {k for q, *_ in got for k in (q.get("expect") if isinstance(q.get("expect"), dict) else {})} - JUDGED - {"order", "longer", "rows", "redo"}:
            print(f"  NOT JUDGED: {sorted(left)}", flush=True)
        for q, bad, g, _ in got:
            if bad:
                print(f"  [{q.get('state') or 'idle'}] {q.get('said') or q.get('turns') or q.get('why')!r}\n      wanted {q['expect']}  wrong: {bad}  got {({k: v for k, v in g.items() if k != 'known'})}", flush=True)
        out[name] = [{"q": q, "wrong": b, "got": {k: str(v) for k, v in g.items()}, "s": round(t, 2)} for q, b, g, t in got]
    print({k: f"{a}/{b}" for k, (a, b) in table.items()})
    Path("tmp/results").mkdir(parents=True, exist_ok=True)
    Path(f"tmp/results/{time.strftime('%m-%d-%H%M%S')}-{folder.name}-{'-'.join(SETS)[:40]}.json").write_text(json.dumps(out, indent=1, default=str))


if __name__ == "__main__":
    main()
