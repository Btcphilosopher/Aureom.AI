"""Checks of numbers: equations of the question, the arithmetic in the reasoning, bounds and dimensions."""

from __future__ import annotations

import re

from ..core.answers import AnswerKind, close, parse_number
from ..core.cognitive_state import Candidate, Check, Outcome
from ..core.problem_representation import ProblemState
from .formal import FormalError, evaluate, names_in, substitute
from .units import convert, parse_unit, unit_of

_ARITHMETIC = r"[\d.,\s()+\-*/×÷·^]"
_BEFORE = re.compile(rf"(?:sqrt\s*\()?{_ARITHMETIC}+$")
_AFTER = re.compile(rf"^(?:\s*sqrt\s*\()?{_ARITHMETIC}+")


def _plain(text: str) -> str:
    """LaTeX and typography reduced to what the evaluator reads."""
    text = re.sub(r"\\[dt]?frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", text)
    text = re.sub(r"\\sqrt\{([^{}]+)\}", r"sqrt(\1)", text).replace("√(", "sqrt(")
    text = text.replace("\\times", "×").replace("\\cdot", "·").replace("\\div", "÷").replace("\\approx", "≈")
    text = text.replace("−", "-").replace("–", "-")
    text = re.sub(r"\\(?:text|mathrm|mathbf|left|right)|\\[,;!]|[{}\\$€£]", " ", text)
    return re.sub(r"\*\*(?!\s*\d)|(?<![\d)\s])\*\*", " ", text)


def _tail(segment: str) -> str | None:
    """The calculation a segment ends with. None if it is only part of a larger expression, as in `2x + 3`."""
    match = _BEFORE.search(segment)
    if not match:
        return None
    before, text = segment[: match.start()], match.group()
    if before and not before.endswith((":", ",", ";")) and (not text[0].isspace() or re.match(r"\s*[+\-*/×÷·^)]", text)):
        return None
    return text.strip(" ,.;") or None


def _head(segment: str) -> str | None:
    """The calculation a segment starts with. None if more of the expression follows, as in `7x`."""
    match = _AFTER.match(segment)
    if not match:
        return None
    text, rest = match.group(), segment[match.end() :]
    if re.search(r"[+\-*/×÷·^(]\s*$", text) or (rest[:1].isalpha() and not text[-1].isspace()):
        return None
    if re.match(r"(?:R|r|rem|remainder|and|or|to)\b|R\d", rest):
        return None
    return text.strip(" ,.;") or None


def arithmetic_claims(text: str) -> list[tuple[str, float, float, bool]]:
    """Every equality between two calculations in a text: (claim, left value, right value, whether it holds).

    Only what is plain arithmetic on both sides is read. A false alarm would "correct" a right answer, so anything
    ambiguous is left out.
    """
    claims = []
    for line in _plain(text).splitlines():
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line)
        # A number at the end of a sentence does not belong to the calculation the next one starts with.
        for sentence in re.split(r"[.,;]\s+", line):
            claims += _claims_in(sentence)
    return claims


def _claims_in(sentence: str) -> list[tuple[str, float, float, bool]]:
    claims = []
    parts = re.split(r"(?<![<>!:=])(=|≈)(?!=)", sentence)
    for k in range(1, len(parts) - 1, 2):
        left, sign, right = _tail(parts[k - 1]), parts[k], _head(parts[k + 1])
        if not left or not right or not (re.search(r"[+\-*/×÷·^(]", left.lstrip("-+(")) or "sqrt" in left):
            continue
        a, b = evaluate(left), evaluate(right)
        if a is None or b is None:
            continue
        single = re.fullmatch(r"[-+]?[\d,]*(?:\.(\d+))?", right)
        decimals = len(single[1]) if single and single[1] else 0
        # A result rounded to the digits shown is right.
        margin = 0.5 * 10**-decimals if decimals or sign == "≈" else 0
        holds = abs(a - b) <= max(margin * 1.01, 1e-6 * max(abs(a), abs(b)), 1e-9)
        # A percentage written without its sign, as in `3 / 4 = 75%`, is right too.
        if re.match(rf"\s*{re.escape(right)}\s*%", parts[k + 1]):
            holds = holds or close(a * 100, b, 1e-2)
        # `15 * 4 = 60 - 10 = 50` is a running calculation: careless notation, but no mistake.
        running = re.match(r"([\d,]+(?:\.\d+)?)\s*[-+*/×÷·]", right)
        if not holds and running and close(a, float(running[1].replace(",", "")), 1e-6):
            continue
        claims.append((f"{left} {sign} {right}", a, b, holds))
    return claims


def asked_unknown(text: str) -> str | None:
    """The letter a question asks the value of, as in `solve ... for x` or `find x`."""
    pattern = r"\b(?:solve\s+for|for|find|value\s+of|what\s+is|determine)\s+(?:the\s+value\s+of\s+)?([a-zA-Z])(?=\s*(?:[.?,]|$|\bif\b|\bgiven\b|\bwhen\b|\bsuch\b))"
    found = {m[1] for m in re.finditer(pattern, text, re.I)}
    return found.pop() if len(found) == 1 else None


class MathematicalVerifier:
    async def checks(self, candidate: Candidate, state: ProblemState) -> list[Check]:
        results = [self._arithmetic(candidate)]
        if state.answer_kind is AnswerKind.NUMBER or parse_number(candidate.answer or "") is not None:
            results += [self._equations(candidate, state), self._bounds(candidate, state), self._unit(candidate, state)]
        return [r for r in results if r is not None]

    def _arithmetic(self, candidate: Candidate) -> Check | None:
        if candidate.method != "model":
            return None
        claims = arithmetic_claims(candidate.reasoning)
        if not claims:
            return None
        wrong = [f"{claim}, but the left side is {value:.6g}" for claim, value, _, holds in claims if not holds]
        return Check(
            name="arithmetic", outcome=Outcome.FAIL if wrong else Outcome.PASS, basis="calculation",
            detail="; ".join(wrong[:4]) or f"{len(claims)} calculations are right",
            passed=len(claims) - len(wrong), total=len(claims),
        )  # fmt: skip

    def _equations(self, candidate: Candidate, state: ProblemState) -> Check | None:
        """Put the answer into the equations of the question. This decides, whatever the reasoning was."""
        unknown = asked_unknown(state.definition)
        value = parse_number(candidate.answer or "")
        if unknown is None or value is None:
            return None
        usable = []
        for equation in state.equations:
            try:
                if names_in(equation) == {unknown}:
                    usable.append(equation)
            except FormalError:
                continue
        try:
            results = substitute(usable, unknown, value)
        except (FormalError, TypeError, ValueError, ArithmeticError):
            return None
        if not results:
            return None
        failed = [equation for equation, holds in results if not holds]
        return Check(
            name="equations", outcome=Outcome.FAIL if failed else Outcome.PASS, conclusive=True, basis="problem",
            detail=f"{unknown} = {value:g} does not satisfy {'; '.join(failed)}" if failed
            else f"{unknown} = {value:g} satisfies {'; '.join(usable)}",
            passed=len(results) - len(failed), total=len(results),
        )  # fmt: skip

    def _bounds(self, candidate: Candidate, state: ProblemState) -> Check | None:
        value = parse_number(candidate.answer or "")
        if value is None:
            return None
        text = state.definition.lower()
        problems = []
        if re.search(r"\bprobability\b|\bchance\b", text) and not 0 <= value <= 1 and "%" not in (candidate.answer or ""):
            problems.append("a probability lies between 0 and 1")
        asked = re.search(r"\bhow many ([a-z]+)", text)
        if asked or re.search(r"\bhow (?:much|long|far|old|tall|heavy)\b", text):
            if value < 0:
                problems.append("an amount cannot be negative")
            if asked and value != int(value) and parse_unit(asked[1]) is None and "average" not in text:
                problems.append(f"the number of {asked[1]} must be whole")
        if re.search(r"\binteger\b|\bwhole number\b", text) and asked is None and value != int(value):
            problems.append("the answer must be a whole number")
        if not problems:
            return None
        return Check(name="bounds", outcome=Outcome.FAIL, basis="problem", detail=f"{value:g}: " + "; ".join(problems))

    def _unit(self, candidate: Candidate, state: ProblemState) -> Check | None:
        stated = unit_of(candidate.answer or "")
        if not state.unit or not stated or parse_unit(stated) is None or parse_unit(state.unit) is None:
            return None
        value = parse_number(candidate.answer or "")
        converted = convert(value, stated, state.unit) if value is not None else None
        if converted is None:
            detail = f"{stated} does not measure what {state.unit} measures"
            return Check(name="dimensions", outcome=Outcome.FAIL, conclusive=True, basis="problem", detail=detail)
        if value is not None and not close(converted, value, 1e-9):
            detail = f"the answer is in {stated}, but {state.unit} was asked for: {converted:.6g} {state.unit}"
            return Check(name="dimensions", outcome=Outcome.FAIL, conclusive=True, basis="problem", detail=detail)
        return Check(name="dimensions", outcome=Outcome.PASS, basis="problem", detail=f"the answer is in {state.unit}")
