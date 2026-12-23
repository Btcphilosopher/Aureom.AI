"""Statistical engine: R (``r/genii_stats.R``) when available, SciPy otherwise.

Both engines implement the same five commands with the same input and output shapes, and every result says which
engine produced it (``"engine": "r" | "python"``). ``stats.engine`` in the configuration selects ``auto`` (R if
``Rscript`` and jsonlite are installed), ``r`` (fail if R is missing) or ``python``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from scipy import optimize, stats

from ..common.logging import get_logger

log = get_logger("stats")
R_SCRIPT_CANDIDATES = [
    Path(__file__).resolve().parents[2] / "r" / "genii_stats.R",
    Path(__file__).resolve().parent / "r" / "genii_stats.R",
]


def find_r_script() -> Path | None:
    env = os.environ.get("GENII_CONTINUAL_R_SCRIPT")
    if env and Path(env).exists():
        return Path(env)
    return next((p for p in R_SCRIPT_CANDIDATES if p.exists()), None)


@lru_cache(maxsize=4)
def r_available(rscript: str = "Rscript") -> bool:
    exe = shutil.which(rscript)
    if not exe or not find_r_script():
        return False
    try:
        result = subprocess.run([exe, "-e", "suppressPackageStartupMessages(library(jsonlite)); cat('ok')"],
                                capture_output=True, text=True, timeout=60)
        return result.returncode == 0 and "ok" in result.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, np.ndarray):
        return [_clean(v) for v in value.tolist()]
    if isinstance(value, (np.floating, float)):
        f = float(value)
        return f if np.isfinite(f) else None
    if isinstance(value, np.integer):
        return int(value)
    return value


class StatsEngine:
    COMMANDS = ("distribution_compare", "bayesian_retention", "learning_curve", "benchmark_compare", "data_quality")

    def __init__(self, engine: str = "auto", rscript: str = "Rscript", timeout: float = 300.0) -> None:
        self.rscript = rscript
        self.timeout = timeout
        if engine == "r" and not r_available(rscript):
            raise RuntimeError("stats.engine is 'r' but Rscript with jsonlite (and r/genii_stats.R) was not found")
        self.engine = "r" if engine == "r" or (engine == "auto" and r_available(rscript)) else "python"

    def run(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        if command not in self.COMMANDS:
            raise ValueError(f"unknown statistics command {command}")
        payload = _clean(payload)
        if self.engine == "r":
            try:
                return self._run_r(command, payload)
            except Exception as exc:  # R failed on this input: fall back, and say so in the result
                log.warning("R statistics failed for %s (%s); using SciPy", command, exc)
                result = getattr(self, f"_py_{command}")(payload)
                result["engine"] = "python"
                result["r_error"] = str(exc)[:500]
                return result
        result = getattr(self, f"_py_{command}")(payload)
        result["engine"] = "python"
        return result

    # ------------------------------------------------------------------------------------------- R
    def _run_r(self, command: str, payload: dict[str, Any]) -> dict[str, Any]:
        script = find_r_script()
        with tempfile.TemporaryDirectory(prefix="genii-stats-") as tmp:
            inp, out = Path(tmp) / "in.json", Path(tmp) / "out.json"
            inp.write_text(json.dumps(payload), encoding="utf-8")
            proc = subprocess.run([shutil.which(self.rscript) or self.rscript, str(script), command, str(inp),
                                   str(out)], capture_output=True, text=True, timeout=self.timeout)
            if proc.returncode != 0:
                raise RuntimeError(proc.stderr.strip()[-800:])
            return json.loads(out.read_text(encoding="utf-8"))

    # ------------------------------------------------------------------------------------------- Python
    @staticmethod
    def _num(values: Any) -> np.ndarray:
        arr = np.asarray([v for v in (values or []) if v is not None], dtype=float)
        return arr[np.isfinite(arr)]

    def _py_distribution_compare(self, payload: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, col in payload.get("columns", {}).items():
            if col.get("kind") == "categorical":
                a = [str(v) for v in col.get("a", [])]
                b = [str(v) for v in col.get("b", [])]
                levels = sorted(set(a) | set(b))
                table = np.array([[a.count(level) for level in levels], [b.count(level) for level in levels]], float)
                table = table[:, table.sum(axis=0) > 0]
                if table.shape[1] < 2:
                    out[name] = {"kind": "categorical", "statistic": 0.0, "p_value": 1.0, "df": 0}
                    continue
                chi2, p, dof, _ = stats.chi2_contingency(table, correction=False)
                pa, pb = table[0] / table[0].sum(), table[1] / table[1].sum()
                out[name] = {"kind": "categorical", "statistic": chi2, "p_value": p, "df": dof,
                             "total_variation": 0.5 * float(np.abs(pa - pb).sum())}
            else:
                a, b = self._num(col.get("a")), self._num(col.get("b"))
                if len(a) < 2 or len(b) < 2:
                    out[name] = {"kind": "numeric", "ks_statistic": None, "p_value": None, "wasserstein": None}
                    continue
                ks = stats.ks_2samp(a, b, method="asymp")
                w = stats.wasserstein_distance(a, b)
                scale = float(np.std(a, ddof=1)) or 1.0
                out[name] = {"kind": "numeric", "ks_statistic": ks.statistic, "p_value": ks.pvalue, "wasserstein": w,
                             "wasserstein_scaled": w / scale, "mean_a": a.mean(), "mean_b": b.mean(),
                             "sd_a": np.std(a, ddof=1), "sd_b": np.std(b, ddof=1)}
        return _clean({"columns": out})

    def _py_bayesian_retention(self, payload: dict[str, Any]) -> dict[str, Any]:
        rng = np.random.default_rng(payload.get("seed", 7))
        a0, b0 = payload.get("prior_a", 1.0), payload.get("prior_b", 1.0)
        draws = int(payload.get("draws", 20000))
        tolerance = payload.get("tolerance", 0.03)
        tasks: dict[str, Any] = {}
        for name, t in payload.get("tasks", {}).items():
            a, b = a0 + t["successes"], b0 + t["trials"] - t["successes"]
            res: dict[str, Any] = {"posterior_mean": a / (a + b), "lower": stats.beta.ppf(0.025, a, b),
                                   "upper": stats.beta.ppf(0.975, a, b), "successes": t["successes"],
                                   "trials": t["trials"]}
            if t.get("previous_successes") is not None:
                ap = a0 + t["previous_successes"]
                bp = b0 + t["previous_trials"] - t["previous_successes"]
                new, old = rng.beta(a, b, draws), rng.beta(ap, bp, draws)
                res["p_improved"] = float(np.mean(new > old))
                res["expected_change"] = float(np.mean(new - old))
                res["p_degraded_beyond"] = float(np.mean(old - new > tolerance))
            tasks[name] = res
        return _clean({"tasks": tasks})

    def _py_learning_curve(self, payload: dict[str, Any]) -> dict[str, Any]:
        x, y = self._num(payload.get("x")), self._num(payload.get("y"))
        n = len(x)
        fits: dict[str, Any] = {}
        if n < 4:
            return {"fits": fits, "best": None, "n": n}

        def aic(rss: float, k: int) -> float:
            return n * np.log(max(rss, 1e-12) / n) + 2 * k

        models = {
            "power": (lambda x_, a, b, c: a - b * np.power(x_, -c), [y.max(), y.max() - y.min() + 1e-3, 0.5],
                      ([-np.inf, -np.inf, 1e-4], [np.inf, np.inf, 5.0])),
            "exponential": (lambda x_, a, b, c: a - b * np.exp(-c * x_), [y.max(), y.max() - y.min() + 1e-3, 0.3],
                            ([-np.inf, -np.inf, 1e-5], [np.inf, np.inf, 10.0])),
        }
        for name, (fn, p0, bounds) in models.items():
            try:
                params, _ = optimize.curve_fit(fn, x, y, p0=p0, bounds=bounds, maxfev=20000)
                rss = float(np.sum((y - fn(x, *params)) ** 2))
                fits[name] = {"a": params[0], "b": params[1], "c": params[2], "rss": rss, "aic": aic(rss, 3),
                              "asymptote": params[0]}
            except (RuntimeError, ValueError):
                continue
        best = min(fits, key=lambda k: fits[k]["aic"]) if fits else None
        return _clean({"fits": fits, "best": best, "n": n})

    def _py_benchmark_compare(self, payload: dict[str, Any]) -> dict[str, Any]:
        rng = np.random.default_rng(payload.get("seed", 7))
        a, b = self._num(payload.get("a")), self._num(payload.get("b"))
        n = min(len(a), len(b))
        a, b = a[:n], b[:n]
        d = b - a
        res: dict[str, Any] = {"n": n, "mean_difference": float(d.mean()) if n else None}
        if n >= 2 and np.any(d != 0):
            res["wilcoxon_p"] = stats.wilcoxon(b, a, method="approx", correction=True).pvalue
            if np.std(d, ddof=1) > 0:
                t = stats.ttest_rel(b, a)
                res["t_statistic"], res["t_p"] = t.statistic, t.pvalue
            boots = rng.choice(d, size=(int(payload.get("bootstrap", 4000)), n), replace=True).mean(axis=1)
            res["ci_lower"], res["ci_upper"] = np.quantile(boots, 0.025), np.quantile(boots, 0.975)
        else:
            res["wilcoxon_p"] = 1.0
        return _clean(res)

    def _py_data_quality(self, payload: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for name, raw in payload.get("columns", {}).items():
            total = len(raw)
            values = []
            for v in raw:
                try:
                    f = float(v)
                except (TypeError, ValueError):
                    continue
                if np.isfinite(f):
                    values.append(f)
            x = np.asarray(values, dtype=float)
            res: dict[str, Any] = {"n": total, "missing_fraction": (total - len(x)) / total if total else 0.0}
            if len(x) >= 3:
                q1, q3 = np.quantile(x, [0.25, 0.75])
                iqr = q3 - q1
                res["outlier_fraction"] = float(np.mean((x < q1 - 1.5 * iqr) | (x > q3 + 1.5 * iqr)))
                m, s = x.mean(), x.std(ddof=1)
                if s > 0:
                    res["skewness"] = float(np.mean(((x - m) / s) ** 3))
                    res["excess_kurtosis"] = float(np.mean(((x - m) / s) ** 4) - 3)
                if len(x) >= 8 and len(np.unique(x)) > 2:
                    sample = x if len(x) <= 5000 else x[np.linspace(0, len(x) - 1, 5000).astype(int)]
                    res["shapiro_p"] = stats.shapiro(sample).pvalue
            out[name] = res
        return _clean({"columns": out})


def make_stats_engine(settings) -> StatsEngine:  # noqa: ANN001
    return StatsEngine(settings.stats.engine, settings.stats.rscript)
