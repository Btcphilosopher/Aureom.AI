"""The demonstration: a synthetic system of British character, built and studied in fourteen steps.

Each step is one or more ordinary studies on an ordinary stored model. Nothing here has its own numbers.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from genii_energy.studies.core import StudyResult

TEMPLATE = "british_region"
Runs = list[tuple[str, dict[str, Any]]]
DAY = "2030-01-14"


@dataclass(frozen=True)
class Step:
    title: str
    purpose: str
    runs: Runs | Callable[[dict[int, list[StudyResult]]], Runs] = ()  # type: ignore[assignment]
    reads: int | None = None
    """Shows the runs of an earlier step from another side instead of calculating again."""
    show: tuple[str, ...] = ()
    """Charts and tables that matter for this step."""

    def studies(self, done: dict[int, list[StudyResult]]) -> Runs:
        return self.runs(done) if callable(self.runs) else list(self.runs)


def _battery(done: dict[int, list[StudyResult]]) -> Runs:
    """Both batteries of the region as one fleet, against the prices the dispatch found."""
    prices = [round(x, 4) for x in done[7][0].data["price"]]
    return [("storage.battery_dispatch", {"p_mw": 100, "e_mwh": 400, "prices": prices, "start": DAY})]


STEPS: tuple[Step, ...] = (
    Step("Construct the network", "Five substations, ten 275 and 132 kV line segments, three offshore and three onshore wind farms, three solar farms, two gas plants, a nuclear station, two batteries, pumped storage, hydrogen production and storage, three industrial centres and a distribution network."),
    Step("Load demand and renewable profiles", "One winter week of hourly demand, wind and sunshine from a seeded synthetic weather year.", [("renewables.profiles", {"start": DAY, "days": 7})]),
    Step("Run the AC power flow", "Newton-Raphson at the winter peak, with tap changers and reactive limits, checked by a second solver.", [("grid.power_flow", {})]),
    Step("Voltages and line loading", "The same network at the other extreme: little demand and full wind, when voltages are highest and power flows outwards.", [("grid.power_flow", {"load_percent": 40, "wind_percent": 100})], show=("voltage_profile", "loading")),
    Step("Transmission losses", "Where the losses of the winter peak arise.", reads=3, show=("losses", "loss")),
    Step("Renewable variability", "Four days, two of them calm, against the same days with normal wind.", [("balance.scenario", {"scenario": "low_wind", "days": 4, "calm_days": 2, "start": DAY})], show=("renewables",)),
    Step("Generation dispatch", "Unit commitment and dispatch for 48 hours within the network's limits.", [("generation.dispatch", {"hours": 48, "start": DAY})]),
    Step("Battery optimisation", "The 100 MW, 400 MWh of batteries against the prices the dispatch found in step 7.", _battery),
    Step("Demand forecast", "Demand of the region for the next 48 hours with an uncertainty band, by the method that did best on held-back weeks.", [("demand.forecast", {"scope": "model", "horizon_hours": 48, "start": DAY})]),
    Step("A rise in demand", "Demand 15 % higher in every hour for three days.", [("balance.scenario", {"scenario": "high_demand", "days": 3, "demand_increase_percent": 15, "start": DAY})]),
    Step("Loss of the nuclear station", "Three days without it, and the frequency in the first seconds after it trips.", [("balance.scenario", {"scenario": "generation_outage", "unit": "nuclear", "days": 3, "start": DAY}), ("balance.frequency_response", {"unit": "nuclear"})]),
    Step("Network constraints", "Every line, transformer and unit taken out in turn, and how much more each busbar could connect.", [("grid.contingency", {}), ("planning.hosting_capacity", {})]),
    Step("Engineering report", "All runs of this demonstration in one document, with checks, assumptions and provenance."),
    Step("Map and single-line diagram", "Both draw the stored model and colour it with the results of step 3.", reads=3),
)  # fmt: skip


def independent() -> list[tuple[int, int, str, dict[str, Any]]]:
    """Runs that need nothing but the model, as (step, position, study, inputs). Those another step waits for come first."""
    first = {7}
    return [(n, i, study, inputs) for n in sorted(range(1, len(STEPS) + 1), key=lambda n: (n not in first, n)) if not callable(STEPS[n - 1].runs) for i, (study, inputs) in enumerate(STEPS[n - 1].studies({}))]


def blank() -> list[dict[str, Any]]:
    return [{"number": n, "title": s.title, "purpose": s.purpose, "state": "queued", "run_ids": [], "summary": "", "show": list(s.show), "seconds": None} for n, s in enumerate(STEPS, 1)]
