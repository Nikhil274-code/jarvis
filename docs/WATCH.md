# Watching for a thing and pressing it each time it comes up

You show it once: click the thing while Jarvis watches ("watch me", click, "click this whenever it appears"). From then on Jarvis looks for it
anywhere in that one window and does the same click once each time it shows up, silently, until the time or number you gave is reached, or you stop it.

## What you can say

Said in your own words; these are only examples.

- Start: "click this whenever it appears", "keep looking for this for ten minutes", "do it twenty times", "only tell me when you see it", "just count them"
- Meanwhile: "only this one, ignore the similar ones", "wait for the next one", "stop after the next one", "five more minutes", "don't click, just tell me"
- Ask: "how many have you found", "how many did you miss", "how much time is left", "why didn't you click that"
- End: "stop", Esc, or take the mouse. "Pause" and "resume" work too.

It never says "found it", "clicked" or "done". It speaks when you ask, when it must stop for a reason you should know, or when you wanted to be told.

## Three ways of repeating, one engine

| | Finds the place by | Ends |
|---|---|---|
| Exact | the same place and timing as shown | after the rounds asked for |
| Adaptive | what the button is: its name, kind, text and neighbours | the same, or when something on the screen says so |
| Watching | what the thing looks like, anywhere in the window, whenever it comes | time, number, or you |

Watching uses the same recording, player process, stop key, watchdog, permission and window checks as the other two (`jarvis/demo/`: record, place,
play, session). New are `lookout.py` (what to do when something comes and goes), `sight.py` (is it the same thing?) and `frames.py` (the pictures).

## How it looks

1. Where the app itself says what is in its window (buttons with names), Jarvis asks the app and takes no pictures at all.
2. Otherwise macOS sends one picture of that one window a second while it changes. When it sends nothing for 1.2 s, Jarvis asks for one: silence also comes when macOS has stopped looking, and Jarvis must not sit there blind. After 5 s without any, the pictures are begun anew. Single extra pictures are taken only
   around an event: one to confirm before each click, one a quarter of a second after it, one when a clicked thing is first gone.
3. Only the newest picture is kept, in memory. Nothing is saved, no other window or desktop is seen, no AI model runs, nothing goes to the internet.
4. When it ends, the picture stream and its process end too.

## When it clicks

A match is judged on the sharp picture by colour, outline and inner detail. It needs two looks that agree, and one more right before the click. Anything
that fits only partly is counted as "not sure" and left alone. What was clicked isn't clicked again until it has really gone; a flicker, or a panel
sliding over it, doesn't make it a new one.

It pauses or stops when the window closes or is covered, another app comes forward, a dialog appears, the screen locks, or you use the mouse.
Buttons that buy, pay, send or delete aren't pressed by watching.

## What it can't do

- Tell apart two things that look the same in every way that shows. A white button on a white page is known by its sign only; its edge can't be seen.
- Catch what is on the screen for less than about a second.
- Work while the screen is locked, in Roblox, or in windows macOS won't let be photographed.
- Notice that something vanished in the last tenth of a second before the click: that click lands on what is behind it.

## Limits in the code and where they come from

`sight.py`: `SHARP_SURE` and `SHARP_FITS` were set with `tmp/sight/calibrate.py` on drawn shapes, letters and icons in light and dark, three quarters
to twice the size. `lookout.py`: `GONE` 0.15 s, `AGREE` 0.045 s and `CAME` 2.5 s follow from the picture rate and from what the practice app showed.
