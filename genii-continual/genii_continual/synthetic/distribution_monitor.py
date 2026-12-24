"""Distribution monitoring: how far synthetic (or newly arrived) data departs from real reference data.

Per column the statistics engine (R when available) runs a two-sample Kolmogorov–Smirnov test and the
1-Wasserstein distance for numeric columns, and a chi-square test with total-variation distance for categorical
columns. A column drifts when its p-value is below ``alpha`` *and* its effect size is material (scaled W1 or TV
above ``min_effect``): with thousands of rows a negligible difference is always "significant".

The same monitor compares successive versions of a real dataset (data drift between arrivals).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np


@dataclass
class DriftReport:
    columns: dict[str, dict[str, Any]] = field(default_factory=dict)
    drifted: list[str] = field(default_factory=list)
    engine: str = "python"

    @property
    def drift_fraction(self) -> float:
        return len(self.drifted) / max(1, len(self.columns))

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["drift_fraction"] = self.drift_fraction
        return out


class DistributionMonitor:
    def __init__(self, stats_engine: Any, alpha: float = 0.001, min_effect: float = 0.25) -> None:
        self.stats = stats_engine
        self.alpha = alpha
        self.min_effect = min_effect

    def compare(self, reference: dict[str, list[Any]], candidate: dict[str, list[Any]],
                categorical: set[str] | None = None) -> DriftReport:
        categorical = categorical or set()
        payload: dict[str, Any] = {"columns": {}}
        for name, ref in reference.items():
            if name not in candidate:
                continue
            if name in categorical:
                payload["columns"][name] = {"kind": "categorical", "a": [str(v) for v in ref],
                                            "b": [str(v) for v in candidate[name]]}
            else:
                a = [float(v) for v in ref if v is not None and np.isfinite(float(v))]
                b = [float(v) for v in candidate[name] if v is not None and np.isfinite(float(v))]
                payload["columns"][name] = {"kind": "numeric", "a": a, "b": b}
        if not payload["columns"]:
            return DriftReport()
        result = self.stats.run("distribution_compare", payload)
        report = DriftReport(columns=result.get("columns", {}), engine=result.get("engine", self.stats.engine))
        for name, r in report.columns.items():
            p = r.get("p_value")
            effect = r.get("wasserstein_scaled") if r.get("kind") == "numeric" else r.get("total_variation")
            if p is not None and p < self.alpha and effect is not None and effect > self.min_effect:
                report.drifted.append(name)
        return report

    def compare_rows(self, reference_rows: list[dict[str, Any]], candidate_rows: list[dict[str, Any]],
                     columns: list[str], categorical: set[str] | None = None) -> DriftReport:
        ref = {c: [r.get(c) for r in reference_rows if r.get(c) is not None] for c in columns}
        cand = {c: [r.get(c) for r in candidate_rows if r.get(c) is not None] for c in columns}
        return self.compare(ref, cand, categorical)
