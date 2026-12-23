"""Statistical relationship discovery: correlations with false-discovery-rate control, normalised mutual
information with a G-test, Granger causality for ordered data, and comparison of the same attributes across
datasets."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import stats


@dataclass
class Relationship:
    a: str
    b: str
    kind: str  # correlation | mutual_information | granger
    strength: float
    p_value: float
    q_value: float | None = None
    n: int = 0
    details: dict[str, Any] = field(default_factory=dict)


def benjamini_hochberg(p_values: list[float]) -> list[float]:
    p = np.asarray(p_values, dtype=float)
    n = len(p)
    if n == 0:
        return []
    order = np.argsort(p)
    ranked = p[order] * n / (np.arange(n) + 1)
    q = np.minimum.accumulate(ranked[::-1])[::-1]
    out = np.empty(n)
    out[order] = np.minimum(q, 1.0)
    return out.tolist()


def correlations(matrix: np.ndarray, names: list[str], alpha: float = 0.01, min_abs: float = 0.3) -> list[Relationship]:
    rels: list[Relationship] = []
    n_cols = matrix.shape[1]
    for i in range(n_cols):
        for j in range(i + 1, n_cols):
            mask = np.isfinite(matrix[:, i]) & np.isfinite(matrix[:, j])
            x, y = matrix[mask, i], matrix[mask, j]
            if len(x) < 8 or np.std(x) == 0 or np.std(y) == 0:
                continue
            r, p = stats.pearsonr(x, y)
            rho, p_s = stats.spearmanr(x, y)
            rels.append(Relationship(names[i], names[j], "correlation", float(r), float(min(p, p_s)), n=len(x),
                                     details={"pearson": float(r), "spearman": float(rho)}))
    q = benjamini_hochberg([r.p_value for r in rels])
    for rel, qv in zip(rels, q):
        rel.q_value = qv
    return [r for r in rels if r.q_value is not None and r.q_value <= alpha and abs(r.strength) >= min_abs]


def _discretise(values: np.ndarray, bins: int = 8) -> np.ndarray:
    if values.dtype.kind in {"U", "O", "S"}:
        _, codes = np.unique(values.astype(str), return_inverse=True)
        return codes
    finite = np.isfinite(values)
    out = np.full(len(values), -1, dtype=np.int64)
    if finite.sum() == 0:
        return out
    edges = np.unique(np.quantile(values[finite], np.linspace(0, 1, bins + 1)[1:-1]))
    out[finite] = np.searchsorted(edges, values[finite])
    return out


def normalised_mutual_information(x: np.ndarray, y: np.ndarray) -> tuple[float, float, int]:
    """(NMI in [0, 1], G-test p-value, n) between two variables, numeric ones binned by quantiles."""
    cx, cy = _discretise(x), _discretise(y)
    ok = (cx >= 0) & (cy >= 0)
    cx, cy = cx[ok], cy[ok]
    n = len(cx)
    if n < 20:
        return 0.0, 1.0, n
    table = np.zeros((cx.max() + 1, cy.max() + 1))
    np.add.at(table, (cx, cy), 1)
    table = table[table.sum(axis=1) > 0][:, table.sum(axis=0) > 0]
    if table.shape[0] < 2 or table.shape[1] < 2:
        return 0.0, 1.0, n
    pxy = table / n
    px, py = pxy.sum(axis=1, keepdims=True), pxy.sum(axis=0, keepdims=True)
    nz = pxy > 0
    mi = float(np.sum(pxy[nz] * np.log(pxy[nz] / (px @ py)[nz])))
    hx = -float(np.sum(px[px > 0] * np.log(px[px > 0])))
    hy = -float(np.sum(py[py > 0] * np.log(py[py > 0])))
    nmi = mi / np.sqrt(hx * hy) if hx > 0 and hy > 0 else 0.0
    g = 2 * n * mi
    dof = (table.shape[0] - 1) * (table.shape[1] - 1)
    return float(nmi), float(stats.chi2.sf(g, dof)), n


def mutual_information(columns: dict[str, np.ndarray], alpha: float = 0.01, min_nmi: float = 0.25) -> list[Relationship]:
    names = list(columns)
    rels = []
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            nmi, p, n = normalised_mutual_information(columns[names[i]], columns[names[j]])
            rels.append(Relationship(names[i], names[j], "mutual_information", nmi, p, n=n))
    q = benjamini_hochberg([r.p_value for r in rels])
    for rel, qv in zip(rels, q):
        rel.q_value = qv
    return [r for r in rels if r.q_value <= alpha and r.strength >= min_nmi]


def _lagged(series: np.ndarray, lag: int) -> np.ndarray:
    return np.column_stack([series[lag - k - 1: len(series) - k - 1] for k in range(lag)])


def _make_stationary(x: np.ndarray) -> np.ndarray:
    t = np.arange(len(x))
    slope, _, r, p, _ = stats.linregress(t, x)
    if p < 0.01 and r * r > 0.3:
        return np.diff(x)
    return x


def granger_test(cause: np.ndarray, effect: np.ndarray, max_lag: int = 4) -> dict[str, Any] | None:
    """Does the past of ``cause`` improve prediction of ``effect`` beyond the effect's own past? F-test per lag,
    smallest p-value reported with a Bonferroni correction over lags."""
    ok = np.isfinite(cause) & np.isfinite(effect)
    x, y = cause[ok], effect[ok]
    if len(x) < 30:
        return None
    x, y = _make_stationary(x), _make_stationary(y)
    n = min(len(x), len(y))
    x, y = x[-n:], y[-n:]
    best: dict[str, Any] | None = None
    for lag in range(1, max_lag + 1):
        if n - lag < 3 * lag + 10:
            break
        target = y[lag:]
        own = _lagged(y, lag)
        other = _lagged(x, lag)
        ones = np.ones((len(target), 1))
        restricted = np.hstack([ones, own])
        full = np.hstack([ones, own, other])
        rss_r = float(np.sum((target - restricted @ np.linalg.lstsq(restricted, target, rcond=None)[0]) ** 2))
        rss_f = float(np.sum((target - full @ np.linalg.lstsq(full, target, rcond=None)[0]) ** 2))
        df1, df2 = lag, len(target) - full.shape[1]
        if df2 <= 0 or rss_f <= 0:
            continue
        f = ((rss_r - rss_f) / df1) / (rss_f / df2)
        p = float(stats.f.sf(f, df1, df2))
        if best is None or p < best["p_raw"]:
            best = {"lag": lag, "f": float(f), "p_raw": p, "r2_gain": float((rss_r - rss_f) / rss_r) if rss_r else 0.0,
                    "n": len(target)}
    if best is None:
        return None
    best["p_value"] = min(1.0, best["p_raw"] * max_lag)
    return best


def granger_relationships(series: dict[str, np.ndarray], max_lag: int = 4, alpha: float = 0.01,
                          max_pairs: int = 200) -> list[Relationship]:
    names = list(series)
    rels = []
    for a in names:
        for b in names:
            if a == b or len(rels) >= max_pairs * 4:
                continue
            res = granger_test(series[a], series[b], max_lag)
            if res is None:
                continue
            rels.append(Relationship(a, b, "granger", res["r2_gain"], res["p_value"], n=res["n"],
                                     details={"lag": res["lag"], "f": res["f"]}))
    q = benjamini_hochberg([r.p_value for r in rels])
    for rel, qv in zip(rels, q):
        rel.q_value = qv
    accepted = [r for r in rels if r.q_value <= alpha]
    # keep the stronger direction when both directions pass
    by_pair: dict[frozenset[str], Relationship] = {}
    for r in accepted:
        key = frozenset((r.a, r.b))
        if key not in by_pair or r.p_value < by_pair[key].p_value:
            by_pair[key] = r
    return sorted(by_pair.values(), key=lambda r: r.p_value)[:max_pairs]


def compare_shared_attributes(values: dict[str, dict[str, list[tuple[str, float]]]],
                              tolerance: float = 0.02) -> list[dict[str, Any]]:
    """values[attribute][dataset_id] = [(entity_key, canonical value)]. For entities present in two datasets,
    how often do the datasets agree, and by how much do they differ?"""
    out = []
    for attribute, per_dataset in values.items():
        datasets = list(per_dataset)
        for i in range(len(datasets)):
            for j in range(i + 1, len(datasets)):
                a = dict(per_dataset[datasets[i]])
                b = dict(per_dataset[datasets[j]])
                shared = sorted(a.keys() & b.keys())
                if not shared:
                    continue
                rel = [abs(a[k] - b[k]) / max(abs(a[k]), abs(b[k]), 1e-12) for k in shared]
                disagreements = [k for k, r in zip(shared, rel) if r > tolerance]
                out.append({"attribute": attribute, "datasets": [datasets[i], datasets[j]], "shared_entities": len(shared),
                            "agreement_rate": 1 - len(disagreements) / len(shared),
                            "median_relative_difference": float(np.median(rel)),
                            "disagreements": disagreements[:20]})
    return out
