"""Pictures the user gives of a thing, instead of a click on it: what comes out is the same description sight.cut() makes of a clicked one, so
everything that finds, judges and presses stays as it is (sight.py, lookout.py).

open_image()  any picture, checked before it is decoded, in the colours of this Mac's screen
look()        the thing in the marked part of it, apart from what lies around
make()        one or more examples, and things that are not it, as one reference (kept by library.py)
demo()        a reference as a showing with one click, which is what the watcher works from

Run as `python -m jarvis.demo.refs` it does one job from stdin and ends: pictures from anywhere are decoded there, not in Jarvis, and what that takes of
memory is gone with it.   {"make": {...}} or {"build": reference} {"keep": [...]}, {"write": [...], "folder": "..."} or {"try": reference, "window": {...}}  ->  {"reference": ...}, {"kept": [...]}, {}, {"seen": [...]} or {"bad": "..."}
"""

import base64
import uuid
from dataclasses import dataclass

import cv2
import numpy as np

from jarvis.demo import sight
from jarvis.demo.frames import SHARP, halved

BYTES_MOST = 60_000_000
SIDE_MOST = 16_000         # dots; and no more than DOTS_MOST in all: a small file can claim to be enormous
DOTS_MOST = 60_000_000
KINDS = {"public.png", "public.jpeg", "public.heic", "public.heif", "org.webmproject.webp", "public.webp", "public.tiff", "com.compuserve.gif"}
LEAST, MOST = 8, 700       # points: the thing's shorter and longer side
AROUND = 24                # points kept around the marked part: what lies there tells where the thing ends
PLAIN = 12                 # colours that differ by less are one colour
BUSY = 0.03                # so much of what surrounds the box has edges of its own: no plain ground
HOLE = 9                   # what differs by less from what lies behind it is what lies behind it
GREY = 128


class BadImage(ValueError):
    """str() is what to tell the user."""


@dataclass
class Picture:
    pixels: np.ndarray             # rows of blue, green, red
    alpha: np.ndarray | None = None   # 0 clear to 255 solid; None: all solid
    dots: float | None = None      # to a point; None: the file doesn't say


# ---- taking a picture in ------------------------------------------------------------------------------------------------
def open_image(source, dots=None) -> Picture:
    """By the system's own reader. Kind, size and wholeness are looked at before anything is decoded."""
    import objc
    import Quartz as Q
    from Foundation import NSData
    data = source if isinstance(source, (bytes, bytearray, memoryview)) else _read(source)
    if not len(data):
        raise BadImage("That file is empty.")
    if len(data) > BYTES_MOST:
        raise BadImage("That picture is too large for me. Crop it to the part that matters.")
    with objc.autorelease_pool():
        file = Q.CGImageSourceCreateWithData(NSData.dataWithBytes_length_(bytes(data), len(data)), None)
        if file is None or Q.CGImageSourceGetType(file) not in KINDS or not Q.CGImageSourceGetCount(file):
            raise BadImage("I can't read that as a picture. PNG, JPEG, HEIC and WebP work.")
        about = Q.CGImageSourceCopyPropertiesAtIndex(file, 0, None) or {}
        w, h = int(about.get(Q.kCGImagePropertyPixelWidth) or 0), int(about.get(Q.kCGImagePropertyPixelHeight) or 0)
        if not w or not h:
            raise BadImage("That picture is damaged.")
        if max(w, h) > SIDE_MOST or w * h > DOTS_MOST:
            raise BadImage("That picture is too large for me. Crop it to the part that matters.")
        if min(w, h) < LEAST:
            raise BadImage("That picture is too small to tell anything by.")
        image = Q.CGImageSourceCreateImageAtIndex(file, 0, {Q.kCGImageSourceShouldCache: False})
        if image is None or Q.CGImageSourceGetStatusAtIndex(file, 0) != Q.kCGImageStatusComplete or _cut_off(bytes(data)):
            raise BadImage("That picture is damaged.")
        pixels, alpha = _drawn(Q, image, w, h)
        if alpha is not None and not alpha.any():
            raise BadImage("There's nothing in that picture: all of it is clear.")
        pixels, alpha = _upright(pixels, alpha, int(about.get(Q.kCGImagePropertyOrientation) or 1))
        dpi = float(about.get(Q.kCGImagePropertyDPIWidth) or 0)
    # 72 is what programs write that don't know: only a screenshot's 144 (or a phone's 216) says something.
    return Picture(pixels, alpha, float(dots) if dots else round(dpi / 72, 2) if dpi > 100 and abs(dpi / 72 - round(dpi / 72)) < 0.02 and dpi / 72 <= 3 else None)


def _cut_off(data: bytes) -> bool:
    """A download that broke off: the system draws what there is of it and says it is whole."""
    if data.startswith(b"\x89PNG"):
        return b"IEND\xaeB\x60\x82" not in data
    return data.startswith(b"\xff\xd8") and data.rfind(b"\xff\xd9") < data.rfind(b"\xff\xda")


def _read(path) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(BYTES_MOST + 1)
    except OSError as e:
        raise BadImage(f"I can't open that file: {e.strerror}.") from e


def _drawn(Q, image, w, h):
    """Its dots in the colours of the main display, as the window pictures have them."""
    space = Q.CGDisplayCopyColorSpace(Q.CGMainDisplayID()) or Q.CGColorSpaceCreateDeviceRGB()
    room = np.zeros((h, w, 4), np.uint8)
    paper = Q.CGBitmapContextCreate(room, w, h, 8, w * 4, space, Q.kCGImageAlphaPremultipliedFirst | Q.kCGBitmapByteOrder32Little)
    if paper is None:
        raise BadImage("That picture is damaged.")
    Q.CGContextDrawImage(paper, Q.CGRectMake(0, 0, w, h), image)
    del paper
    alpha = room[:, :, 3].copy()
    if alpha.min() == 255:
        return room[:, :, :3].copy(), None
    clear = 255 - alpha[:, :, None].astype(np.uint16)
    return np.clip(room[:, :, :3] + (clear * GREY + 127) // 255, 0, 255).astype(np.uint8), alpha


def _upright(pixels, alpha, turned):
    """A camera notes how it was held instead of turning the picture."""
    def turn(a):
        if turned in (5, 6, 7, 8):
            a = np.swapaxes(a, 0, 1)
        flip_x, flip_y = {2: (1, 0), 3: (1, 1), 4: (0, 1), 6: (1, 0), 7: (1, 1), 8: (0, 1)}.get(turned, (0, 0))
        return np.ascontiguousarray(a[::-1 if flip_y else 1, ::-1 if flip_x else 1])
    return turn(pixels), None if alpha is None else turn(alpha)


# ---- the thing in it ----------------------------------------------------------------------------------------------------
def suggest(picture: Picture, x: float, y: float):
    """The box of what was clicked, when it stands out from its surroundings."""
    dots = picture.dots or SHARP
    if picture.alpha is not None and picture.alpha[int(y), int(x)] > 127 and picture.alpha.min() < 128:
        _, parts, stats, _ = cv2.connectedComponentsWithStats((picture.alpha > 127).astype(np.uint8), connectivity=8)
        return tuple(int(v) for v in stats[parts[int(y), int(x)]][:4])
    for wide in (60, 120, 240):
        mask = sight._outlined(picture.pixels, x, y, int(wide * dots), max(1, round(dots)))
        if mask is not None:
            return tuple(int(v) for v in cv2.boundingRect(mask))
    return None


def look(picture: Picture, box=None, point=None) -> dict:
    """What a click on it would have given. "how": "clear" (it was cut out already), "outline", "colours" (told from a busy ground by its colours) or
    "box" (nothing says where it ends, so all of the box counts)."""
    return looks(picture, box, point)[0]


def looks(picture: Picture, box=None, point=None) -> list[dict]:
    """Two when a tight crop can be read in two ways: a sign on some ground, or a button with that sign on it."""
    dots = picture.dots or SHARP      # a picture that doesn't say most likely comes from this screen; the search allows for half and twice as large
    H, W = picture.pixels.shape[:2]
    x, y, w, h = (int(round(v)) for v in box or (0, 0, W, H))
    x, y, w, h = max(0, x), max(0, y), min(w + min(0, x), W - max(0, x)), min(h + min(0, y), H - max(0, y))
    if min(w, h) < LEAST * dots:
        raise BadImage("That's too small to tell anything by. Mark all of it, or take a sharper picture.")
    if max(w, h) > MOST * dots:
        raise BadImage("That's too large for one thing. Mark only what I should look for.")
    out = int(AROUND * dots)
    x0, y0, x1, y1 = max(0, x - out), max(0, y - out), min(W, x + w + out), min(H, y + h + out)
    sharp = dots >= SHARP             # what is less than sharp isn't made up: then there is only the usual picture
    k = (SHARP if sharp else 1) / dots
    scale = lambda a: a if k == 1 else cv2.resize(a, (max(1, round(a.shape[1] * k)), max(1, round(a.shape[0] * k))), interpolation=cv2.INTER_AREA)
    part, alpha = scale(picture.pixels[y0:y1, x0:x1]), None if picture.alpha is None else scale(picture.alpha[y0:y1, x0:x1])
    if sharp:   # an even number of dots, so that the usual picture is exactly half
        even = part.shape[0] // 2 * 2, part.shape[1] // 2 * 2
        part, alpha = part[:even[0], :even[1]], None if alpha is None else alpha[:even[0], :even[1]]
    inside = [int(round(v * k)) for v in (x - x0, y - y0, w, h)]
    inside[2], inside[3] = min(inside[2], part.shape[1] - inside[0]), min(inside[3], part.shape[0] - inside[1])
    marked = part[inside[1]:inside[1] + inside[3], inside[0]:inside[0] + inside[2]].astype(np.int16)
    if np.abs(marked - np.median(marked, axis=(0, 1))).max(axis=2).max() < PLAIN and (alpha is None or alpha.min() > 200):
        raise BadImage("There's nothing in that part to know it by: it's one plain colour.")
    found = []
    for mask, how, behind in _masks(part, alpha, inside, SHARP if sharp else 1):
        mx, my, mw, mh = cv2.boundingRect(mask)
        px, py = ((point[0] - x0) * k, (point[1] - y0) * k) if point else (mx + mw / 2, my + mh / 2)
        # A crop may end where the thing does, but its edge is told by what lies around it: every picture goes on a little as it ends.
        rim = [2 * sight.PAD * (SHARP if sharp else 1)] * 4
        clear = behind if behind is not None else part
        clear, solid = cv2.copyMakeBorder(clear, *rim, cv2.BORDER_REPLICATE), cv2.copyMakeBorder(mask, *rim, cv2.BORDER_CONSTANT, value=0)
        full = clear.copy()
        full[rim[0]:-rim[0], rim[0]:-rim[0]] = part
        px, py, others = px + rim[0], py + rim[0], [clear] if behind is not None else []
        one = sight.taken(full, solid, px, py, others, how)
        if sharp:
            small = cv2.resize(solid * 255, (solid.shape[1] // 2, solid.shape[0] // 2), interpolation=cv2.INTER_AREA)
            one = {**sight.taken(halved(full), (small > 127).astype(np.uint8), px / 2, py / 2, [halved(o) for o in others], how), "fine": one}
        found.append(one)
    return found


def _masks(part, alpha, box, dots) -> list[tuple]:
    """(which points are it, how that is known, the picture without it), the likeliest first."""
    x, y, w, h = box
    all_of = np.zeros(part.shape[:2], np.uint8)
    all_of[y:y + h, x:x + w] = 1
    whole = [(all_of, "box", None)]
    if alpha is not None:
        solid = (alpha > 0.8 * alpha[y:y + h, x:x + w].max()).astype(np.uint8) & all_of
        if solid.sum() >= 40 and (solid.sum() < 0.98 * all_of.sum() or all_of.all()):     # solid all over: a square one, or a button marked in a larger picture
            return [(solid, "clear", np.full_like(part, GREY))]
    outside = all_of.size - all_of.sum() > 0.15 * all_of.sum()     # is there anything to see outside the box?
    reached = _ground(part, all_of if outside else None, dots)
    busy = outside and (reached == 0)[all_of == 0].mean() > BUSY
    if reached.sum() < 0.05 * reached.size:   # all of the crop is it, but for the corners where the ground looks in
        return [(all_of & (reached == 0), "box", None)] if not outside else whole
    rest = ((reached == 0) & (all_of > 0)).astype(np.uint8)
    if busy:
        rest = _by_colours(part, all_of, rest)
    behind = cv2.inpaint(part, cv2.dilate(rest, np.ones((3, 3), np.uint8)) | (reached == 0).astype(np.uint8) & all_of, 3 * dots, cv2.INPAINT_TELEA)
    apart = cv2.absdiff(part, behind).max(axis=2)
    if not rest.any():
        return whole
    clear = min(float(sight.APART), 0.5 * float(np.percentile(apart[rest > 0], 90)))     # a faint sign differs by less from what it is on
    # A hole that shows the ground is no part of it, and neither is the rim that is mixed with it.
    hole = cv2.morphologyEx(rest & (apart < min(HOLE, clear / 2)).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    rest &= (cv2.dilate(hole, np.ones((3, 3), np.uint8)) == 0) | (apart > clear)
    core = cv2.erode(rest, np.ones((3, 3), np.uint8))
    mask = _parts(rest & ((apart > clear) | (core > 0)).astype(np.uint8), box, dots, outside, busy)
    if mask is None:
        return whole
    if outside:
        return [(mask, "colours" if busy else "outline", behind)]
    _, _, mw, mh = cv2.boundingRect(mask)
    if max(mw / w, mh / h) > 0.93 and min(mw / w, mh / h) > 0.8:
        return [(mask, "outline", behind)]
    return [(mask, "outline", behind), *whole]


def _ground(part, inside, dots):
    """What is reached from outside the box without crossing an edge. Without an outside: from the corners, those of them that look alike when most do,
    and from what looks like them along the rim."""
    soft = cv2.GaussianBlur(part, (3, 3), 0)
    h, w = part.shape[:2]
    filled = np.zeros((h + 2, w + 2), np.uint8)
    if inside is None:
        corners = [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]      # a tight crop has only a point or two of ground around it
        near = lambda a, b: np.abs(part[a[1], a[0]].astype(int) - part[b[1], b[0]]).max() < 24
        rim = [(i, j) for i in range(0, w, 2) for j in (0, h - 1)] + [(i, j) for j in range(0, h, 2) for i in (0, w - 1)]
        alike = max(([b for b in corners if near(a, b)] for a in corners), key=lambda c: (len(c), sum(near(p, c[0]) for p in rim)))
        seeds = alike if len(alike) >= 2 else corners   # the thing itself may fill a corner or two
        seeds = [*seeds, *(p for p in rim if any(near(p, s) for s in seeds))]
    else:
        ring = cv2.dilate(inside, np.ones((4 * dots + 1,) * 2, np.uint8)) - cv2.dilate(inside, np.ones((2 * dots + 1,) * 2, np.uint8))
        ys, xs = np.nonzero(ring)
        seeds = list(zip(xs[::3 * dots], ys[::3 * dots])) + [(i, j) for i in range(1, w - 1, 8 * dots) for j in range(1, h - 1, 8 * dots) if not inside[j, i]]
    for i, j in seeds:
        if not filled[j + 1, i + 1]:
            cv2.floodFill(soft, filled, (int(i), int(j)), 0, (5, 5, 5), (5, 5, 5), 4 | cv2.FLOODFILL_MASK_ONLY | (1 << 8))
    return filled[1:-1, 1:-1]


def _by_colours(part, all_of, rest):
    """On a busy ground: of what is left in the box, what has other colours than what surrounds it."""
    marks = np.where(rest > 0, cv2.GC_PR_FGD, cv2.GC_BGD).astype(np.uint8)
    marks[(all_of > 0) & (rest == 0)] = cv2.GC_PR_BGD
    shrink = min(1.0, 260 / max(part.shape[:2]))
    small = cv2.resize(part, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA) if shrink < 1 else part
    marks = cv2.resize(marks, (small.shape[1], small.shape[0]), interpolation=cv2.INTER_NEAREST)
    cv2.setRNGSeed(1)
    try:
        cv2.grabCut(small, marks, None, np.zeros((1, 65)), np.zeros((1, 65)), 5, cv2.GC_INIT_WITH_MASK)
    except cv2.error:   # too few colours to tell apart
        return rest
    one = cv2.resize(((marks == cv2.GC_FGD) | (marks == cv2.GC_PR_FGD)).astype(np.uint8) * 255, (part.shape[1], part.shape[0]), interpolation=cv2.INTER_LINEAR) > 127
    return rest & one.astype(np.uint8) if one.any() else rest


def _parts(rest, box, dots, loose, busy):
    """The main part and what belongs to it, without the crumbs that a busy ground leaves. loose: what runs into the rim of the box goes on outside it, so it is ground."""
    x, y, w, h = box
    n, parts, stats, _ = cv2.connectedComponentsWithStats(cv2.morphologyEx(rest, cv2.MORPH_CLOSE, np.ones((dots + 1,) * 2, np.uint8)), connectivity=8)
    if n < 2:
        return None
    rim = lambda s: s[0] <= x or s[1] <= y or s[0] + s[2] >= x + w or s[1] + s[3] >= y + h
    main = 1 + int(np.argmax([s[4] * (0.5 if loose and rim(s) else 1) for s in stats[1:]]))
    keep = [i for i in range(1, n) if i == main or stats[i][4] >= max(6 * dots, (0.03 if busy else 0.002) * stats[main][4]) and not (loose and rim(stats[i]))]
    mask = np.isin(parts, keep).astype(np.uint8) & rest
    return mask if mask.sum() >= 40 and min(cv2.boundingRect(mask)[2:]) >= 6 else None


# ---- several examples ---------------------------------------------------------------------------------------------------
UNSURE = ("colours", "box")     # nothing said for certain where it ends
PART = 0.7                      # of the mark, on one side: what is cut out smaller may be only a part of what was meant
MEANT = 0.75                    # ...and something this large is all of it: people mark a little too much


def _agreed(one: dict, others: list[dict]) -> dict:
    """The outline of one that was cut out by guess, held against the other examples: what differs in most of them was the ground behind it."""
    layers = []
    for level in ("fine", None):
        a = one.get("fine") if level else one
        if a is None or level and any("fine" not in o for o in others):
            continue
        votes, count = np.zeros(a["mask"].shape, np.int32), 0
        for o in others:
            if (part := _laid(a, o.get("fine") if level else o)) is not None:
                votes += cv2.morphologyEx((cv2.absdiff(cv2.GaussianBlur(a["image"], (3, 3), 0), cv2.GaussianBlur(part, (3, 3), 0)).max(axis=2) > sight.APART).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
                count += 1
        if not count:
            return one
        kept = cv2.morphologyEx(a["mask"] & (votes * 2 <= count - 1 if count > 1 else votes == 0).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        n, parts, stats, _ = cv2.connectedComponentsWithStats(kept, connectivity=8)
        if n < 2:
            return one
        largest = stats[1:, 4].max()
        kept = np.isin(parts, [i for i in range(1, n) if stats[i][4] >= 0.1 * largest]).astype(np.uint8)
        if kept.sum() < 0.3 * a["mask"].sum() or kept.sum() < 40:
            return one     # they have too little in common: not the same thing, or it can't be told
        layers.append((level, {**a, "mask": kept, "how": "agreed"}))
    out = dict(layers[-1][1])
    if layers[0][0]:
        out["fine"] = layers[0][1]
    else:
        out.pop("fine", None)
    return out


def _whole(yes: list[dict], marked: list) -> list[dict]:
    """Without those of which only a part was cut out, a red knob of a dark switch on a dark page: far less than was marked, and another example
    shows it within something as large as that mark. marked: the size of each mark in points, None where the whole picture was given."""
    size = [cv2.boundingRect(one["mask"])[2:] for one in yes]
    def part_of(i, j):
        if j == i or marked[i] is None or min(s / m for s, m in zip(size[i], marked[i])) > PART or min(s / m for s, m in zip(size[j], marked[i])) < MEANT:
            return False
        laid = _laid(yes[i], yes[j])
        inner = cv2.erode(yes[i]["mask"], np.ones((3, 3), np.uint8)) > 0
        inner = inner if inner.sum() > 40 else yes[i]["mask"] > 0
        return laid is not None and float(cv2.absdiff(yes[i]["image"], laid).max(axis=2)[inner].mean()) < sight.SURE["off"]
    return [one for i, one in enumerate(yes) if not any(part_of(i, j) for j in range(len(yes)))] or yes


def _laid(a, b):
    """The part of example b that shows what a shows, in a's size and place."""
    h, w = a["image"].shape[:2]
    room = cv2.copyMakeBorder(b["image"], h // 3, h // 3, w // 3, w // 3, cv2.BORDER_REPLICATE)
    if room.shape[0] < h or room.shape[1] < w:
        return None
    inner = cv2.erode(a["mask"], np.ones((3, 3), np.uint8))
    low, _, (x, y), _ = cv2.minMaxLoc(cv2.matchTemplate(room, a["image"], cv2.TM_SQDIFF, mask=inner if inner.sum() > 40 else a["mask"]))
    return room[y:y + h, x:x + w]


def make(name: str, examples: list[dict], app=None) -> dict:
    """examples: {"file" or "data", "box", "point", "kind": "is" or "not", "dots"}. Only the marked part of each picture is kept, with a little around it."""
    return build({"id": uuid.uuid4().hex[:12], "name": name, "also": [], "app": app, "exact": False, "examples": [keep(e) for e in examples]})


def keep(e: dict) -> dict:
    """An example cropped to what matters, as it is stored."""
    return cropped(open_image(e["file"], e.get("dots")), e.get("box"), e.get("point"), e.get("kind") or "is", e.get("from") or "")


def cropped(picture: Picture, box, point, kind: str, came: str) -> dict:
    dots, (H, W) = picture.dots or SHARP, picture.pixels.shape[:2]
    x, y, w, h = (int(round(v)) for v in box or (0, 0, W, H))
    out = int(AROUND * dots)
    x0, y0 = max(0, x - out), max(0, y - out)
    cut = lambda a: a[y0:min(H, y + h + out), x0:min(W, x + w + out)]
    whole = cut(picture.pixels) if picture.alpha is None else np.dstack([cut(picture.pixels), cut(picture.alpha)])
    return {"id": uuid.uuid4().hex[:8], "kind": kind, "from": came, "dots": picture.dots, "picture": base64.b64encode(cv2.imencode(".png", whole)[1].tobytes()).decode(),
            "box": [x - x0, y - y0, w, h] if box else None, "point": [point[0] - x0, point[1] - y0] if point else None}


def shown(e: dict) -> Picture:
    """A kept example as a picture again."""
    a = cv2.imdecode(np.frombuffer(base64.b64decode(e["picture"]), np.uint8), cv2.IMREAD_UNCHANGED)
    return Picture(a[:, :, :3].copy(), a[:, :, 3].copy() if a.shape[2] == 4 else None, e["dots"])


def _marked(e: dict):
    """How large the mark is, in points."""
    return e["box"] and [v / (e.get("dots") or SHARP) for v in e["box"][2:]]


def build(reference: dict) -> dict:
    """What it is known by, from its examples; done anew whenever one comes or goes. "notes" is what the user should know about it."""
    of = lambda kind: [looks(shown(e), e["box"], e["point"]) for e in reference["examples"] if e["kind"] == kind]
    yes, no = of("is"), [ways[0] for ways in of("not")]
    if not yes:
        raise BadImage("I need at least one picture of the thing itself.")
    second = [way for ways in yes for way in ways[1:]] if len(yes) == 1 else []    # with several examples the others say which reading it is
    yes = [ways[0] for ways in yes]
    if len(yes) > 1:
        yes = _whole(yes, [_marked(e) for e in reference["examples"] if e["kind"] == "is"])
        yes = [_agreed(one, yes[:i] + yes[i + 1:]) if one["how"] in UNSURE else one for i, one in enumerate(yes)]
    yes.sort(key=lambda one: one["how"] in UNSURE)
    kept, one = sight.learn(yes)
    kept += second
    notes = []
    if kept[0]["how"] in UNSURE:
        notes.append("I can't tell for sure where it ends. An example on another background would settle that.")
    if not one:
        notes.append("These don't look like the same thing, so I'll take any of them.")
    if any("fine" not in k for k in kept):
        notes.append("That picture isn't very sharp, so I may leave some that I'm not sure of.")
    if no and any(sight.same(n, k) for n in no for k in kept):
        notes.append("One to ignore looks just like the thing itself.")
    return {**reference, "looks": [sight.pack(k) for k in kept], "not": [sight.pack(n) for n in no], "says": " ".join(filter(None, map(sight.words, kept))), "notes": notes}


def demo(reference: dict, window: dict) -> dict:
    """As if it had been clicked in that window (record.py's form of it)."""
    click = {"k": "down", "b": 0, "n": 1, "t": 0.0, "w": 0, "x": window["w"] / 2, "y": window["h"] / 2, "cx": 0, "cy": 0, "see": reference["looks"], "says": reference["says"], "of": reference["id"]}
    if reference.get("not"):
        click["not"] = reference["not"]
    if reference.get("exact"):
        click["exact"] = True
    from jarvis.demo import steps
    return {"version": steps.VERSION, "app": {"name": window["app"], "bundle": window["bundle"]}, "windows": [window], "events": [click, {k: v for k, v in click.items() if k in ("b", "n", "x", "y", "w")} | {"k": "up", "t": 0.05}],
            "pictures": [], "seconds": 0.05, "several": False}


def glance(reference: dict, window: dict) -> list[dict]:
    """What of it can be seen in that window right now, in one picture."""
    import threading
    import time
    from jarvis.demo import frames
    from jarvis.demo.place import Mac
    came = threading.Event()
    slot = frames.of(Mac(), window, came.set)
    try:
        end = time.monotonic() + 4
        while (frame := slot.newest()) is None and time.monotonic() < end:
            came.wait(0.2)
            came.clear()
        if frame is None:
            raise frames.Unseen("no picture came")
        eyes = sight.Sight([sight.unpack(s) for s in reference["looks"]], [sight.unpack(s) for s in reference["not"]], reference["exact"])
        return [{"box": [round(v, 1) for v in (s.x, s.y, s.w, s.h)], "sure": bool(s.sure)} for s in eyes.look(frame.pixels, frame.sharp)]
    finally:
        slot.close()


def main():
    import json
    import sys

    from jarvis.demo.frames import Unseen
    job = json.loads(sys.stdin.readline())
    try:
        if "make" in job:
            out = {"reference": make(**job["make"])}
        elif "build" in job:
            out = {"reference": build(job["build"])}
        elif "keep" in job:
            out = {"kept": [keep(e) for e in job["keep"]]}
        elif "write" in job:
            from jarvis.ui.show_me_freeze import save_picture
            for i, e in enumerate(job["write"]):
                save_picture(shown(e), f"{job['folder']}/{i}.png")
            out = {}
        else:
            out = {"seen": glance(job["try"], job["window"])}
    except BadImage as e:
        out = {"bad": str(e)}
    except Unseen as e:
        out = {"bad": f"I can't see that window: {e}"}
    print(json.dumps(out), flush=True)


if __name__ == "__main__":
    main()
