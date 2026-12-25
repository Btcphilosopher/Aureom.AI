"""Everything the platform stores, for one organisation at a time.

A `Repository` is made for one organisation and adds that condition to every query. There is no way to ask it for a row of
another organisation: such a row does not exist for it.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any, TypeVar

from sqlalchemy import Select, delete, func, insert, select, update
from sqlalchemy.orm import Session

from genii_energy.db import tables as t
from genii_energy.db.base import new_id, now
from genii_energy.model.system import EnergySystem, ModelOperation, diff
from genii_energy.security.roles import MATURITY, rank
from genii_energy.studies.core import StudyResult, load_engines

R = TypeVar("R")
GENESIS = "0" * 64


class NotFound(LookupError):
    pass


class Conflict(RuntimeError):
    """The object changed since it was read."""


class Repository:
    def __init__(self, session: Session, organisation_id: str, user_id: str | None = None, actor: str = "system") -> None:
        self.s, self.org, self.user_id, self.actor = session, organisation_id, user_id, actor

    # --- Reading ---

    def query(self, table: type[R]) -> Select[tuple[R]]:
        return select(table).where(table.organisation_id == self.org)  # type: ignore[attr-defined]

    def get(self, table: type[R], id_: str | None, lock: bool = False) -> R:
        q = self.query(table).where(table.id == id_)  # type: ignore[attr-defined]
        row = self.s.scalar(q.with_for_update() if lock else q)
        if row is None:
            raise NotFound(f"There is no such {table.__tablename__.rstrip('s').replace('_', ' ')}")  # type: ignore[attr-defined]
        return row

    def find(self, table: type[R], *where: Any, order: Any = None, limit: int = 200, offset: int = 0) -> list[R]:
        q = self.query(table).where(*where)
        return list(self.s.scalars(q.order_by(order if order is not None else table.created_at.desc()).limit(limit).offset(offset)))  # type: ignore[attr-defined]

    def add(self, row: R) -> R:
        row.organisation_id = self.org  # type: ignore[attr-defined]
        self.s.add(row)
        self.s.flush()
        return row

    # --- Audit ---

    def audit(self, action: str, object_type: str = "", object_id: str = "", **detail: Any) -> None:
        """Append to the organisation's hash chain. Each record seals the one before it."""
        self.s.execute(select(t.Organisation.id).where(t.Organisation.id == self.org).with_for_update())
        last = self.s.scalar(select(t.AuditRecord).where(t.AuditRecord.organisation_id == self.org).order_by(t.AuditRecord.number.desc()).limit(1))
        row = t.AuditRecord(
            organisation_id=self.org, number=(last.number if last else 0) + 1, at=now(), user_id=self.user_id, actor=self.actor,
            action=action, object_type=object_type, object_id=object_id, detail=json.loads(json.dumps(detail, default=str)), previous_hash=last.hash if last else GENESIS, hash="",
        )  # fmt: skip
        row.hash = seal(row)
        self.s.add(row)
        self.s.flush()

    def verify_audit(self) -> tuple[int, int | None]:
        """How many records there are, and the first one that does not fit the chain."""
        previous, n = GENESIS, 0
        for row in self.s.scalars(select(t.AuditRecord).where(t.AuditRecord.organisation_id == self.org).order_by(t.AuditRecord.number)):
            n += 1
            if row.number != n or row.previous_hash != previous or row.hash != seal(row):
                return n, row.number
            previous = row.hash
        return n, None

    def changed(self, topic: str, object_id: str, **detail: Any) -> None:
        self.s.add(t.Change(organisation_id=self.org, at=now(), topic=topic, object_id=object_id, detail=detail))

    # --- Models ---

    def create_model(self, system: EnergySystem, name: str = "", template: str | None = None, summary: str = "Created", operations: list[ModelOperation] | None = None) -> t.EnergyModel:
        model = self.add(t.EnergyModel(name=name or system.name, description=system.description, template=template, synthetic=system.synthetic, created_by=self.user_id, updated_at=now(), current_version=1))
        self._version(model, 1, None, system, operations or [], summary)
        self.audit("model.create", "model", model.id, name=model.name, template=template)
        return model

    def _version(self, model: t.EnergyModel, number: int, parent: int | None, system: EnergySystem, operations: list[ModelOperation], summary: str) -> t.ModelVersion:
        given = any(not x.assumed for x in system.components.values() if x.kind not in ("bus", "substation"))
        version = self.add(
            t.ModelVersion(
                model_id=model.id, number=number, parent=parent, document=system.model_dump(mode="json"), digest=system.digest(), operations=[o.model_dump(mode="json") for o in operations],
                summary=summary[:2000], maturity="preliminary" if given else "conceptual", author_id=self.user_id, author=self.actor,
            )
        )  # fmt: skip
        self._project(model, number, system)
        self.changed("model", model.id, version=number)
        return version

    def _project(self, model: t.EnergyModel, number: int, system: EnergySystem) -> None:
        """Rewrite the asset rows, so that SQL always describes the current version."""
        self.s.execute(delete(t.Asset).where(t.Asset.model_id == model.id))
        assets, typed = [], {}
        for x in system.components.values():
            id_ = new_id()
            assets.append({
                "id": id_, "created_at": now(), "organisation_id": self.org, "model_id": model.id, "version": number, "component_id": x.id, "kind": x.kind, "name": x.name, "status": x.status,
                "source": x.provenance.source, "lon": x.location.lon if x.location else None, "lat": x.location.lat if x.location else None,
            })  # fmt: skip
            table = t.TYPED[x.kind]
            document = x.model_dump(mode="json")
            typed.setdefault(x.kind, []).append({"asset_id": id_, **{c.name: document.get(c.name) for c in table.columns if c.name != "asset_id"}})
        if assets:
            self.s.execute(insert(t.Asset), assets)
        for kind, rows in typed.items():
            self.s.execute(insert(t.TYPED[kind]), rows)

    def version(self, model_id: str, number: int | None = None) -> t.ModelVersion:
        model = self.get(t.EnergyModel, model_id)
        row = self.s.scalar(self.query(t.ModelVersion).where(t.ModelVersion.model_id == model.id, t.ModelVersion.number == (number or model.current_version)))
        if row is None:
            raise NotFound("There is no such version")
        return row

    def system(self, model_id: str, number: int | None = None) -> EnergySystem:
        return EnergySystem.model_validate(self.version(model_id, number).document)

    def system_of(self, run: t.StudyRun) -> EnergySystem | None:
        """What a run calculates with: a version of a model, changed by its scenario."""
        if not run.model_id:
            return None
        system = self.system(run.model_id, run.version)
        scenario = self.get(t.Scenario, run.scenario_id) if run.scenario_id else None
        return system.apply(ModelOperation.model_validate(o) for o in scenario.operations) if scenario and scenario.operations else system

    def commit(self, model_id: str, base: int, system: EnergySystem, operations: list[ModelOperation], summary: str) -> t.ModelVersion:
        """Make the next version, if nobody else has made one since `base`."""
        model = self.get(t.EnergyModel, model_id, lock=True)
        if model.current_version != base:
            raise Conflict(f"The model is at version {model.current_version}, and this change was made for version {base}")
        # A guarded update decides between two writers on any database.
        moved = self.s.execute(update(t.EnergyModel).where(t.EnergyModel.id == model.id, t.EnergyModel.current_version == base).values(current_version=base + 1, updated_at=now()))
        if moved.rowcount != 1:  # type: ignore[attr-defined]
            raise Conflict("Somebody else changed the model at the same moment")
        self.s.refresh(model)
        model.synthetic = system.synthetic
        version = self._version(model, base + 1, base, system, operations, summary)
        self.audit("model.change", "model", model.id, version=version.number, digest=version.digest, summary=summary[:300], operations=len(operations))
        return version

    def restore(self, model_id: str, number: int) -> t.ModelVersion:
        """An earlier version becomes the next one. Nothing is overwritten."""
        model = self.get(t.EnergyModel, model_id)
        return self.commit(model_id, model.current_version, self.system(model_id, number), [], f"Restored version {number}")

    def undo(self, model_id: str) -> t.ModelVersion | None:
        """Back to the parent of the current version, or of the version it restored."""
        version = self.version(model_id)
        while version.summary.startswith("Restored version ") and not version.operations:
            version = self.version(model_id, int(version.summary.rsplit(" ", 1)[1]))
        return self.restore(model_id, version.parent) if version.parent else None

    def compare(self, model_id: str, old: int, new: int) -> list[dict[str, Any]]:
        return diff(self.system(model_id, old), self.system(model_id, new))

    # --- Maturity ---

    def raise_maturity(self, version: t.ModelVersion, level: str) -> bool:
        if rank(level) <= rank(version.maturity):
            return False
        version.maturity = level
        self.changed("model", version.model_id, version=version.number)
        return True

    def approve(self, version: t.ModelVersion, level: str, decision: str, comment: str, certificate: str, second_person: bool) -> t.Approval:
        """A person takes responsibility for one step. Steps are taken in order, and not by the author where that matters."""
        if level not in MATURITY[3:]:
            raise ValueError("This level is not given by a person")
        if decision == "approved":
            if rank(level) != rank(version.maturity) + 1:
                raise ValueError(f"The version is {version.maturity.replace('_', ' ')}; the next step is {MATURITY[min(rank(version.maturity) + 1, len(MATURITY) - 1)].replace('_', ' ')}")
            if version.author_id == self.user_id and (second_person or level != "validated"):
                raise PermissionError("The author of a version cannot approve it")
            if level == "certified" and not certificate.strip():
                raise ValueError("A certified version needs the reference of the certificate")
        row = self.add(t.Approval(version_id=version.id, level=level, decision=decision, user_id=self.user_id, reviewer=self.actor, comment=comment, certificate=certificate))
        if decision == "approved":
            version.maturity = level
        self.audit("version.review", "version", version.id, level=level, decision=decision, comment=comment[:300], certificate=certificate)
        self.changed("model", version.model_id, version=version.number)
        return row

    # --- Studies ---

    def queue_run(self, study: str, inputs: dict[str, Any], model_id: str | None = None, version: int | None = None, **links: Any) -> t.StudyRun:
        s = load_engines()[study]
        digest = None
        if model_id:
            v = self.version(model_id, version)
            version, digest = v.number, v.digest
        return self.add(t.StudyRun(study=study, title=s.title, agent=s.agent, inputs=inputs, model_id=model_id, version=version, model_digest=digest, requested_by=self.user_id, **links))

    def store_result(self, run: t.StudyRun, result: StudyResult) -> None:
        run.state, run.finished_at = "done", now()
        run.status, run.verdict, run.summary = result.status, result.verdict, result.summary
        run.title, run.engine, run.seconds = result.title, f"{result.engine.name} {result.engine.version}".strip(), result.seconds
        run.kpis, run.inputs = [k.model_dump(mode="json") for k in result.kpis], result.inputs
        run.result = result.model_dump(mode="json")
        if run.model_id and run.version and result.model_digest and result.verdict == "pass":
            version = self.version(run.model_id, run.version)
            if version.digest == result.model_digest:
                self.raise_maturity(version, "simulated")
        self.changed("run", run.id, state="done", study=run.study, verdict=run.verdict)

    def result(self, run_id: str) -> StudyResult:
        run = self.get(t.StudyRun, run_id)
        if run.result is None:
            raise NotFound("This run has no result")
        return StudyResult.model_validate(run.result)

    # --- Jobs ---

    def enqueue(self, kind: str, target_id: str) -> t.Job:
        return self.add(t.Job(kind=kind, target_id=target_id))

    # --- Series ---

    def store_series(self, rows: list[tuple[datetime, float | None, str]], *, key: str, name: str, quantity: str, unit: str, mode: str, source: str, **more: Any) -> t.Series:
        """Add points to a series, or replace the values of times it already has. A series never changes its mode or source."""
        series = self.s.scalar(self.query(t.Series).where(t.Series.key == key, t.Series.mode == mode, t.Series.source == source))
        if series is None:
            series = self.add(t.Series(key=key, name=name, quantity=quantity, unit=unit, mode=mode, source=source, **more))
        else:
            if series.unit != unit:
                raise ValueError(f"The series {key} is in {series.unit}, not {unit}")
            series.fetched_at = more.get("fetched_at", series.fetched_at)
            series.details = more.get("details", series.details)
        times = [at for at, _, _ in rows]
        for i in range(0, len(times), 500):
            self.s.execute(delete(t.Measurement).where(t.Measurement.series_id == series.id, t.Measurement.at.in_(times[i : i + 500])))
        unique = {at: (value, quality) for at, value, quality in rows}
        if unique:
            self.s.execute(insert(t.Measurement), [{"series_id": series.id, "at": at, "value": v, "quality": q} for at, (v, q) in unique.items()])
        self.changed("series", series.id, mode=mode)
        return series

    def values(self, series_id: str, start: datetime | None = None, end: datetime | None = None, limit: int = 20000) -> list[t.Measurement]:
        self.get(t.Series, series_id)
        q = select(t.Measurement).where(t.Measurement.series_id == series_id)
        if start:
            q = q.where(t.Measurement.at >= start)
        if end:
            q = q.where(t.Measurement.at < end)
        return list(self.s.scalars(q.order_by(t.Measurement.at).limit(limit)))

    def latest(self, series_id: str) -> t.Measurement | None:
        return self.s.scalar(select(t.Measurement).where(t.Measurement.series_id == series_id).order_by(t.Measurement.at.desc()).limit(1))

    def count(self, table: Any, *where: Any) -> int:
        return self.s.scalar(select(func.count()).select_from(table).where(table.organisation_id == self.org, *where)) or 0


def seal(row: t.AuditRecord) -> str:
    body = [row.organisation_id, row.number, row.at.isoformat(), row.user_id, row.actor, row.action, row.object_type, row.object_id, row.detail, row.previous_hash]
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def prune_changes(s: Session, hours: int = 24) -> None:
    s.execute(delete(t.Change).where(t.Change.at < now() - timedelta(hours=hours)))
