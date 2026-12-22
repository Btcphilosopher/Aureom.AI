"""Turning a source value into exactly what a field accepts, or explaining why it cannot be."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from rapidfuzz import fuzz

from ..documents import values
from .schemas import FieldOption, FieldType, FormField

_TRUE = {"yes", "y", "true", "1", "x", "on", "checked", "tick", "ticked"}
_FALSE = {"no", "n", "false", "0", "off", "unchecked", "none", ""}
COUNTRIES = {
    "united kingdom": ["uk", "gb", "gbr", "great britain", "england", "scotland", "wales", "northern ireland"],
    "united states": ["us", "usa", "united states of america", "america"],
    "ireland": ["ie", "irl", "republic of ireland", "eire"],
    "germany": ["de", "deu", "deutschland"],
    "france": ["fr", "fra"],
    "netherlands": ["nl", "nld", "holland", "the netherlands"],
    "spain": ["es", "esp", "espana"],
    "italy": ["it", "ita", "italia"],
    "belgium": ["be", "bel"],
    "switzerland": ["ch", "che"],
    "sweden": ["se", "swe"],
    "norway": ["no", "nor"],
    "denmark": ["dk", "dnk"],
    "poland": ["pl", "pol"],
    "portugal": ["pt", "prt"],
    "austria": ["at", "aut"],
    "canada": ["ca", "can"],
    "australia": ["au", "aus"],
    "india": ["in", "ind"],
    "japan": ["jp", "jpn"],
}
_COUNTRY_LOOKUP = {a: name for name, aliases in COUNTRIES.items() for a in [name, *aliases]}
_OPTION_SYNONYMS = [
    {"limited company", "private limited company", "ltd", "limited", "private company limited by shares"},
    {"public limited company", "plc"},
    {"limited liability partnership", "llp"},
    {"sole trader", "sole proprietor", "self employed", "sole proprietorship"},
    {"yes", "true", "y"},
    {"no", "false", "n"},
]


@dataclass(frozen=True)
class Adapted:
    ok: bool
    value: Any = None
    factor: float = 1.0
    note: str = ""


def canonical_country(text: str) -> str | None:
    return _COUNTRY_LOOKUP.get(re.sub(r"[^a-z ]", "", text.lower()).strip())


def truthy(value: Any) -> bool | None:
    s = str(value).strip().lower()
    return True if s in _TRUE else False if s in _FALSE else None


def plain(value: Any) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == datetime.min.time() else value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _strf(fmt: str) -> str:
    """Translate dd/mm/yyyy style patterns (HTML placeholders, Acrobat formats) to strftime."""
    out = fmt
    for token, code in (("yyyy", "%Y"), ("mmmm", "%B"), ("mmm", "%b"), ("mm", "%m"), ("dd", "%d"), ("yy", "%y")):
        out = re.sub(token, code, out, flags=re.I)
    return out


def _match_range(text: str, options: list[FieldOption]) -> FieldOption | None:
    """Pick the band containing a number: 42 -> '11 to 50', 2,400,000 -> '£1m - £5m', 900 -> '250+'."""
    number = values.parse_number(text)
    if number is None:
        return None

    def amount(raw: str, unit: str) -> Decimal:
        n = values.parse_number(raw) or Decimal(0)
        return n * {"k": 1000, "m": 1_000_000, "b": 1_000_000_000}.get(unit.lower()[:1] if unit else "", 1)

    hits = []
    num = r"[£€$]?\s*([\d.,]+)\s*(k|m|bn|million|thousand)?\b"
    for option in options:
        label = option.label
        if m := re.search(rf"{num}\s*(?:-|–|to|and)\s*{num}", label, re.I):
            low, high = amount(m[1], m[2] or m[4] or ""), amount(m[3], m[4] or "")
        elif m := re.search(rf"(?:under|less than|up to|below|<)\s*{num}", label, re.I):
            low, high = Decimal(0), amount(m[1], m[2] or "") - (0 if "up to" in label.lower() else Decimal("0.01"))
        elif (m := re.search(rf"(?:over|more than|above|>)\s*{num}", label, re.I)) or (
            m := re.search(rf"{num}\s*(?:\+|or more|and over)", label, re.I)
        ):
            low, high = amount(m[1], m[2] or ""), Decimal("Infinity")
        else:
            continue
        if low <= number <= high:
            hits.append(option)
    return hits[0] if len(hits) == 1 else None


def match_option(text: str, options: list[FieldOption]) -> tuple[FieldOption | None, float]:
    wanted = re.sub(r"\s+", " ", text).strip().lower()
    for o in options:
        if wanted in (o.value.strip().lower(), o.label.strip().lower()):
            return o, 1.0
    country = canonical_country(wanted)
    if country:
        for o in options:
            if canonical_country(o.label) == country or canonical_country(o.value) == country:
                return o, 0.98
    for group in _OPTION_SYNONYMS:
        if re.sub(r"[^\w ]", "", wanted) in group:
            for o in options:
                label = re.sub(r"[^\w ]", "", o.label.lower()).strip()
                if label in group or any(re.search(rf"\b{re.escape(s)}\b", label) for s in group if len(s) > 2):
                    return o, 0.95
    if (band := _match_range(text, options)) is not None:
        return band, 0.95
    scored = sorted(((fuzz.token_sort_ratio(wanted, o.label.lower()), i) for i, o in enumerate(options)), reverse=True)
    if scored and scored[0][0] >= 88 and (len(scored) == 1 or scored[0][0] - scored[1][0] >= 8):
        return options[scored[0][1]], round(scored[0][0] / 100 * 0.92, 3)
    return None, 0.0


def adapt_value(raw: Any, field: FormField, *, day_first: bool = True) -> Adapted:
    text = plain(raw)
    if not text:
        return Adapted(False, note="the source value is empty")
    kind = field.type
    if kind in (FieldType.SELECT, FieldType.RADIO) or (kind == FieldType.COUNTRY and field.options):
        option, score = match_option(text, field.options)
        if option:
            return Adapted(True, option.value, score)
        choices = ", ".join(o.label for o in field.options[:8])
        return Adapted(False, note=f"'{text}' is not one of the choices ({choices})")
    if kind == FieldType.MULTISELECT:
        chosen, factors = [], []
        for part in raw if isinstance(raw, list) else re.split(r"[;,/]|\band\b", text):
            option, score = match_option(str(part).strip(), field.options)
            if option is None:
                return Adapted(False, note=f"'{str(part).strip()}' is not one of the choices")
            chosen.append(option.value)
            factors.append(score)
        return Adapted(True, chosen, min(factors))
    if kind == FieldType.CHECKBOX:
        state = truthy(raw)
        return Adapted(state is not None, state, note="" if state is not None else f"'{text}' is not a yes/no value")
    if kind == FieldType.DATE:
        parsed = values.parse_date(raw, day_first=day_first)
        if parsed is None:
            return Adapted(False, note=f"'{text}' is not a recognisable date")
        fmt = field.date_format
        out = parsed.value.strftime(_strf(fmt)) if fmt else parsed.value.isoformat()
        if parsed.ambiguous:
            return Adapted(True, out, 0.8, f"'{text}' could be read day-first or month-first")
        return Adapted(True, out)
    if kind in (FieldType.CURRENCY, FieldType.NUMBER, FieldType.INTEGER, FieldType.PERCENTAGE):
        if field.options:
            option, score = match_option(text, field.options)
            if option:
                return Adapted(True, option.value, score)
        number = values.parse_number(text) if not isinstance(raw, int | float | Decimal) else Decimal(str(raw))
        if number is None or len(re.findall(r"[A-Za-z]{4,}", text)) > 1:
            return Adapted(False, note=f"'{text}' is not a number")
        if m := re.search(r"\d\s*(k|m|million|thousand)\b", text, re.I):
            number *= 1000 if m[1].lower() in ("k", "thousand") else 1_000_000
        if kind == FieldType.INTEGER:
            if number != number.to_integral_value():
                return Adapted(False, note=f"'{text}' is not a whole number")
            return Adapted(True, str(int(number)))
        if kind == FieldType.CURRENCY:
            return Adapted(True, f"{number:.2f}")
        return Adapted(True, format(number.normalize(), "f"))
    if kind == FieldType.EMAIL:
        m = values.EMAIL.fullmatch(text)
        return Adapted(bool(m), text, note="" if m else f"'{text}' is not a valid email address")
    if kind == FieldType.URL:
        if re.match(r"^(www\.|[\w-]+(\.[\w-]+)+(/|$))", text, re.I) and "@" not in text:
            return Adapted(True, f"https://{text}", 0.97, "added https:// to the address")
        ok = bool(values.URL.fullmatch(text))
        return Adapted(ok, text, note="" if ok else f"'{text}' is not a web address")
    if kind == FieldType.PHONE:
        digits = re.sub(r"\D", "", text)
        ok = 7 <= len(digits) <= 15 and not re.search(r"[A-Za-z]{3,}", text)
        return Adapted(ok, text, note="" if ok else f"'{text}' is not a telephone number")
    if kind == FieldType.POSTCODE and (m := values.UK_POSTCODE.fullmatch(text)):
        return Adapted(True, f"{m[1].upper()} {m[2].upper()}")
    if kind == FieldType.COUNTRY:
        name = canonical_country(text)
        return Adapted(True, name.title() if name else text, 1.0 if name else 0.9)
    if kind != FieldType.MULTILINE:
        text = re.sub(r"\s*\n\s*", ", ", text)
    if field.max_length and len(text) > field.max_length:
        return Adapted(False, note=f"the value is {len(text)} characters long; the field allows {field.max_length}")
    return Adapted(True, text)
