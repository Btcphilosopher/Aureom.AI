"""Signals a step can raise to end or suspend its run."""

from __future__ import annotations

from .errors import GeniiError


class Suspended(Exception):
    """The step waits for a person. ``kind`` is 'approval' or 'input'."""

    def __init__(self, kind: str, approval_id: str) -> None:
        super().__init__(f"waiting for {kind} {approval_id}")
        self.kind, self.approval_id = kind, approval_id


class StepRejected(GeniiError):
    """A person said no. The step did not run."""

    code = "rejected"
