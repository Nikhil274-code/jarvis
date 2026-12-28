"""Answer the question on screen with a hotkey (Cmd held, then E, then 0), even while Jarvis is asleep (the user,
2026-12-11). The front window's text is read with macOS's on-device text recognition; Gemma finds the question.
A multiple-choice question gets its answer clicked; any other gets a small box at the top middle of the screen
(jarvis/ui/app.py), which never takes focus and lets clicks through. Nothing read off the screen is logged.
"""

import re
import threading
import time

from jarvis.ui import events

PROMPT = """Below is the text on the user's screen, read by text recognition, one numbered line per piece of text.
Find the question the user is pointing at: their mouse pointer is at line {pointer}. Answer the question that line
belongs to (the question text or one of its options), not any other question on the screen.

If it is multiple choice, reply exactly in this form:
MCQ
OPTION: <the number of the line that holds the correct option's text (an option, never the question's own line)>
ANSWER: <the correct option's text, copied exactly as it appears on that line>

If it is any other question, reply exactly in this form:
OPEN
ANSWER: <the answer: as short as it can be, but complete. A short answer for a short question; when it truly needs
more (a full program, a proof, many steps), give all of it, never cut short. Code goes in a ``` block.>

If there is no question on the screen, reply with the single word NONE.

Screen text:
{lines}"""
OPTION_RE = re.compile(r"OPTION:\s*(\d+)")
ANSWER_RE = re.compile(r"ANSWER:\s*(.+)", re.S)
MAX_LINES = 150
NEAR_Y, NEAR_X = 320, 700  # points around the pointer that are read

_running = threading.Lock()
_cancel = threading.Event()
_state = {"mcq": False, "question_found": False, "option_text": {}}  # this press turned out to be a multiple-choice question
CLICK_DELAY_SECONDS = 1


def _all_lines() -> list[tuple[str, float, float, float, float]]:
    """Every text line in the front window, in screen points: (text, x, y, w, h)."""
    from AppKit import NSScreen
    from jarvis.tools import screen
    from jarvis.tools.activity import front_app
    frame = NSScreen.mainScreen().frame()
    sw, sh = frame.size.width, frame.size.height
    box = screen.app_window(front_app()) if front_app() else None
    lines = []
    for text, x, y, w, h in screen._ocr():
        px, py, pw, ph = x * sw, y * sh, w * sw, h * sh
        if box and not (box[0] - 2 <= px + pw / 2 <= box[0] + box[2] + 2 and box[1] - 2 <= py + ph / 2 <= box[1] + box[3] + 2):
            continue  # another window's text
        if text.strip():
            lines.append((text.strip(), px, py, pw, ph))
    return lines


def _window_lines(lines=None) -> list[tuple[str, float, float, float, float]]:
    """Text lines in the front window near the pointer, top to bottom, in screen points: (text, x, y, w, h)."""
    lines = _all_lines() if lines is None else lines
    # Only the text around the mouse pointer: on a page full of menus, ads and other questions, the user points at
    # the one they mean (the user, 2026-12-11).
    cx, cy = _pointer()
    near = [t for t in lines if abs(t[2] + t[4] / 2 - cy) <= NEAR_Y and t[1] <= cx + NEAR_X and t[1] + t[3] >= cx - NEAR_X]
    if len(near) >= 3:
        lines = near
    return sorted(lines, key=lambda t: (round(t[2] / 6), t[1]))[:MAX_LINES]


def _pointer() -> tuple[float, float]:
    """The mouse pointer, in screen points from the top left (what the text boxes use)."""
    import Quartz
    p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return p.x, p.y


def _nearest(lines) -> int:
    """The 1-based number of the line closest to the pointer."""
    cx, cy = _pointer()
    def gap(t):
        dx = max(t[1] - cx, 0, cx - (t[1] + t[3]))
        dy = max(t[2] - cy, 0, cy - (t[2] + t[4]))
        return dx * dx + 4 * dy * dy  # a line above or below counts more than one beside
    return min(range(len(lines)), key=lambda i: gap(lines[i])) + 1


def _norm(text: str) -> str:
    return re.sub(r"^\s*(?:\(?[a-hA-H1-8][).:]|[○●◯•-])\s*", "", text).strip().lower()


def _option_line(lines, answer_text: str, said: int, pointer: int) -> int:
    """The line holding the option Gemma chose, found by its text: Gemma's line number alone picked the question
    line (the one it was told the pointer is on), 2026-12-11. 0 if no line on screen matches the answer."""
    import difflib
    want = _norm(answer_text)
    if not want:
        return 0
    def score(i):
        got = _norm(lines[i - 1][0])
        if not got:
            return 0.0
        if got == want:
            return 1.0
        return difflib.SequenceMatcher(None, got, want).ratio()
    if said and said != pointer and score(said) >= 0.75:
        return said
    scored = [(score(i), -abs(i - pointer), i) for i in range(1, len(lines) + 1)]
    best = max(scored)
    return best[2] if best[0] >= 0.75 else 0


MCQ_PROMPT = """Answer this multiple-choice question. The text was read off the screen, so small reading mistakes
are possible.

Topic (the window's title): {topic}
Question: {question}
Options:
{options}

Work it out in at most 6 short lines. If an option looks garbled by the text reading, ignore it. If the question asks to select all that apply (or says more than one may be
correct), several options can be correct; otherwise exactly one is. Finish with one last line exactly like this:
ANSWER: <the letter, or letters separated by commas>"""
AX_PROMPT = """Answer this multiple-choice question from a web page.

Topic (the page's title): {topic}
Question: {question}
Options:
{options}

{how}
Work it out in at most 6 short lines, checking each option against what you know. Finish with one last line
exactly like this:
ANSWER: <the letter, or letters separated by commas>"""
LETTERS = "ABCDEFGH"
FINAL_RE = re.compile(r"ANSWER:\s*([A-H](?:\s*(?:,|and)\s*[A-H])*)\b", re.I)
MARK_RE = re.compile(r"^[○◯●•oO0]$|^\W{0,2}$")  # a radio button or checkbox read as a letter, or nothing


def _mcq_block(lines) -> tuple[str, list[int]] | None:
    """The question nearest the pointer and the lines of its options (indexes into lines, top to bottom), found
    from the layout; None if what's around the pointer doesn't look like a question with options."""
    cx, cy = _pointer()
    order = sorted(range(len(lines)), key=lambda i: (lines[i][2], lines[i][1]))
    is_q = lambda i: bool(QUESTION_LINE_RE.match(lines[i][0])) or lines[i][0].rstrip().endswith("?")
    # Only the column the pointer is in: a sidebar's links and an ad beside the quiz aren't its options.
    questions = [i for i in order if is_q(i) and abs(lines[i][1] - cx) < 600]
    if not questions:
        return None
    above = [i for i in questions if lines[i][2] <= cy + 25]
    q = above[-1] if above else min(questions, key=lambda i: abs(lines[i][2] - cy))
    qx, qw = lines[q][1], lines[q][3]
    text, last_y = [lines[q][0]], lines[q][2] + lines[q][4]
    options, started, prev = [], False, None  # prev: (index into options, x, bottom) of the last option line
    merged: dict[int, str] = {}
    for i in order[order.index(q) + 1:]:
        t, x, y, w, h = lines[i]
        if not (qx - 40 <= x <= qx + max(qw, 400) * 0.6):
            continue  # another column
        if y - last_y > 110 or QUESTION_LINE_RE.match(t):
            break
        if MARK_RE.match(t.strip()):
            continue
        if not started and abs(x - qx) < 6 and y - last_y < h * 0.9 and not text[-1].rstrip().endswith(("?", ":")):
            text.append(t)  # the question's own wrapped text
        elif prev and abs(x - prev[1]) < 6 and y - prev[2] < h * 0.5:
            merged[options[prev[0]]] = merged.get(options[prev[0]], lines[options[prev[0]]][0]) + " " + t  # wrapped option
            prev = (prev[0], x, y + h)
        else:
            started = True
            options.append(i)
            prev = (len(options) - 1, x, y + h)
        last_y = y + h
        if len(options) == len(LETTERS):
            break
    _state["option_text"] = merged
    _state["question_found"] = True
    # Options line up in one column; stray text between them (an inline ad, a code line, a misread mark) doesn't.
    if len(options) >= 3:
        from collections import Counter
        anchor = Counter(round(lines[i][1] / 10) for i in options).most_common(1)[0][0] * 10
        options = [i for i in options if abs(lines[i][1] - anchor) <= 35]
    return (" ".join(text), options) if len(options) >= 2 else None


def _window_title() -> str:
    """The front window's title ("Python File Handling Quiz - PYnative"), as context for the question."""
    import Quartz
    from jarvis.tools.activity import front_app
    app = front_app()
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly
                                               | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []:
        if w.get("kCGWindowLayer") == 0 and str(w.get("kCGWindowOwnerName", "")).strip("\u200e") == app:
            return str(w.get("kCGWindowName") or "")
    return ""


def decide(brain, lines) -> dict:
    """{"kind": "mcq", "clicks": [line indexes], "reply"} or {"kind": "open", "text"} or {"kind": "none"}."""
    _state["question_found"] = False
    if block := _mcq_block(lines):
        question, options = block
        full = lambda i: _state.get("option_text", {}).get(i, lines[i][0])
        listed = "\n".join(f"{LETTERS[n]}) {full(i)}" for n, i in enumerate(options))
        reply = brain.write_text([{"role": "user", "content": MCQ_PROMPT.format(
            question=question, options=listed, topic=_window_title() or "unknown")}], max_tokens=1000).strip()
        finals = FINAL_RE.findall(reply)
        picked = sorted({LETTERS.index(c) for c in re.findall(r"[A-H]", finals[-1].upper())} if finals else set())
        return {"kind": "mcq", "clicks": [options[n] for n in picked if n < len(options)], "reply": reply,
                "question": question, "options": [full(i) for i in options]}
    numbered = "\n".join(f"{i}| {t[0]}" for i, t in enumerate(lines, 1))
    reply = brain.write_text([{"role": "user", "content": PROMPT.format(lines=numbered, pointer=_nearest(lines))}],
                             max_tokens=2500).strip()
    if reply.upper().startswith("MCQ") and _state["question_found"]:
        # The layout found the question but not its options: guessing a line by its text clicked another
        # question's option (2026-12-11), so nothing is clicked.
        return {"kind": "mcq", "clicks": [], "reply": reply}
    if reply.upper().startswith("NONE"):
        return {"kind": "none", "reply": reply}
    said = ANSWER_RE.search(reply)
    text = said[1].strip() if said else reply
    if reply.upper().startswith("MCQ"):  # options the layout didn't show: find the line by the answer's text
        m = OPTION_RE.search(reply)
        said_line = int(m[1]) if m and 1 <= int(m[1]) <= len(lines) else 0
        line = _option_line(lines, text, said_line, _nearest(lines))
        return {"kind": "mcq", "clicks": [line - 1] if line else [], "reply": reply}
    return {"kind": "open", "text": text, "reply": reply}


def answer(brain) -> str:
    """Reads, decides and acts; returns what was done, for the log (never the screen's text)."""
    from jarvis.tools import screen
    from jarvis.tools.activity import front_app
    app = front_app()
    # A web page's own radio buttons and checkboxes, read through Accessibility: exact labels, nothing misread
    # (text recognition got about 3 in 12 right on a quiz, 2026-12-12). Text recognition only when there are none.
    try:
        group = _ax_group_at_pointer(_ax_groups(_ax_items(False)))
    except Exception as e:
        print(f"[answer] Accessibility read failed: {type(e).__name__}: {e}")
        group = None
    if group:
        _state["mcq"] = True
        got = _ax_decide(brain, group)
        if not got["picks"]:
            return "multiple choice (page controls), but no option could be picked: left alone"
        _cancel.clear()
        if _cancel.wait(CLICK_DELAY_SECONDS):
            return "cancelled with Esc"
        if front_app() != app:
            return f"not marked: {front_app() or 'another app'} is in front now"
        for option in got["picks"]:
            _press(option)
            time.sleep(0.15)
        return f"marked {len(got['picks'])} of {len(got['options'])} options (page controls)"
    lines = _window_lines()
    if not lines:
        events.answer_box("I couldn't read any text in the window in front.")
        return "no text"
    got = decide(brain, lines)
    # A multiple-choice question is never shown or said, even when it can't be marked (the user, 2026-12-11).
    _state["mcq"] = got["kind"] == "mcq"
    if got["kind"] == "none":
        events.answer_box("I couldn't find a question on the screen.")
        return "no question"
    if got["kind"] == "mcq":
        if not got["clicks"]:
            return "multiple choice, but no option could be picked: left alone"
        # A wait before clicking, so a press by mistake can be taken back: Esc cancels it, and so does
        # leaving the app (the user, 2026-12-11).
        _cancel.clear()
        if _cancel.wait(CLICK_DELAY_SECONDS):
            return "cancelled with Esc"
        if front_app() != app:
            return f"not marked: {front_app() or 'another app'} is in front now"
        for i in got["clicks"]:
            _, x, y, w, h = lines[i]
            screen.click_point(x + min(w / 2, 20), y + h / 2)  # on the option's text: clicking a label picks it
            time.sleep(0.25)
        # No box for a multiple-choice answer: the click is the answer (the user, 2026-12-11).
        return f"marked {len(got['clicks'])} option(s)"
    text = got["text"]
    code = "```" in text
    text = re.sub(r"```[\w+-]*\n?", "", text).strip()
    events.answer_box(text, code=code)
    return f"answered in the box ({len(text)} characters)"


def start(busy: threading.Lock, brain, touch):
    """Runs on the hotkey; waits for Jarvis to finish talking rather than talking over itself with the model."""
    def run():
        if not _running.acquire(blocking=False):
            return  # already answering: a second press does nothing
        _state["mcq"] = False
        try:
            if not busy.acquire(timeout=20):
                events.answer_box("Jarvis is busy. Press it again in a moment.")
                return
            try:
                brain.preload()
                print(f"[answer] {answer(brain)}")
            finally:
                touch()
                busy.release()
        except Exception as e:  # say it in the box: a hotkey with no visible result looks broken
            print(f"[answer] failed: {type(e).__name__}: {e}")
            if not _state["mcq"]:
                events.answer_box(f"That didn't work: {e}")
        finally:
            _running.release()

    events.on("answer_cancel", _cancel.set)  # Esc within the wait (jarvis/ui/app.py)
    events.on("answer_screen", lambda: threading.Thread(target=run, name="answer-screen", daemon=True).start())


QUESTION_LINE_RE = re.compile(r"^(\d{1,2})\.\s+\S")


# ---- reading the page through Accessibility: exact options and positions, no text recognition ------------

AX_ROLES = {"AXRadioButton", "AXCheckBox", "AXStaticText", "AXHeading"}
AX_MAX_NODES = 12000


def _ax_items(window_only_visible: bool = True) -> list[dict]:
    """Radio buttons, checkboxes and text on screen in the front app's window: {"role", "text", "x", "y", "w",
    "h", "el", "checked"}, in screen points from the top left."""
    from jarvis.tools import ui_control as ui
    from jarvis.tools import screen
    from jarvis.tools.activity import front_app
    _, app_el = ui._app()
    window = ui._get(app_el, "AXFocusedWindow") or ui._get(app_el, "AXMainWindow")
    box = screen.app_window(front_app())
    out, stack, seen = [], [window] if window is not None else [], 0
    while stack and seen < AX_MAX_NODES:
        el = stack.pop()
        seen += 1
        role = ui._get(el, "AXRole")
        pos, size = ui._get(el, "AXPosition"), ui._get(el, "AXSize")
        frame = None
        if pos is not None and size is not None:
            import ApplicationServices as AS
            ok_p, p = AS.AXValueGetValue(pos, AS.kAXValueCGPointType, None)
            ok_s, sz = AS.AXValueGetValue(size, AS.kAXValueCGSizeType, None)
            if ok_p and ok_s:
                frame = (p.x, p.y, sz.width, sz.height)
        if frame and box and window_only_visible and role in AX_ROLES and (frame[1] + frame[3] < box[1]
                                                                           or frame[1] > box[1] + box[3]):
            continue  # off screen
        if role in AX_ROLES and frame and frame[3] > 0:
            text = ""
            for attr in ("AXTitle", "AXDescription", "AXValue"):
                v = ui._get(el, attr)
                if isinstance(v, str) and v.strip():
                    text = " ".join(v.split())
                    break
            checked = ui._get(el, "AXValue") if role in ("AXRadioButton", "AXCheckBox") else None
            out.append({"role": role, "text": text, "x": frame[0], "y": frame[1], "w": frame[2], "h": frame[3],
                        "el": el, "checked": checked})
        stack.extend(reversed(ui._get(el, "AXChildren") or []))
    return out


def _ax_groups(items: list[dict]) -> list[dict]:
    """The page's questions: each run of radio buttons or checkboxes in one column is one question's options,
    with the text above them (back to the previous question's options) as its question."""
    controls = sorted((i for i in items if i["role"] in ("AXRadioButton", "AXCheckBox") and i["x"] > -5000),
                      key=lambda i: (i["y"], i["x"]))
    groups: list[list[dict]] = []
    for c in controls:
        g = groups[-1] if groups else None
        if g and c["role"] == g[-1]["role"] and abs(c["x"] - g[-1]["x"]) < 12 and c["y"] - g[-1]["y"] < 90:
            g.append(c)
        else:
            groups.append([c])
    texts = [i for i in items if i["role"] in ("AXStaticText", "AXHeading") and i["text"] and i["x"] > -5000]
    out, prev_bottom = [], -1e9
    for g in groups:
        if len(g) < 2:
            prev_bottom = g[-1]["y"] + g[-1]["h"]
            continue
        labels = {o["text"] for o in g}
        top = g[0]["y"]
        above = [t for t in texts if max(prev_bottom, top - 700) < t["y"] < top - 2 and g[0]["x"] - 60 <= t["x"]
                 and t["text"] not in labels]
        seen, words = set(), []
        for t in sorted(above, key=lambda t: (t["y"], t["x"])):
            if t["text"] not in seen:
                seen.add(t["text"])
                words.append(t["text"])
        question = " ".join(words)[-900:]
        out.append({"question": question, "options": g, "multi": g[0]["role"] == "AXCheckBox",
                    "top": (min(t["y"] for t in above) if above else top - 60), "bottom": g[-1]["y"] + g[-1]["h"]})
        prev_bottom = g[-1]["y"] + g[-1]["h"]
    return out


def _ax_group_at_pointer(groups: list[dict]) -> dict | None:
    """The question the pointer is on (its text or its options), else the nearest within 250 points."""
    _, cy = _pointer()
    inside = [g for g in groups if g["top"] - 15 <= cy <= g["bottom"] + 15]
    if inside:
        return inside[0]
    near = sorted(groups, key=lambda g: min(abs(cy - g["top"]), abs(cy - g["bottom"])))
    if near and min(abs(cy - near[0]["top"]), abs(cy - near[0]["bottom"])) <= 250:
        return near[0]
    return None


def _ax_decide(brain, group: dict) -> dict:
    options = group["options"]
    listed = "\n".join(f"{LETTERS[n]}) {o['text']}" for n, o in enumerate(options[:len(LETTERS)]))
    how = ("It has checkboxes: one or more options are correct; pick every correct one." if group["multi"] else
           "It has radio buttons: exactly one option is correct.")
    reply = brain.write_text([{"role": "user", "content": AX_PROMPT.format(
        question=group["question"] or "(no question text found)", options=listed, how=how,
        topic=_window_title() or "unknown")}], max_tokens=1000).strip()
    finals = FINAL_RE.findall(reply)
    picked = sorted({LETTERS.index(c) for c in re.findall(r"[A-H]", finals[-1].upper())} if finals else set())
    picked = [n for n in picked if n < len(options)]
    if not group["multi"]:
        picked = picked[:1]
    elif len(picked) > 1:
        # Select-all: each ticked option is checked again on its own; a whole list at once let a made-up
        # function through (os.rmfile, 2026-12-12). At least one stays ticked.
        kept = [n for n in picked if _option_holds(brain, group["question"], options[n]["text"])]
        dropped = [options[n]["text"] for n in picked if n not in kept]
        if kept and dropped:
            reply += f"\n[second check dropped: {dropped}]"
            picked = kept
    return {"kind": "mcq", "picks": [options[n] for n in picked], "reply": reply, "question": group["question"],
            "options": [o["text"] for o in options], "multi": group["multi"]}


CHECK_PROMPT = """A question asks: {question}
One of its answer options is: {option}

Is that option a correct answer to the question? Things that don't exist (a function, method or mode that isn't real)
are not correct. Give one short line of reasoning, then a last line that is exactly YES or NO."""


def _option_holds(brain, question: str, option: str) -> bool:
    reply = brain.write_text([{"role": "user", "content": CHECK_PROMPT.format(question=question[-400:],
                                                                             option=option)}], max_tokens=200)
    last = reply.strip().splitlines()[-1].upper() if reply.strip() else ""
    return "NO" not in re.findall(r"\b(YES|NO)\b", last)[-1:]


def _press(option: dict):
    """Ticks an option through Accessibility; a real click on it if the page ignored that."""
    from jarvis.tools import screen
    from jarvis.tools import ui_control as ui
    el = option["el"]
    if ui._get(el, "AXValue") in (1, True):
        return  # already ticked: pressing a checkbox again would untick it
    ui._ax().AXUIElementPerformAction(el, "AXPress")
    time.sleep(0.2)
    if ui._get(el, "AXValue") not in (1, True):
        screen.click_point(option["x"] + option["w"] / 2, option["y"] + option["h"] / 2)
