"""Execution and step states, and the transitions that are legal between them."""

from __future__ import annotations

from enum import StrEnum

from .errors import Conflict


class ExecutionState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_INPUT = "waiting_input"
    PAUSED = "paused"
    INTERRUPTED = "interrupted"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self in TERMINAL

    @property
    def waiting(self) -> bool:
        return self in (ExecutionState.WAITING_APPROVAL, ExecutionState.WAITING_INPUT)


TERMINAL = frozenset(
    {ExecutionState.COMPLETED, ExecutionState.FAILED, ExecutionState.REJECTED, ExecutionState.CANCELLED}
)

_S = ExecutionState
_TRANSITIONS: dict[ExecutionState, frozenset[ExecutionState]] = {
    _S.PENDING: frozenset({_S.RUNNING, _S.CANCELLED, _S.PAUSED, _S.FAILED}),
    _S.RUNNING: frozenset(
        {
            _S.WAITING_APPROVAL,
            _S.WAITING_INPUT,
            _S.PAUSED,
            _S.INTERRUPTED,
            _S.COMPLETED,
            _S.FAILED,
            _S.REJECTED,
            _S.CANCELLED,
        }
    ),
    _S.WAITING_APPROVAL: frozenset({_S.PENDING, _S.RUNNING, _S.PAUSED, _S.CANCELLED, _S.REJECTED, _S.FAILED}),
    _S.WAITING_INPUT: frozenset({_S.PENDING, _S.RUNNING, _S.PAUSED, _S.CANCELLED, _S.REJECTED, _S.FAILED}),
    _S.PAUSED: frozenset({_S.PENDING, _S.RUNNING, _S.CANCELLED}),
    _S.INTERRUPTED: frozenset({_S.PENDING, _S.RUNNING, _S.CANCELLED, _S.FAILED}),
    # A failed run can be resumed after its cause is fixed; completed steps are not repeated.
    _S.FAILED: frozenset({_S.PENDING, _S.RUNNING}),
    _S.COMPLETED: frozenset(),
    _S.REJECTED: frozenset(),
    _S.CANCELLED: frozenset(),
}


def check_transition(current: ExecutionState | str, new: ExecutionState | str) -> ExecutionState:
    cur, nxt = ExecutionState(current), ExecutionState(new)
    if cur != nxt and nxt not in _TRANSITIONS[cur]:
        raise Conflict(f"an execution that is {cur} cannot become {nxt}")
    return nxt


class StepState(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    REJECTED = "rejected"
    ROLLED_BACK = "rolled_back"
