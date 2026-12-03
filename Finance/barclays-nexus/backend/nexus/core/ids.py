"""Human-readable business references backed by Postgres sequences.

UUIDs remain the primary keys; references are what people type, read on screens and quote in documents.
"""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from nexus.core import clock

# sequence name -> (format, uses year)
REFERENCE_FORMATS: dict[str, tuple[str, bool]] = {
    "crm.client_ref_seq": ("CLI-{n:06d}", False),
    "deal.transaction_ref_seq": ("NTX-{year}-{n:06d}", True),
    "workflow.approval_ref_seq": ("APR-{n:07d}", False),
}


def next_reference(db: Session, sequence: str) -> str:
    fmt, _ = REFERENCE_FORMATS[sequence]
    n = db.execute(text(f"SELECT nextval('{sequence}')")).scalar_one()
    return fmt.format(n=n, year=clock.today().year)


def client_ref(db: Session) -> str:
    return next_reference(db, "crm.client_ref_seq")


def transaction_ref(db: Session) -> str:
    return next_reference(db, "deal.transaction_ref_seq")


def approval_ref(db: Session) -> str:
    return next_reference(db, "workflow.approval_ref_seq")
