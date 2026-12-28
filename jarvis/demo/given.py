"""Things the user shows by a picture instead of a click: what they say about them, the panel in which they pick out what matters (ui/show_me.py),
trying it out, and the ones that were kept (library.py). Once a picture is taken in, it is "what was shown" (session.py), and everything that can be said
of that holds: click it, tell me, count it, for ten minutes, stop.

A picture says what the thing looks like and nothing about what to do with it: that is asked for, never assumed.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import lru_cache
from pathlib import Path

from jarvis.config import ROOT
from jarvis.confirm import ask_for
from jarvis.demo import library, read
from jarvis.demo.read import Wish

EXAMPLES = Path(__file__).with_name("given.jsonl")
NEWLY = 120          # seconds in which any short sentence may be about the picture just given
WORK_MOST = 30       # seconds the helper may take
NOWHERE = {"name": "that window", "bundle": ""}

QUESTION = """Jarvis, an assistant on a Mac, can learn what a thing on the screen looks like from pictures the person gives it: from the clipboard, a file, or a part of the screen they mark. It then finds that thing in a window.
You are told what is going on and what the person says. What do they want done with such a picture? Reply with one line of JSON. "do" is one of:
give: they have, or will give, a picture of a new thing. "from": "clipboard" (they copied it), "screen" (they will mark it on the screen), "now" (the screen must be held this moment), "file", "panel" (not said), "unclear" (they want to show something, and it could just as well be how they do something)
more: another picture for the same thing. "kind": "is" (it looks like this as well) or "not" (this one is something else, to be ignored); "from" as above
both: both or all of the looks they gave count
strict: only this exact look; be more careful
loose: other sizes and small differences are fine
name: keep it under a "name"
rename: another "name" for the one called "of"
try: find it now and only point it out, without pressing anything
right: what Jarvis points out is the thing, or should be learnt as well
wrong: what Jarvis points out is not the thing
look: look for one they gave earlier: "of" is its name or the day they gave it; "each" when said: "click" it, "tell" them, or "count" it
see: show which picture is being used, or open one to change it
undo: take back the last change to the pictures
forget: delete a picture or a kept thing
list: say which things are kept
none: anything else: the clipboard, screenshots, photos or searches as such; showing how something is done with mouse and keys; or what to do with the thing already given (click it, count it, stop, how long)
Also only when said: "name", "of" (the kept thing they mean), "each".
Examples:
"""

_GIVE = r"(?:show(?:ed|n|ing)?|g[ia]ven?|giving|sen[dt]|hand(?:ed)?) (?:you|jarvis|u)\b(?!')"
MIGHT_RE = re.compile(rf"\b(?:reference|sample|recogni[sz]e|{_GIVE}|you (?:should|need to|must|are to|have to|can)? ?(?:look|watch|search|find)|(?:what|which|thing)\b.{{0,25}}\b(?:look(?:ing)?|find|search(?:ing)?|after)\b"
                      r"|(?:image|picture|pic|photo|screen ?shot|snapshot)s?|clipboard|(?:just |i )copied)\b", re.I)
_PICTURE_RE = re.compile(r"\b(?:image|picture|pic|photo|screen ?shot|snapshot|sample|reference)s?\b", re.I)
_GIVEN_RE = re.compile(rf"\b(?:reference|{_GIVE})", re.I)   # sure enough to go before the search and the like that "look for ..." begins
SELECT_RE = re.compile(r"\b(?:select|mark|pick(?: out)?|circle|lasso|box in|highlight|outline|draw|point out|freeze|hold|capture|crop)\b.{0,40}\b(?:what|thing|part|area|region|box|screen|display|look|target|object|it|this|that|one)\b", re.I)
# Said of a thing just given, or while it is being pointed out: then short sentences may be about it.
ABOUT_RE = re.compile(r"\b(?:example|same (?:thing|one)|another|too|also|similar|alike|like it|ignore|both|either|colou?rs?|version|exact\w*|specific|strict\w*|picky|pickier|careful|particular|precise\w*|only|different|wrong|right|correct|"
                      r"that'?s (?:it|the)|yes|yep|no|not|call|name|remember|save|keep|store|forget|delete|remove|test|try|check|find|see|seeing|undo|back|frame|sizes?|fake|real|look ?alikes?|mix|confuse\w*|bigger|smaller|larger|false|match\w*|else|wider|details?|tighten|loosen|relax)\b", re.I)


@lru_cache(1)
def _examples() -> str:
    lines = [json.loads(line) for line in EXAMPLES.read_text().splitlines()]
    return "\n".join(f'"{e["said"]}" {json.dumps(e["want"], ensure_ascii=False)}' for e in lines)


def question(said: str, about: str, names: list[str], among=None) -> read.Prompt:
    fixed, s = QUESTION + _examples(), said.replace('"', "'")
    volatile = f"Right now: {about}" + (f"\nOnly these can be meant now: {', '.join(among)}, none." if among else "") + (f"\nKept things: {', '.join(names[:30])}." if names else "")
    out = read.Prompt(f'{fixed}\n{volatile}\nThe person says: "{s}"')
    out.messages = [{"role": "system", "content": fixed, "volatile": volatile}, {"role": "user", "content": f'The person says: "{s}"'}]
    return out


def understand(said: str, about: str, names: list[str], ask, among=None) -> dict:
    """What the model makes of it, held to the words that were said, and to what there is (among)."""
    got = read.parse(ask(question(said, about, names, among)))
    if among and got.get("do") not in among:
        return {"do": "none"}
    words = f" {re.sub(r'[^a-z0-9]+', ' ', said.lower())} "
    spoken = lambda v: bool(v) and f" {re.sub(r'[^a-z0-9]+', ' ', str(v).lower()).strip()} " in words
    out = {"do": got.get("do") or "none"}
    for k, among in (("from", ("clipboard", "screen", "now", "file", "panel", "unclear")), ("kind", ("is", "not")), ("each", ("click", "tell", "count"))):
        if got.get(k) in among:
            out[k] = got[k]
    for k in ("name", "of"):
        if spoken(got.get(k)):
            out[k] = re.sub(r"^(?:the|my|a|an)\s+", "", str(got[k]).strip(" .\"'"), flags=re.I)
    if out.get("from") == "unclear" and not _GIVEN_RE.search(said):
        out |= {"from": "panel"} if _PICTURE_RE.search(said) else {"do": "none"}   # with neither word it was no offer to show anything
    if out["do"] in ("name", "rename") and not out.get("name"):
        out["do"] = "none"
    return out


def work(job: dict) -> dict:
    """The helper (refs.py): pictures are decoded there, and its memory goes with it."""
    done = subprocess.run([sys.executable, "-m", "jarvis.demo.refs"], cwd=ROOT, input=json.dumps(job) + "\n", capture_output=True, text=True, timeout=WORK_MOST)
    if done.returncode or not done.stdout.strip():
        raise RuntimeError(f"the picture helper failed: {done.stderr.strip()[-300:]}")
    return json.loads(done.stdout.splitlines()[-1])


class Panel:
    """The window for pictures, while it is open."""

    def __init__(self, first: dict, heard, over):
        self.took = False   # something was saved in it
        self.folder, self.heard, self.over = Path(tempfile.mkdtemp(prefix="jarvis-shown-")), heard, over
        self.proc = subprocess.Popen([sys.executable, "-m", "jarvis.ui.show_me", str(self.folder)], cwd=ROOT, text=True, bufsize=1, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.send(first)
        threading.Thread(target=self._listen, name="show-me", daemon=True).start()

    def send(self, message: dict):
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):   # it has just been closed
            pass

    @property
    def open(self) -> bool:
        return self.proc.poll() is None

    def _listen(self):
        try:
            for line in self.proc.stdout:
                try:
                    message = json.loads(line)
                except ValueError:
                    print(f"[refs] {line.rstrip()}")
                    continue
                try:
                    self.heard(self, message)
                except Exception as e:   # shown where they are looking
                    print(f"[refs] {type(e).__name__}: {e}")
                    self.send({"note": "That didn't work. Try once more."})
            self.proc.wait()
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)   # nothing of the screen stays behind
            self.over(self)

    def close(self):
        self.send({"close": True})


class Given:
    def __init__(self, session):
        self.session = session
        self.ref: dict | None = None      # the thing given last
        self.kept = False                 # it is in the library as it is now
        self.before: list = []            # what it was before each change, newest last
        self.panel: Panel | None = None
        self.wish: Wish | None = None     # what is to be done once the picture is there
        self.adding: dict | None = None   # the thing the open panel adds to
        self.agent = None
        self.taken = 0.0                  # when it was given
        self.asked = 0.0                  # when "a picture, or how you do it?" was asked

    # -- where things stand --
    @property
    def mine(self) -> bool:
        """Is what was shown last a picture?"""
        return self.ref is not None and self.session.demo is not None and self.session.demo["events"][0].get("of") == self.ref["id"]

    def showing(self) -> bool:
        """Is it being pointed out just now?"""
        r = self.session.replay
        return r is not None and r.live and r.job.get("each") == "show"

    def about(self) -> str:
        thing = f"they gave a picture of a thing{' called ' + self.ref['name'] if self.ref and self.ref['name'] else ''}" if self.mine else "no picture has been given lately"
        return ("the panel for pictures is open; " if self.panel is not None and self.panel.open else "") + thing + ("; Jarvis is pointing out what it finds." if self.showing() else ".")

    def possible(self, said: str) -> tuple:
        """What can be meant at all as things stand: nothing is said of a picture that nobody gave."""
        kept = library.named(said) or library.on_day(said)
        some = self.mine or bool(kept) or library.every() and _GIVEN_RE.search(said)
        return ("give", *(("more", "try", "see", "look", "forget") if some else ()), *(("rename",) if some and library.every() else ()),
                *(("both", "strict", "loose", "name", "undo") if self.mine else ("name",) if self.panel is not None and self.panel.open else ()),
                *(("try",) if not some and self.panel is not None and self.panel.open else ()), *(("right", "wrong") if self.showing() else ()), *(("list",) if library.every() else ()))

    def might(self, said: str, state: str) -> bool:
        from jarvis import shortcuts
        if state == "watching" or len(said.split()) > 40 or read.quick(said, state):
            return False
        if library.named(said) or _GIVEN_RE.search(said):
            return True
        if shortcuts.match(said):
            return False
        if MIGHT_RE.search(said) or SELECT_RE.search(said):
            return True
        if len(said.split()) > 16 or not (self.mine or self.panel is not None and self.panel.open):
            return False
        if read.WHENEVER_RE.search(said) and not self.panel:
            return False   # what to do with it (session.py)
        fresh = self.panel is not None or self.showing() or time.monotonic() - self.taken < NEWLY
        return bool(ABOUT_RE.search(said)) or fresh and not read.elsewhere(said, state)

    # -- a sentence --
    def command(self, said: str, agent, state: str) -> str | None:
        if self.asked and time.monotonic() - self.asked < 30:
            self.asked = 0.0
            if re.search(r"\b(?:picture|image|photo|screen ?shot|looks?|thing|see)\b", said, re.I):
                return self.give({"from": "panel"}, said, agent)
            if re.search(r"\b(?:clicks?|do(?:ing)?|steps?|how|watch|mouse)\b", said, re.I):
                return self.session.watch(Wish(do="watch"))
        if not self.might(said, state):
            return None
        kept = library.every()
        try:
            got = understand(said, self.about(), [r["name"] for r in kept], self.session._asker(agent), self.possible(said))
        except ValueError as e:
            print(f"[refs] couldn't read that: {e}")
            return None
        if got["do"] == "none":
            return None
        print(f"[refs] {got}")
        if agent.from_phone and got["do"] != "list":
            return "I only do that at the Mac. A picture you copy on your phone is on your Mac's clipboard a moment later."
        do = getattr(self, "do_" + got["do"], None) if got["do"] != "give" else self.give
        return do(got, said, agent) if do else None

    def _which(self, got: dict, said: str) -> tuple[dict | None, str]:
        """(the thing they mean, "") or (None, what to say)."""
        found = library.named(got.get("of") or "") or library.named(said) or library.on_day(said)
        if len(found) > 1:
            return None, "Which one: " + " or ".join(r["name"] for r in found[:4]) + "?"
        if found:
            return self.ref if self.ref and self.ref["id"] == found[0]["id"] else library.load(found[0]["name"]), ""
        if got.get("of") and not re.search(r"\b(?:it|this|that|one|reference|picture|image|photo|thing)\b", got["of"], re.I):
            return None, f"I have no picture called {got['of']}." + (f" I have {self._names()}." if library.every() else "")
        return (self.ref, "") if self.mine else (None, "You haven't given me a picture of anything yet. Say: let me show you a picture.")

    @staticmethod
    def _names() -> str:
        names = [r["name"] for r in library.every()[:8]]
        return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]

    # -- taking pictures in --
    HOW = {"clipboard": "paste", "screen": "select", "now": "freeze", "file": "file"}

    def give(self, got: dict, said: str, agent) -> str:
        if got.get("from") == "unclear":
            self.asked = time.monotonic()
            return "A picture of something, or how you do something?"
        wish = read.check(said, {"do": "go", **({"each": got["each"]} if got.get("each") else {})})
        self.wish = wish if wish.each else None
        return self._open(self.HOW.get(got.get("from"), "panel"), agent, got.get("name") or "")

    def _open(self, how: str, agent, name="", ref=None, kind="is") -> str:
        from jarvis import permissions
        if how in ("select", "freeze") and not permissions.screen_recording_granted():
            return "I can't see the screen while Screen Recording is off for me. It's in System Settings, Privacy and Security."
        self.agent, self.adding = agent, ref
        if self.panel is not None and self.panel.open:
            self.panel.send({"open": how, "name": name, "kind": kind})
            return ""
        self.panel = Panel({"open": how, "name": name or (ref or {}).get("name", ""), "kind": kind, "kept": len(ref["examples"]) if ref else 0}, self._heard, self._closed)
        return ""

    def _heard(self, panel: Panel, message: dict):
        """From the panel's thread."""
        if "test" in message:
            made = self._made(message["test"]["examples"])
            if "bad" in made:
                return panel.send({"note": made["bad"]})
            panel.send({"tested": self._tried(made["reference"])})
        elif "done" in message:
            made = self._made(message["done"]["examples"])
            if "bad" in made:
                return self.session._trouble(made["bad"])
            self.take(made["reference"], message["done"].get("name", "").strip())
            panel.took = True

    def _closed(self, panel: Panel):
        """It is gone from the screen: what was asked for along with the picture can begin."""
        if self.panel is panel:
            self.panel = self.adding = None
        wish, self.wish = self.wish, None
        if not panel.took or wish is None:
            return
        try:
            said = self.session._begin(self.session.demo, wish, self.agent)
        except Exception as e:   # this is the panel's thread: nobody else would hear of it
            print(f"[refs] {type(e).__name__}: {e}")
            said = "I have the picture, but I couldn't begin."
        if said:
            self.session._trouble(said)

    def _made(self, examples: list[dict]) -> dict:
        if self.adding is None:
            return work({"make": {"name": "", "examples": examples, "app": None}}) if any(e["kind"] == "is" for e in examples) else {"bad": "I need at least one picture of the thing itself."}
        new = work({"keep": examples})
        return new if "bad" in new else work({"build": {**self.adding, "examples": [*self.adding["examples"], *new["kept"]]}})

    def take(self, ref: dict, name=""):
        """This is what was shown now."""
        same = self.ref is not None and self.ref["id"] == ref["id"]
        self.before = [*self.before, self.ref][-5:] if same else []
        name = name or ref["name"]
        self.kept = bool(name)
        if name:
            other = library.exact(name)
            if other and other["id"] != ref["id"]:   # they chose the name of another thing: that one isn't written over without a word
                self.kept, name = False, ""
                self.session._trouble(f"You already have a {other['name']}, so I haven't kept this one yet. What should it be called?")
            else:
                ref = library.save(ref, name)
        self.ref, self.taken = {**ref, "name": name}, time.monotonic()
        self._shown()
        if ref["notes"]:
            self.session._sign(ref["notes"][0])

    def _shown(self):
        from jarvis.demo import refs
        s = self.session
        with s.lock:
            s.demo, s.demo_at, s.name, s.before, s.wish, s.task, s.after, s.asked = refs.demo(self.ref, {"app": NOWHERE["name"], "bundle": "", "title": "", "w": 100, "h": 100, "id": 0, "pid": 0}), time.monotonic(), "", [], Wish(), object(), None, None

    def _tried(self, ref: dict) -> dict:
        window, wrong = front(self.panel.proc.pid if self.panel else None)
        if wrong:
            return {"sure": 0, "unsure": 0, "text": wrong}
        got = work({"try": ref, "window": window})
        if "bad" in got:
            return {"sure": 0, "unsure": 0, "text": got["bad"]}
        sure = sum(s["sure"] for s in got["seen"])
        unsure = len(got["seen"]) - sure
        often = {0: "", 1: "Found it once", 2: "Found it twice"}.get(sure, f"Found it {sure} times")
        doubt = f"{unsure} more that I'm not sure of" if sure and unsure else f"I see {'something' if unsure == 1 else f'{unsure} things'} like it, but I'm not sure" if unsure else ""
        text = f"{often} in {window['app']}{', and ' + doubt if doubt else ''}." if sure else f"{doubt}." if doubt else f"I don't see it in {window['app']} right now."
        return {"sure": sure, "unsure": unsure, "text": " ".join([text, *ref["notes"][:1]])}

    def do_more(self, got, said, agent):
        if self.panel is not None and self.panel.open:
            return self._open(self.HOW.get(got.get("from"), "panel"), agent, kind=got.get("kind", "is"))
        if self.showing() and "from" not in got and re.search(r"\b(?:that|this|it)\b", said, re.I):
            return self._learn(got.get("kind", "is"))
        ref, wrong = self._which(got, said)
        return wrong or self._open(self.HOW.get(got.get("from"), "panel"), agent, ref=ref, kind=got.get("kind", "is"))

    # -- changing what it is known by --
    def _change(self, **what) -> str:
        """Done anew from its pictures; what it was before can be had back."""
        got = work({"build": {**self.ref, **what}})
        if "bad" in got:
            return got["bad"]
        showing = self.showing()
        self.take(got["reference"])
        return self._again(showing)

    def _again(self, showing=None) -> str:
        """What was pointed out by the old pictures is by the new ones."""
        showing = self.showing() if showing is None else showing
        self._shown()
        return self.session._begin(self.session.demo, Wish(do="go", each="show", forever=True), self.agent) if showing else ""

    def do_strict(self, got, said, agent):
        self.agent = agent
        return self._change(exact=True) if self.mine else None

    def do_loose(self, got, said, agent):
        self.agent = agent
        return self._change(exact=False) if self.mine else None

    def do_both(self, got, said, agent):
        """They count already: every look that differs is kept as one of its own."""
        if not self.mine:
            return None
        return "" if len(self.ref["looks"]) > 1 else self.do_more({"kind": "is"}, "", agent)

    def do_undo(self, got, said, agent):
        if not self.mine:
            return None
        self.agent = agent
        if self.kept and (r := library.back(self.ref["name"])):
            self.ref = r
        elif self.before:
            self.ref = {**self.before.pop(), "name": self.ref["name"]}
            if self.kept:
                self.ref = library.save(self.ref, self.ref["name"])
        else:
            return "There's nothing to take back."
        return self._again()

    def do_right(self, got, said, agent):
        self.agent = agent
        return self._learn("is") if self.showing() else None

    def do_wrong(self, got, said, agent):
        self.agent = agent
        return self._learn("not") if self.showing() else None

    def _learn(self, kind: str) -> str:
        """What is being pointed out becomes another example of it, or of what isn't it."""
        seen = self.session.replay.pointed()
        if not seen:
            return "I'm not pointing at anything right now."
        if len(seen) > 1:
            x, y = pointer()
            seen = [s for s in seen if s["box"][0] <= x <= s["box"][0] + s["box"][2] and s["box"][1] <= y <= s["box"][1] + s["box"][3]]
            if len(seen) != 1:
                return "There's more than one. Put the mouse on it and say that again."
        if kind == "is" and seen[0]["sure"]:
            return ""   # known already; one more like it would only make every look slower
        return self._change(examples=[*self.ref["examples"], {**seen[0]["example"], "kind": kind}])

    # -- keeping --
    def do_name(self, got, said, agent):
        if self.panel is not None and self.panel.open:
            self.panel.send({"save": got["name"]})
            return ""
        return self.save(got["name"], agent) if self.mine else None

    def save(self, name: str, agent) -> str:
        if not name:
            return "What should I call it?"
        other = library.exact(name)
        if other and other["id"] != self.ref["id"]:
            if not agent.confirmer.ask(f"You already have a {other['name']}. Replace it?"):
                return "Okay, I've left it as it was."
            library.delete(other["name"])
        if self.kept and self.ref["name"]:
            self.ref = library.rename(self.ref["name"], name)
        else:
            self.ref, self.kept = library.save(self.ref, name), True
        self._shown()
        self.session._sign(f"Saved: {name}")
        return ""

    def do_rename(self, got, said, agent):
        ref, wrong = self._which({"of": got.get("of", "")}, got.get("of") or "")
        if wrong or not ref["name"]:
            return wrong or self.save(got["name"], agent)
        if (other := library.exact(got["name"])) and other["id"] != ref["id"]:
            return f"You already have a {other['name']}."
        new = library.rename(ref["name"], got["name"])
        if self.ref and self.ref["id"] == new["id"]:
            self.ref = new
        self.session._sign(f"Now called {got['name']}")
        return ""

    def do_forget(self, got, said, agent):
        ref, wrong = self._which(got, said)
        if wrong:
            return wrong
        if ref["name"] and library.exact(ref["name"]):
            if not ask_for(agent.confirmer, f"Delete the {ref['name']} and its pictures for good?"):
                return "Okay, I'll keep it."
            library.delete(ref["name"])
        if self.mine and self.ref["id"] == ref["id"]:
            if self.session.state() in ("playing", "paused"):
                self.session.stop()
            self.ref, self.session.demo, self.before = None, None, []
        return ""

    def do_list(self, got, said, agent):
        return f"I know {self._names()}." if library.every() else "You haven't kept any pictures yet."

    # -- using it --
    def do_try(self, got, said, agent):
        if self.panel is not None and self.panel.open:
            self.panel.send({"press": "test"})
            return ""
        return self._take_up(got, said, agent) or self.session._begin(self.session.demo, Wish(do="go", each="show", forever=True), agent)

    def _take_up(self, got, said, agent) -> str:
        """The thing they mean is what was shown now; or what to say."""
        ref, wrong = self._which(got, said)
        if wrong:
            return wrong
        self.agent = agent
        if not self.mine or self.ref["id"] != ref["id"]:
            self.ref, self.kept, self.before = ref, True, []
        self._shown()
        return ""

    def do_look(self, got, said, agent):
        if self.mine and not (got.get("of") or library.named(said) or library.on_day(said)):
            return None   # what to do with the one just given, for how long and until when, is read as for any showing (session.py)
        if wrong := self._take_up(got, said, agent):
            return wrong
        wish = read.understand(said, "shown", self.session.about(), [], self.session._asker(agent), self.session.demo)
        if wish.do not in ("go", "run"):
            wish = read.check(said, {"do": "go"})
        wish.do, wish.each = "go", got.get("each") or wish.each
        return self.session._begin(self.session.demo, wish, agent, said=said)

    def do_see(self, got, said, agent):
        ref, wrong = self._which(got, said)
        return wrong or self._view(ref, agent)

    def _view(self, ref, agent) -> str:
        """Its pictures, in the panel: there they can be looked at, taken away and added to."""
        self.agent, self.adding = agent, None
        folder = Path(tempfile.mkdtemp(prefix="jarvis-kept-"))
        work({"write": ref["examples"], "folder": str(folder)})
        listed = [{"file": str(folder / f"{i}.png"), **{k: e[k] for k in ("box", "point", "kind", "dots", "from")}} for i, e in enumerate(ref["examples"])]
        self.panel = Panel({"open": "panel", "name": ref["name"], "examples": listed}, lambda p, m: self._edited(p, m, ref), lambda p: (shutil.rmtree(folder, ignore_errors=True), self._closed(p)))
        return ""

    def _edited(self, panel, message, ref):
        """The pictures as they are now in the panel."""
        what = message.get("test") or message.get("done")
        if not what:
            return
        kept = work({"keep": what["examples"]})
        got = kept if "bad" in kept else work({"build": {**ref, "examples": kept["kept"]}})
        if "test" in message:
            return panel.send({"note": got["bad"]} if "bad" in got else {"tested": self._tried(got["reference"])})
        if "bad" in got:
            return self.session._trouble(got["bad"])
        self.ref = ref
        self.take(got["reference"], what.get("name", "").strip())

    def close(self):
        if self.panel is not None:
            self.panel.close()


def pointer() -> tuple[float, float]:
    import Quartz
    at = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return at.x, at.y


def front(besides=None) -> tuple[dict | None, str]:
    """(the window in front as a showing has it, "") or (None, what to say). besides: Jarvis's own panel, which lies over it."""
    from jarvis.demo import steps
    from jarvis.demo.place import Mac
    mac = Mac()
    pid = mac.front()
    w = next((w for w in mac.windows() if (w["pid"] == pid or pid == besides) and w["pid"] != besides and w["layer"] == 0 and w["box"][2] > 60), None)
    if w is None:
        return None, "Open the window I should look in first."
    pid = w["pid"]
    bundle = mac.bundle(pid)
    if bundle in steps.YOURS_APPS:
        return None, f"I don't look in {w['app']}. That one stays yours."
    return {"app": w["app"], "bundle": bundle, "title": w.get("title") or "", "w": w["box"][2], "h": w["box"][3], "id": w["id"], "pid": pid, "box": list(w["box"])}, ""
