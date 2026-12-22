"""Finds work that repeats: the same steps in the same order, the same kinds of document, the same copying."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any

from .observer import Trace


@dataclass
class Pattern:
    steps: tuple[str, ...]
    applications: tuple[str, ...]
    cases: int
    share: float
    median_seconds: float
    per_month: float
    document_types: list[str]


def sequences(traces: list[Trace], *, min_cases: int = 3, min_share: float = 0.2, longest: int = 12) -> list[Pattern]:
    """Runs of consecutive steps that many cases share. A sequence contained in a longer one is reported only
    if it also occurs clearly more often than the longer one."""
    where: dict[tuple[str, ...], dict[int, tuple[int, int]]] = defaultdict(dict)
    for t, trace in enumerate(traces):
        acts = trace.activities
        for size in range(2, min(longest, len(acts)) + 1):
            for i in range(len(acts) - size + 1):
                where[acts[i : i + size]].setdefault(t, (i, i + size))
    needed = max(min_cases, min_share * len(traces))
    frequent = {k: v for k, v in where.items() if len(v) >= needed}
    kept: list[tuple[str, ...]] = []
    for steps in sorted(frequent, key=lambda k: (-len(k), -len(frequent[k]))):
        inside = [k for k in kept if _contains(k, steps)]
        if not inside or len(frequent[steps]) >= 1.5 * max(len(frequent[k]) for k in inside):
            kept.append(steps)
    span = _months(traces)
    out = []
    for steps in kept:
        found = [traces[t].events[a:b] for t, (a, b) in frequent[steps].items()]
        kinds = Counter(
            str(e.attributes["document_type"]) for f in found for e in f if e.attributes.get("document_type")
        )
        out.append(Pattern(
            steps=steps, applications=tuple(e.application for e in found[0]), cases=len(found), share=round(len(found) / len(traces), 3),
            median_seconds=round(median((f[-1].end - f[0].start).total_seconds() for f in found), 1), per_month=round(len(found) / span, 1),
            document_types=[k for k, _ in kinds.most_common(3)],
        ))  # fmt: skip
    return sorted(out, key=lambda p: -p.median_seconds * p.per_month)


def _contains(long: tuple[str, ...], short: tuple[str, ...]) -> bool:
    return any(long[i : i + len(short)] == short for i in range(len(long) - len(short) + 1))


def _months(traces: list[Trace]) -> float:
    starts = [t.events[0].start for t in traces if t.events]
    days = (max(starts) - min(starts)).days if starts else 0
    return max(days / 30.4, 0.25)  # less than a week of data must not be blown up into a busy month


def document_types(traces: list[Trace]) -> list[dict[str, Any]]:
    seen: dict[str, set[str]] = defaultdict(set)
    for t in traces:
        for e in t.events:
            if kind := e.attributes.get("document_type"):
                seen[str(kind)].add(t.case)
    span = _months(traces)
    return sorted(
        ({"type": k, "cases": len(v), "per_month": round(len(v) / span, 1)} for k, v in seen.items() if len(v) >= 3),
        key=lambda x: -x["cases"],
    )  # type: ignore[arg-type, return-value]


def data_entry(traces: list[Trace]) -> list[dict[str, Any]]:
    """Going back and forth between two applications within a case usually means retyping."""
    switches: Counter[tuple[str, str]] = Counter()
    cases: dict[tuple[str, str], set[str]] = defaultdict(set)
    for t in traces:
        apps = [e.application for e in t.events if e.application]
        for a, b, c in zip(apps, apps[1:], apps[2:], strict=False):
            if a == c != b:
                pair = (min(a, b), max(a, b))
                switches[pair] += 1
                cases[pair].add(t.case)
    return [
        {"between": list(p), "times": n, "cases": len(cases[p])}
        for p, n in switches.most_common()
        if len(cases[p]) >= 3
    ]


def rhythm(starts: list[datetime]) -> str | None:
    """A cron expression when manual runs follow a weekly or monthly rhythm."""
    if len(starts) < 4:
        return None
    hour = round(median(s.hour + s.minute / 60 for s in starts)) % 24
    weeks = {s.isocalendar()[:2] for s in starts}
    day, n = Counter(s.isoweekday() % 7 for s in starts).most_common(1)[0]
    if n / len(starts) >= 0.8 and len(weeks) >= 0.8 * len(starts):
        return f"0 {hour} * * {day}"
    months = {(s.year, s.month) for s in starts}
    first = median(s.day for s in starts)
    if len(months) == len(starts) and all(abs(s.day - first) <= 2 for s in starts):
        return f"0 {hour} {min(int(first), 28)} * *"
    return None
