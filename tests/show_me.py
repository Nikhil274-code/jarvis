"""Showing Jarvis a picture (jarvis/ui/show_me.py and its three helpers). No window is ever put on screen, the screen is not looked at, and the
real clipboard is not touched: views are drawn into picture files, mouse and keys are made-up events given to the views, the pasteboard is a
private one, and macOS's screencapture and the recognition (jarvis/demo/refs.py) have stand-ins.

    .venv/bin/python tests/show_me.py          the checks
    .venv/bin/python tests/show_me.py shots    ... and draws the panel in its states into tmp/r4/panel_shots
"""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import time
import types
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import cv2  # noqa: E402
import numpy as np  # noqa: E402
from AppKit import (NSApplication, NSApplicationActivationPolicyProhibited, NSBitmapImageFileTypePNG, NSColor, NSEvent,  # noqa: E402
                    NSEventModifierFlagCommand, NSEventModifierFlagShift, NSEventTypeKeyDown, NSEventTypeLeftMouseDown,
                    NSEventTypeLeftMouseDragged, NSEventTypeLeftMouseUp, NSEventTypeMouseMoved, NSPasteboard, NSPasteboardTypePNG,
                    NSPasteboardTypeTIFF, NSBezierPath, NSBitmapImageRep, NSGraphicsContext, NSCompositingOperationSourceOver)
from Foundation import NSURL, NSData, NSMakePoint, NSMakeRect, NSObject  # noqa: E402

from jarvis.ui import show_me, show_me_freeze as freezing, show_me_geometry as g, show_me_views as views  # noqa: E402

SHOTS = ROOT.parent / "panel_shots"
good = bad = 0
boards = []


def check(name, ok, got=""):
    global good, bad
    good, bad = good + bool(ok), bad + (not ok)
    if not ok:
        print(f"FAIL {name}\n     {got}", flush=True)


# -- stand-ins ---------------------------------------------------------------------------------
class BadImage(ValueError):
    pass


class Picture:
    def __init__(self, pixels, alpha, dots):
        self.pixels, self.alpha, self.dots = pixels, alpha, dots


GOLD = (40, 180, 235)
asked = []  # what refs.suggest was asked


def open_image(source, dots=None):
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    p = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if p is None:
        raise BadImage("That isn't a picture I can open.")
    alpha = p[:, :, 3] if p.ndim == 3 and p.shape[2] == 4 else None
    return Picture(p[:, :, :3], None if alpha is None or alpha.min() == 255 else alpha, dots)


def suggest(picture, x, y):
    """The box of the gold all around, if the click is on gold."""
    asked.append((picture.pixels.shape[:2], x, y, picture.dots))
    is_gold = (np.abs(picture.pixels.astype(int) - GOLD).max(2) < 12).astype(np.uint8)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(is_gold)
    n = labels[y, x]
    return tuple(stats[n][:4]) if n else None  # numpy numbers on purpose: json can't write those


sys.modules["jarvis.demo.refs"] = types.SimpleNamespace(BadImage=BadImage, open_image=open_image, suggest=suggest)


def page(w=900, h=560, at=(520, 300), scale=1.0):
    """A made-up page with a gold button: its box is (*at, 150, 48) times scale."""
    p = np.full((h, w, 3), (246, 244, 240), np.uint8)
    cv2.rectangle(p, (0, 0), (w, int(46 * scale)), (92, 62, 40), -1)
    for i in range(4):
        x = int((40 + 210 * i) * scale)
        cv2.rectangle(p, (x, int(90 * scale)), (x + int(180 * scale), int(230 * scale)), [(205, 190, 170), (180, 200, 180), (190, 180, 215), (170, 200, 215)][i], -1)
        cv2.putText(p, f"Item {i + 1}", (x + 8, int(255 * scale)), cv2.FONT_HERSHEY_SIMPLEX, 0.6 * scale, (70, 70, 70), 1, cv2.LINE_AA)
    for (x, y), c in ((at, GOLD), ((at[0] - 200, at[1]), (170, 170, 170))):
        x, y = int(x * scale), int(y * scale)
        cv2.rectangle(p, (x, y), (x + int(150 * scale) - 1, y + int(48 * scale) - 1), c, -1)
        cv2.putText(p, "Claim", (x + int(42 * scale), y + int(31 * scale)), cv2.FONT_HERSHEY_SIMPLEX, 0.75 * scale, (30, 60, 80), 2, cv2.LINE_AA)
    return p


def png(p):
    return cv2.imencode(".png", p)[1].tobytes()


class Desk:
    """A panel that is never shown, and everything around it."""

    def __init__(self, screens=None, may_look=True, fails=None):
        self.dir = Path(tempfile.mkdtemp(prefix="show-me-test-"))
        self.sent, self.left, self.files, self.taken = [], 0, [], []
        self.board = NSPasteboard.pasteboardWithName_(f"jarvis-test-{uuid.uuid4()}")
        boards.append(self.board)
        self.screens = screens or [{"frame": (0, 0, 900, 560), "dots": 1.0, "p": page()}]
        self.fails = fails
        self.panel = show_me.Panel.alloc().init().start(
            self.dir, send=lambda m: self.sent.append(json.loads(json.dumps(m))), leave=self.leave, take=self.take,
            displays=lambda: [{k: v for k, v in s.items() if k != "p"} for s in self.screens], choose=lambda: self.files,
            board=lambda: self.board, may_look=lambda: may_look, show=False)
        self.v = self.panel.picture

    def leave(self): self.left += 1

    def take(self, paths):
        self.taken.append(paths)
        for path, s in zip(paths, self.screens):
            Path(path).write_bytes(png(s["p"]))
        if self.fails:
            raise self.fails

    def put(self, data, kind=NSPasteboardTypePNG):
        self.board.clearContents()
        self.board.setData_forType_(NSData.dataWithBytes_length_(data, len(data)), kind)

    def paste(self, p=None):
        self.put(png(page() if p is None else p))
        self.panel.paste_(None)

    def on_disk(self): return sorted(p.name for p in self.dir.iterdir())

    def says(self): return str(self.panel.message.stringValue())

    def examples(self): return self.panel.examples()

    def at(self, x, y):
        """The point of the panel's picture where this pixel is drawn."""
        px, py, _, _ = g.to_view((x, y, 0, 0), self.v.at())
        return px, py


def mouse(view, kind, x, y):
    p = view.convertPoint_toView_(NSMakePoint(x, y), None)
    return NSEvent.mouseEventWithType_location_modifierFlags_timestamp_windowNumber_context_eventNumber_clickCount_pressure_(
        kind, p, 0, 0, 0, None, 0, 1, 1)


def drag(view, *points, up=True):
    view.mouseDown_(mouse(view, NSEventTypeLeftMouseDown, *points[0]))
    for p in points[1:]:
        view.mouseDragged_(mouse(view, NSEventTypeLeftMouseDragged, *p))
    if up:
        view.mouseUp_(mouse(view, NSEventTypeLeftMouseUp, *points[-1]))


def key(code, letter="", flags=0):
    return NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        NSEventTypeKeyDown, (0, 0), flags, 0, 0, None, letter, letter, False, code)


LEFT, RIGHT, DOWN, UP = 123, 124, 125, 126


# -- the arithmetic ------------------------------------------------------------------------------
def test_fit():
    at = g.fit((388, 212), (2940, 1912))
    check("a big picture fits, in the middle", at[0] == 212 / 1912 and at[2] == 0 and at[1] > 0, at)
    check("a tiny one is not blown up without end", g.fit((388, 212), (4, 4))[0] == g.MAX_SCALE)
    size = (2940, 1912)
    for zoom, centre in ((1, None), (3, (100, 100)), (6, (2900, 1900)), (2.5, (1400, 900))):
        at = g.fit((388, 212), size, zoom, centre)
        wrong = [p for p in ((0, 0), (17, 1900), (2939, 3), (1470, 956))
                 if max(abs(a - b) for a, b in zip(g.to_picture(g.to_view((*p, 0, 0), at)[:2], at, size), p)) > 1e-6]
        check(f"there and back again, zoom {zoom}", not wrong, wrong)
        x, y, w, h = g.to_view((0, 0, *size), at)
        check(f"... no empty edge when zoomed in {zoom}", zoom == 1 or (x <= 0 and y <= 0 and x + w >= 388 and y + h >= 212), (x, y, w, h))
    check("outside the picture counts as its edge", g.to_picture((-50, 5000), g.fit((100, 100), (50, 50)), (50, 50)) == (0, 50))


def test_boxes():
    size = (100, 80)
    check("drawn in any direction", g.box_between((30.2, 40.9), (10.7, 20.1), size) == (10, 20, 21, 21) == g.box_between((10.7, 20.1), (30.2, 40.9), size))
    check("never smaller than can be seen", g.box_between((99.5, 79.5), (99.9, 79.9), size) == (96, 76, 4, 4), g.box_between((99.5, 79.5), (99.9, 79.9), size))
    check("moving stops at the edges, keeping its size", g.move((10, 10, 20, 20), 500, -500, size) == (80, 0, 20, 20))
    check("resizing: the edges named, no others", g.resize((10, 10, 20, 20), "nw", -3, 4, size) == (7, 14, 23, 16))
    check("... not past the edge opposite", g.resize((10, 10, 20, 20), "w", 500, 0, size) == (26, 10, 4, 20), g.resize((10, 10, 20, 20), "w", 500, 0, size))
    check("... not past the picture", g.resize((10, 10, 20, 20), "se", 500, 500, size) == (10, 10, 90, 70))
    big, small = (50, 50, 100, 80), (50, 50, 8, 8)
    check("what a press takes hold of", [g.grip(p, big) for p in ((50, 50), (100, 47), (152, 131), (100, 90), (30, 90), (152, 90))]
          == ["nw", "n", "se", "move", None, "e"], [g.grip(p, big) for p in ((50, 50), (100, 47), (152, 131), (100, 90), (30, 90), (152, 90))])
    check("a small box can still be moved by its middle", g.grip((54, 54), small) == "move" and g.grip((45, 45), small) == "nw")
    check("handles: eight, or the corners", len(g.handles(big)) == 8 and len(g.handles(small)) == 4)
    check("the spot goes along with a moved box", g.carry((15, 15), (10, 10, 20, 20), (30, 5, 20, 20)) == (35, 10))
    check("... stays when resized, goes when outside", g.carry((15, 15), (10, 10, 20, 20), (10, 10, 8, 8)) == (15, 15) and g.carry((15, 15), (10, 10, 20, 20), (10, 10, 5, 5)) is None)


def test_cut():
    check("margin all round", g.cut((500, 400, 60, 30), 120, (2940, 1912)) == ((380, 280, 300, 270), (120, 120, 60, 30)))
    check("... as far as there is screen", g.cut((10, 1880, 60, 32), 120, (2940, 1912)) == ((0, 1760, 190, 152), (10, 120, 60, 32)), g.cut((10, 1880, 60, 32), 120, (2940, 1912)))
    check("everything selected: everything kept", g.cut((0, 0, 50, 40), 60, (50, 40)) == ((0, 0, 50, 40), (0, 0, 50, 40)))


def test_displays():
    frames = [(0, 0, 1470, 956), (1470, -100, 1920, 1080), (-800, 0, 800, 600)]
    check("which display a point is on", [g.display_at(p, frames) for p in ((5, 5), (1470, 0), (-1, 10), (9999, 9999))] == [0, 1, 2, 0])
    a, b = (2940, 1912), (1920, 1080)
    check("pictures in the displays' order", g.pair([a, b, b], [a, b, b]) == [0, 1, 2])
    check("... in another order: the sizes tell", g.pair([b, a], [a, b]) == [1, 0])
    for name, pictures, screens in (("one missing", [a], [a, b]), ("one of another size", [a, (5, 5)], [a, b])):
        try:
            check(f"{name}: said, not guessed", False, g.pair(pictures, screens))
        except ValueError:
            check(name, True)


def test_lens():
    check("beside the pointer", g.lens_at((100, 100), 96, (388, 212)) == (118, 0) or g.lens_at((100, 50), 96, (388, 212)) == (118, 68), g.lens_at((100, 100), 96, (388, 212)))
    inside = all(0 <= x <= 388 - 96 and 0 <= y <= 212 - 96 for x, y in (g.lens_at((px, py), 96, (388, 212)) for px in range(0, 389, 4) for py in range(0, 213, 4)))
    check("always all of it in view", inside)
    check("the pixel asked about is in its middle", g.lens_part((50, 50), 96, 4, (100, 100)) == ((38, 38, 24, 24), (0, 0, 96, 96)))
    check("nothing beyond the edge", g.lens_part((0, 100), 96, 4, (100, 100)) == ((0, 88, 12, 12), (48, 0, 48, 48)), g.lens_part((0, 100), 96, 4, (100, 100)))


# -- pictures coming in ----------------------------------------------------------------------------
def test_paste():
    d = Desk()
    check("empty: nothing to save or test", not d.panel.save_button.isEnabled() and not d.panel.test.isEnabled() and not d.panel.remove.isEnabled())
    d.board.clearContents()
    d.panel.paste_(None)
    check("nothing on the clipboard: said", "no picture" in d.says() and not d.examples(), d.says())
    d.board.setString_forType_("some words", "public.utf8-plain-text")
    d.panel.paste_(None)
    check("words on the clipboard: the same", "no picture" in d.says() and not d.examples())
    d.paste()
    e = d.examples()
    check("a pasted picture is an example, all of it, and can be saved", len(e) == 1 and {k: e[0][k] for k in ("box", "point", "kind", "dots", "from")}
          == {"box": None, "point": None, "kind": "is", "dots": None, "from": "paste"} and d.panel.save_button.isEnabled() and d.panel.test.isEnabled(), e)
    check("... kept as PNG in the folder, pixel for pixel", d.on_disk() == ["1.png"] and np.array_equal(cv2.imread(e[0]["file"], cv2.IMREAD_IGNORE_ORIENTATION | cv2.IMREAD_COLOR), page()), d.on_disk())
    see_through = np.dstack([page(), np.full((560, 900), 255, np.uint8)])
    see_through[:100, :, 3] = 0
    d.paste(see_through)
    kept = cv2.imread(d.examples()[1]["file"], cv2.IMREAD_UNCHANGED)
    check("see-through parts stay so", kept.shape[2] == 4 and kept[0, 0, 3] == 0 and kept[300, 0, 3] == 255)
    d.put(cv2.imencode(".tiff", page())[1].tobytes(), NSPasteboardTypeTIFF)
    d.panel.performSelector_withObject_("paste:", None)
    check("TIFF, as most apps copy", len(d.examples()) == 3, d.says())
    d.put(b"\x89PNG broken")
    d.panel.paste_(None)
    check("a broken picture: one sentence, nothing added", d.says() == "That isn't a picture I can open." and len(d.examples()) == 3 and len(d.on_disk()) == 3, d.says())


class Dropped(NSObject):
    def draggingPasteboard(self):
        return self.board


def test_files():
    d = Desk()
    there = Path(tempfile.mkdtemp())
    (there / "a.png").write_bytes(png(page()))
    (there / "b.txt").write_text("no picture")
    d.files = []
    d.panel.chooseFile_(None)
    check("file picker cancelled: nothing", not d.examples() and d.says() == "")
    d.files = [str(there / "a.png"), str(there / "b.txt")]
    d.panel.chooseFile_(None)
    check("the good one is taken, the bad one said", len(d.examples()) == 1 and "isn't a picture" in d.says(), d.says())
    d.files = [str(there / "gone.png")]
    d.panel.chooseFile_(None)
    check("a file that is gone: said", "can't read" in d.says() and len(d.examples()) == 1, d.says())
    info = Dropped.alloc().init()
    info.board = d.board
    d.board.clearContents()
    d.board.writeObjects_([NSURL.fileURLWithPath_(str(there / "a.png"))])
    check("a file is welcome", d.panel.root.draggingEntered_(info) == 1 and d.v.dropping)
    check("... dropped", d.panel.root.performDragOperation_(info) and not d.v.dropping and d.examples()[-1]["from"] == "drop" and len(d.examples()) == 2)
    d.put(png(page()))
    check("picture data dropped", d.panel.root.performDragOperation_(info) and len(d.examples()) == 3)
    d.board.clearContents()
    d.board.setString_forType_("words", "public.utf8-plain-text")
    check("words are not", d.panel.root.draggingEntered_(info) == 0 and not d.v.dropping)
    d.board.clearContents()
    d.board.writeObjects_([NSURL.fileURLWithPath_(str(there / "a.png"))])
    d.board.addTypes_owner_([NSPasteboardTypeTIFF], None)
    d.board.setData_forType_(NSData.dataWithBytes_length_(b"icon", 4), NSPasteboardTypeTIFF)
    check("copied in Finder: the file, not its icon", show_me.pictures_on(d.board) == [str(there / "a.png")], show_me.pictures_on(d.board))
    types_ = [__import__("objc").lookUpClass("UTType").typeWithIdentifier_(t) for t in show_me.FILE_TYPES]
    check("macOS knows every file type the picker offers", all(types_), types_)
    check("your own files stay", (there / "a.png").exists())


# -- selecting ---------------------------------------------------------------------------------------
def test_draw():
    d = Desk()
    d.paste()
    drag(d.v, d.at(500, 280), d.at(600, 300), d.at(700, 360))
    box = d.examples()[0]["box"]
    check("drawn by hand", all(abs(a - b) <= 1 for a, b in zip(box, (500, 280, 200, 80))), box)
    check("... whole pixels, as json", all(type(v) is int for v in box))
    x, y, w, h = box
    drag(d.v, d.at(x + w / 2, y + h / 2), d.at(x + w / 2 + 40, y + h / 2 - 20))
    moved = d.examples()[0]["box"]
    check("moved by its middle", moved[2:] == [w, h] and abs(moved[0] - x - 40) <= 1 and abs(moved[1] - y + 20) <= 1, moved)
    x, y, w, h = moved
    drag(d.v, d.at(x + w, y + h), d.at(x + w + 30, y + h + 10))
    grew = d.examples()[0]["box"]
    check("resized by its corner", grew[:2] == [x, y] and abs(grew[2] - w - 30) <= 1 and abs(grew[3] - h - 10) <= 1, grew)
    drag(d.v, d.at(100, 100), d.at(200, 200))
    check("drawing beside it begins anew", abs(d.examples()[0]["box"][0] - 100) <= 1, d.examples()[0]["box"])
    before = d.examples()[0]["box"]
    drag(d.v, d.at(150, 150))
    check("a click on your own box leaves it", d.examples()[0]["box"] == before)
    d.panel.wholePicture_(None)
    check("back to the whole picture", d.examples()[0]["box"] is None and not d.panel.whole.isEnabled())


def test_keys():
    d = Desk()
    d.paste()
    d.v.keyDown_(key(RIGHT))
    check("arrows without a box do nothing", d.examples()[0]["box"] is None)
    d.v.put((500, 280, 200, 80))
    for code in (RIGHT, RIGHT, DOWN, LEFT):
        d.v.keyDown_(key(code))
    check("arrows: one pixel each", d.examples()[0]["box"] == [501, 281, 200, 80], d.examples()[0]["box"])
    for code in (RIGHT, DOWN, DOWN, UP, LEFT, LEFT):
        d.v.keyDown_(key(code, flags=NSEventModifierFlagShift))
    check("with Shift: the size", d.examples()[0]["box"] == [501, 281, 199, 81], d.examples()[0]["box"])
    check("the magnifier shows the corner that goes along", d.v.lens is not None and d.v.lens[1] == (700, 362), d.v.lens)
    d.v.putLensAway_(None)
    check("... and goes away", d.v.lens is None)
    d.v.keyDown_(key(views.RETURN))
    d.v.keyDown_(key(RIGHT))
    d.v.keyDown_(key(views.ESC))
    check("Esc: back to what Return accepted", d.examples()[0]["box"] == [501, 281, 199, 81] and not d.left, d.examples()[0]["box"])
    d.v.keyDown_(key(views.BACKSPACE))
    check("Backspace takes the box away", d.examples()[0]["box"] is None)
    d.v.keyDown_(key(views.ESC))
    d.v.keyDown_(key(views.ESC))
    check("Esc with nothing to take back closes, saving nothing", d.sent == [{"cancelled": True}] and d.left == 1 and d.on_disk() == [], (d.sent, d.on_disk()))


def test_suggest():
    d = Desk()
    d.paste()
    asked.clear()
    drag(d.v, d.at(530, 310))
    check("a click finds the thing's own box", d.examples()[0]["box"] == [520, 300, 150, 48] and d.v.suggested, (d.examples()[0]["box"], asked))
    check("... asked about the right pixel", abs(asked[0][1] - 530) <= 1 and abs(asked[0][2] - 310) <= 1, asked)
    d.v.keyDown_(key(RIGHT))
    check("... and it can be changed", d.examples()[0]["box"] == [521, 300, 150, 48] and not d.v.suggested)
    drag(d.v, d.at(900, 560))
    check("a click on the last corner is still in the picture", asked[-1][1:3] == (899, 559), asked[-1])
    drag(d.v, d.at(20, 540))
    check("where it can't be told: said, and the box stays", "can't tell" in d.says() and d.examples()[0]["box"] == [521, 300, 150, 48], d.says())


def test_spot():
    d = Desk()
    d.paste()
    d.v.put((500, 280, 200, 80))
    d.panel.markSpot_(None)
    check("asks for the spot", d.v.marking and "spot" in d.says(), d.says())
    drag(d.v, d.at(640, 320))
    p = d.examples()[0]["point"]
    check("marked, the box untouched", abs(p[0] - 640) <= 1 and abs(p[1] - 320) <= 1 and d.examples()[0]["box"] == [500, 280, 200, 80] and not d.v.marking, d.examples())
    drag(d.v, d.at(*p), d.at(560, 300))
    p = d.examples()[0]["point"]
    check("dragged elsewhere", abs(p[0] - 560) <= 1 and abs(p[1] - 300) <= 1, p)
    drag(d.v, d.at(*p), d.at(10, 10))
    check("... but not out of the box", d.examples()[0]["point"] == [500, 280], d.examples()[0]["point"])
    drag(d.v, d.at(505, 285), d.at(560, 300))
    d.panel.markSpot_(None)
    check("the middle again", d.examples()[0]["point"] is None and str(d.panel.spot.title()) == "Mark where to press")
    d.panel.markSpot_(None)
    d.v.keyDown_(key(views.ESC))
    check("Esc stops marking and nothing else", not d.v.marking and not d.left)


def test_zoom():
    d = Desk()
    d.paste(page(3000, 1900, scale=1))
    before = d.v.at()[0]
    d.v.enlarge(4, d.at(520, 300))
    x, y = d.at(520, 300)
    check("zoomed about the pointer", abs(d.v.at()[0] / before - 4) < 1e-6 and 0 <= x <= 388 and 0 <= y <= 212, (x, y))
    drag(d.v, d.at(520, 300), d.at(670, 348))
    box = d.examples()[0]["box"]
    check("... and drawing is that much finer", all(abs(a - b) <= 1 for a, b in zip(box, (520, 300, 150, 48))), box)
    d.v.enlarge(0)
    check("back to all of it", d.v.zoom == 1 and abs(d.v.at()[0] - before) < 1e-9)


# -- the examples ------------------------------------------------------------------------------------
def test_examples():
    d = Desk()
    d.paste()
    d.v.put((520, 300, 150, 48))
    d.paste()
    d.v.put((320, 300, 150, 48))
    d.panel.kinds.setSelectedSegment_(1)
    d.panel.chooseKind_(d.panel.kinds)
    check("one is it, one is not", [e["kind"] for e in d.examples()] == ["is", "not"] and [e["box"][0] for e in d.examples()] == [520, 320])
    strip = list(d.panel.thumbs.subviews())
    check("a strip: the two and a place for more", len(strip) == 3 and str(strip[1].accessibilityLabel()) == "Example 2, ignore this, selected"
          and str(strip[2].accessibilityLabel()) == "Add an example", [str(s.accessibilityLabel()) for s in strip])
    strip[0].performClick_(None)
    check("back to the first, box and all", d.panel.now == 0 and tuple(d.v.box) == (520, 300, 150, 48) and d.panel.kinds.selectedSegment() == 0)
    d.panel.kinds.setSelectedSegment_(1)
    d.panel.chooseKind_(d.panel.kinds)
    check("only things to ignore: nothing to save or test", not d.panel.save_button.isEnabled() and not d.panel.test.isEnabled())
    d.panel.save_(None)
    check("... not from the name field either", not d.sent and not d.left and "at least one" in d.says(), d.says())
    d.panel.replace_(None)
    check("replacing asks for the new one and keeps the old", d.v.image is None and "new picture" in d.says() and len(d.examples()) == 2)
    d.paste(page(at=(600, 400)))
    check("replaced in its place, its kind kept, the old file gone", len(d.examples()) == 2 and d.panel.now == 0 and d.examples()[0]["kind"] == "not"
          and d.examples()[0]["box"] is None and d.on_disk() == ["2.png", "3.png"], (d.examples(), d.on_disk()))
    d.panel.remove_(None)
    check("removed, its file too", len(d.examples()) == 1 and d.on_disk() == ["2.png"])
    d.panel.remove_(None)
    check("none left: room for a new one", d.panel.now is None and d.v.image is None and not d.panel.remove.isEnabled() and d.on_disk() == [])
    for _ in range(9):
        d.paste()
    shown_ = d.panel.strip.documentVisibleRect()
    check("many: the strip moves to the one at hand", shown_.origin.x + shown_.size.width >= 9 * (show_me.THUMB + show_me.GAP) - show_me.GAP and shown_.origin.x > 0, shown_)


# -- the frozen screen -------------------------------------------------------------------------------
def two():
    return [{"frame": (0, 0, 900, 560), "dots": 2.0, "p": page(1800, 1120, scale=2.0)}, {"frame": (900, 40, 800, 500), "dots": 1.0, "p": page(800, 500)}]


def test_freeze():
    d = Desk(two())
    d.panel.handle({"open": "freeze", "name": "golden button"})
    f = d.panel.frozen
    check("one picture, a file for each display", len(d.taken) == 1 and len(d.taken[0]) == 2)
    check("the pictures of whole displays are off the disk before anything is shown", d.on_disk() == [], d.on_disk())
    check("each on its own display, full size", [tuple(v.frame().size) for v in f.views] == [(900, 560), (800, 500)])
    one, other = f.views
    drag(one, (520, 300), (670, 348))
    check("in pixels of a Retina display", one.box == (1040, 600, 300, 96), one.box)
    drag(other, (100, 100), (200, 200))
    check("one selection over all displays", one.box is None and other.box == (100, 100, 100, 100), (one.box, other.box))
    asked.clear()
    drag(one, (560, 310))
    check("a click finds the thing there too", one.box == (1040, 600, 300, 96) and one.suggested and other.box is None and asked[0][3] == 2.0, (one.box, asked))
    one.keyDown_(key(RIGHT))
    one.keyDown_(key(LEFT))
    check("... the hint says how to go on", one.hint == freezing.READY)
    one.keyDown_(key(views.RETURN))
    e = d.examples()[0]
    check("kept with 60 points around it, the box within", e["box"] == [120, 120, 300, 96] and e["dots"] == 2.0 and e["from"] == "freeze" and d.on_disk() == ["1.png"], (e, d.on_disk()))
    kept = cv2.imread(e["file"])
    check("... the same pixels", np.array_equal(kept, page(1800, 1120, scale=2.0)[480:816, 920:1460]), kept.shape)
    check("let go of", d.panel.frozen is None and not f.views and not f.shots and str(d.panel.name.stringValue()) == "golden button")
    d.panel.selectScreen_(None)
    drag(d.panel.frozen.views[1], (520, 300), (670, 348))
    d.panel.frozen.views[0].keyDown_(key(views.RETURN))
    e = d.examples()[1]
    check("the plain display: its own sharpness; Return on either", e["dots"] == 1.0 and e["box"] == [60, 60, 150, 48] and e["from"] == "select", e)


def test_freeze_killed():
    folder = Path(tempfile.mkdtemp())
    code = ("import os, signal, sys, time; from pathlib import Path; from jarvis.ui import show_me_freeze as f\n"
            "def take(paths): [Path(p).write_bytes(b'x') for p in paths]; print(len(os.listdir(sys.argv[1])), flush=True); os.kill(os.getpid(), signal.SIGTERM); time.sleep(5)\n"
            "f.freeze(Path(sys.argv[1]), [{'frame': (0, 0, 9, 9), 'dots': 1.0}] * 2, take)")
    done = subprocess.run([sys.executable, "-c", code, str(folder)], cwd=ROOT, capture_output=True, text=True, timeout=20)
    check("ended while macOS writes the pictures: they are deleted", done.stdout == "2\n" and done.returncode == 143 and not list(folder.iterdir()), (done, list(folder.iterdir())))


def test_freeze_ends():
    d = Desk(two())
    d.panel.handle({"open": "select"})
    d.panel.frozen.views[0].keyDown_(key(views.RETURN))
    check("Return with nothing selected does nothing", d.panel.frozen is not None and not d.sent)
    d.panel.frozen.views[0].keyDown_(key(views.ESC))
    check("Esc on what was opened to select: all closed", d.sent == [{"cancelled": True}] and d.left == 1 and d.on_disk() == [])
    d = Desk(two())
    d.panel.handle({"open": "panel"})
    d.panel.grab("freeze")
    d.panel.frozen.views[0].keyDown_(key(views.ESC))
    check("... from the panel: back to the panel", not d.sent and not d.left and d.panel.frozen is None and d.on_disk() == [])
    d = Desk(two())
    d.panel.handle({"open": "freeze"})
    asked.clear()
    drag(d.panel.frozen.views[0], (5, 500))
    check("a click on nothing: said there", d.panel.frozen.views[0].hint == freezing.NO_EDGES, d.panel.frozen.views[0].hint)
    for name, fails in (("screencapture fails", subprocess.CalledProcessError(1, "screencapture")), ("it hangs", subprocess.TimeoutExpired("screencapture", 20))):
        d = Desk(two(), fails=fails)
        with contextlib.redirect_stderr(io.StringIO()) as log:
            d.panel.handle({"open": "freeze"})
        check(f"{name}: said, logged, nothing left on disk", "couldn't take" in d.says() and d.panel.frozen is None and d.on_disk() == [] and "freezing" in log.getvalue(), d.says())
    d = Desk(two(), may_look=False)
    d.panel.handle({"open": "freeze"})
    check("no permission: nothing taken, and says where", not d.taken and "Screen Recording" in d.says(), d.says())


# -- to and from Jarvis --------------------------------------------------------------------------------
def test_talk():
    d = Desk()
    d.paste()
    d.panel.test_(None)
    check("Test sends the examples and waits", d.sent == [{"test": {"examples": d.examples()}}] and not d.panel.test.isEnabled() and "Looking" in d.says())
    d.panel.handle({"tested": {"sure": 1, "unsure": 0, "text": "Found it once."}})
    check("the answer is shown", d.says() == "Found it once." and d.panel.test.isEnabled())
    d.panel.test_(None)
    d.v.put((10, 10, 50, 50))
    d.panel.handle({"tested": {"sure": 1, "unsure": 0, "text": "Late."}})
    check("an answer about what has changed since is not", d.says() != "Late." and d.panel.test.isEnabled(), d.says())
    d.panel.handle({"note": "That is too small to tell apart."})
    check("a note is shown", d.says() == "That is too small to tell apart.")
    d.panel.name.setStringValue_("  golden button ")
    d.panel.save_(None)
    e = d.sent[-1]["done"]
    check("saved: the name, the examples, the files there", e["name"] == "golden button" and e["examples"] == d.examples() and Path(e["examples"][0]["file"]).exists() and d.left == 1, e)
    d = Desk()
    kept = d.dir.parent / f"{uuid.uuid4()}.png"
    kept.write_bytes(png(page()))
    old = {"file": str(kept), "box": [520, 300, 150, 48], "point": [540, 310], "kind": "is", "dots": 2.0, "from": "file"}
    d.panel.handle({"open": "panel", "name": "golden button", "examples": [old]})
    check("opened with what was saved", d.examples() == [old] and tuple(d.v.box) == (520, 300, 150, 48) and str(d.panel.name.stringValue()) == "golden button")
    d.v.keyDown_(key(RIGHT))
    d.v.keyDown_(key(views.ESC))
    check("Esc takes the change back, the spot too", d.examples() == [old], d.examples())
    d.paste()
    d.panel.handle({"close": True})
    check("closed: files taken in here are gone, the saved one is not", d.left == 1 and kept.exists() and d.on_disk() == [], d.on_disk())
    d = Desk()
    with contextlib.redirect_stderr(io.StringIO()):
        d.panel.handle({"open": "panel", "examples": [{**old, "file": "/nowhere.png"}, old]})
    check("a saved picture that is gone: said, the rest there", len(d.examples()) == 1 and "gone" in d.says(), d.says())
    kept.unlink()


def test_command_keys():
    d = Desk()
    d.put(png(page()))
    p = d.panel.panel
    check("Command + V", p.performKeyEquivalent_(key(9, "v", NSEventModifierFlagCommand)) and len(d.examples()) == 1 and d.examples()[0]["from"] == "paste")
    check("a plain v is nobody's command", not d.panel.command_key(key(9, "v")) and len(d.examples()) == 1)
    d.panel.command_key(key(24, "=", NSEventModifierFlagCommand))
    check("Command + = zooms", d.v.zoom == 1.5)
    d.panel.command_key(key(13, "w", NSEventModifierFlagCommand))
    check("Command + W closes", d.sent == [{"cancelled": True}])


def test_real_refs():
    """With the real jarvis/demo/refs.py: what it opened, written here, must be the same when it opens the file again to learn from it."""
    stand_in = sys.modules.pop("jarvis.demo.refs")
    try:
        from jarvis.demo import refs
        sys.modules["jarvis.demo.refs"] = refs
        d = Desk(two())
        first = refs.open_image(png(page()))
        d.paste()
        again = refs.open_image(d.examples()[0]["file"], d.examples()[0]["dots"])
        check("real refs: the same colours after the round", np.array_equal(first.pixels, again.pixels) and again.alpha is None, np.abs(first.pixels.astype(int) - again.pixels).max())
        soft = np.dstack([page(), np.tile(np.linspace(0, 255, 900).astype(np.uint8), (560, 1))])
        first = refs.open_image(png(soft))
        d.paste(soft)
        again = refs.open_image(d.examples()[1]["file"])
        off = np.abs(first.pixels.astype(int) - again.pixels).max()
        check("... and see-through parts", off <= 1 and np.array_equal(first.alpha, again.alpha), off)
        drag(d.v, d.at(780, 540))
        d.panel.chooseExample_(d.panel.thumbs.subviews()[0])
        drag(d.v, d.at(530, 310))
        box = d.examples()[0]["box"]
        check("... a click finds the button", box and all(abs(a - b) <= 3 for a, b in zip(box, (520, 300, 150, 48))), (box, d.says()))
        d.put(b"\x89PNG broken")
        d.panel.paste_(None)
        check("... its own sentence for a broken picture", "picture" in d.says() and len(d.examples()) == 2, d.says())
        there = Path(tempfile.mkdtemp())
        big = there / "page.png"
        big.write_bytes(png(page()))
        for kind in ("jpeg", "heic", "tiff", "gif"):
            subprocess.run(["sips", "-s", "format", kind, str(big), "--out", str(there / f"a.{kind}")], check=True, capture_output=True)
        (there / "a.webp").write_bytes(cv2.imencode(".webp", page())[1].tobytes())
        d.files = [str(there / f"a.{k}") for k in ("jpeg", "heic", "webp", "tiff", "gif")]
        d.panel.chooseFile_(None)
        check("... JPEG, HEIC, WebP, TIFF and GIF", len(d.examples()) == 7 and d.v.size == (900, 560), (len(d.examples()), d.says()))
        d.panel.grab("freeze")
        one = d.panel.frozen.views[0]
        drag(one, (560, 310))
        check("... a click on the frozen screen", one.box and all(abs(a - b) <= 4 for a, b in zip(one.box, (1040, 600, 300, 96))), (one.box, one.hint))
        one.put((1040, 600, 300, 96))
        one.keyDown_(key(views.RETURN))
        made = refs.make("golden button", [d.examples()[0], d.examples()[-1]])
        check("... and it learns from what the panel hands over", bool(made), made)
    finally:
        sys.modules["jarvis.demo.refs"] = stand_in
        del sys.modules["jarvis.demo"].refs  # or the import would find the real one there first


def every(view):
    yield view
    for v in view.subviews():
        yield from every(v)


def test_access():
    d = Desk()
    d.paste()
    unnamed = [v for v in every(d.panel.root) if isinstance(v, (views.NSButton, views.PictureView, views.TargetView, show_me.Kinds)) and not v.accessibilityLabel()]
    check("every control has a name for VoiceOver", not unnamed and d.panel.name.accessibilityLabel() == "Name", unnamed)
    check("the picture says what is selected", d.v.accessibilityValue() == "The whole picture")
    d.v.put((10, 20, 30, 40))
    check("... and the box", d.v.accessibilityValue() == "Box 30 by 40 pixels, 10 from the left, 20 from the top", d.v.accessibilityValue())
    d.panel.panel.recalculateKeyViewLoop()
    seen, at = [], d.v
    for _ in range(40):
        at = at.nextValidKeyView()
        if at is None or at in seen:
            break
        seen.append(at)
    missing = [str(b.title()) for b in (*d.panel.sources, d.panel.save_button, d.panel.test, d.panel.cancel_button, d.panel.spot, d.panel.whole, d.panel.remove) if b not in seen]
    check("Tab reaches every control", not missing and d.panel.name in seen and d.panel.kinds in seen and d.v in seen, missing)
    check("a drag on the picture doesn't move the panel", not d.v.mouseDownCanMoveWindow())


def test_layout():
    d = Desk()
    d.paste()
    parts = [v for v in d.panel.root.subviews()]
    frames = [(v, *v.frame().origin, *v.frame().size) for v in parts]
    out = [f for f in frames if f[1] < 8 or f[2] < 8 or f[1] + f[3] > show_me.WIDTH - 8 or f[2] + f[4] > show_me.HEIGHT - 8]
    over = [(a, b) for i, a in enumerate(frames) for b in frames[i + 1:]
            if a[1] < b[1] + b[3] and b[1] < a[1] + a[3] and a[2] < b[2] + b[4] and b[2] < a[2] + a[4]]
    check("nothing outside the panel, nothing on top of something else", not out and not over, (out, over))
    d.panel.markSpot_(None)
    titles = [d.panel.spot, d.panel.whole, d.panel.replace, d.panel.remove, *d.panel.sources, d.panel.test, d.panel.save_button, d.panel.cancel_button]
    tight = [(str(b.title()), b.fittingSize().width, b.frame().size.width) for b in titles if b.fittingSize().width > b.frame().size.width]
    check("every title fits its button", not tight, tight)


def test_process():
    """The real thing as Jarvis starts it, but closed before the first message that would show a window."""
    folder = tempfile.mkdtemp()
    t0 = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "jarvis.ui.show_me", folder], cwd=ROOT, input="not json\n", capture_output=True, text=True, timeout=30)
    check("the end of stdin ends it, without a word", done.returncode == 0 and done.stdout == "" and "unreadable" in done.stderr, (done.returncode, done.stdout, done.stderr[-400:]))
    print(f"  started and ended in {time.monotonic() - t0:.2f} s")
    done = subprocess.run([sys.executable, "-m", "jarvis.ui.show_me"], cwd=ROOT, capture_output=True, text=True, timeout=30)
    check("without a folder it says how", done.returncode != 0 and "usage" in done.stderr)


# -- pictures of it, to judge by eye ---------------------------------------------------------------
def shoot(view, name, backdrop=None):
    """Drawn at two dots to a point, over something light, as on a real screen."""
    b = view.bounds().size
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, int(b.width * 2), int(b.height * 2), 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0)
    rep.setSize_(b)
    if backdrop:
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
        NSColor.colorWithCalibratedRed_green_blue_alpha_(0.75, 0.80, 0.86, 1).set()
        NSBezierPath.fillRect_(view.bounds())
        NSColor.colorWithWhite_alpha_(0.08, 0.92).set()
        views.rounded((0, 0, b.width, b.height), 12).fill()
        NSGraphicsContext.restoreGraphicsState()
    view.cacheDisplayInRect_toBitmapImageRep_(view.bounds(), rep)
    rep.representationUsingType_properties_(NSBitmapImageFileTypePNG, {}).writeToFile_atomically_(str(SHOTS / name), True)


def shots():
    SHOTS.mkdir(exist_ok=True)
    d = Desk()
    d.panel.guide()
    shoot(d.panel.root, "1_empty.png", True)
    d.paste(page(1470, 956, at=(700, 420)))
    shoot(d.panel.root, "2_picture.png", True)
    drag(d.v, d.at(740, 440))
    shoot(d.panel.root, "3_suggested.png", True)
    d.v.enlarge(3)
    d.v.put((700, 420, 150, 48))
    d.v.mark((810, 450))
    d.paste()
    d.v.put((320, 300, 150, 48))
    d.panel.kinds.setSelectedSegment_(1)
    d.panel.chooseKind_(d.panel.kinds)
    shoot(d.panel.root, "4_ignore.png", True)
    d.paste(page(200, 100, at=(25, 26)))
    d.panel.thumbs.subviews()[0].performClick_(None)
    d.panel.name.setStringValue_("golden button")
    d.panel.test_(None)
    d.panel.handle({"tested": {"sure": 1, "unsure": 0, "text": "Found it once, and I'm sure of it. I ignored one thing that looks like it."}})
    shoot(d.panel.root, "5_tested.png", True)
    d.panel.wholePicture_(None)
    drag(d.v, d.at(690, 410), d.at(860, 480), up=False)
    shoot(d.panel.root, "6_drawing.png", True)
    d.v.mouseUp_(mouse(d.v, NSEventTypeLeftMouseUp, *d.at(860, 480)))
    d.put(b"broken")
    d.panel.paste_(None)
    shoot(d.panel.root, "7_bad_picture.png", True)
    for _ in range(6):
        d.paste()
    d.panel.markSpot_(None)
    shoot(d.panel.root, "8_many_marking.png", True)
    d.panel.replace_(None)
    d.panel.dropping(True)
    shoot(d.panel.root, "9_replacing_drop.png", True)
    d = Desk(two())
    d.panel.handle({"open": "freeze"})
    one, other = d.panel.frozen.views
    one.mouseMoved_(mouse(one, NSEventTypeMouseMoved, 300, 400))
    shoot(one, "10_frozen_start.png")
    drag(one, (515, 295), (672, 352))
    shoot(one, "11_frozen_selected.png")
    other.mouseMoved_(mouse(other, NSEventTypeMouseMoved, 780, 480))
    shoot(other, "12_frozen_other_display.png")
    print(f"drawn into {SHOTS}")


if __name__ == "__main__":
    NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyProhibited)
    parts = {k[5:]: v for k, v in list(globals().items()) if k.startswith("test_")}
    names = [a for a in sys.argv[1:] if a != "shots"]
    began = time.monotonic()
    everything = tempfile.TemporaryDirectory(prefix="show-me-test-")
    tempfile.tempdir = everything.name
    for f in [parts[n] for n in names] or parts.values():
        try:
            f()
        except Exception:
            import traceback
            check(f.__name__, False, traceback.format_exc()[-1200:])
    if "shots" in sys.argv:
        shots()
    for board in boards:
        board.releaseGlobally()
    everything.cleanup()
    print(f"show_me: {good} passed, {bad} failed, {time.monotonic() - began:.1f} s")
    sys.exit(bool(bad))
