"""Model checkpoints: content-hashed, recorded with their training provenance, promotable and reversible.

Exactly one model version has status ``production`` at a time. Promotion happens only through
``LearningController`` after independent validation; ``rollback`` restores any earlier accepted version.
"""

from __future__ import annotations

import io
from typing import Any

import torch
from sqlalchemy import select

from ..common.hashing import sha256_bytes
from ..common.ids import new_id, utcnow
from .database import Database, ModelVersionRow
from .object_store import ObjectStore


class CheckpointManager:
    def __init__(self, db: Database, store: ObjectStore) -> None:
        self.db = db
        self.store = store

    def save(self, adapter: Any, *, parent_id: str | None, cycle_id: str | None, config: dict[str, Any],
             provenance: dict[str, Any], status: str = "candidate", extra_state: dict[str, Any] | None = None,
             n_parameters_updated: int = 0) -> str:
        version_id = new_id("mv")
        payload = {"model": adapter.state_dict(), "extra": extra_state or {}, "adapter": adapter.name,
                   "config": config, "lora": bool(getattr(adapter, "has_lora", lambda: False)())}
        buffer = io.BytesIO()
        torch.save(payload, buffer)
        data = buffer.getvalue()
        key = f"checkpoints/{version_id}.pt"
        self.store.put(key, data)
        with self.db.session() as s:
            s.add(ModelVersionRow(
                id=version_id, parent_id=parent_id, adapter=adapter.name, status=status, checkpoint_key=key,
                param_hash=adapter.param_hash(), n_parameters=adapter.n_parameters(),
                n_parameters_updated=n_parameters_updated, config_json=config,
                provenance_json={**provenance, "checkpoint_sha256": sha256_bytes(data)}, cycle_id=cycle_id,
                created_at=utcnow(),
            ))
        self.db.audit("engine", "checkpoint.save", version_id, parent=parent_id, status=status,
                      sha256=sha256_bytes(data))
        return version_id

    def load_payload(self, version_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            row = s.get(ModelVersionRow, version_id)
            if row is None or not row.checkpoint_key:
                raise KeyError(f"no checkpoint for model version {version_id}")
            key = row.checkpoint_key
            expected = row.provenance_json.get("checkpoint_sha256")
        data = self.store.get(key)
        if expected and sha256_bytes(data) != expected:
            raise RuntimeError(f"checkpoint {version_id} does not match its recorded hash")
        return torch.load(io.BytesIO(data), weights_only=False)

    def load_into(self, adapter: Any, version_id: str) -> dict[str, Any]:
        payload = self.load_payload(version_id)
        adapter.load_state_dict(payload["model"])
        return payload

    def production(self) -> ModelVersionRow | None:
        with self.db.session() as s:
            return s.execute(select(ModelVersionRow).where(ModelVersionRow.status == "production")
                             .order_by(ModelVersionRow.created_at.desc())).scalars().first()

    def get(self, version_id: str) -> ModelVersionRow | None:
        with self.db.session() as s:
            return s.get(ModelVersionRow, version_id)

    def history(self, limit: int = 100) -> list[ModelVersionRow]:
        with self.db.session() as s:
            return list(s.execute(select(ModelVersionRow).order_by(ModelVersionRow.created_at.desc())
                                  .limit(limit)).scalars())

    def set_status(self, version_id: str, status: str, decision: dict[str, Any] | None = None,
                   metrics: dict[str, Any] | None = None, objective: float | None = None) -> None:
        with self.db.session() as s:
            row = s.get(ModelVersionRow, version_id)
            if row is None:
                raise KeyError(version_id)
            if status == "production":
                for other in s.execute(select(ModelVersionRow).where(ModelVersionRow.status == "production")).scalars():
                    if other.id != version_id:
                        other.status = "archived"
            row.status = status
            if decision is not None:
                row.decision_json = decision
            if metrics is not None:
                row.metrics_json = metrics
            if objective is not None:
                row.objective = objective
        self.db.audit("engine", f"model.{status}", version_id, **(decision or {}))

    def rollback(self, version_id: str, actor: str = "operator") -> None:
        """Make an earlier version production again. Only versions that were once accepted may be restored."""
        row = self.get(version_id)
        if row is None:
            raise KeyError(version_id)
        if row.status not in {"archived", "production"}:
            raise ValueError(f"version {version_id} was never accepted (status {row.status}); refusing to roll back")
        self.set_status(version_id, "production", decision={"rollback_by": actor, "at": utcnow().isoformat()})
