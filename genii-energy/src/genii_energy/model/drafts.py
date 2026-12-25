"""A complete proposal for a component from the few values somebody has given. Everything else is marked as assumed."""

from __future__ import annotations

import math
from typing import Any

from genii_energy.model import build
from genii_energy.model.components import Bus
from genii_energy.model.system import EnergySystem, ModelOperation

SIZE = "A starting value, not a design. Change it"


def _place(system: EnergySystem, id_: str | None) -> tuple[float, float] | None:
    seen = 0
    while id_ and (c := system.components.get(id_)) and seen < 5:
        if c.location:
            return c.location.lon, c.location.lat
        id_, seen = getattr(c, "substation", None) or getattr(c, "bus", None), seen + 1
    return None


def route_km(system: EnergySystem, a: str | None, b: str | None) -> tuple[float, str]:
    """Straight distance plus a fifth, the usual allowance for a real route."""
    p, q = _place(system, a), _place(system, b)
    if p is None or q is None or p == q:
        return 10.0, SIZE
    lat1, lat2 = math.radians(p[1]), math.radians(q[1])
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(math.radians(q[0] - p[0]) / 2) ** 2
    return round(max(1.2 * 2 * 6371 * math.asin(math.sqrt(h)), 0.1), 1), "Straight distance between the two ends plus 20 % for the route"


def draft(system: EnergySystem, kind: str, given: dict[str, Any]) -> ModelOperation:
    """The operation that would add this component."""
    given = {k: v for k, v in given.items() if v is not None and v != ""}
    given.pop("kind", None)
    assumed: dict[str, str] = {}

    def value(field: str, start: Any, why: str = SIZE) -> Any:
        if field not in given:
            assumed[field] = why
        return given.pop(field, start)

    def volts(field: str) -> float:
        bus = system.components.get(str(given.get(field, "")))
        if not isinstance(bus, Bus):
            raise ValueError("Choose the busbar at each end first" if field != "bus" else "Choose a busbar first")
        return bus.v_nom_kv

    def plain(kind: str, name: str, **defaults: Any) -> ModelOperation:
        return build._finish(kind, given, {k: (v, SIZE) for k, v in defaults.items()}, system, None, name)

    match kind:
        case "substation":
            return plain(kind, "Substation")
        case "bus":
            op = build.bus(system, v_nom_kv=value("v_nom_kv", 132.0), **given)
        case "line":
            a, b = volts("bus_from"), volts("bus_to")
            if a != b:
                raise ValueError(f"These busbars have {a:g} kV and {b:g} kV. A line joins busbars of one voltage; use a transformer")
            km, why = route_km(system, given["bus_from"], given["bus_to"])
            op = build.line(system, v_nom_kv=a, length_km=value("length_km", km, why), **given)
        case "transformer":
            hv, lv = volts("bus_hv"), volts("bus_lv")
            if hv == lv:
                raise ValueError("Both busbars have the same voltage. Use a line")
            if hv < lv:
                given["bus_hv"], given["bus_lv"], hv, lv = given["bus_lv"], given["bus_hv"], lv, hv
            op = build.transformer(system, hv_kv=hv, lv_kv=lv, **given)
        case "generator":
            volts("bus")
            op = build.generator(system, technology=value("technology", "ccgt"), p_max_mw=value("p_max_mw", 100.0), **given)
        case "wind_farm":
            volts("bus")
            op = build.wind_farm(system, p_max_mw=value("p_max_mw", 50.0), offshore=value("offshore", False), **given)
        case "solar_farm":
            volts("bus")
            op = build.solar_farm(system, p_ac_mw=value("p_ac_mw", 50.0), **given)
        case "storage":
            volts("bus")
            power, energy = given.pop("p_discharge_mw", None), given.pop("e_mwh", None)
            if power is None and energy is None:
                power = value("p_discharge_mw", 50.0)
            op = build.storage(system, p_mw=power, e_mwh=energy, **given)
        case "electrolyser":
            volts("bus")
            op = build.electrolyser(system, p_max_mw=value("p_max_mw", 20.0), **given)
        case "load":
            volts("bus")
            op = build.load(system, p_mw=value("p_mw", 20.0), **given)
        case "distribution_network":
            volts("bus")
            return plain(kind, "Distribution network", p_peak_mw=30.0)
        case "external_grid":
            volts("bus")
            return plain(kind, "External grid")
        case "hvdc_link":
            volts("bus_from")
            return plain(kind, "HVDC link", p_max_mw=500.0)
        case "shunt":
            volts("bus")
            return plain(kind, "Capacitor bank", q_mvar=50.0)
        case "switch":
            volts("bus")
            if "line" not in given:
                raise ValueError("Choose the line or transformer that the switch opens")
            return plain(kind, "Circuit breaker")
        case "hydrogen_node":
            return plain(kind, "Hydrogen node")
        case "hydrogen_store":
            if "node" not in given:
                raise ValueError("Choose a hydrogen node first")
            return plain(kind, "Hydrogen store", capacity_kg=10_000.0)
        case "hydrogen_pipeline":
            if "node_from" not in given or "node_to" not in given:
                raise ValueError("Choose the hydrogen node at each end first")
            km, why = route_km(system, given["node_from"], given["node_to"])
            length = value("length_km", km, why)
            width = value("diameter_mm", build.pipeline_diameter_mm(1.0), "For 3,600 kg/h at 60 bar and 12 m/s")
            op = plain(kind, "Hydrogen pipeline", length_km=length, diameter_mm=width)
        case _:
            raise ValueError(f"Unknown component kind '{kind}'")
    op.values["assumed"] = {**op.values.get("assumed", {}), **assumed}
    return op
