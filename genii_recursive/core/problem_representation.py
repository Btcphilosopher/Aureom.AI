"""Layer 1. Turns a question into a problem state: what is asked, what is given, what limits the answer.

Numbers, equations and examples are read by rules, since those must be exact. A language model adds what rules cannot
see. A fact it states is kept only if the numbers in it appear in the question.
"""

from __future__ import annotations

import ast
import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from ..verification.formal import FormalError, names_in, normalise
from .answers import AnswerKind
from .cognitive_state import RunContext


class Domain(StrEnum):
    MATHEMATICS = "mathematics"
    PROGRAMMING = "programming"
    SCIENCE = "science"
    ANALYTICAL = "analytical"


class Method(StrEnum):
    ARITHMETIC = "arithmetic"
    ALGEBRA = "algebra"
    CALCULUS = "calculus"
    STATISTICS = "statistics"
    LOGIC = "logic"
    SEARCH = "search"
    PROGRAMMING = "programming"
    DIMENSIONAL_ANALYSIS = "dimensional_analysis"
    SCIENTIFIC_LAW = "scientific_law"


class Example(BaseModel):
    """A call the question itself gives the result of."""

    call: str = Field(max_length=2000)
    expected: str = Field(max_length=4000)


class Dataset(BaseModel):
    columns: dict[str, list[float | str | None]]

    @model_validator(mode="after")
    def _same_length(self) -> Dataset:
        if not self.columns or len({len(v) for v in self.columns.values()}) != 1:
            raise ValueError("a dataset needs columns of equal length")
        return self

    def as_text(self, rows: int = 60) -> str:
        names = list(self.columns)
        count = len(self.columns[names[0]])
        lines = [",".join(names)]
        lines += [",".join(str(self.columns[n][i]) for n in names) for i in range(min(rows, count))]
        return "\n".join(lines) + (f"\n... {count - rows} more rows" if count > rows else "")


class Problem(BaseModel):
    """What a caller hands in. Only `text` is needed."""

    text: str = Field(min_length=1, max_length=20_000)
    domain: Domain | None = None
    answer_kind: AnswerKind | None = None
    choices: list[str] = Field(default_factory=list, max_length=50)
    unit: str | None = None
    tolerance: float = Field(default=1e-3, ge=0, le=0.5)
    examples: list[Example] = Field(default_factory=list, max_length=100)
    dataset: Dataset | None = None

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("the problem is empty")
        return value.strip()


class Quantity(BaseModel):
    value: float
    unit: str = ""
    text: str


class Variable(BaseModel):
    name: str
    meaning: str = ""


class ProblemState(BaseModel):
    """The structured representation every later layer works from."""

    definition: str
    domain: Domain
    answer_kind: AnswerKind
    desired_outcome: str = ""
    choices: list[str] = Field(default_factory=list)
    unit: str | None = None
    tolerance: float = 1e-3
    variables: list[Variable] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    known: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    methods: list[Method] = Field(default_factory=list)
    quantities: list[Quantity] = Field(default_factory=list)
    equations: list[str] = Field(default_factory=list)
    examples: list[Example] = Field(default_factory=list)
    entry_point: str | None = None
    dataset: Dataset | None = None
    # What the question leaves open, and statements of the model that the question does not support.
    missing: list[str] = Field(default_factory=list)
    discarded: list[str] = Field(default_factory=list)

    @property
    def signature(self) -> dict[str, Any]:
        """What a strategy can be chosen by."""
        return {
            "domain": self.domain.value,
            "answer_kind": self.answer_kind.value,
            "equations": bool(self.equations),
            "dataset": self.dataset is not None,
            "examples": bool(self.examples),
            "quantities": len(self.quantities),
            "words": len(self.definition.split()),
        }


_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "hundred": 100, "thousand": 1000, "half": 0.5, "third": 1 / 3, "quarter": 0.25, "twice": 2, "double": 2,
    "triple": 3, "dozen": 12, "fifth": 0.2,
}  # fmt: skip
_QUANTITY = re.compile(
    r"(?<![\w.])(?P<n>[-−]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-−]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)(?:\s*/\s*(?P<d>\d+))?"
    r"(?:\s?(?P<u>%|°C|°F|[A-Za-zµμΩ]+(?:[·*/][A-Za-z]+)*(?:\^?-?\d)?))?"
)
_TOKEN = re.compile(r"\s*(\d+(?:\.\d+)?|[A-Za-z]\d?(?![A-Za-z])|sqrt|\*\*|<=|>=|==|[-+*/^()=<>×·−])")
_NAME = re.compile(r"(?<!\.)\b([A-Za-z_]\w*)\s*\(")


def quantities_in(text: str) -> list[Quantity]:
    found = []
    for match in _QUANTITY.finditer(text):
        value = float(match["n"].replace(",", "").replace("−", "-"))
        if match["d"] and float(match["d"]):
            value /= float(match["d"])
        found.append(Quantity(value=value, unit=match["u"] or "", text=match.group().strip()))
    for match in re.finditer(r"[A-Za-z]+", text):
        if (word := _WORDS.get(match.group().lower())) is not None:
            found.append(Quantity(value=word, text=match.group()))
    return found


def equations_in(text: str) -> list[str]:
    """Equations written in symbols, such as `3x + 5 = 20`. Prose with an equals sign in it is left alone."""
    found: list[str] = []
    for match in re.finditer(r"[=<>]=?", text):
        start, end = match.start(), match.end()
        left: list[str] = []
        right: list[str] = []
        while start > 0:
            token = re.search(r"(\d+(?:\.\d+)?|(?<![A-Za-z])[A-Za-z]\d?|sqrt|\*\*|[-+*/^()×·−])\s*$", text[:start])
            if not token:
                break
            left.insert(0, token.group(1))
            start = token.start()
        while token := _TOKEN.match(text, end):
            if token.group(1) in ("=", "==", "<", ">", "<=", ">="):
                break
            right.append(token.group(1))
            end = token.end()
        if len(left) == 4 and left[0].isalpha() and left[1] == "(" and left[3] == ")":
            continue  # f(x) = ... defines a function, it does not multiply
        equation = f"{_join(left)} {match.group()} {_join(right)}"
        try:
            if left and right and names_in(equation) and normalise(equation) not in found:
                found.append(normalise(equation))
        except FormalError:
            continue
    return found


def _join(tokens: list[str]) -> str:
    text = ""
    for token in tokens:
        juxtaposed = text and (text[-1].isalnum() or text[-1] == ")") and (token[0].isalpha() or token[0] == "(")
        text += ("*" if juxtaposed else "") + token
    return text


def examples_in(text: str) -> list[Example]:
    """Calls with their results, as in `f(2) -> 4`, `f(2) == 4` or a doctest."""
    found = [Example(call=m[1].strip(), expected=m[2].strip()) for m in re.finditer(r">>> *(.+)\n(?!>>>)(.+)", text)]
    for line in text.splitlines():
        match = re.match(r"^\s*(?:[-*•]\s*)?(?:assert\s+)?`?([A-Za-z_]\w*\(.*\))\s*(?:->|→|==|=>|returns)\s*(.+?)`?\s*$", line)
        if match:
            found.append(Example(call=match[1], expected=match[2].rstrip("`. ")))
    usable = []
    for example in found:
        try:
            ast.parse(example.call, mode="eval")
            ast.literal_eval(example.expected)
        except (SyntaxError, ValueError, MemoryError, RecursionError):
            continue
        if example not in usable:
            usable.append(example)
    return usable


def entry_point_of(examples: list[Example], text: str) -> str | None:
    for example in examples:
        node = ast.parse(example.call, mode="eval").body
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            return node.func.id
    match = re.search(r"\bdef\s+([A-Za-z_]\w*)\s*\(", text) or re.search(r"function\s+(?:called\s+|named\s+)?`?([a-z_]\w*)\(", text)
    return match[1] if match else None


def numbers_grounded(statement: str, text: str, tolerance: float = 1e-9) -> bool:
    """Whether every number in a statement is in the text, as digits or as a word."""
    given = [q.value for q in quantities_in(text)]
    return all(any(abs(q.value - g) <= tolerance for g in given) for q in quantities_in(statement))


class _Reading(BaseModel):
    domain: Domain
    desired_outcome: str
    variables: list[Variable] = Field(max_length=6)
    known: list[str] = Field(max_length=6)
    unknown: list[str] = Field(max_length=4)
    constraints: list[str] = Field(max_length=4)
    methods: list[Method] = Field(max_length=2)
    missing_information: list[str] = Field(max_length=2)


_READ = """You analyse problems. You do not solve them.
Describe the problem as JSON:
- domain
- desired_outcome: what the answer must be, in one sentence
- variables: the quantities involved, each with a short name and its meaning
- known: facts the problem states, one per entry, with their numbers and units exactly as given
- unknown: what has to be found
- constraints: conditions the answer must meet that the problem states
- methods: what is needed to solve it
- missing_information: only what is truly needed and not given; usually empty
Write only what the problem says. Use at most 12 words for an entry."""


class ProblemRepresenter:
    def read(self, problem: Problem) -> ProblemState:
        """The representation that rules alone give."""
        text = problem.text
        examples = problem.examples or examples_in(text)
        entry = entry_point_of(examples, text)
        domain = problem.domain or self._guess_domain(problem, entry)
        kind = problem.answer_kind
        if kind is None:
            if problem.choices:
                kind = AnswerKind.CHOICE
            elif domain is Domain.PROGRAMMING and entry:
                kind = AnswerKind.CODE
            elif re.search(
                r"\bhow (?:many|much|far|long|fast|old|tall)\b|\bcalculate\b|\bcompute\b|\bwhat is the (?:value|sum|area|mean|probability|speed|total)\b",
                text,
                re.I,
            ):
                kind = AnswerKind.NUMBER
            else:
                kind = AnswerKind.TEXT
        return ProblemState(
            definition=text,
            domain=domain,
            answer_kind=kind,
            choices=problem.choices,
            unit=problem.unit,
            tolerance=problem.tolerance,
            quantities=quantities_in(text),
            equations=equations_in(text) if kind is not AnswerKind.CODE else [],
            examples=examples if kind is AnswerKind.CODE else [],
            entry_point=entry if kind is AnswerKind.CODE else None,
            dataset=problem.dataset,
        )

    @staticmethod
    def _guess_domain(problem: Problem, entry: str | None) -> Domain:
        if entry and re.search(r"\b(function|python|code|program|implement)\b", problem.text, re.I):
            return Domain.PROGRAMMING
        if problem.dataset:
            return Domain.SCIENCE
        if problem.choices:
            return Domain.ANALYTICAL
        units = {q.unit for q in quantities_in(problem.text)}
        if units & {"m/s", "m/s^2", "kg", "N", "J", "W", "V", "Ω", "ohm", "ohms", "mol", "K", "Pa", "kPa", "Hz", "A"}:
            return Domain.SCIENCE
        return Domain.MATHEMATICS

    async def represent(self, problem: Problem, context: RunContext, node_id: str | None = None) -> ProblemState:
        """The representation by rules, completed by the model."""
        state = self.read(problem)
        reading = await context.ask("generator", "representation", _Reading, _READ, problem.text, max_tokens=400, node_id=node_id)
        if reading is None:
            return state
        if problem.domain is None and not state.examples and not state.dataset:
            state.domain = reading.domain
        state.desired_outcome = reading.desired_outcome
        state.unknown = reading.unknown
        state.methods = list(dict.fromkeys(reading.methods))
        state.missing = reading.missing_information
        for name in ("known", "constraints"):
            for statement in getattr(reading, name):
                kept = numbers_grounded(statement, problem.text)
                (getattr(state, name) if kept else state.discarded).append(statement)
        state.variables = reading.variables
        return state
