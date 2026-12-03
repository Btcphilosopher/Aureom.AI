from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from nexus.core import clock
from nexus.modules.deal import lifecycle
from nexus.modules.deal.models import PRE_TRADE_STAGES, TERMINAL_STAGES, Stage


def test_terminal_stages_have_no_exits():
    for stage in TERMINAL_STAGES:
        assert lifecycle.rules_from(stage) == []


def test_every_pre_trade_stage_can_be_cancelled_with_reason():
    for stage in PRE_TRADE_STAGES:
        rule = lifecycle.RULES[(stage, Stage.CANCELLED)]
        assert rule.requires_reason and rule.permission == "transaction.cancel"


def test_post_trade_cannot_be_cancelled():
    for stage in (Stage.LIVE, Stage.MATURED, Stage.TERMINATED):
        assert (stage, Stage.CANCELLED) not in lifecycle.RULES


def test_every_non_terminal_stage_reaches_closed_or_cancelled():
    graph: dict[Stage, set[Stage]] = {}
    for (src, dst) in lifecycle.RULES:
        graph.setdefault(src, set()).add(dst)
    for start in Stage:
        if start in TERMINAL_STAGES:
            continue
        seen, frontier = {start}, [start]
        while frontier:
            for nxt in graph.get(frontier.pop(), ()):
                if nxt not in seen:
                    seen.add(nxt)
                    frontier.append(nxt)
        assert seen & set(TERMINAL_STAGES), start


def test_approval_gates_are_in_place():
    names = lambda rule: {g.__name__ for g in rule.guards}  # noqa: E731
    assert "approvals_granted_risk_credit" in names(lifecycle.RULES[(Stage.RISK_REVIEW, Stage.DOCUMENTATION)])
    assert "approvals_granted_risk_credit_legal_compliance" in names(lifecycle.RULES[(Stage.DOCUMENTATION, Stage.EXECUTION)])
    assert "approvals_granted_risk_credit_legal_compliance" in names(lifecycle.RULES[(Stage.EXECUTION, Stage.LIVE)])
    assert lifecycle.RULES[(Stage.PRICING, Stage.RISK_REVIEW)].open_approvals == ("RISK", "CREDIT")


@dataclass
class _Txn:
    notional: Decimal | None = Decimal("1")
    currency: str | None = "GBP"
    effective_date: date | None = date(2027, 1, 1)
    maturity_date: date | None = date(2028, 1, 1)


@dataclass
class _Ctx:
    txn: _Txn = field(default_factory=_Txn)
    trade_date: date | None = None


def test_terms_complete_guard():
    assert lifecycle.terms_complete(_Ctx()) == []
    assert lifecycle.terms_complete(_Ctx(_Txn(notional=None, currency=None))) == ["Economic terms incomplete: notional, currency"]
    assert lifecycle.terms_complete(_Ctx(_Txn(maturity_date=date(2026, 1, 1)))) == ["Maturity date must be after the effective date"]


def test_maturity_and_trade_date_guards_use_the_clock():
    ctx = _Ctx()
    with clock.frozen_at(datetime(2027, 12, 31, tzinfo=UTC)):
        assert lifecycle.maturity_reached(ctx) == ["Maturity date 2028-01-01 not reached"]
    with clock.frozen_at(datetime(2028, 1, 1, tzinfo=UTC)):
        assert lifecycle.maturity_reached(ctx) == []
    with clock.frozen_at(datetime(2027, 6, 1, tzinfo=UTC)):
        assert lifecycle.trade_date_valid(_Ctx(trade_date=date(2027, 6, 2))) == ["Trade date cannot be in the future"]
        assert lifecycle.trade_date_valid(_Ctx(trade_date=date(2027, 6, 1))) == []
