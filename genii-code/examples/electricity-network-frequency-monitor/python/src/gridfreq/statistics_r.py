"""Bridge to the R package in `r/`: readings go out as raw doubles, results come back as JSON."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from gridfreq.series import FrequencySeries
from gridfreq.settings import Thresholds


class RUnavailable(RuntimeError):
    """R or its package cannot be used here."""


def script() -> Path:
    explicit = os.environ.get("GRIDFREQ_R")
    roots = [Path(explicit)] if explicit else [p / "r" for p in Path(__file__).resolve().parents]
    found = next((r / "analyse.R" for r in roots if (r / "analyse.R").exists()), None)
    if found is None:
        raise RUnavailable("The R package was not found. Set GRIDFREQ_R to the directory that contains analyse.R.")
    return found


def available() -> bool:
    return shutil.which("Rscript") is not None


def run(series: FrequencySeries, thresholds: Thresholds | None = None, *, timeout: float = 120) -> dict:
    limits = thresholds or Thresholds()
    if not available():
        raise RUnavailable("Rscript is not installed, so the statistical analysis cannot run.")
    with tempfile.TemporaryDirectory(prefix="gridfreq-r-") as directory:
        values, request, response = (Path(directory) / n for n in ("values.bin", "request.json", "response.json"))
        values.write_bytes(series.values.astype("<f8").tobytes())
        request.write_text(json.dumps({"values_file": str(values), "count": len(series), "rate": series.rate, "nominal": limits.nominal,
                                       "operational": limits.operational, "statutory": limits.statutory}))  # fmt: skip
        result = subprocess.run(["Rscript", "--vanilla", str(script()), str(request), str(response)], capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0 or not response.exists():
            message = result.stderr.strip()
            if "no package called" in message:
                raise RUnavailable(message)
            raise ValueError(f"The R analysis failed: {message}")
        return json.loads(response.read_text())
