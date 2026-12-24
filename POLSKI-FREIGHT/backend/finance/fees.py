"""Marketplace commission: 3 % of a €1,500 contract is €45 unless a rule says otherwise."""

import datetime as dt
import uuid
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from backend.core.models import AccountType, Company, FeeRule, FreightContract, MarketplaceFee, RevenueStream
from backend.core.money import cents

DEFAULT_COMMISSION = Decimal("3.000")


def find_rule(db: Session, stream: RevenueStream, account_type: AccountType, category: str | None) -> FeeRule | None:
    rules = db.scalars(
        select(FeeRule).where(
            FeeRule.stream == stream,
            or_(FeeRule.account_type.is_(None), FeeRule.account_type == account_type),
            or_(FeeRule.category.is_(None), FeeRule.category == category),
        )
    ).all()
    return max(rules, key=lambda r: (r.account_type is not None, r.category is not None), default=None)


def commission_percent(db: Session, account_type: AccountType, category: str) -> Decimal:
    rule = find_rule(db, RevenueStream.booking_commission, account_type, category)
    return rule.percent if rule else DEFAULT_COMMISSION


def accrue_commission(db: Session, contract: FreightContract, carrier: Company, category: str) -> MarketplaceFee:
    """The carrier pays the commission; it is earned only when the shipment completes."""
    percent = commission_percent(db, carrier.account_type, category)
    fee = MarketplaceFee(
        stream=RevenueStream.booking_commission,
        company_id=carrier.id,
        contract_id=contract.id,
        base_amount=contract.price,
        percent=percent,
        amount=cents(contract.price * percent / 100),
        currency=contract.currency,
    )
    db.add(fee)
    return fee


def settle_commission(db: Session, contract_id: uuid.UUID, *, completed: bool) -> None:
    fee = db.scalar(select(MarketplaceFee).where(MarketplaceFee.contract_id == contract_id))
    if fee is None:
        return
    if completed:
        fee.earned_on = dt.date.today()
    else:
        fee.reversed = True


def charge(db: Session, stream: RevenueStream, company: Company) -> MarketplaceFee | None:
    """A flat platform charge such as a premium listing or a subscription period."""
    rule = find_rule(db, stream, company.account_type, None)
    if rule is None or rule.flat_amount == 0:
        return None
    fee = MarketplaceFee(
        stream=stream,
        company_id=company.id,
        base_amount=rule.flat_amount,
        percent=Decimal(100),
        amount=rule.flat_amount,
        currency=rule.currency,
        earned_on=dt.date.today(),
    )
    db.add(fee)
    return fee
