"""Big numbers and rupee amounts said the Indian way, just before they're spoken.

The voice reads "1,49,900" and "2,500,000" in millions or digit by digit; here they become "1 lakh 49 thousand
900" and "25 lakh". Only the spoken text changes: screens, logs and the model see the numbers as written.

A plain run of digits (no commas) is left alone unless it's a money amount, since "122001" is more often a
PIN code or an OTP than a price, and a 10-digit run is a phone number.
"""

import re

LAKH, CRORE = 100_000, 10_000_000
_CURRENCY_BEFORE = r"(?:₹|rs\.?|inr|\$|usd)"
_CURRENCY_AFTER = r"(?:rupees?|inr|rs\b|dollars?|usd)"
# 1,49,900 (Indian groups) or 2,500,000 (Western groups), with optional decimals.
_GROUPED = r"\d{1,3}(?:,\d{2})*,\d{3}|\d{1,3}(?:,\d{3})+"
NUMBER_RE = re.compile(
    rf"(?P<cur>{_CURRENCY_BEFORE}\s?)?(?P<num>{_GROUPED}|\d+)(?P<dec>\.\d+)?"
    rf"(?P<scale> (?:thousand|lakh|crore|million|billion)s?\b)?(?P<after>\s?{_CURRENCY_AFTER})?(?![\d,]*\d)", re.I)
_RUPEE_WORD = {"₹": "rupees", "rs": "rupees", "rs.": "rupees", "inr": "rupees", "$": "dollars", "usd": "dollars"}


def indian(n: int) -> str:
    """149900 -> "1 lakh 49 thousand 900"; 25000000 -> "2 crore 50 lakh"."""
    if n >= CRORE:
        crores, rest = divmod(n, CRORE)
        # Above 99 crore the crores themselves are said the Indian way: "1 lakh 20 thousand crore".
        head = f"{indian(crores) if crores >= LAKH else crores} crore"
        return f"{head} {indian(rest)}" if rest else head
    if n >= LAKH:
        lakhs, rest = divmod(n, LAKH)
        return f"{lakhs} lakh {indian(rest)}" if rest else f"{lakhs} lakh"
    if n >= 1000:
        thousands, rest = divmod(n, 1000)
        return f"{thousands} thousand {rest}" if rest else f"{thousands} thousand"
    return str(n)


# "1:02 PM": the colon reached the voice as a sound of its own ("one, then zero two PM"), 2026-12-18.
TIME_RE = re.compile(r"\b(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?::[0-5]\d)?(?!\d)(?P<ampm>\s?[AaPp]\.?[Mm]\b)?")
# "+91 70110 73152" and 10-digit runs were read as "seventy thousand one hundred ten": said digit by digit.
PHONE_RE = re.compile(r"(?<![\d,.])(?:\+\d{1,3}[\s-]?)?(?:\d[\s-]?){9,12}\d(?![\d,]|\.\d)")
MONTHS = {"jan": "January", "feb": "February", "mar": "March", "apr": "April", "jun": "June", "jul": "July",
          "aug": "August", "sep": "September", "sept": "September", "oct": "October", "nov": "November",
          "dec": "December"}
# "Dec 18" was said "deck 18"; only before or after a day number, so "Mar" in a name is left alone.
MONTH_RE = re.compile(r"\b(?P<mon>" + "|".join(MONTHS) + r")\.?(?=\s+\d{1,2}\b)|(?<=\b\d\s)(?P<mon2>"
                      + "|".join(MONTHS) + r")\b|(?<=\b\d\d\s)(?P<mon3>" + "|".join(MONTHS) + r")\b", re.I)
# "5 km" was spelled out ("K A M").
UNITS = {"km": "kilometres", "kms": "kilometres", "kmph": "kilometres an hour", "km/h": "kilometres an hour",
         "kg": "kilos", "kgs": "kilos", "mb": "megabytes", "gb": "gigabytes", "tb": "terabytes", "ms": "milliseconds",
         "mins": "minutes", "hrs": "hours", "sec": "seconds", "secs": "seconds", "cm": "centimetres",
         "mm": "millimetres", "ml": "millilitres"}
UNIT_RE = re.compile(r"(?<=\d)\s?(?P<u>" + "|".join(sorted(map(re.escape, UNITS), key=len, reverse=True)) +
                     r")(?![\w/])", re.I)
_SUB_UNIT = {"rupees": "paise", "dollars": "cents"}


def _time(m: re.Match) -> str:
    hour, minute = int(m["h"]), m["m"]
    ampm = (" " + m["ampm"].replace(".", "").strip().upper()) if m["ampm"] else ""
    if minute == "00":
        return f"{hour}{ampm}" if ampm else f"{hour} o'clock"
    return f"{hour} {'oh ' + minute[1] if minute[0] == '0' else minute}{ampm}"


def _phone(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m[0])
    lead = "plus " if m[0].startswith("+") else ""
    # Spoken in the groups it was written in, so it's easy to follow: "7 0 1 1 0, 7 3 1 5 2".
    groups = [g for g in re.split(r"[\s-]+", m[0].lstrip("+")) if g]
    return lead + ", ".join(" ".join(g) for g in groups) if len(groups) > 1 else lead + " ".join(digits)


def _say(m: re.Match) -> str:
    raw, money = m["num"], bool(m["cur"] or m["after"])
    value = int(raw.replace(",", ""))
    grouped = "," in raw
    if not (grouped or money) or (not grouped and len(raw) >= 10):
        return m[0]  # a PIN code, OTP, year or phone number
    words = indian(value) if value >= LAKH else f"{value:,}" if grouped else raw
    if value >= LAKH and m["dec"] and m["dec"][1] >= "5":
        words = indian(value + 1)  # paise and fractions of a lakh are noise when spoken
    words += m["scale"] or ""  # "₹12,000 crore" -> "12 thousand crore rupees"
    if m["cur"]:
        unit = _RUPEE_WORD.get(m["cur"].strip().lower(), "")
    elif m["after"]:
        after = m["after"].strip().lower()
        unit = "rupees" if after in ("inr", "rs") else after
    else:
        unit = ""
    if value < LAKH and m["dec"]:
        if money and unit in _SUB_UNIT and not m["scale"]:
            # "1,235.10 rupees" was "one thousand ... thirty five point one": "1,235 rupees 10 paise".
            cents = int((m["dec"][1:] + "0")[:2])
            return f"{words} {unit}" + (f" {cents} {_SUB_UNIT[unit]}" if cents else "")
        words += m["dec"]
    return f"{words} {unit}".strip() if unit else words


def for_speech(text: str) -> str:
    text = TIME_RE.sub(_time, text)
    text = PHONE_RE.sub(_phone, text)
    text = UNIT_RE.sub(lambda m: " " + UNITS[m["u"].lower()], text)
    text = MONTH_RE.sub(lambda m: MONTHS[(m["mon"] or m["mon2"] or m["mon3"]).lower()], text)
    return NUMBER_RE.sub(_say, text)
