"""Dimensional analysis: units as powers of the SI base units, and conversion between those that agree."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Exponents of m, kg, s, A, K, mol.
Dimensions = tuple[int, int, int, int, int, int]
_NONE: Dimensions = (0, 0, 0, 0, 0, 0)


@dataclass(frozen=True)
class Unit:
    factor: float
    dimensions: Dimensions


def _u(factor: float, *dimensions: int) -> Unit:
    padded = (*dimensions, 0, 0, 0, 0, 0, 0)[:6]
    return Unit(factor, padded)  # type: ignore[arg-type]


_UNITS: dict[str, Unit] = {
    "m": _u(1, 1), "meter": _u(1, 1), "metre": _u(1, 1), "g": _u(1e-3, 0, 1), "gram": _u(1e-3, 0, 1),
    "s": _u(1, 0, 0, 1), "sec": _u(1, 0, 0, 1), "second": _u(1, 0, 0, 1), "min": _u(60, 0, 0, 1),
    "minute": _u(60, 0, 0, 1), "h": _u(3600, 0, 0, 1), "hr": _u(3600, 0, 0, 1), "hour": _u(3600, 0, 0, 1),
    "day": _u(86400, 0, 0, 1), "year": _u(31_557_600, 0, 0, 1), "A": _u(1, 0, 0, 0, 1), "amp": _u(1, 0, 0, 0, 1),
    "ampere": _u(1, 0, 0, 0, 1), "K": _u(1, 0, 0, 0, 0, 1), "kelvin": _u(1, 0, 0, 0, 0, 1),
    "mol": _u(1, 0, 0, 0, 0, 0, 1), "mole": _u(1, 0, 0, 0, 0, 0, 1), "Hz": _u(1, 0, 0, -1),
    "hertz": _u(1, 0, 0, -1), "N": _u(1, 1, 1, -2), "newton": _u(1, 1, 1, -2), "J": _u(1, 2, 1, -2),
    "joule": _u(1, 2, 1, -2), "W": _u(1, 2, 1, -3), "watt": _u(1, 2, 1, -3), "Pa": _u(1, -1, 1, -2),
    "pascal": _u(1, -1, 1, -2), "bar": _u(1e5, -1, 1, -2), "atm": _u(101_325, -1, 1, -2),
    "V": _u(1, 2, 1, -3, -1), "volt": _u(1, 2, 1, -3, -1), "Ω": _u(1, 2, 1, -3, -2), "ohm": _u(1, 2, 1, -3, -2),
    "C": _u(1, 0, 0, 1, 1), "coulomb": _u(1, 0, 0, 1, 1), "F": _u(1, -2, -1, 4, 2), "farad": _u(1, -2, -1, 4, 2),
    "T": _u(1, 0, 1, -2, -1), "L": _u(1e-3, 3), "l": _u(1e-3, 3), "liter": _u(1e-3, 3), "litre": _u(1e-3, 3),
    "eV": _u(1.602176634e-19, 2, 1, -2), "cal": _u(4.184, 2, 1, -2), "%": _u(0.01),
}  # fmt: skip
_PREFIXES = {"k": 1e3, "M": 1e6, "G": 1e9, "c": 1e-2, "m": 1e-3, "µ": 1e-6, "μ": 1e-6, "n": 1e-9, "kilo": 1e3,
             "milli": 1e-3, "centi": 1e-2, "mega": 1e6, "micro": 1e-6}  # fmt: skip
_FACTOR = re.compile(r"([A-Za-zµμΩ%]+)(?:\^|\*\*)?\(?(-?\d+)?\)?")


def _single(name: str) -> Unit | None:
    if name in _UNITS:
        return _UNITS[name]
    if len(name) > 3 and name.endswith("s") and name[:-1] in _UNITS:
        return _UNITS[name[:-1]]
    for prefix, scale in _PREFIXES.items():
        rest = name.removeprefix(prefix)
        if rest != name and (base := _UNITS.get(rest) or (_UNITS.get(rest[:-1]) if len(rest) > 3 else None)):
            return Unit(scale * base.factor, base.dimensions)
    return None


def parse_unit(text: str) -> Unit | None:
    """`m/s^2`, `kg·m/s2`, `kilometres per hour`. None if any part is not a unit known here."""
    text = text.strip().replace("²", "^2").replace("³", "^3").replace("⁻¹", "^-1").replace("⁻²", "^-2")
    text = re.sub(r"\s+per\s+", "/", text).strip(" .()")
    if not text:
        return None
    factor, dimensions = 1.0, _NONE
    sign = 1
    for part in re.split(r"([/*·]|\s+)", text):
        if not part.strip() or part in "*·":
            continue
        if part == "/":
            sign = -1
            continue
        match = _FACTOR.fullmatch(part.strip("()"))
        unit = _single(match[1]) if match else None
        if match is None or unit is None:
            return None
        power = sign * int(match[2] or 1)
        factor *= unit.factor**power
        dimensions = tuple(a + power * b for a, b in zip(dimensions, unit.dimensions, strict=True))  # type: ignore[assignment]
    return Unit(factor, dimensions)


def unit_of(answer: str) -> str | None:
    """The unit written after the number in an answer."""
    match = re.search(r"\d\)?\s*([A-Za-zµμΩ%°][A-Za-zµμΩ%°0-9^*/·²³⁻¹ -]*)$", answer.strip().rstrip("."))
    return match[1].strip() if match else None


def convert(value: float, unit: str, target: str) -> float | None:
    """The value in the target unit. None if the two measure different things or are not known."""
    a, b = parse_unit(unit), parse_unit(target)
    if a is None or b is None or a.dimensions != b.dimensions:
        return None
    return value * a.factor / b.factor
