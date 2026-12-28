"""The sentences, read by the real model. python scripts/check_demonstrations.py [doc dev held held2 held3 no real]   (through tmp/with_models.sh)
Sets: doc = the user's own examples from the request (never used for changing anything), dev = mine, for improving, held, held2, held3 = mine, each new when first scored on 2026-12-24 (13/20, 32/37, 17/25) and since then used for fixing, no = must be left alone."""
import json, re, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from jarvis.demo import read
S = {"": "nothing is being watched or played.",
     "watching": "Jarvis is watching them show something.",
     "playing": "Jarvis is playing back what they showed.",
     "paused": "Jarvis is playing back what they showed, paused because: they asked.",
     "shown": "they showed Jarvis something a moment ago (click Next; type “as”); it isn't being played."}
R = ["inventory update", "photo export", "weekly timesheet"]
C = [  # set, state, sentence, do (or several), what must be in it
 ("doc", "", "Jarvis, watch what I do and repeat it for 10 minutes straight.", "watch", {"seconds": 600}),
 ("doc", "", "Watch me.", "watch", {}), ("doc", "", "Learn this.", "watch", {}), ("doc", "", "Copy what I'm about to do.", "watch", {}),
 ("doc", "shown", "Repeat this 20 times.", "go", {"times": 20}), ("doc", "shown", "Keep doing this until I stop you.", "go", {"forever": True}),
 ("doc", "shown", "Do exactly what I just showed you.", "go", {}), ("doc", "shown", "Save this as a routine.", "save", {}), ("doc", "", "Remember how to do this.", "watch|save", {}),
 ("doc", "", "Run the routine I taught you yesterday.", "run", {}), ("doc", "watching", "That's it. Start.", "go", {}),
 ("doc", "playing", "Pause.", "pause", {}), ("doc", "paused", "Resume.", "resume", {}), ("doc", "playing", "Stop.", "stop", {}), ("doc", "playing", "Faster.", "change", {"faster": 1.3}),
 ("doc", "playing", "Slower.", "change", {}), ("doc", "playing", "Half speed.", "change", {"speed": .5}), ("doc", "playing", "Normal speed.", "change", {"speed": 1.0}),
 ("doc", "playing", "Another five minutes.", "change", {"seconds": 300}), ("doc", "playing", "Only ten more times.", "change", {"times": 10}), ("doc", "playing", "Skip this step.", "skip", {}), ("doc", "playing", "Start again.", "again", {}),
 ("dev", "", "um pay attention to what I'm clicking here and then do it yourself for like half an hour", "watch", {"seconds": 1800}),
 ("dev", "", "I'm gonna show you something, look closely", "watch", {}), ("dev", "", "okay so observe my clicks and redo them fifty times", "watch", {"times": 50}),
 ("dev", "", "let me teach you how I sort these photos", "watch", {}), ("dev", "", "watch me do this in both Safari and Notes", "watch", {"apps": True}),
 ("dev", "", "record what I do with the mouse so you can take over", "watch", {}), ("dev", "", "watch me fill this row and then do the next one each time until there are no more rows", "watch", {"rows": True}),
 ("dev", "watching", "okay I'm done", "done", {}), ("dev", "watching", "right go ahead now, thirty times", "go", {"times": 30}), ("dev", "watching", "forget it, that was wrong", "drop", {}),
 ("dev", "watching", "done, call it photo export two", "save", {"name": "photo export two"}), ("dev", "shown", "again but twice as fast", "go", {"speed": 2.0}),
 ("dev", "shown", "do that until the word complete shows up", "go", {"until": "text"}), ("dev", "shown", "play it back on the other window", "go", {"where": "other window"}),
 ("dev", "playing", "a little quicker please", "change", {"faster": 1.12}), ("dev", "playing", "keep it up for another quarter, no, another twenty minutes", "change", {"seconds": 1200}),
 ("dev", "playing", "how many have you done", "status", {}), ("dev", "playing", "hold on a sec", "pause", {}), ("dev", "paused", "okay go on", "resume", {}),
 ("dev", "", "do my photo export", "run", {"name": "photo export"}), ("dev", "", "what does the weekly timesheet routine do", "show", {}), ("dev", "", "which routines do you know", "list", {}),
 ("dev", "", "get rid of the photo export routine", "delete", {}), ("dev", "", "change the third step of the inventory update routine", "edit", {"step": 3}),
 ("held", "", "keep an eye on my mouse for a bit, I want you to do this after me for a quarter of an hour, fifteen minutes", "watch", {"seconds": 900}),
 ("held", "", "Jarvis see how I do this one and then carry on with the rest of the list", "watch", {}), ("held", "", "I'll do it once, you do it a hundred times after that", "watch", {"times": 100}),
 ("held", "", "follow my moves and mimic them exactly, same timing", "watch", {"exact": True}), ("held", "", "learn how I rename these files", "watch", {}),
 ("held", "watching", "yep that's the whole thing", "done", {}), ("held", "watching", "alright your turn", "go", {}), ("held", "watching", "now you do it for five minutes", "go", {"seconds": 300}),
 ("held", "shown", "one more time", "go", {"times": 1}), ("held", "shown", "go through that same thing twelve times with no gaps", "go", {"times": 12, "gap": 0.0}),
 ("held", "shown", "remember that as morning setup", "save", {"name": "morning setup"}), ("held", "playing", "you're going too fast", "change", {}), ("held", "playing", "seven more rounds and that's it", "change", {"times": 7}),
 ("held", "playing", "let me get in there for a second", "pause", {}), ("held", "playing", "okay that's enough now", "stop", {}), ("held", "playing", "begin from the top", "again", {}), ("held", "playing", "leave this one out and move on", "skip", {}),
 ("held", "", "can you do the timesheet thing I taught you", "run", {}), ("held", "", "run inventory update for ten minutes", "run", {"name": "inventory update", "seconds": 600}), ("held", "", "take the last step out of my photo export routine", "edit", {"step": -1, "how": "remove"}),
 *[("no", s, q, "none", {}) for s, q in (
  ("", "watch a video about black holes"), ("", "play that song again"), ("", "teach me how to make pasta"), ("", "remember that my sister's birthday is in May"), ("", "show me my photos from Goa"), ("", "repeat what you just said"),
  ("", "record my screen"), ("", "copy this text"), ("", "what did I do yesterday"), ("", "I want to learn Spanish"), ("", "can you watch the price of that phone"), ("", "do the same for my other calendar"), ("", "remind me to do this tomorrow"),
  ("", "put this song on repeat"), ("", "save this page as a PDF"), ("", "what are you doing"), ("", "do it"), ("", "show me what I have to do today"), ("shown", "start a timer for ten minutes"), ("shown", "play some music"), ("shown", "open Safari again"),
  ("playing", "what's the time"), ("playing", "turn the volume down"), ("playing", "what's the weather like tomorrow"), ("playing", "is it raining"), ("watching", "what's two times nine"))]]
H2 = [("watch", "", "Jarvis I'll walk you through how I tag these, eyes on the screen", {}), ("watch", "", "take note of my clicks and carry them out twenty five times", {"times": 25}), ("watch", "", "I want to teach you a little trick in this window", {}),
 ("watch", "", "follow what my hands do now and afterwards loop it for two hours", {"seconds": 7200}), ("go", "watching", "perfect, now over to you", {}), ("done", "watching", "and that was the last bit", {}), ("save", "watching", "store that as night shift", {"name": "night shift"}), ("drop", "watching", "never mind, scrap this", {}),
 ("go", "shown", "do it for a minute and a half", {"seconds": 90}), ("go", "shown", "run through it again at half the speed", {"speed": .5}), ("go", "shown", "keep clicking like that until the Download button goes away", {"until": "disappears"}), ("save", "shown", "I'd like to keep that one, name it lunch order", {"name": "lunch order"}),
 ("change", "playing", "go for ten minutes longer", {"seconds": 600}), ("change", "playing", "way faster", {"faster": 1.5}), ("pause", "playing", "give me the mouse for a moment", {}), ("stop", "playing", "right, you can quit that", {}), ("status", "playing", "how far along are you", {}), ("skip", "playing", "don't do this bit, go to the next", {}),
 ("run", "", "please do the inventory update twice", {"times": 2}), ("show", "", "explain what photo export does", {}), ("delete", "", "I don't need the weekly timesheet routine any more, remove it", {}),
 *[("none", s, q, {}) for s, q in (("", "watch out for emails from my boss"), ("", "copy the link of this page"), ("", "learn my name, it's Sam"), ("", "show me how to export a video"), ("", "repeat the last message"), ("", "take a screen recording for a minute"), ("", "save this picture to my desktop"), ("", "I did the same thing yesterday"),
   ("", "follow this account on Instagram"), ("", "do the dishes routine reminder at nine"), ("shown", "play the next episode"), ("shown", "start my workout playlist"), ("shown", "run a speed test"), ("playing", "send mum a message"), ("playing", "how long until my meeting"), ("watching", "is it going to rain today"))]]
H3 = [("go", "shown", s, {}) for s in ("could you do all of that once more please", "give it another whirl", "right, do your thing", "same again but slower", "loop that for me", "four more of those")] + \
 [("none", "shown", s, {}) for s in ("open the calculator again", "begin a new note", "start the washing timer", "play the first song again", "run the updates", "start a call with Diya", "do my shopping list", "repeat the news")] + \
 [("status", "playing", s, {}) for s in ("how much is left", "are you nearly finished", "what round is this")] + [("none", "playing", s, {}) for s in ("how many emails do I have", "how far is the airport", "is mum online")] + \
 [("run", "", s, {}) for s in ("start the thing I taught you for invoices", "use the routine I showed you on Monday")] + [("none", "", s, {}) for s in ("play my gym routine playlist", "add yoga to my morning routine note", "find me a skincare routine")]
C += [("live", "shown", "Now do this till I tell you to stop.", "go", {"forever": True, "until": None}), ("live", "", "Jarvis, watch this.", "watch", {})]
C += [("live", "shown", s, "go", {"forever": True, "until": None}) for s in ("keep at it till I say so", "repeat that until I ask you to quit", "go on until I say stop")] + [("live", "shown", "repeat it until the word stop appears", "go", {"until": "text"})]
C += [("held3", s, q, d, n) for d, s, q, n in H3]
C += [("held2", s, q, d, n) for d, s, q, n in H2]
real = []
for f in ("real_requests", "real_requests_2", "app_phrasings"):
    for line in open(f"data/tests/{f}.jsonl") if Path(f"data/tests/{f}.jsonl").exists() else ():
        q = json.loads(line); q = q.get("q") or q.get("said") or ""
        if q and read.might(q, "", R): real.append(("real", "", q, "none", {}))
C += real

from jarvis.brain import make_local_brain
from jarvis.config import load_config
brain = make_local_brain(load_config()); brain.preload()
ask = lambda p: brain.write_text(read.messages(p), max_tokens=90)
ask("Say yes.")
sets, took, wrong = {}, [], []
only = sys.argv[1:]
for kind, state, said, do, need in C:
    if only and kind not in only: continue
    t = time.monotonic(); seen = bool(read.quick(said, state)) or read.might(said, state, R)
    w = read.understand(said, state, S[state], R, ask) if seen else read.Wish()
    if seen and not read.quick(said, state): took.append(time.monotonic() - t)
    ok = w.do in do.split("|")
    for k, v in need.items():
        if k in ("step", "how"): continue  # read in a question of its own now (edits.py), scored in check_unseen.py
        got = getattr(w, k)
        ok = ok and ((got or {}).get("kind") == v if k == "until" and v else abs((got if got is not None else -9) - v) < .02 if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v).lower() in str(got).lower() if isinstance(v, str) else got == v)
    a, b = sets.get(kind, (0, 0)); sets[kind] = (a + ok, b + 1)
    if not ok: wrong.append(f"  {kind:5}[{state or 'idle'}] {said!r}: wanted {do} {need}, got {'not looked at' if not seen else {k: v for k, v in vars(w).items() if v}}")
print("\n".join(wrong)); print({k: f"{a}/{b}" for k, (a, b) in sets.items()})
took.sort(); print(f"questions to the model: {len(took)}, middle {took[len(took)//2]:.2f} s, 95% within {took[int(len(took)*.95)]:.2f} s")
