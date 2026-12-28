"""The arithmetic of showing Jarvis a picture (jarvis/ui/show_me.py): where a pixel of the picture is on screen and the other way round,
moving and resizing the box, cutting it out with some surroundings, which picture belongs to which display. No AppKit, so all of it can be
tested without a window.

A box is (x, y, w, h) in whole pixels of the picture, origin top left. A fit is (scale, left, top): points to a pixel, and where the picture's
top left corner lies in the view (whose origin is top left as well).
"""

import math

MIN_SIDE = 4  # pixels; nothing smaller can be recognised or grabbed
MARGIN = 60  # points kept around a selection on screen, to tell the thing from its surroundings
REACH = 8  # points; this close to an edge of the box takes hold of it
MAX_SCALE = 8  # points to a pixel; a tiny picture is not blown up further than this


def fit(view, picture, zoom=1.0, centre=None):
    """The whole picture in the view, as large as it goes; zoomed in, with this pixel in the middle, and never past the picture's edges."""
    (vw, vh), (pw, ph) = view, picture
    scale = min(vw / pw, vh / ph, MAX_SCALE) * zoom
    cx, cy = centre or (pw / 2, ph / 2)

    def start(room, size, c):
        shown = size * scale
        return (room - shown) / 2 if shown <= room else min(0.0, max(room - shown, room / 2 - c * scale))
    return scale, start(vw, pw, cx), start(vh, ph, cy)


def to_picture(point, at, size):
    """The pixel position under a point of the view, kept inside the picture."""
    scale, left, top = at
    return min(max((point[0] - left) / scale, 0.0), size[0]), min(max((point[1] - top) / scale, 0.0), size[1])


def to_view(box, at):
    scale, left, top = at
    x, y, w, h = box
    return left + x * scale, top + y * scale, w * scale, h * scale


def box_between(a, b, size):
    """The box from one corner to the other, whichever way it was drawn, with every pixel it touches."""
    x0, y0 = math.floor(min(a[0], b[0])), math.floor(min(a[1], b[1]))
    x1, y1 = math.ceil(max(a[0], b[0])), math.ceil(max(a[1], b[1]))
    return clamp((x0, y0, x1 - x0, y1 - y0), size)


def clamp(box, size):
    """Inside the picture and not too small to see."""
    x, y, w, h = (round(v) for v in box)
    w, h = min(max(w, MIN_SIDE), size[0]), min(max(h, MIN_SIDE), size[1])
    return min(max(x, 0), size[0] - w), min(max(y, 0), size[1] - h), w, h


def move(box, dx, dy, size):
    return clamp((box[0] + round(dx), box[1] + round(dy), box[2], box[3]), size)


def resize(box, edges, dx, dy, size):
    """edges: "n", "se" and so on, those that go along. An edge stops at the picture's edge and just before the one opposite."""
    x0, y0, x1, y1 = box[0], box[1], box[0] + box[2], box[1] + box[3]
    dx, dy = round(dx), round(dy)
    if "w" in edges:
        x0 = min(max(x0 + dx, 0), x1 - MIN_SIDE)
    if "e" in edges:
        x1 = max(min(x1 + dx, size[0]), x0 + MIN_SIDE)
    if "n" in edges:
        y0 = min(max(y0 + dy, 0), y1 - MIN_SIDE)
    if "s" in edges:
        y1 = max(min(y1 + dy, size[1]), y0 + MIN_SIDE)
    return clamp((x0, y0, x1 - x0, y1 - y0), size)


def grip(point, shown):
    """What a press here takes hold of, given the box as shown in the view: edges to resize, "move", or None for outside.
    On a small box the edges are held mostly from outside, so that its middle can still be moved."""
    (px, py), (x, y, w, h) = point, shown
    if not (x - REACH <= px <= x + w + REACH and y - REACH <= py <= y + h + REACH):
        return None
    inx, iny = min(REACH, w / 4), min(REACH, h / 4)
    edges = ("n" if py <= y + iny else "s" if py >= y + h - iny else "") + ("w" if px <= x + inx else "e" if px >= x + w - inx else "")
    return edges or "move"


def handles(shown):
    """The eight places where the handles are drawn; on a small box only the corners."""
    x, y, w, h = shown
    small = min(w, h) < 4 * REACH
    return [(x + w * i / 2, y + h * j / 2) for j in range(3) for i in range(3) if (i, j) != (1, 1) and not (small and 1 in (i, j))]


def inside(point, box) -> bool:
    return box[0] <= point[0] <= box[0] + box[2] and box[1] <= point[1] <= box[1] + box[3]


def carry(point, old, new):
    """The marked point after its box changed: it goes along when the box is moved, and is dropped when the box no longer holds it."""
    if point is None or new is None:
        return point
    if old and tuple(old[2:]) == tuple(new[2:]):
        return point[0] + new[0] - old[0], point[1] + new[1] - old[1]
    return point if all(new[i] <= point[i] < new[i] + new[i + 2] for i in (0, 1)) else None


def cut(box, margin, size):
    """The box with its surroundings: (the part of the picture to keep, the box within that part)."""
    x, y, w, h = box
    left, top = max(0, x - margin), max(0, y - margin)
    right, bottom = min(size[0], x + w + margin), min(size[1], y + h + margin)
    return (left, top, right - left, bottom - top), (x - left, y - top, w, h)


def grown(box, by):
    x, y, w, h = box
    return x - by, y - by, w + 2 * by, h + 2 * by


def around(*boxes):
    """The box around all of them."""
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    return x0, y0, max(b[0] + b[2] for b in boxes) - x0, max(b[1] + b[3] for b in boxes) - y0


def lens_at(pointer, side, view, gap=18):
    """Where the magnifier goes: below and to the right of the pointer, or on the other side where that would be cut off."""
    return tuple(min(max(p + gap if p + gap + side <= room else p - gap - side, 0), max(0, room - side)) for p, room in zip(pointer, view))


def lens_part(centre, side, mag, size):
    """What the magnifier shows: (the part of the picture, where that goes within the lens). Beyond the picture's edge it stays empty."""
    half = side / mag / 2
    x0, y0 = max(0.0, centre[0] - half), max(0.0, centre[1] - half)
    x1, y1 = min(float(size[0]), centre[0] + half), min(float(size[1]), centre[1] + half)
    return (x0, y0, x1 - x0, y1 - y0), ((x0 - centre[0] + half) * mag, (y0 - centre[1] + half) * mag, (x1 - x0) * mag, (y1 - y0) * mag)


def display_at(point, frames) -> int:
    """Which display a point is on; the first when it is on none."""
    return next((i for i, (x, y, w, h) in enumerate(frames) if x <= point[0] < x + w and y <= point[1] < y + h), 0)


def pair(pictures, displays):
    """Which picture is of which display, as an index into pictures for each display. Both lists hold sizes in pixels. They come in the same
    order; where the sizes contradict that, the sizes decide."""
    if len(pictures) != len(displays):
        raise ValueError(f"{len(pictures)} pictures of {len(displays)} displays")
    if all(p == d for p, d in zip(pictures, displays)):
        return list(range(len(displays)))
    left, out = list(range(len(pictures))), []
    for size in displays:
        i = next((i for i in left if pictures[i] == size), None)
        if i is None:
            raise ValueError(f"no picture of the {size[0]} by {size[1]} display among {pictures}")
        left.remove(i)
        out.append(i)
    return out
