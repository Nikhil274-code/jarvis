"""One thing, known by its looks wherever it turns up: cut out of its background when it is shown, found again without any model.

cut()      the thing under a click, apart from what lies behind it: by what changed when it came or went, else by its outline
Sight      looks for it in one picture after another; only what changed since the last one is searched
A place is first found roughly (small pictures, many sizes) and then held against the thing at full size: every part of it must fit, inside and
at its edge. What fits only partly is a doubt, which is counted and never pressed. The limits come from tmp/sight/calibrate.py (docs/WATCH.md).
"""

import base64
import time
from dataclasses import dataclass

import cv2
import numpy as np

from jarvis.demo.frames import SHARP

cv2.setNumThreads(2)

SMALL = 13              # the thing's shorter side, in points of the small picture it is first looked for in
SMALL_LINES = 16        # ...one drawn in lines, which vanish when they are made too small
KNOWN = (0.0, 0.02)     # how much larger and smaller it is tried where the size is known but for a little
ROUGH = 46              # how far off (0..255) a rough place may be to be looked at closely
OTHERS_TIME = 0.15      # seconds for the sizes it hasn't had so far, in one search of a window that never rests
CLOSE_MOST = 14         # rough places looked at closely in one go
AT_LEAST = 3            # ...of which so many of the best are, however rough: thin lines between two points of the small picture fit it badly
SHARPLY = 4             # places that don't fit the usual picture and are held against the sharp one in one go
SIZES = [round(1.11 ** k, 3) for k in range(-5, 8)]   # 0.59 to 2.08 of the size shown
PAD = 4                 # points kept around it
CROSS = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
MOVED = 10              # a point has changed when it is this much lighter, darker or of another colour
APART = 26              # ...and belongs to the thing that came when it differs by this much from what was there before
FAINT = 8               # ...or by this much, when nothing else in the window moved
LINE = 5                # points: what is nowhere wider is drawn in lines
HOLE = 60               # a hole in it is one where it was so much unlike what is around it
CLOSED = 0.12           # ...and closed when so much of it now looks like that
SIGN = 48               # points: strokes that together are no larger may be one sign
CLOSE = 0.4             # ...when the gap between them is at most this much of their length
SHARE_MOST = 0.35       # of a side of the window: something larger isn't "a thing in it"

# held against it at full size: how far off on the whole, in its worst part, and how much of its edge can be seen
SURE = {"off": 9.0, "worst": 30.0, "patch": 30.0, "edge": 0.85, "like": 0.7}
MORE_MOST = 0.05
THROUGH_MOST = 0.35     # of the ground's colour that may show through it
PANE = 0.75             # ...and through a pane with a sign on it that doesn't let it through
TONES = 4               # colours that are told apart on it
SEEN_THROUGH = 2.0      # ...and that is a little less sure
SOFTENED = 1.0          # so much less sure is what fits only when both are softened
NEARLY = 12.0           # ...and for some more places around the likeliest
FINE = (3.0, 60.0)      # how far off it must be for a finer look to be worth it
FAR_OFF = 40            # so far off on the whole that the rest needn't be looked at
HOPELESS = 60           # so far off at the first try that no other size will help
SHARP_SURE = {"off": 10.0, "worst": 32.0, "patch": 45.0, "edge": 0.85, "like": 0.93}   # what looked sure in the usual picture has to look like this
SHARP_CLOSE = {"off": 4.0, "worst": 18.0, "patch": 90.0, "edge": 0.97, "like": 0.93}   # ...or like this: made a little larger or smaller, single points of its rims differ much, and nothing else does
SHARP_NEXT = {"off": 1.5, "worst": 6.0, "patch": 45.0, "edge": 0.97, "like": 0.85}     # ...or this: what is drawn on it may be a little less alike when there is next to no other difference
LINES_FIT = {"off": 7.0, "worst": 24.0, "patch": 3.0, "edge": 0.97, "like": 0.97}     # thin lines take on some of the ground's colour: then the form has to be right
LINES_WHOLE = {"off": 4.0, "worst": 24.0, "patch": 36.0, "edge": 0.99, "like": 0.97}  # ...or all of its edge has to be there: on a busy ground single points take on much of it
SHARP_FITS = {"off": 4.0, "worst": 12.0, "patch": 30.0, "edge": 0.9, "like": 0.94}    # what didn't is it all the same when it looks like this
LINES_ALONE = {**SURE, "worst": 26.0}   # ...and with no sharp picture to ask, no part of a sign of thin lines may be further off than this
OTHER_SIZE = {"off": 6.0, "worst": 18.0, "patch": 24.0, "edge": 0.92, "like": 0.8}
MIXED = 0.5             # so much of the outermost points of a line may be ground
DRAWN = 18              # how much the colours on it differ for it to have a drawing
TO_THE_LETTER = {"off": 3.0, "edge": 0.55, "like": 0.96}
SAME = {"off": 1.0, "worst": 5.0, "patch": 20.0, "like": 0.5}
DOUBT = {"off": 16.0, "worst": 52.0, "patch": 90.0, "edge": 0.5, "like": 0.2}


@dataclass
class Seen:
    x: float            # its box in the picture
    y: float
    w: float
    h: float
    size: float         # beside the size shown
    off: float
    worst: float
    patch: float
    edge: float
    sure: bool
    look: int = 0       # which of the ways it was shown
    like: float = 1.0   # what is drawn on it, in its poorest part
    more: float | None = None   # what came with it beyond its outline, as a share of it; None: can't be told

    @property
    def cost(self):
        return _cost(self.off, self.worst, self.patch, self.edge, self.like)

    @property
    def middle(self):
        return self.x + self.w / 2, self.y + self.h / 2


def _within(s, most: dict) -> bool:
    return s.off <= most["off"] and s.worst <= most["worst"] and s.patch <= most["patch"] and s.edge >= most["edge"] and s.like >= most["like"]


def _fits(look, s, most: dict) -> bool:
    """As _within, but what has a drawing on it that is there to the letter needn't show all of its edge: a white rim on a white page has none."""
    if not look.lines and s.off <= SAME["off"] and s.worst <= SAME["worst"] and s.patch <= SAME["patch"]:   # nowhere is there even a dot of another colour: what is left is how its rims fell between the points
        most = {**most, "like": min(most["like"], SAME["like"])}
    return _within(s, most) or look.drawn and s.off <= TO_THE_LETTER["off"] and _within(s, {**most, "edge": TO_THE_LETTER["edge"], "like": max(most["like"], TO_THE_LETTER["like"]) if most["like"] > SAME["like"] else most["like"]})


def _cost(off, worst, patch, edge, like=1.0) -> float:
    return off + worst / 4 + patch / 10 + 40 * (1 - edge) + 4 * (1 - like)


# ---- taking it out of its background ------------------------------------------------------------------------------------
def cut(shown, x: float, y: float, others=(), dots=1) -> dict | None:
    """shown: the window's picture with the thing in it, clicked at x, y. others: pictures of the same window without it (from before it came, or after
    it went). dots: of the picture to a point. Returns {"image", "mask", "px", "py", "how"} or None when nothing stands out there."""
    found = []
    for other in others:
        if other is not None and other.shape == shown.shape and (mask := _came(shown, other, x, y, dots)) is not None:
            found.append(mask)
    how = "change"
    if found:  # some of them may show it half come, or what was behind it moved: the one the others agree with most is the thing
        alike = lambda a, b: np.count_nonzero(a & b) / max(1, np.count_nonzero(a | b))
        mask = max(found, key=lambda m: (round(sum(alike(m, o) for o in found), 2), -np.count_nonzero(m)))
    else:
        mask, how = _outlined(shown, x, y, 90 * dots, dots), "outline"
        if mask is None:
            return None
    return taken(shown, mask, x, y, others, how)


def taken(shown, mask, x, y, others=(), how="outline") -> dict:
    """What is known of it, given which points of the picture are it."""
    # Its rim is mixed with what lay behind it that time: that goes, and of a thin line only the points that are all line stay.
    core = cv2.erode(mask, CROSS)
    thin = mask & (cv2.dilate(core, np.ones((5, 5), np.uint8)) == 0)
    if thin.sum() > 0.05 * mask.sum():
        apart = _against(shown, others, mask)
        most = cv2.dilate(apart, np.ones((5, 5), np.uint8))
        # A line that falls between two rows of points is fainter than the one it meets: the strongest across it stay, unless there is next to nothing.
        ridge = (apart >= 0.9 * cv2.dilate(apart, np.ones((3, 1), np.uint8))) | (apart >= 0.9 * cv2.dilate(apart, np.ones((1, 3), np.uint8)))
        core |= thin & ((apart >= 0.75 * most) | ridge & (apart >= 0.5 * most)).astype(np.uint8)
    mask = core if core.sum() >= 30 else mask
    ys, xs = np.nonzero(mask)
    x0, x1, y0, y1 = max(0, xs.min() - PAD), min(shown.shape[1], xs.max() + 1 + PAD), max(0, ys.min() - PAD), min(shown.shape[0], ys.max() + 1 + PAD)
    return {"image": shown[y0:y1, x0:x1].copy(), "mask": mask[y0:y1, x0:x1].copy(), "px": float(x - x0), "py": float(y - y0), "how": how, "light": _light(shown),
            "ground": _ground(others[0] if how == "change" and others[0] is not None and others[0].shape == shown.shape else None, shown, mask)}


def sharpen(one: dict, shown, x: float, y: float, others=()) -> dict | None:
    """The cut-out once more, from pictures of the same moments with SHARP dots to a point: what tells a small thing from one that is much like it.
    None when that comes out as something else: what it is can't be told then."""
    fine = cut(shown, x * SHARP, y * SHARP, others, SHARP)
    if fine is None:
        return None
    # Both must have taken the same thing out: not one the sign and the other the button it is on.
    big = cv2.resize(one["mask"], None, fx=SHARP, fy=SHARP, interpolation=cv2.INTER_NEAREST)
    dx, dy = int(round(one["px"] * SHARP - fine["px"])), int(round(one["py"] * SHARP - fine["py"]))
    left, top = max(0, -dx), max(0, -dy)
    room = np.zeros((2, max(big.shape[0] + top, fine["mask"].shape[0] + dy + top), max(big.shape[1] + left, fine["mask"].shape[1] + dx + left)), np.uint8)
    room[0, top:top + big.shape[0], left:left + big.shape[1]] = big
    room[1, top + dy:top + dy + fine["mask"].shape[0], left + dx:left + dx + fine["mask"].shape[1]] = fine["mask"]
    within = lambda a, b: np.count_nonzero(a & cv2.dilate(b, np.ones((2 * SHARP + 1,) * 2, np.uint8))) / max(1, np.count_nonzero(a))   # give or take a point
    return {**one, "fine": fine} if min(within(room[0], room[1]), within(room[1], room[0])) > 0.8 else None


def _ground(other, shown, mask) -> list[float]:
    """The colour of what lies behind it: from a picture without it, else from around it."""
    if other is not None:
        return [float(v) for v in np.median(other[mask > 0], axis=0)]
    ring = cv2.dilate(mask, np.ones((9, 9), np.uint8)) - cv2.dilate(mask, np.ones((5, 5), np.uint8))
    return [float(v) for v in np.median(shown[ring > 0], axis=0)] if ring.any() else [127.0] * 3


def _against(shown, others, mask):
    """How far each point is from the ground behind it: from another picture of it, else from what lies around."""
    ys, xs = np.nonzero(mask)
    y0, y1, x0, x1 = max(0, ys.min() - 6), ys.max() + 7, max(0, xs.min() - 6), xs.max() + 7
    part = shown[y0:y1, x0:x1]
    ground = [o[y0:y1, x0:x1] for o in others if o is not None and o.shape == shown.shape] or [cv2.inpaint(part, cv2.dilate(mask[y0:y1, x0:x1], np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)]
    out = np.zeros(mask.shape, np.uint8)
    out[y0:y1, x0:x1] = np.min([cv2.absdiff(part, g).max(axis=2) for g in ground], axis=0)
    return out


def _light(picture) -> bool:
    return bool(np.median(picture[::16, ::16]) > 127)


def _came(shown, other, x, y, dots):
    """What is in one picture and not in the other, joined up around the click. Where nothing else moved, faint parts count as well, but not a shadow:
    that fades out, a thing ends."""
    differs = cv2.absdiff(shown, other).max(axis=2)
    plain, faint = _part(differs > APART, x, y, shown.shape, dots), _part(differs > FAINT, x, y, shown.shape, dots)
    if faint is None or np.count_nonzero((differs > FAINT) & (faint == 0)) > 0.02 * differs.size:
        return plain
    rim = (faint - cv2.erode(faint, np.ones((3, 3), np.uint8))) > 0
    more = (faint > 0) & (plain == 0) if plain is not None else faint > 0
    return faint if not more.any() or np.median(differs[rim]) >= 0.6 * np.median(differs[more]) else plain


def _part(apart, x, y, shape, dots):
    apart = apart.astype(np.uint8)
    joined = cv2.morphologyEx(apart, cv2.MORPH_CLOSE, np.ones((4 * dots + 1, 4 * dots + 1), np.uint8))
    n, parts, stats, _ = cv2.connectedComponentsWithStats(joined, connectivity=8)
    k = _under(parts, x, y)
    if not k:
        return None
    # A sign in a frame, with the colour of the ground between them, is several parts: the frame around it belongs to it, and what lies in the frame.
    around = [i for i in range(1, n) if i != k and stats[i][0] < stats[k][0] and stats[i][1] < stats[k][1] and stats[i][0] + stats[i][2] > stats[k][0] + stats[k][2]
              and stats[i][1] + stats[i][3] > stats[k][1] + stats[k][3] and stats[i][2] < 5 * max(stats[k][2], 12) and stats[i][3] < 5 * max(stats[k][3], 12)]
    k = max(around, key=lambda i: stats[i][4]) if around else k
    mine = _strokes(stats, k, dots)
    within = lambda i: stats[i][0] >= stats[k][0] and stats[i][1] >= stats[k][1] and stats[i][0] + stats[i][2] <= stats[k][0] + stats[k][2] and stats[i][1] + stats[i][3] <= stats[k][1] + stats[k][3]
    mine += [i for i in range(1, n) if i not in mine and within(i)]
    bx, by = min(stats[i][0] for i in mine), min(stats[i][1] for i in mine)
    w, h, area = max(stats[i][0] + stats[i][2] for i in mine) - bx, max(stats[i][1] + stats[i][3] for i in mine) - by, sum(stats[i][4] for i in mine)
    if area < 40 or min(w, h) < 6 or w > shape[1] * SHARE_MOST or h > shape[0] * SHARE_MOST:
        return None
    mask = np.isin(parts, mine).astype(np.uint8)
    if around:
        cv2.drawContours(mask, cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)[0], -1, 1, -1)
    # A gap that is open to the outside shows the ground; a small one that is closed in is drawn on it, in the ground's colour by chance.
    x0, y0, x1, y1 = max(0, bx - 1), max(0, by - 1), min(shape[1], bx + w + 1), min(shape[0], by + h + 1)
    clear = cv2.copyMakeBorder((apart[y0:y1, x0:x1] == 0).astype(np.uint8), 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=1)
    cv2.floodFill(clear, None, (0, 0), 0)
    inside = clear[1:-1, 1:-1]
    ink = mask[y0:y1, x0:x1] & apart[y0:y1, x0:x1]
    if np.count_nonzero(cv2.erode(ink, np.ones((LINE * dots + 1,) * 2, np.uint8))) < 0.02 * np.count_nonzero(ink):
        inside = 0   # nothing but lines: between those the ground shows, closed in or not
    mask[y0:y1, x0:x1] &= apart[y0:y1, x0:x1] | inside
    return mask


def _strokes(stats, k, dots) -> list[int]:
    """A small sign may be several strokes with ground between them (three bars, a cross in a ring): those close to the one that was clicked."""
    box = lambda i: (stats[i][0], stats[i][1], stats[i][0] + stats[i][2], stats[i][1] + stats[i][3])
    mine, (x0, y0, x1, y1) = [k], box(k)
    while True:
        for i in range(1, len(stats)):
            a0, b0, a1, b1 = box(i)
            gap = max(a0 - x1, x0 - a1, b0 - y1, y0 - b1, 0)
            all_ = min(x0, a0), min(y0, b0), max(x1, a1), max(y1, b1)
            if i not in mine and stats[i][4] >= 4 * dots and gap <= CLOSE * max(x1 - x0, y1 - y0) and max(all_[2] - all_[0], all_[3] - all_[1]) <= SIGN * dots:
                mine, (x0, y0, x1, y1) = [*mine, i], all_
                break
        else:
            return mine


def _under(parts, x, y, reach=7) -> int:
    """The part under the click, or the nearest one within a few points (a ring clicked in its hole)."""
    x, y = int(round(x)), int(round(y))
    if not (0 <= y < parts.shape[0] and 0 <= x < parts.shape[1]):
        return 0
    if parts[y, x]:
        return int(parts[y, x])
    y0, x0 = max(0, y - reach), max(0, x - reach)
    near = parts[y0:y + reach + 1, x0:x + reach + 1]
    ys, xs = np.nonzero(near)
    if not len(ys):
        return 0
    i = np.argmin((ys + y0 - y) ** 2 + (xs + x0 - x) ** 2)
    return int(near[ys[i], xs[i]])


def _outlined(shown, x, y, wide, dots=1):
    """With one picture only: what is reached from the rim of its surroundings without crossing an edge is background."""
    x0, y0 = max(0, int(x) - wide), max(0, int(y) - wide)
    part = cv2.GaussianBlur(shown[y0:int(y) + wide, x0:int(x) + wide], (3, 3), 0)
    h, w = part.shape[:2]
    if min(h, w) < 12:
        return None
    filled = np.zeros((h + 2, w + 2), np.uint8)
    for cx, cy in [(i, j) for i in range(1, w - 1, 6) for j in (1, h - 2)] + [(i, j) for j in range(1, h - 1, 6) for i in (1, w - 2)]:
        if not filled[cy + 1, cx + 1]:
            cv2.floodFill(part, filled, (cx, cy), 0, (5, 5, 5), (5, 5, 5), 4 | cv2.FLOODFILL_MASK_ONLY | (1 << 8))
    rest = cv2.morphologyEx((filled[1:-1, 1:-1] == 0).astype(np.uint8), cv2.MORPH_OPEN, CROSS)
    n, parts, stats, _ = cv2.connectedComponentsWithStats(rest, connectivity=8)
    k = _under(parts, x - x0, y - y0)
    if not k:
        return None
    mine = _strokes(stats, k, dots)
    bx, by = min(stats[i][0] for i in mine), min(stats[i][1] for i in mine)
    bw, bh, area = max(stats[i][0] + stats[i][2] for i in mine) - bx, max(stats[i][1] + stats[i][3] for i in mine) - by, sum(stats[i][4] for i in mine)
    if area < 40 or min(bw, bh) < 6 or bx <= 1 or by <= 1 or bx + bw >= w - 1 or by + bh >= h - 1:
        return None
    one = np.isin(parts, mine).astype(np.uint8)
    # Its rim still has a point or two of ground on it: what looks like the ground beside it goes.
    ground = cv2.inpaint(part, cv2.dilate(one, np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)
    inner = cv2.erode(one, np.ones((5, 5), np.uint8))
    one = cv2.morphologyEx(one & ((cv2.absdiff(part, ground).max(axis=2) > APART) | (inner > 0)).astype(np.uint8), cv2.MORPH_OPEN, CROSS)
    ring = cv2.dilate(one, np.ones((7, 7), np.uint8)) - cv2.dilate(one, np.ones((3, 3), np.uint8))
    hole = one & (np.abs(part.astype(np.int16) - np.median(part[ring > 0], axis=0)).max(axis=2) < 7).astype(np.uint8)
    if 0.1 < hole.sum() / max(1, one.sum()) < 0.75:   # what looks like the ground may be the ground showing through: nothing is asked of it
        one = one & (cv2.dilate(cv2.morphologyEx(hole, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)), np.ones((3, 3), np.uint8)) == 0)
    if one.sum() < 40:
        return None
    mask = np.zeros(shown.shape[:2], np.uint8)
    mask[y0:y0 + h, x0:x0 + w] = one
    return mask


class Showing:
    """The pictures around a click while something is being shown: as it was before, with the thing, and after. In memory, for a few seconds."""
    KEPT, EVERY, AFTER = 4.0, 0.12, 1.2   # seconds; between two that are kept; how long after a click it may take to go
    SHARPEST = 3                          # so many of the newest are kept sharp as well: they are large

    def __init__(self):
        self.last, self.open, self.cuts = [], [], []

    def see(self, pixels, t, sharp=None):
        if len(self.last) > 1 and t - self.last[-2][0] < self.EVERY:
            self.last.pop()
        self.last = [k for k in self.last if t - k[0] < self.KEPT or k is self.last[-1]] + [(t, pixels, sharp)]
        self.last = [(*k[:2], None) for k in self.last[:-self.SHARPEST]] + self.last[-self.SHARPEST:]
        for c in self.open:
            if t > c["t"] and len(c["after"]) < 12:
                c["after"].append((pixels, sharp))
        self.over(t)

    def click(self, x, y, t, about=None) -> dict | None:
        """about: what the answer is put into once it is known."""
        shown = next((k for k in reversed(self.last) if k[0] <= t), None)
        if shown is not None:
            self.open.append({"t": t, "x": x, "y": y, "shown": shown[1], "sharp": shown[2], "before": [k[1:] for k in self.last if k[0] < shown[0]], "after": [], "about": about})

    def over(self, t, now=False):
        """Those clicks after which enough was seen."""
        for c in [c for c in self.open if now or t - c["t"] >= self.AFTER]:
            self.open.remove(c)
            alike = lambda p: p.shape == c["shown"].shape
            spot = np.s_[max(0, int(c["y"]) - 3):int(c["y"]) + 4, max(0, int(c["x"]) - 3):int(c["x"]) + 4]
            gone = lambda p: alike(p) and int(cv2.absdiff(p[spot], c["shown"][spot]).max(initial=0)) > FAINT
            partly = lambda p: alike(p) and _came(c["shown"], p, c["x"], c["y"], 1) is not None     # the point itself may have the colour of what was behind it
            picked = lambda without: [k for part in (c["before"], c["after"]) for k in list(filter(lambda k: without(k[0]), part[::-1]))[:4]]
            others = picked(gone)
            one = cut(c["shown"], c["x"], c["y"], [p for p, _ in others])
            if not others and (some := picked(partly)):
                less = cut(c["shown"], c["x"], c["y"], [p for p, _ in some])
                if less is not None and (one is None or 2 * less["mask"].sum() > one["mask"].sum()):   # else it was there all along, and only something on it changed
                    one, others = less, some
            if one is not None and c["sharp"] is not None:
                one = sharpen(one, c["sharp"], c["x"], c["y"], [s for _, s in others if s is not None])
            if one is not None:
                self.cuts.append(one)
                if c["about"] is not None:
                    c["about"].setdefault("see", []).append(pack(one))


# ---- what is known of it ------------------------------------------------------------------------------------------------
def pack(one: dict) -> dict:
    code = lambda a: base64.b64encode(cv2.imencode(".png", a)[1].tobytes()).decode()
    return {**{k: v for k, v in one.items() if k not in ("image", "mask")}, "image": code(one["image"]), "mask": code(one["mask"] * 255),
            **({"fine": pack(one["fine"])} if "fine" in one else {})}


def unpack(one: dict) -> dict:
    read = lambda s, how: cv2.imdecode(np.frombuffer(base64.b64decode(s), np.uint8), how)
    return {**one, "image": read(one["image"], cv2.IMREAD_COLOR), "mask": (read(one["mask"], cv2.IMREAD_GRAYSCALE) > 127).astype(np.uint8),
            **({"fine": unpack(one["fine"])} if "fine" in one else {})}


def same(a: dict, b: dict) -> bool | None:
    """Two showings: the same thing? None: alike, but not surely."""
    big, small = (a, b) if a["mask"].sum() >= b["mask"].sum() else (b, a)
    h, w = big["image"].shape[:2]
    ground = np.full((h * 2 + 40, w * 2 + 40, 3), 127, np.uint8)
    spot = ground[h // 2:h // 2 + h, w // 2:w // 2 + w]
    spot[big["mask"] > 0] = big["image"][big["mask"] > 0]
    got = Sight([small]).look(ground)
    return True if any(s.sure for s in got) else None if got else False


def learn(shown: list[dict]) -> tuple[list[dict], bool]:
    """From one or more showings: the ways it can look, and whether they are all one thing. A showing that adds nothing isn't kept."""
    kept, one = [], True
    for s in shown:
        fits = [same(k, s) for k in kept]
        if True in fits:
            continue
        one = one and (not kept or None in fits)
        kept.append(s)
    return kept, one


def flat(one: dict) -> bool:
    """A sign of a single colour, as icons are: it may be drawn light on dark another time."""
    inside = one["image"][cv2.erode(one["mask"], np.ones((2, 2), np.uint8)) > 0].astype(int)
    return len(inside) > 12 and int((inside.max(axis=1) - inside.min(axis=1)).mean()) < 14 and inside.std(axis=0).max() < 22 and not 90 < inside.mean() < 165


# ---- finding it ---------------------------------------------------------------------------------------------------------
class _Look:
    """One way it looks, ready at every size."""

    def __init__(self, one: dict):
        ys, xs = np.nonzero(one["mask"])
        self.image, self.mask, self.px, self.py = one["image"], one["mask"], one["px"], one["py"]
        self.ground = one.get("ground")
        self.left, self.top, self.w, self.h = int(xs.min()), int(ys.min()), int(xs.max() - xs.min() + 1), int(ys.max() - ys.min() + 1)
        self.full, self.small, self.panes = {}, {}, {}
        self.lines = not cv2.erode(self.mask, np.ones((2 * LINE + 1,) * 2, np.uint8)).any()
        _, spread = cv2.meanStdDev(self.image, mask=cv2.erode(self.mask, np.ones((3, 3), np.uint8)))
        self.drawn = not self.lines and float(spread.max()) > DRAWN
        self.whole = self.mask.copy()   # with its small holes closed: points where it had the colour of the ground by chance. Nothing is asked of them.
        parts, tree = cv2.findContours(self.mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
        for i, c in enumerate(parts):
            if tree[0][i][3] >= 0 and cv2.contourArea(c) < 0.08 * self.mask.sum():
                cv2.drawContours(self.whole, parts, i, 1, -1)

        # In a hole there is now what was there then, or the ground: never the thing itself. A 5 in white on red isn't a 12, though all of the red is there.
        closed = np.zeros_like(self.mask)
        cv2.drawContours(closed, [c for i, c in enumerate(parts) if tree[0][i][3] < 0], -1, 1, -1)
        body = _spread(self.image, self.mask)
        self.unlike = cv2.absdiff(body, self.image).max(axis=2)
        self.holes = (closed > 0) & (self.mask == 0) & (self.unlike > HOLE)
        self.holes &= self.unlike > 0.7 * cv2.dilate(self.unlike * self.holes.astype(np.uint8), np.ones((5, 5), np.uint8))   # not their rims, which are half of it
        self.body = body if np.count_nonzero(self.holes) >= 4 else None

        # What is closed in and had the ground's colour is drawn on it, or is a hole: that can't be told until it is on another ground.
        self.may, self.mays = None, {}
        if self.ground is not None and not self.lines:
            may = self.mask & (cv2.absdiff(self.image, np.full_like(self.image, self.ground, dtype=np.uint8)).max(axis=2) < FAINT).astype(np.uint8)
            if 0.03 < may.sum() / self.mask.sum() < 0.5:
                self.may = may, cv2.dilate(may, np.ones((3, 3), np.uint8)) & self.mask      # the hole, and with its rim

    def may_at(self, k):
        if self.may is not None and k not in self.mays:
            self.mays[k] = [(a if k == 1 else _sized(a, k, cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR, 200 if a is self.may[0] else 127)) > 0 for a in self.may]
        return self.mays.get(k)

    def seen_through(self, part, core, rims, k):
        """Its points without those where today's ground shows through a hole."""
        if self.may is None or not rims:
            return core
        (hole, may), ground = self.may_at(k), np.median(part[rims[-1][2], rims[-1][3]], axis=0)
        here = np.abs(part.astype(np.int16) - ground).max(axis=2) < APART
        return np.where(may, 0, core).astype(core.dtype) if hole.any() and here[hole].mean() > 0.8 else core

    def closed(self, part) -> bool:
        """Is the thing itself where it had a hole? part: as large as the picture it was shown in."""
        return self.body is not None and float((cv2.absdiff(part, self.body).max(axis=2) < 0.4 * self.unlike)[self.holes].mean()) > CLOSED

    def at(self, size: float):
        """(image, mask, the least and most around each point, its inner points, its edge)"""
        if size not in self.full:
            how = cv2.INTER_AREA if size < 1 else cv2.INTER_LINEAR
            to = lambda a, h=how: a if size == 1 else cv2.resize(a, None, fx=size, fy=size, interpolation=h)
            mask = self.mask if size == 1 else _sized(self.mask, size, how)
            filled = _spread(self.image, self.mask)
            if self.lines:   # so that more of its lines in the gaps, a plus in a ring, is known for that
                filled[cv2.dilate(self.mask, np.ones((2 * PAD + 1,) * 2, np.uint8)) == 0] = np.median(self.image[self.mask > 0], axis=0)
            image, three = to(filled), np.ones((3, 3), np.uint8)
            core = cv2.erode(mask, three)
            core = core if core.sum() >= mask.sum() * (0.25 if self.lines else 0.45) else mask   # the outermost points of a line are half ground
            whole = (self.whole if size == 1 else _sized(self.whole, size, how)) | mask
            ys, xs = np.nonzero(core & (cv2.erode(whole, three) == 0) if (core & (cv2.erode(whole, three) == 0)).any() else core - cv2.erode(core, three) if (core - cv2.erode(core, three)).any() else core)
            if len(ys) > 160:
                pick = np.linspace(0, len(ys) - 1, 160).astype(int)
                ys, xs = ys[pick], xs[pick]
            rims = []   # each point just outside, and the point of it that is nearest: close by and a little further out
            for near, far in ((3, 5), (5, 7)):
                oy, ox = np.nonzero(cv2.dilate(whole, np.ones((far, far), np.uint8)) - cv2.dilate(whole, np.ones((near, near), np.uint8)))
                if len(oy):
                    n = np.argmin((ys[:, None] - oy[None]) ** 2 + (xs[:, None] - ox[None]) ** 2, axis=0)
                    rims.append((ys[n], xs[n], oy, ox))
            # Its form: the gaps between its tips, and for each point the ground nearest to it outside of all of it.
            hull = cv2.fillConvexPoly(np.zeros_like(whole), cv2.convexHull(cv2.findNonZero(whole)), 1)
            ring = cv2.dilate(hull, np.ones((7, 7), np.uint8)) - cv2.dilate(hull, np.ones((5, 5), np.uint8))
            _, near = cv2.distanceTransformWithLabels(1 - ring, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
            oy, ox = np.nonzero(ring)
            to_y, to_x = np.zeros(near.max() + 1, int), np.zeros(near.max() + 1, int)
            to_y[near[oy, ox]], to_x[near[oy, ox]] = oy, ox
            gap = hull & (cv2.dilate(whole, three) == 0) & (cv2.absdiff(image, to(self.image)).max(axis=2) >= FAINT)   # where its own colour is known, and wasn't what was there
            form = (mask, gap, to_y[near], to_x[near]) if len(oy) else None
            self.full[size] = (image, mask, *_range(image), core, rims, form)
            if (own := self._edged(rims, k=size)) is not None:
                rims = own
            if len(self.full) > 40:
                self.full.pop(next(iter(self.full)))
        return self.full[size]

    def _edged(self, rims, k):
        """Of its rim, the points where it could be told from what was around it when it was shown: a white rim on white can't be asked for."""
        there = self.image if k == 1 else cv2.resize(self.image, None, fx=k, fy=k, interpolation=cv2.INTER_AREA if k < 1 else cv2.INTER_LINEAR)
        out = []
        for iy, ix, oy, ox in rims:
            seen = np.abs(there[oy, ox].astype(np.int16) - there[iy, ix].astype(np.int16)).max(axis=1) > 11
            if seen.mean() < 0.25:
                return None
            out.append((iy[seen], ix[seen], oy[seen], ox[seen]))
        return out

    def measure(self, part, image, least, most, core, rims, form, k):
        seen = part
        if self.lines and rims:
            part = self._inked(part, image, self.at(k)[1], rims)
        # Each point against what the other picture shows within half a point of it, both ways: a line drawn a little aside is no difference, another sign is.
        low, high = _range(part)
        here = np.maximum(cv2.subtract(part, most), cv2.subtract(least, part)).max(axis=2)
        there = np.maximum(cv2.subtract(image, high), cv2.subtract(low, image)).max(axis=2)
        apart = np.maximum(here, there).astype(np.float32) * core
        count = core.astype(np.float32)
        off = float(apart.sum() / count.sum())
        if off > FAR_OFF:
            return off, 255.0, 255.0, 0.0, 0.0
        side = max(5, int(round(min(self.w, self.h) * k / 5)))
        inside, sums = cv2.blur(count, (side, side)), cv2.blur(apart, (side, side))
        enough = inside > min(0.3, 0.6 * float(inside.max()))   # a line of single points fills no window by that much
        worst = float((sums[enough] / inside[enough]).max()) if enough.any() else 255.0
        # A line of points that differ is a line drawn a little aside; a patch of them is another sign.
        patch = float(cv2.erode(apart, np.ones((2, 2), np.uint8), borderValue=0).max())
        like = _alike(image, part, core, max(7, int(round(min(self.w, self.h) * k / 3)) | 1))
        # Its edge: just outside, the picture looks different from just inside.
        part = seen
        edge = [(np.abs(part[oy, ox].astype(np.int16) - part[iy, ix].astype(np.int16)).max(axis=1) > 11).mean() for iy, ix, oy, ox in rims]
        return off, worst, patch, min(float(min(edge, default=1.0)), 1 - _misshapen(part, image, form)), like

    def glassy(self, part, image, core, rims, k):
        """A pane with a sign on it: each of its colours lets its own share of the ground through, everywhere the same, and the sign next to none. How
        much each point would be off for that reason; None when that isn't it."""
        if self.ground is None or not rims:
            return None
        ground = np.median(part[rims[-1][2], rims[-1][3]], axis=0).astype(np.float32) - np.array(self.ground, np.float32)
        if np.abs(ground).max() < 15:
            return None
        if k not in self.panes:
            own = image[core > 0].astype(np.float32)
            cv2.setRNGSeed(1)
            _, which, tones = cv2.kmeans(own, TONES, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 12, 1.0), 2, cv2.KMEANS_PP_CENTERS)
            far = np.stack([np.linalg.norm(image.astype(np.float32) - c, axis=2) for c in tones], axis=2)
            two = np.argsort(far, axis=2)[:, :, :2]      # a point between two colours takes after both
            near = np.take_along_axis(far, two, axis=2)
            weight = np.zeros_like(far)
            np.put_along_axis(weight, two, near[:, :, ::-1] / np.maximum(near.sum(axis=2, keepdims=True), 1e-3), axis=2)
            self.panes[k] = weight, far, np.bincount(which.ravel(), minlength=TONES) / len(own)
        weight, far, much = self.panes[k]
        off = (part.astype(np.float32) - image) @ ground / (ground @ ground)
        share = [float(np.median(off[(core > 0) & (far[:, :, i] < 12)])) if much[i] > 0.02 and ((core > 0) & (far[:, :, i] < 12)).any() else 0.0 for i in range(TONES)]
        if max(share) > PANE or min(share) < -0.05 or not any(m > 0.08 and s < 0.15 for m, s in zip(much, share)):
            return None
        return (weight @ np.array(share, np.float32))[:, :, None] * ground

    @staticmethod
    def _inked(part, image, mask, rims):
        """The outermost points of a line are mixed with the ground, once with that and once with another: the share of today's ground is taken out of them."""
        _, _, oy, ox = rims[-1]
        ys, xs = np.nonzero(mask - cv2.erode(mask, CROSS))
        ink, here = image[ys, xs].astype(np.float32), part[ys, xs].astype(np.float32)
        to = np.median(part[oy, ox], axis=0).astype(np.float32) - ink
        share = np.clip((here - ink)[:, None] @ to[:, :, None] / np.maximum((to * to).sum(axis=1), 1)[:, None, None], 0, MIXED)[:, 0]
        out = part.copy()
        out[ys, xs] = np.clip(here - share * to, 0, 255)
        return out

    def rough(self, size: float, shrink: float):
        key = (size, shrink)
        if key not in self.small:
            k = size * shrink
            image = cv2.resize(_spread(self.image, self.mask), None, fx=k, fy=k, interpolation=cv2.INTER_AREA)
            mask = _sized(self.mask, (image.shape[1], image.shape[0]), cv2.INTER_AREA, 150).astype(np.float32)
            rim = cv2.dilate(mask, np.ones((3, 3), np.uint8)) - mask
            self.small[key] = (image.astype(np.float32), cv2.merge([mask] * 3), max(1.0, float(mask.sum() * 3)), cv2.merge([rim] * 3), float(rim.sum() * 3))
        return self.small[key]


def _range(image):
    """The least and the most that each point could show were the picture moved by up to half a point."""
    low = high = image
    for axis in (0, 1):
        for d in (-1, 1):
            moved = np.roll(image, d, axis=axis)
            half = cv2.addWeighted(image, .5, moved, .5, 0)
            low, high = np.minimum(low, half), np.maximum(high, half)
    return low, high


def _through(old, part, image, core, rims):
    """A thing one can see through takes on some of the colour behind it. How much it would be off for that reason, given the ground then and now;
    None when that isn't what makes it differ."""
    if old is None or not rims:
        return None
    _, _, oy, ox = rims[-1]
    ground = np.median(part[oy, ox], axis=0) - np.array(old)
    if np.abs(ground).max() < 15:
        return None
    off = np.median(part[core > 0].astype(np.float32) - image[core > 0], axis=0)
    share = float(off @ ground / (ground @ ground))
    return (share * ground).astype(np.float32) if 0.03 < share <= THROUGH_MOST and np.abs(off - share * ground).max() <= 7 else None


def _alike(a, b, mask, side) -> float:
    """What is drawn on it, whatever its strength: the poorest likeness (1 the same, 0 nothing in common) of any part of it that has something drawn,
    in any of its colours: a purple sign on blue is nearly as light as what it is on."""
    mask = (mask > 0).astype(np.float32)[:, :, None]
    share = lambda v, blur: (lambda w: w[:, :, None] if w.ndim == 2 else w)(blur(v))
    wide, soft = (lambda v: cv2.blur(v, (side, side))), (lambda v: cv2.GaussianBlur(v, (3, 3), 0))
    count, near = share(mask, wide) + 1e-6, share(mask, soft) + 1e-6
    mean = lambda v: wide(v * mask) / count
    a, b = (soft(v.astype(np.float32) * mask) / near for v in (a, b))   # of its own points only: what lies behind it is no part of it
    ma, mb = mean(a), mean(b)
    va, vb = np.maximum(mean(a * a) - ma * ma, 0), np.maximum(mean(b * b) - mb * mb, 0)
    drawn = (count > 0.55) & (np.maximum(va, vb) > 30)
    like = (mean(a * b) - ma * mb + 8) / (np.sqrt(va * vb) + 8)
    return min((float(np.percentile(like[:, :, c][drawn[:, :, c]], 3)) for c in range(3) if drawn[:, :, c].any()), default=1.0)


def _misshapen(part, image, form) -> float:
    """How much of it, as a share of it, has another outline: a gap in it that shows its own colour, or a tip of it that shows the ground."""
    if form is None:
        return 0.0
    mask, gap, ry, rx = form
    ground = part[ry, rx]
    near = lambda p, q: cv2.absdiff(p, q).max(axis=2)
    apart = near(image, ground) > 22       # where its colour and the ground's can be told apart
    wrong = apart & (((gap > 0) & (near(part, image) < 10)) | ((mask > 0) & (near(part, ground) < 10)))
    return float(cv2.erode(wrong.astype(np.uint8), np.ones((2, 2), np.uint8), borderValue=0).sum() / max(1, mask.sum()))


def _sized(mask, size, how, least=127):
    """The mask at another size. Thin lines would vanish when it is made smaller: then what is left of them counts too."""
    wide = cv2.resize(mask * 255, size, interpolation=how) if isinstance(size, tuple) else cv2.resize(mask * 255, None, fx=size, fy=size, interpolation=how)
    out = (wide > least).astype(np.uint8)
    share = wide.shape[0] * wide.shape[1] / mask.size
    return out if out.sum() >= 0.6 * share * mask.sum() else (wide > min(least, 0.45 * wide.max())).astype(np.uint8)


def _spread(image, mask):
    """The thing's own colours carried a little way outward, so that shrinking it mixes nothing of the background in."""
    out, there = image.copy(), mask.copy()
    three = np.ones((3, 3), np.uint8)
    for _ in range(PAD):
        wider = cv2.dilate(there, three)
        rim = (wider > 0) & (there == 0)
        if not rim.any():
            break
        total = cv2.blur((out * there[:, :, None]).astype(np.float32), (3, 3))
        count = cv2.blur(there.astype(np.float32), (3, 3))
        out[rim] = np.clip(total[rim] / np.maximum(count[rim], 1e-3)[:, None], 0, 255).astype(np.uint8)
        there = wider
    return out


class Sight:
    def __init__(self, shown: list[dict], nots=(), exact=False):
        """nots: things that are much like it and aren't it. exact: only as it was shown, in no other size."""
        self.nots, self.exact = Sight(list(nots)) if nots else None, exact
        looks = [_Look(s) for s in shown]
        for s, k in zip(shown, list(looks)):
            k.light = None
            if "light" in s and flat(s):  # the same sign with light and dark changed about: only in a window that has changed so itself
                k.light = s["light"]
                looks.append(_Look({**s, "image": 255 - s["image"], "ground": [255 - g for g in s["ground"]] if s.get("ground") else None}))
                looks[-1].light = not s["light"]
        self.looks = looks
        self.fine = Sight([s["fine"] for s in shown]) if shown and all("fine" in s for s in shown) else None   # the same, for the sharp picture
        side = min(min(k.w, k.h) for k in looks)
        lines = any(k.lines for k in looks)
        self.shrink = min(1.0, max(0.5 if lines else 0.25, (SMALL_LINES if lines else SMALL) / side))
        self.sizes = [1.0]          # the size it was last seen in comes first
        self.small = None           # the last picture, small
        self.seen: list[Seen] = []
        self.costs: list = []       # how well the ones so far have fitted
        self.owed: list = []        # areas that weren't searched for it in other sizes yet
        self.restless = 0           # how many pictures in a row were nearly all new
        self.turn = 0.0             # with which of the sizes it hasn't had so far the next search begins
        self.last = None            # where hold() found the best fit, however bad
        self.before: list = []      # the last few different pictures: what came with it, and what was there before

    def judge(self, s: Seen, sharp) -> bool:
        """Is it surely it? By the sharp picture, when there is one: small signs differ by less than the usual one shows."""
        if self.fine is None or sharp is None or s.look >= len(self.fine.looks):
            return s.sure and (not self.looks[s.look].lines or _within(s, LINES_ALONE))
        look = self.fine.looks[s.look]
        x, y = (s.x + s.w / 2) * SHARP, (s.y + s.h / 2) * SHARP
        for size in dict.fromkeys([*[z for z in self.sizes if abs(z / s.size - 1) < (0.13 if look.lines else 0.05)], s.size]):   # a size a little beside the right one fits badly
            got = self.fine.hold(sharp, s.look, size, x - (look.left + look.w / 2) * size, y - (look.top + look.h / 2) * size, 2 * SHARP, KNOWN)
            if got is None or look.lines and got.edge < 0.92:   # a tick fits a box with a tick in it, but for its ends
                continue
            if _fits(look, got, SHARP_SURE if s.sure else SHARP_FITS) or look.lines and (_within(got, LINES_FIT) or _within(got, LINES_WHOLE)) or s.sure and not look.lines and (_within(got, SHARP_CLOSE) or _within(got, SHARP_NEXT)):
                return True
        return False

    def look(self, picture, sharp=None) -> list[Seen]:
        """Everything in the picture that is it, or may be. sharp: the same picture with SHARP dots to a point."""
        small = cv2.resize(picture, None, fx=self.shrink, fy=self.shrink, interpolation=cv2.INTER_AREA) if self.shrink < 1 else picture
        if self.small is None or self.small.shape != small.shape:
            areas, stay, self.owed = [(0, 0, small.shape[1], small.shape[0])], [], []
        else:
            areas, moved = self._changed(small)
            k = self.shrink   # only what changed itself is looked at anew; beside it things stay known
            touched = lambda s: any(s.x * k - 2 < x1 and (s.x + s.w) * k + 2 > x0 and s.y * k - 2 < y1 and (s.y + s.h) * k + 2 > y0 for x0, y0, x1, y1 in moved)
            stay = [s for s in self.seen if not touched(s)]
        self.small = small.copy() if small is picture else small
        self.restless = self.restless + 1 if sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in areas) > 0.5 * small.shape[0] * small.shape[1] else 0
        found, near = list(stay), self._near()
        for area in areas:
            found += self._search(picture, small, area, sharp, near)
        # In other sizes than so far only when there is none in those: what is there now can be pressed first, and the rest is looked through next time.
        self.owed = [a for a in self.owed if a not in areas] + [a for a in areas if not any(s.sure and _in(s, a, self.shrink) for s in found)]
        if self.owed and not any(s.sure for s in found if not any(s is o for o in stay)):
            others = [s for s in SIZES if s not in near]
            for area in _joined(self.owed):
                found += self._search(picture, small, area, sharp, [*(s for s in others if s >= self.turn), *(s for s in others if s < self.turn)], other=True)
            self.owed = []
        for s in found:
            if not any(s is o for o in stay):
                s.more = self._more(picture, s)
                if (s.more is not None and s.more > MORE_MOST or s.more is None and self.looks[s.look].lines) and (larger := self._larger(picture, s, sharp)) is not None:
                    s.__dict__.update(larger.__dict__)
                s.sure = s.sure and s.cost <= self.usual
                s.sure = (s.more is None or s.more <= MORE_MOST) and self.judge(s, sharp) and not (self.exact and abs(s.size - 1) > 0.05)
        if self.nots is not None:
            found = [s for s in found if any(s is o for o in stay) or not self.other(picture, s, sharp)]
        self.seen = _apart(found)
        for s in self.seen:
            if s.sure and not any(s is o for o in stay):
                now = min((z for z in self.sizes if abs(s.size / z - 1) < 0.05), key=lambda z: abs(s.size / z - 1), default=s.size)
                self.sizes = [now, *[z for z in self.sizes if z != now]][:3]
        if areas:
            self.before = [picture, *self.before][:3]
        return self.seen

    def other(self, picture, s: Seen, sharp=None) -> bool:
        """Is it rather one of those that were shown as not being it? The one that fits better has it."""
        mine, its, k = self, self.nots, 1
        if sharp is not None and self.fine is not None and self.nots.fine is not None:
            mine, its, k, picture = self.fine, self.nots.fine, SHARP, sharp
        x, y = (s.x + s.w / 2) * k, (s.y + s.h / 2) * k
        fit = lambda sight, i, look: sight.hold(picture, i, s.size, x - (look.left + look.w / 2) * s.size, y - (look.top + look.h / 2) * s.size, 3 * k)
        rivals = [got.cost for i, look in enumerate(its.looks) if abs(look.w * s.size / (s.w * k) - 1) < 0.35 and (got := fit(its, i, look)) is not None]
        if not rivals:
            return False
        own = [got.cost for i, look in enumerate(mine.looks) if (got := fit(mine, i, look)) is not None]
        return min(rivals) <= min(own, default=99.0)

    @property
    def usual(self) -> float:
        """How far off it may be: once it has been seen a few times, no further than it usually is. Something that only resembles it is further off."""
        return 99.0 if len(self.costs) < 3 else 3.0 + 2.5 * float(np.median(self.costs))

    def took(self, seen: Seen):
        self.costs = [*self.costs[-14:], seen.cost]

    def _larger(self, picture, s: Seen, sharp=None) -> Seen | None:
        """A cross fits inside a larger cross. There is more of it than fits: is it the same thing, larger?"""
        look, (x, y) = self.looks[s.look], s.middle
        for size in [z for z in self.sizes if z > 1.05 * s.size]:   # as large as it has been before: trying every size takes seconds
            got = self.hold(picture, s.look, size, x - (look.left + look.w / 2) * size, y - (look.top + look.h / 2) * size)
            if got is not None and (got.sure or look.lines and sharp is not None and self.judge(got, sharp)):   # thin lines on a busy ground: only the sharp picture tells
                got.more = self._more(picture, got)
                if got.more is not None and got.more <= MORE_MOST:
                    return got
        return None

    def _more(self, picture, s: Seen) -> float | None:
        """A triangle fits inside a square of the same colour. But the square came as a square: what came is held against its outline. What stood there
        before may have gone in the same moment, so older pictures are asked as well."""
        look = self.looks[s.look]
        mask = look.at(s.size)[1]
        x, y = int(round(s.x - look.left * s.size)), int(round(s.y - look.top * s.size))
        out = int(max(8, 0.35 * max(s.w, s.h)))
        x0, y0, x1, y1 = max(0, x - out), max(0, y - out), min(picture.shape[1], x + mask.shape[1] + out), min(picture.shape[0], y + mask.shape[0] + out)
        there = np.zeros((mask.shape[0] + 2 * out, mask.shape[1] + 2 * out), np.uint8)
        there[out:-out, out:-out] = mask
        there = there[y0 - (y - out):y0 - (y - out) + y1 - y0, x0 - (x - out):x0 - (x - out) + x1 - x0]
        near = cv2.dilate(there, np.ones((5, 5), np.uint8))
        if look.lines and look.ground is not None:      # a thin line loses points when it is cut out: what was joined to it in another colour than the ground was shown as well
            ink = (cv2.absdiff(look.image, np.full_like(look.image, look.ground, dtype=np.uint8)).max(axis=2) > APART).astype(np.uint8)
            _, parts = cv2.connectedComponents(ink, connectivity=8)
            ink = np.isin(parts, np.unique(parts[(look.mask > 0) & (ink > 0)])).astype(np.uint8) & ink
            whole = np.zeros((mask.shape[0] + 2 * out, mask.shape[1] + 2 * out), np.uint8)
            whole[out:-out, out:-out] = cv2.resize(ink * 255, (mask.shape[1], mask.shape[0]), interpolation=cv2.INTER_LINEAR) > 100
            near |= cv2.dilate(whole, np.ones((3, 3), np.uint8))[y0 - (y - out):y0 - (y - out) + y1 - y0, x0 - (x - out):x0 - (x - out) + x1 - x0]
        band = cv2.dilate(there, np.ones((2 * (out // 2) + 1,) * 2, np.uint8)) == 0
        # What lay beside it when it was shown and looks the same now may be a part that had the colour of the ground: the white of a card shown on white.
        w, h = mask.shape[1], mask.shape[0]
        was = cv2.resize(look.image, (w, h), interpolation=cv2.INTER_AREA if s.size < 1 else cv2.INTER_LINEAR)
        other = np.ones((h + 2 * out, w + 2 * out), np.uint8)
        a0, b0, a1, b1 = max(0, x), max(0, y), min(picture.shape[1], x + w), min(picture.shape[0], y + h)
        if a1 > a0 and b1 > b0:
            ways = []
            for dx, dy in ((0, 0), (.5, 0), (-.5, 0), (0, .5), (0, -.5), (.5, .5), (-.5, -.5), (.5, -.5), (-.5, .5)):    # it may lie half a point aside, but all of it the same way
                then = was if not (dx or dy) else cv2.warpAffine(was, np.float32([[1, 0, dx], [0, 1, dy]]), (w, h), borderMode=cv2.BORDER_REPLICATE)
                ways.append(cv2.absdiff(picture[b0:b1, a0:a1], then[b0 - y:b1 - y, a0 - x:a1 - x]).max(axis=2) > FAINT)
            other[out + b0 - y:out + b1 - y, out + a0 - x:out + a1 - x] = min(ways, key=np.count_nonzero)
        other = other[y0 - (y - out):y0 - (y - out) + y1 - y0, x0 - (x - out):x0 - (x - out) + x1 - x0]
        found = []
        for old in self.before:
            if old.shape != picture.shape:
                continue
            came = (cv2.absdiff(picture[y0:y1, x0:x1], old[y0:y1, x0:x1]).max(axis=2) > FAINT).astype(np.uint8)
            if came[there > 0].mean() < 0.6:
                continue   # it was there already
            came &= other
            if band.any() and (busy := came[band].mean()) > 0.04:   # everything around it moved too, or it is a part of something larger that came
                if busy > 0.3:
                    continue
                _, parts = cv2.connectedComponents(came, connectivity=8)
                own = np.isin(parts, np.unique(parts[(there > 0) & (came > 0)]))
                ys, xs = np.nonzero(there)
                own[ys.min():ys.max() + 1, xs.min():xs.max() + 1] = True   # and what came within it: a tick in a box
                came &= own.astype(np.uint8)
            found.append(float(cv2.morphologyEx(came & (near == 0), cv2.MORPH_OPEN, np.ones((2, 2), np.uint8)).sum() / max(1, there.sum())))
        return min(found, default=None)

    def _changed(self, small) -> tuple[list[tuple], list[tuple]]:
        """(where to search, where something changed)"""
        moved = (cv2.absdiff(small, self.small).max(axis=2) > MOVED).astype(np.uint8)
        if not moved.any():
            return [], []
        reach = int(max(max(k.w, k.h) for k in self.looks) * self.shrink * max(self.sizes[0], 1) * 1.15) + 3
        coarse = cv2.dilate(cv2.resize(moved, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA) | cv2.resize(cv2.dilate(moved, np.ones((4, 4), np.uint8)), (max(1, round(moved.shape[1] * .25)), max(1, round(moved.shape[0] * .25))), interpolation=cv2.INTER_NEAREST), np.ones((3, 3), np.uint8))
        n, _, stats, _ = cv2.connectedComponentsWithStats(coarse, connectivity=8)
        H, W = small.shape[:2]
        there = [(x * 4, y * 4, (x + w) * 4, (y + h) * 4) for x, y, w, h, _ in stats[1:]]
        boxes = [(max(0, x0 - reach), max(0, y0 - reach), min(W, x1 + reach), min(H, y1 + reach)) for x0, y0, x1, y1 in there]
        if sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes) > W * H * 0.7:
            return [(0, 0, W, H)], there
        return _joined(boxes), there

    def _search(self, picture, small, area, sharp, sizes, other=False) -> list[Seen]:
        x0, y0, x1, y1 = area
        part = small[y0:y1, x0:x1].astype(np.float32)
        found: list[Seen] = []
        light = _light(picture) if any(k.light is not None for k in self.looks) else None
        looks = [(i, k) for i, k in enumerate(self.looks) if k.light in (None, light)] or [(0, self.looks[0])]
        rough, began = [], time.monotonic()
        for size in sizes:
            if other and self.restless > 2 and time.monotonic() - began > OTHERS_TIME:
                self.turn = size    # where everything moves all the time the next picture is near: the rest of the sizes have their turn in that
                break
            for i, look in looks:
                image, mask, count, rim, rims = look.rough(size, self.shrink)
                h, w = image.shape[:2]
                if h > part.shape[0] or w > part.shape[1] or min(h, w) < 4:
                    continue
                off = np.sqrt(np.maximum(cv2.matchTemplate(part, image, cv2.TM_SQDIFF, mask=mask), 0) / count)
                if rims and (off < ROUGH).any():  # a plain thing fits anywhere inside a larger plain one: around it there must be something else
                    off += np.maximum(0, 30 - np.sqrt(np.maximum(cv2.matchTemplate(part, image, cv2.TM_SQDIFF, mask=rim), 0) / rims))
                for n in range(CLOSE_MOST // 2):
                    low, _, (px, py), _ = cv2.minMaxLoc(off)
                    if low > ROUGH and n:
                        break
                    rough.append((low, i, size, (px + x0) / self.shrink, (py + y0) / self.shrink))
                    off[max(0, py - h // 2):py + h // 2 + 1, max(0, px - w // 2):px + w // 2 + 1] = 999
        rough.sort()
        tries, tried = SHARPLY, []
        best = [r for i, _ in looks for r in [r for r in rough if r[1] == i][:AT_LEAST]]
        for low, i, size, x, y in [r for n, r in enumerate(rough) if r in best or n < CLOSE_MOST and r[0] <= ROUGH]:
            if any(s.sure and abs(s.x + s.w / 2 - x - self.looks[i].image.shape[1] * size / 2) < s.w / 2 and abs(s.y + s.h / 2 - y - self.looks[i].image.shape[0] * size / 2) < s.h / 2 for s in found):
                continue
            mx, my = x + (self.looks[i].left + self.looks[i].w / 2) * size, y + (self.looks[i].top + self.looks[i].h / 2) * size
            if any(i == j and abs(size / k - 1) < 0.12 and abs(mx - a) < near_ and abs(my - b) < near_ for j, k, a, b, near_ in tried):
                continue   # that place was held against it already, a little larger or smaller
            seen = self.hold(picture, i, size, x, y)
            if self.last is not None:
                tried.append((i, *self.last[1:], 0.25 * min(self.looks[i].w, self.looks[i].h) * self.last[1]))
            beside = seen is not None and seen.sure and 0.02 < min(abs(seen.size / z - 1) for z in self.sizes) < 0.13     # a size that is nearly one it has: the sharp picture says which
            if tries > 0 and (seen is None or not seen.sure or beside) and (better := self._sharply(sharp, i)) is not None:
                seen = better
            tries -= seen is None
            if seen is not None:
                found.append(seen)
        return found

    def _near(self) -> list[float]:
        return sorted({*self.sizes, *[z for z in SIZES if any(abs(z / s - 1) < 0.13 for s in self.sizes)]})

    def _sharply(self, sharp, i) -> Seen | None:
        """What was held last, but in the sharp picture: thin lines between two points of the usual one look different there each time."""
        if self.fine is None or sharp is None or i >= len(self.fine.looks) or self.last is None:
            return None
        _, k, x, y = self.last   # its middle
        look = self.fine.looks[i]
        for size in dict.fromkeys([*[z for z in self.sizes if abs(z / k - 1) < 0.09], k]):
            got = self.fine.hold(sharp, i, size, x * SHARP - (look.left + look.w / 2) * size, y * SHARP - (look.top + look.h / 2) * size, 2 * SHARP, KNOWN)
            if got is not None and _fits(look, got, LINES_FIT if look.lines else SHARP_FITS):
                return Seen(got.x / SHARP, got.y / SHARP, got.w / SHARP, got.h / SHARP, got.size, got.off, got.worst, got.patch, got.edge, True, i, got.like)
        return None

    def hold(self, picture, i, size, x, y, reach=None, steps=(0.055, 0.055, 0.02, 0.02)) -> Seen | None:
        """The thing held against that spot at full size, moved about a little and a little larger and smaller until it fits best."""
        look, best, last, before = self.looks[i], None, None, None
        self.last = None
        reach = reach if reach is not None else int(np.ceil(1.6 / self.shrink)) + 2
        for step in steps:
            around = size if best is None else best[1]
            if best is not None and step == last and around == before:
                continue
            if best is not None and best[0] > HOPELESS:
                return None
            last, before = step, around
            for k in dict.fromkeys((around, around * (1 - step), around * (1 + step))):
                k = round(k, 3)
                image, mask, *_ = look.at(k)
                h, w = mask.shape
                far = reach if best is None else 3
                cx, cy = (x, y) if best is None else (best[2] + (best[4] - w) / 2, best[3] + (best[5] - h) / 2)
                ax, ay = int(round(cx)) - far, int(round(cy)) - far
                bx, by = max(0, ax), max(0, ay)
                part = picture[by:min(picture.shape[0], ay + h + 2 * far + 1), bx:min(picture.shape[1], ax + w + 2 * far + 1)]
                if part.shape[0] < h or part.shape[1] < w:
                    continue
                for solid in (mask,) if (holes := look.may_at(k)) is None else (mask, mask & ~holes[1]):
                    off = cv2.matchTemplate(part, image, cv2.TM_SQDIFF, mask=solid)
                    low, _, (px, py), _ = cv2.minMaxLoc(off)
                    fit = self._fit(look, picture, k, bx + px, by + py)
                    low = _cost(*fit)
                    if best is None or low < best[0]:
                        best = (low, k, bx + px, by + py, w, h, _between(off, px, py))
                        self.last = low, k, bx + px + (look.left + look.w / 2) * k, by + py + (look.top + look.h / 2) * k
        if best is None:
            return None
        _, k, x, y, _, _, aside = best
        off, worst, patch, edge, like = self._fit(look, picture, k, x, y, aside)
        got = Seen(x + look.left * k, y + look.top * k, look.w * k, look.h * k, k, off, worst, patch, edge, False, i, like)
        if not _within(got, DOUBT):
            return None
        usual = any(abs(k / s - 1) < 0.09 for s in self.sizes)   # another size than so far: possible (a page made larger), but it has to fit better
        got.sure = _fits(look, got, SURE if usual else OTHER_SIZE)
        if got.sure and look.body is not None:
            h, w = look.at(k)[1].shape
            got.sure = not look.closed(cv2.resize(picture[y:y + h, x:x + w], look.mask.shape[::-1], interpolation=cv2.INTER_AREA if k > 1 else cv2.INTER_LINEAR))
        return got

    @staticmethod
    def _fit(look, picture, k, x, y, aside=None):
        h, w = look.at(k)[1].shape
        part, whole = picture[y:y + h, x:x + w], max(k, 1.0)
        if k > 1:  # it has more in it than was shown: made as small again
            part, k = cv2.resize(part, (look.mask.shape[1], look.mask.shape[0]), interpolation=cv2.INTER_AREA), 1.0
        image, _, least, most, core, rims, form = look.at(k)
        core = look.seen_through(part, core, rims, k)
        got = look.measure(part, image, least, most, core, rims, form, k)
        if aside is not None and FINE[0] < _cost(*got) < FINE[1]:   # it may lie between two points of the picture, as things that move or were scaled do
            seen = part
            for some in ((aside, (aside[0], 0.0), (0.0, aside[1])), [(x, y) for x in (-.35, 0.0, .35) for y in (-.35, 0.0, .35)]):
                for dx, dy in some:
                    if abs(dx) + abs(dy) > 0.1:
                        moved = cv2.warpAffine(part, np.float32([[1, 0, -dx / whole], [0, 1, -dy / whole]]), (part.shape[1], part.shape[0]), borderMode=cv2.BORDER_REPLICATE)
                        if _cost(*(now := look.measure(moved, image, least, most, core, rims, form, k))) < _cost(*got):
                            got, seen = now, moved
                if not FINE[0] < _cost(*got) < NEARLY:
                    break
            if not look.lines and FINE[0] < _cost(*got) < 2 * NEARLY:    # letters drawn half a point aside have other rims: with all of them softened that is gone, another letter isn't
                soft = lambda a: cv2.GaussianBlur(a, (3, 3), 0)
                now = look.measure(soft(seen), soft(image), *_range(soft(image)), core, rims, form, k)
                if _cost(*now) + SOFTENED < _cost(*got):
                    got = now[0] + SOFTENED / 2, *now[1:]
        shift = _through(look.ground, part, image, core, rims) if got[0] > 3 else None
        if got[0] > 3 and shift is None and look.drawn:
            shift = look.glassy(part, image, core, rims, k)
        if shift is not None:
            moved = lambda a: np.clip(a.astype(np.float32) + shift, 0, 255).astype(np.uint8)
            other = look.measure(part, moved(image), moved(least), moved(most), core, rims, form, k)
            if _cost(*other) + SEEN_THROUGH < _cost(*got):
                return other[0] + SEEN_THROUGH / 2, *other[1:]
        return got

    def still(self, picture, seen: Seen, reach=10, sharp=None) -> Seen | None:
        """The same thing where it was, or within a few points of it: asked right before it is pressed."""
        look = self.looks[seen.look]
        got = self.hold(picture, seen.look, seen.size, seen.x - look.left * seen.size, seen.y - look.top * seen.size, reach)
        if got is None or not got.sure:
            got = self._sharply(sharp, seen.look) or got
        return got if got is not None and self.judge(got, sharp) and not (self.nots is not None and self.other(picture, got, sharp)) else None

    def spot(self, seen: Seen) -> tuple[float, float]:
        """Where in it the click goes: where it was clicked when it was shown."""
        look = self.looks[seen.look]
        return seen.x + (look.px - look.left) * seen.size, seen.y + (look.py - look.top) * seen.size


def _in(s: Seen, area, shrink) -> bool:
    x, y = s.middle
    return area[0] <= x * shrink <= area[2] and area[1] <= y * shrink <= area[3]


def _between(off, x, y) -> tuple[float, float]:
    """How far beside that point the best place lies, by how the fit falls off to either side of it."""
    def along(line, i):
        if not 0 < i < len(line) - 1 or (bend := line[i - 1] - 2 * line[i] + line[i + 1]) <= 0:
            return 0.0
        return float(np.clip((line[i - 1] - line[i + 1]) / (2 * bend), -0.5, 0.5))
    return along(off[y], x), along(off[:, x], y)


def _apart(found: list[Seen]) -> list[Seen]:
    """One for each place, the best."""
    out = []
    for s in sorted(found, key=lambda s: (not s.sure, s.cost)):
        (x, y) = s.middle
        if not any(abs(x - o.middle[0]) < (s.w + o.w) / 3.2 and abs(y - o.middle[1]) < (s.h + o.h) / 3.2 for o in out):
            out.append(s)
    return out


def _joined(boxes: list[tuple]) -> list[tuple]:
    boxes = list(boxes)
    i = 0
    while i < len(boxes):
        a = boxes[i]
        for j in range(i + 1, len(boxes)):
            b = boxes[j]
            if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                boxes[i] = (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))
                del boxes[j]
                i = -1
                break
        i += 1
    return boxes


def words(one: dict) -> str:
    """What can be read on it, by the system's own reader on this Mac: a "Buy" drawn as a picture is as much a buy button as any."""
    import objc
    import Quartz as Q
    import Vision
    h, w = one["image"].shape[:2]
    more = max(1.0, min(6.0, 90 / h))      # what is small is read better enlarged
    big = cv2.copyMakeBorder(cv2.resize(one["image"], None, fx=more, fy=more, interpolation=cv2.INTER_CUBIC), 20, 20, 20, 20, cv2.BORDER_REPLICATE)
    data = cv2.cvtColor(big, cv2.COLOR_BGR2BGRA).tobytes()
    with objc.autorelease_pool():
        image = Q.CGImageCreate(big.shape[1], big.shape[0], 8, 32, big.shape[1] * 4, Q.CGColorSpaceCreateDeviceRGB(), Q.kCGImageAlphaNoneSkipFirst | Q.kCGBitmapByteOrder32Little,
                                Q.CGDataProviderCreateWithCFData(data), None, False, Q.kCGRenderingIntentDefault)
        ask = Vision.VNRecognizeTextRequest.alloc().init()
        ask.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        ok, error = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(image, None).performRequests_error_([ask], None)
        if not ok:
            raise RuntimeError(f"Vision: {error}")
        return " ".join(str(o.topCandidates_(1)[0].string()) for o in ask.results() or [])
