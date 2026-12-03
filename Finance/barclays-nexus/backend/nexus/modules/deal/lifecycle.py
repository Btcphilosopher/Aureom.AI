"""Transaction lifecycle state machine.

Rules are data: ``(source, target) → permission, guards, input requirements``. Guards are pure functions of a
``GuardContext`` returning blocker messages (empty = pass). Later phases add guards with ``register_guard``
(e.g. limit checks in Phase 3, signed-contract evidence in Phase 4, discharged obligations before closure)
without touching the state machine itself.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.core.context import Actor
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal.models import Stage, Transaction
from nexus.platform.workflow import service as workflow


@dataclass
class GuardContext:
    db: Session
    actor: Actor
    txn: Transaction
    client: LegalEntity
    reason: str | None = None
    trade_date: date | None = None


Guard = Callable[[GuardContext], list[str]]


@dataclass(frozen=True)
class Rule:
    source: Stage
    target: Stage
    label: str
    permission: str
    kind: str = "forward"  # forward | back | cancel | post_trade
    requires_reason: bool = False
    requires_trade_date: bool = False
    guards: tuple[Guard, ...] = ()
    # Approvals to open (for the transaction's current version) when the target stage is entered.
    open_approvals: tuple[str, ...] = ()


# --- Guards ---------------------------------------------------------------------------------------------------

def client_not_offboarded(c: GuardContext) -> list[str]:
    return [f"Client is {c.client.status.lower()}"] if c.client.status in ("OFFBOARDED", "SUSPENDED") else []


def terms_complete(c: GuardContext) -> list[str]:
    t, missing = c.txn, []
    if t.notional is None:
        missing.append("notional")
    if t.currency is None:
        missing.append("currency")
    if t.maturity_date is None:
        missing.append("maturity date")
    blockers = [f"Economic terms incomplete: {', '.join(missing)}"] if missing else []
    if t.maturity_date and t.effective_date and t.maturity_date <= t.effective_date:
        blockers.append("Maturity date must be after the effective date")
    return blockers


def client_kyc_approved(c: GuardContext) -> list[str]:
    return [] if c.client.kyc_status == "APPROVED" else [f"Client KYC is {c.client.kyc_status.replace('_', ' ').lower()}"]


def client_reviewable(c: GuardContext) -> list[str]:
    return [] if c.client.status in ("ONBOARDING", "ACTIVE") else [f"Client status is {c.client.status.lower()}"]


def client_active(c: GuardContext) -> list[str]:
    return [] if c.client.status == "ACTIVE" else ["Client must be ACTIVE to trade"]


def approvals_granted(*types: str) -> Guard:
    def guard(c: GuardContext) -> list[str]:
        granted = workflow.approved_types(c.db, c.txn.id, c.txn.version)
        missing = [t for t in types if t not in granted]
        return [f"{t.title()} approval for version {c.txn.version} not granted" for t in missing]

    guard.__name__ = f"approvals_granted_{'_'.join(types).lower()}"
    return guard


def maturity_reached(c: GuardContext) -> list[str]:
    if c.txn.maturity_date is None:
        return ["No maturity date recorded"]
    return [] if c.txn.maturity_date <= clock.today() else [f"Maturity date {c.txn.maturity_date.isoformat()} not reached"]


def trade_date_valid(c: GuardContext) -> list[str]:
    if c.trade_date is None:
        return []
    if c.trade_date > clock.today():
        return ["Trade date cannot be in the future"]
    if c.txn.maturity_date and c.trade_date >= c.txn.maturity_date:
        return ["Trade date must be before maturity"]
    return []


# --- Rules ----------------------------------------------------------------------------------------------------

S = Stage
_PRE_TRADE_CANCELLABLE = (S.ORIGINATION, S.STRUCTURING, S.PRICING, S.RISK_REVIEW, S.DOCUMENTATION, S.EXECUTION)

_RULES: list[Rule] = [
    Rule(S.ORIGINATION, S.STRUCTURING, "Start structuring", "transaction.originate", guards=(client_not_offboarded,)),
    Rule(S.STRUCTURING, S.PRICING, "Send to pricing", "transaction.structure", guards=(terms_complete,)),
    Rule(S.PRICING, S.STRUCTURING, "Return to structuring", "transaction.structure", kind="back"),
    Rule(S.PRICING, S.RISK_REVIEW, "Submit for risk & credit approval", "transaction.submit",
         guards=(terms_complete, client_kyc_approved, client_reviewable), open_approvals=("RISK", "CREDIT")),
    Rule(S.RISK_REVIEW, S.STRUCTURING, "Reopen for restructuring", "transaction.structure", kind="back",
         requires_reason=True),
    Rule(S.RISK_REVIEW, S.DOCUMENTATION, "Proceed to documentation", "transaction.document",
         guards=(approvals_granted("RISK", "CREDIT"),), open_approvals=("LEGAL", "COMPLIANCE")),
    Rule(S.DOCUMENTATION, S.STRUCTURING, "Reopen for restructuring", "transaction.structure", kind="back",
         requires_reason=True),
    Rule(S.DOCUMENTATION, S.EXECUTION, "Release for execution", "transaction.document",
         guards=(approvals_granted("RISK", "CREDIT", "LEGAL", "COMPLIANCE"),)),
    Rule(S.EXECUTION, S.LIVE, "Execute (simulated)", "transaction.execute", requires_trade_date=True,
         guards=(client_active, client_kyc_approved, approvals_granted("RISK", "CREDIT", "LEGAL", "COMPLIANCE"),
                 trade_date_valid)),
    Rule(S.LIVE, S.MATURED, "Mark matured", "transaction.lifecycle", kind="post_trade", guards=(maturity_reached,)),
    Rule(S.LIVE, S.TERMINATED, "Terminate early", "transaction.lifecycle", kind="post_trade", requires_reason=True),
    Rule(S.MATURED, S.CLOSED, "Close transaction", "transaction.lifecycle", kind="post_trade"),
    Rule(S.TERMINATED, S.CLOSED, "Close transaction", "transaction.lifecycle", kind="post_trade"),
    *[Rule(src, S.CANCELLED, "Cancel", "transaction.cancel", kind="cancel", requires_reason=True)
      for src in _PRE_TRADE_CANCELLABLE],
]

_extra_guards: dict[tuple[Stage, Stage], list[Guard]] = {}


def register_guard(source: Stage, target: Stage, guard: Guard) -> None:
    """Attach an additional guard to an existing transition (used by later-phase modules)."""
    if (source, target) not in RULES:
        raise KeyError(f"No transition {source} → {target}")
    _extra_guards.setdefault((source, target), []).append(guard)


RULES: dict[tuple[Stage, Stage], Rule] = {(r.source, r.target): r for r in _RULES}


def rules_from(stage: Stage) -> list[Rule]:
    return [r for r in _RULES if r.source == stage]


@dataclass
class Evaluation:
    rule: Rule
    permitted: bool
    blockers: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return self.permitted and not self.blockers


def evaluate(rule: Rule, ctx: GuardContext, *, check_inputs: bool) -> Evaluation:
    permitted = ctx.actor.has(rule.permission)
    blockers: list[str] = []
    for guard in (*rule.guards, *_extra_guards.get((rule.source, rule.target), [])):
        blockers.extend(guard(ctx))
    if check_inputs:
        if rule.requires_reason and not (ctx.reason and ctx.reason.strip()):
            blockers.append("A reason is required")
        if rule.requires_trade_date and ctx.trade_date is None:
            blockers.append("A trade date is required")
    return Evaluation(rule, permitted, blockers)
