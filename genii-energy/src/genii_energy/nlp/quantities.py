"""Numbers with units in ordinary text: "1,000 MW", "£75/MWh", "four hours", "33/11 kV", "1.2 Mt"."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from genii_energy.units import SPOKEN

WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "twenty-four": 24, "thirty": 30, "forty": 40, "forty-eight": 48,
    "fifty": 50, "sixty": 60, "eighty": 80, "ninety": 90, "hundred": 100, "half": 0.5,
}  # fmt: skip
SCALE = {"thousand": 1e3, "k": 1e3, "million": 1e6, "m": 1e6, "billion": 1e9, "bn": 1e9}
MASS = {"mt": 1e6, "kt": 1e3}
# A mass followed by "of hydrogen per day" is a flow.
RATES = {"t": {"day": ("t/day", 1.0), "hour": ("t/h", 1.0)}, "kg": {"day": ("kg/h", 1 / 24), "hour": ("kg/h", 1.0)}}
# Units of one letter are easily an article or a noun: they count only when nothing else can be meant.
SHY = {"a", "v", "t", "m", "s", "h"}

_units = sorted(SPOKEN, key=len, reverse=True)
_UNIT = "|".join(re.escape(u) for u in _units if not u.startswith(("/", "per ", "a "))) + "|mt|kt"
_PRICE = "|".join(re.escape(u) for u in _units if u.startswith(("/", "per ", "a ")))
_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_WORD = "|".join(sorted(WORDS, key=len, reverse=True))
PATTERN = re.compile(
    rf"(?P<currency>£|gbp )?\s?(?<![\w.])(?P<number>{_NUMBER}|\b(?:{_WORD})\b)(?:\s?/\s?(?P<second>{_NUMBER}))?"
    rf"(?P<scale>\s?(?:million|billion|thousand|bn)\b|(?<=\d)[mk](?![\w³/]))?"
    rf"(?:(?:\s|-)?(?P<unit>{_UNIT})(?![\w³])|\s?(?P<price>{_PRICE})(?![\w³]))?",
    re.IGNORECASE,
)
_SPAN = re.compile(r"\b(?:for|over|next|within|during) (?:the )?(?:a |an |one |next |coming |whole )*(?P<unit>hour|day|week|month|year)\b", re.I)


@dataclass
class Quantity:
    value: float
    unit: str
    """Internal unit label; empty for a plain number."""
    start: int
    end: int
    text: str
    used: bool = field(default=False, compare=False)

    def __str__(self) -> str:
        return self.text.strip()


def quantities(text: str) -> list[Quantity]:
    """All quantities in the order they appear."""
    out: list[Quantity] = []
    for m in PATTERN.finditer(text):
        raw, unit, price = m["number"].lower(), (m["unit"] or "").lower(), (m["price"] or "").lower()
        before = text[: m.start("number")]
        if re.search(r"\bn\s?-\s?$", before, re.I) or re.search(r"[a-z]-$", before, re.I):
            continue  # "N-1", "phase-2"
        word = raw in WORDS
        value = float(WORDS[raw]) if word else float(raw.replace(",", ""))
        end = m.end()
        if unit in SHY and m["unit"]:
            if unit in ("a", "v") and not m["unit"].isupper():
                unit, end = "", m.start("unit")
        if word and not unit and not m["scale"]:
            # "two substations" is a count; "one" and "half" alone mean nothing.
            if raw in ("one", "half", "zero") or not re.match(r"\s?-?\s?[a-z]", text[end:], re.I):
                continue
        if m["scale"]:
            value *= SCALE[m["scale"].strip().lower()]
        label = ""
        if m["currency"]:
            label = SPOKEN.get(price, "GBP") if price else "GBP"
        elif unit in MASS:
            value, label = value * MASS[unit], "t"
        elif unit:
            label = SPOKEN[unit]
        elif price:
            end = m.start("price")  # "10 a year" is no price
            while text[end - 1].isspace():
                end -= 1
        if not label and not word and re.fullmatch(r"(19|20)\d\d", raw):
            continue  # A calendar year
        if label in RATES and (r := re.match(r"\s?(?:of (?:\w+ )?(?:hydrogen|h2|steam) )?(?:per|a|an|each|every|/) ?(hour|day)\b", text[end:], re.I)):
            rate = RATES[label].get(r[1].lower())
            if rate:
                label, factor = rate
                value, end = value * factor, end + r.end()
        if m["second"] and label:
            out.append(Quantity(value, label, m.start("number"), end, f"{m['number']} {m['unit'] or ''}"))
            out.append(Quantity(float(m["second"].replace(",", "")), label, m.start("second"), end, text[m.start("second") : end]))
            continue
        begin = m.start("currency") if m["currency"] else m.start("number")
        out.append(Quantity(value, label, begin, end, text[begin:end]))
    for m in re.finditer(r"\bhalf an hour\b", text, re.I):
        out.append(Quantity(0.5, "h", m.start(), m.end(), m[0]))
    taken = [(q.start, q.end) for q in out]
    for m in _SPAN.finditer(text):
        at = m.start("unit")
        if not any(a <= at < b for a, b in taken):
            out.append(Quantity(1.0, SPOKEN[m["unit"].lower()], at, m.end("unit"), m[0]))
    return sorted(out, key=lambda q: q.start)


def years_in(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"(?<![\d,.£])(20[0-9]{2})(?![\d,.]\d|\s?(?:mw|kw|gw|mwh|kv|km|homes|customers|evs?|ev chargers))", text, re.I)]


MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
SEASONS = {"winter": "01-14", "spring": "04-15", "summer": "07-08", "autumn": "10-14"}


def date_in(text: str, year: int = 2030) -> str | None:
    """A start date in ISO form, from "15 June 2031", "in July" or "summer". The year defaults to the study year."""
    t = text.lower()
    if m := re.search(r"\b(20\d\d-\d\d-\d\d)\b", t):
        return m[1]
    names = "|".join(MONTHS) + "|" + "|".join(x[:3] for x in MONTHS)
    m = re.search(rf"\b(?:(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?)({names})\b(?: (20\d\d))?|\b({names}) (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (20\d\d))?", t)
    if m:
        month, day, y = (m[2], m[1], m[3]) if m[2] else (m[4], m[5], m[6])
        return f"{y or year}-{[x[:3] for x in MONTHS].index(month[:3]) + 1:02d}-{int(day):02d}"
    if m := re.search(rf"\b(?:in|during|for|from|of) ({'|'.join(MONTHS)})\b(?: (20\d\d))?", t):
        return f"{m[2] or year}-{MONTHS.index(m[1]) + 1:02d}-10"
    if m := re.search(rf"\b({'|'.join(SEASONS)})\b", t):
        return f"{year}-{SEASONS[m[1]]}"
    return None
