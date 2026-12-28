"""What is typed when it changes from round to round: the rows of a file, a list, the clipboard or an open table; which column goes where; and what
was entered already, so that nothing is entered twice.

Everything stays on this Mac, and only what the user points at is read. The values are never printed: a row is spoken of by its number, and the
ledger (one small file per routine and source, under data/routines/progress) knows rows only by a fingerprint.
"""

import csv
import hashlib
import io
import json
import os
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

KINDS = {".csv", ".tsv", ".txt", ".xlsx", ".xlsm"}
FOLDERS = [Path.home() / f for f in ("Desktop", "Documents", "Downloads")]   # where a file spoken of by name is looked for
ROWS_MOST, BYTES_MOST = 5000, 20_000_000
TYPE_SHARE = 0.7        # so many of a column's values must be numbers for the others to be called wrong
SOURCE_RE = re.compile(r"\b(?:clipboard|i(?:'ve| have)? (?:just )?copied|spread ?sheet|csv|tsv|excel|xlsx|(?:text )?file|table|list|column)\b|\.(?:csv|tsv|txt|xlsx)\b", re.I)


class Which(Exception):
    """It can't be told which source is meant, or it can't be read; the words say so."""


@dataclass
class Table:
    name: str                       # as it is spoken of
    id: str                         # the same for the same source next time, whatever is in it by then
    rows: list[list[str]] = field(default_factory=list)
    head: list[str] = field(default_factory=list)   # the names of the columns, when the first row is that

    def number(self, i: int) -> str:
        return f"row {i + 1}"  # as a spreadsheet counts them, the heading included

    def column(self, c: int) -> str:
        return self.head[c] if c < len(self.head) and self.head[c] else f"column {c + 1}"


# ---- finding and reading it ------------------------------------------------------------------------------------------------
def find(said: str, mac, away=(), whole: str = "") -> dict:
    """What they point at, as something that can be kept: {"kind", "path" or "text"}. away: windows that aren't it (the one being filled in).
    whole: the sentence it was said in, which may name the tab where these words left it out."""
    s = re.sub(r"\s+dot\s+(csv|tsv|txt|xlsx)\b", r".\1", said.strip(), flags=re.I)
    path = Path(s).expanduser()
    if s[:1] in "/~" and path.is_file():
        return {"kind": "file", "path": str(path)}
    if re.search(r"\bclipboard\b|\bcopied\b", s, re.I):
        return {"kind": "clipboard"}
    words = set(re.findall(r"[a-z0-9]+", s.lower()))
    named = []
    for folder in FOLDERS:
        for f in sorted(folder.iterdir()) if folder.is_dir() else ():
            stem = set(re.findall(r"[a-z0-9]+", re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f.stem).lower()))
            if f.suffix.lower() in KINDS and stem and stem <= words and (f".{f.suffix[1:]}".lower() in s.lower() or not re.search(r"\.(?:csv|tsv|txt|xlsx)\b", s, re.I)):
                named.append((len(stem), f))
    if named:
        best = [f for n, f in named if n == max(named)[0]]
        if len(best) > 1:
            raise Which(f"There's {' and '.join(f'{f.name} in {f.parent.name}' for f in best[:3])}. Which one?")
        return {"kind": "file", "path": str(best[0]), **(_tab(best[0], s) or _tab(best[0], whole, False))}
    if m := re.search(r"([\w-]+\.(?:csv|tsv|txt|xlsx))\b", s, re.I):
        raise Which(f"I can't find {m[1]} on your Desktop, in Documents or in Downloads.")
    if len(items(s)) > 1:
        return {"kind": "list", "text": s}
    if re.search(r"\b(?:open|front|spread ?sheet|table|sheet|window|this|that|file)\b", s, re.I):
        opened(mac, away)  # says so now when there is none
        return {"kind": "open"}
    raise Which("Where do the values come from? Name the file, copy them, or tell me the list.")


def _tab(path: Path, said: str, must: bool = True) -> dict:
    """The tab of a workbook they named: "the price tab in my budget workbook"."""
    if path.suffix.lower() not in (".xlsx", ".xlsm") or not (m := re.search(r"\b(?:tab|worksheet|sheet)\b(?: (?:called|named))?", said, re.I)):
        return {}
    names, words = _tabs(path), f" {plain(said)} "
    told = [n for n in names if plain(n) and f" {plain(n)} " in words]
    if len(told) == 1:
        return {"tab": told[0]}
    if must and (told or m[0].lower().startswith("tab") and len(names) > 1):
        raise Which(f"Which tab of {path.name}: {' or '.join((told or names)[:4])}?")
    return {}


def named(said: str, table: Table) -> str:
    """The one column they named by its heading: "the column that says phone"."""
    if not re.search(r"\bcolumns?\b|\bhead(?:ed|ing)\b", said, re.I):
        return ""
    told = [h for h in table.head if plain(h) and f" {plain(h)} " in f" {plain(said)} "]
    longest = max(told, key=len, default="")
    return longest if all(plain(h) in plain(longest) for h in told) else ""


_NEXT = r"^(?:(?:and|then|after that|(?:the )?(?:first|second|third|next|last|final) (?:round|go|time)|(?:once|one)(?= for\b))\s+)*(?:for\s+)?"


def items(said: str) -> list[str]:
    """A list as it was said or written: "apples, pears and plums", "apples, then pears", "one for Ann, one for Ben"."""
    text = said.rsplit(":", 1)[-1] if ":" in said else re.sub(r"^[^,;\n]*?\b(?:list|values?|names?|items?|for|with|type|are)\b(?: (?:of|are|is|these|this|with|for))*\W+(?=.*(?:,|\band\b|\n))", "", said, count=1, flags=re.I | re.S)
    parts = [p.strip(" .\t\r") for p in re.split(r"[,;\n]", text)]
    if parts and (last := re.fullmatch(r"(?:and )?(.*?)(?: and (.+))?", parts[-1], re.I)):
        parts[-1:] = [p for p in last.groups() if p]
    if len(parts) > 1:
        parts = [re.sub(_NEXT, "", p, flags=re.I) for p in parts]
    return [p for p in parts if p]


def opened(mac, away=()):
    """The file an open window shows, else the window's own table, from the front one back: (path or None, rows or None, name)."""
    for w in mac.windows():
        if w["layer"] != 0 or w["id"] in away or (window := mac.ax_window(w["pid"], w["id"])) is None:
            continue
        url = mac.get(window, "AXDocument")
        if isinstance(url, str) and url.startswith("file://"):
            from urllib.parse import unquote, urlparse
            path = Path(unquote(urlparse(url).path))
            if path.suffix.lower() in KINDS:
                return path, None, path.name
        if rows := _on_screen(mac, window):
            return None, rows, f"the table in {w['app']}"
    raise Which("I don't see an open table I can read. Name the file, or copy the rows and say from the clipboard.")


def _on_screen(mac, window) -> list[list[str]]:
    stack, end = [window], time.monotonic() + 3
    while stack and time.monotonic() < end:
        el = stack.pop()
        if mac.role(el) in ("AXTable", "AXOutline") and len(rows := mac.rows(el)) > 1:
            out = []
            for r in rows[:ROWS_MOST]:
                if time.monotonic() > end:
                    raise Which("That table is too slow to read from its window. Export it, or copy the rows.")
                out.append([_cell(mac, c) for c in mac.children(r)])
            return out
        stack.extend(reversed(mac.children(el)[:200]))
    return []


def _cell(mac, el) -> str:
    return reads(mac, el) or mac.label(el) or next((t for k in mac.children(el)[:4] if (t := reads(mac, k) or mac.label(k))), "")


def read(source: dict, mac=None, away=()) -> Table:
    kind = source["kind"]
    if kind == "open":
        path, rows, name = opened(mac, away)
        if path is None:
            return _table(name, f"open:{name}", rows)
        source = {"kind": "file", "path": str(path)}
    if source["kind"] == "file":
        path = Path(source["path"])
        try:
            if path.stat().st_size > BYTES_MOST:
                raise Which(f"{path.name} is too big for this.")
            rows = _xlsx(path, source.get("tab")) if path.suffix.lower() in (".xlsx", ".xlsm") else _delimited(_text(path), path.suffix.lower())
        except FileNotFoundError as e:
            raise Which(f"{path.name} isn't there any more.") from e
        except PermissionError as e:
            raise Which(f"I'm not allowed to read {path.name}.") from e
        tab = source.get("tab")
        return _table(f"{path.name}, {tab}" if tab else path.name, f"file:{path}" + (f"#{tab}" if tab else ""), rows)
    if kind == "clipboard":
        text = _clipboard()
        if not text.strip():
            raise Which("There's no text on the clipboard.")
        lines = text.strip().splitlines()
        if len(lines) == 1 and "\t" not in text:
            rows = [[x] for x in items(text)]
        else:
            commas = {line.count(",") for line in lines}
            rows = _delimited(text, ".csv" if "\t" not in text and len(commas) == 1 and commas != {0} else ".txt")
        return _table("the clipboard", "clipboard", rows)
    return _table("your list", "list", [[x] for x in items(source["text"])])


def _clipboard() -> str:
    from AppKit import NSPasteboard
    return str(NSPasteboard.generalPasteboard().stringForType_("public.utf8-plain-text") or "")


def _text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", "replace")  # what Excel on Windows writes


def _delimited(text: str, suffix: str) -> list[list[str]]:
    if suffix == ".txt" and "\t" not in text:
        return [[line] for line in text.splitlines()]
    by = "\t" if suffix in (".tsv", ".txt") else max(",;\t|", key=lambda d: text.split("\n", 1)[0].count(d))
    return list(csv.reader(io.StringIO(text), delimiter=by))


def _book(path: Path):
    import zipfile

    from openpyxl import load_workbook
    try:
        return load_workbook(path, read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError) as e:
        raise Which(f"I can't read {path.name}.") from e


def _tabs(path: Path) -> list[str]:
    book = _book(path)
    try:
        return list(book.sheetnames)
    finally:
        book.close()


def _xlsx(path: Path, tab: str | None = None) -> list[list[str]]:
    book = _book(path)
    try:
        if tab and tab not in book.sheetnames:
            raise Which(f"{path.name} has no tab called {tab} any more.")
        return [["" if c is None else _plain(c) for c in row] for row in (book[tab] if tab else book.active).iter_rows(values_only=True)]
    finally:
        book.close()


def _plain(c) -> str:
    if isinstance(c, datetime):
        return c.strftime("%Y-%m-%d" if (c.hour, c.minute, c.second) == (0, 0, 0) else "%Y-%m-%d %H:%M")
    return str(int(c)) if isinstance(c, float) and c.is_integer() else str(c)


def _table(name: str, id: str, rows: list[list[str]]) -> Table:
    if len(rows) > ROWS_MOST:
        raise Which(f"{name[0].upper() + name[1:]} has {len(rows)} rows, and {ROWS_MOST} is the most I do.")
    rows = [[c.strip() for c in r] for r in rows]
    if not any(any(r) for r in rows):
        raise Which(f"There's nothing in {name}.")
    wide = max(len(r) for r in rows)
    rows = [r + [""] * (wide - len(r)) for r in rows]
    first = rows[0]
    head = first if wide > 1 and len(rows) > 1 and all(first) and len(set(first)) == wide and all(kind(c) == "text" for c in first) else []
    return Table(name, id, rows, head)


# ---- one value ---------------------------------------------------------------------------------------------------------------
NUMBER_RE = re.compile(r"([$\u20ac\u00a3\u20b9\u00a5]?\s?)([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)(\s?[%\u20ac$\u00a3\u20b9]?)")
MAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", re.I)
DATEISH_RE = re.compile(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{2,4}|(?:\d{1,2} )?[a-z]{3,9}\.? (?:\d{1,2},? )?\d{4}", re.I)
DATES = list(dict.fromkeys(f for g in ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%d-%m-%Y", "%d/%m/%y", "%m/%d/%y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y", "%B %d %Y") for f in (g, g.replace("%d", "%-d").replace("%m", "%-m"))))


def date(text: str, form: str) -> datetime | None:
    """Only when it is written just like that: "1/2/2026" isn't "01/02/2026"."""
    try:
        d = datetime.strptime(text, form.replace("%-", "%"))
    except ValueError:
        return None
    return d if d.year > 1900 and d.strftime(form) == text else None


def _number(text: str) -> tuple | None:
    m = NUMBER_RE.fullmatch(text)
    return (Decimal(m[2].replace(",", "")), m[1], m[2], m[3]) if m else None


def kind(text: str) -> str:
    return "number" if _number(text) else "e-mail address" if MAIL_RE.fullmatch(text) else "date" if DATEISH_RE.fullmatch(text) and any(date(text, f) for f in DATES) else "text"


def ways(cell: str, typed: str) -> list[list]:
    """How what was typed comes from what the row says: as it is, in capitals, a number or a date written another way."""
    if not cell or not typed:
        return []
    out = [[w] for w, f in _CASES.items() if f(cell) == typed]
    if not out and (a := _number(cell)) and (b := _number(typed)) and a[0] == b[0]:
        out.append(["number", len(b[2].partition(".")[2]), "," in b[2], b[1], b[3]])
    if not out and DATEISH_RE.fullmatch(cell) and DATEISH_RE.fullmatch(typed):
        out += [["date", f, g] for f in DATES if (d := date(cell, f)) for g in DATES if d.strftime(g) == typed]
    return out


_CASES = {"as it is": lambda c: c, "small letters": str.lower, "capitals": str.upper, "names": str.title}


def turn(cell: str, way: list) -> str:
    """The value as it is to be typed. One that can't be written that way comes as it is."""
    if way[0] in _CASES:
        return _CASES[way[0]](cell)
    if way[0] == "number" and (n := _number(cell)):
        places = max(way[1], len(f"{n[0]:f}".rstrip("0").partition(".")[2]) if "." in f"{n[0]:f}" else 0)  # never rounded
        return f"{way[3]}{n[0]:{',' if way[2] else ''}.{places}f}{way[4]}"
    if way[0] == "date" and (d := date(cell, way[1])):
        return d.strftime(way[2])
    return cell


def landed(before: str, after: str, typed: str) -> bool:
    """The field says what it said, with just that put in (or put in the place of a part of it)."""
    same = lambda s: s.translate(_CURLY)
    before, after, typed = same(before), same(after), same(typed)
    start, end, kept = _common(before, after), _common(before[::-1], after[::-1]), len(after) - len(typed)
    return kept <= len(before) and any(after.startswith(typed, i) for i in range(max(0, kept - end), min(start, kept) + 1))


_CURLY = str.maketrans({"\u2019": "'", "\u2018": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u00a0": " "})


def _common(a: str, b: str) -> int:
    return next((i for i, (x, y) in enumerate(zip(a, b)) if x != y), min(len(a), len(b)))


def reads(mac, element) -> str | None:
    """What stands in a field; None when it doesn't say (or is private)."""
    if element is None:
        return None
    label, text = mac.label(element), mac.text(element)
    return None if text == label else text[len(label) + 1:]


# ---- a value that goes on by itself --------------------------------------------------------------------------------------------
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
_MONTHS = "january february march april may june july august september october november december".split()
ROUND = [_DAYS, [d[:3] for d in _DAYS], _MONTHS, [m[:3] for m in _MONTHS]]


def sure(values: list[str]) -> bool:
    """Two values are enough to see it go on: neighbours in the week, or one more on a number too long to be a coincidence. 7 and 8 may just be amounts."""
    if any(v.lower() in names for names in ROUND for v in values):
        return True
    numbers = [re.search(r"(\d+)\D*$", v) for v in values]
    return all(m and (len(m[1]) > 2 or m.start(1) > 0 and len(m[1]) > 1) for m in numbers) and {int(b[1]) - int(a[1]) for a, b in zip(numbers, numbers[1:])} == {1}


def going_on(values: list[str]):
    """i -> the i-th value after the last, for 1, 2, 3 or INV-007, INV-008 or dates a day, a week or a month apart; None when it isn't that."""
    if len(values) < 2 or len(set(values)) == 1:
        return None
    for names in ROUND:
        at = [names.index(v.lower()) if v.lower() in names else -1 for v in values]
        steps = {(b - a) % len(names) for a, b in zip(at, at[1:])}
        if -1 not in at and len(steps) == 1:
            by = steps.pop()
            like = str.upper if values[-1].isupper() and len(values[-1]) > 1 else str.title if values[-1][0].isupper() else str
            return lambda i: like(names[(at[-1] + by * i) % len(names)])
    if all(re.fullmatch(r"[A-Z]|[a-z]", v) for v in values) and len(steps := {ord(b) - ord(a) for a, b in zip(values, values[1:])}) == 1:
        by, end = steps.pop(), "Z" if values[-1].isupper() else "z"
        return lambda i: chr(n) if (n := ord(values[-1]) + by * i) <= ord(end) and n >= ord(end) - 25 else None
    parts = [re.fullmatch(r"(.*?)(-?\d+)", v) if re.fullmatch(r"-?\d+", v) else re.fullmatch(r"(.*?)(\d+)(\D*)", v) for v in values]
    dated = next((f for f in DATES if all(DATEISH_RE.fullmatch(v) and date(v, f) for v in values)), None)
    if dated:
        at = [date(v, dated) for v in values]
        months = [d.year * 12 + d.month - 1 for d in at]
        steps = {b - a for a, b in zip(months, months[1:])}
        if len(steps) == 1 and 0 not in steps and len({d.day for d in at}) == 1 and at[0].day <= 28:
            by = steps.pop()
            return lambda i: at[-1].replace(year=(m := months[-1] + by * i) // 12, month=m % 12 + 1).strftime(dated)
        gaps = {b - a for a, b in zip(at, at[1:])}
        step = gaps.pop()
        return (lambda i: (at[-1] + step * i).strftime(dated)) if not gaps else None
    if all(re.fullmatch(r"-?\d+\.\d+", v) for v in values):
        numbers = [Decimal(v) for v in values]
        steps = {b - a for a, b in zip(numbers, numbers[1:])}
        if len(steps) != 1:
            return None
        by = steps.pop()
        return lambda i: str(numbers[-1] + by * i)
    if not all(parts) or len({(m[1], m[3] if m.re.groups > 2 else "") for m in parts}) != 1:
        return None
    numbers = [int(m[2]) for m in parts]
    steps = {b - a for a, b in zip(numbers, numbers[1:])}
    if len(steps) != 1:
        return None
    by, last = steps.pop(), parts[-1]
    wide = len(last[2]) if any(m[2].startswith("0") and len(m[2]) > 1 for m in parts) else 0
    return lambda i: f"{last[1]}{str(numbers[-1] + by * i).zfill(wide)}{last[3] if last.re.groups > 2 else ''}"


# ---- which column goes where -----------------------------------------------------------------------------------------------------
@dataclass
class Fit:
    columns: dict = field(default_factory=dict)   # what is typed -> [column, way]
    first: int = 0                                # the first row still to be done
    shown: list = field(default_factory=list)     # the rows the user did themselves
    ask: str = ""                                 # what has to be asked about
    among: list = field(default_factory=list)     # the columns it may be


def fit(table: Table, typed: dict[str, dict], known: dict | None = None) -> Fit:
    """typed: {key: {"texts": what was typed at that place each time, "label": the field's name}}. known: {key: column name, number or "same"},
    from an answer or an earlier time."""
    rows, n = table.rows, max((len(t["texts"]) for t in typed.values()), default=0)
    known = dict(known or {})
    out = Fit()
    varies = {key for key, t in typed.items() if len(set(t["texts"])) > 1}
    # One value that happens to stand somewhere doesn't make a row the one that was typed.
    need = sum(_known(known[key], table) != -1 for key in typed) if typed and all(key in known for key in typed) else (len(varies or typed) + 1) // 2
    hits = lambda r, k: {key: found for key, t in typed.items() if (found := [[c, w] for c, cell in enumerate(rows[r]) for w in ways(cell, t["texts"][k])])}
    per = [{r: h for r in range(len(rows)) if (h := hits(r, k))} for k in range(n)]
    for k, found in enumerate(per):
        most = max((len(h) for h in found.values()), default=0)
        fits = [r for r, h in found.items() if len(h) == most and most >= need]
        out.shown.append(next((r for r in fits if not out.shown or out.shown[-1] is None or r > out.shown[-1]), None))
    there = bool(out.shown) and None not in out.shown
    if there and 0 in out.shown:
        table.head = []
    heads = [plain(h) for h in table.head]
    for key, t in typed.items():
        if key in known and (c := _known(known[key], table)) is not None:
            if c >= 0:
                ways_ = [w for k, r in enumerate(out.shown) if there for w in ways(rows[r][c], t["texts"][k])] if there else []
                out.columns[key] = [c, known[key][1] if isinstance(known[key], list) else ways_[0] if ways_ else ["as it is"]]
            continue
        by_name = [i for i, h in enumerate(heads) if h and h == plain(t["label"])]
        if there:
            may = [f for f in per[0][out.shown[0]].get(key, []) if all(f in per[k][r].get(key, []) for k, r in enumerate(out.shown))]
            cols = list(dict.fromkeys(c for c, _ in may))
            if len(cols) > 1 and (named := [c for c in cols if c in by_name]):
                cols = named
            rest = rows[max(out.shown) + 1:]
            if len(cols) > 1 and all(len({r[c] for c in cols}) == 1 for r in rest):
                cols = cols[:1]
            if len(cols) == 1:
                # The same each time so far, and the column happens to say so too: which of the two it is shows only where they part.
                if n > 1 and key not in varies and not by_name and any(turn(r[cols[0]], way := next(w for c, w in may if c == cols[0])) != t["texts"][0] for r in rest if any(r)):
                    out.ask, out.among = out.ask or key, out.among or cols
                    continue
                out.columns[key] = next(f for f in may if f[0] == cols[0])
                continue
            if not cols and n > 1 and key not in varies:
                continue  # typed the same in every showing, and not in the rows: it stays as it is
            out.ask, out.among = out.ask or key, out.among or cols
        elif len(by_name) == 1:
            out.columns[key] = [by_name[0], ["as it is"]]
        elif len(rows[0]) == 1 and len(varies or typed) == 1:
            if key in (varies or typed):
                out.columns[key] = [0, ["as it is"]]
        elif n < 2 or key in varies:
            out.ask = out.ask or key
    out.first = max(out.shown) + 1 if there else 1 if table.head else 0
    if not there:
        out.shown = []
    return out


def plain(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", s.lower()))


def _known(what, table: Table) -> int | None:
    """The column's number now, -1 for "the same each time", None when this table has none like it."""
    if isinstance(what, list):
        what = what[0]
    if what == "same":
        return -1
    if isinstance(what, int):
        return what if what < len(table.rows[0]) else None
    heads = [plain(h) for h in table.head]
    return heads.index(plain(what)) if plain(what) in heads else None


def wrong(table: Table, rows: list[int], columns: dict) -> dict[int, str]:
    """{row: what is the matter with it}, for the columns that are used."""
    out: dict[int, str] = {}
    for c in dict.fromkeys(c for c, _ in columns.values()):
        there = [table.rows[r][c] for r in range(1 if table.head else 0, len(table.rows)) if table.rows[r][c]]
        most, n = Counter(kind(v) for v in there).most_common(1)[0] if there else ("text", 0)
        expected = most if n >= TYPE_SHARE * len(there) else "text"
        needed = len(there) >= 0.5 * sum(any(r) for r in table.rows[1 if table.head else 0:])   # a column mostly left empty may be left empty
        for r in rows:
            v = table.rows[r][c]
            if not v and needed:
                out.setdefault(r, f"has no {table.column(c)}" if table.head else f"has nothing in {table.column(c)}")
            elif "\n" in v or "\t" in v:
                out.setdefault(r, f"has more than one line in {table.column(c)}")
            elif v and expected != "text" and kind(v) != expected:
                out.setdefault(r, f"has something else than {'an' if expected[0] == 'e' else 'a'} {expected} in {table.column(c)}")
    return out


# ---- what was entered already --------------------------------------------------------------------------------------------------------
def mark_of(values) -> str:
    return hashlib.blake2s(json.dumps(list(values)).encode(), digest_size=10).hexdigest()


def mark(path: Path, **what):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, (json.dumps({**what, "at": round(time.time(), 1)}) + "\n").encode())
    finally:
        os.close(fd)


class Ledger:
    """One line for each thing that happened to a row, added at the moment it did: also a player that dies leaves the truth behind."""

    def __init__(self, folder: Path, routine: str, table: Table):
        self.folder, self.routine, self.table = folder, routine, table
        self.path = folder / f"{routine}-{mark_of([table.id])[:8]}.jsonl"
        self.content = mark_of(sum(table.rows, []))
        self.lines = _lines(self.path)
        starts = [i for i, x in enumerate(self.lines) if x["s"] == "over again"]
        self.lines = self.lines[starts[-1]:] if starts else self.lines
        opened = [x for x in self.lines if x["s"] == "open"]
        self.changed = bool(opened) and opened[-1]["content"] != self.content
        self.done = {x["r"] for x in self.lines if x["s"] in ("done", "left", "shown")}
        self.typed = {x["v"] for x in self.lines if x["s"] == "done"}
        self.last = max((x["at"] for x in self.lines if x["s"] == "done"), default=0.0)
        self.half = _half(self.lines)                 # {"r", "in": [events], "stop": event or None, "steps"} of a row that was begun and not finished


def _lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:  # cut off in the middle by a crash
            continue
    return out


def _half(lines: list[dict]) -> dict | None:
    begun = None
    for x in lines:
        if x["s"] == "open":
            steps = x.get("steps")
        elif x["s"] == "begun":
            begun = {"r": x["r"], "v": x["v"], "in": [], "stop": None, "steps": steps}
        elif begun and x["s"] == "in":
            begun["in"].append(x["i"])
        elif begun and x["s"] == "stop":
            begun["stop"] = x["i"]
        elif begun and x["s"] in ("done", "left") and x["r"] == begun["r"]:
            begun = None
    return begun


def rows_done(folder: Path, routine: str) -> int:
    """By this routine from any source: so many rows of the app are filled in."""
    return sum(x["s"] in ("done", "left") for f in folder.glob(f"{routine}-*.jsonl") for x in _lines(f)) if folder.is_dir() else 0


def unfinished(folder: Path) -> list[str]:
    """The routines whose last run stopped before its rows were through within the last day, the latest first."""
    out = []
    for f in folder.glob("*.jsonl") if folder.is_dir() else ():
        lines = _lines(f)
        opened = [i for i, x in enumerate(lines) if x["s"] == "open"]
        if opened and time.time() - f.stat().st_mtime < 86400 and sum(x["s"] in ("done", "left") for x in lines[opened[-1]:]) < lines[opened[-1]]["rows"]:
            out.append((f.stat().st_mtime, f.stem.rsplit("-", 1)[0]))
    return [r for _, r in sorted(out, reverse=True)]


def forget(folder: Path, routine: str):
    for f in folder.glob(f"{routine}-*.jsonl") if folder.is_dir() else ():
        f.unlink()
