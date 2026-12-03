from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from nexus.core.errors import NotFound, ValidationFailed
from nexus.platform.refdata.models import Currency, Desk, FxReferenceRate


@dataclass(frozen=True)
class GbpRates:
    as_of: date | None
    source: str | None
    rates: dict[str, Decimal]

    def to_gbp(self, amount: Decimal | None, currency: str | None) -> Decimal | None:
        if amount is None or currency is None:
            return None
        rate = self.rates.get(currency)
        return None if rate is None else amount * rate


def list_desks(db: Session) -> list[Desk]:
    return list(db.execute(select(Desk).where(Desk.is_active.is_(True)).order_by(Desk.name)).scalars())


def get_desk(db: Session, desk_id: uuid.UUID) -> Desk:
    desk = db.get(Desk, desk_id)
    if desk is None:
        raise NotFound("Desk not found")
    return desk


def list_currencies(db: Session) -> list[Currency]:
    return list(db.execute(select(Currency).order_by(Currency.code)).scalars())


def require_currency(db: Session, code: str) -> str:
    code = code.upper()
    if db.get(Currency, code) is None:
        raise ValidationFailed(f"Unknown currency {code}", code="UNKNOWN_CURRENCY")
    return code


def gbp_rates(db: Session) -> GbpRates:
    """Latest reference rate per currency (GBP per unit). GBP itself is always 1."""
    latest = select(FxReferenceRate.currency, func.max(FxReferenceRate.as_of).label("as_of")).group_by(
        FxReferenceRate.currency
    ).subquery()
    rows = db.execute(
        select(FxReferenceRate).join(
            latest, (latest.c.currency == FxReferenceRate.currency) & (latest.c.as_of == FxReferenceRate.as_of)
        )
    ).scalars().all()
    rates = {r.currency: r.gbp_per_unit for r in rows}
    rates["GBP"] = Decimal(1)
    as_of = max((r.as_of for r in rows), default=None)
    sources = {r.source for r in rows}
    return GbpRates(as_of, ", ".join(sorted(sources)) if sources else None, rates)
