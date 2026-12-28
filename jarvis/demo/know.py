"""What a control is known by, so that it is the same one that is pressed next time and not just one that looks like it.

In this order: the identifier its developer gave it, its role and name, what stands around it ("Delete" in the row that says Alice) and what it lies
in. Only when those leave exactly one is it pressed. Nothing here falls back on the old place: two that can't be told apart, or the right row
gone, means Not, with the reason, and the caller waits and then asks.
"""

import re

from jarvis.demo.steps import ASK_RE, YOURS_RE

CONTROLS = {"AXButton", "AXLink", "AXMenuItem", "AXMenuBarItem", "AXMenuButton", "AXPopUpButton", "AXCheckBox", "AXRadioButton", "AXTab", "AXDisclosureTriangle", "AXTextField", "AXTextArea",
            "AXComboBox", "AXSearchField", "AXSlider", "AXIncrementor", "AXSwitch"}
SURFACES = {"AXWindow", "AXApplication", "AXScrollArea", "AXWebArea", "AXSplitGroup", "AXLayoutArea", "AXUnknown", ""}   # drawn on, or holding others: they say nothing about what was clicked

SHOW_VALUE = {"AXPopUpButton", "AXMenuButton", "AXComboBox"}   # their name is what is chosen in them, so it changes
ROLE_LIKE = {"AXButton", "AXLink", "AXMenuButton"}
TELLING = {"AXToolbar", "AXSheet", "AXDialog", "AXPopover", "AXTabGroup", "AXTable", "AXOutline", "AXList", "AXMenu", "AXMenuBar"}   # to lie in one of these says something; a plain group doesn't
TOGGLES = {"AXCheckBox", "AXRadioButton", "AXSwitch", "AXDisclosureTriangle"}
SAID = {"AXButton": "button", "AXMenuButton": "button", "AXLink": "link", "AXMenuItem": "menu item", "AXMenuBarItem": "menu", "AXPopUpButton": "menu", "AXCheckBox": "checkbox", "AXSwitch": "switch", "AXTab": "tab",
        "AXRadioButton": "option", "AXTextField": "field", "AXTextArea": "field", "AXSearchField": "field", "AXComboBox": "field"}
SIBLINGS, INSIDE = 60, 30            # most looked at around a control
GENERATED_RE = re.compile(r"_NS:|:r\w+:|\d{5,}|[0-9a-f]{8}-[0-9a-f]{4}|^[0-9a-f]{12,}$", re.I)   # identifiers made anew each time
OPPOSITE = [set(p.split()) for p in ("play pause", "start stop", "on off", "show hide", "connect disconnect", "mute unmute", "follow unfollow", "enable disable", "lock unlock", "expand collapse", "open close",
                                     "like unlike", "pin unpin", "check uncheck", "select deselect", "subscribe unsubscribe", "resume pause", "undo redo", "next previous", "next back", "add remove", "yes no", "ok cancel",
                                     "accept decline", "allow deny", "save cancel", "archive unarchive", "star unstar", "join leave", "record stop", "increase decrease", "up down", "left right")]
# A button that says one of these now, and didn't before, ends or undoes something: "Next" that became "Finish" is not the same button renamed.
ENDS_RE = re.compile(r"\b(?:finish|done|complete|end|close|quit|exit|leave|cancel|stop|abort|reset|clear|restart|replace|undo|revert|back|skip|save)\b", re.I)



def drawn(known: dict | None, w, h) -> bool:
    """What has the name is as good as the whole window (a game's canvas): the name says nothing about the thing in it that was clicked."""
    return not known or known["role"] not in CONTROLS and known["w"] * known["h"] > 0.25 * w * h


def plain(label: str) -> str:
    """The name without what changes about it: "Inbox (3)" and "inbox (12)", "Save…" and "Save"."""
    s = re.sub(r"\(\s*\d[\d,.]*\+?\s*\)|,?\s*\d+ (?:unread|new|items?|messages?|notifications?|selected)\b|\u2026|\.\.\.", " ", label.lower())
    return " ".join(re.sub(r"[^\w%&+#@$/-]+", " ", s).split())


def opposite(a: str, b: str) -> bool:
    x, y = set(plain(a).split()), set(plain(b).split())
    return any((p & x) and (p & y) and (p & x) != (p & y) for p in OPPOSITE)


def another(now: str, then: str) -> bool:
    """The new name means something else, or something that can't be taken back."""
    return opposite(now, then) or any({m.lower() for m in r.findall(now)} - {m.lower() for m in r.findall(then)} for r in (ASK_RE, YOURS_RE, ENDS_RE))


COUNT_RE = re.compile(r"\(\d+(?: ?(?:of|/) ?\d+)?\)|\b\d+ of \d+\b|[$\u20ac\u00a3\u20b9\u00a5] ?\d[\d,.]*|\d[\d,.]* ?[\u20ac\u20b9]")


def counted(a: str, b: str) -> bool:
    """One control whose name carries a count or a sum: "Next (2 of 9)", "Basket $4.50". Other numbers are names: "Invoice 101"."""
    x, y = plain(COUNT_RE.sub(" ", a)), plain(COUNT_RE.sub(" ", b))
    return a != b and x == y != "" and bool(COUNT_RE.search(a) or COUNT_RE.search(b)) and not (ASK_RE.search(a) or YOURS_RE.search(a))


def called(known: dict) -> str:
    """ "the Next button", for telling the user."""
    return f"the {known['label']} {SAID.get(known['role'], '')}".strip() if known["label"] else "what you clicked"


def steady(identifier: str) -> str:
    return "" if not identifier or GENERATED_RE.search(identifier) else identifier


def named(mac, pid, x, y) -> tuple:
    """(element, role, label) of what is at a point: the control it belongs to, else the nearest thing around it that has a name."""
    first = element = mac.at(pid, x, y)
    best, own = None, None
    for up in range(5):
        if element is None or (role := mac.role(element)) in SURFACES:
            break
        if label := mac.label(element):
            if role in CONTROLS:
                return element, role, label
            if best is None and (up == 0 or not _far_bigger(mac, element, first)):
                best = (element, role, label)
        elif role in CONTROLS and own is None:
            own = element
        element = mac.parent(element)
    if own is not None and (best is None or best[0] is first):  # an unnamed button with a text or a picture in it
        return own, mac.role(own), best[2] if best else ""
    return best or (first, mac.role(first) if first is not None else "", "")


def _far_bigger(mac, outer, inner) -> bool:
    a, b = mac.frame(outer), mac.frame(inner)
    return bool(a and b) and a[2] * a[3] > 6 * max(1, b[2] * b[3])


def _texts(mac, element, skip, most=INSIDE) -> list[str]:
    out, stack, seen = [], [element], 0
    while stack and seen < most:
        el = stack.pop()
        seen += 1
        if el != skip:
            if el != element and (t := mac.label(el)):
                out.append(plain(t) or t.lower())
            stack.extend(reversed(mac.children(el)[:INSIDE]))
    return out


def around(mac, element, role, label) -> list[str]:
    """What stands around it, the most telling first: the texts in its own row or card, then the names of what it lies in."""
    mine, me, names, near, up, below = plain(label), mac.frame(element), [], [], mac.parent(element), element
    for _ in range(8):
        if up is None or mac.role(up) in ("AXWindow", "AXApplication"):
            root = True
        else:
            root = False
        if up is None:
            break
        if not near:
            kids = mac.children(up)[:SIBLINGS]
            if len(kids) > 1:
                own = [k for k in kids if k == below or not _holds(mac, k, role, mine)]  # what stands in another one's place is said of that one
                if len(own) < len(kids) or root or len(kids) > 12 or mac.role(up) in SURFACES:
                    near = _beside(mac, own, below, me)
                else:
                    near = _texts(mac, up, element)
                near = [t for t in near if t != mine]
        if root:
            break
        if mac.role(up) not in SURFACES:
            names += [plain(t) for t in (mac.label(up),) if t] + [f"#{i}" for i in (steady(mac.identifier(up)),) if i]
        below, up = up, mac.parent(up)
    return list(dict.fromkeys(t for t in near + names if t and t != mine))[:16]


def _holds(mac, el, role, name) -> bool:
    """Another one of that name is this, or lies in it."""
    stack, seen = [el], 0
    while name and stack and seen < INSIDE:
        e = stack.pop()
        seen += 1
        if mac.role(e) == role and plain(mac.label(e)) == name:
            return True
        stack.extend(reversed(mac.children(e)[:INSIDE]))
    return False


def farther(mac, element, role, label) -> list[str]:
    """All that is said in the largest thing it lies in alone, without another one of its name: the heading of its day, of its section."""
    out, name, up, below = [], plain(label), mac.parent(element), element
    for _ in range(8):
        if up is None or mac.role(up) in ("AXWindow", "AXApplication"):
            break
        kids = [k for k in mac.children(up)[:SIBLINGS] if k != below]
        if any(_holds(mac, k, role, name) for k in kids):
            break
        out += [t for k in kids for t in _texts(mac, k, None)] + [t for k in kids if (t := plain(mac.label(k)))] + [t for t in (plain(mac.label(up)),) if t]
        below, up = up, mac.parent(up)
    return list(dict.fromkeys(t for t in out if t != name))[:24]


def _said(mac, element, known) -> list[str]:
    """What stands around it, looked at as far as it had to be to tell the one shown from the others."""
    return around(mac, element, known["role"], known["label"]) + (farther(mac, element, known["role"], known["label"]) if known.get("far") else [])


def holders(mac, element) -> list[list[str]]:
    """The nearest three things it lies in, inside to outside: [role, name]."""
    out, up = [], mac.parent(element)
    for _ in range(10):
        if up is None or len(out) == 3 or (role := mac.role(up)) in ("AXWindow", "AXApplication"):
            break
        if role not in ("AXUnknown", ""):
            out.append([role, mac.label(up) or (f"#{i}" if (i := steady(mac.identifier(up))) else "")])
        up = mac.parent(up)
    return out


def _beside(mac, kids, me, box) -> list[str]:
    """In one long list of controls: the texts on its line, else the one right above it."""
    if not box:
        return []
    line, above = [], []
    for k in kids:
        if k == me or not (b := mac.frame(k)):
            continue
        middle = b[1] + b[3] / 2
        if box[1] <= middle <= box[1] + box[3] or b[1] <= box[1] + box[3] / 2 <= b[1] + b[3]:
            line.append((b[0], k))
        elif b[1] < box[1] and box[1] - (b[1] + b[3]) < 60 and b[0] < box[0] + box[2] and box[0] < b[0] + b[2]:
            above.append((box[1] - b[1], k))
    text = lambda k: [plain(t) or t.lower() for t in (mac.label(k),) if t] or _texts(mac, k, None, 8)
    own = [t for x, k in sorted(line, key=lambda p: (p[0] > box[0], abs(p[0] - box[0]))) for t in text(k) if mac.role(k) not in CONTROLS or mac.role(k) in ("AXCheckBox",)]
    return own or [t for _, k in sorted(above, key=lambda p: p[0])[:2] for t in text(k)]


def mark(mac, element, role, label, others) -> dict:
    """What is kept of it when it is shown. others: the ones just like it in that window, itself among them, or None when there was no time to look."""
    out = {}
    if i := steady(mac.identifier(element)):
        out["id"] = i
    if near := around(mac, element, role, label):
        out["near"] = near
    if lies := holders(mac, element):
        out["in"] = lies
    if others is not None:
        out["twins"] = len(others)
        if len(others) > 1 and element in others:
            out["nth"] = others.index(element)
            said = set()
            for o in others[:40]:
                if o != element:
                    said |= set(around(mac, o, role, label))
            out["own"] = [t for t in near if t not in said]
            if not out["own"] and label:
                for o in others[:40]:
                    if o != element:
                        said |= set(farther(mac, o, role, label))
                if own := [t for t in farther(mac, element, role, label) if t not in said]:
                    out["own"], out["far"] = own[:8], True
    return out


def alike(mac, elements, known) -> list:
    """Those with its role and name; with its role, no name and its size when it has none."""
    name, role = known["label"], known["role"]
    of_role = [e for e in elements if mac.role(e) == role]
    if not name:
        return [e for e in of_role if not _name(mac, e) and _size(mac.frame(e), known)]
    return [e for e in of_role if _name(mac, e) == name] or [e for e in of_role if plain(_name(mac, e)) == plain(name) != ""] or \
        ([e for e in elements if mac.role(e) in ROLE_LIKE and _name(mac, e) == name] if role in ROLE_LIKE else [])


def _name(mac, element) -> str:
    """Its name as named() gives it: a button without one is called by the text in it."""
    if label := mac.label(element):
        return label
    if mac.role(element) in CONTROLS:
        return next((t for k in mac.children(element)[:4] if (t := mac.label(k))), "")
    return ""


def _size(box, known) -> bool:
    return bool(box) and abs(box[2] - known["w"]) <= max(3, known["w"] * .15) and abs(box[3] - known["h"]) <= max(3, known["h"] * .15)


def fits(mac, element, known) -> bool:
    """What stands around this one is what stood around the one shown."""
    own = known.get("own")
    want = known.get("near") or []
    if own is None and not want:
        return True
    return _share(own or want, _said(mac, element, known)) >= .5 if (own or want) else False


def _share(want, have) -> float:
    """How much of it is there. The first text is the one that says which it is (the name in a row); without it nearly all the others must be."""
    if not want:
        return 0.0
    got = sum(t in have for t in want) / len(want)
    return got if want[0] in have or got >= .67 and len(want) > 2 else 0.0


class Not(Exception):
    """None can be told to be it; the words say why."""


def which(mac, elements, known):
    """The one element that is it."""
    name = called(known)
    same = alike(mac, elements, known)
    if i := known.get("id"):
        by_id = [e for e in elements if steady(mac.identifier(e)) == i]
        if len(by_id) == 1:
            e = by_id[0]
            if e in same or not known["label"]:
                if mac.role(e) == known["role"] or e in same:
                    return e
            elif not same and mac.role(e) == known["role"]:
                now = _name(mac, e)
                if another(now, known["label"]):
                    raise Not(f"{name[0].upper() + name[1:]} says {now} now.")
                return e
        elif not by_id and not known["label"]:
            same = [e for e in same if not steady(mac.identifier(e))]  # a picture without a name that says it is something else
        elif len(by_id) > 1 and (both := [e for e in same if e in by_id]):
            same = both
    if not same and known["role"] in SHOW_VALUE and known.get("near"):
        same = [e for e in elements if mac.role(e) == known["role"] and fits(mac, e, known)]
        if len(same) == 1:
            return same[0]
        raise Not(f"I can't find {name}.")
    if not same and len(now := [e for e in elements if mac.role(e) == known["role"] and counted(_name(mac, e), known["label"])]) == 1:
        return now[0]
    if not same:
        return _renamed(mac, elements, known)
    twins, own, near = known.get("twins"), known.get("own"), known.get("near") or []
    if len(same) == 1 and (twins in (None, 1)):
        if not known["label"] and near and not fits(mac, same[0], known):
            raise Not("What you clicked isn't where it was, and nothing there tells me which it is.")
        return same[0]
    several = f"There's more than one {name.removeprefix('the ')}, and I can't tell which."
    if own is not None and not own:  # nothing told them apart then either: their order does, as long as there are as many
        have = [around(mac, e, known["role"], known["label"]) for e in same]
        if len(same) == twins and known["label"]:
            return same[known["nth"]]
        # some of them may have gone into a place of their own meanwhile
        same = [e for e, h in zip(same, have) if near and _share(near, h) >= .99] if near else []
        if len(same) == 1:
            return same[0]
        raise Not(several)
    want = own or near
    scored = sorted(((_share(want, _said(mac, e, known)), n) for n, e in enumerate(same)), reverse=True)
    if not want or scored[0][0] < .5:
        if not own and twins == 1 and (e := _inside(mac, same, known)) is not None:
            return e
        raise Not(f"I can't find {name} next to {want[0]}." if want and not want[0].startswith("#") and (own or len(same) == 1) else several)
    if len(scored) > 1 and scored[0][0] - scored[1][0] < .2:
        if twins == 1 and (e := _inside(mac, [same[n] for s, n in scored if scored[0][0] - s < .2], known)) is not None:
            return e
        raise Not(several)
    return same[scored[0][1]]


def _inside(mac, same, known):
    """There was one when it was shown and there are more now: the one lying in the same toolbar, sheet or list, when the others don't."""
    where = lambda lies: [l for l in lies if l[0] in TELLING]
    if not (want := where(known.get("in") or [])):
        return None
    fit = [e for e in same if where(holders(mac, e)) == want]
    return fit[0] if len(fit) == 1 else None


def _renamed(mac, elements, known):
    """None has its name. One is taken for it only when everything else agrees: the same kind, in the same holders, all the same neighbours, no other
    like that, and a name that is the old one with something added or left out. "Save" that became "Close" has all of it but the last."""
    name, near = called(known), known.get("near") or []
    gone = Not(f"{name[0].upper() + name[1:]} hasn't appeared.")
    if not known["label"] or len(near) < 2:
        raise gone
    then = set(plain(known["label"]).split())
    fit = [e for e in elements if mac.role(e) == known["role"] and (n := plain(_name(mac, e))) and n not in near and _share(near, around(mac, e, known["role"], _name(mac, e))) >= .99 and
           holders(mac, e) == known.get("in", [])]
    if len(fit) != 1:
        raise gone
    now = _name(mac, fit[0])
    words = set(plain(now).split())
    if another(now, known["label"]) or not then or not (words <= then or then <= words):
        raise Not(f"{name[0].upper() + name[1:]} isn't there. In its place there's {now}.")
    return fit[0]
