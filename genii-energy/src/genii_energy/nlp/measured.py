"""Questions about what was measured. They are answered from stored measurements, never with a simulation."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

QUANTITIES = {
    "frequency": r"frequency", "demand": r"demand|consumption|load", "price": r"prices?", "carbon_intensity": r"carbon intensity|emissions intensity", "interconnector_flow": r"interconnectors?(?: flows?)?|imports|exports",
    "generation": r"generation|output|production", "wind_speed": r"wind speed", "irradiance": r"irradiance", "temperature": r"temperature", "imbalance": r"imbalance",
}  # fmt: skip
WHEN = r"yesterday|last (?:night|week|month|hour|year)|right now|just now|now|currently|current|at (?:the|this) moment|this (?:morning|afternoon|evening)|earlier today|today|live|real[- ]time|latest|measured|actual(?:ly)?"
ASKS = r"^(?:please )?(?:what|how|show|tell|give|which|is|was|do you know|can you tell)\b"
MODEL = r"\b(?:simulat\w*|model\w*|forecast\w*|predict\w*|optimi\w*|design\w*|if|calculat\w*|estimat\w*|would|will|should|against|after|response|loss of|our|my|cost)\b"


@dataclass
class Reading:
    name: str
    value: float
    unit: str
    at: datetime
    source: str


Reader = Callable[[str, datetime | None], list[Reading]]


def asked(low: str) -> str | None:
    """The quantity, when the words ask for a past or present measurement."""
    if not re.search(ASKS, low) or not re.search(rf"\b(?:{WHEN})\b", low) or re.search(MODEL, low):
        return None
    for quantity in ("carbon_intensity", "wind_speed", *QUANTITIES):
        if re.search(rf"\b(?:{QUANTITIES[quantity]})\b", low):
            return quantity
    return None


def moment(low: str, now: datetime | None = None) -> datetime | None:
    """The time meant, in UTC. None is the newest value."""
    now = now or datetime.now(UTC)
    day = now - timedelta(days=1) if re.search(r"yesterday|last night", low) else now - timedelta(days=7) if "last week" in low else now if re.search(r"\btoday|this (?:morning|afternoon|evening)", low) else None
    clock = re.search(r"\bat (\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", low)
    hour = 12 if "noon" in low or "midday" in low else 0 if "midnight" in low else 8 if "morning" in low else 15 if "afternoon" in low else 20 if re.search(r"evening|night", low) else None
    minute = 0
    if clock and int(clock[1]) < 24 and int(clock[2] or 0) < 60:
        hour, minute = int(clock[1]) % 12 + (12 if clock[3] == "pm" else 0) if clock[3] else int(clock[1]), int(clock[2] or 0)
    if day is None and hour is None:
        return None
    return (day or now).replace(hour=now.hour if hour is None else hour, minute=now.minute if hour is None else minute, second=0, microsecond=0)


def answer(text: str, quantity: str, read: Reader | None) -> str:
    at = moment(text.lower())
    name = quantity.replace("_", " ")
    found = read(quantity, at) if read else []
    if not found:
        when = f" for {at:%d %B %Y, %H:%M} UTC" if at else ""
        return f"I have no measured {name}{when}. Measurements come from the sources under Data and Integrations, and none has delivered this. I can simulate it for a model, and the result would be marked as a simulation."
    return "Measured: " + "; ".join(f"{r.name} {r.value:.6g} {r.unit} at {r.at:%H:%M} UTC on {r.at:%d %B %Y} ({r.source})" for r in found[:6]) + "."
