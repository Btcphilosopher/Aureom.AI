"""Make components from a few known values. What is not given comes from the catalogue and is recorded as assumed."""

from __future__ import annotations

import math
from typing import Any

from genii_energy import catalogue as cat
from genii_energy.model.components import KINDS, slug
from genii_energy.model.system import EnergySystem, ModelOperation


def _finish(
    kind: str,
    given: dict[str, Any],
    defaults: dict[str, tuple[Any, str]],
    system: EnergySystem | None,
    id_: str | None,
    name: str,
) -> ModelOperation:
    given = {k: v for k, v in given.items() if v is not None}
    values: dict[str, Any] = {}
    assumed: dict[str, str] = dict(given.pop("assumed", {}))
    for field, (value, reason) in defaults.items():
        if field not in given:
            values[field] = value
            assumed[field] = reason
    values.update(given)
    values["name"] = given.get("name") or name
    wanted = id_ or slug(values["name"])
    values["id"] = system.free_id(wanted) if system else wanted
    if not given.get("name") and values["id"] != wanted:
        values["name"] += " " + values["id"].rsplit("-", 1)[-1]
    values["assumed"] = assumed
    unknown = set(values) - set(KINDS[kind].model_fields)
    if unknown:
        raise ValueError(f"{kind} has no field {', '.join(sorted(unknown))}")
    return ModelOperation(op="add", kind=kind, id=values["id"], values=values)


def bus(system: EnergySystem | None = None, *, v_nom_kv: float, id_: str | None = None, **given: Any) -> ModelOperation:
    # GB practice: within 5 % at 400 kV, 10 % at 275 and 132 kV, 6 % below. Used here as planning limits.
    limits = (0.95, 1.05) if v_nom_kv >= 380 else (0.90, 1.10) if v_nom_kv >= 100 else (0.94, 1.06)
    reason = "Usual planning limits for this voltage; confirm with the network operator"
    given["v_nom_kv"] = v_nom_kv
    defaults = {"v_min_pu": (limits[0], reason), "v_max_pu": (limits[1], reason)}
    return _finish("bus", given, defaults, system, id_, f"{v_nom_kv:g} kV busbar")


def line(
    system: EnergySystem | None = None,
    *,
    bus_from: str,
    bus_to: str,
    length_km: float,
    v_nom_kv: float,
    id_: str | None = None,
    line_type: str | None = None,
    min_ka: float = 0,
    **given: Any,
) -> ModelOperation:
    construction = given.get("construction") or "overhead"
    t = cat.LINE_TYPES[line_type] if line_type else cat.line_type_for(v_nom_kv, construction, min_ka)
    reason = f"{t.label}. {t.source}"
    given |= {"bus_from": bus_from, "bus_to": bus_to, "length_km": length_km, "construction": t.construction}
    defaults = {
        "line_type": (t.key, reason), "r_ohm_per_km": (t.r_ohm_per_km, reason), "x_ohm_per_km": (t.x_ohm_per_km, reason),
        "c_nf_per_km": (t.c_nf_per_km, reason), "r0_ohm_per_km": (t.r0_ohm_per_km, reason),
        "x0_ohm_per_km": (t.x0_ohm_per_km, reason), "c0_nf_per_km": (t.c0_nf_per_km, reason), "max_i_ka": (t.max_i_ka, reason),
    }  # fmt: skip
    return _finish(
        "line", given, defaults, system, id_, f"{v_nom_kv:g} kV {'cable' if t.construction == 'cable' else 'line'}"
    )


def transformer(
    system: EnergySystem | None = None,
    *,
    bus_hv: str,
    bus_lv: str,
    hv_kv: float,
    lv_kv: float,
    id_: str | None = None,
    **given: Any,
) -> ModelOperation:
    t = cat.transformer_type_for(hv_kv, lv_kv)
    reason = f"{t.label}. {t.source}"
    given |= {"bus_hv": bus_hv, "bus_lv": bus_lv}
    sn = given.get("sn_mva") or t.sn_mva
    defaults = {
        "sn_mva": (t.sn_mva, reason), "vk_percent": (t.vk_percent, reason), "vkr_percent": (t.vkr_percent, reason),
        "pfe_kw": (t.pfe_kw * sn / t.sn_mva, reason), "i0_percent": (t.i0_percent, reason), "tap_min": (t.tap_min, reason),
        "tap_max": (t.tap_max, reason), "tap_step_percent": (t.tap_step_percent, reason), "vector_group": (t.vector_group, reason),
    }  # fmt: skip
    return _finish("transformer", given, defaults, system, id_, f"{hv_kv:g}/{lv_kv:g} kV transformer")


def generator(
    system: EnergySystem | None = None,
    *,
    bus: str,
    technology: str,
    p_max_mw: float,
    id_: str | None = None,
    **given: Any,
) -> ModelOperation:
    t = cat.GENERATION[technology]
    reason = f"{t.label}. {t.source}"
    given |= {"bus": bus, "technology": technology, "p_max_mw": p_max_mw}
    q = p_max_mw * 0.5
    defaults = {
        "p_min_mw": (round(t.p_min_pu * p_max_mw, 3), reason), "efficiency": (t.efficiency, reason),
        "ramp_mw_per_h": (t.ramp_pu_per_h * p_max_mw, reason), "min_up_h": (t.min_up_h, reason), "min_down_h": (t.min_down_h, reason),
        "start_cost_gbp": (t.start_cost_gbp_per_mw * p_max_mw, reason), "start_hours": (t.start_hours, reason),
        "availability": (t.availability, reason), "fuel": (t.fuel, reason),
        "variable_opex_gbp_per_mwh": (t.variable_opex_gbp_per_mwh, reason), "inertia_h_s": (t.inertia_h_s, reason),
        "q_min_mvar": (-0.6 * q, "About 0.95 power factor leading. " + cat.REPRESENTATIVE),
        "q_max_mvar": (q, "About 0.9 power factor lagging. " + cat.REPRESENTATIVE),
    }  # fmt: skip
    return _finish("generator", given, defaults, system, id_, t.label)


def wind_farm(
    system: EnergySystem | None = None,
    *,
    bus: str,
    p_max_mw: float,
    offshore: bool,
    id_: str | None = None,
    turbine: str | None = None,
    **given: Any,
) -> ModelOperation:
    if turbine is None:
        turbine = (
            ("offshore_15" if p_max_mw >= 60 else "offshore_10")
            if offshore
            else ("onshore_5" if p_max_mw >= 20 else "onshore_3")
        )
        given.setdefault("assumed", {})["turbine"] = "Generic turbine for this size of farm"
    t = cat.TURBINES[turbine]
    count = given.get("turbines") or max(1, round(p_max_mw / t.rated_mw))
    given |= {"bus": bus, "p_max_mw": p_max_mw, "offshore": offshore, "turbine": turbine, "turbines": count}
    given.setdefault("assumed", {}).setdefault("turbines", f"{p_max_mw:g} MW divided by {t.rated_mw:g} MW turbines")
    site = "Typical site; replace with a measured or modelled wind climate"
    tech = cat.GENERATION["wind_offshore" if offshore else "wind_onshore"]
    defaults = {
        "mean_wind_ms": (9.8 if offshore else 7.6, site), "weibull_k": (2.2 if offshore else 2.0, site),
        "availability": (tech.availability, cat.ILLUSTRATIVE), "spacing_d": (8.0 if offshore else 6.0, "Usual spacing"),
        "electrical_loss": (0.035 if offshore else 0.02, cat.ILLUSTRATIVE),
    }  # fmt: skip
    return _finish("wind_farm", given, defaults, system, id_, "Offshore wind farm" if offshore else "Onshore wind farm")


def solar_farm(
    system: EnergySystem | None = None, *, bus: str, p_ac_mw: float, id_: str | None = None, **given: Any
) -> ModelOperation:
    given |= {"bus": bus, "p_ac_mw": p_ac_mw}
    defaults = {
        "p_dc_mw": (round(1.25 * p_ac_mw, 3), "DC to AC ratio of 1.25"),
        "tilt_deg": (30.0, "Near the best fixed tilt for Britain"), "azimuth_deg": (180.0, "Facing south"),
    }  # fmt: skip
    return _finish("solar_farm", given, defaults, system, id_, "Solar farm")


def storage(
    system: EnergySystem | None = None,
    *,
    bus: str,
    p_mw: float | None = None,
    e_mwh: float | None = None,
    technology: str = "lithium_ion",
    id_: str | None = None,
    **given: Any,
) -> ModelOperation:
    """Power and energy are separate. When one is missing it is derived from the usual duration and marked as assumed."""
    t = cat.STORAGE[technology]
    assumed = given.setdefault("assumed", {})
    if p_mw is None and e_mwh is None:
        raise ValueError("A storage unit needs its power in MW and its energy in MWh")
    if e_mwh is None:
        e_mwh = p_mw * t.typical_hours  # type: ignore[operator]
        assumed["e_mwh"] = f"{t.typical_hours:g} hours, usual for {t.label.lower()}. Energy was not given"
    if p_mw is None:
        p_mw = e_mwh / t.typical_hours
        assumed["p_discharge_mw"] = f"{t.typical_hours:g} hours, usual for {t.label.lower()}. Power was not given"
    given |= {"bus": bus, "technology": technology, "p_discharge_mw": p_mw, "e_mwh": e_mwh}
    reason = f"{t.label}. {t.source}"
    defaults = {
        "p_charge_mw": (p_mw, "Same as the discharge power"), "charge_efficiency": (t.charge_efficiency, reason),
        "discharge_efficiency": (t.discharge_efficiency, reason), "soc_min": (t.soc_min, reason), "soc_max": (t.soc_max, reason),
        "self_discharge_per_day": (t.self_discharge_per_day, reason), "auxiliary_mw": (round(t.auxiliary_pu * p_mw, 4), reason),
        "soc_initial": (0.5, "Half full at the start"),
    }  # fmt: skip
    label = (
        "Pumped hydro"
        if technology == "pumped_hydro"
        else "Battery"
        if technology in ("lithium_ion", "sodium_ion", "flow", "solid_state", "lead_acid")
        else t.label
    )
    return _finish("storage", given, defaults, system, id_, label)


def electrolyser(
    system: EnergySystem | None = None,
    *,
    bus: str,
    p_max_mw: float,
    technology: str = "pem",
    id_: str | None = None,
    **given: Any,
) -> ModelOperation:
    t = cat.ELECTROLYSERS[technology]
    reason = f"{t.label}. {t.source}"
    given |= {"bus": bus, "p_max_mw": p_max_mw, "technology": technology}
    defaults = {
        "kwh_per_kg": (t.system_kwh_per_kg, reason), "min_load": (t.min_load, reason), "pressure_bar": (t.pressure_bar, reason),
        "water_l_per_kg": (t.water_l_per_kg, reason), "availability": (t.availability, reason),
    }  # fmt: skip
    return _finish("electrolyser", given, defaults, system, id_, f"{t.label} electrolyser")


def load(
    system: EnergySystem | None = None, *, bus: str, p_mw: float, id_: str | None = None, **given: Any
) -> ModelOperation:
    given |= {"bus": bus, "p_mw": p_mw}
    pf, lf = {
        "industrial": (0.95, 0.8),
        "data_centre": (0.98, 0.85),
        "residential": (0.98, 0.45),
        "commercial": (0.96, 0.5),
    }.get(given.get("sector", ""), (0.97, 0.6))
    defaults = {
        "power_factor": (pf, "Usual for this kind of demand"),
        "load_factor": (lf, "Usual for this kind of demand"),
    }
    return _finish(
        "load",
        given,
        defaults,
        system,
        id_,
        f"{given['sector'].replace('_', ' ').capitalize()} demand" if given.get("sector") else "Demand",
    )


def pipeline_diameter_mm(kg_per_s: float, pressure_bar: float = 60.0, velocity_ms: float = 12.0) -> float:
    """Inner diameter for a design velocity, from the ideal-gas density with a compressibility of 1.03."""
    density = pressure_bar * 1e5 * 0.002016 / (1.03 * 8.314 * 283.15)
    exact = 1000 * math.sqrt(4 * kg_per_s / (math.pi * density * velocity_ms))
    sizes = [100, 150, 200, 250, 300, 350, 400, 450, 500, 600, 700, 750, 900, 1050, 1200, 1400]
    return float(next((s for s in sizes if s >= exact), sizes[-1]))
