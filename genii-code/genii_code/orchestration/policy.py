"""What GENII CODE may do on its own, what needs a decision, and how decisions are collected."""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass

from genii_code.core.models import Approval, Event, Job, Mode, now, sha256
from genii_code.orchestration.events import EventBus
from genii_code.project.store import Store

ALLOW, ASK, DENY = "allow", "ask", "deny"


@dataclass(frozen=True)
class Action:
    id: str
    title: str
    #: Consequential actions are asked about every time. A project can forbid them, never wave them through.
    consequential: bool
    default: str = ASK


ACTIONS = {
    a.id: a
    for a in (
        Action("apply_changes", "Create or change files", False),
        Action("install_dependencies", "Download the declared dependencies", False, ALLOW),
        Action("send_to_model", "Send source code to the configured model", False, ALLOW),
        Action("delete_files", "Delete files", True),
        Action("overwrite_edits", "Replace lines you edited", True),
        Action("restore", "Return to an earlier checkpoint", True),
        Action("commit", "Commit to the repository", True),
        Action("branch", "Create or switch a branch", True),
    )
}


class Declined(Exception):
    """The user said no, or the project forbids it."""


class Cancelled(Exception):
    pass


def decide(action: str, mode: Mode, policy: dict[str, str]) -> str:
    rule = ACTIONS[action]
    chosen = policy.get(action)
    if chosen == DENY:
        return DENY
    if rule.consequential:
        return ASK
    if chosen in (ALLOW, ASK):
        return chosen
    return ALLOW if mode is Mode.AUTONOMOUS else rule.default


def validate_policy(policy: dict[str, str]) -> dict[str, str]:
    for action, value in policy.items():
        if action not in ACTIONS:
            raise ValueError(f"Unknown action: {action}")
        if value not in (ALLOW, ASK, DENY):
            raise ValueError(f"{value!r} is not one of allow, ask, deny.")
        if value == ALLOW and ACTIONS[action].consequential:
            raise ValueError(f"“{ACTIONS[action].title}” always needs a decision and cannot be allowed in advance.")
    return policy


class Approvals:
    def __init__(self, store: Store, bus: EventBus) -> None:
        self._store, self._bus = store, bus
        self._changed = threading.Condition()

    def request(self, job: Job, action: str, title: str, detail: str, payload: dict, cancelled: threading.Event) -> Approval:
        """Ask, and wait until somebody answers. The answer is bound to exactly this payload by its digest."""
        digest = sha256(json.dumps(payload, sort_keys=True, default=str))
        approval = Approval(job_id=job.id, action=action, title=title, detail=detail, payload={**payload, "digest": digest})
        self._store.save_approval(approval)
        self._bus.publish(Event(job_id=job.id, project=job.project, type="approval.requested", message=title, data={"approval": approval.model_dump(mode="json")}))
        while True:
            with self._changed:
                current = self._store.approval(approval.id)
                assert current is not None
                if current.status != "pending":
                    return current
                if cancelled.is_set():
                    self._close(current, "expired")
                    raise Cancelled
                self._changed.wait(timeout=1.0)

    def answer(self, approval_id: str, approved: bool) -> Approval:
        with self._changed:
            approval = self._store.approval(approval_id)
            if approval is None:
                raise KeyError(approval_id)
            if approval.status != "pending":
                raise ValueError(f"This request was already {approval.status}.")
            self._close(approval, "approved" if approved else "rejected")
            return approval

    def _close(self, approval: Approval, status: str) -> None:
        approval.status = status  # type: ignore[assignment]
        approval.decided_at = now()
        self._store.save_approval(approval)
        self._changed.notify_all()
        job = self._store.job(approval.job_id)
        self._bus.publish(Event(job_id=approval.job_id, project=job.project if job else None, type="approval.decided", message=f"{approval.title}: {status}", data={"id": approval.id, "status": status}))

    def expire(self, job_id: str) -> None:
        """Close the open requests of a job that no longer runs."""
        with self._changed:
            for approval in self._store.approvals(status="pending", job_id=job_id):
                self._close(approval, "expired")
