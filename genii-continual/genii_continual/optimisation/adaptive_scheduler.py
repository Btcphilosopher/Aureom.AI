"""Adaptive stage planning for the 24-hour cycle.

The configured windows (ingestion 00–03, compression 03–06, ...) are the default plan. With dynamic allocation
enabled the planner redistributes time from stages with little work to stages with more, using

* the work actually waiting (new records, new versions, tasks, synthetic candidates), and
* the measured throughput of each stage in earlier cycles (seconds per work unit, from ``stage_runs``),

while every stage keeps at least ``min_window_fraction`` of its configured window, the stage order is preserved and
the plan always fits the cycle. A stage that finishes early hands its remaining time to the next stages
(``allow_early_start``); a stage that overruns is cut at its window end and resumes its unfinished work units in the
next cycle.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select

from ..common.config import STAGE_ORDER
from ..infrastructure.database import Database, StageRunRow


@dataclass
class StagePlan:
    stage: str
    start: datetime
    end: datetime
    expected_work: float
    seconds_per_unit: float | None
    configured_hours: float

    @property
    def hours(self) -> float:
        return (self.end - self.start).total_seconds() / 3600.0

    def to_dict(self) -> dict[str, Any]:
        return {"stage": self.stage, "start": self.start.isoformat(), "end": self.end.isoformat(),
                "hours": round(self.hours, 4), "configured_hours": round(self.configured_hours, 4),
                "expected_work": self.expected_work, "seconds_per_unit": self.seconds_per_unit}


def throughput(db: Database, lookback: int = 5) -> dict[str, float]:
    """Mean compute seconds per completed work unit, per stage, over recent stage runs."""
    out: dict[str, list[float]] = {}
    with db.session() as s:
        rows = s.execute(select(StageRunRow).where(StageRunRow.status == "completed")
                         .order_by(StageRunRow.ended_at.desc()).limit(lookback * len(STAGE_ORDER))).scalars()
        for r in rows:
            if r.work_done > 0 and r.compute_seconds > 0:
                out.setdefault(r.stage, []).append(r.compute_seconds / r.work_done)
    return {k: sum(v) / len(v) for k, v in out.items()}


def plan_cycle(settings: Any, start: datetime, work: dict[str, float], rates: dict[str, float] | None = None,
               cycle_seconds: float = 86400.0) -> list[StagePlan]:
    cfg = settings.cycle
    configured = {s: cfg.stages[s].bounds_hours() for s in STAGE_ORDER}
    total_cfg = sum(e - b for b, e in configured.values())
    scale = cycle_seconds / (total_cfg * 3600.0)
    base = {s: (e - b) * 3600.0 * scale for s, (b, e) in configured.items()}
    if cfg.dynamic_allocation and work:
        rates = rates or {}
        demand = {}
        for s in STAGE_ORDER:
            rate = rates.get(s)
            need = work.get(s, 0.0) * rate if rate else None
            demand[s] = need
        floor = {s: base[s] * cfg.min_window_fraction for s in STAGE_ORDER}
        known = {s: d for s, d in demand.items() if d is not None}
        if known:
            # stages with a known demand get max(floor, demand·1.5), capped at 2× their window; the rest is shared
            # by the remaining stages in proportion to their configured windows.
            alloc = {s: min(2 * base[s], max(floor[s], d * 1.5)) for s, d in known.items()}
            rest = cycle_seconds - sum(alloc.values())
            others = [s for s in STAGE_ORDER if s not in alloc]
            other_base = sum(base[s] for s in others)
            if others and rest > sum(floor[s] for s in others):
                for s in others:
                    alloc[s] = rest * base[s] / other_base
            else:
                alloc = dict(base)
            scale2 = cycle_seconds / sum(alloc.values())
            base = {s: alloc[s] * scale2 for s in STAGE_ORDER}
    plans = []
    cursor = start
    for s in STAGE_ORDER:
        end = cursor + timedelta(seconds=base[s])
        b, e = configured[s]
        plans.append(StagePlan(s, cursor, end, work.get(s, 0.0), (rates or {}).get(s), (e - b) * scale))
        cursor = end
    return plans


def redistribute(plans: list[StagePlan], finished_stage: str, at: datetime) -> list[StagePlan]:
    """A stage finished at ``at``: give its unused time to the remaining stages in proportion to their length."""
    idx = next(i for i, p in enumerate(plans) if p.stage == finished_stage)
    spare = (plans[idx].end - at).total_seconds()
    if spare <= 0:
        return plans
    plans[idx].end = at
    rest = plans[idx + 1:]
    total = sum((p.end - p.start).total_seconds() for p in rest)
    cursor = at
    for p in rest:
        length = (p.end - p.start).total_seconds()
        p.start = cursor
        p.end = cursor + timedelta(seconds=length + spare * (length / total if total else 1 / len(rest)))
        cursor = p.end
    return plans
