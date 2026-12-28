"""Arithmetic done in code. The model writes the sum as an expression; the exact answer is worked out
here and spoken as-is, so a long sum can't be got wrong in the model's head, and a money question
("550 km at 8 rupees a km") isn't sent to a 10-second web search that finds nothing.
"""

import ast
import math
import operator
import re

from jarvis.tools.registry import tool

_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
           ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_FUNCTIONS = {"sqrt": math.sqrt, "round": round, "abs": abs, "min": min, "max": max, "log10": math.log10,
              "ceil": math.ceil, "floor": math.floor}
MAX_EXPONENT = 100  # 10**100000 would hang Jarvis while it works out every digit
UNITS = {"rupees": "rupees", "dollars": "dollars", "km": "kilometres", "litres": "litres", "kg": "kilos",
         "percent": "percent", "minutes": "minutes", "hours": "hours", "days": "days", "none": ""}
_SPOKEN_OPS = {"+": "plus", "-": "minus", "*": "times", "/": "divided by", "**": "to the power of"}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise ValueError("That power is too big to work out.")
        return _BINARY[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCTIONS \
            and not node.keywords:
        return _FUNCTIONS[node.func.id](*(_eval(a) for a in node.args))
    raise ValueError(f"I can't work out {ast.unparse(node)!r}: only numbers and + - * / ** ( ) are allowed.")


def evaluate(expression: str) -> float:
    # People and the model write 1,49,900 and 15%; the % means "per cent" when it follows a number.
    cleaned = expression.replace(",", "").replace("×", "*").replace("÷", "/").replace("^", "**").replace("%", "/100")
    try:
        tree = ast.parse(cleaned, mode="eval")
    except SyntaxError as e:
        raise ValueError(f"I couldn't read the sum {expression!r}.") from e
    try:
        return _eval(tree)
    except ZeroDivisionError as e:
        raise ValueError("That divides by zero.") from e


# One of these in the unit the sentence starts from, as metres, grams or litres.
_SIZES = {"length": {"mm": .001, "millimetre": .001, "cm": .01, "centimetre": .01, "m": 1, "metre": 1, "km": 1000, "kilometre": 1000, "inch": .0254, "inche": .0254, "foot": .3048, "feet": .3048, "ft": .3048, "yard": .9144, "mile": 1609.344},
          "weight": {"mg": .001, "milligram": .001, "g": 1, "gram": 1, "kg": 1000, "kilo": 1000, "kilogram": 1000, "tonne": 1e6, "ounce": 28.349523125, "oz": 28.349523125, "pound": 453.59237, "lb": 453.59237},
          "volume": {"ml": .001, "millilitre": .001, "l": 1, "litre": 1, "cup": .24, "gallon": 3.785411784, "pint": .473176473},
          "time": {"second": 1, "minute": 60, "hour": 3600, "day": 86400, "week": 604800}}
_CONVERT_RE = re.compile(r"^\s*(?P<n>[\d.,]+|an?|one)?\s*\*?\s*(?P<a>[a-z]+)\s+(?:to|in|into|as)\s+(?P<b>[a-z]+)\s*$", re.I)


def convert(expression: str) -> tuple[float, str] | None:
    """(how many, of what) for "1 pound to grams", which is no sum; None when it isn't such a question."""
    m = _CONVERT_RE.match(expression)
    if not m:
        return None
    a, b = (re.sub(r"meter", "metre", re.sub(r"liter", "litre", w.lower())) for w in (m["a"], m["b"]))
    one = lambda w, sizes: sizes.get(w) or sizes.get(w.removesuffix("s"))
    for sizes in _SIZES.values():
        if one(a, sizes) and one(b, sizes):
            return float((m["n"] or "1").replace(",", "")) * one(a, sizes) / one(b, sizes) if (m["n"] or "1")[0].isdigit() else one(a, sizes) / one(b, sizes), b
    return None


_A = r"(?P<a>[a-z]+)"
_HOW_MANY_RE = re.compile(r"^\W*(?:(?:so|and|okay|jarvis)[\s,]+)*how (?:many|much is) (?P<b>[a-z]+) (?:are |is )?(?:there )?(?:in|to|make) (?P<n>[\d.,]+|an?|one)? ?" + _A + r"\W*$", re.I)
_TURN_RE = re.compile(r"^\W*(?:what(?:'s| is)|convert|how much is|turn) (?P<n>[\d.,]+|an?|one) ?" + _A + r" (?:to|in|into|as) (?P<b>[a-z]+)\W*$", re.I)


def asked(said: str) -> str | None:
    """ "How many feet in a mile?" -> "a mile to feet", for calculate. From memory the model said yards (2026-12-20)."""
    m = _HOW_MANY_RE.match(said) or _TURN_RE.match(said)
    expression = m and f"{m['n'] or 'one'} {m['a']} to {m['b']}"
    return expression if m and convert(expression) else None


_NUM = r"\d[\d,]*(?:\.\d+)?"
_SUM_RE = re.compile(rf"^\W*(?:(?:so|and|okay|jarvis)[\s,]+)*(?:what(?:'s| is)|how much is|calculate|work out)?\s*(?P<a>{_NUM})\s*"
                     rf"(?P<op>(?:%|percent|per cent) of|times|x|×|multiplied by|divided by|plus|minus)\s*(?P<b>{_NUM})\W*$", re.I)
_OPS = {"times": "*", "x": "*", "×": "*", "multiplied by": "*", "divided by": "/", "plus": "+", "minus": "-"}


def plain_sum(said: str) -> dict | None:
    """ "What's 15% of 2400?" -> what calculate needs. The whole sentence is one sum of two numbers, so there is nothing for the model to
    work out; writing the call took it a second (2026-12-21)."""
    if not (m := _SUM_RE.match(said)):
        return None
    a, b, op = m["a"].replace(",", ""), m["b"].replace(",", ""), " ".join(m["op"].lower().split())
    if op == "divided by" and not float(b):
        return None
    if op.endswith("of"):
        return {"expression": f"{a}/100*{b}", "what": f"{m['a']}% of {m['b']}"}
    return {"expression": f"{a}{_OPS[op]}{b}"}


def _say_small(value: float) -> str:
    """ "0" for a millimetre in miles would be wrong."""
    return say_number(value) if value >= 0.1 or not value else f"{value:.{2 - math.floor(math.log10(value))}f}".rstrip("0")


def say_number(value: float) -> str:
    """4400.0 -> "4,400"; 13.888 -> "13.89"; the voice turns 1,49,900 into "1 lakh 49 thousand 900"."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("That sum has no finite answer.")
    rounded = round(value, 2)
    if rounded == int(rounded):
        return f"{int(rounded):,}"
    return f"{rounded:,.2f}".rstrip("0").rstrip(".")


def _say_expression(expression: str) -> str:
    """ "550*8" -> "550 times 8", for when the model gave no description."""
    text = " ".join(expression.replace("**", " ** ").replace("*", " * ").replace("/", " / ")
                    .replace("+", " + ").replace(" - ", " - ").split())
    text = text.replace("* *", "**")
    return " ".join(_SPOKEN_OPS.get(part, part) for part in text.split())


@tool("calculate", "Work out arithmetic exactly: money, distances, costs per km, percentages, splitting a bill, "
                   "savings. Always use this for any sum instead of doing it yourself or searching the web. "
                   "expression: the sum in Python syntax using the numbers exactly as the user said them, e.g. "
                   "600*(13.89-2); for a range give both ends, e.g. 500*8 to 600*8. "
                   "what: what the answer is, in a few words, e.g. 'your saving over 550 km'. "
                   "unit: what the answer is counted in.",
      {"expression": {"type": "string"}, "what": {"type": "string"},
       # A list: left free, the model wrote "GST amount" and "per person" as units.
       "unit": {"type": "string", "enum": list(UNITS)}},
      ["expression"], direct=True)
def calculate(expression: str, what: str = "", unit: str = "") -> str:
    if found := convert(expression):
        m = _CONVERT_RE.match(expression)
        return f"{(m['n'] or 'One').capitalize()} {m['a']} is {_say_small(found[0])} {found[1]}."
    # "500*8 to 600*8": both ends of a range the user gave ("500 to 600 km").
    ends = [e for e in expression.split(" to ") if e.strip()]
    if not 1 <= len(ends) <= 2:
        raise ValueError(f"I couldn't read the sum {expression!r}.")
    answer = " to ".join(say_number(evaluate(e)) for e in ends)
    # The list is a strong hint, not a guarantee: "rupees per km" still arrives now and then.
    unit = UNITS.get((unit.strip().lower().split() or [""])[0], "")
    subject = what.strip().rstrip(".") or _say_expression(expression)
    subject = subject[0].upper() + subject[1:]
    return f"{subject} is {answer}{' ' + unit if unit else ''}."


# ---- every quantity said, at its size, is in the sum ----------------------------------------------------------------------------------
# "One million divided by 25.6 thousand" was worked out as 1000000/25.6, twice, the second time when the user said it was wrong
# (2026-12-20). The model writes the sum; code holds it to the numbers the user said.
_WORD_NUMS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
                                         "seventeen eighteen nineteen".split())}
_WORD_NUMS.update({w: 10 * n for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)})
_SCALES = {"hundred": 100, "thousand": 1e3, "k": 1e3, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "million": 1e6, "mn": 1e6,
           "crore": 1e7, "crores": 1e7, "cr": 1e7, "billion": 1e9, "bn": 1e9, "dozen": 12}
_TOKEN_RE = re.compile(r"\d[\d,]*(?:\.\d+)?|[a-z]+(?:-[a-z]+)?|%", re.I)


def quantities(said: str) -> list[tuple[float, bool, bool]]:
    """(value, had a size word, is a percentage) for each quantity said: "25.6 thousand" 25600, "two and a half lakh" 250000,
    "half a million" 500000, "1.5 crore" 15000000."""
    tokens = [t.lower() for t in _TOKEN_RE.findall(said.replace("\u2019", "'"))]
    out, i = [], 0
    while i < len(tokens):
        t, value, sized = tokens[i], None, False
        if t == "half" and i + 2 < len(tokens) and tokens[i + 1] in ("a", "an") and tokens[i + 2] in _SCALES:
            value, sized, i = 0.5 * _SCALES[tokens[i + 2]], True, i + 3
        elif t in ("a", "an") and i + 1 < len(tokens) and tokens[i + 1] in _SCALES and tokens[i + 1] not in ("k", "cr", "mn", "bn"):
            value, sized, i = _SCALES[tokens[i + 1]], True, i + 2
        elif t[0].isdigit() or t in _WORD_NUMS or "-" in t and all(p in _WORD_NUMS for p in t.split("-")):
            value = float(t.replace(",", "")) if t[0].isdigit() else sum(_WORD_NUMS[p] for p in t.split("-"))
            i += 1
            while i < len(tokens) and (tokens[i] in _WORD_NUMS and not t[0].isdigit() and value >= 20 and _WORD_NUMS[tokens[i]] < 10):
                value, i = value + _WORD_NUMS[tokens[i]], i + 1  # "twenty five"
            if tokens[i:i + 3] == ["and", "a", "half"]:
                value, i = value + 0.5, i + 3
            while i < len(tokens) and tokens[i] in _SCALES:
                value, sized, i = value * _SCALES[tokens[i]], True, i + 1
                if tokens[i:i + 3] == ["and", "a", "half"] and value:
                    value, i = value * 1.5 if value == _SCALES[tokens[i - 1]] else value, i + 3
        else:
            i += 1
            continue
        percent = i < len(tokens) and tokens[i] in ("%", "percent") or tokens[i:i + 2] == ["per", "cent"]
        out.append((value, sized, percent))
    return out


def _values(expression: str) -> list[float]:
    """The value of every part of the sum."""
    try:
        tree = ast.parse(expression.replace("^", "**").replace(",", ""), mode="eval")
    except SyntaxError:
        return []
    found = []
    for node in ast.walk(tree):
        try:
            found.append(float(_eval(node)))
        except Exception:
            pass
    return found


def lost(said: str, expression: str) -> str | None:
    """A quantity the user said that the sum leaves out or has at another size, said for the model; None when all are there. Only a
    quantity with a size word, or one whose digits stand in the sum at another size, counts: a date or a name with a number isn't a sum."""
    have = _values(expression)
    near = lambda a, b: abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    digits = lambda v: re.sub(r"[^1-9]", "", f"{v:.10g}".split("e")[0])
    for value, sized, percent in quantities(said):
        if any(near(value, h) or percent and near(value / 100, h) for h in have):
            continue
        if sized or any(digits(h) == digits(value) for h in have if h):
            return f"the user said {value:,.10g}{'%' if percent else ''}, and the sum doesn't have that number at that size"
    return None


def repaired(said: str, expression: str) -> str | None:
    """The sum with each number put back at the size it was said, when the model dropped only the size word (25.6 for "25.6 thousand"):
    the same digits stand in the sum, so code can tell which. None when it can't be told, or nothing is lost."""
    if not lost(said, expression):
        return None
    digits = lambda v: re.sub(r"[^1-9]", "", f"{v:.10g}".split("e")[0])
    fixed = expression
    for value, sized, percent in quantities(said):
        if not sized or any(abs(value - h) <= 1e-9 * max(1, value) for h in _values(fixed)):
            continue
        same = [m for m in re.finditer(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", fixed) if float(m[0]) and digits(float(m[0])) == digits(value)]
        if len(same) != 1:
            return None  # two numbers it could be: not guessed
        fixed = fixed[:same[0].start()] + f"{value:.10g}" + fixed[same[0].end():]
    return None if lost(said, fixed) else fixed
