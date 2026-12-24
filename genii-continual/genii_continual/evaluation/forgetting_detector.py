"""Forgetting detection: which earlier tasks did a candidate model get worse on, and is the drop real?

For each task the candidate's retention score is compared with the production model's (or with the best score
the task ever had). A drop counts as forgetting when it exceeds ``tolerance`` *and* is statistically supported:

* probe accuracies (proportions): one-sided two-proportion z-test;
* loss-based scores: paired bootstrap over per-example losses is not available from summary scores, so a drop is
  supported when it exceeds both the tolerance and the standard error implied by the number of examples.

Tasks flagged here are the relearning stage's targets, and any flagged task above ``max_task_regression`` blocks
promotion.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from scipy import stats


@dataclass
class Regression:
    task_id: str
    kind: str
    reference: float
    candidate: float
    drop: float
    p_value: float | None
    significant: bool
    reference_source: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def two_proportion_p(p_ref: float, n_ref: int, p_new: float, n_new: int) -> float:
    if n_ref <= 0 or n_new <= 0:
        return 1.0
    pooled = (p_ref * n_ref + p_new * n_new) / (n_ref + n_new)
    se = math.sqrt(max(pooled * (1 - pooled) * (1 / n_ref + 1 / n_new), 1e-12))
    z = (p_ref - p_new) / se
    return float(stats.norm.sf(z))


class ForgettingDetector:
    def __init__(self, tolerance: float = 0.01, alpha: float = 0.05) -> None:
        self.tolerance = tolerance
        self.alpha = alpha

    def compare(self, reference: dict[str, dict[str, Any]], candidate: dict[str, dict[str, Any]],
                best_ever: dict[str, float] | None = None) -> list[Regression]:
        """``reference``/``candidate``: task id -> TaskScore dict. Returns regressions sorted by size."""
        out = []
        for task_id, cand in candidate.items():
            ref = reference.get(task_id)
            ref_value, source = (ref["retention"], "production") if ref else (None, "")
            if best_ever and task_id in best_ever and (ref_value is None or best_ever[task_id] > ref_value):
                ref_value, source = best_ever[task_id], "best_ever"
            if ref_value is None or cand["retention"] is None or math.isnan(cand["retention"]) or math.isnan(ref_value):
                continue
            drop = ref_value - cand["retention"]
            if drop <= self.tolerance:
                continue
            n = int(cand.get("n_retention") or 0)
            if cand.get("probe_train") is not None:
                p = two_proportion_p(ref_value, n, cand["retention"], n)
                significant = p < self.alpha
            else:
                # score ~ 1 − L/ln256; per-example losses vary by about 0.5 nats → se of the mean score
                se = 0.5 / math.log(256) / math.sqrt(max(1, n))
                p = float(stats.norm.sf(drop / se))
                significant = p < self.alpha
            out.append(Regression(task_id, cand["kind"], ref_value, cand["retention"], drop, p, significant, source))
        return sorted(out, key=lambda r: -r.drop)

    @staticmethod
    def relearning_targets(regressions: list[Regression], scores: dict[str, dict[str, Any]],
                           weakest: int = 3) -> list[str]:
        """Tasks to relearn: significant regressions first, then the weakest tasks by retention."""
        targets = [r.task_id for r in regressions if r.significant]
        ranked = sorted((s for s in scores.values() if s["retention"] is not None and not math.isnan(s["retention"])),
                        key=lambda s: s["retention"])
        for s in ranked[:weakest]:
            if s["task_id"] not in targets:
                targets.append(s["task_id"])
        return targets
