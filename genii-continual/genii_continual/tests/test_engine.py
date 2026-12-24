"""End to end: the scheduler runs whole cycles unattended; promotion is gated (here: manual approval); pause and
resume work from another controller; a failing stage does not stop the cycle; the API exposes real telemetry and
enforces roles; the learning history is reconstructable and every integrity check passes."""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from genii_continual.api.routes import create_app
from genii_continual.core.cycle_scheduler import CycleScheduler
from genii_continual.infrastructure.database import CycleRow, StageRunRow
from genii_continual.reporting.learning_history import reconstruct

from .conftest import deliver, make_runtime

FAST = {"learning": {"steps_per_task": 12, "relearning_steps": 8},
        "synthetic": {"generators": ["programmatic"]}}


def test_full_cycle_manual_promotion_and_api(tmp_path: Path, arrivals: Path, monkeypatch: Any) -> None:
    rt = make_runtime(tmp_path / "ws", synthetic=FAST["synthetic"],
                      learning={**FAST["learning"], "promotion": {"mode": "manual"}})
    deliver(rt, arrivals, 1)
    scheduler = CycleScheduler(rt)
    [result] = scheduler.run(1)
    assert result["status"] == "completed", result
    assert set(result["stages"].values()) == {"completed"}

    client = TestClient(create_app(rt))
    status = client.get("/api/status").json()
    head = status["headline"]
    assert head["total_records_processed"] > 1000 and head["kg_nodes"] > 50 and head["compression_ratio"] > 1
    assert status["cycle"]["stages_completed"] == 8 and len(status["cycle"]["timeline"]) == 8
    waiting = status["awaiting_approval"]
    if waiting:  # passed every gate; manual mode waits for an operator
        assert status["production_model"] is None
        version = waiting[0]["id"]
        assert client.post(f"/api/models/{version}/approve").status_code == 200
        assert client.get("/api/status").json()["production_model"]["id"] == version
        history = reconstruct(rt.db, rt.store, version)
        assert history["all_checkpoints_verified"] and history["steps"][0]["kind"] == "baseline"
        assert any(step["learned"] for step in history["steps"])
    # the baseline was never accepted, so it cannot be restored by rollback
    baseline = rt.db.get_control("model.state", {})["baseline"]
    assert client.post(f"/api/models/{baseline}/rollback").status_code == 409

    report = client.get("/api/reports/1").json()
    assert set(report["sections"]) == {"A_dataset_changes", "B_compression", "C_new_relationships",
                                       "D_new_representations", "E_synthetic_data", "F_training",
                                       "G_knowledge_retained", "H_forgotten_or_degraded", "I_benchmarks",
                                       "J_computational_costs", "K_priorities"}
    assert client.get("/api/reports/1?format=html").text.startswith("<!DOCTYPE html>")
    graph = client.get("/api/knowledge/graph?limit=50").json()
    assert graph["nodes"] and graph["total_nodes"] >= len(graph["nodes"])
    assert client.get("/api/learning").json()["trained"]
    assert client.post("/api/memory/search", json={"query": "melting point", "k": 3}).json()["hits"]
    audit = client.get("/api/audit?limit=5").json()
    assert audit["chain_ok"] and audit["events"] > 10

    # access control: with an operator token configured, requests need it; viewers cannot control
    monkeypatch.setenv(rt.settings.api.token_env, "op-secret")
    monkeypatch.setenv("GENII_CONTINUAL_VIEW_TOKEN", "view-secret")
    secured = TestClient(create_app(rt))
    assert secured.get("/api/status").status_code == 401
    assert secured.get("/api/status", headers={"Authorization": "Bearer view-secret"}).status_code == 200
    assert secured.post("/api/control/pause", json={}, headers={"Authorization": "Bearer view-secret"}).status_code == 403
    assert secured.post("/api/control/pause", json={"reason": "t"},
                        headers={"Authorization": "Bearer op-secret"}).status_code == 200
    secured.post("/api/control/resume", headers={"Authorization": "Bearer op-secret"})


def test_pause_resume_and_stage_failure(tmp_path: Path, arrivals: Path) -> None:
    rt = make_runtime(tmp_path / "ws", **FAST)
    deliver(rt, arrivals, 1)
    scheduler = CycleScheduler(rt)
    observed: dict[str, Any] = {}

    def broken(ctx: Any) -> dict[str, Any]:
        raise RuntimeError("simulated failure in synthetic expansion")

    scheduler.engine.stage_synthetic_expansion = broken  # type: ignore[method-assign]

    def after_stage(cycle: Any, stage: str, status: str, result: Any) -> None:
        if stage == "compression":
            # another controller (CLI/API/dashboard) pauses through the database
            CycleScheduler(rt).pause("test", "inspection")

            def resume_later() -> None:
                time.sleep(1.5)
                with rt.db.session() as s:
                    observed["status_while_paused"] = s.get(CycleRow, cycle.id).status
                CycleScheduler(rt).resume("test")

            threading.Thread(target=resume_later, daemon=True).start()

    scheduler.hooks["after_stage"].append(after_stage)
    rt.settings.cycle.idle_poll_seconds = 0.2
    [result] = scheduler.run(1)
    assert observed["status_while_paused"] == "paused"
    assert result["status"] == "completed_with_errors"
    assert result["stages"]["synthetic_expansion"] == "failed"
    assert all(result["stages"][s] == "completed" for s in ("training", "evaluation", "consolidation"))
    with rt.db.session() as s:
        failed = s.execute(select(StageRunRow).where(StageRunRow.stage == "synthetic_expansion")).scalars().one()
        assert "simulated failure" in failed.error
    ok, _ = rt.db.verify_audit_chain()
    assert ok


PG_URL = os.environ.get("GENII_CONTINUAL_TEST_PG_URL")


@pytest.mark.skipif(not PG_URL, reason="set GENII_CONTINUAL_TEST_PG_URL=postgresql+psycopg://... to run on PostgreSQL")
def test_full_cycle_on_postgresql(tmp_path: Path, arrivals: Path) -> None:
    """The production database: a complete cycle with a failing stage, manual promotion, a daily report and an
    intact audit chain on PostgreSQL (which, unlike SQLite, enforces column lengths and types)."""
    from sqlalchemy import create_engine

    from genii_continual.infrastructure.database import Base

    engine = create_engine(PG_URL)
    Base.metadata.drop_all(engine)  # a clean schema for the test
    engine.dispose()
    rt = make_runtime(tmp_path / "ws", database={"url": PG_URL}, synthetic=FAST["synthetic"],
                      learning={**FAST["learning"], "promotion": {"mode": "manual"}})
    assert rt.db.dialect == "postgresql"
    deliver(rt, arrivals, 1)
    scheduler = CycleScheduler(rt)

    def broken(ctx: Any) -> dict[str, Any]:
        raise RuntimeError("simulated failure")

    scheduler.engine.stage_synthetic_expansion = broken  # type: ignore[method-assign]
    [result] = scheduler.run(1)
    assert result["status"] == "completed_with_errors", result
    assert result["stages"]["synthetic_expansion"] == "failed"
    assert all(v == "completed" for k, v in result["stages"].items() if k != "synthetic_expansion")
    client = TestClient(create_app(rt))
    status = client.get("/api/status").json()
    assert status["engine"]["database"] == "postgresql"
    assert status["headline"]["kg_nodes"] > 50 and status["cycle"]["stages_completed"] == 7
    for model in status["awaiting_approval"]:
        assert client.post(f"/api/models/{model['id']}/approve").status_code == 200
    assert client.get("/api/reports/1").status_code == 200
    assert rt.db.verify_audit_chain()[0]
