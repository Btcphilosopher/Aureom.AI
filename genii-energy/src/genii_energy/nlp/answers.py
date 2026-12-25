"""Answers about the open model and the last result, read from the record."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from genii_energy import catalogue as cat
from genii_energy.fields import is_primary, unit_of
from genii_energy.model.components import (
    Component,
    DistributionNetwork,
    Electrolyser,
    Generator,
    Load,
    SolarFarm,
    Storage,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.nlp import commands as c
from genii_energy.nlp import measured
from genii_energy.studies.core import count, fmt, load_engines, low

if TYPE_CHECKING:
    from genii_energy.nlp.compiler import Compiler

LABEL = {
    "substation": "substation", "bus": "busbar", "line": "line", "transformer": "transformer", "hvdc_link": "HVDC link", "switch": "switch", "shunt": "shunt",
    "external_grid": "grid connection", "generator": "power station", "wind_farm": "wind farm", "solar_farm": "solar farm", "storage": "storage unit",
    "hydrogen_node": "hydrogen node", "electrolyser": "electrolyser", "hydrogen_store": "hydrogen store", "hydrogen_pipeline": "hydrogen pipeline", "load": "demand centre", "distribution_network": "distribution network",
}  # fmt: skip
HELP = (
    "Describe what you want to build, change or calculate. For example: \"Model a 400 MW offshore wind farm connected to the British electricity grid\", \"Add a 40 MW battery\", "
    "\"Assume four hours of storage\", \"Run an N-1 security analysis\" or \"Compare the economics of nuclear, offshore wind and gas generation\"."
)  # fmt: skip


def capacities(s: EnergySystem) -> dict[str, float]:
    out: dict[str, float] = {}
    for x in s.of(WindFarm, SolarFarm, Generator, Storage, Electrolyser):
        if isinstance(x, Generator) and x.condenser:
            continue
        label = (
            ("Offshore wind" if x.offshore else "Onshore wind") if isinstance(x, WindFarm)
            else "Solar" if isinstance(x, SolarFarm)
            else cat.GENERATION[x.technology].label if isinstance(x, Generator)
            else cat.STORAGE[x.technology].label if isinstance(x, Storage)
            else "Electrolysers"
        )  # fmt: skip
        out[label] = out.get(label, 0) + (x.p_ac_mw if isinstance(x, SolarFarm) else x.p_discharge_mw if isinstance(x, Storage) else x.p_max_mw)
    return out


def summary(s: EnergySystem) -> str:
    if not s.components:
        return "The model is empty."
    kinds: dict[str, int] = {}
    for x in s.components.values():
        kinds[x.kind] = kinds.get(x.kind, 0) + 1
    text = f"{s.name} has {count(len(s.components), 'component')}: " + ", ".join(count(n, LABEL.get(k, k), LABEL.get(k, k) + ("es" if k == "switch" else "s")) for k, n in kinds.items()) + ". "
    caps = capacities(s)
    if caps:
        text += "Capacity: " + ", ".join(f"{low(k)} {fmt(v)} MW" for k, v in sorted(caps.items(), key=lambda t: -t[1])) + ". "
    peak = sum(x.p_mw for x in s.of(Load)) + sum(x.p_peak_mw for x in s.of(DistributionNetwork))
    if peak:
        text += f"Peak demand: {fmt(peak)} MW. "
    energy = sum(x.e_mwh for x in s.of(Storage))
    if energy:
        text += f"Storage holds {fmt(energy)} MWh."
    if s.synthetic:
        text += " The model is synthetic."
    return text.strip()


def describe(x: Component, system: EnergySystem | None = None) -> str:
    parts = []
    for name, info in type(x).model_fields.items():
        value = getattr(x, name)
        if name in ("id", "kind", "name", "assumed", "location", "provenance", "protection", "tags", "notes", "status") or value in (None, "", [], {}):
            continue
        if is_primary(info) or name in ("bus", "bus_from", "bus_to", "bus_hv", "bus_lv", "technology", "turbine", "efficiency", "circuits", "units", "sector", "offshore"):
            shown = f"{fmt(value)} {unit_of(info) or ''}".strip() if isinstance(value, int | float) and not isinstance(value, bool) else "yes" if value is True else "no" if value is False else str(value).replace("_", " ")
            if system and isinstance(value, str) and value in system.components:
                shown = system.components[value].name
            parts.append(f"{low(info.title or name.replace('_', ' '))} {shown}")
    text = f"{x.name} ({LABEL.get(x.kind, x.kind)}): " + ", ".join(parts) + "."
    if x.assumed:
        text += f" Assumed: {', '.join(low(type(x).model_fields[f].title or f.replace('_', ' ')) for f in x.assumed if f in type(x).model_fields)}."
    return text


GROUPS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(("generators", "power stations", "power plants", "generating units", "generation"), ("generator", "wind_farm", "solar_farm")),
    **dict.fromkeys(("busbars", "buses"), ("bus",)),
    "interconnectors": ("hvdc_link", "external_grid"),
}
"""Words for several kinds of component at once."""


def answer(a: c.Ask, k: Compiler) -> str:
    s = k.system
    if a.topic == "help":
        return HELP
    if a.topic == "trade":
        return "GENII Energy does not trade. It places no orders and is connected to no market. I can value a contract, optimise a battery or a plant against prices, or measure the risk of a position, for example “Optimise our battery dispatch against electricity market prices”."
    if a.topic == "studies":
        groups: dict[str, list[str]] = {}
        for study in load_engines().values():
            groups.setdefault(study.agent, []).append(low(study.title))
        return "I can run: " + "; ".join(f"{agent}: {', '.join(v)}" for agent, v in sorted(groups.items())) + "."
    if a.topic == "result":
        if not k.session.results:
            return "No study has been run in this conversation."
        r = k.session.results[-1]
        bad = [x for x in r.checks if x.status in ("fail", "warning")]
        return f"{r.title}: {r.summary} " + (f"{count(len(bad), 'check')} need attention: " + "; ".join(f"{x.label} ({x.detail})" for x in bad[:4]) + "." if bad else "All checks pass.")
    if a.topic == "measured":
        text = a.target or ""
        return measured.answer(text, measured.asked(text.lower()) or next((q for q, p in measured.QUANTITIES.items() if re.search(p, text.lower())), "data"), k.session.readings)
    if not s.components:
        return "No model is open. Describe one, or open the demonstration region, Great Britain, Scotland or the 132 kV network."
    if a.topic == "component" and a.target:
        return describe(k.resolve(a.target), s)
    if a.topic == "capacity":
        caps = capacities(s)
        return "Installed capacity: " + ", ".join(f"{low(n)} {fmt(v)} MW" for n, v in sorted(caps.items(), key=lambda t: -t[1])) + f". Together {fmt(sum(caps.values()))} MW." if caps else "The model has no generation or storage."
    if a.topic == "assumptions":
        rows = [f"{x.name}: {', '.join(low(type(x).model_fields[f].title or f) for f in list(x.assumed)[:6] if f in type(x).model_fields)}" for x in s.components.values() if x.assumed]
        return f"{len(rows)} components have assumed values. " + "; ".join(rows[:10]) + ("; and more." if len(rows) > 10 else ".") if rows else "Nothing in the model is assumed."
    if a.topic == "list":
        from genii_energy.nlp.lexicon import mentions

        found = mentions(a.target or "")
        group = GROUPS.get(a.target or "")
        fits = [x for x in s.components.values() if x.kind in group] if group else [x for x in s.components.values() if found and k.is_a(x, found[-1].asset)] if found else list(s.components.values())
        if not fits:
            return f"The model has no {a.target}."
        return f"{count(len(fits), 'component')}: " + ", ".join(x.name for x in fits[:30]) + ("." if len(fits) <= 30 else " and more.")
    return summary(s)
