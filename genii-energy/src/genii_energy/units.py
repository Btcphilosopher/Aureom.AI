"""Controlled conversions between what people write and the internal unit system.

Internal units: MW, Mvar, MVA, MWh, kV, kA, km, ohm, bar (absolute), kg, degC, hour, tCO2e, GBP.
A quantity is refused when its dimension differs from what a field needs, so MW can never enter a field in MWh.
"""

from __future__ import annotations

from functools import lru_cache

import pint

ureg = pint.UnitRegistry(autoconvert_offset_to_baseunit=True, cache_folder=None)
# Reactive and apparent power share watts' dimension in physics; here they are separate so they cannot be swapped.
ureg.define("reactive_volt_ampere = [reactive_power] = var_")
ureg.define("apparent_volt_ampere = [apparent_power] = va_")
ureg.define("GBP = [currency]")
ureg.define("gCO2e = [emission]")
ureg.define("tCO2e = 1000000 * gCO2e")
ureg.define("kgCO2e = 1000 * gCO2e")
ureg.define("vehicle = [vehicle]")
ureg.define("customer = [customer]")
ureg.define("pu = []")

# Internal unit label -> pint expression. Every engineering field uses one of these labels.
INTERNAL: dict[str, str] = {
    "MW": "megawatt",
    "kW": "kilowatt",
    "MWh": "megawatt_hour",
    "kWh": "kilowatt_hour",
    "GWh": "gigawatt_hour",
    "TWh": "terawatt_hour",
    "GW": "gigawatt",
    "Mvar": "1e6 * var_",
    "kvar": "1e3 * var_",
    "MVA": "1e6 * va_",
    "kVA": "1e3 * va_",
    "kV": "kilovolt",
    "V": "volt",
    "kA": "kiloampere",
    "A": "ampere",
    "km": "kilometer",
    "m": "meter",
    "mm": "millimeter",
    "mm2": "millimeter ** 2",
    "m2": "meter ** 2",
    "m3": "meter ** 3",
    "ohm": "ohm",
    "ohm/km": "ohm / kilometer",
    "nF/km": "nanofarad / kilometer",
    "bar": "bar",
    "kg": "kilogram",
    "t": "metric_ton",
    "kg/h": "kilogram / hour",
    "t/day": "metric_ton / day",
    "kg/s": "kilogram / second",
    "t/h": "metric_ton / hour",
    "m3/s": "meter ** 3 / second",
    "m/s": "meter / second",
    "degC": "degC",
    "K": "delta_degC",
    "Hz": "hertz",
    "s": "second",
    "ms": "millisecond",
    "min": "minute",
    "h": "hour",
    "day": "day",
    "year": "year",
    "%": "percent",
    "pu": "pu",
    "deg": "degree",
    "GBP": "GBP",
    "GBP/MWh": "GBP / megawatt_hour",
    "GBP/kW": "GBP / kilowatt",
    "GBP/kWh": "GBP / kilowatt_hour",
    "GBP/kg": "GBP / kilogram",
    "GBP/t": "GBP / metric_ton",
    "GBP/tCO2e": "GBP / tCO2e",
    "GBP/MW/year": "GBP / megawatt / year",
    "kWh/kg": "kilowatt_hour / kilogram",
    "tCO2e": "tCO2e",
    "tCO2e/MWh": "tCO2e / megawatt_hour",
    "gCO2e/kWh": "gCO2e / kilowatt_hour",
    "kgCO2e/kWh": "kgCO2e / kilowatt_hour",
    "MW/min": "megawatt / minute",
    "vehicle": "vehicle",
    "customer": "customer",
}

# What people write -> internal label. Order does not matter; the longest match wins in the quantity grammar.
SPOKEN: dict[str, str] = {
    "mw": "MW",
    "megawatt": "MW",
    "megawatts": "MW",
    "mwe": "MW",
    "kw": "kW",
    "kilowatt": "kW",
    "kilowatts": "kW",
    "gw": "GW",
    "gigawatt": "GW",
    "gigawatts": "GW",
    "mwh": "MWh",
    "megawatt-hours": "MWh",
    "megawatt hours": "MWh",
    "megawatt-hour": "MWh",
    "kwh": "kWh",
    "kilowatt-hours": "kWh",
    "kilowatt hours": "kWh",
    "gwh": "GWh",
    "gigawatt-hours": "GWh",
    "gigawatt hours": "GWh",
    "twh": "TWh",
    "terawatt-hours": "TWh",
    "terawatt hours": "TWh",
    "mvar": "Mvar",
    "kvar": "kvar",
    "mva": "MVA",
    "kva": "kVA",
    "kv": "kV",
    "kilovolt": "kV",
    "kilovolts": "kV",
    "v": "V",
    "volt": "V",
    "volts": "V",
    "ka": "kA",
    "a": "A",
    "amp": "A",
    "amps": "A",
    "km": "km",
    "kilometre": "km",
    "kilometres": "km",
    "kilometer": "km",
    "kilometers": "km",
    "kms": "km",
    "mile": "mile",
    "miles": "mile",
    "m": "m",
    "metre": "m",
    "metres": "m",
    "meter": "m",
    "meters": "m",
    "mm": "mm",
    "bar": "bar",
    "bara": "bar",
    "kg": "kg",
    "tonne": "t",
    "tonnes": "t",
    "ton": "t",
    "tons": "t",
    "t": "t",
    "kg/h": "kg/h",
    "kg per hour": "kg/h",
    "kg/hour": "kg/h",
    "tonnes per day": "t/day",
    "tonnes a day": "t/day",
    "tonne per day": "t/day",
    "t/day": "t/day",
    "tpd": "t/day",
    "t/d": "t/day",
    "tonnes/day": "t/day",
    "tons per day": "t/day",
    "m/s": "m/s",
    "metres per second": "m/s",
    "meters per second": "m/s",
    "m3/s": "m3/s",
    "m³/s": "m3/s",
    "°c": "degC",
    "degrees c": "degC",
    "degrees celsius": "degC",
    "deg c": "degC",
    "celsius": "degC",
    "hz": "Hz",
    "hertz": "Hz",
    "second": "s",
    "seconds": "s",
    "s": "s",
    "ms": "ms",
    "milliseconds": "ms",
    "minute": "min",
    "minutes": "min",
    "hour": "h",
    "hours": "h",
    "hr": "h",
    "hrs": "h",
    "h": "h",
    "day": "day",
    "days": "day",
    "week": "week",
    "weeks": "week",
    "month": "month",
    "months": "month",
    "year": "year",
    "years": "year",
    "%": "%",
    "percent": "%",
    "per cent": "%",
    "degree": "deg",
    "degrees": "deg",
    "°": "deg",
    "/mwh": "GBP/MWh",
    "per mwh": "GBP/MWh",
    "a mwh": "GBP/MWh",
    "/kw": "GBP/kW",
    "per kw": "GBP/kW",
    "/kwh": "GBP/kWh",
    "per kwh": "GBP/kWh",
    "/kg": "GBP/kg",
    "per kg": "GBP/kg",
    "/t": "GBP/t",
    "per tonne": "GBP/t",
    "/tonne": "GBP/t",
    "/tco2": "GBP/tCO2e",
    "/tco2e": "GBP/tCO2e",
    "per tonne of co2": "GBP/tCO2e",
    "per tonne of carbon": "GBP/tCO2e",
    "m3": "m3", "m³": "m3", "cubic metres": "m3", "cubic meters": "m3", "m3 per second": "m3/s", "kg/s": "kg/s", "kg per second": "kg/s",
    "t/h": "t/h", "tonnes per hour": "t/h", "tonnes an hour": "t/h", "mwac": "MW", "mwp": "MW", "mwth": "MW", "gwh a year": "GWh",
    "g/kwh": "gCO2e/kWh", "gco2/kwh": "gCO2e/kWh", "gco2e/kwh": "gCO2e/kWh", "g per kwh": "gCO2e/kWh", "grams per kwh": "gCO2e/kWh",
    "tco2": "tCO2e", "tco2e": "tCO2e", "tonnes of co2": "tCO2e", "percentage points": "%", "buses": "vehicle", "lorries": "vehicle", "trucks": "vehicle", "vehicle": "vehicle", "ev": "vehicle",
    "kwh/kg": "kWh/kg",
    "kwh per kg": "kWh/kg",
    "vehicles": "vehicle",
    "evs": "vehicle",
    "cars": "vehicle",
    "electric vehicles": "vehicle",
    "homes": "customer",
    "houses": "customer",
    "customers": "customer",
    "households": "customer",
    "dwellings": "customer",
}

_EXTRA = {"mile": "mile", "week": "week", "month": "month"}


class UnitError(ValueError):
    """A quantity has the wrong dimension, or an unknown unit."""


@lru_cache(maxsize=512)
def _unit(label: str) -> pint.Quantity:
    expression = INTERNAL.get(label) or _EXTRA.get(label)
    if expression is None:
        raise UnitError(f"Unknown unit '{label}'")
    if expression in ("degC", "delta_degC"):
        return ureg.Quantity(1, expression)
    return (
        ureg.parse_expression(expression) * ureg.dimensionless
        if expression != "percent"
        else ureg.Quantity(1, "percent")
    )


def dimension(label: str) -> str:
    """A comparable name for the dimension of a unit label."""
    if label == "%":
        return "percent"
    if label == "pu":
        return "per unit"
    if label == "degC":
        return "temperature"
    if label == "deg":
        return "angle"
    return _names().get(str(_unit(label).dimensionality), str(_unit(label).dimensionality))


@lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    known = {
        "MW": "power", "MWh": "energy", "Mvar": "reactive power", "MVA": "apparent power", "kV": "voltage",
        "kA": "current", "km": "length", "h": "time", "kg": "mass", "kg/h": "mass flow", "GBP/MWh": "price of energy",
        "GBP/kW": "cost per unit of power", "bar": "pressure", "m/s": "speed", "Hz": "frequency", "GBP": "money",
        "ohm": "resistance", "tCO2e": "emissions", "vehicle": "vehicles", "customer": "customers",
    }  # fmt: skip
    return {str(_unit(label).dimensionality): name for label, name in known.items()}


def compatible(a: str, b: str) -> bool:
    if {a, b} == {"%", "pu"}:
        return True
    return dimension(a) == dimension(b)


def convert(value: float, source: str, target: str) -> float:
    """Convert between unit labels; raise UnitError when the dimensions differ."""
    if source == target:
        return float(value)
    if source == "%" and target == "pu":
        return value / 100
    if source == "pu" and target == "%":
        return value * 100
    if not compatible(source, target):
        raise UnitError(
            f"Cannot use {source} where {target} is needed ({dimension(source)} is not {dimension(target)})"
        )
    if source == "degC" or target == "degC":
        raise UnitError(f"No conversion between {source} and {target}")
    return float((value * _unit(source)).to(_unit(target).units).magnitude / _unit(target).magnitude)
