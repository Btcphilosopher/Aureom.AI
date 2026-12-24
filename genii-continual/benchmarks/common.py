"""Shared set-up for the benchmark scripts: a workspace with the sample arrivals ingested, compressed and synthesised
cycle by cycle (the same stages the engine runs), and the resulting learning tasks in arrival order."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def runtime(workspace: Path, **overrides: Any) -> Any:
    from genii_continual.common.config import _deep_merge, load_settings
    from genii_continual.core.runtime import Runtime

    base = {"workspace": str(workspace), "cycle": {"mode": "continuous"}}
    return Runtime(load_settings(overrides=_deep_merge(base, overrides)))


def prepare(rt: Any, cycles: int = 3, arrivals: Path | None = None) -> list[str]:
    """Deliver each cycle's arrivals and run ingestion, compression and synthesis for it. Idempotent: cycles that
    already exist in the workspace are reused. Returns the cycle ids in order."""
    from sqlalchemy import select

    from genii_continual.core.cycle_scheduler import CycleScheduler
    from genii_continual.infrastructure.database import CycleRow

    arrivals = arrivals or ROOT / "samples" / "arrivals"
    if not arrivals.exists():
        sys.path.insert(0, str(ROOT / "samples"))
        import generate_samples

        generate_samples.main(arrivals)
    with rt.db.session() as s:
        existing = [c.id for c in s.execute(select(CycleRow).order_by(CycleRow.number)).scalars()]
    if len(existing) >= cycles:
        return existing[:cycles]
    inbox = Path(next(src.path for src in rt.settings.sources if src.kind == "directory"))
    ids = list(existing)
    for k in range(len(existing) + 1, cycles + 1):
        src = arrivals / f"cycle_{k}"
        for path in src.rglob("*"):
            if path.is_file():
                target = inbox / path.relative_to(src)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
        scheduler = CycleScheduler(rt, mode="continuous")
        cycle, plans = scheduler._new_cycle()
        for plan in plans:
            if plan.stage in {"ingestion", "compression", "synthesis"}:
                status = scheduler._run_stage(cycle, plan)
                if status != "completed":
                    raise RuntimeError(f"cycle {k} stage {plan.stage}: {status}")
        with rt.db.session() as s:
            row = s.get(CycleRow, cycle.id)
            row.status = "completed"  # the benchmark does its own learning; mark the data cycle finished
        ids.append(cycle.id)
    return ids


def build_tasks(rt: Any, cycle_ids: list[str]) -> list[Any]:
    from genii_continual.ingestion.pipeline import versions_for_cycle
    from genii_continual.learning.tasks import EvaluationVault, TaskBuilder

    vault = EvaluationVault(rt.db, rt.settings.ingestion.holdout_fraction)
    builder = TaskBuilder(rt.db, rt.store, rt.kg, vault, seed=rt.settings.seed)
    tasks = []
    for cid in cycle_ids:
        for version in versions_for_cycle(rt.db, rt.store, cid):
            try:
                task = builder.load("t_" + version.version_id)
            except FileNotFoundError:
                task = builder.build_record_task(version, cid)
            if task is not None:
                tasks.append(task)
        try:
            facts = builder.load("f_" + cid)
        except FileNotFoundError:
            facts = builder.build_fact_task(cid)
        if facts is not None:
            tasks.append(facts)
    return tasks
