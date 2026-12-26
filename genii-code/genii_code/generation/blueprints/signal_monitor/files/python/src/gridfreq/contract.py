"""Writes the interface contract shared with the dashboard.

    python -m gridfreq.contract contract

produces the OpenAPI description and one example response per endpoint, computed from fixed synthetic
data. The Kotlin tests parse these files, so a change that would break the dashboard fails its build.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from gridfreq import kernels
from gridfreq.api import create_app
from gridfreq.store import HistoryStore
from gridfreq.synthetic import generate

ENDPOINTS = {
    "status": "/api/v1/status", "series": "/api/v1/series?points=120", "summary": "/api/v1/summary",
    "spectrum": "/api/v1/spectrum", "events": "/api/v1/events",
}  # fmt: skip


def _rounded(value):
    """Nine significant digits: enough for the contract, and equal on every platform."""
    if isinstance(value, float):
        return float(f"{value:.9g}")
    if isinstance(value, list):
        return [_rounded(v) for v in value]
    if isinstance(value, dict):
        return {k: _rounded(v) for k, v in value.items()}
    return value


def build() -> dict[str, object]:
    active = kernels.backend()
    kernels.use("numpy")  # the contract must not depend on whether the native library was built
    try:
        store = HistoryStore()
        store.append(generate(1800, 10.0, seed=7)[0])
        app = create_app(store)
        files: dict[str, object] = {"openapi.json": app.openapi()}
        with TestClient(app) as client:
            for name, url in ENDPOINTS.items():
                response = client.get(url)
                response.raise_for_status()
                files[f"{name}.json"] = _rounded(response.json())
#% if realtime
            readings = [{"time_ns": 1_736_942_400_000_000_000 + i * 100_000_000, "hz": @{nominal} - 0.004 * i} for i in range(80)]
            response = client.post("/api/v1/live/readings", json={"readings": readings})
            response.raise_for_status()
            files["live_update.json"] = _rounded(response.json())
#% endif
        return files
    finally:
        kernels.use(active)


def main() -> None:
    target = Path(sys.argv[1] if len(sys.argv) > 1 else "contract")
    target.mkdir(parents=True, exist_ok=True)
    for name, content in build().items():
        (target / name).write_text(json.dumps(content, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
