from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from nexus.core import clock
from nexus.core.db import Base, uuid_pk

APPROVAL_STATUSES = ("PENDING", "APPROVED", "REJECTED", "SUPERSEDED", "WITHDRAWN")


class ApprovalRequest(Base):
    """Generic maker-checker approval bound to a specific version of a subject record."""

    __tablename__ = "approval_request"
    __table_args__ = (
        CheckConstraint(f"status IN {APPROVAL_STATUSES}", name="status_valid"),
        CheckConstraint(
            "(status IN ('APPROVED','REJECTED')) = (decided_by IS NOT NULL AND decided_at IS NOT NULL)",
            name="decision_complete",
        ),
        CheckConstraint("decided_by IS NULL OR decided_by <> requested_by", name="maker_checker"),
        Index("ix_approval_subject", "subject_type", "subject_id", "subject_version"),
        Index("ix_approval_status_type", "status", "approval_type"),
        {"schema": "workflow"},
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(16), unique=True)
    approval_type: Mapped[str] = mapped_column(String(16))  # RISK | CREDIT | LEGAL | COMPLIANCE
    subject_type: Mapped[str] = mapped_column(String(32))  # e.g. "transaction"
    subject_id: Mapped[uuid.UUID]
    subject_ref: Mapped[str] = mapped_column(String(32))
    subject_version: Mapped[int] = mapped_column(Integer)
    # Owner of the subject (e.g. the transaction's originator). May never decide its approvals.
    subject_owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam.user.id"))
    status: Mapped[str] = mapped_column(String(16), default="PENDING")
    summary: Mapped[str] = mapped_column(String(255))
    context: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)

    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("iam.user.id"))
    requested_at: Mapped[datetime] = mapped_column(default=clock.now)
    due_by: Mapped[datetime | None]
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("iam.user.id"))
    decided_at: Mapped[datetime | None]
    decision_comment: Mapped[str | None] = mapped_column(Text)
    closed_reason: Mapped[str | None] = mapped_column(String(255))
