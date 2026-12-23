"""Quality control for synthetic data.

Checks, each returning per-row verdicts where it applies and batch-level statistics:

* **duplicates** – exact copies within the batch, and copies of real records (memorisation).
* **excessive similarity** – distance to closest real record (DCR) in standardised space; rows closer than
  ``min_distance`` × the median real-holdout-to-train nearest-neighbour distance are rejected as copies. The batch's median DCR is
  reported next to the real-holdout baseline.
* **fabricated facts / contradictions** – text is run through the knowledge extractor; a claim about a known
  entity whose value disagrees with an established value is a contradiction; a claim the graph has no support
  for is unverifiable. Both are rejected from training. Claims that agree with established facts pass.
* **internal contradictions** – the same entity and attribute with different values inside the batch.
* **plausibility** – numeric values outside physical bounds (negative absolute temperatures, densities...).
* **mode collapse** – density and coverage (Naeem et al., 2020) of the synthetic rows against held-out real rows,
  plus the fraction of unique rows. Low coverage rejects the whole batch.
* **distribution drift** – per-column comparison with held-out real data (``DistributionMonitor``).
* **utility** – train-on-synthetic, test-on-real: a ridge model predicting each numeric column from the others,
  trained on synthetic rows and evaluated on held-out real rows, against the same model trained on real rows.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from ..common import units
from ..common.hashing import canonical_json, sha256_text
from ..common.text import normalise_name


@dataclass
class QCResult:
    n: int
    approved: list[bool]
    reasons: dict[str, int] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)
    batch_rejected: str | None = None

    @property
    def n_approved(self) -> int:
        return 0 if self.batch_rejected else sum(self.approved)

    def reject(self, i: int, reason: str) -> None:
        if self.approved[i]:
            self.approved[i] = False
        self.reasons[reason] = self.reasons.get(reason, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out.pop("approved")
        out["n_approved"] = self.n_approved
        return out


def _matrix(rows: list[dict[str, Any]], columns: list[str]) -> np.ndarray:
    return np.array([[float(r[c]) if isinstance(r.get(c), (int, float)) else np.nan for c in columns] for r in rows],
                    dtype=np.float64) if rows else np.zeros((0, len(columns)))


def _nn_distances(a: np.ndarray, b: np.ndarray, exclude_self: bool = False) -> np.ndarray:
    out = np.empty(len(a))
    for start in range(0, len(a), 512):
        chunk = a[start:start + 512]
        d = np.sqrt(((chunk[:, None, :] - b[None, :, :]) ** 2).sum(-1))
        if exclude_self:
            d[d == 0] = np.inf
        out[start:start + 512] = d.min(axis=1)
    return out


def density_coverage(real: np.ndarray, fake: np.ndarray, k: int = 5) -> dict[str, float]:
    """Naeem et al. (2020). Radius of each real point = distance to its k-th real neighbour."""
    if len(real) <= k or len(fake) == 0:
        return {"density": float("nan"), "coverage": float("nan")}
    d_rr = np.sqrt(((real[:, None, :] - real[None, :, :]) ** 2).sum(-1))
    radius = np.sort(d_rr, axis=1)[:, k]
    d_rf = np.sqrt(((real[:, None, :] - fake[None, :, :]) ** 2).sum(-1))  # [real, fake]
    inside = d_rf <= radius[:, None]
    density = inside.sum() / (k * len(fake))
    coverage = float(np.mean((d_rf.min(axis=1)) <= radius))
    return {"density": float(density), "coverage": coverage}


def tstr_utility(train_real: np.ndarray, synth: np.ndarray, test_real: np.ndarray) -> dict[str, float]:
    """Mean R² over target columns: model trained on synthetic vs on real, both tested on held-out real."""
    from sklearn.linear_model import Ridge
    from sklearn.metrics import r2_score

    d = test_real.shape[1]
    if d < 2 or len(test_real) < 5 or len(synth) < 5 or len(train_real) < 5:
        return {"r2_synthetic": float("nan"), "r2_real": float("nan")}
    r_syn, r_real = [], []
    for j in range(d):
        others = [i for i in range(d) if i != j]
        if np.std(test_real[:, j]) == 0:
            continue
        m_syn = Ridge(alpha=1.0).fit(synth[:, others], synth[:, j])
        m_real = Ridge(alpha=1.0).fit(train_real[:, others], train_real[:, j])
        r_syn.append(r2_score(test_real[:, j], m_syn.predict(test_real[:, others])))
        r_real.append(r2_score(test_real[:, j], m_real.predict(test_real[:, others])))
    return {"r2_synthetic": float(np.mean(r_syn)) if r_syn else float("nan"),
            "r2_real": float(np.mean(r_real)) if r_real else float("nan")}


class QualityControl:
    def __init__(self, kg: Any = None, extractor: Any = None, monitor: Any = None, min_distance: float = 0.1,
                 min_coverage: float = 0.3, numeric_tolerance: float = 0.02, max_utility_gap: float = 0.25) -> None:
        self.max_utility_gap = max_utility_gap
        self.kg = kg
        self.extractor = extractor
        self.monitor = monitor
        self.min_distance = min_distance
        self.min_coverage = min_coverage
        self.tolerance = numeric_tolerance

    # ------------------------------------------------------------------------------------------- tables
    def check_table(self, rows: list[dict[str, Any]], columns: list[str], numeric: list[str],
                    real_train: list[dict[str, Any]], real_holdout: list[dict[str, Any]],
                    column_units: dict[str, str | None] | None = None, anonymised: list[str] | None = None,
                    schema: Any = None) -> QCResult:
        qc = QCResult(len(rows), [True] * len(rows))
        anonymised = anonymised or []
        compare_columns = [c for c in columns if c not in anonymised]
        # exact duplicates within the batch and of real records
        real_hashes = {sha256_text(canonical_json({c: r.get(c) for c in compare_columns}))
                       for r in real_train + real_holdout}
        seen: set[str] = set()
        for i, r in enumerate(rows):
            h = sha256_text(canonical_json({c: r.get(c) for c in compare_columns}))
            if h in seen:
                qc.reject(i, "duplicate_in_batch")
            elif h in real_hashes:
                qc.reject(i, "copy_of_real_record")
            seen.add(h)
        qc.metrics["unique_fraction"] = len(seen) / max(1, len(rows))
        # plausibility
        for i, r in enumerate(rows):
            for c in numeric:
                unit = (column_units or {}).get(c)
                v = r.get(c)
                if unit and isinstance(v, (int, float)) and not units.plausible(float(v), unit):
                    qc.reject(i, f"implausible:{c}")
                    break
        # distance to closest record and collapse
        if numeric:
            train = _matrix(real_train, numeric)
            hold = _matrix(real_holdout, numeric)
            fake = _matrix(rows, numeric)
            train = train[~np.isnan(train).any(axis=1)]
            hold = hold[~np.isnan(hold).any(axis=1)]
            ok = ~np.isnan(fake).any(axis=1)
            if len(train) >= 5 and ok.any():
                mean, std = train.mean(axis=0), train.std(axis=0) + 1e-9
                zt, zf = (train - mean) / std, (fake[ok] - mean) / std
                zh = (hold - mean) / std if len(hold) else np.zeros((0, len(numeric)))
                dcr = _nn_distances(zf, zt)
                baseline = float(np.median(_nn_distances(zh, zt))) if len(zh) else float(
                    np.median(_nn_distances(zt, zt, exclude_self=True)))
                qc.metrics.update(dcr_median=float(np.median(dcr)), dcr_real_baseline=baseline)
                # min_distance is a fraction of the typical real-to-real nearest-neighbour distance
                threshold = self.min_distance * baseline if baseline > 0 else self.min_distance
                for idx, dist in zip(np.flatnonzero(ok), dcr):
                    if dist < threshold:
                        qc.reject(int(idx), "too_close_to_real_record")
                ref = zh if len(zh) >= 10 else zt
                dc = density_coverage(ref[:2000], zf[:2000])
                qc.metrics.update(dc)
                if not math.isnan(dc["coverage"]) and dc["coverage"] < self.min_coverage:
                    qc.batch_rejected = f"mode_collapse(coverage={dc['coverage']:.2f})"
                if len(hold) >= 5:
                    utility = tstr_utility(train, fake[ok], hold)
                    qc.metrics["utility"] = utility
                    gap = utility["r2_real"] - utility["r2_synthetic"]
                    if not math.isnan(gap) and gap > self.max_utility_gap:
                        qc.batch_rejected = qc.batch_rejected or f"low_utility(r2 {utility['r2_synthetic']:.2f} vs real {utility['r2_real']:.2f})"
        # rows that still name a known entity are fact-checked like text
        if self.extractor is not None and schema is not None and self.kg is not None:
            import pyarrow as pa

            table = pa.Table.from_pylist([{**r, "_record_id": str(i)} for i, r in enumerate(rows)])
            fabricated = 0
            for claim in self.extractor.extract_table(table, schema):
                verdict = self._agrees(claim.value_num, claim.unit, claim.object,
                                       self._established(claim.subject, claim.relation))
                if verdict is False:
                    i = int(claim.record_id)
                    if qc.approved[i]:
                        fabricated += 1
                    qc.reject(i, "contradicts_established_fact")
            qc.metrics["fabricated_rows"] = fabricated
        # distribution drift against held-out real data
        if self.monitor is not None and real_holdout:
            approved_rows = [r for r, a in zip(rows, qc.approved) if a]
            categorical = {c for c in compare_columns if c not in numeric}
            drift = self.monitor.compare_rows(real_holdout, approved_rows, compare_columns, categorical)
            qc.metrics["drift"] = {"drifted": drift.drifted, "fraction": drift.drift_fraction, "engine": drift.engine}
            if drift.drift_fraction > 0.5:
                qc.batch_rejected = qc.batch_rejected or f"distribution_drift({len(drift.drifted)} columns)"
        return qc

    # ------------------------------------------------------------------------------------------- text / facts
    def _established(self, entity: str, attribute: str) -> list[tuple[str, float | None, str | None, str]]:
        node = self.kg.find(entity) if self.kg is not None else None
        if not node:
            return []
        return [(c["value"], c.get("canonical_value"), c.get("canonical_unit"), c["status"])
                for c in node.get("claims", []) if c["attribute"] == attribute and c.get("origin") != "synthetic"]

    def _agrees(self, value_num: float | None, unit: str | None, text: str,
                known: list[tuple[str, float | None, str | None, str]]) -> bool | None:
        """True: agrees with an established value; False: contradicts one; None: no established value."""
        from ..memory.knowledge_graph import Status

        established = [k for k in known if k[3] in Status.TRAINABLE]
        if not established:
            return None
        if value_num is not None and unit:
            conv = units.to_canonical(value_num, unit)
            if conv:
                for _, canon, cunit, _ in established:
                    if canon is not None and cunit == conv[1]:
                        if abs(conv[0] - canon) <= self.tolerance * max(abs(conv[0]), abs(canon), 1e-12):
                            return True
                return False
        return any(normalise_name(v) == normalise_name(text) for v, _, _, _ in established) or False

    def check_examples(self, rows: list[dict[str, Any]], allow_derived: bool = True) -> QCResult:
        """Text examples (prompt/completion). Programmatic rows derived from an established fact are checked
        against that fact; free text is checked claim by claim."""
        qc = QCResult(len(rows), [True] * len(rows))
        seen: set[str] = set()
        batch_values: dict[tuple[str, str], set[str]] = {}
        contradictions = unverifiable = supported = 0
        for i, r in enumerate(rows):
            key = sha256_text(r.get("prompt", "") + "\x1f" + r["completion"])
            if key in seen:
                qc.reject(i, "duplicate_in_batch")
                continue
            seen.add(key)
            text = (r.get("prompt", "") + r["completion"]).replace(" |", "").strip()
            claims = []
            if self.extractor is not None:
                if r.get("prompt", "").count("|") >= 2:
                    subject, relation = [p.strip() for p in r["prompt"].split("|")[:2]]
                    obj = r["completion"].strip()
                    q = units.find_quantities(obj)
                    claims = [(subject, relation.replace(" ", "_"), obj, q[0][0] if len(q) == 1 else None,
                               q[0][1] if len(q) == 1 else None)]
                else:
                    claims = [(c.subject, c.relation, c.object, c.value_num, c.unit)
                              for c in self.extractor.extract_text(text) if c.polarity]
            verdicts = []
            for subject, relation, obj, num, unit in claims:
                conv = units.to_canonical(num, unit) if num is not None and unit else None
                value_key = f"{conv[0]:.4g} {conv[1]}" if conv else normalise_name(obj)
                batch_values.setdefault((normalise_name(subject), relation), set()).add(value_key)
                verdicts.append(self._agrees(num, unit, obj, self._established(subject, relation)))
            if any(v is False for v in verdicts):
                contradictions += 1
                qc.reject(i, "contradicts_established_fact")
            elif claims and all(v is None for v in verdicts) and not (allow_derived and r.get("fact_id")):
                unverifiable += 1
                qc.reject(i, "unverifiable_claim")
            elif not claims and r.get("derivation") == "model_sample":
                qc.reject(i, "no_checkable_content")
            else:
                supported += int(bool(claims))
        internal = [k for k, v in batch_values.items() if len(v) > 1 and k[1] not in {"is_a", "used_for", "contains"}]
        qc.metrics.update(contradictions=contradictions, unverifiable=unverifiable, supported=supported,
                          internal_conflicts=len(internal), unique_fraction=len(seen) / max(1, len(rows)))
        return qc
