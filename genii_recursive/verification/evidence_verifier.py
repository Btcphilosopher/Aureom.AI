"""Checks against data: is the dataset usable, does a named statistic come out the same, are cited constants right."""

from __future__ import annotations

import math
import re

import numpy as np
from scipy import constants, stats

from ..core.answers import close, parse_number
from ..core.cognitive_state import Candidate, Check, Outcome, RunContext
from ..core.problem_representation import Dataset, ProblemState

# Established values that reasoning tends to cite, with the names and symbols used for them.
_CONSTANTS: list[tuple[str, str, float]] = [
    ("the speed of light", r"speed of light|\bc\b", constants.c),
    ("the gravitational constant", r"gravitational constant|\bG\b", constants.G),
    ("Planck's constant", r"planck(?:'s)? constant|\bh\b", constants.h),
    ("the gas constant", r"(?:ideal |universal )?gas constant|\bR\b", constants.R),
    ("Avogadro's number", r"avogadro(?:'s)? (?:number|constant)|\bN_?A\b", constants.N_A),
    ("Boltzmann's constant", r"boltzmann(?:'s)? constant|\bk_?B\b", constants.k),
    ("the elementary charge", r"elementary charge|charge of an? electron", constants.e),
    ("standard gravity", r"standard gravity|acceleration due to gravity|gravitational acceleration", constants.g),
]
_VALUE = r"(-?\d+(?:\.\d+)?)(?:\s*(?:×|x|\*|\\times)\s*10\s*(?:\^|\*\*)\s*[{(]?\s*([-−]?\d+)|[eE]([-+]?\d+))?"


class EvidenceVerifier:
    async def checks(self, candidate: Candidate, state: ProblemState, context: RunContext) -> list[Check]:
        found = [self._constants(candidate, state)]
        if state.dataset:
            found += [self._dataset(state.dataset), self._statistic(candidate, state)]
        if candidate.method == "sandbox" and candidate.code:
            found.append(await self._reproduction(candidate, state, context))
        return [f for f in found if f is not None]

    def _dataset(self, dataset: Dataset) -> Check:
        problems = []
        for name, values in dataset.columns.items():
            missing = sum(v is None or (isinstance(v, float) and math.isnan(v)) for v in values)
            if missing:
                problems.append(f"{name} has {missing} missing values")
            kinds = {isinstance(v, str) for v in values if v is not None}
            if len(kinds) > 1:
                problems.append(f"{name} mixes text and numbers")
        size = len(next(iter(dataset.columns.values())))
        if size < 3:
            problems.append(f"{size} rows are too few to support a conclusion")
        return Check(
            name="dataset", outcome=Outcome.INCONCLUSIVE if problems else Outcome.PASS, basis="problem",
            detail="; ".join(problems) or f"{size} complete rows",
        )  # fmt: skip

    def _statistic(self, candidate: Candidate, state: ProblemState) -> Check | None:
        """Work out the statistic the question names, and compare. Only when the question is unambiguous."""
        assert state.dataset
        value = parse_number(candidate.answer or "")
        expected = named_statistic(state.definition, state.dataset)
        if value is None or expected is None:
            return None
        name, result = expected
        right = close(value, result, max(state.tolerance, 5e-3))
        return Check(
            name="statistic", outcome=Outcome.PASS if right else Outcome.FAIL, conclusive=True, basis="problem",
            detail=f"the {name} recomputed from the data {'agrees' if right else f'is {result:.6g}, not {value:g}'}",
            expected=f"{result:.6g}",
        )  # fmt: skip

    def _constants(self, candidate: Candidate, state: ProblemState) -> Check | None:
        """Compare cited constants with the CODATA values, unless the question sets its own."""
        wrong, right = [], 0
        text = candidate.reasoning.replace("−", "-")
        for name, pattern, value in _CONSTANTS:
            if re.search(rf"(?:{pattern})[^.\n]{{0,20}}?(?:=|is|of)\s*{_VALUE}", state.definition):
                continue
            for match in re.finditer(rf"(?:{pattern})\s*(?:\([^)]*\)\s*)?(?:=|≈|is|of)\s*(?:about\s*)?{_VALUE}", text):
                stated = float(match[1]) * 10 ** int((match[2] or match[3] or "0").replace("−", "-"))
                if stated and 0.2 < abs(stated / value) < 5:
                    right += close(stated, value, 0.03)
                    if not close(stated, value, 0.03):
                        wrong.append(f"{name} is {value:.6g}, not {stated:g}")
        if not wrong and not right:
            return None
        return Check(
            name="constants", outcome=Outcome.FAIL if wrong else Outcome.PASS, basis="calculation",
            detail="; ".join(dict.fromkeys(wrong)) or "cited constants agree with the CODATA values",
        )  # fmt: skip

    async def _reproduction(self, candidate: Candidate, state: ProblemState, context: RunContext) -> Check | None:
        """Run the program that produced the answer again. A result that changes is not a result."""
        assert candidate.code
        again = await context.run_code(candidate.code, dataset_files(state.dataset))
        if again.status == "unavailable":
            return None
        printed = again.stdout.strip().splitlines()
        same = bool(printed) and candidate.answer is not None and printed[-1].strip().endswith(candidate.answer)
        return Check(
            name="reproduction", outcome=Outcome.PASS if same else Outcome.FAIL, basis="calculation",
            detail="a second run gives the same result" if same else "a second run gives a different result",
        )  # fmt: skip


def dataset_files(dataset: Dataset | None) -> dict[str, str]:
    """The dataset as the file a program in the sandbox reads."""
    return {"data.csv": dataset.as_text(rows=100_000) + "\n"} if dataset else {}


def named_statistic(text: str, dataset: Dataset) -> tuple[str, float] | None:
    """The statistic a question asks for and its value. None unless exactly one reading is possible."""
    numeric = {
        name: np.array(values, dtype=float)
        for name, values in dataset.columns.items()
        if all(isinstance(v, (int, float)) and v is not None for v in values)
    }
    question = re.split(r"(?<=[.!?])\s+", text.strip())
    asked = " ".join(s for s in question if re.search(r"\?|\b(?:calculate|compute|find|what|determine|estimate)\b", s, re.I))
    asked = (asked or text).lower()
    named = sorted((n for n in numeric if re.search(rf"\b{re.escape(n.lower())}\b", asked)), key=lambda n: asked.index(n.lower()))
    two = re.search(r"\b(correlation|slope|regression)\b", asked)
    if two and len(named) == 2:
        a, b = numeric[named[0]], numeric[named[1]]
        if two[1] == "correlation":
            if "spearman" in asked:
                return "Spearman correlation", float(stats.spearmanr(a, b).statistic)
            return "Pearson correlation", float(stats.pearsonr(a, b).statistic)
        if re.search(rf"{re.escape(named[0].lower())}\s+(?:on|against|versus|as a function of)\s+{re.escape(named[1].lower())}", asked):
            return "slope", float(stats.linregress(b, a).slope)
        return None
    if len(named) != 1:
        return None
    values = numeric[named[0]]
    single = {
        r"\b(?:mean|average)\b": ("mean", lambda: values.mean()),
        r"\bmedian\b": ("median", lambda: np.median(values)),
        r"\bsample standard deviation\b": ("sample standard deviation", lambda: values.std(ddof=1)),
        r"\bpopulation standard deviation\b": ("population standard deviation", lambda: values.std()),
        r"\bsample variance\b": ("sample variance", lambda: values.var(ddof=1)),
        r"\bpopulation variance\b": ("population variance", lambda: values.var()),
        r"\brange\b": ("range", lambda: np.ptp(values)),
        r"\bstandard error\b": ("standard error of the mean", lambda: stats.sem(values)),
    }
    found = [make for pattern, make in single.items() if re.search(pattern, asked)]
    if len(found) == 2 and found[1][0].startswith("standard error"):
        found = found[1:]
    if len(found) != 1:
        return None
    return found[0][0], float(found[0][1]())
