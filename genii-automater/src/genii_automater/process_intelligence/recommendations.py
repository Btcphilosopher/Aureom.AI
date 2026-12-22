"""Turns findings into proposals. A proposal does nothing until a person accepts it, and even then the
workflow it creates waits for its plan to be approved."""

from __future__ import annotations

import asyncio
import hashlib
import re
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select

from ..core.errors import GeniiError, NotFound
from ..core.orchestrator import Orchestrator
from ..core.planner import Planner
from ..core.runtime import Runtime
from ..intelligence.task_interpreter import INTENTS, interpret
from ..security.permissions import Identity
from ..storage.models import Approval, Automation, Execution, StepRecord, utcnow
from ..workflows.definition import ScheduleSpec, WorkflowDefinition
from .bottlenecks import _time, activity_times, bottlenecks, rework, unused_steps, waiting
from .observer import Observer, Trace
from .pattern_mining import Pattern, data_entry, document_types, rhythm, sequences

#: Words in observed activities that point to work GENII has a workflow for.
_WORK: list[tuple[str, str]] = [
    (r"invoice", "extract the invoices from this folder into a workbook"),
    (r"onboard|new customer", "onboard a new customer"),
    (r"report|consolidat", "prepare a performance report from these workbooks"),
    (r"\bform\b|registration|portal", "complete these forms using the approved information"),
    (r"repl(y|ies)|inbox|e-?mail", "find emails that need a reply and prepare drafts"),
    (r"\bcrm\b|customer record", "update the CRM with the approved customer information"),
    (r"letter|template|certificate", "complete the template for every record in the spreadsheet"),
    (r"\bpdf\b", "merge these PDF files"),
]
#: Minutes a person still spends checking an automated case.
REVIEW_SECONDS = 60.0


def _ident(*parts: Any) -> str:
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


class ProcessIntelligence:
    def __init__(self, runtime: Runtime, orchestrator: Orchestrator) -> None:
        self.rt, self.orc = runtime, orchestrator
        self.observer = Observer(runtime)
        self.planner = Planner(runtime)

    async def analyse(self, identity: Identity, *, days: int = 180, log: list[Trace] | None = None) -> dict[str, Any]:
        """What repeats, what is slow, and what could be automated. ``log`` is a history handed over by the user."""
        runs, observed = (
            self.observer.runs(identity.org_id, days=days),
            log if log is not None else self.observer.observed(identity.org_id, days=days),
        )
        patterns = await asyncio.to_thread(sequences, observed)
        return {
            "days": days, "cases": {"runs": len(runs), "observed": len(observed)},
            "patterns": [_pattern(p) for p in patterns[:20]], "documents": document_types(observed) or self._documents(identity.org_id, days),
            "data_entry": data_entry(observed), "waiting": waiting(observed)[:10], "rework": rework(observed)[:10] if observed else [],
            "observed_steps": activity_times(observed)[:20], "run_steps": activity_times(runs)[:20],
            "bottlenecks": bottlenecks(observed) + [b for group in _by_label(runs) for b in bottlenecks(group)],
            "recommendations": await self.recommendations(identity, patterns, days=days),
            "enough_data": len(observed) >= 3 or len(runs) >= 3,
        }  # fmt: skip

    def _documents(self, org_id: str, days: int) -> list[dict[str, Any]]:
        from ..storage.models import DocumentRecord

        with self.rt.db.session() as s:
            rows = s.execute(select(DocumentRecord.doc_type, func.count()).where(DocumentRecord.org_id == org_id, DocumentRecord.created_at > utcnow() - timedelta(days=days)).group_by(DocumentRecord.doc_type)).all()  # fmt: skip
        return [
            {"type": t, "cases": n, "per_month": round(n / max(days / 30.4, 1), 1)}
            for t, n in sorted(rows, key=lambda r: -r[1])
            if n >= 3
        ]

    # --- proposals ---

    async def recommendations(
        self, identity: Identity, patterns: list[Pattern], *, days: int = 180
    ) -> list[dict[str, Any]]:
        out = [r for p in patterns if (r := self._automate(p))]
        out += self._schedules(identity.org_id, days) + self._improvements(identity.org_id, days)
        dismissed = {
            m["key"]
            for m in self.rt.memory.recall(identity.org_id, "preference", project_id="default")
            if m["key"].startswith("dismissed:")
        }
        out = [r for r in out if f"dismissed:{r['id']}" not in dismissed]
        if out:
            items = [
                {
                    "value": r["_value"],
                    "feasibility": r["_feasibility"],
                    "risk": r["_risk"],
                    "successes": r["evidence"],
                    "trials": r["evidence"],
                }
                for r in out
            ]
            try:
                scores = await self.rt.genii.invoke("reasoning", "assess", {"items": items})
            except GeniiError:
                scores = []
            for r, score in zip(out, scores or [{}] * len(out), strict=False):
                r["score"], r["confidence"] = (
                    score.get("score", 0.0) if isinstance(score, dict) else 0.0,
                    score.get("confidence", "") if isinstance(score, dict) else "",
                )
        best: dict[str, dict[str, Any]] = {}
        for r in sorted(out, key=lambda r: -r.get("score", 0.0)):
            best.setdefault(r["id"], {k: v for k, v in r.items() if not k.startswith("_")})
        return list(best.values())

    def _automate(self, p: Pattern) -> dict[str, Any] | None:
        words = " ".join([*p.steps, *p.applications, *p.document_types]).lower()
        instruction = next((text for pattern, text in _WORK if re.search(pattern, words)), None)
        if instruction is None or p.median_seconds < 60:
            return None
        kind = interpret(instruction).kind
        assert kind is not None
        saved = max(p.median_seconds - REVIEW_SECONDS, 0) * p.per_month / 3600
        return {
            "id": _ident("automate", kind), "kind": "automate", "title": f"Automate: {INTENTS[kind][0]}", "instruction": instruction,
            "reason": f"These {len(p.steps)} steps were done in the same order in {p.cases} cases, about {p.per_month:g} times a month, taking {_time(p.median_seconds)} each.",
            "steps": list(p.steps), "hours_saved_per_month": round(saved, 1), "evidence": p.cases, "manual_minutes": round(p.median_seconds / 60, 1),
            "assumption": f"Assumes {_time(REVIEW_SECONDS)} of checking for each automated case.",
            "_value": min(saved / 20, 1.0), "_feasibility": 0.9, "_risk": 0.2,
        }  # fmt: skip

    def _schedules(self, org_id: str, days: int) -> list[dict[str, Any]]:
        """Workflows people start by hand at regular times."""
        with self.rt.db.session() as s:
            rows = s.execute(select(Automation.id, Automation.name, Execution.created_at).join(Execution, Execution.automation_id == Automation.id).where(
                Automation.org_id == org_id, Automation.archived.is_(False), Automation.schedule_cron.is_(None), Execution.trigger == "manual",
                Execution.state == "completed", Execution.test_mode.is_(False), Execution.created_at > utcnow() - timedelta(days=days)).order_by(Execution.created_at)).all()  # fmt: skip
        starts: dict[tuple[str, str], list[Any]] = {}
        for i, name, at in rows:
            starts.setdefault((i, name), []).append(at)
        out = []
        for (i, name), times in starts.items():
            if cron := rhythm(times):
                out.append({
                    "id": _ident("schedule", i, cron), "kind": "schedule", "title": f"Run '{name}' on a schedule", "automation_id": i, "cron": cron,
                    "reason": f"It was started by hand {len(times)} times in a regular rhythm.", "evidence": len(times), "hours_saved_per_month": 0.0,
                    "_value": 0.4, "_feasibility": 1.0, "_risk": 0.1,
                })  # fmt: skip
        return out

    def _improvements(self, org_id: str, days: int) -> list[dict[str, Any]]:
        """Steps whose result is unused, steps that keep failing, and approvals that hold work up."""
        out: list[dict[str, Any]] = []
        since = utcnow() - timedelta(days=days)
        with self.rt.db.session() as s:
            for row in s.scalars(select(Automation).where(Automation.org_id == org_id, Automation.archived.is_(False))):
                d = WorkflowDefinition.model_validate(self.orc._version(s, row.id, row.version).definition)
                for step in unused_steps(d):
                    out.append({
                        "id": _ident("unused", row.id, step), "kind": "remove_step", "title": f"Remove an unused step from '{row.name}'", "automation_id": row.id,
                        "reason": f"Nothing uses the result of '{next(n.name for n in d.walk() if n.id == step)}'.", "step": step, "evidence": 0,
                        "hours_saved_per_month": 0.0, "_value": 0.2, "_feasibility": 1.0, "_risk": 0.2,
                    })  # fmt: skip
            failed = s.execute(select(Automation.id, Automation.name, StepRecord.name, func.count()).join(Execution, Execution.automation_id == Automation.id).join(StepRecord, StepRecord.execution_id == Execution.id).where(
                Automation.org_id == org_id, Automation.archived.is_(False), StepRecord.state == "failed", Execution.created_at > since, Execution.test_mode.is_(False),
            ).group_by(Automation.id, Automation.name, StepRecord.name).having(func.count() >= 3)).all()  # fmt: skip
            decided = s.execute(select(Automation.id, Automation.name, Approval.created_at, Approval.decided_at).join(Execution, Execution.automation_id == Automation.id).join(Approval, Approval.execution_id == Execution.id).where(
                Automation.org_id == org_id, Automation.archived.is_(False), Approval.decided_at.is_not(None), Approval.created_at > since)).all()  # fmt: skip
        for i, name, step, n in failed:
            out.append({
                "id": _ident("failing", i, step), "kind": "fix_step", "title": f"Look at '{step}' in '{name}'", "automation_id": i, "evidence": n,
                "reason": f"This step failed in {n} runs.", "hours_saved_per_month": 0.0, "_value": 0.5, "_feasibility": 0.6, "_risk": 0.1,
            })  # fmt: skip
        waits: dict[tuple[str, str], list[float]] = {}
        for i, name, asked, answered in decided:
            if answered is not None:
                waits.setdefault((i, name), []).append((answered - asked).total_seconds())
        for (i, name), seconds in waits.items():
            typical = sorted(seconds)[len(seconds) // 2]
            if len(seconds) >= 3 and typical > 4 * 3600:
                out.append({
                    "id": _ident("approval", i), "kind": "approval_delay", "title": f"Approvals hold up '{name}'", "automation_id": i, "evidence": len(seconds),
                    "reason": f"A typical approval waits {_time(typical)}. A second approver or one combined approval would shorten this.",
                    "hours_saved_per_month": 0.0, "_value": 0.4, "_feasibility": 0.8, "_risk": 0.2,
                })  # fmt: skip
        return out

    async def accept(
        self, identity: Identity, recommendation: dict[str, Any], *, timezone: str = "UTC"
    ) -> dict[str, Any]:
        """Carry a proposal over into the workflow list. New workflows wait there for their plan to be approved."""
        kind = recommendation["kind"]
        if kind == "automate":
            plan = await self.planner.plan(identity, recommendation["instruction"], timezone=timezone)
            return self.orc.create(
                identity, plan.definition, instruction=plan.instruction, plan=plan.model_dump(mode="json"), default_inputs=plan.default_inputs,
                manual_minutes=recommendation.get("manual_minutes"), approved=False,
            )  # fmt: skip
        if kind not in ("schedule", "remove_step"):
            raise NotFound("this proposal is for a person to act on; there is nothing to apply")
        current = self.orc.automation(identity, recommendation["automation_id"])
        d = WorkflowDefinition.model_validate(current["definition"])
        if kind == "schedule":
            d.schedule = ScheduleSpec(cron=recommendation["cron"], timezone=timezone)
            return self.orc.update(
                identity, current["id"], definition=d, note="schedule suggested by process intelligence"
            )
        return self.orc.update(
            identity,
            current["id"],
            definition=without(d, recommendation["step"]),
            note="unused step removed on suggestion",
        )

    async def find(self, identity: Identity, recommendation_id: str) -> dict[str, Any]:
        for r in (await self.analyse(identity))["recommendations"]:
            if r["id"] == recommendation_id:
                return dict(r)
        raise NotFound("this proposal no longer applies")

    def dismiss(self, identity: Identity, recommendation_id: str) -> None:
        self.rt.memory.remember(
            identity.org_id,
            "preference",
            f"dismissed:{recommendation_id}",
            {"dismissed_by": identity.name},
            project_id=None,
            source="process intelligence",
        )


def without(d: WorkflowDefinition, step: str) -> WorkflowDefinition:
    """Take one step out and connect its neighbours."""
    before = [e for e in d.edges if e.target == step]
    after = [e for e in d.edges if e.source == step]
    d.edges = [e for e in d.edges if step not in (e.source, e.target)]
    d.edges += [b.model_copy(update={"target": a.target}) for b in before for a in after]
    d.nodes = [n for n in d.nodes if n.id != step]
    return d


def _by_label(traces: list[Trace]) -> list[list[Trace]]:
    groups: dict[str, list[Trace]] = {}
    for t in traces:
        groups.setdefault(t.label, []).append(t)
    return [g for g in groups.values() if len(g) >= 3]


def _pattern(p: Pattern) -> dict[str, Any]:
    return {
        "steps": list(p.steps), "applications": list(dict.fromkeys(p.applications)), "cases": p.cases, "share": p.share,
        "median_seconds": p.median_seconds, "per_month": p.per_month, "document_types": p.document_types,
    }  # fmt: skip
