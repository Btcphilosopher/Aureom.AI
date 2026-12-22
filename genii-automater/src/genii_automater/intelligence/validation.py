"""Checks on what a language model returns. An answer is used only if ordinary code can confirm it."""

from __future__ import annotations

import re
from typing import Any

from ..documents.values import find_dates, parse_date, parse_money


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def quoted(quote: str, text: str) -> bool:
    """The model must point at words that are really in the document."""
    q = _squash(quote)
    return len(q) >= 2 and q in _squash(text)


def supported(kind: str, value: str, quote: str) -> Any | None:
    """The typed value when the quotation contains it, otherwise None."""
    if kind == "date":
        d = parse_date(value)
        return d.value.isoformat() if d and any(x.value == d.value for x in find_dates(quote)) else None
    if kind == "amount":
        wanted = parse_money(value)
        if wanted is None:
            return None
        numbers = re.findall(r"\d[\d.,' ]*\d|\d", quote)
        return (
            wanted.amount
            if any((m := parse_money(n)) and abs(m.amount - wanted.amount) < 0.005 for n in numbers)
            else None
        )
    return value.strip() if _squash(value) and _squash(value) in _squash(quote) else None


_GAP = re.compile(r"\[[^\]\n]{2,80}\]")


def unsupported_facts(draft: str, source: str) -> list[str]:
    """Figures, dates and links in a drafted text that appear nowhere in its source."""
    body = _GAP.sub(" ", draft)
    known = _squash(source)
    found = re.findall(r"https?://\S+|[£€$]\s?\d[\d,.]*|\b\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}\b|\b\d{3,}\b", body)
    out = [f for f in found if _squash(f).rstrip(".,") not in known]
    dates = {d.value for d in find_dates(source)}
    out += [d.raw if hasattr(d, "raw") else str(d.value) for d in find_dates(body) if d.value not in dates]
    return list(dict.fromkeys(out))
