"""Hydrogen as a real gas: density, compression and flow in pipes. Properties come from CoolProp."""

from __future__ import annotations

import math
from functools import lru_cache

M_H2 = 0.00201588
R = 8.314462618


@lru_cache(maxsize=50_000)
def _prop(out: str, t: float, p: float) -> float:
    from CoolProp.CoolProp import PropsSI

    return float(PropsSI(out, "T", t, "P", p, "Hydrogen"))


def density(p_bar: float, t_c: float = 10.0) -> float:
    """kg/m³"""
    return _prop("D", round(t_c + 273.15, 3), round(p_bar * 1e5, 1))


def compressibility(p_bar: float, t_c: float = 10.0) -> float:
    return p_bar * 1e5 * M_H2 / (density(p_bar, t_c) * R * (t_c + 273.15))


def viscosity(p_bar: float, t_c: float = 10.0) -> float:
    return _prop("V", round(t_c + 273.15, 3), round(p_bar * 1e5, 1))


def compression_kwh_per_kg(
    p_in_bar: float,
    p_out_bar: float,
    *,
    t_c: float = 25.0,
    stages: int | None = None,
    isentropic: float = 0.78,
    drive: float = 0.95,
) -> tuple[float, int]:
    """Electricity to compress a kilogram with cooling between stages, and the number of stages."""
    from CoolProp.CoolProp import PropsSI

    if p_out_bar <= p_in_bar:
        return 0.0, 0
    n = stages or max(1, math.ceil(math.log(p_out_bar / p_in_bar) / math.log(3.0)))
    ratio = (p_out_bar / p_in_bar) ** (1 / n)
    work, p, t = 0.0, p_in_bar * 1e5, t_c + 273.15
    for _ in range(n):
        h1, s1 = PropsSI("H", "T", t, "P", p, "Hydrogen"), PropsSI("S", "T", t, "P", p, "Hydrogen")
        h2 = PropsSI("H", "S", s1, "P", p * ratio, "Hydrogen")
        work += (h2 - h1) / isentropic
        p *= ratio
    return work / 3.6e6 / drive, n


def friction_factor(reynolds: float, relative_roughness: float) -> float:
    """Darcy friction factor: laminar, or Colebrook-White by iteration from Swamee-Jain."""
    if reynolds < 2300:
        return 64 / max(reynolds, 1e-9)
    f = 0.25 / math.log10(relative_roughness / 3.7 + 5.74 / reynolds**0.9) ** 2
    for _ in range(20):
        new = (-2 * math.log10(relative_roughness / 3.7 + 2.51 / (reynolds * math.sqrt(f)))) ** -2
        if abs(new - f) < 1e-12:
            break
        f = new
    return f


def pipe_coefficient(
    length_km: float, diameter_mm: float, roughness_mm: float, flow_kg_s: float, p_mean_bar: float, t_c: float = 10.0
) -> float:
    """K in p1² - p2² = K m |m|, with pressure in bar and flow in kg/s, for isothermal flow."""
    d, temp = diameter_mm / 1000, t_c + 273.15
    area = math.pi * d * d / 4
    re = max(abs(flow_kg_s), 1e-6) * d / (area * viscosity(p_mean_bar, t_c))
    f = friction_factor(re, roughness_mm / diameter_mm)
    return f * length_km * 1000 / d * compressibility(p_mean_bar, t_c) * R / M_H2 * temp / area**2 / 1e10


def outlet_pressure(
    p_in_bar: float,
    flow_kg_s: float,
    length_km: float,
    diameter_mm: float,
    roughness_mm: float = 0.02,
    t_c: float = 10.0,
) -> float | None:
    """Pressure at the end of a pipe in bar, or None when the flow is too large for the pipe."""
    p_out = p_in_bar * 0.95
    for _ in range(60):
        mean = 2 / 3 * (p_in_bar + p_out - p_in_bar * p_out / (p_in_bar + p_out))
        square = (
            p_in_bar**2 - pipe_coefficient(length_km, diameter_mm, roughness_mm, flow_kg_s, mean, t_c) * flow_kg_s**2
        )
        if square <= 1:
            return None
        new = math.sqrt(square)
        if abs(new - p_out) < 1e-9:
            return new
        p_out = 0.5 * (p_out + new)
    return p_out


def velocity(flow_kg_s: float, p_bar: float, diameter_mm: float, t_c: float = 10.0) -> float:
    return flow_kg_s / (density(p_bar, t_c) * math.pi * (diameter_mm / 1000) ** 2 / 4)
