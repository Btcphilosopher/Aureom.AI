"""Turns the rows of a benchmark into figures: what each system achieved, what it cost, and what each cycle added."""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from collections.abc import Callable, Sequence
from pathlib import Path
from statistics import mean
from typing import Any

from pydantic import BaseModel

from ..core.cognitive_state import Verdict
from .benchmarks import LETTERS, SYSTEMS, Change, Row, read_rows
from .calibration import brier_score, expected_calibration_error


class SystemResult(BaseModel):
    """One system over all problems."""

    system: str
    problems: int
    right: int
    accuracy: float
    accuracy_low: float
    accuracy_high: float
    # Against the single pass on the same problems: wrong answers put right, and right answers lost.
    repaired: int
    lost: int
    # The share of the single pass's errors that are gone. Negative when there are more errors than before.
    error_reduction: float | None
    p_value: float | None
    # The share of problems with a readable answer.
    completeness: float
    # Accepted by the verifier, and how many of those were right.
    accepted: int | None
    accepted_right: int | None
    brier: float | None
    calibration_error: float | None
    mean_confidence: float | None
    tokens: float
    completion_tokens: float
    model_calls: float
    tool_runs: float
    tokens_per_right: float | None
    seen_accuracy: float | None
    held_out_accuracy: float | None


class CycleResult(BaseModel):
    """The effect of allowing one more cycle, over all problems of a system."""

    system: str
    cycle: int
    # How many problems actually used this cycle. The others keep the answer they had.
    active: int
    accuracy: float
    gain: float
    repaired: int
    broken: int
    tokens: float
    extra_tokens: float


def bootstrap(values: Sequence[float], rounds: int = 4000, seed: int = 0) -> tuple[float, float]:
    """A 95% interval of the mean, by drawing problems with replacement."""
    if not values:
        return 0.0, 0.0
    generator = random.Random(seed)
    means = sorted(mean(generator.choices(values, k=len(values))) for _ in range(rounds))
    return means[int(0.025 * rounds)], means[int(0.975 * rounds) - 1]


def sign_test(repaired: int, lost: int) -> float:
    """McNemar's exact test: how likely a split this uneven is if neither system is better."""
    from scipy.stats import binomtest

    return float(binomtest(repaired, repaired + lost).pvalue) if repaired + lost else 1.0


def _share(rows: Sequence[Row], test: Callable[[Row], bool]) -> float | None:
    return mean(map(test, rows)) if rows else None


def complete(rows: list[Row]) -> tuple[list[Row], list[str]]:
    """Only problems that every system has finished, so that all are compared on the same ones."""
    systems = [s for s in SYSTEMS if any(r.system == s for r in rows)]
    done: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        done[row.task].add(row.system)
    return [r for r in rows if done[r.task] >= set(systems)], systems


def by_system(rows: list[Row]) -> list[SystemResult]:
    rows, systems = complete(rows)
    baseline = {r.task: r.right for r in rows if r.system == "single"}
    results = []
    for system in systems:
        mine = [r for r in rows if r.system == system]
        if not mine:
            continue
        right = sum(r.right for r in mine)
        low, high = bootstrap([float(r.right) for r in mine])
        repaired = sum(r.right and not baseline[r.task] for r in mine) if baseline else 0
        lost = sum(baseline[r.task] and not r.right for r in mine) if baseline else 0
        errors = sum(not v for v in baseline.values())
        accepted = [r for r in mine if r.accepted] if mine[0].accepted is not None else None
        sure = [(r.confidence, r.right) for r in mine if r.confidence is not None]
        p, y = [c for c, _ in sure], [v for _, v in sure]
        compared = system != "single" and bool(baseline)
        results.append(
            SystemResult(
                system=system, problems=len(mine), right=right, accuracy=right / len(mine), accuracy_low=low, accuracy_high=high,
                repaired=repaired, lost=lost, error_reduction=(repaired - lost) / errors if compared and errors else None,
                p_value=sign_test(repaired, lost) if compared else None,
                completeness=mean(r.answer is not None for r in mine),
                accepted=len(accepted) if accepted is not None else None,
                accepted_right=sum(r.right for r in accepted) if accepted is not None else None,
                brier=brier_score(p, y) if sure else None, calibration_error=expected_calibration_error(p, y) if sure else None,
                mean_confidence=mean(p) if sure else None, tokens=mean(r.tokens for r in mine),
                completion_tokens=mean(r.completion_tokens for r in mine), model_calls=mean(r.model_calls for r in mine),
                tool_runs=mean(r.tool_runs for r in mine), tokens_per_right=sum(r.tokens for r in mine) / right if right else None,
                seen_accuracy=_share([r for r in mine if not r.held_out], lambda r: r.right),
                held_out_accuracy=_share([r for r in mine if r.held_out], lambda r: r.right),
            )
        )  # fmt: skip
    return results


def by_cycle(rows: list[Row]) -> list[CycleResult]:
    """What the answers would have been with 0, 1, 2 ... cycles allowed."""
    rows, _ = complete(rows)
    results = []
    for system in ("multi_pass", "recursive", "full"):
        mine = [r for r in rows if r.system == system and r.steps]
        before: list[bool] = []
        spent = 0.0
        for cycle in range(max((len(r.steps) for r in mine), default=0)):
            now = [r.steps[min(cycle, len(r.steps) - 1)] for r in mine]
            right = [s.right for s in now]
            tokens = mean(s.tokens for s in now)
            pairs = list(zip(before or right, right, strict=True))
            results.append(
                CycleResult(
                    system=system, cycle=cycle, active=sum(len(r.steps) > cycle for r in mine), accuracy=mean(right),
                    gain=mean(right) - mean(before or right), repaired=sum(b and not a for a, b in pairs),
                    broken=sum(a and not b for a, b in pairs), tokens=tokens, extra_tokens=tokens - spent,
                )
            )  # fmt: skip
            before, spent = right, tokens
    return results


def by_change(rows: list[Row]) -> list[dict[str, Any]]:
    """What the rewriting itself does, and what the decision to keep or refuse a rewrite adds."""
    rows, _ = complete(rows)
    found = []
    for system in ("multi_pass", "recursive", "full"):
        changes: list[Change] = [c for r in rows if r.system == system for c in r.changes]
        if not changes:
            continue
        found.append(
            {
                "system": system, "rewrites": len(changes), "wrong_before": sum(not c.right_before for c in changes),
                "repaired": sum(c.right_after and not c.right_before for c in changes),
                "repairs_kept": sum(c.right_after and not c.right_before and c.accepted for c in changes),
                "right_before": sum(c.right_before for c in changes),
                "broken": sum(c.right_before and not c.right_after for c in changes),
                "broken_kept": sum(c.right_before and not c.right_after and c.accepted for c in changes),
            }
        )  # fmt: skip
    return found


def by_strategy(rows: list[Row]) -> list[dict[str, Any]]:
    """First attempts of every strategy in D, which tries the same ones on every problem of a domain."""
    found: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for row in rows:
        if row.system == "parallel":
            for attempt in row.attempts:
                found[row.domain, attempt.strategy].append(attempt)
    return [
        {"domain": d, "strategy": s, "attempts": len(a), "accuracy": mean(x.right for x in a), "tokens": mean(x.tokens for x in a)}
        for (d, s), a in sorted(found.items())
    ]


def shared_errors(rows: list[Row]) -> list[dict[str, Any]]:
    """Whether strategies that fail together give the same wrong answer. If they do, their agreement proves little."""
    counts: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0, 0, 0])
    for row in rows:
        if row.system != "parallel" or row.domain == "programming":
            continue
        first = sorted((a for a in row.attempts if a.cycle == 0), key=lambda a: a.strategy)
        for i, a in enumerate(first):
            for b in first[i + 1 :]:
                entry = counts[a.strategy, b.strategy]
                entry[0] += 1
                entry[1] += not a.right
                entry[2] += not b.right
                entry[3] += not a.right and not b.right
    return [
        {
            "a": a,
            "b": b,
            "problems": n,
            "a_wrong": x / n,
            "b_wrong": y / n,
            "both_wrong": z / n,
            "expected_if_separate": x * y / n**2,
        }  # fmt: skip
        for (a, b), (n, x, y, z) in sorted(counts.items())
    ]


def verification(rows: list[Row]) -> dict[str, Any]:
    """How far a verdict can be trusted, over every solution that was checked."""
    attempts = [a for r in rows if r.system in ("recursive", "parallel", "full") for a in r.attempts]
    result: dict[str, Any] = {"solutions": len(attempts)}
    for verdict in Verdict:
        mine = [a for a in attempts if a.verdict is verdict]
        result[verdict.value] = {"count": len(mine), "right": sum(a.right for a in mine)}
    return result


def summary(rows: list[Row]) -> dict[str, Any]:
    kept, systems = complete(rows)
    return {
        "problems": len({r.task for r in kept}),
        "systems": [r.model_dump() for r in by_system(rows)],
        "domains": [
            {"domain": d, "system": s, "problems": len(mine), "accuracy": mean(r.right for r in mine)}
            for d in sorted({r.domain for r in kept})
            for s in systems
            if (mine := [r for r in kept if r.domain == d and r.system == s])
        ],
        "cycles": [c.model_dump() for c in by_cycle(rows)],
        "changes": by_change(rows),
        "strategies": by_strategy(kept),
        "shared_errors": shared_errors(kept),
        "verification": verification(kept),
    }


def _write(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: int(v) if isinstance(v, bool) else v for k, v in row.items()} for row in rows)


def write_tables(folder: Path) -> Path:
    """The CSV files that the R scripts read, and a summary."""
    rows, _ = complete(read_rows(folder / "test.jsonl"))
    plain = ["task", "family", "domain", "held_out", "system", "right", "confidence", "accepted", "stop", "tokens", "completion_tokens",
             "model_calls", "tool_runs", "model_seconds"]  # fmt: skip
    _write(folder / "runs.csv", [{k: getattr(r, k) for k in plain} | {"letter": LETTERS[r.system]} for r in rows])
    _write(
        folder / "cycles.csv", [{"task": r.task, "domain": r.domain, "system": r.system} | s.model_dump() for r in rows for s in r.steps]
    )
    _write(folder / "changes.csv", [{"task": r.task, "system": r.system} | c.model_dump() for r in rows for c in r.changes])
    attempts = [
        {"split": split, "task": r.task, "domain": r.domain, "system": r.system}
        | {k: getattr(a, k) for k in ("strategy", "method", "cycle", "right", "verdict", "confidence", "tokens")}
        for split in ("train", "test")
        for r in read_rows(folder / f"{split}.jsonl")
        for a in r.attempts
    ]
    _write(folder / "attempts.csv", attempts)
    path = folder / "summary.json"
    path.write_text(json.dumps(summary(rows), indent=1) + "\n")
    return path


def as_text(result: dict[str, Any]) -> str:
    """The summary as a table for the terminal."""

    def percent(value: float | None) -> str:
        return "-" if value is None else f"{100 * value:.0f}%"

    lines = [f"{result['problems']} problems", "", f"{'system':14}{'right':>7}{'95% interval':>15}{'repaired':>10}{'lost':>6}{'p':>7}"
             f"{'accepted':>10}{'of these right':>16}{'ECE':>7}{'tokens':>8}"]  # fmt: skip
    for s in result["systems"]:
        interval = f"{percent(s['accuracy_low'])}-{percent(s['accuracy_high'])}"
        kept = "-" if s["accepted"] is None else str(s["accepted"])
        good = percent(s["accepted_right"] / s["accepted"]) if s["accepted"] else "-"
        p = "-" if s["p_value"] is None else f"{s['p_value']:.2f}"
        error = "-" if s["calibration_error"] is None else f"{s['calibration_error']:.2f}"
        name = f"{LETTERS[s['system']]} {s['system']}"
        lines.append(f"{name:14}{percent(s['accuracy']):>7}{interval:>15}{s['repaired']:>10}{s['lost']:>6}"
                     f"{p:>7}{kept:>10}{good:>16}{error:>7}{s['tokens']:>8.0f}")  # fmt: skip
    lines += ["", f"{'cycle':14}{'right':>7}{'gain':>7}{'repaired':>10}{'broken':>8}{'used by':>9}{'extra tokens':>14}"]
    for c in result["cycles"]:
        name = f"{LETTERS[c['system']]} cycle {c['cycle']}"
        lines.append(f"{name:14}{percent(c['accuracy']):>7}{100 * c['gain']:>+6.0f}%{c['repaired']:>10}{c['broken']:>8}{c['active']:>9}"
                     f"{c['extra_tokens']:>14.0f}")  # fmt: skip
    return "\n".join(lines)
