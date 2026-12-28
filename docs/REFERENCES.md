# Showing Jarvis a picture of what to look for

You give a picture and mark what matters in it. Jarvis remembers how that looks and finds it anywhere in the window in front. What to do when it
appears is a second thing you say; a picture alone never makes Jarvis click.

## What you can say

In your own words; these are only examples.

- Give one: "let me give you a reference image", "use the image I just copied", "let me select what to look for", "freeze the screen, I want to mark something"
- Name it: "remember this as the golden button"
- More of the same: "add another example of this", "remember both colours", "this one looks similar, but ignore it", "only recognise this exact version"
- Try it: "test whether you can recognise this". Jarvis draws a frame round what it finds and presses nothing. Solid: sure. Dashed: not sure.
  Then "yes, that's the one", "no, that's wrong", "ignore this one", "be more specific". With several in sight, put the mouse on the one you mean.
- Use it: "click this whenever it appears", "tell me whenever this appears", "just count how many times you see it", "look for the object I showed you yesterday"
- Look after them: "which pictures do you have", "show me the golden button", "rename it", "undo that", "forget that reference" (asks before it deletes a kept one)

"I want to show you something" can also mean showing how you do a thing with the mouse, so Jarvis asks which.

## The panel

Drop a picture, press Command V, choose a file, or select on the screen as it is at that moment. Click the thing and Jarvis suggests a box, or draw it
yourself. "Mark where to press" sets another spot than the middle. "Test" looks in the window behind the panel. Esc cancels, and nothing is kept.

## Which picture works best

A piece of the screen with a little of what surrounds the thing: "Select on screen" does that by itself. A second example on another background helps
most. A crop cut tight around a thin line icon leaves open which part of it is the icon, and Jarvis says so.

## What is kept, and where

`data/references/`, one file for each named thing, readable only by you: the marked part of each picture with 24 points around it, what it is recognised by,
and up to five earlier versions. Whole screenshots, unmarked parts and cancelled pictures are not kept. Nothing leaves the Mac, and the language model gets
only the names. A thing without a name is forgotten when Jarvis quits.

## From the phone

Pictures are not taken over the phone link. It runs over ntfy.sh, a public server: whoever knows the topic's name can read and write there, messages
stay for 12 hours, and a picture would lie at a public address. Two protected ways exist already, both from Apple and both between your own devices:

- Copy the picture on the iPhone, then say "use the image I just copied" at the Mac (Universal Clipboard; needs Handoff on both).
- AirDrop it to the Mac and choose the file.

A way of its own would need: a key made on the Mac and given to the phone by a QR code; pictures encrypted and signed with it before they leave the phone,
with a number that is accepted once; a small app or Shortcut on the phone that can do this; and the checks `refs.open_image` already makes (kind, bytes,
sides, wholeness) after decrypting. ntfy could then carry it as sealed bytes in parts, but its limits and the 12 hours remain. That is a project of its own.

## How it works

| Part | File |
|---|---|
| Requests about pictures, trying out, feedback | `jarvis/demo/given.py`, examples for the model in `given.jsonl` |
| The panel, only while it is open, a process of its own | `jarvis/ui/show_me*.py` |
| Reading pictures and finding the thing's edges, in a helper that ends after each job | `jarvis/demo/refs.py` |
| Named things | `jarvis/demo/library.py` |
| Recognition, watching, pressing, stopping: the same as for a thing shown by a click | `sight.py`, `lookout.py`, `play.py`, see `WATCH.md` |
| The frames | `jarvis/ui/outlines.py` |

All limits of Visual Watch hold here too: no clicks in games that ban them, none in apps that stay yours, a number and a yes for whatever sends or
deletes, one window, the stop key, and no click on anything Jarvis isn't sure of.
