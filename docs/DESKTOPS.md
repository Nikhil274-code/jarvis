# Working on another desktop

"On Desktop 2, search for headphones" opens a tab in the Safari window that is really on Desktop 2. You stay where you are.

## How a request gets there

1. `jarvis/spaces.py` `names_a_place()`: does the sentence name another desktop, screen or window? Grammar only. If so, shortcuts and the usual tools are out.
2. The model gets the list of what is really open where, and picks one of the `there_` tools (`jarvis/tools/elsewhere.py`).
3. `check()` holds it to the user's words: the place, the command and the figures have to be theirs.
4. `spaces.find_space()` and `find_window()` find the one real window, or ask which one.
5. The request is bound to that window: desktop, window number, process and the time the app was started.
6. Right before each step `still_there()` looks again. Closed, moved or restarted: it stops and says so.
7. `jarvis/focus.py` watches each step: the app in front, its window on top, the desktop each screen shows, and the clipboard. A change counts as the user's only when they were seen making it: command-tab or a similar key, a swipe, a click on the Dock or on the very window that came forward. Typing proves nothing. Anything else counts as Jarvis's doing: the work stops, it is said, and that way of working is not used again for that version of the app. A clipboard that changed is said, not held against the method. One step is watched at a time, so the right one is blamed; steps take under a second, and the waiting in between runs side by side.
8. `jarvis/background_apps.py` looks once more (same window, same process, same desktop), does the step and looks at the result. Anything it couldn't see is said as not seen. If the app gives no answer to a change, Jarvis says it can't tell whether it happened, and doesn't try again.

## Several things at once, and cancelling

- Up to 6 tasks run side by side (`jarvis/tasks.py`); more wait their turn. Two tasks never work in one window; the second is refused with "I'm still busy there".
- States: QUEUED, RUNNING, WAITING_FOR_APPLICATION (a command runs in Terminal), VERIFYING, then COMPLETED, PARTIALLY_COMPLETED, FAILED, CANCELLED or UNKNOWN_AFTER_DISPATCH (sent, no answer). Pausing isn't possible, and Jarvis says so.
- "Cancel ..." stops a task only when every telling word fits it. Several fit, or only some of the words: it asks which one. "Stop the music" or "stop talking" never stops a task.
- A step already sent to an app is let finish, and what it did is said. In Terminal, only a command Jarvis started itself gets Control-C.

Nothing runs between requests. Reading every desktop and window takes about 5 ms, so it is read when needed.

## What each app can do

`CAN` in `jarvis/background_apps.py` is the only place in the code that decides this; the table below explains it. Measured on macOS 27.2.1 on 20 December 2026.
"Live": run against the real app. "Pretend": only with the scripts caught (`tests/background.py`) or on the pretend Mac (`tests/fake_desktops.py`). "Not tested": the table says UNTESTED.

What UNTESTED means when it runs: it is refused, with a sentence saying it hasn't been tried, unless it changes nothing that matters (a new tab, reading, showing a folder, moving a window on its screen) or the user said yes to this very thing. Even then only inside a watched step. It is then tried once; what was seen (nothing came forward, it worked, a minimized or hidden window stayed so) makes it verified or unsupported for that version of the app. Running a command in Terminal and writing in Excel always need a yes, however well tested.

To forget what was learned and stood down: delete `data/background_methods.json`.

| App | Read | Change | Page or folder | Off the showing desktop | Minimized | Full screen, hidden | New window | Result checked |
|---|---|---|---|---|---|---|---|---|
| Safari | live | no | live | live | live | not tested | only from a full-screen app to the one plain desktop, live | title and text, live |
| Chrome | no (needs JavaScript from Apple Events, off by default) | no | live | not tested | **no**: it pops up, live | not tested | **no**: it jumps to the front, live | title and address, live |
| TextEdit | live | adds at the end, live | no | live | not tested | not tested | no | reads it back, live |
| Finder | names in the folder: failed live (a script error, fixed since, not run again); no tool uses it yet | no | live | live | **no**: showing another folder brought it up again, live | not tested | as Safari, live | reads the folder back, live |
| Excel | pretend | adds rows, pretend | no | not tested | not tested | not tested | no | reads each row back, pretend |
| Terminal | pretend | runs a command after a yes, pretend | no | not tested | not tested | not tested | no | exit code, pretend |
| Notes, WhatsApp, VS Code, other apps | no | no | no | no | no | no | no | refused before anything is touched |

In front of the user (`"front"` in `CAN`; other tools do the work there, by keyboard and Accessibility): Safari, Chrome, Finder and TextEdit have been used live, Excel and Terminal are untested, so for those two Jarvis says "I can try", not "I can".

`places(app, what)` gives the whole row, and `standing()` adds what is only so at the moment: "not now" for a minute after the app didn't answer, "needs permission" after macOS refused Automation, until the next good answer. Both are told to the model with the list of windows, so they aren't promised away.

A yes to adding lines is for the window that was asked about (its id, process and desktop), not for whichever fits the words by then.

Safari keeps telling its own tab apart when the user closes or opens other tabs (live: one closed; pretend: closed, opened, both at once).

The focus watch was tested on the pretend screen for: typing in another window of the same app (Safari, TextEdit), typing in another app, command-tab and clicks at the same moment, a desktop change without an app change, the clipboard, two steps at once. Live it was only seen to leave the user alone; a theft was never caught live, since none happened. To check it by hand, see below.

Never run live, and so untested live: Chrome (it had no window, and opening one takes the front), Terminal and Excel (both would raise a macOS permission question). Their rows rest on the pretend tests and on what their scripting offers.

TextEdit after opening a file: on 21 December, opening the test's own file brought back a second, older TextEdit window as the app started, and the check stopped instead of guessing which was its own; on 20 December the same thing made the steps after it work on the wrong window, so they said "closed". The live check now picks its window by the document's name. The TextEdit rows themselves stand on the 20 December run, where adding and reading back worked.

Excel and Terminal would raise a permission question the first time, so they were not run. Their scripts are known to be valid AppleScript for those apps, nothing more. Notes is left out because it can't say which note a window shows.

The Chrome results are from an earlier probe; the live check skipped Chrome, because it had no window open and opening one takes the front.

To repeat the live check: `.venv/bin/python tmp/probes/live_adapters.py`. It only runs when nobody has touched the Mac for two minutes, stops when you come back, and uses windows and files of its own.

Calendar, Reminders, Music and Spotify are not tied to a window; their existing tools already work without coming forward.

## What macOS doesn't allow

- Moving another app's window to another desktop. The private calls that did this are still there and do nothing (tried on real Finder and TextEdit windows). Moving a window to another *screen* works through its position.
- Opening a window on a desktop you name. New windows go to the desktop that is showing.
- Asking in a public way which desktop a window is on. `spaces.py` uses private, read-only calls for that, checks they exist, and says it can't tell when they don't.

## Checking it by hand

These need a person at the keyboard, so they were not run by Jarvis's own checks.

1. Typing in the same app. Open two Safari windows, one on Desktop 1 and one on Desktop 2. Stay on Desktop 1, click into a text box of the window there and keep typing. Say "On Desktop 2, search for headphones". Expected: you stay on Desktop 1, every letter lands in your box, and Jarvis says the search is open on Desktop 2.
2. Typing in another app. The same while you type in Notes. Expected: the same.
3. Switching at the same moment. Say "On Desktop 2, search for lamps" and press command-tab right away. Expected: you are where command-tab took you, and the search is done; Jarvis doesn't call your switch its own.
4. If something ever does jump forward: Jarvis says so, stops there, and doesn't use that way of working again until the app is updated. Deleting `data/background_methods.json` gives it another chance.
5. Cancelling: with a search running on Desktop 2 and a build on Desktop 3, say "cancel that". Expected: "Which one, ...?" Answer "the build". Expected: only the build is cancelled.
