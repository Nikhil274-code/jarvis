"""How things stood when something was shown, and how they stand now: what tells a wait for the app from a wait of the user's own, and whether a
step had the result it had when it was shown.

    Eyes    the Mac during one look: nothing is asked twice, and a stop breaks the look off between two questions
    Seen    one look while the user is showing something; kept only until their next step
    load    on a step: its target wasn't there yet, or couldn't be pressed yet, a moment after the step before
    did     on a step: what came of it

Looks are taken at the user's own steps and, while nothing is being done, at a few moments after one. Nothing here runs on a clock of its own.
"""

import time

from jarvis.demo import know

GLANCE = (0.12, 1200)                  # seconds and elements a look while showing may take
AFTER = (0.35, 1.0, 2.5, 6.0, 15.0)    # seconds after a step at which it is looked whether the app is done
OWN = 2.0                              # seconds: a user who went on this long after everything was there had a reason; less is only a hand on its way
TOGETHER = {"role", "label", "enabled", "children"}
KEPT = TOGETHER | {"parent", "frame", "identifier"}


class Halted(Exception):
    """There is something more urgent than this look."""


class Eyes:
    def __init__(self, mac, halted=lambda: False):
        self.mac, self.halted, self.known = mac, halted, {}

    def fresh(self):
        self.known = {}

    def __getattr__(self, name):
        if not callable(ask := getattr(self.mac, name)):
            return ask
        if name not in KEPT:
            def answer(*a):
                if self.halted():
                    raise Halted
                return getattr(self.mac, name)(*a)
        else:
            def answer(element):
                if self.halted():
                    raise Halted
                key = (name, element)
                if key not in self.known:
                    if name in TOGETHER and (several := getattr(self.mac, "several", None)) and (got := several(element, name == "children")):
                        self.known.update({(k, element): v for k, v in got.items()})
                    else:
                        self.known[key] = getattr(self.mac, name)(element)
                return self.known[key]
        self.__dict__[name] = answer
        return answer


class Seen:
    def __init__(self, mac, pid, number, at):
        self.at, self.pid, self.number = at, pid, number
        self.windows = {w["id"]: w["title"] for w in mac.windows() if w["pid"] == pid and w["layer"] == 0 and w["box"][2] > 60}
        self.focus = mac.focused(pid)
        self.elements, self.names, self.off, self.controls = [], set(), set(), []
        root, most, end = mac.ax_window(pid, number), GLANCE[1], time.monotonic() + GLANCE[0]
        stack = [root] if root is not None else []
        while stack and len(self.elements) < most and time.monotonic() < end:
            self.elements.append(stack.pop())
            stack.extend(reversed(mac.children(self.elements[-1])))
        self.all = root is not None and not stack
        on = set()
        for e in self.elements:
            if time.monotonic() > end:
                stack = stack or [e]
                break
            if label := mac.label(e):
                control = mac.role(e) in know.CONTROLS
                (self.off if control and not mac.enabled(e) else on).add(know.plain(label))
                if control:
                    self.controls.append(label)
        self.names, self.off = on, self.off - on
        self.whole = self.all and not stack   # only then is what wasn't seen not there

    def had(self, e: dict, number: int, element) -> bool | None:
        """What this step was done to was there, and could be used. None: can't be told from this look."""
        if e["k"] == "key":
            return self.focus == element if element is not None and self.focus is not None else None
        if number != self.number:
            return None if number in self.windows else False
        name = know.plain((e.get("a") or {}).get("label") or "")
        if name in self.names or not name and element in self.elements:
            return True
        return False if name in self.off or self.whole and (name or element is not None) else None


def load(looks: list[Seen], e: dict, number: int, element, gap: float) -> dict | None:
    """{"own": seconds the user waited of their own accord once it was there, "gap": the whole wait as shown}, or None: the wait stays as it was."""
    if e.get("pop") or e.get("bar"):  # a look at the window doesn't show its menus
        return None
    before = [(s.at, s.had(e, number, element)) for s in looks]
    if not before or before[0][1] is not False or any(h is None for _, h in before):
        return None
    came = next((at for at, h in before if h), None)
    own = e["t"] - came if came is not None else 0.0
    return {"own": round(own, 2) if own >= OWN else 0, "gap": round(gap, 3)}


def did(before: Seen, after: Seen, e: dict, value) -> dict:
    """What came of a step, between two looks. value: (before, after) of a checkbox."""
    out = {}
    if new := [t for i, t in after.windows.items() if i not in before.windows]:
        out["window"] = new[0]
    if before.number not in after.windows:
        out["closed"] = True
    elif know.plain(after.windows[before.number]) != know.plain(before.windows.get(before.number, "")):
        out["title"] = after.windows[before.number]
    if value[0] != value[1] and None not in value:
        out["value"] = value[1]
    if before.number == after.number and before.whole and after.whole:
        a = e.get("a") or {}
        name = know.plain(a.get("label") or "")
        if name and a.get("twins") == 1 and name in before.names and name not in after.names | after.off:
            out["gone"] = True
        if new := [c for c in dict.fromkeys(after.controls) if know.plain(c) not in before.names | before.off]:
            out["new"] = new[:3]
    return out
