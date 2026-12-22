"""Parsing of amounts, dates and identifiers as they appear in business documents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

SYMBOLS = {"£": "GBP", "€": "EUR", "$": "USD", "¥": "JPY", "₹": "INR", "₩": "KRW"}
ISO_CODES = {
    "GBP", "EUR", "USD", "JPY", "INR", "CHF", "AUD", "CAD", "NZD", "SEK", "NOK", "DKK", "PLN", "CZK",
    "ZAR", "SGD", "HKD", "CNY", "KRW", "AED", "BRL", "MXN",
}  # fmt: skip
EMAIL = re.compile(r"[\w.+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
URL = re.compile(r"\b(?:https?://|www\.)[^\s<>\"')]+", re.I)
PHONE = re.compile(r"(?<![\w/.-])\+?\(?\d[\d ()\-.]{7,17}\d(?![\w/-])")
UK_POSTCODE = re.compile(r"\b([A-Z]{1,2}\d[A-Z\d]?)\s*(\d[A-Z]{2})\b", re.I)
VAT = re.compile(
    r"\b(GB\s?\d{3}\s?\d{4}\s?\d{2}(?:\s?\d{3})?|(?:DE|FR|IE|NL|ES|IT|BE|AT|PL|SE|DK|FI|PT)\s?[A-Z0-9]{8,12})\b"
)
IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,7}\s?[A-Z0-9]{0,4})\b")
COMPANY = re.compile(
    r"\b([A-Z][\w&'’.-]*(?: (?:[A-Z&][\w&'’.-]*|of|and|the)){0,6} "
    r"(?:Ltd|Limited|LLP|PLC|plc|Inc|LLC|Corp|Corporation|GmbH|AG|SA|BV|Co)\b\.?)"
)
_NUMBER = r"\d{1,3}(?:[,.\s'’]\d{3})+(?:[.,]\d{1,4})?|\d+(?:[.,]\d{1,4})?"
AMOUNT = re.compile(
    rf"(?P<neg>\(|-|−)?\s*(?P<pre>[£€$¥₹₩]|\b(?:{'|'.join(sorted(ISO_CODES))})\b)?\s*(?P<neg2>-|−)?"
    rf"(?P<num>{_NUMBER})\s*(?P<post>[£€¥₹₩]|\b(?:{'|'.join(sorted(ISO_CODES))})\b)?(?P<close>\))?"
)
_MONTHS = {
    m: i + 1
    for i, names in enumerate(
        ["jan january", "feb february", "mar march", "apr april", "may", "jun june", "jul july", "aug august",
         "sep sept september", "oct october", "nov november", "dec december"]
    )
    for m in names.split()
}  # fmt: skip
_DATE_ISO = re.compile(r"\b(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})\b")
_DATE_NUM = re.compile(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b")
_DATE_DMY = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?[\s-]+(?:of\s+)?([A-Za-z]{3,9})\.?,?[\s-]+(\d{4})\b")
_DATE_MDY = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


@dataclass(frozen=True)
class Money:
    amount: Decimal
    currency: str | None


@dataclass(frozen=True)
class ParsedDate:
    value: date
    #: True for forms like 03/04/2026, where day-first and month-first readings both exist.
    ambiguous: bool = False


def parse_number(text: str) -> Decimal | None:
    """Read ``1,234.50``, ``1.234,50``, ``1 234,50`` and ``(99.00)``."""
    s = text.strip()
    negative = s.startswith(("(", "-", "−"))
    s = re.sub(r"[^\d.,]", "", s)
    if not re.search(r"\d", s):
        return None
    last_dot, last_comma = s.rfind("."), s.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        decimal, group = (".", ",") if last_dot > last_comma else (",", ".")
        s = s.replace(group, "").replace(decimal, ".")
    elif last_comma >= 0:
        tail = len(s) - last_comma - 1
        s = s.replace(",", "") if tail == 3 or s.count(",") > 1 else s.replace(",", ".")
    elif s.count(".") > 1:
        s = s.replace(".", "")
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -value if negative else value


def parse_money(text: str) -> Money | None:
    for m in AMOUNT.finditer(text):
        number = parse_number(m["num"])
        if number is None:
            continue
        symbol = m["pre"] or m["post"]
        if m["neg"] or m["neg2"]:
            number = -abs(number)
        return Money(number, SYMBOLS.get(symbol, symbol) if symbol else None)
    return None


def detect_currency(text: str) -> tuple[str | None, float]:
    counts: dict[str, int] = {}
    for symbol, code in SYMBOLS.items():
        counts[code] = counts.get(code, 0) + text.count(symbol)
    for code in re.findall(r"\b[A-Z]{3}\b", text):
        if code in ISO_CODES:
            counts[code] = counts.get(code, 0) + 2
    counts = {k: v for k, v in counts.items() if v}
    if not counts:
        return None, 0.0
    best = max(counts, key=lambda k: counts[k])
    return best, 0.97 if len(counts) == 1 else round(0.9 * counts[best] / sum(counts.values()), 2)


def _make_date(y: int, m: int, d: int) -> date | None:
    if y < 100:
        y += 2000 if y < 70 else 1900
    try:
        return date(y, m, d)
    except ValueError:
        return None


def find_dates(text: str, *, day_first: bool = True) -> list[ParsedDate]:
    found: list[tuple[int, ParsedDate]] = []
    for m in _DATE_ISO.finditer(text):
        if d := _make_date(int(m[1]), int(m[2]), int(m[3])):
            found.append((m.start(), ParsedDate(d)))
    for m in _DATE_NUM.finditer(text):
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        day, month = (a, b) if day_first else (b, a)
        if month > 12 >= day:
            day, month = month, day
        if d := _make_date(y, month, day):
            found.append((m.start(), ParsedDate(d, ambiguous=a <= 12 and b <= 12 and a != b)))
    for m in _DATE_DMY.finditer(text):
        if (mon := _MONTHS.get(m[2].lower())) and (d := _make_date(int(m[3]), mon, int(m[1]))):
            found.append((m.start(), ParsedDate(d)))
    for m in _DATE_MDY.finditer(text):
        if (mon := _MONTHS.get(m[1].lower())) and (d := _make_date(int(m[3]), mon, int(m[2]))):
            found.append((m.start(), ParsedDate(d)))
    return [p for _, p in sorted(found, key=lambda t: t[0])]


def parse_date(value: Any, *, day_first: bool = True) -> ParsedDate | None:
    if isinstance(value, datetime):
        return ParsedDate(value.date())
    if isinstance(value, date):
        return ParsedDate(value)
    dates = find_dates(str(value), day_first=day_first)
    return dates[0] if dates else None


def find_entities(text: str) -> dict[str, list[str]]:
    def uniq(items: list[str]) -> list[str]:
        return list(dict.fromkeys(i.strip() for i in items if i.strip()))[:50]

    return {
        "emails": uniq(EMAIL.findall(text)),
        "phones": uniq([m.group() for m in PHONE.finditer(text) if 9 <= len(re.sub(r"\D", "", m.group())) <= 15]),
        "urls": uniq(URL.findall(text)),
        "organisations": uniq(COMPANY.findall(text)),
        "vat_numbers": uniq(VAT.findall(text)),
        "postcodes": uniq([f"{a.upper()} {b.upper()}" for a, b in UK_POSTCODE.findall(text)]),
        "dates": uniq([d.value.isoformat() for d in find_dates(text)]),
        "amounts": uniq([m.group().strip() for m in AMOUNT.finditer(text) if m["pre"] or m["post"]]),
    }


def json_value(value: Any) -> Any:
    """Decimals and dates in a form JSON can carry, without float drift in money."""
    if isinstance(value, Decimal):
        return float(round(value, 4))
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value
