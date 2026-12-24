"""Statistical compression: redundant variables, repeated distributions, principal components, sparse coding,
intrinsic dimension and temporal regularities of the numeric part of a dataset.

Each finding is also a compact model of the data (a column that is a linear function of another; a series that is
trend plus season plus small residuals), and each is reported with the error it would introduce if used lossily.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
from scipy import stats

from ..common import units
from ..ingestion.schema_detector import UNIT_VALUE_RE, DatasetSchema


def _xp(backend: str):
    if backend == "jax":
        try:
            import jax.numpy as jnp

            return jnp
        except ImportError:
            pass
    return np


def numeric_matrix(table: pa.Table, schema: DatasetSchema, max_rows: int = 50_000) -> tuple[np.ndarray, list[str], dict[str, str]]:
    """Numeric columns as a float matrix. Quantity strings ("12 kg") are converted to canonical units."""
    columns: list[np.ndarray] = []
    names: list[str] = []
    canonical_units: dict[str, str] = {}
    for f in schema.fields:
        if f.name.startswith("_") or f.name not in table.column_names or f.role in {"identifier"}:
            continue
        col = table.column(f.name)
        if f.semantic_type in {"integer", "float"}:
            values = np.asarray(pc.cast(col, pa.float64()).to_numpy(zero_copy_only=False), dtype=float)
            if f.unit and units.lookup(f.unit):
                converted = units.to_canonical(1.0, f.unit)
                unit = units.lookup(f.unit)
                values = values * unit.scale + unit.offset
                canonical_units[f.name] = converted[1]
        elif f.semantic_type == "quantity":
            parsed = []
            for v in col.to_pylist():
                m = UNIT_VALUE_RE.match(v) if isinstance(v, str) else None
                if not m:
                    parsed.append(np.nan)
                    continue
                number = float(m.group(1).replace(",", "."))
                conv = units.to_canonical(number, m.group(2))
                parsed.append(conv[0] if conv else number)
                if conv:
                    canonical_units[f.name] = conv[1]
            values = np.asarray(parsed, dtype=float)
        else:
            continue
        columns.append(values)
        names.append(f.name)
    if not columns:
        return np.zeros((table.num_rows, 0)), [], {}
    matrix = np.column_stack(columns)
    if len(matrix) > max_rows:
        matrix = matrix[np.linspace(0, len(matrix) - 1, max_rows).astype(int)]
    return matrix, names, canonical_units


@dataclass
class StatisticalCompressionResult:
    columns: list[str]
    n_rows: int
    constant_columns: dict[str, float] = field(default_factory=dict)
    redundant: list[dict[str, Any]] = field(default_factory=list)
    distribution_groups: list[list[str]] = field(default_factory=list)
    correlations: list[dict[str, Any]] = field(default_factory=list)
    pca: dict[str, Any] = field(default_factory=dict)
    sparse_coding: dict[str, Any] = field(default_factory=dict)
    intrinsic_dimension: float | None = None
    temporal: dict[str, Any] = field(default_factory=dict)
    original_bytes: int = 0
    compressed_bytes: int = 0
    reconstruction_error: float | None = None
    canonical_units: dict[str, str] = field(default_factory=dict)

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.compressed_bytes)

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


def _impute(matrix: np.ndarray) -> np.ndarray:
    filled = matrix.copy()
    for j in range(filled.shape[1]):
        col = filled[:, j]
        mask = ~np.isfinite(col)
        if mask.any():
            col[mask] = np.nanmedian(col) if (~mask).any() else 0.0
    return filled


def two_nn_dimension(x: np.ndarray, max_points: int = 3000, seed: int = 0) -> float | None:
    """TwoNN intrinsic-dimension estimate (Facco et al., 2017): d = N / sum(log(r2 / r1))."""
    if len(x) < 10:
        return None
    rng = np.random.default_rng(seed)
    pts = x[rng.choice(len(x), min(len(x), max_points), replace=False)]
    sq = np.sum(pts ** 2, axis=1)
    d2 = np.maximum(sq[:, None] + sq[None, :] - 2 * pts @ pts.T, 0.0)
    np.fill_diagonal(d2, np.inf)
    nearest = np.sort(d2, axis=1)[:, :2]
    r1, r2 = np.sqrt(nearest[:, 0]), np.sqrt(nearest[:, 1])
    ok = (r1 > 0) & np.isfinite(r2)
    mu = r2[ok] / r1[ok]
    mu = mu[mu > 1.0]
    if mu.size < 5:
        return None
    return float(mu.size / np.sum(np.log(mu)))


def temporal_regularities(series: np.ndarray, name: str, max_lag: int = 48) -> dict[str, Any]:
    """Trend, dominant period (periodogram), autocorrelation and a trend + seasonal model of one series."""
    y = series[np.isfinite(series)]
    n = len(y)
    if n < 16 or np.std(y) == 0:
        return {}
    t = np.arange(n, dtype=float)
    slope, intercept, r_trend, p_trend, _ = stats.linregress(t, y)
    detrended = y - (intercept + slope * t)
    if np.std(detrended) <= 1e-12 * (np.abs(y).max() + 1.0):
        # an exact linear trend (a counter, a timestamp): two parameters describe it completely
        return {"column": name, "trend_slope": float(slope), "trend_r2": 1.0, "trend_p": float(p_trend),
                "lag1_autocorrelation": None, "exact_linear": True, "model_parameters": 2}
    acf = []
    for k in range(1, min(max_lag, n // 3) + 1):
        a, b = detrended[:-k], detrended[k:]
        acf.append(float(np.corrcoef(a, b)[0, 1]) if np.std(a) > 0 and np.std(b) > 0 else 0.0)
    power = np.abs(np.fft.rfft(detrended - detrended.mean())) ** 2
    freqs = np.fft.rfftfreq(n)
    out: dict[str, Any] = {"column": name, "trend_slope": float(slope), "trend_r2": float(r_trend ** 2),
                           "trend_p": float(p_trend), "lag1_autocorrelation": acf[0] if acf else None}
    if len(power) > 2:
        k = int(np.argmax(power[1:]) + 1)
        period = 1.0 / freqs[k] if freqs[k] > 0 else None
        out["dominant_period"] = float(period) if period else None
        total = power[1:].sum()
        out["period_power_share"] = float(power[k] / total) if total > 0 else 0.0
        if period and 2 <= period <= n / 2:
            p = int(round(period))
            phase = np.arange(n) % p
            profile = np.array([detrended[phase == i].mean() for i in range(p)])
            residual = detrended - profile[phase]
            explained = 1 - residual.var() / detrended.var() if detrended.var() > 0 else 0.0
            out["seasonal_period"] = p
            out["seasonal_variance_explained"] = float(explained)
            out["residual_std"] = float(residual.std())
            out["model_parameters"] = 2 + p
    return out


def statistical_compress(table: pa.Table, schema: DatasetSchema, pca_variance: float = 0.95,
                         redundancy_correlation: float = 0.98, sparse_atoms: int = 16, max_rows: int = 50_000,
                         backend: str = "numpy", seed: int = 0) -> StatisticalCompressionResult | None:
    matrix, names, canonical_units = numeric_matrix(table, schema, max_rows)
    if matrix.shape[1] == 0 or matrix.shape[0] < 4:
        return None
    x = _impute(matrix)
    n, d = x.shape
    result = StatisticalCompressionResult(columns=names, n_rows=n, original_bytes=n * d * 8)
    stds = x.std(axis=0)
    keep: list[int] = []
    for j in range(d):
        if stds[j] < 1e-12:
            result.constant_columns[names[j]] = float(x[0, j])
        else:
            keep.append(j)

    # Correlations and redundant (linearly determined) variables
    if len(keep) >= 2:
        sub = x[:, keep]
        corr = np.corrcoef(sub, rowvar=False)
        spearman = stats.spearmanr(sub).statistic if len(keep) > 2 else np.array(
            [[1, stats.spearmanr(sub[:, 0], sub[:, 1]).statistic], [0, 1]])
        spearman = np.atleast_2d(spearman)
        removed: set[int] = set()
        for a in range(len(keep)):
            for b in range(a + 1, len(keep)):
                r = float(corr[a, b])
                if not np.isfinite(r):
                    continue
                t_stat = r * np.sqrt(max(n - 2, 1) / max(1e-12, 1 - r * r))
                p = float(2 * stats.t.sf(abs(t_stat), max(n - 2, 1)))
                if abs(r) >= 0.3:
                    result.correlations.append({"a": names[keep[a]], "b": names[keep[b]], "pearson": r,
                                                "spearman": float(spearman[a, b]) if spearman.shape[0] > b else None,
                                                "p_value": p, "n": n})
                if abs(r) >= redundancy_correlation and keep[b] not in removed:
                    coef = np.polyfit(sub[:, a], sub[:, b], 1)
                    residual = sub[:, b] - np.polyval(coef, sub[:, a])
                    result.redundant.append({"column": names[keep[b]], "from": names[keep[a]], "slope": float(coef[0]),
                                             "intercept": float(coef[1]), "residual_std": float(residual.std()),
                                             "relative_error": float(residual.std() / stds[keep[b]])})
                    removed.add(keep[b])
        keep = [j for j in keep if j not in removed]

    # Repeated distributions: columns whose standardised shapes are indistinguishable (two-sample KS)
    if len(keep) >= 2:
        z = (x[:, keep] - x[:, keep].mean(axis=0)) / x[:, keep].std(axis=0)
        groups: list[list[int]] = []
        for a in range(len(keep)):
            for g in groups:
                if stats.ks_2samp(z[:, g[0]], z[:, a], method="asymp").pvalue > 0.05:
                    g.append(a)
                    break
            else:
                groups.append([a])
        result.distribution_groups = [[names[keep[i]] for i in g] for g in groups if len(g) > 1]

    # PCA on the remaining standardised columns
    stored = len(result.constant_columns) * 8 + len(result.redundant) * 16
    recon = np.zeros_like(x)
    for name, value in result.constant_columns.items():
        recon[:, names.index(name)] = value
    if keep:
        xp = _xp(backend)
        sub = x[:, keep]
        mean, scale = sub.mean(axis=0), sub.std(axis=0)
        zs = (sub - mean) / scale
        u, s, vt = (np.asarray(m) for m in xp.linalg.svd(xp.asarray(zs), full_matrices=False))
        explained = (s ** 2) / max(1e-12, (s ** 2).sum())
        k = int(np.searchsorted(np.cumsum(explained), pca_variance) + 1)
        k = min(k, len(keep))
        scores = u[:, :k] * s[:k]
        approx = (scores @ vt[:k]) * scale + mean
        for idx, j in enumerate(keep):
            recon[:, j] = approx[:, idx]
        stored += scores.size * 4 + vt[:k].size * 4 + len(keep) * 16
        result.pca = {"columns": [names[j] for j in keep], "components": k, "explained_variance": explained[:k].tolist(),
                      "cumulative": float(np.cumsum(explained)[k - 1]),
                      "loadings": {names[keep[i]]: vt[:k, i].round(4).tolist() for i in range(len(keep))}}
        # Sparse coding with a learned dictionary (only worth it with several columns)
        if len(keep) >= 4 and n >= 50:
            from sklearn.decomposition import MiniBatchDictionaryLearning

            atoms = min(sparse_atoms, max(2, len(keep) * 2))
            nonzero = max(1, min(3, len(keep) // 2))
            learner = MiniBatchDictionaryLearning(n_components=atoms, transform_algorithm="omp",
                                                  transform_n_nonzero_coefs=nonzero, random_state=seed,
                                                  batch_size=min(256, n), max_iter=20)
            codes = learner.fit(zs).transform(zs)
            sparse_recon = codes @ learner.components_
            err = float(np.sqrt(np.mean((sparse_recon - zs) ** 2)))
            result.sparse_coding = {"atoms": atoms, "nonzero_per_row": nonzero, "relative_rmse": err,
                                    "bytes": int(n * nonzero * 5 + learner.components_.size * 4)}
        result.intrinsic_dimension = two_nn_dimension(zs, seed=seed)
    for item in result.redundant:
        src = names.index(item["from"])
        recon[:, names.index(item["column"])] = item["slope"] * recon[:, src] + item["intercept"]
    result.compressed_bytes = max(1, stored)
    rel = np.sqrt(np.mean(((recon - x) / np.where(stds > 0, stds, 1.0)) ** 2))
    result.reconstruction_error = float(rel)

    # Temporal regularities along the row order (sorted by the timestamp column when there is one)
    order = np.arange(len(x))
    if schema.timestamp_column and schema.timestamp_column in table.column_names and len(x) == table.num_rows:
        try:
            ts = table.column(schema.timestamp_column)
            ts_values = np.asarray(pc.cast(ts, pa.int64()).to_numpy(zero_copy_only=False)) if not pa.types.is_string(
                ts.type) else np.asarray(pc.cast(pc.strptime(ts, "%Y-%m-%dT%H:%M:%S", "s", error_is_null=True),
                                                 pa.int64()).to_numpy(zero_copy_only=False))
            order = np.argsort(ts_values, kind="stable")
        except (pa.ArrowInvalid, pa.ArrowNotImplementedError, TypeError, ValueError):
            pass
    if schema.timestamp_column or n >= 48:
        findings = [temporal_regularities(x[order, j], names[j]) for j in range(d) if stds[j] > 0]
        result.temporal = {"series": [f for f in findings if f], "ordered_by": schema.timestamp_column or "row"}
    result.canonical_units = canonical_units
    return result
