"""Reports as Markdown, HTML and JSON."""

from __future__ import annotations

import html
import json
import math

from gridfreq import kernels
from gridfreq.analysis import Analysis
from gridfreq.settings import Thresholds

TITLE = "Network frequency report"
KINDS = {"limit_excursion": "Limit excursion", "rocof": "Rate of change", "oscillation": "Oscillation", "spike": "Spike", "gap": "Gap"}


def to_json(analysis: Analysis) -> str:
    peaks = [{"frequency": p.frequency, "amplitude": p.amplitude, "prominence": p.prominence} for p in analysis.spectrum.peaks]
    events = [{k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in e.as_dict().items()} for e in analysis.events]
    return json.dumps({"summary": analysis.summary, "peaks": peaks, "events": events}, indent=2, allow_nan=False)


def _facts(analysis: Analysis, limits: Thresholds) -> list[tuple[str, str]]:
    s = analysis.summary
    return [
        ("Period", f"{s['start']} to {s['end']}"),
        ("Samples", f"{s['samples']:,} at {s['rate']:g} Hz, {s['missing_percent']:g} % missing"),
        ("Mean", f"{s['mean']:.4f} Hz"),
        ("Standard deviation", f"{s['standard_deviation'] * 1000:.1f} mHz"),
        ("Range", f"{s['minimum']:.3f} to {s['maximum']:.3f} Hz"),
        (f"Outside ±{limits.operational:g} Hz", f"{s['outside_operational_percent']:g} % of the time"),
        (f"Outside ±{limits.statutory:g} Hz", f"{s['outside_statutory_percent']:g} % of the time"),
        ("Computed by", f"{s['backend']} kernel"),
    ]


def _rows(analysis: Analysis) -> list[tuple[str, str, str, str]]:
    return [(e.as_dict()["start"], KINDS.get(e.kind, e.kind), e.severity, e.description) for e in analysis.events]


def to_markdown(analysis: Analysis, thresholds: Thresholds | None = None) -> str:
    limits = thresholds or Thresholds()
    lines = [f"# {TITLE}", "", "| | |", "|---|---|", *(f"| {name} | {value} |" for name, value in _facts(analysis, limits)), "", "## Oscillations", ""]
    if analysis.spectrum.peaks:
        lines += ["| Frequency | Amplitude | Above background |", "|---|---|---|"]
        lines += [f"| {p.frequency:.3f} Hz | {p.amplitude * 1000:.1f} mHz | {p.prominence:.0f}× |" for p in analysis.spectrum.peaks[:10]]
    else:
        lines.append("No oscillation stands out from the background over the whole period.")
    lines += ["", f"## Events ({len(analysis.events)})", ""]
    if analysis.events:
        lines += ["| Start | Event | Severity | Description |", "|---|---|---|---|", *(f"| {' | '.join(row)} |" for row in _rows(analysis))]
    else:
        lines.append("No events.")
    return "\n".join(lines) + "\n"


def _chart(analysis: Analysis, limits: Thresholds, width: int = 960, height: int = 240) -> str:
    low, high, _ = kernels.envelope(analysis.cleaned.despiked.values, 480)
    reach = max(limits.statutory * 1.1, *(abs(v - limits.nominal) for v in (*low, *high) if math.isfinite(v)))

    def y(value: float) -> float:
        return height / 2 - (value - limits.nominal) / reach * height / 2

    bars = "".join(
        f'<rect x="{i * width / 480:.1f}" y="{y(b):.1f}" width="{width / 480:.1f}" height="{max(1.2, y(a) - y(b)):.1f}"/>'
        for i, (a, b) in enumerate(zip(low, high, strict=True)) if math.isfinite(a)
    )  # fmt: skip
    lines = "".join(
        f'<line x1="0" x2="{width}" y1="{y(limits.nominal + d):.1f}" y2="{y(limits.nominal + d):.1f}" class="{c}"/>'
        f'<text x="4" y="{y(limits.nominal + d) - 4:.1f}">{limits.nominal + d:g} Hz</text>'
        for d, c in ((limits.statutory, "hard"), (-limits.statutory, "hard"), (limits.operational, "soft"), (-limits.operational, "soft"))
    )
    return f'<svg viewBox="0 0 {width} {height}" role="img" aria-label="Frequency over the period">{bars}{lines}</svg>'


def to_html(analysis: Analysis, thresholds: Thresholds | None = None) -> str:
    limits = thresholds or Thresholds()
    facts = "".join(f"<tr><th>{html.escape(a)}</th><td>{html.escape(b)}</td></tr>" for a, b in _facts(analysis, limits))
    events = "".join(f'<tr class="{severity}"><td>{start}</td><td>{html.escape(kind)}</td><td>{severity}</td><td>{html.escape(text)}</td></tr>' for start, kind, severity, text in _rows(analysis))
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{TITLE}</title><style>
body {{ font: 15px/1.5 system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #1c2430; }}
table {{ border-collapse: collapse; width: 100%; margin: 1rem 0 2rem; }}
th, td {{ text-align: left; padding: .35rem .6rem; border-bottom: 1px solid #d9dee5; vertical-align: top; }}
svg {{ width: 100%; background: #f6f8fa; }} svg rect {{ fill: #2a6fb0; }} svg text {{ font-size: 11px; fill: #55606e; }}
svg .hard {{ stroke: #b3261e; }} svg .soft {{ stroke: #b3261e; stroke-dasharray: 4 4; opacity: .5; }}
.critical td:nth-child(3) {{ color: #b3261e; font-weight: 600; }} .warning td:nth-child(3) {{ color: #8a5a00; }}
</style></head><body><h1>{TITLE}</h1><table>{facts}</table>{_chart(analysis, limits)}
<h2>Events ({len(analysis.events)})</h2><table><tr><th>Start</th><th>Event</th><th>Severity</th><th>Description</th></tr>{events}</table>
</body></html>
"""
