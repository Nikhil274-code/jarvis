"""The battery run of scripts/measure_energy.py on pretend readings: its order, what it refuses, what it throws out, going on after a stop, and
that it says no more than the numbers do. Measures nothing, asks nobody; a second.

    .venv/bin/python tests/energy_measure.py [-v]
"""
import io
import json
import random
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import measure_energy as m  # noqa: E402

good = bad = 0


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok or "-v" in sys.argv:
        print(("ok   " if ok else "FAIL ") + name + ("" if ok else f"   [{str(got)[:400]}]"))


folder = Path(tempfile.mkdtemp())
POWER = {"closed": 5000, "idle": 5200, "speech": 5300, "paused": 5010, "long": 2500}


class Pretend(m.Mac):
    """A Mac whose user does as asked. odd: {number of the measurement: how it goes wrong}; stop: q at that question."""

    def __init__(self, odd=None, stop=None, noise=20.0, source="battery"):
        self.odd, self.stop, self.noise, self.source = odd or {}, stop, noise, source
        self.asked, self.now, self.count, self.order, self.charge, self.random, self.lamps = 0, "idle", 0, [], 4000.0, random.Random(3), []
        self.wrong_first = {}

    def ask(self, text):
        self.asked += 1
        self.now = next(s for s in m.SITUATIONS if m.SITUATIONS[s] in self.out.getvalue().rsplit("Round", 1)[1])
        return "q" if self.asked == self.stop else ""

    def sleep(self, seconds): pass

    def awake(self, seconds):
        self.lamps.append(True)
        return SimpleNamespace(terminate=lambda: self.lamps.append(False))

    def state(self):
        s = {"source": self.source, "jarvis": self.now != "closed", "microphone": self.now not in ("closed", "paused"), "brightness": .5, "displays": 1,
             "low_power": "0", "dark": self.now == "long", "locked": False, "untouched": 5000 if self.now == "long" else 3}
        return s | self.wrong_first.pop(self.asked, {})

    def measure(self, seconds):
        self.count += 1
        self.order.append(self.now)
        mw = POWER[self.now] + self.random.gauss(0, self.noise)
        start, self.charge = self.charge, self.charge - mw / 11.4 * seconds / 3600
        r = {"seconds": seconds, "slept_seconds": 0, "total": {"cpu_percent": .25 if self.now != "closed" else 0, "energy_mw": 3.0}, "processes": {}, "came_or_went": [],
             "whole_mac_mw": mw, "source": "battery", "charge_mah": [round(start), round(self.charge)], "voltage_mv": 11400, "others_cpu_percent": 12.0, "busy_others": [],
             "display_asleep": 1.0 if self.now == "long" else 0, "locked": 0}
        return r | self.odd.get(self.count, {})


def run(mac, name="a", **options):
    args = SimpleNamespace(**{"label": name, "rounds": 2, "minutes": 10, "settle": 150, "dark": 600, "only": ",".join(m.SITUATIONS), "report": False, "out": str(folder / f"{name}.json")} | options)
    mac.out = io.StringIO()
    with redirect_stdout(mac.out):
        try:
            m.matched(args, mac)
            said = ""
        except SystemExit as e:
            said = str(e)
    return said, json.loads(Path(args.out).read_text()) if Path(args.out).exists() else None


names = list(m.SITUATIONS)
mac = Pretend(); said, kept = run(mac)
check("five situations, forwards and then backwards", mac.order == names + names[::-1], mac.order)
check("all kept, none spoiled", len(kept["done"]) == 10 and not kept["spoiled"], (said, len(kept["done"])))
check("the display is kept on for all but the long one, and let go each time", mac.lamps == [True, False] * 8, mac.lamps)

mac = Pretend(source="charger"); said, kept = run(mac, "mains")
check("plugged in: refused, nothing asked, nothing written", "plugged in" in said and not mac.asked and kept is None, said)

for name, wrong, words in (("jarvis", {"jarvis": True}, "Jarvis is running"), ("bright", None, "brightness")):
    mac = Pretend(); mac.wrong_first = {1: wrong} if wrong else {2: {"brightness": .8}}
    run(mac, name)
    check(f"not as it should be ({name}): said, and asked again before anything is measured", words in mac.out.getvalue() and mac.count == 10 and mac.asked == 11, (mac.count, mac.asked, mac.out.getvalue()[:300]))
mac = Pretend(); mac.wrong_first = {4: {"microphone": True}}; run(mac, "mic")
check("“paused” with the microphone still on isn't taken for paused", "listening isn't paused" in mac.out.getvalue() and mac.count == 10)
mac = Pretend(); mac.wrong_first = {2: {"microphone": False}}; run(mac, "deaf")
check("“idle” with the microphone off isn't idle", "microphone is off" in mac.out.getvalue() and mac.count == 10)

for name, odd, words in (("charger", {"source": "battery/charger"}, "charger"), ("load", {"others_cpu_percent": 90.0, "busy_others": ["80% Xcode"]}, "Xcode"),
                         ("slept", {"slept_seconds": 40}, "slept"), ("busy", {"came_or_went": ["brain"]}, "wasn't idle"), ("dark", {"display_asleep": .3}, "display slept")):
    mac = Pretend(odd={2: odd}); said, kept = run(mac, name)
    check(f"spoiled by {name}: measured again, and the spoiled one is kept with its reason", len(kept["done"]) == 10 and len(kept["spoiled"]) == 1 and words in kept["spoiled"][0]["why"][0] and mac.count == 11,
          (len(kept["done"]), kept["spoiled"] and kept["spoiled"][0]["why"]))
mac = Pretend(odd={5: {"display_asleep": .5}}); _, kept = run(mac, "awake")
check("a “long” one with the display on doesn't count", len(kept["spoiled"]) == 1 and kept["spoiled"][0]["turn"][1] == "long")

mac = Pretend(stop=4); _, kept = run(mac, "stopped"); done = [d["turn"] for d in kept["done"]]
again = Pretend(); _, kept = run(again, "stopped")
check("stopped after three and begun again: goes on with the fourth, repeats none", len(done) == 3 and again.order == (names + names[::-1])[3:] and [d["turn"] for d in kept["done"]][:3] == done, again.order)
said, _ = run(Pretend(), "stopped", minutes=5)
check("other minutes under the same label: refused", "another --label" in said, said)
real, m.code_sum = m.code_sum, lambda: "other"; said, _ = run(Pretend(), "stopped"); m.code_sum = real
check("another version of Jarvis under the same label: refused", "code" in said, said)

watts, off = m.discharge({"charge_mah": [4000, 3920], "seconds": 600, "voltage_mv": 11400})
check("the battery's coarse steps: 80 mAh in 10 minutes is 5.5 W, give or take 0.6", 5400 < watts < 5500 and 550 < off < 650, (watts, off))
check("no charge reading, no figure", m.discharge({"charge_mah": [None, None], "seconds": 600, "voltage_mv": 11400}) is None)
_, kept = run(Pretend(noise=10), "clear", rounds=4); text = m.matched_report(kept)
line = next(x for x in text.splitlines() if x.strip().startswith("idle") and "95 %" in x)
check("200 mW among 10 of noise: a difference", "a difference" in line and "NO" not in line, line)
_, kept = run(Pretend(noise=600), "noisy", rounds=4); line = next(x for x in m.matched_report(kept).splitlines() if x.strip().startswith("idle") and "95 %" in x)
check("200 mW among 600 of noise: says that nothing is shown", "NO difference" in line, line)
_, kept = run(Pretend(), "one", rounds=1); check("one round: no telling", "no telling" in m.matched_report(kept))
check("“long” isn't compared with the others, and no hours are promised", "no counterpart" in text and "No battery hours" in text)
source = Path(m.__file__).read_text()
check("nothing in it can stop, start or change anything", not [w for w in ("os.kill", "launchctl", "pkill", "killall", "SetPropertyData", "open -", "pmset -", '"-a"  ') if w in source])
if "-v" in sys.argv:
    print(text)
print(f"{good} of {good + bad} hold\n" + ("ALL PASSED" if not bad else f"{bad} FAILED"))
sys.exit(bool(bad))
