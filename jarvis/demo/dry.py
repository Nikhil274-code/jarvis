"""A Mac on which every window stays as it was shown, for playing without pressing anything (timing runs, tests)."""


class Thing(dict):
    __hash__ = object.__hash__


class Still:
    def __init__(self, demo):
        self.list = [{"id": i + 1, "pid": 100 + i, "app": w["app"], "title": w.get("title", ""), "layer": 0, "box": (0, 0, w["w"], w["h"]), "shown": True, "alpha": 1}
                     for i, w in enumerate(demo["windows"])]
        self.names = {100 + i: w["bundle"] for i, w in enumerate(demo["windows"])}
        self.at_front = 100
        self.known = [(e["x"], e["y"], Thing(e["a"])) for e in demo["events"] if e.get("a")]
        for e in demo["events"]:
            for k in ("near", "own", "twins", "nth", "id", "in", "value"):  # nothing stands around them here
                e.get("a", {}).pop(k, None)
            for k in ("did", "load", "f"):  # and nothing comes of what is pressed
                e.pop(k, None)

    def front(self): return self.at_front
    def windows(self, everywhere=False): return sorted(self.list, key=lambda w: w["pid"] != self.at_front)
    def window(self, number): return next((w for w in self.list if w["id"] == number), None)
    def bundle(self, pid): return self.names[pid]
    def bring(self, pid, number): self.at_front = pid
    def screens(self): return ((1, 0, 0, 1470, 956),)
    def locked(self): return False
    def may_press(self): return True
    def asking(self, pid): return None
    def owner(self, x, y): return None
    def focused(self, pid): return None
    def private(self, element): return False
    def at(self, pid, x, y): return next((a for ax, ay, a in self.known if abs(ax - x) < 1 and abs(ay - y) < 1), None)
    def role(self, element): return element["role"]
    def label(self, element): return element["label"]
    def identifier(self, element): return ""
    def children(self, element): return []
    def frame(self, element):
        x, y = next((x, y) for x, y, a in self.known if a is element)
        return (x - element["dx"], y - element["dy"], element["w"], element["h"])
    def enabled(self, element): return True
    def parent(self, element): return None
    def ax_window(self, pid, number): return None
    def picture(self, number, box): return None
