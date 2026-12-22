"""Where time goes: slow steps, waiting between steps, repeated steps, and steps whose result nobody uses."""

from __future__ import annotations

from collections import Counter, defaultdict
from statistics import median
from typing import Any

from ..workflows.definition import WorkflowDefinition, references
from .observer import Trace


def _quantile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(int(q * len(ordered)), len(ordered) - 1)]


def activity_times(traces: list[Trace]) -> list[dict[str, Any]]:
    """Every activity with how long it takes and its share of the whole."""
    seconds: dict[str, list[float]] = defaultdict(list)
    apps: dict[str, str] = {}
    for t in traces:
        for e in t.events:
            seconds[e.activity].append(e.seconds)
            apps.setdefault(e.activity, e.application)
    total = sum(sum(v) for v in seconds.values()) or 1.0
    out = [
        {"activity": k, "application": apps[k], "times": len(v), "median_seconds": round(median(v), 2), "p90_seconds": round(_quantile(v, 0.9), 2), "share": round(sum(v) / total, 3)}
        for k, v in seconds.items()
    ]  # fmt: skip
    return sorted(out, key=lambda x: -x["share"])  # type: ignore[arg-type, operator]


def waiting(traces: list[Trace], *, least: float = 60.0) -> list[dict[str, Any]]:
    """Idle time between one step and the next."""
    gaps: dict[tuple[str, str], list[float]] = defaultdict(list)
    for t in traces:
        for a, b in zip(t.events, t.events[1:], strict=False):
            gaps[(a.activity, b.activity)].append(max((b.start - a.end).total_seconds(), 0.0))
    out = [
        {"after": a, "before": b, "times": len(v), "median_seconds": round(median(v), 1)}
        for (a, b), v in gaps.items()
        if len(v) >= 3 and median(v) >= least
    ]
    return sorted(out, key=lambda x: -x["median_seconds"] * x["times"])  # type: ignore[operator]


def rework(traces: list[Trace]) -> list[dict[str, Any]]:
    """Steps done more than once in the same case."""
    again: Counter[str] = Counter()
    extra: dict[str, float] = defaultdict(float)
    for t in traces:
        seen: set[str] = set()
        repeated = set()
        for e in t.events:
            if e.activity in seen:
                repeated.add(e.activity)
                extra[e.activity] += e.seconds
            seen.add(e.activity)
        again.update(repeated)
    return [
        {"activity": a, "cases": n, "share": round(n / len(traces), 3), "extra_seconds": round(extra[a], 1)}
        for a, n in again.most_common()
        if n >= 2 and n / len(traces) >= 0.1
    ]


def bottlenecks(traces: list[Trace]) -> list[dict[str, Any]]:
    """Plain statements about the few things that hold a process up most, with the figures behind them."""
    if len(traces) < 3:
        return []
    found: list[dict[str, Any]] = []
    whole = sum((t.events[-1].end - t.events[0].start).total_seconds() for t in traces if t.events) or 1.0
    for x in activity_times(traces)[:3]:
        if x["share"] >= 0.3 and x["median_seconds"] >= 5:
            found.append({"kind": "slow_step", "where": x["activity"], "share": x["share"], "seconds": x["median_seconds"],
                          "text": f"'{x['activity']}' takes {_time(x['median_seconds'])} in a typical case, {x['share']:.0%} of all working time."})  # fmt: skip
    for w in waiting(traces)[:3]:
        share = w["median_seconds"] * w["times"] / whole
        if share >= 0.15:
            found.append({"kind": "waiting", "where": w["after"], "share": round(min(share, 1.0), 3), "seconds": w["median_seconds"],
                          "text": f"Cases wait {_time(w['median_seconds'])} between '{w['after']}' and '{w['before']}'."})  # fmt: skip
    for r in rework(traces)[:3]:
        found.append({"kind": "rework", "where": r["activity"], "share": r["share"], "seconds": r["extra_seconds"],
                      "text": f"'{r['activity']}' is done again in {r['cases']} of {len(traces)} cases."})  # fmt: skip
    return found


def _time(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} seconds"
    if seconds < 5400:
        return f"{seconds / 60:.0f} minutes"
    if seconds < 36 * 3600:
        return f"{seconds / 3600:.1f} hours"
    return f"{seconds / 86400:.1f} days"


def unused_steps(d: WorkflowDefinition) -> list[str]:
    """Reading steps whose result is not used by any step, output or completion check."""
    from ..workflows.nodes import get_node

    quiet = {"trigger", "schedule", "complete", "condition", "verify", "approval", "input", "notify", "loop"}
    used: set[str] = set()
    values: list[Any] = [n.params for n in d.walk()] + [d.outputs, [c.check.model_dump() for c in d.completion]]
    for ref in references(values):
        parts = ref.split(".")
        if parts[0].strip() == "steps" and len(parts) > 1:
            used.add(parts[1].split("[")[0].rstrip("?").strip())
    return [n.id for n in d.walk() if n.id not in used and n.type not in quiet and int(get_node(n.type).level) == 1]
