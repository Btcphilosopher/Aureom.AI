"""Process intelligence: consent first, then patterns, bottlenecks and proposals people decide on."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update

from genii_automater.core.errors import PermissionDenied, ValidationFailed
from genii_automater.process_intelligence.bottlenecks import bottlenecks, unused_steps
from genii_automater.process_intelligence.observer import Event, Observer, Trace, read_log
from genii_automater.process_intelligence.pattern_mining import data_entry, rhythm, sequences
from genii_automater.process_intelligence.recommendations import ProcessIntelligence
from genii_automater.storage.models import Execution, ObservationConsent, ProcessEvent, utcnow
from genii_automater.workflows.builder import Builder

from .conftest import Office

WORK = [
    ("Open invoice email", "Outlook", 2),
    ("Read invoice", "PDF viewer", 3),
    ("Type invoice into sheet", "Excel", 6),
    ("Check invoice total", "Excel", 2),
]


def invoice_cases(n: int = 12, *, start: datetime | None = None) -> list[Trace]:
    start = start or datetime(2027, 1, 4, 9, tzinfo=UTC)
    out = []
    for c in range(n):
        at = start + timedelta(days=c * 2)
        events = [Event("Read news", "Browser", at, at + timedelta(minutes=1))] if c % 3 == 0 else []
        at += timedelta(minutes=2)
        for name, app, minutes in WORK:
            events.append(
                Event(
                    name,
                    app,
                    at,
                    at + timedelta(minutes=minutes),
                    "",
                    {"document_type": "invoice"} if "Read" in name else {},
                )
            )
            at += timedelta(minutes=minutes)
            if name == "Read invoice":
                at += timedelta(hours=2)
        out.append(Trace(f"c{c}", events))
    return out


def test_repeated_sequences_are_found_once_at_full_length() -> None:
    found = sequences(invoice_cases())
    assert found[0].steps == tuple(w[0] for w in WORK) and found[0].cases == 12
    assert not any(len(p.steps) < 4 for p in found)
    assert found[0].document_types == ["invoice"]


def test_bottlenecks_name_the_waiting_and_the_slow_step() -> None:
    texts = " ".join(b["text"] for b in bottlenecks(invoice_cases()))
    assert "wait 2.0 hours between 'Read invoice' and 'Type invoice into sheet'" in texts
    assert "'Type invoice into sheet' takes 6 minutes" in texts


def test_back_and_forth_between_applications_is_counted() -> None:
    at = datetime(2027, 1, 4, tzinfo=UTC)
    trace = [Event("a", x, at, at) for x in ("CRM", "Excel", "CRM", "Excel", "CRM")]
    assert data_entry([Trace(str(i), trace) for i in range(3)]) == [
        {"between": ["CRM", "Excel"], "times": 9, "cases": 3}
    ]


def test_a_weekly_rhythm_becomes_a_schedule() -> None:
    fridays = [datetime(2027, 1, 8, 9, 5 * i, tzinfo=UTC) + timedelta(weeks=i) for i in range(5)]
    assert rhythm(fridays) == "0 9 * * 5"
    assert rhythm([datetime(2027, m, 1, 8, tzinfo=UTC) for m in range(1, 6)]) == "0 8 1 * *"
    assert rhythm([datetime(2027, 1, d, 9, tzinfo=UTC) for d in (1, 2, 5, 9, 17)]) is None


def test_a_task_history_can_be_handed_over_as_csv() -> None:
    traces = read_log(
        "Case,Activity,Application,Start,End\n1,A,X,2027-01-04T09:00,2027-01-04T09:05\n1,B,Y,2027-01-04T09:05,2027-01-04T09:06\n"
    )
    assert traces[0].activities == ("A", "B") and traces[0].events[0].seconds == 300
    with pytest.raises(ValidationFailed, match="activity"):
        read_log("Case,Start,End\n1,2027-01-04,2027-01-04\n")
    with pytest.raises(ValidationFailed, match="row 2"):
        read_log("Case,Activity,Start,End\n1,A,yesterday,2027-01-04\n")


def activity(app: str = "Excel", **kw: Any) -> dict[str, Any]:
    now = utcnow()
    return {
        "case_id": "1",
        "activity": "Type totals",
        "application": app,
        "started_at": now.isoformat(),
        "ended_at": now.isoformat(),
        **kw,
    }


async def test_nothing_is_recorded_without_the_persons_own_consent(office: Office) -> None:
    o = Observer(office.rt)
    with pytest.raises(PermissionDenied):
        o.record(office.operator, [activity()])
    given = o.consent(office.operator, purpose="Find repeated data entry", applications=["Excel"], days=7)
    assert (
        o.record(office.operator, [activity(attributes={"document_type": "invoice", "text": "salary of J. Doe"})]) == 1
    )
    with office.rt.db.session() as s:
        assert s.scalar(select(ProcessEvent)).attributes == {"document_type": "invoice"}  # type: ignore[union-attr]
    for who, app in ((office.operator, "WhatsApp"), (office.approver, "Excel")):  # another application; another person
        with pytest.raises(PermissionDenied):
            o.record(who, [activity(app)])
    assert o.consents(office.viewer)[0]["state"] == "active"  # visible to everyone in the organisation
    assert o.revoke(office.operator, given["id"]) == 1
    with office.rt.db.session() as s:
        assert s.scalar(select(func.count()).select_from(ProcessEvent)) == 0
    with pytest.raises(PermissionDenied):
        o.record(office.operator, [activity()])
    assert {"observation.consented", "observation.revoked"} <= {e["action"] for e in office.rt.audit.events(office.org)}


async def test_expired_consent_no_longer_counts(office: Office) -> None:
    o = Observer(office.rt)
    o.consent(office.operator, purpose="Trial", applications=["Excel"], days=1)
    with office.rt.db.session() as s:
        s.execute(update(ObservationConsent).values(expires_at=utcnow() - timedelta(seconds=1)))
    with pytest.raises(PermissionDenied):
        o.record(office.operator, [activity()])


async def test_a_proposal_becomes_a_workflow_that_still_needs_approval(office: Office) -> None:
    pi = ProcessIntelligence(office.rt, office.orc)
    out = await pi.analyse(office.operator, log=invoice_cases())
    r = out["recommendations"][0]
    assert r["kind"] == "automate" and "12 cases" in r["reason"] and r["hours_saved_per_month"] > 0 and r["score"] > 0
    made = await pi.accept(office.operator, r)
    assert (
        not made["plan_approved"] and made["definition"]["name"] == "Invoice processing" and made["manual_minutes"] > 60
    )
    pi.dismiss(office.operator, r["id"])
    assert r["id"] not in [x["id"] for x in (await pi.analyse(office.operator, log=invoice_cases()))["recommendations"]]


async def test_regular_manual_runs_and_unused_steps_are_noticed(office: Office) -> None:
    b = (
        Builder("Weekly list")
        .step("look", "files.list", "Look around")
        .step("say", "complete", params={"summary": "ok"})
        .complete_when("ok", "{{ steps.say.summary }}", "eq", "ok")
    )
    d = b.build()
    assert unused_steps(d) == ["look"]
    automation = office.orc.create(office.operator, d)
    for week in range(5):
        ex = await office.settle(office.orc.start(office.operator, automation["id"])["id"])
        when = datetime(2026, 11, 6, 9, tzinfo=UTC) + timedelta(weeks=week)
        with office.rt.db.session() as s:
            s.execute(update(Execution).where(Execution.id == ex["id"]).values(created_at=when))
    pi = ProcessIntelligence(office.rt, office.orc)
    found = {r["kind"]: r for r in (await pi.analyse(office.operator, days=3650))["recommendations"]}
    assert set(found) == {"schedule", "remove_step"} and found["schedule"]["cron"] == "0 9 * * 5"
    after = await pi.accept(office.operator, found["schedule"], timezone="Europe/London")
    assert after["schedule"] == {"cron": "0 9 * * 5", "timezone": "Europe/London"} and after["version"] == 2
    after = await pi.accept(office.operator, found["remove_step"])
    assert [n["id"] for n in after["definition"]["nodes"]] == ["say"] and after["definition"]["edges"] == []
