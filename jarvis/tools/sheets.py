"""Questions about the spreadsheet in front: "what's the total of the amount column?", "which month was highest?".

The open file (Excel, CSV, or a CSV in an editor) is read from disk with pandas, and the numbers are worked
out in code: totals, averages, highest and lowest rows, and totals per category and per month. The model only
picks the answer out of those, so the figures are exact. Unsaved changes in Excel aren't in the file yet.
Numbers (.numbers) files can't be read; export them as CSV or Excel.
"""

import re
from pathlib import Path

from jarvis.tools.registry import osascript, tool

MAX_GROUPS = 12        # categories listed per breakdown
MAX_CHARS = 6000       # what the model is given
SHEET_APPS = {"Microsoft Excel", "Numbers", "Code", "Visual Studio Code", "TextEdit", "Cursor"}
EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xlsm", ".xls"}


def _excel_path() -> Path | None:
    """Excel's own answer for the workbook in front (its window doesn't always share the file)."""
    try:
        out = osascript('tell application "Microsoft Excel" to get full name of active workbook', timeout=5)
    except Exception:
        return None
    path = Path(out.strip())
    return path if path.is_file() else None


def front_sheet() -> tuple[Path, str]:
    """(file, sheet name or "") of the spreadsheet in front."""
    from jarvis.tools import files
    app, doc, _ = files.front_document()
    path = files.file_from_url(doc)
    if (path is None or not path.is_file()) and app == "Microsoft Excel":
        path = _excel_path()
    if path is None or not path.is_file():
        raise LookupError(f"{app} is in front. Open the spreadsheet (Excel or CSV) and ask again.")
    if path.suffix.lower() == ".numbers":
        raise LookupError("I can't read Numbers files. Export it as Excel or CSV, then ask again.")
    if path.suffix.lower() not in EXTENSIONS:
        raise LookupError(f"{path.name} isn't a spreadsheet I can read.")
    sheet = ""
    if app == "Microsoft Excel":
        try:
            sheet = osascript('tell application "Microsoft Excel" to get name of active sheet', timeout=5).strip()
        except Exception:
            sheet = ""
    return path, sheet


def load(path: Path, sheet: str = ""):
    import pandas as pd
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        return pd.read_csv(path, sep="\t" if suffix == ".tsv" else None, engine="python")
    book = pd.read_excel(path, sheet_name=None)
    if sheet and sheet in book:
        return book[sheet]
    return next(iter(book.values()))


def _number(x) -> str:
    if x != x:  # NaN
        return "blank"
    return f"{x:,.2f}".rstrip("0").rstrip(".") if isinstance(x, float) else f"{x:,}"


def _texty(column) -> bool:
    import pandas as pd
    return column.dtype == object or pd.api.types.is_string_dtype(column)


def facts(df) -> str:
    """Everything the model needs to answer about the sheet, worked out here."""
    import pandas as pd
    df = df.dropna(how="all").dropna(axis=1, how="all")
    df.columns = [str(c).replace("\ufeff", "").strip() for c in df.columns]
    # Numbers stored as text ("₹1,200", "45%") count as numbers.
    for c in df.columns:
        if _texty(df[c]):
            cleaned = pd.to_numeric(df[c].astype(str).str.replace(r"[₹$€£,%\s]", "", regex=True), errors="coerce")
            if cleaned.notna().sum() >= max(1, 0.8 * df[c].notna().sum()):
                df[c] = cleaned
    numeric = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c])]
    dates = []
    for c in df.columns:
        if c in numeric:
            continue
        if pd.api.types.is_datetime64_any_dtype(df[c]):
            dates.append(c)
        elif _texty(df[c]) and re.search(r"date|day|month|time|when", c, re.I):
            parsed = pd.to_datetime(df[c], errors="coerce", dayfirst=True)
            if parsed.notna().sum() >= 0.8 * df[c].notna().sum():
                df[c] = parsed
                dates.append(c)
    categories = [c for c in df.columns if c not in numeric and c not in dates
                  and 1 < df[c].nunique() <= 40 and df[c].nunique() < len(df)]
    label = next((c for c in df.columns if c not in numeric and c not in dates and df[c].nunique() > 0.8 * len(df)), None)

    out = [f"{len(df)} rows. Columns: {', '.join(df.columns)}."]
    for c in numeric:
        s = df[c]
        top, low = s.idxmax(), s.idxmin()
        name = (lambda i: f" ({label}: {df.at[i, label]})" if label else f" (row {i + 2})")
        out.append(f"{c}: total {_number(s.sum())}, average {_number(s.mean())}, highest {_number(s.max())}"
                   f"{name(top)}, lowest {_number(s.min())}{name(low)}, {s.notna().sum()} filled.")
    for g in categories:
        for c in numeric[:3]:
            sums = df.groupby(g)[c].sum().sort_values(ascending=False).head(MAX_GROUPS)
            out.append(f"{c} by {g}: " + "; ".join(f"{k} {_number(v)}" for k, v in sums.items()) + ".")
        counts = df[g].value_counts().head(MAX_GROUPS)
        out.append(f"Rows per {g}: " + "; ".join(f"{k} {v}" for k, v in counts.items()) + ".")
    for d in dates:
        months = df[d].dt.to_period("M")
        for c in numeric[:3]:
            sums = df.groupby(months)[c].sum()
            out.append(f"{c} by month of {d}: " + "; ".join(f"{k.strftime('%B %Y')} {_number(v)}"
                                                           for k, v in sums.items()) + ".")
    return "\n".join(out)[:MAX_CHARS]


@tool("ask_sheet", "Answer a question about the spreadsheet open in front (Excel or CSV): totals, averages, "
                   "highest and lowest, per category or per month. For 'what's the total of the amount column', "
                   "'which month was highest'. The figures come worked out; answer from them.",
      {}, [], needs_accessibility=True)
def ask_sheet() -> str:
    path, sheet = front_sheet()
    df = load(path, sheet)
    if df.empty:
        return f"{path.name} looks empty."
    where = f"{path.name}" + (f", sheet {sheet}" if sheet else "")
    return (f"Figures worked out from {where} (exact; say the numbers as they are, don't recompute):\n{facts(df)}\n"
            "Answer the user's question in one or two short spoken sentences from these figures. If they don't "
            "cover it, say what you can tell from them.")
