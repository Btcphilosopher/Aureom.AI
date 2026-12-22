"""Everything a running installation consists of, wired once and shared."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ..approvals.decisions import DecisionService
from ..approvals.queue import ApprovalQueue
from ..browser.manager import BrowserManager
from ..browser.session import BrowserSession
from ..config import Settings, get_settings
from ..connectors.base import RateLimit
from ..connectors.registry import ConnectorRegistry
from ..intelligence.embeddings import LabelMatcher, choose_encoder
from ..intelligence.genii_adapter import GeniiIntelligence
from ..intelligence.memory import MemoryStore
from ..intelligence.model_router import ModelRouter, Provider
from ..intelligence.reasoning import Reasoning, assess
from ..security.audit import AuditLog
from ..security.isolation import Workspace, sha256_file
from ..security.secrets import SecretStore, Vault, redact
from ..storage.database import Database
from ..storage.models import Automation, DocumentRecord, Execution, Notification, StepRecord, new_id, utcnow
from .events import EventBus, RedisEventBus
from .state import ExecutionState


class Runtime:
    def __init__(
        self, settings: Settings | None = None, *, llm: Provider | None = None, events: EventBus | None = None
    ) -> None:
        self.settings = s = settings or get_settings()
        s.ensure_dirs()
        self.db = Database(s.resolved_database_url)
        self.vault = Vault(s.load_master_key())
        self.secrets = SecretStore(self.db, self.vault)
        self.audit = AuditLog(self.db)
        self.approvals = ApprovalQueue(self.db, s, self.audit)
        self.decisions = DecisionService(self.db, s, self.audit)
        self.events = events or (
            RedisEventBus(s.redis_url) if s.queue_backend == "celery" and s.redis_url else EventBus()
        )
        self.browsers = BrowserManager(s, self.db, self.vault)
        #: The open browser of each run, for live viewing and termination.
        self.browser_sessions: dict[str, BrowserSession] = {}
        self.connectors = ConnectorRegistry(self.db, s, self.secrets, self.audit)
        self.memory = MemoryStore(self.db, self.vault, self.audit)
        self.router = ModelRouter(s, llm)
        self.reasoning = Reasoning(self.router, s)
        self.label_matcher = LabelMatcher(choose_encoder(s.home / "models", s.sentence_model))
        self.genii = GeniiIntelligence(s.subsystems, s.platform_url)
        self.web_limit = RateLimit(60, 60.0)
        self._register_builtins()

    def _register_builtins(self) -> None:
        async def judge(p: dict[str, Any]) -> Any:
            return [
                assess(i["value"], i["feasibility"], i["risk"], i.get("successes", 0), i.get("trials", 0))
                for i in p["items"]
            ]

        async def score(p: dict[str, Any]) -> Any:
            return self.label_matcher.score(p["query"], p["texts"])

        g = self.genii
        g.add_builtin("memory", "scoped, inspectable memory in this installation's database", {})
        g.add_builtin("reasoning", "evidence-weighted scoring", {"assess": judge})
        g.add_builtin("neural_intelligence", f"label encoder: {self.label_matcher.encoder.name}", {"score": score})
        if self.router.available:
            p = self.router.status()
            g.add_builtin("model_router", f"{p['provider']}, {p['model']}", {})

    async def close(self) -> None:
        await self.browsers.close()
        await self.connectors.close()
        await self.router.close()
        await self.events.close()
        self.db.dispose()

    def workspace(self, org_id: str, project_id: str = "default") -> Workspace:
        return Workspace(self.settings.workspaces_dir, org_id, project_id)

    # --- things that happen during runs ---

    async def notify(
        self, org_id: str, title: str, body: str = "", *, level: str = "info", execution_id: str | None = None, user_id: str | None = None
    ) -> str:  # fmt: skip
        ident = new_id("ntf")
        with self.db.session() as s:
            s.add(
                Notification(
                    id=ident,
                    org_id=org_id,
                    user_id=user_id,
                    execution_id=execution_id,
                    level=level,
                    title=title[:300],
                    body=body,
                )
            )
        await self.events.publish(
            org_id, {"type": "notification", "id": ident, "title": title, "level": level, "execution_id": execution_id}
        )
        return ident

    async def announce_request(self, ctx: Any, approval_id: str, title: str, kind: str) -> None:
        what = "Approval needed" if kind == "approval" else "Information needed"
        await self.events.publish(
            ctx.org_id,
            {"type": "approval", "id": approval_id, "kind": kind, "execution_id": ctx.execution_id, "title": title},
        )
        await self.notify(ctx.org_id, f"{what}: {title}", level="action", execution_id=ctx.execution_id)

    def record_document(
        self, ctx: Any, path: Path | None, sha256: str, doc_type: str, confidence: float, data: dict[str, Any], status: str = "processed", *,
        kind: str = "document",
    ) -> None:  # fmt: skip
        with self.db.session() as s:
            row = s.scalar(select(DocumentRecord).where(DocumentRecord.execution_id == ctx.execution_id, DocumentRecord.sha256 == sha256, DocumentRecord.kind == kind))  # fmt: skip
            if row is None:
                row = DocumentRecord(
                    id=new_id("doc"),
                    org_id=ctx.org_id,
                    project_id=ctx.project_id,
                    execution_id=ctx.execution_id,
                    kind=kind,
                    sha256=sha256,
                )
                s.add(row)
            row.name = ctx.rel(path) if path else str(data.get("website") or data.get("form") or "form")
            row.doc_type, row.confidence, row.status, row.data = doc_type, confidence, status, redact(data)

    async def on_finished(self, org_id: str, execution_id: str, state: ExecutionState) -> None:
        """Tell people, and remember what an approved run did. Values are not remembered, only what kind of work it was."""
        with self.db.session() as s:
            ex = s.get_one(Execution, execution_id)
            automation = s.get_one(Automation, ex.automation_id)
            steps = (
                s.scalar(
                    select(func.count()).where(StepRecord.execution_id == execution_id, StepRecord.state == "completed")
                )
                or 0
            )
        if ex.test_mode:
            return
        words = {
            "completed": ("completed", "success"),
            "failed": ("failed", "error"),
            "rejected": ("was rejected", "warning"),
            "cancelled": ("was cancelled", "info"),
        }
        text, level = words[state]
        await self.notify(
            org_id,
            f"{automation.name} {text}",
            (ex.error or {}).get("message", ""),
            level=level,
            execution_id=execution_id,
        )
        if state != ExecutionState.COMPLETED:
            return
        summary = {
            "automation_id": automation.id, "instruction": automation.instruction, "steps": steps, "seconds": ex.active_seconds,
            "types": sorted({n["type"] for n in ex.definition.get("nodes", [])}), "last_run": utcnow().isoformat(),
        }  # fmt: skip
        self.memory.remember(
            org_id, "workflow", automation.name, summary, project_id=ex.project_id, source=f"run {execution_id}"
        )
        await self.genii.share(
            f"Automation '{automation.name}' completed: {automation.instruction or automation.description or 'no description'}"
        )

    def typical_seconds(self, org_id: str) -> dict[str, float]:
        """How long each kind of step has really taken here, for better estimates."""
        since = utcnow() - timedelta(days=90)
        with self.db.session() as s:
            rows = s.execute(
                select(StepRecord.node_type, func.avg(StepRecord.duration), func.count())
                .join(Execution, Execution.id == StepRecord.execution_id)
                .where(Execution.org_id == org_id, Execution.created_at > since, StepRecord.state == "completed", Execution.test_mode.is_(False))
                .group_by(StepRecord.node_type)
            ).all()  # fmt: skip
        return {t: float(avg) for t, avg, n in rows if n >= 3 and avg is not None}


__all__ = ["Runtime", "sha256_file"]
