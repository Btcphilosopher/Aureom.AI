"""Physical units: parsing, conversion to a canonical unit per dimension, and plausibility bounds.

Used to align numeric claims across datasets (a melting point in °F and one in K are the same claim if they agree
after conversion), to validate values (no negative kelvin) and to generate exact alternative representations.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Unit:
    symbol: str
    dimension: str
    scale: float  # canonical = value * scale + offset
    offset: float = 0.0


CANONICAL = {
    "temperature": "K", "length": "m", "mass": "kg", "time": "s", "pressure": "Pa", "density": "kg/m3",
    "energy": "J", "power": "W", "speed": "m/s", "frequency": "Hz", "thermal_conductivity": "W/(m·K)",
    "fraction": "1", "area": "m2", "volume": "m3", "force": "N", "voltage": "V", "current": "A",
}

LOWER_BOUNDS = {"temperature": 0.0, "length": 0.0, "mass": 0.0, "time": 0.0, "density": 0.0, "frequency": 0.0,
                "thermal_conductivity": 0.0, "area": 0.0, "volume": 0.0}

_UNITS: dict[str, Unit] = {}


def _add(dimension: str, scale: float, offset: float, *aliases: str) -> None:
    for alias in aliases:
        _UNITS[alias.lower()] = Unit(aliases[0], dimension, scale, offset)


_add("temperature", 1.0, 0.0, "K", "kelvin", "kelvins", "degrees kelvin")
_add("temperature", 1.0, 273.15, "°C", "degc", "celsius", "c", "deg c", "℃", "ºc", "degrees celsius", "degree celsius")
_add("temperature", 5.0 / 9.0, 273.15 - 32.0 * 5.0 / 9.0, "°F", "degf", "fahrenheit", "f", "deg f", "℉", "degrees fahrenheit")
_add("length", 1.0, 0.0, "m", "metre", "meter", "metres", "meters")
_add("length", 1e-2, 0.0, "cm", "centimetre", "centimeter")
_add("length", 1e-3, 0.0, "mm", "millimetre", "millimeter")
_add("length", 1e-6, 0.0, "µm", "um", "micrometre", "micron")
_add("length", 1e-9, 0.0, "nm", "nanometre", "nanometer")
_add("length", 1e3, 0.0, "km", "kilometre", "kilometer")
_add("length", 0.0254, 0.0, "in", "inch", "inches")
_add("length", 0.3048, 0.0, "ft", "foot", "feet")
_add("length", 1609.344, 0.0, "mi", "mile", "miles")
_add("mass", 1.0, 0.0, "kg", "kilogram", "kilograms")
_add("mass", 1e-3, 0.0, "g", "gram", "grams")
_add("mass", 1e-6, 0.0, "mg", "milligram")
_add("mass", 1e3, 0.0, "t", "tonne", "tonnes", "metric ton")
_add("mass", 0.45359237, 0.0, "lb", "lbs", "pound", "pounds")
_add("time", 1.0, 0.0, "s", "sec", "second", "seconds")
_add("time", 1e-3, 0.0, "ms", "millisecond")
_add("time", 60.0, 0.0, "min", "minute", "minutes")
_add("time", 3600.0, 0.0, "h", "hr", "hour", "hours")
_add("time", 86400.0, 0.0, "d", "day", "days")
_add("pressure", 1.0, 0.0, "Pa", "pascal")
_add("pressure", 1e3, 0.0, "kPa")
_add("pressure", 1e6, 0.0, "MPa")
_add("pressure", 1e9, 0.0, "GPa")
_add("pressure", 1e5, 0.0, "bar")
_add("pressure", 101325.0, 0.0, "atm", "atmosphere")
_add("pressure", 6894.757293168, 0.0, "psi")
_add("density", 1.0, 0.0, "kg/m3", "kg/m^3", "kg/m³", "kg m-3")
_add("density", 1000.0, 0.0, "g/cm3", "g/cm^3", "g/cm³", "g/cc", "g/ml", "g/mL")
_add("energy", 1.0, 0.0, "J", "joule", "joules")
_add("energy", 1e3, 0.0, "kJ")
_add("energy", 1e6, 0.0, "MJ")
_add("energy", 3.6e6, 0.0, "kWh")
_add("energy", 4.184, 0.0, "cal")
_add("energy", 4184.0, 0.0, "kcal")
_add("energy", 1.602176634e-19, 0.0, "eV")
_add("power", 1.0, 0.0, "W", "watt", "watts")
_add("power", 1e3, 0.0, "kW")
_add("power", 1e6, 0.0, "MW")
_add("speed", 1.0, 0.0, "m/s", "m s-1", "mps")
_add("speed", 1000.0 / 3600.0, 0.0, "km/h", "kph", "kmh")
_add("speed", 0.44704, 0.0, "mph")
_add("frequency", 1.0, 0.0, "Hz", "hertz")
_add("frequency", 1e3, 0.0, "kHz")
_add("frequency", 1e6, 0.0, "MHz")
_add("frequency", 1e9, 0.0, "GHz")
_add("thermal_conductivity", 1.0, 0.0, "W/(m·K)", "W/mK", "W/m·K", "W/(m K)", "W/m/K", "W m-1 K-1", "W/(mK)")
_add("fraction", 0.01, 0.0, "%", "percent", "pct")
_add("area", 1.0, 0.0, "m2", "m^2", "m²")
_add("volume", 1.0, 0.0, "m3", "m^3", "m³")
_add("volume", 1e-3, 0.0, "L", "l", "litre", "liter")
_add("force", 1.0, 0.0, "N", "newton")
_add("force", 1e3, 0.0, "kN")
_add("voltage", 1.0, 0.0, "V", "volt")
_add("current", 1.0, 0.0, "A", "amp", "ampere")

_QUANTITY_RE = re.compile(
    r"([-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?)\s*"
    r"((?i:degrees? (?:celsius|fahrenheit|kelvin))|°\s?[CF]|º[CF]|℃|℉|[A-Za-zµ][A-Za-z0-9µ/^·³²()\-]*|%)"
)


def lookup(symbol: str | None) -> Unit | None:
    if not symbol:
        return None
    key = symbol.strip().lower().replace("° ", "°")
    return _UNITS.get(key)


def to_canonical(value: float, symbol: str | None) -> tuple[float, str] | None:
    unit = lookup(symbol)
    if unit is None:
        return None
    return value * unit.scale + unit.offset, CANONICAL[unit.dimension]


def from_canonical(value: float, symbol: str) -> float:
    unit = lookup(symbol)
    if unit is None:
        raise KeyError(symbol)
    return (value - unit.offset) / unit.scale


def convert(value: float, source: str, target: str) -> float:
    a, b = lookup(source), lookup(target)
    if a is None or b is None or a.dimension != b.dimension:
        raise ValueError(f"cannot convert {source} to {target}")
    return from_canonical(value * a.scale + a.offset, target)


def dimension(symbol: str | None) -> str | None:
    unit = lookup(symbol)
    return unit.dimension if unit else None


def alternatives(symbol: str) -> list[str]:
    """Other units of the same dimension, for generating equivalent representations."""
    unit = lookup(symbol)
    if unit is None:
        return []
    seen: list[str] = []
    for u in _UNITS.values():
        if u.dimension == unit.dimension and u.symbol != unit.symbol and u.symbol not in seen:
            seen.append(u.symbol)
    return seen


def plausible(value: float, symbol: str | None) -> bool:
    canonical = to_canonical(value, symbol)
    if canonical is None:
        return True
    unit = lookup(symbol)
    bound = LOWER_BOUNDS.get(unit.dimension) if unit else None
    return bound is None or canonical[0] >= bound - 1e-9


def find_quantities(text: str) -> list[tuple[float, str, int, int]]:
    """(value, unit symbol, start, end) for every number followed by a known unit."""
    out = []
    for match in _QUANTITY_RE.finditer(text):
        raw_unit = match.group(2).strip()
        unit = lookup(raw_unit)
        if unit is None and raw_unit.endswith((")", "-")):
            trimmed = raw_unit.rstrip(")-")
            unit = lookup(trimmed)
            raw_unit = trimmed if unit else raw_unit
        if unit is None:
            continue
        try:
            value = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        out.append((value, unit.symbol, match.start(), match.start() + len(match.group(1)) + 1 + len(raw_unit)))
    return out


def format_quantity(value: float, symbol: str | None) -> str:
    if float(value).is_integer() and abs(value) < 1e15:
        text = str(int(value))
    elif abs(value) >= 1e6 or (abs(value) < 1e-3 and value != 0):
        text = f"{value:.6g}"
    else:
        text = f"{value:.6g}"
    if not symbol:
        return text
    sep = "" if symbol in {"%", "°C", "°F"} else " "
    return f"{text}{sep}{symbol}"
