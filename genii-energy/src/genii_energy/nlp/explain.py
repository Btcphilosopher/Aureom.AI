"""The explanation: text made from the record, and the check that a language model's text says nothing else."""

from __future__ import annotations

import json
import math
import re
from typing import Any

from genii_energy.nlp.commands import Plan
from genii_energy.studies.core import StudyResult, count


def compose(plan: Plan, results: list[StudyResult], errors: list[str]) -> str:
    """What was done, what came out, what to look at. Assumptions and questions are shown beside it."""
    parts: list[str] = []
    if plan.undo:
        parts.append("The model is back at its previous version.")
    if plan.done:
        parts.append(". ".join(plan.done) + ".")
    parts += plan.answers
    for r in results:
        text = r.summary.strip()
        if len(results) > 1:
            text = f"{r.title}: {text}"
        bad = [c for c in r.checks if c.status == "fail"]
        if r.status != "ok":
            text += " This is not a valid result; see the checks."
        elif bad:
            text += f" {count(len(bad), 'check')} failed: " + "; ".join(f"{c.label} ({c.detail})" if c.detail else c.label for c in bad[:3]) + "."
        parts.append(text)
    parts += [f"The study did not run. {e}." for e in errors]
    asked = {q.text for q in plan.questions}
    parts += [p if p.endswith((".", "?")) else p + "." for p in plan.problems if p not in asked]
    if not parts and plan.questions:
        parts.append("I need one decision before I can go on.")
    return "\n\n".join(p for p in parts if p)


def record(plan: Plan, results: list[StudyResult], errors: list[str]) -> dict[str, Any]:
    """Everything a language model may use to explain a turn."""
    return {
        "changes": plan.done,
        "answers": plan.answers,
        "assumptions": [a.text for a in plan.assumptions],
        "questions": [q.text for q in plan.questions],
        "problems": plan.problems + errors,
        "results": [
            {
                "study": r.title,
                "status": r.status,
                "summary": r.summary,
                "values": {k.label: f"{k.value} {k.unit}".strip() for k in r.kpis},
                "checks": [f"{c.status}: {c.label}. {c.detail}" for c in r.checks],
                "assumptions": r.assumptions,
                "limitations": r.limitations,
                "synthetic_model": r.synthetic,
            }
            for r in results
        ],
    }


NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?(?:e-?\d+)?", re.I)
SCALES = (1.0, 1e3, 1e-3, 1e6, 1e-6, 100.0, 0.01)
WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def numbers(text: str) -> list[tuple[str, float]]:
    out = []
    for m in NUMBER.finditer(text):
        try:
            out.append((m[0], float(m[0].replace(",", ""))))
        except ValueError:
            continue
    return out


def ungrounded(text: str, facts: Any) -> list[str]:
    """Numbers in a text that no number in the record supports, within the rounding the text itself shows."""
    known = [abs(v) for _, v in numbers(json.dumps(facts, ensure_ascii=False))]
    out = []
    for shown, value in numbers(text):
        v = abs(value)
        if v == 0 or (v <= 3 and "." not in shown):
            continue
        digits = len(shown.replace(",", "").replace("-", "").replace(".", "").lstrip("0").rstrip("0" if "." not in shown else ""))
        step = 0.5 * 10 ** (math.floor(math.log10(v)) - max(1, digits) + 1) if v else 0
        if not any(abs(k * s - v) <= step * 1.0001 for k in known for s in SCALES):
            out.append(shown)
    return out


def grounded(text: str, facts: Any) -> bool:
    return bool(text.strip()) and not ungrounded(text, facts)
