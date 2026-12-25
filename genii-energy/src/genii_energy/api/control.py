"""What the Energy Control Centre shows. Every figure says which of the four modes it belongs to and where it comes from.

`simulation` and its replay read a stored dispatch. `live` and `historical` read stored measurements of connectors and
imports. The two are never mixed in one answer.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

from fastapi import APIRouter, Query

from genii_energy import catalogue as cat
from genii_energy.api import shapes
from genii_energy.api.deps import Reader
from genii_energy.connectors.core import aware
from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.engines.generation.studies import GROUPS, group_of
from genii_energy.model.components import Electrolyser, ExternalGrid, Generator, HvdcLink, SolarFarm, Storage, WindFarm
from genii_energy.model.system import EnergySystem
from genii_energy.studies.core import StudyResult

router = APIRouter(prefix="/control-centre", tags=["Control Centre"])
DISPATCHES = ("generation.dispatch", "balance.scenario")
GREEN = {"Offshore wind", "Onshore wind", "Solar", "Hydro", "Biomass"}


def latest(repo: Any, model_id: str, *studies: str) -> t.StudyRun | None:
    """The newest result about the model itself. A study run on figures of its own, such as a national forecast, is none."""
    found = repo.find(t.StudyRun, t.StudyRun.model_id == model_id, t.StudyRun.study.in_(studies), t.StudyRun.state == "done", t.StudyRun.status == "ok", t.StudyRun.scenario_id.is_(None), limit=25)
    return next((r for r in found if (r.result or {}).get("model_digest")), None)


def frames(system: EnergySystem, r: StudyResult) -> dict[str, Any]:
    """Hourly totals of a dispatch by type of plant, from the values of its components."""
    d = r.data
    n = len(d["index"])
    p: dict[str, list[float]] = d["p_mw"]
    groups: dict[str, list[float]] = {}
    zero = [0.0] * n
    add = lambda a, b: [x + (y or 0.0) for x, y in zip(a, b, strict=True)]  # noqa: E731
    green, battery, pumped, imports, exports, carbon, plant, electrolysis = (list(zero) for _ in range(8))
    grid = cat.EMISSION_FACTORS["grid_gb_2026"].value
    for c in system.of(Generator, WindFarm, SolarFarm, Storage, ExternalGrid, HvdcLink):
        if c.id not in p or (isinstance(c, HvdcLink) and c.bus_to is not None):
            continue
        v, g = p[c.id], group_of(c)
        groups[g] = add(groups.get(g, zero), v)
        if g in GREEN:
            green = add(green, v)
        if isinstance(c, Storage):
            if c.technology == "pumped_hydro":
                pumped = add(pumped, v)
            else:
                battery = add(battery, v)
        elif isinstance(c, ExternalGrid | HvdcLink):
            imports, exports = add(imports, [max(x, 0) for x in v]), add(exports, [max(-x, 0) for x in v])
            carbon = add(carbon, [max(x, 0) * grid for x in v])
        else:
            plant = add(plant, v)
            if isinstance(c, Generator):
                rate = cat.FUELS.get(c.fuel, cat.FUELS["none"]).emission_t_per_mwh / c.efficiency
                carbon = add(carbon, [x * rate for x in v])
    kg_h = list(zero)
    for e in system.of(Electrolyser):
        if e.id in p:
            electrolysis = add(electrolysis, p[e.id])
            kg_h = add(kg_h, [1000 * x / e.kwh_per_kg for x in p[e.id]])
    limits = d.get("branch_limit", {})
    loading = {k: [100 * abs(x) / limits[k] if limits.get(k) else 0.0 for x in v] for k, v in d.get("branch_mw", {}).items()}
    soc = {k: v for k, v in d.get("soc_mwh", {}).items()}
    energy = {k: system.get(k, Storage).e_mwh for k in soc if k in system.components}
    supply = add(plant, imports)
    return {
        "index": d["index"], "groups": {g: groups[g] for g in GROUPS if g in groups}, "demand": d["demand_mw"], "price": d["price"], "unserved": d["unserved_mw"],
        "generation": plant, "renewables": green, "nuclear": groups.get("Nuclear", zero), "gas": groups.get("Gas", zero), "battery": battery, "pumped": pumped, "imports": imports, "exports": exports,
        "electrolysis": electrolysis, "hydrogen_kg_h": kg_h, "carbon_g_kwh": [1000 * a / b if b > 0 else None for a, b in zip(carbon, supply, strict=True)],
        "stored_mwh": [sum(v[i] or 0 for v in soc.values()) for i in range(n)], "storage_capacity_mwh": sum(energy.values()),
        "assets": p, "soc": soc, "loading": loading, "flow": d.get("branch_mw", {}), "congested": [sum(v[i] >= 98 for v in loading.values()) for i in range(n)],
    }  # fmt: skip


@router.get("/simulation")
def simulation(repo: Reader, model_id: str, run_id: str | None = None) -> dict[str, Any]:
    """The newest plain dispatch of the model, or a chosen result. Empty until one has run."""
    model = repo.get(t.EnergyModel, model_id)
    run = repo.get(t.StudyRun, run_id) if run_id else latest(repo, model_id, "generation.dispatch") or latest(repo, model_id, *DISPATCHES)
    events = [shapes.row(x) for x in repo.find(t.OperationalEvent, t.OperationalEvent.model_id == model_id, order=t.OperationalEvent.at.desc(), limit=12)]
    out: dict[str, Any] = {"mode": "simulation", "model": shapes.model(model), "synthetic": model.synthetic, "events": events, "run": None, "frames": None, "network": None, "frequency": None, "forecast": None}
    if flow := latest(repo, model_id, "grid.power_flow"):
        r = StudyResult.model_validate(flow.result)
        out["network"] = {"run": shapes.run(flow), "stale": flow.version != model.current_version, "buses": r.data.get("buses", {}), "branches": r.data.get("branches", {}), "kpis": [k.model_dump() for k in r.kpis]}
    if swing := latest(repo, model_id, "balance.frequency_response"):
        out["frequency"] = {"run": shapes.run(swing), "stale": swing.version != model.current_version}
    if ahead := latest(repo, model_id, "demand.forecast"):
        r = StudyResult.model_validate(ahead.result)
        out["forecast"] = {"run": shapes.run(ahead), "stale": ahead.version != model.current_version, "chart": r.charts[0].model_dump() if r.charts else None}
    if run and run.result and run.model_id == model_id:
        r = StudyResult.model_validate(run.result)
        if r.data.get("p_mw") and r.data.get("price"):
            out["run"], out["stale"] = shapes.run(run), run.version != model.current_version
            out["frames"] = frames(repo.system(model_id, run.version), r)
            out["source"] = f"{r.title} by {r.engine.name}"
    return out


QUANTITIES = ("demand", "generation", "frequency", "carbon_intensity", "price", "interconnector_flow", "generation_share", "imbalance", "wind_speed", "irradiance", "temperature")


@router.get("/measured")
def measured(repo: Reader, mode: Literal["live", "historical"], at: datetime | None = None, hours: int = Query(24, ge=1, le=24 * 14)) -> dict[str, Any]:
    """Stored measurements up to a moment.

    `live` holds only series whose newest value is recent, each with its age. `historical` holds everything measured,
    which includes what was live when it was read.
    """
    moment = aware(at) or now()
    out = []
    for s in repo.find(t.Series, t.Series.mode.in_(("live",) if mode == "live" else ("live", "historical")), t.Series.quantity.in_(QUANTITIES), t.Series.synthetic.is_(False), order=t.Series.name, limit=500):
        points = [m for m in repo.values(s.id, moment - timedelta(hours=hours), moment + timedelta(seconds=1), 5000) if m.value is not None]
        if not points:
            continue
        age = (moment - points[-1].at).total_seconds() / 60
        if mode == "live" and age > max(90, 3 * (s.interval_minutes or 30)):
            continue
        out.append({
            "id": s.id, "key": s.key, "name": s.name, "quantity": s.quantity, "unit": s.unit, "region": s.region, "source": s.source, "mode": mode, "fetched_at": s.fetched_at,
            "value": points[-1].value, "at": points[-1].at, "age_minutes": round(age), "points": [[m.at, m.value] for m in points[:: max(1, len(points) // 300)]],
        })  # fmt: skip
    active = [r.key for r in repo.find(t.ConnectorConfig, t.ConnectorConfig.enabled, t.ConnectorConfig.state == "connected")]
    return {"mode": mode, "at": moment, "series": out, "connected": active}
