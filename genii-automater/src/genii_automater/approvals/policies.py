"""The permission decision for every step. There is one path through here and no way to switch it off."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from ..config import Settings
from ..security.audit import canonical
from ..security.permissions import Identity, Level, Operation


class Verdict(StrEnum):
    ALLOW = "allow"
    APPROVAL = "approval"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    reason: str


def evaluate(identity: Identity, op: Operation, settings: Settings) -> Decision:
    missing = [s.value for s in op.scopes if not identity.has(s)]
    if missing:
        return Decision(
            Verdict.DENY, f"{identity.name or identity.user_id} does not have permission: {', '.join(missing)}"
        )
    if op.level >= Level.COMMIT:
        return Decision(Verdict.APPROVAL, "this creates an external commitment or cannot be undone")
    if op.level == Level.MODIFY and settings.approve_level3:
        return Decision(Verdict.APPROVAL, "this changes existing records or files")
    return Decision(Verdict.ALLOW, f"level {int(op.level)} ({op.level.label})")


def payload_hash(op: Operation, params: dict[str, Any], files: dict[str, str]) -> str:
    """Identity of an exact action. An approval is worthless for anything with a different hash."""
    return hashlib.sha256(
        canonical({"op": op.name, "level": int(op.level), "params": params, "files": files}).encode()
    ).hexdigest()


def may_decide(identity: Identity, *, requested_by: str, level: int, settings: Settings) -> str | None:
    """None when ``identity`` may decide, otherwise the reason it may not."""
    from ..security.permissions import Scope

    if not identity.has(Scope.APPROVE):
        return "your role cannot approve or reject"
    if settings.require_second_person and level >= Level.COMMIT and identity.user_id == requested_by:
        return "a Level 4 action must be approved by someone other than the person who started the run"
    return None
