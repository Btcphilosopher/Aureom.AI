"""Shared fixtures. All tests run on generated sample data in temporary workspaces, with a small model, so the whole
suite is reproducible (fixed seeds) and runs on a CPU."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]


def small_overrides(workspace: Path) -> dict[str, Any]:
    return {
        "workspace": str(workspace),
        "database": {"url": "sqlite:///{workspace}/genii_continual.db"},
        "cycle": {"mode": "continuous", "time_scale": 1.0},
        "compression": {"neural": {"epochs": 15}, "knowledge": {"epochs": 30}, "zstd_level": 9},
        "learning": {"model": {"d_model": 48, "n_layers": 1, "n_heads": 2, "d_ff": 96, "context": 96},
                     "steps_per_task": 24, "relearning_steps": 16, "batch_size": 12, "warmup_steps": 4},
        "synthetic": {"generators": ["programmatic", "copula"], "per_dataset": 40},
        "stats": {"engine": "python"},
    }


def make_runtime(workspace: Path, **extra: Any) -> Any:
    from genii_continual.common.config import _deep_merge, load_settings
    from genii_continual.core.runtime import Runtime

    settings = load_settings(overrides=_deep_merge(small_overrides(workspace), extra))
    return Runtime(settings)


@pytest.fixture(scope="session")
def arrivals(tmp_path_factory: pytest.TempPathFactory) -> Path:
    sys.path.insert(0, str(ROOT / "samples"))
    import generate_samples

    return generate_samples.main(tmp_path_factory.mktemp("arrivals") / "arrivals")


def deliver(rt: Any, arrivals: Path, cycle: int) -> None:
    inbox = Path(next(s.path for s in rt.settings.sources if s.kind == "directory"))
    src = arrivals / f"cycle_{cycle}"
    for path in src.rglob("*"):
        if path.is_file():
            target = inbox / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def run_stages(rt: Any, stages: list[str]) -> dict[str, Any]:
    """Run the named stages of a (new or resumed) cycle with the real scheduler and engine."""
    from genii_continual.core.cycle_scheduler import CycleScheduler

    scheduler = CycleScheduler(rt, mode="continuous", time_scale=1.0)
    resumed = scheduler._resumable_cycle()
    cycle, plans = resumed if resumed else scheduler._new_cycle()
    status = {}
    for plan in plans:
        if plan.stage in stages:
            status[plan.stage] = scheduler._run_stage(cycle, plan)
    return {"cycle": cycle, "status": status}


@pytest.fixture(scope="session")
def synthesised(tmp_path_factory: pytest.TempPathFactory, arrivals: Path) -> dict[str, Any]:
    """A workspace after cycle 1's ingestion, compression and synthesis stages."""
    rt = make_runtime(tmp_path_factory.mktemp("ws_synth"))
    deliver(rt, arrivals, 1)
    out = run_stages(rt, ["ingestion", "compression", "synthesis"])
    assert set(out["status"].values()) == {"completed"}, out["status"]
    return {"rt": rt, "cycle": out["cycle"]}
