"""What GENII has learned, scoped to an organisation, a project and optionally a person.

Nothing is recalled across organisations, and nothing recorded in one project is recalled in another.
Mappings and patterns hold names of things, not the values themselves.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select

from ..core.errors import NotFound, PermissionDenied, ValidationFailed
from ..security.audit import AuditLog
from ..security.permissions import Identity, Scope
from ..security.secrets import Vault
from ..storage.database import Database
from ..storage.models import MemoryRecord, new_id, utcnow

KINDS = {
    "workflow": "Executed workflows",
    "field_mapping": "Approved field mappings",
    "template": "Document templates",
    "navigation": "Application navigation patterns",
    "preference": "Organisation preferences",
    "validation_rule": "Validation rules",
    "error_resolution": "Known error resolutions",
    "performance": "Workflow performance",
    "result": "Previous results",
}


class MemoryStore:
    def __init__(self, db: Database, vault: Vault, audit: AuditLog) -> None:
        self.db, self.vault, self.audit = db, vault, audit

    def remember(
        self, org_id: str, kind: str, key: str, value: dict[str, Any], *, project_id: str | None, user_id: str | None = None,
        sensitive: bool = False, source: str = "",
    ) -> str:  # fmt: skip
        """Store or replace one memory. ``project_id=None`` makes it visible to the whole organisation."""
        if kind not in KINDS:
            raise ValidationFailed(f"unknown kind of memory '{kind}'")
        key = key[:300]
        with self.db.session() as s:
            row = s.scalar(
                select(MemoryRecord).where(
                    MemoryRecord.org_id == org_id, MemoryRecord.kind == kind, MemoryRecord.key == key,
                    MemoryRecord.project_id.is_(None) if project_id is None else MemoryRecord.project_id == project_id,
                    MemoryRecord.user_id.is_(None) if user_id is None else MemoryRecord.user_id == user_id,
                )
            )  # fmt: skip
            if row is None:
                row = MemoryRecord(
                    id=new_id("mem"), org_id=org_id, project_id=project_id, user_id=user_id, kind=kind, key=key
                )
                s.add(row)
            row.value, row.sealed, row.source = (
                (None, self.vault.seal(value), source) if sensitive else (value, None, source)
            )
            row.updated_at = utcnow()
            return row.id

    def _open(self, r: MemoryRecord, *, reveal: bool = True) -> dict[str, Any]:
        value = r.value if r.sealed is None else self.vault.open(r.sealed) if reveal else None
        return {
            "id": r.id, "kind": r.kind, "kind_label": KINDS.get(r.kind, r.kind), "key": r.key, "value": value, "sensitive": r.sealed is not None,
            "project_id": r.project_id, "user_id": r.user_id, "source": r.source, "uses": r.uses, "created_at": r.created_at.isoformat(),
            "updated_at": r.updated_at.isoformat(),
        }  # fmt: skip

    def recall(
        self, org_id: str, kind: str, *, project_id: str, user_id: str | None = None, key: str | None = None
    ) -> list[dict[str, Any]]:
        """Memories that apply here: this project's, then organisation-wide ones. Most recent first."""
        q = select(MemoryRecord).where(
            MemoryRecord.org_id == org_id, MemoryRecord.kind == kind,
            or_(MemoryRecord.project_id == project_id, MemoryRecord.project_id.is_(None)),
            or_(MemoryRecord.user_id == user_id, MemoryRecord.user_id.is_(None)) if user_id else MemoryRecord.user_id.is_(None),
        )  # fmt: skip
        if key is not None:
            q = q.where(MemoryRecord.key == key)
        with self.db.session() as s:
            rows = s.scalars(q.order_by(MemoryRecord.project_id.is_(None), MemoryRecord.updated_at.desc())).all()
            for r in rows if key is not None else []:
                r.uses += 1
            return [self._open(r) for r in rows]

    def mappings(self, org_id: str, project_id: str) -> dict[str, str]:
        """Approved form-label to source-label pairs."""
        out: dict[str, str] = {}
        for m in self.recall(org_id, "field_mapping", project_id=project_id):
            out.setdefault(m["key"], str((m["value"] or {}).get("source", "")))
        return {k: v for k, v in out.items() if v}

    def learn_mappings(self, org_id: str, project_id: str, mappings: dict[str, str], source: str) -> int:
        for label, origin in mappings.items():
            self.remember(org_id, "field_mapping", label, {"source": origin}, project_id=project_id, source=source)
        return len(mappings)

    # --- inspection, correction, deletion ---

    def list(
        self,
        identity: Identity,
        *,
        kind: str | None = None,
        project_id: str | None = None,
        text: str = "",
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        q = select(MemoryRecord).where(MemoryRecord.org_id == identity.org_id)
        if not identity.has(Scope.ADMIN):  # one person's preferences are not for colleagues to read
            q = q.where(or_(MemoryRecord.user_id.is_(None), MemoryRecord.user_id == identity.user_id))
        if kind:
            q = q.where(MemoryRecord.kind == kind)
        if project_id:
            q = q.where(MemoryRecord.project_id == project_id)
        if text:
            q = q.where(MemoryRecord.key.icontains(text, autoescape=True))
        with self.db.session() as s:
            return [
                self._open(r, reveal=False) for r in s.scalars(q.order_by(MemoryRecord.updated_at.desc()).limit(limit))
            ]

    def _owned(self, s: Any, identity: Identity, memory_id: str) -> MemoryRecord:
        row: MemoryRecord | None = s.scalar(
            select(MemoryRecord).where(MemoryRecord.org_id == identity.org_id, MemoryRecord.id == memory_id)
        )
        if row is None or (row.user_id not in (None, identity.user_id) and not identity.has(Scope.ADMIN)):
            raise NotFound("no such memory")
        if not identity.has(Scope.AUTOMATION_EDIT):
            raise PermissionDenied("your role cannot change what GENII remembers")
        return row

    def correct(self, identity: Identity, memory_id: str, value: dict[str, Any]) -> dict[str, Any]:
        with self.db.session() as s:
            row = self._owned(s, identity, memory_id)
            if row.sealed is not None:
                row.sealed = self.vault.seal(value)
            else:
                row.value = value
            row.source, row.updated_at = f"corrected by {identity.name or identity.user_id}", utcnow()
            self.audit.record(
                identity.org_id,
                identity.user_id,
                "memory.corrected",
                session=s,
                memory_id=memory_id,
                kind=row.kind,
                key=row.key,
            )
            s.flush()
            return self._open(row, reveal=False)

    def forget(self, identity: Identity, memory_id: str) -> None:
        with self.db.session() as s:
            row = self._owned(s, identity, memory_id)
            self.audit.record(
                identity.org_id,
                identity.user_id,
                "memory.deleted",
                session=s,
                memory_id=memory_id,
                kind=row.kind,
                key=row.key,
            )
            s.delete(row)
