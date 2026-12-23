"""Decides how much computation a problem gets, and whether another cycle is worth its cost."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from ..core.config import BudgetSettings


class CycleRecord(BaseModel):
    """How often a cycle at this depth repaired a wrong answer, and how often it broke a right one."""

    wrong_before: float = 0
    repaired: float = 0
    right_before: float = 0
    broken: float = 0


class ComputeAllocator:
    """Knows from measurement what cycles achieve. Before that, it assumes they repair a fifth and break a fiftieth."""

    PRIOR = CycleRecord(wrong_before=5, repaired=1, right_before=50, broken=1)

    def __init__(self, records: dict[str, CycleRecord] | None = None) -> None:
        self.records = records or {}

    @staticmethod
    def _key(domain: str, cycle: int) -> str:
        return f"{domain}:{min(cycle, 4)}"

    def record(self, domain: str, cycle: int, right_before: bool, right_after: bool) -> None:
        entry = self.records.setdefault(self._key(domain, cycle), CycleRecord())
        if right_before:
            entry.right_before += 1
            entry.broken += not right_after
        else:
            entry.wrong_before += 1
            entry.repaired += right_after

    def expected_gain(self, domain: str, cycle: int, accuracy: float) -> float:
        """The rise in the chance of being right that cycle number `cycle` should bring."""
        entry, prior = self.records.get(self._key(domain, cycle), CycleRecord()), self.PRIOR
        repair = (entry.repaired + prior.repaired) / (entry.wrong_before + prior.wrong_before)
        damage = (entry.broken + prior.broken) / (entry.right_before + prior.right_before)
        return (1 - accuracy) * repair - accuracy * damage

    @staticmethod
    def share(total: BudgetSettings, parts: int) -> BudgetSettings:
        """An equal part of a budget, for one of several subproblems."""
        return total.model_copy(
            update={"max_tokens": max(1, total.max_tokens // parts), "max_model_calls": max(1, total.max_model_calls // parts)}
        )

    @staticmethod
    def branches(wanted: int, tokens_left: int, tokens_per_branch: int) -> int:
        """As many branches as fit with one round of criticism and improvement each. At least one."""
        return max(1, min(wanted, tokens_left // max(1, 3 * tokens_per_branch)))

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "cycles.json"
        path.write_text(json.dumps({k: v.model_dump() for k, v in self.records.items()}, indent=2) + "\n")
        return path

    @classmethod
    def load(cls, folder: Path) -> ComputeAllocator:
        path = folder / "cycles.json"
        rows = json.loads(path.read_text()) if path.exists() else {}
        return cls({k: CycleRecord.model_validate(v) for k, v in rows.items()})
