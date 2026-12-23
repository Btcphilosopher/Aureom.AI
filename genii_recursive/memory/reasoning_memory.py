"""Persistent memory of finished runs, in PostgreSQL with pgvector or in one SQLite file.

What was verified and what was only supposed are kept in different tables. A hypothesis never turns into knowledge by
being old or by being repeated: it needs a verified result (memory/consolidation.py).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import re
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import (
    JSON,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    create_engine,
    event,
    select,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column
from sqlalchemy.types import TypeDecorator

from ..core.cognitive_state import Verdict
from ..core.config import MemorySettings
from ..core.problem_representation import ProblemState
from ..core.recursive_controller import NodeRecord, Recall, RunRecord
from .retrieval import Embedder, build_embedder, recall_text, search

DIMENSIONS = 384


class Vector(TypeDecorator[np.ndarray]):
    """A pgvector column in PostgreSQL, packed floats in SQLite."""

    impl = LargeBinary
    cache_ok = True

    def load_dialect_impl(self, dialect: Any) -> Any:
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector as PgVector

            return dialect.type_descriptor(PgVector(DIMENSIONS))
        return dialect.type_descriptor(LargeBinary())

    def process_bind_param(self, value: Any, dialect: Any) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return np.asarray(value, dtype=np.float32).tobytes()

    def process_result_value(self, value: Any, dialect: Any) -> Any:
        if value is None:
            return None
        return np.asarray(value, dtype=np.float32) if dialect.name == "postgresql" else np.frombuffer(value, np.float32)


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON, dt.datetime: DateTime(timezone=True)}


class RunRow(Base):
    """A finished run: the representation, the outcome, what it cost, and the complete record."""

    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    problem: Mapped[str] = mapped_column(Text)
    domain: Mapped[str] = mapped_column(String(30), index=True)
    representation: Mapped[dict[str, Any]]
    profile: Mapped[str] = mapped_column(String(60))
    models: Mapped[dict[str, Any]]
    answer: Mapped[str | None] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float)
    quality: Mapped[float] = mapped_column(Float)
    stop: Mapped[str | None] = mapped_column(String(40))
    cycles: Mapped[int] = mapped_column(Integer)
    model_calls: Mapped[int] = mapped_column(Integer)
    tokens: Mapped[int] = mapped_column(Integer)
    tool_runs: Mapped[int] = mapped_column(Integer)
    seconds: Mapped[float] = mapped_column(Float)
    record: Mapped[dict[str, Any]]
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)


class IterationRow(Base):
    """One S(t) to S(t+1), whether it was accepted or not."""

    __tablename__ = "iterations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    node_id: Mapped[str] = mapped_column(String(40))
    branch_id: Mapped[str] = mapped_column(String(40))
    cycle: Mapped[int] = mapped_column(Integer)
    strategy: Mapped[str] = mapped_column(String(40))
    answer: Mapped[str | None] = mapped_column(Text)
    accepted: Mapped[bool]
    reason: Mapped[str] = mapped_column(Text)
    verdict: Mapped[str] = mapped_column(String(20))
    quality: Mapped[float] = mapped_column(Float)
    delta: Mapped[float | None] = mapped_column(Float)
    critique: Mapped[list[Any]]
    checks: Mapped[list[Any]]
    tokens: Mapped[int] = mapped_column(Integer)
    seconds: Mapped[float] = mapped_column(Float)


class HypothesisRow(Base):
    """An approach and what became of it. Says nothing about what is true."""

    __tablename__ = "hypotheses"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    domain: Mapped[str] = mapped_column(String(30), index=True)
    strategy: Mapped[str] = mapped_column(String(40), index=True)
    problem: Mapped[str] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(String(20), index=True)  # succeeded, failed or undecided
    reason: Mapped[str] = mapped_column(Text)
    hypothesis: Mapped[dict[str, Any]]
    embedding: Mapped[np.ndarray] = mapped_column(Vector)


class KnowledgeRow(Base):
    """A problem with a solution that was verified. `status` turns to `retracted` when a later result refutes it."""

    __tablename__ = "verified_knowledge"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True)
    domain: Mapped[str] = mapped_column(String(30), index=True)
    problem: Mapped[str] = mapped_column(Text)
    answer: Mapped[str] = mapped_column(Text)
    approach: Mapped[str] = mapped_column(Text)
    strategy: Mapped[str] = mapped_column(String(40))
    # `decisive`: a test or substitution settled it. `independent`: separate readings agreed.
    evidence: Mapped[str] = mapped_column(String(20))
    checks: Mapped[list[Any]]
    correction: Mapped[str | None] = mapped_column(Text)
    support: Mapped[int] = mapped_column(Integer, default=1)
    contradicted: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    run_id: Mapped[str] = mapped_column(String(40))
    embedding: Mapped[np.ndarray] = mapped_column(Vector)
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)
    updated_at: Mapped[dt.datetime] = mapped_column(default=_now, onupdate=_now)


class EvaluationRow(Base):
    """One benchmark answer, scored against the known solution."""

    __tablename__ = "evaluations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    experiment: Mapped[str] = mapped_column(String(80), index=True)
    system: Mapped[str] = mapped_column(String(40), index=True)
    task: Mapped[str] = mapped_column(String(80))
    domain: Mapped[str] = mapped_column(String(30))
    correct: Mapped[bool]
    confidence: Mapped[float | None] = mapped_column(Float)
    tokens: Mapped[int] = mapped_column(Integer)
    seconds: Mapped[float] = mapped_column(Float)
    detail: Mapped[dict[str, Any]]
    created_at: Mapped[dt.datetime] = mapped_column(default=_now)


# The operator class must match the search, which orders by cosine distance.
Index("ix_knowledge_embedding", KnowledgeRow.embedding, postgresql_using="hnsw",
      postgresql_ops={"embedding": "vector_cosine_ops"}).ddl_if(dialect="postgresql")  # fmt: skip
Index("ix_hypotheses_embedding", HypothesisRow.embedding, postgresql_using="hnsw",
      postgresql_ops={"embedding": "vector_cosine_ops"}).ddl_if(dialect="postgresql")  # fmt: skip


def fingerprint(problem: str) -> str:
    return hashlib.sha256(re.sub(r"\s+", " ", problem).strip().casefold().encode()).hexdigest()


def open_database(url: str) -> Engine:
    if url.startswith("sqlite:///"):
        path = Path(url.removeprefix("sqlite:///")).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(f"sqlite:///{path}")

        @event.listens_for(engine, "connect")
        def configure(connection: Any, _: Any) -> None:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

    else:
        engine = create_engine(url.replace("postgresql://", "postgresql+psycopg://", 1), pool_pre_ping=True)
        with engine.begin() as connection:
            connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    Base.metadata.create_all(engine)
    return engine


class ReasoningMemory:
    """The memory the engine uses. Database work happens in a thread, so that other runs are not held up."""

    def __init__(self, settings: MemorySettings, embedder: Embedder | None = None) -> None:
        self.settings = settings
        self.engine = open_database(settings.url)
        self.embedder = embedder or build_embedder(settings.embedding)

    async def recall(self, state: ProblemState) -> Recall:
        """Verified solutions of similar problems, and approaches that failed on them."""
        if not self.settings.enabled or self.settings.max_results == 0:
            return Recall()
        vector = (await self.embedder.embed([state.definition]))[0]
        return await asyncio.to_thread(self._recall, state, vector)

    def _recall(self, state: ProblemState, vector: np.ndarray) -> Recall:
        s = self.settings
        with Session(self.engine) as session, session.begin():
            known = search(session, KnowledgeRow, vector, s.max_results, s.min_similarity,
                           KnowledgeRow.status == "active", KnowledgeRow.domain == state.domain.value,
                           # Its own earlier answer would make a problem that comes back look solved. Solved again
                           # without it, the two results confirm or contradict each other.
                           KnowledgeRow.fingerprint != fingerprint(state.definition))  # fmt: skip
            failed = search(session, HypothesisRow, vector, s.max_results, s.min_similarity,
                            HypothesisRow.outcome == "failed", HypothesisRow.domain == state.domain.value)  # fmt: skip
            found = Recall()
            for row, similarity in known:
                row.used += 1
                found.verified.append(recall_text(row.problem, row.approach, row.answer))
                found.sources.append({"kind": "verified", "id": row.id, "similarity": round(similarity, 3),
                                      "problem": row.problem[:200], "evidence": row.evidence})  # fmt: skip
            for hypothesis, similarity in failed:
                found.warnings.append(f"{hypothesis.strategy}: {hypothesis.reason}"[:240])
                found.sources.append({"kind": "failed approach", "id": hypothesis.id, "similarity": round(similarity, 3),
                                      "strategy": hypothesis.strategy, "problem": hypothesis.problem[:200]})  # fmt: skip
            return found

    async def store(self, record: RunRecord) -> None:
        """Keep a finished run: what was tried, what failed, what was verified and what it cost."""
        states = [n.state.definition for n in record.nodes.values() if n.state]
        if not states or record.root.state is None:
            return
        vectors = dict(zip(states, await self.embedder.embed(states), strict=True))
        await asyncio.to_thread(self._store, record, vectors)

    def _store(self, record: RunRecord, vectors: dict[str, np.ndarray]) -> None:
        from .consolidation import learn

        root = record.root
        assert root.state is not None
        best = root.quality.get(root.best_id or "")
        with Session(self.engine) as session, session.begin():
            session.add(
                RunRow(
                    id=record.id, fingerprint=fingerprint(record.problem.text), problem=record.problem.text,
                    domain=root.state.domain.value, representation=root.state.model_dump(mode="json"),
                    profile=record.profile, models=record.models,
                    answer=record.synthesis.answer if record.synthesis else None,
                    verdict=(record.synthesis.verdict if record.synthesis else Verdict.INCONCLUSIVE).value,
                    confidence=record.synthesis.confidence if record.synthesis else 0.0,
                    quality=best.total if best else 0.0, stop=record.stop, cycles=max(0, len(root.cycles) - 1),
                    model_calls=record.usage.model_calls, tokens=record.usage.tokens, tool_runs=record.usage.tool_runs,
                    seconds=record.seconds, record=record.model_dump(mode="json"),
                )
            )  # fmt: skip
            session.flush()
            for node in record.nodes.values():
                if node.state is not None:
                    vector = vectors[node.state.definition]
                    self._store_node(session, record, node, vector)
                    learn(session, record, node, vector)

    @staticmethod
    def _store_node(session: Session, record: RunRecord, node: NodeRecord, vector: np.ndarray) -> None:
        assert node.state is not None
        candidates = {c.id: c for c in node.candidates}
        for step in node.iterations:
            candidate = candidates[step.candidate_id]
            session.add(
                IterationRow(
                    run_id=record.id, node_id=step.node_id, branch_id=step.branch_id, cycle=step.index,
                    strategy=candidate.strategy, answer=candidate.answer, accepted=step.accepted, reason=step.reason,
                    verdict=step.report.verdict.value, quality=step.quality.total, delta=step.delta,
                    critique=[i.model_dump(mode="json") for i in step.critique.issues] if step.critique else [],
                    checks=[c.model_dump(mode="json") for c in step.report.checks], tokens=step.tokens,
                    seconds=step.seconds,
                )
            )  # fmt: skip
        outcomes = {Verdict.ACCEPTED: "succeeded", Verdict.REJECTED: "failed", Verdict.INCONCLUSIVE: "undecided"}
        for branch in node.branches:
            if branch.current_id is None:
                continue
            report = node.reports[branch.current_id]
            session.add(
                HypothesisRow(
                    run_id=record.id, domain=node.state.domain.value, strategy=branch.strategy,
                    problem=node.state.definition, outcome=outcomes[report.verdict], reason=report.reason,
                    hypothesis=branch.hypothesis.model_dump(mode="json"), embedding=vector,
                )
            )  # fmt: skip

    def runs(self, limit: int = 50) -> list[RunRow]:
        with Session(self.engine, expire_on_commit=False) as session:
            return list(session.scalars(select(RunRow).order_by(RunRow.created_at.desc()).limit(limit)))

    def run(self, run_id: str) -> RunRecord | None:
        with Session(self.engine) as session:
            row = session.get(RunRow, run_id)
            return RunRecord.model_validate(row.record) if row else None

    async def find(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        """Search verified knowledge and hypotheses by meaning, for a person to read."""
        vector = (await self.embedder.embed([query]))[0]
        return await asyncio.to_thread(self._find, vector, limit)

    def _find(self, vector: np.ndarray, limit: int) -> list[dict[str, Any]]:
        with Session(self.engine) as session:
            found = [
                {"kind": "verified", "similarity": round(similarity, 3), "problem": row.problem, "answer": row.answer,
                 "strategy": row.strategy, "evidence": row.evidence, "status": row.status, "support": row.support,
                 "used": row.used, "run_id": row.run_id}
                for row, similarity in search(session, KnowledgeRow, vector, limit, 0.0)
            ]  # fmt: skip
            found += [
                {"kind": "hypothesis", "similarity": round(similarity, 3), "problem": row.problem,
                 "strategy": row.strategy, "outcome": row.outcome, "reason": row.reason, "run_id": row.run_id}
                for row, similarity in search(session, HypothesisRow, vector, limit, 0.0)
            ]  # fmt: skip
        return sorted(found, key=lambda f: -f["similarity"])[:limit]

    async def close(self) -> None:
        await self.embedder.close()
        self.engine.dispose()
