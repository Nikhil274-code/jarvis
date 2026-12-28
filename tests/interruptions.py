"""Fifty playings interrupted at a random moment, the same moments each time (seeded). The real player against a pretend app: python -m tests.interruptions
For each: nothing stays held, nothing is sent after the stop, nothing went to another window, and the user's own keys aren't touched."""
import random
import sys
import threading
import time

from tests.demonstrations import Desk, El, NOTES, Run, button, shown, tree, until, win

KNOWN = {"role": "AXButton", "label": "Next", "dx": 30, "dy": 15, "w": 80, "h": 30}
page = lambda **k: tree(button("Next", 100, 100, **k), button("Other", 300, 100), button("More", 500, 100))
desk = lambda t=None: Desk(win(1, tree=t or page()), win(2, 200, "Notes", NOTES, (950, 100, 400, 400), "Note"))
mixed = lambda: shown(("click", 0, 130, 115, KNOWN), ("hold", .1, 13, .25), ("key", .45, 0), ("click", .55, 130, 115, KNOWN), ("hold", .65, 56, .2), ("key", .7, 1))


def one(kind: str, rng) -> tuple[bool, str, float]:
    d, at, more = desk(), rng.uniform(.05, 1.6), {}
    if kind == "waits for a button":
        d = desk(tree(button("Other", 300, 100), button("More", 500, 100), button("A", 0, 0)))
    if kind == "looks for a condition":
        more = {"until": {"kind": "appears", "what": "finished"}}
    if kind == "slow window":
        role = d.role
        d.role = lambda el: (time.sleep(.02), role(el))[1]
        more = {"until": {"kind": "appears", "what": "finished"}}
    r = Run(mixed(), d, **more)
    time.sleep(at)
    why = ""
    if kind == "key held":
        until(lambda: r.hand.held.keys, 3)
    elif kind == "button held":
        until(lambda: r.hand.held.buttons, 3)
    elif kind == "paused":
        r.order("pause")
        time.sleep(rng.uniform(0, .2))
    elif kind == "many orders":
        for _ in range(rng.randint(5, 25)):
            r.order(rng.choice(["pause", "resume", "skip", "restart", "last", "status"]))
            if rng.random() < .3:
                r.order("speed", x=rng.uniform(.2, 5))
            if rng.random() < .3:
                r.order("more", seconds=rng.uniform(1, 9))
    elif kind in ("other app in front", "window closed", "dialog", "locked", "permission gone", "screen unplugged"):
        {"other app in front": lambda: setattr(d, "f", 200), "window closed": lambda: d.w.pop(0), "dialog": lambda: setattr(d, "dialog", (9, "Save?")), "locked": lambda: setattr(d, "lock_", True),
         "permission gone": lambda: setattr(d, "allowed", False), "screen unplugged": lambda: setattr(d, "displays", ())}[kind]()
        ok = until(r.paused, 3)
        n = len(r.app.got)
        time.sleep(.3)
        if not ok or len(r.app.got) != n or r.hand.held.keys or r.hand.held.buttons or not r.app.balanced():
            why = f"went on or held something: paused {ok}, {len(r.app.got) - n} more"
    elif kind == "the user's own key down":
        r.theirs.add(13)
        time.sleep(.1)
    t = time.monotonic()
    r.stop()
    took, n = time.monotonic() - t, len(r.app.got)
    time.sleep(.06)
    if len(r.app.got) != n:
        why = why or "sent something after the stop"
    if kind != "the user's own key down" and not r.app.balanced():
        why = why or "left something down"
    if kind == "the user's own key down" and any(g[1] == "keyup" and g[2] == 13 and g[0] >= t for g in r.app.got):
        why = why or "let go of the user's own key"
    if any(g[1] == "down" and not (200 <= g[3] <= 280 and 200 <= g[4] <= 230) for g in r.app.got):
        why = why or f"clicked somewhere else: {[g[3:5] for g in r.app.got if g[1] == 'down'][:3]}"
    if kind == "waits for a button" and r.app.got:
        why = why or "pressed something while waiting"
    if r.t.is_alive() or took > .5:
        why = why or f"the stop took {took:.2f} s"
    return not why, why, took


def main():
    kinds = ["any moment"] * 10 + ["key held"] * 6 + ["button held"] * 5 + ["paused"] * 4 + ["many orders"] * 6 + ["waits for a button"] * 3 + ["looks for a condition"] * 3 + ["slow window"] * 3 + ["the user's own key down"] * 2 + \
        ["other app in front", "window closed", "dialog", "locked", "permission gone", "screen unplugged", "dialog", "other app in front"]
    done, lock = [], threading.Lock()
    todo = list(enumerate(kinds))

    def work():
        while True:
            with lock:
                if not todo:
                    return
                i, kind = todo.pop(0)
            got = one(kind, random.Random(1000 + i))
            with lock:
                done.append((i, kind, *got))
    ts = [threading.Thread(target=work) for _ in range(3)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    for i, kind, ok, why, took in sorted(done):
        if not ok:
            print(f"FAIL {i} {kind}: {why}")
    took = sorted(d[4] for d in done)
    print(f"{sum(d[2] for d in done)} of {len(done)} right; from the order to stop to all let go: middle {took[len(took) // 2] * 1000:.0f} ms, worst {took[-1] * 1000:.0f} ms")
    sys.exit(any(not d[2] for d in done))


if __name__ == "__main__":
    main()
