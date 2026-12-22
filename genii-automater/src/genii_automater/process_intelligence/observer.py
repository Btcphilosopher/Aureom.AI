"""Where process data comes from: this platform's own finished runs, and what people have agreed to record.

There is no background recorder. An observation is accepted only from the observed person's own account,
only while their consent is active, only for the applications it names, and without the content of their work.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, func, select

from ..core.errors import NotFound, PermissionDenied, ValidationFailed
from ..core.runtime import Runtime
from ..documents.values import parse_date
from ..security.permissions import Identity, Scope
from ..storage.models import (
    Approval,
    Automation,
    Execution,
    ObservationConsent,
    ProcessEvent,
    StepRecord,
    User,
    new_id,
    utcnow,
)

#: The only facts kept besides who, what, where and when.
ATTRIBUTES = {"document_type", "fields", "items"}
MAX_CONSENT_DAYS = 180


@dataclass(frozen=True)
class Event:
    activity: str
    application: str
    start: datetime
    end: datetime
    person: str = ""
    attributes: dict[str, Any] = field(default_factory=dict, hash=False, compare=False)

    @property
    def seconds(self) -> float:
        return max((self.end - self.start).total_seconds(), 0.0)


@dataclass
class Trace:
    """One case of a process: one invoice handled, one customer added, one run of a workflow."""

    case: str
    events: list[Event]
    label: str = ""

    @property
    def activities(self) -> tuple[str, ...]:
        return tuple(e.activity for e in self.events)


class Observer:
    def __init__(self, runtime: Runtime) -> None:
        self.rt = runtime

    # --- consent ---

    def consent(self, identity: Identity, *, purpose: str, applications: list[str], days: int = 30) -> dict[str, Any]:
        """Given by the person who will be observed, for themselves only."""
        if len(purpose.strip()) < 5:
            raise ValidationFailed("say what the observation is for")
        if not applications:
            raise ValidationFailed("name the applications that may be observed")
        if not 1 <= days <= MAX_CONSENT_DAYS:
            raise ValidationFailed(f"consent lasts between 1 and {MAX_CONSENT_DAYS} days")
        with self.rt.db.session() as s:
            row = ObservationConsent(
                id=new_id("obs"), org_id=identity.org_id, user_id=identity.user_id, purpose=purpose.strip(),
                applications=sorted({a.strip() for a in applications if a.strip()}), expires_at=utcnow() + timedelta(days=days),
            )  # fmt: skip
            s.add(row)
            s.flush()
            self.rt.audit.record(
                identity.org_id,
                identity.user_id,
                "observation.consented",
                session=s,
                consent_id=row.id,
                purpose=row.purpose,
                applications=row.applications,
                days=days,
            )
            return self._describe(s, row)

    def revoke(self, identity: Identity, consent_id: str, *, delete_events: bool = True) -> int:
        """Ends recording at once and, unless asked otherwise, removes what was recorded."""
        with self.rt.db.session() as s:
            row = s.scalar(
                select(ObservationConsent).where(
                    ObservationConsent.org_id == identity.org_id, ObservationConsent.id == consent_id
                )
            )
            if row is None or (row.user_id != identity.user_id and not identity.has(Scope.ADMIN)):
                raise NotFound("no such consent")
            row.revoked_at = row.revoked_at or utcnow()
            removed = 0
            if delete_events:
                removed = s.execute(delete(ProcessEvent).where(ProcessEvent.consent_id == row.id)).rowcount  # type: ignore[attr-defined]
            self.rt.audit.record(
                identity.org_id,
                identity.user_id,
                "observation.revoked",
                session=s,
                consent_id=row.id,
                events_deleted=removed,
            )
            return int(removed)

    def _describe(self, s: Any, row: ObservationConsent) -> dict[str, Any]:
        now = utcnow()
        state = "revoked" if row.revoked_at else "expired" if row.expires_at and row.expires_at < now else "active"
        return {
            "id": row.id, "user_id": row.user_id, "person": s.scalar(select(User.name).where(User.id == row.user_id)), "purpose": row.purpose,
            "applications": row.applications, "granted_at": row.granted_at.isoformat(), "expires_at": row.expires_at.isoformat() if row.expires_at else None,
            "state": state, "events": s.scalar(select(func.count()).where(ProcessEvent.consent_id == row.id)),
        }  # fmt: skip

    def consents(self, identity: Identity) -> list[dict[str, Any]]:
        """Everyone in the organisation can see who is being observed, by their own agreement, and for what."""
        with self.rt.db.session() as s:
            rows = s.scalars(
                select(ObservationConsent)
                .where(ObservationConsent.org_id == identity.org_id)
                .order_by(ObservationConsent.granted_at.desc())
            )
            return [self._describe(s, r) for r in rows]

    # --- recording ---

    def record(self, identity: Identity, events: list[dict[str, Any]]) -> int:
        """Accept activities the signed-in person performed. Unknown attributes are dropped, not stored."""
        now = utcnow()
        with self.rt.db.session() as s:
            active = s.scalars(select(ObservationConsent).where(
                ObservationConsent.org_id == identity.org_id, ObservationConsent.user_id == identity.user_id,
                ObservationConsent.revoked_at.is_(None), ObservationConsent.expires_at > now,
            )).all()  # fmt: skip
            for e in events:
                application = str(e.get("application") or "").strip()
                consent = next(
                    (c for c in active if application.lower() in {str(a).lower() for a in c.applications}), None
                )
                if consent is None:
                    raise PermissionDenied(
                        f"you have not agreed to be observed in '{application or 'an unnamed application'}'"
                    )
                start, end = _moment(e.get("started_at")), _moment(e.get("ended_at") or e.get("started_at"))
                if start is None or end is None or end < start or start < consent.granted_at - timedelta(minutes=1):
                    raise ValidationFailed("each activity needs a start and end after the consent was given")
                activity, case = str(e.get("activity") or "").strip(), str(e.get("case_id") or "").strip()
                if not activity or not case:
                    raise ValidationFailed("each activity needs a name and a case")
                kept = {k: v for k, v in (e.get("attributes") or {}).items() if k in ATTRIBUTES}
                s.add(
                    ProcessEvent(
                        org_id=identity.org_id,
                        user_id=identity.user_id,
                        consent_id=consent.id,
                        case_id=case[:120],
                        activity=activity[:200],
                        application=application[:120],
                        started_at=start,
                        ended_at=end,
                        attributes=kept,
                    )
                )
        return len(events)

    # --- reading ---

    def observed(self, org_id: str, *, days: int = 180) -> list[Trace]:
        with self.rt.db.session() as s:
            rows = s.scalars(select(ProcessEvent).where(ProcessEvent.org_id == org_id, ProcessEvent.started_at > utcnow() - timedelta(days=days)).order_by(ProcessEvent.started_at)).all()  # fmt: skip
        cases: dict[tuple[str, str], list[Event]] = {}
        for r in rows:
            cases.setdefault((r.user_id, r.case_id), []).append(
                Event(r.activity, r.application, r.started_at, r.ended_at, r.user_id, r.attributes or {})
            )
        return [Trace(case, events) for (_, case), events in cases.items()]

    def runs(self, org_id: str, *, days: int = 180) -> list[Trace]:
        """Finished runs as cases. Time spent waiting for a person appears as its own activity."""
        with self.rt.db.session() as s:
            q = select(Execution.id, Automation.name).join(Automation, Automation.id == Execution.automation_id).where(
                Execution.org_id == org_id, Execution.state == "completed", Execution.test_mode.is_(False), Execution.created_at > utcnow() - timedelta(days=days),
            )  # fmt: skip
            names = dict(s.execute(q).all())  # type: ignore[arg-type]
            steps = s.scalars(
                select(StepRecord).where(
                    StepRecord.execution_id.in_(names),
                    StepRecord.state == "completed",
                    StepRecord.started_at.is_not(None),
                )
            ).all()
            waits = s.scalars(
                select(Approval).where(Approval.execution_id.in_(names), Approval.decided_at.is_not(None))
            ).all()
        found: dict[str, list[Event]] = {}
        for r in steps:
            if r.started_at and r.finished_at and "[" not in r.step_key:
                began = max(r.started_at, r.finished_at - timedelta(seconds=r.duration or 0))
                found.setdefault(r.execution_id, []).append(Event(r.name, r.application, began, r.finished_at))
        for a in waits:
            assert a.decided_at is not None
            found.setdefault(a.execution_id, []).append(
                Event(f"Waiting: {a.title}", "People", a.created_at, a.decided_at, a.decided_by or "")
            )
        return [Trace(i, sorted(e, key=lambda x: (x.start, x.end)), names[i]) for i, e in found.items()]


def read_log(text: str) -> list[Trace]:
    """A task history a person exports and hands over: CSV with case, activity, application, start and end."""
    rows = list(csv.DictReader(io.StringIO(text)))
    if not rows:
        raise ValidationFailed("the file has no rows")
    columns = {str(c).strip().lower().replace(" ", "_"): c for c in rows[0]}

    def col(*names: str) -> str:
        found = next((columns[n] for n in names if n in columns), None)
        if found is None:
            raise ValidationFailed(f"the file needs a column called '{names[0]}'")
        return found

    case, activity = col("case", "case_id"), col("activity", "task", "step")
    start, end = col("start", "started_at", "start_time"), col("end", "ended_at", "end_time")
    app = next((columns[n] for n in ("application", "app", "system") if n in columns), None)
    kind = columns.get("document_type")
    cases: dict[str, list[Event]] = {}
    for i, r in enumerate(rows, start=2):
        a, b = _moment(r[start]), _moment(r[end])
        if a is None or b is None or b < a:
            raise ValidationFailed(f"row {i}: the start and end are not valid times")
        extra = {"document_type": r[kind]} if kind and r[kind] else {}
        cases.setdefault(r[case], []).append(
            Event(r[activity].strip(), (r[app] or "").strip() if app else "", a, b, "", extra)
        )
    return [Trace(c, sorted(e, key=lambda x: x.start)) for c, e in cases.items()]


def _moment(value: Any) -> datetime | None:
    from datetime import UTC

    if value is None or value == "":
        return None
    try:
        found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).strip())
    except ValueError:
        day = parse_date(str(value))
        if day is None:
            return None
        found = datetime(day.value.year, day.value.month, day.value.day)
    return found if found.tzinfo else found.replace(tzinfo=UTC)
