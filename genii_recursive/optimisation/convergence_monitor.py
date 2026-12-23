"""Decides after every cycle whether another one is worth it. Several rules can end the recursion; none can extend it."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from ..core.cognitive_state import Cycle, Issue, Quality, Stop, Verdict
from ..core.config import RecursionSettings


@dataclass(frozen=True)
class Decision:
    stop: Stop | None
    detail: str

    @property
    def go_on(self) -> bool:
        return self.stop is None


class ConvergenceMonitor:
    """Follows Q over the cycles of one problem node."""

    def __init__(self, settings: RecursionSettings) -> None:
        self.settings = settings
        self.cycles: list[Cycle] = []
        self._errors: Counter[str] = Counter()
        self._statements: dict[str, str] = {}

    def record(self, cycle: Cycle) -> None:
        self.cycles.append(cycle)

    def note_issues(self, branch_id: str, issues: list[Issue]) -> bool:
        """Count grounded faults of a branch. True if one of them was already found in an earlier version."""
        repeated = False
        for fingerprint, issue in {i.fingerprint: i for i in issues if i.grounded}.items():
            key = f"{branch_id}:{fingerprint}"
            self._errors[key] += 1
            self._statements[key] = issue.statement
            repeated |= self._errors[key] > 1
        return repeated

    @property
    def improvement(self) -> float | None:
        """ΔQ = Q(S(t+1)) - Q(S(t)) of the latest cycle."""
        return self.cycles[-1].delta if self.cycles else None

    def decide(self, quality: Quality | None, verdict: Verdict | None, open_branches: int, expected_gain: float) -> Decision:
        """`expected_gain` is the rise in accuracy another cycle should bring, from measured results."""
        s = self.settings
        done = len(self.cycles) - 1
        if quality and verdict is Verdict.ACCEPTED and quality.total >= s.quality_threshold:
            return Decision(Stop.QUALITY_REACHED, f"verified, with quality {quality.total:.2f}")
        if done >= s.max_iterations:
            return Decision(Stop.MAX_ITERATIONS, f"the limit of {s.max_iterations} cycles was reached")
        if open_branches == 0:
            return Decision(Stop.NOTHING_TO_IMPROVE, "no branch is left to improve")
        for key, count in self._errors.items():
            if count > s.max_repeated_errors:
                return Decision(Stop.REPEATED_ERROR, f"found {count} times: {self._statements[key]}")
        recent = [c.delta for c in self.cycles[-s.patience :] if c.delta is not None]
        if len(recent) == s.patience and all(d < s.min_improvement for d in recent):
            return Decision(Stop.DIMINISHING_RETURNS, f"the last {s.patience} cycles added less than {s.min_improvement:g}")
        if expected_gain < s.min_improvement:
            return Decision(Stop.NOT_WORTH_IT, f"another cycle should add {expected_gain:.3f} to accuracy")
        return Decision(None, "quality can still improve")
