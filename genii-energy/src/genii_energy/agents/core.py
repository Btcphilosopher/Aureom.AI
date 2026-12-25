"""What an agent is: a field, the studies it owns, what it checks in the model, and whom it hands over to.

Agents do not talk in prose. They exchange typed messages about one model version, and every number in a message comes from
a study result.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import Field

from genii_energy.fields import Strict
from genii_energy.model.components import (
    DistributionNetwork,
    Electrolyser,
    ExternalGrid,
    Generator,
    HydrogenNode,
    Load,
    SolarFarm,
    Storage,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.model.validation import validate
from genii_energy.studies.core import Study, StudyResult, count, fmt, load_engines


class Message(Strict):
    """One message between agents."""

    sender: str
    receiver: str
    kind: Literal["request", "result", "finding", "handover"]
    subject: str
    study: str | None = None
    body: dict[str, Any] = Field(default_factory=dict)


class Finding(Strict):
    agent: str
    level: Literal["info", "warning", "critical"]
    text: str
    component: str | None = None
    study: str | None = None


class Handover(Strict):
    """A next step in another field, as an instruction the user can send."""

    sender: str
    receiver: str
    reason: str
    study: str
    instruction: str


class Verdict(Strict):
    """What the validation agent says about a result."""

    status: Literal["pass", "warning", "fail"]
    reasons: list[str]
    checks: int
    usable: bool
    maturity: Literal["simulated"] | None = Field(None, description="Highest maturity the run supports for its model version")


Rule = tuple[str, Callable[[StudyResult, EnergySystem | None], bool], str, str, str]


@dataclass(frozen=True)
class Agent:
    key: str
    title: str
    mission: str
    fields: tuple[str, ...] = ()
    """Prefixes of the studies it owns, beyond those that name it."""
    review: Callable[[EnergySystem], list[Finding]] = field(default=lambda _: [])

    @property
    def studies(self) -> list[Study]:
        return [s for s in load_engines().values() if s.agent == self.key or any(s.id.startswith(p) for p in self.fields)]


def _finding(agent: str, level: Literal["info", "warning", "critical"], text: str, component: str | None = None) -> Finding:
    return Finding(agent=agent, level=level, text=text, component=component)


# --- What each agent reads off the model without a calculation ---


def _grid(s: EnergySystem) -> list[Finding]:
    out = [_finding("grid", "critical" if f.level == "error" else "warning", f.message, f.component) for f in validate(s) if f.level in ("error", "warning")]
    return out


def _balance(s: EnergySystem) -> list[Finding]:
    firm = sum(g.p_max_mw for g in s.of(Generator) if not g.condenser) + sum(x.import_max_mw or 0 for x in s.of(ExternalGrid)) + sum(x.p_discharge_mw for x in s.of(Storage))
    peak = sum(x.p_mw for x in s.of(Load)) + sum(x.p_peak_mw for x in s.of(DistributionNetwork))
    if peak and firm < peak:
        return [_finding("balance", "warning", f"Firm capacity with full import is {fmt(firm)} MW against a peak demand of {fmt(peak)} MW")]
    return []


def _storage(s: EnergySystem) -> list[Finding]:
    return [_finding("storage", "info", f"The energy of {x.name} is assumed: {fmt(x.e_mwh)} MWh", x.id) for x in s.of(Storage) if "e_mwh" in x.assumed]


def _renewables(s: EnergySystem) -> list[Finding]:
    return [_finding("renewables", "info", f"The wind speed at {x.name} is assumed, not measured", x.id) for x in s.of(WindFarm) if "mean_wind_ms" in x.assumed]


def _hydrogen(s: EnergySystem) -> list[Finding]:
    made = {x.node for x in s.of(Electrolyser)}
    if any(x.demand_kg_per_h for x in s.of(HydrogenNode)) and not made - {None}:
        return [_finding("hydrogen", "warning", "Hydrogen is used but no electrolyser supplies the hydrogen network")]
    return []


AGENTS: dict[str, Agent] = {
    a.key: a
    for a in (
        Agent("grid", "Grid agent", "Power flow, faults, contingencies, voltage and rotor-angle stability, harmonics and protection", review=_grid),
        Agent("transmission", "Transmission agent", "Lines, cables, HVDC, transfer capability and connections"),
        Agent("distribution", "Distribution agent", "Three-phase feeders, voltage regulation, embedded generation, electric vehicles and heat pumps"),
        Agent("generation", "Generation agent", "Unit commitment, economic dispatch and thermal plant"),
        Agent("renewables", "Renewables agent", "Wind, solar, hydro and marine resource and output", review=_renewables),
        Agent("storage", "Storage agent", "Batteries, pumped hydro and other storage: sizing, dispatch and ageing", review=_storage),
        Agent("hydrogen", "Hydrogen agent", "Production, compression, storage, transport and use of hydrogen", review=_hydrogen),
        Agent("balance", "Balance agent", "Demand and supply, reserve, frequency and adequacy", review=_balance),
        Agent("demand", "Demand agent", "Short and long-term demand forecasts"),
        Agent("markets", "Markets agent", "Market clearing, congestion prices, spreads and capacity auctions"),
        Agent("trading", "Trading agent", "Contracts, hedging, exposure and revenue. Analysis only: it places no orders"),
        Agent("microgrid", "Microgrid agent", "Islanding, black start, design and control of microgrids"),
        Agent("industrial", "Industrial agent", "Processes, heat, steam and electrification of industry"),
        Agent("planning", "Planning agent", "Network and generation investment, and project economics", ("economics.",)),
        Agent("carbon", "Carbon agent", "Emissions of systems, sites and projects, and pathways"),
        Agent("validation", "Validation agent", "Checks every result before it is shown, and decides what a run supports"),
    )
}


def get_agent(key: str) -> Agent:
    return AGENTS[key]


def owner(study: str) -> Agent:
    return AGENTS[load_engines()[study].agent]


# --- Hand over ---


def _failed(*words: str) -> Callable[[StudyResult, EnergySystem | None], bool]:
    return lambda r, _: any(c.status in ("fail", "warning") and any(w in f"{c.key} {c.label}".lower() for w in words) for c in r.checks)


def _positive(key: str, above: float = 0.0) -> Callable[[StudyResult, EnergySystem | None], bool]:
    return lambda r, _: any(k.key == key and isinstance(k.value, int | float) and k.value > above for k in r.kpis)


def _has(*kinds: type) -> Callable[[StudyResult, EnergySystem | None], bool]:
    return lambda _, s: s is not None and any(True for _ in s.of(*kinds))


def _ok(r: StudyResult, _: EnergySystem | None) -> bool:
    return r.status == "ok"


RULES: list[tuple[str, Callable[[StudyResult, EnergySystem | None], bool], str, str, str]] = [
    # study, condition, reason, instruction, study the instruction asks for
    ("grid.power_flow", _failed("voltage", "loading", "import"), "Limits are violated", "Plan network reinforcement for the next 10 years at 2% demand growth", "planning.reinforcement"),
    ("grid.power_flow", _has(Load, DistributionNetwork), "The intact network is only half the picture", "Run an N-1 security analysis", "grid.contingency"),
    ("grid.power_flow", _has(Load), "One hour says nothing about the day", "Dispatch the system for the next 24 hours", "generation.dispatch"),
    ("grid.contingency", _failed("outage", "secure", "n-1", "single"), "An outage breaks limits", "Plan network reinforcement for the next 10 years at 2% demand growth", "planning.reinforcement"),
    ("grid.contingency", _ok, "Room for more generation follows from the same limits", "Where can we connect more generation?", "planning.hosting_capacity"),
    ("grid.short_circuit", _ok, "Fault levels decide how strong the network is", "How close is this network to voltage collapse?", "grid.voltage_stability"),
    ("generation.dispatch", _failed("demand is served", "reserve"), "Demand or reserve is short", "What is the loss of load expectation of this system?", "balance.adequacy"),
    ("generation.dispatch", _has(WindFarm, SolarFarm), "The mix of each hour sets its emissions", "Show the hourly carbon intensity of our system and the cleanest hours", "carbon.grid_intensity"),
    ("generation.dispatch", _has(WindFarm), "The dispatch assumed usual wind", "Simulate a prolonged period of low wind generation", "balance.scenario"),
    ("balance.scenario", _ok, "A single scenario is no probability", "What is the loss of load expectation of this system?", "balance.adequacy"),
    ("balance.adequacy", _ok, "Losing the largest unit is the hardest moment", "Simulate frequency after losing the largest unit", "balance.frequency_response"),
    ("demand.forecast", _has(Load), "The forecast can drive the dispatch", "Dispatch the system for the next 48 hours", "generation.dispatch"),
    ("renewables.wind_farm", _ok, "Energy yield decides the economics", "What is the IRR of a {mw} MW {place} wind farm at £75/MWh?", "economics.project"),
    ("renewables.solar_farm", _ok, "Energy yield decides the economics", "Calculate the LCOE of a {mw} MW solar farm at 6% discount rate", "economics.project"),
    ("storage.battery_design", _ok, "Revenue depends on dispatch against prices", "Optimise our battery dispatch against electricity market prices", "storage.battery_dispatch"),
    ("storage.battery_dispatch", _ok, "A year of prices shows the spread of revenue", "What revenue does a {mw} MW battery earn in the market in a year?", "trading.revenue"),
    ("hydrogen.electrolyser", _ok, "The electricity price dominates the cost", "What electricity price makes hydrogen break even at £4/kg?", "economics.hydrogen"),
    ("hydrogen.operation", _ok, "The electricity price dominates the cost", "What electricity price makes hydrogen break even at £4/kg?", "economics.hydrogen"),
    ("hydrogen.pipeline", _ok, "Pressure at entry needs compression", "Compress {kg} kg/h of hydrogen from 30 bar to {bar} bar", "hydrogen.compression"),
    ("economics.project", _ok, "The same project displaces emissions", "How much CO2 does a {mw} MW {plant} avoid?", "carbon.avoided"),
    ("economics.compare", _ok, "Cost alone does not choose a mix", "Plan the generation mix for the next 20 years with a carbon target of 15 g/kWh", "planning.expansion"),
    ("microgrid.simulate", _ok, "Sizes can be optimised", "Find the cheapest microgrid for a {load} MW site that survives 12 hours without the grid", "microgrid.design"),
    ("markets.clear", _ok, "Prices follow their drivers", "What does a higher gas price do to the power market?", "markets.simulate"),
    ("transmission.connection_impact", _ok, "A new load changes the security of the network", "Run an N-1 security analysis", "grid.contingency"),
    ("planning.reinforcement", _ok, "Reinforcement should make the network secure", "Run an N-1 security analysis", "grid.contingency"),
]  # fmt: skip


def _facts(r: StudyResult, s: EnergySystem | None) -> dict[str, Any]:
    """Sizes for the instruction, from the inputs of the result or from the component it studied."""
    i = r.inputs
    x = s.components.get(i.get("farm") or i.get("battery") or "") if s else None
    mw = getattr(x, "p_max_mw", None) or getattr(x, "p_ac_mw", None) or getattr(x, "p_discharge_mw", None) or i.get("p_max_mw") or i.get("p_ac_mw") or i.get("p_mw") or 50
    offshore = getattr(x, "offshore", None) if x is not None else i.get("offshore")
    tech = str(i.get("technology", ""))
    plant = {"wind_offshore": "offshore wind farm", "wind_onshore": "onshore wind farm", "solar_pv": "solar farm", "nuclear": "nuclear plant"}.get(tech, "offshore wind farm")
    return {"mw": f"{mw:g}", "place": "offshore" if offshore is not False else "onshore", "plant": plant, "load": f"{i.get('load_mw') or 20:g}", "kg": f"{(i.get('flow_t_per_day') or 12) * 1000 / 24:.0f}", "bar": f"{i.get('p_in_bar') or 70:g}"}


def handovers(result: StudyResult, system: EnergySystem | None, done: set[str] = frozenset()) -> list[Handover]:  # type: ignore[assignment]
    """Next steps that follow from a result. At most three, violated limits first."""
    out: list[Handover] = []
    studies = load_engines()
    for study, holds, reason, instruction, next_ in RULES:
        if study != result.study or next_ in done or any(h.study == next_ for h in out):
            continue
        if studies[next_].needs_model and (system is None or not system.components):
            continue
        if holds(result, system):
            out.append(Handover(sender=studies[study].agent, receiver=studies[next_].agent, reason=reason, study=next_, instruction=instruction.format(**_facts(result, system))))
    return out[:3]


# --- Validation ---


def examine(result: StudyResult, system: EnergySystem | None = None) -> Verdict:
    """Whether a result can be shown as an answer, and what it supports."""
    reasons = []
    study = load_engines().get(result.study)
    if result.status != "ok":
        reasons.append({"infeasible": "No solution satisfies all constraints", "not_converged": "The solver did not converge", "failed": "The calculation failed"}[result.status])
    if not result.checks:
        reasons.append("The result has no checks")
    if study and study.needs_model and system is not None and result.model_digest != system.digest():
        reasons.append("The result belongs to another version of the model")
    if result.started_at is None:
        reasons.append("The result was not made by the study runner")
    broken = len(reasons)
    for c in result.checks:
        if c.status in ("fail", "warning"):
            reasons.append(f"{c.label}: {c.detail}" if c.detail else c.label)
    status = "fail" if broken else result.verdict
    return Verdict(status=status, reasons=reasons, checks=len(result.checks), usable=not broken, maturity="simulated" if status == "pass" and study and study.needs_model else None)


# --- A joint study of the whole model ---


def assessment(s: EnergySystem) -> list[tuple[str, dict[str, Any], str]]:
    """The studies that together describe a system: each agent whose field the model touches contributes one."""
    out: list[tuple[str, dict[str, Any], str]] = [("grid.power_flow", {}, "Voltages, loading and losses of the intact network")]
    if len(s.components) < 400:
        out.append(("grid.contingency", {}, "Every single outage"))
    out.append(("grid.short_circuit", {}, "Fault levels at every busbar"))
    if any(True for _ in s.of(Load, DistributionNetwork)):
        out.append(("generation.dispatch", {"hours": 24}, "A day of operation at least cost"))
        if any(True for _ in s.of(Generator, WindFarm)):
            out.append(("balance.frequency_response", {}, "Loss of the largest unit"))
        out.append(("carbon.grid_intensity", {}, "Emissions of each hour"))
    if any(True for _ in s.of(Electrolyser)) and any(True for _ in s.of(HydrogenNode)):
        out.append(("hydrogen.network", {}, "Pressures in the hydrogen network"))
    return out


def review(s: EnergySystem) -> list[Finding]:
    """What all agents read off the model before any calculation."""
    return [f for a in AGENTS.values() for f in a.review(s)]


def describe(result: StudyResult) -> str:
    bad = sum(1 for c in result.checks if c.status in ("fail", "warning"))
    return f"{result.title}: {result.status}, {count(len(result.checks), 'check')}" + (f", {bad} to look at" if bad else ", all passed")
