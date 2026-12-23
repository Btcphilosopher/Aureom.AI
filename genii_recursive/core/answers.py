"""Reading, normalising and comparing answers. The engine, the verifiers and the benchmark scorer all use this."""

from __future__ import annotations

import ast
import math
import re
from enum import StrEnum
from fractions import Fraction


class AnswerKind(StrEnum):
    NUMBER = "number"
    CHOICE = "choice"
    LIST = "list"
    CODE = "code"
    TEXT = "text"


_NUMBER = r"[-+−]?(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)?(?:\.\d+)?(?:[eE][-+]?\d+)?"
_FRACTION = re.compile(r"(?P<a>[-+−]?\d+(?:\.\d+)?)\s*/\s*(?P<b>\d+(?:\.\d+)?)")
_SCIENTIFIC = re.compile(r"(?P<m>[-+−]?\d+(?:\.\d+)?)\s*(?:×|x|\*|\\times)\s*10\s*(?:\^|\*\*)\s*[{(]?\s*(?P<e>[-+−]?\d+)\s*[)}]?")
_PLAIN = re.compile(_NUMBER)
# Some models write the word twice: "ANSWER: ANSWER: 19".
_ANSWER_LINE = re.compile(r"(?im)^[\s>*#_`-]*(?:(?:final\s+)?answer\s*[*_`]*\s*(?:is\s*)?[:=][*_`\s]*)+(?P<v>\S.*?)\s*$")
_ANSWER_PHRASE = re.compile(r"(?i)\banswer\s+is\s*:?\s*(?P<v>[^\n]+?)(?:\.(?=\s|$)|$)", re.M)
_BOXED = re.compile(r"\\boxed\{((?:[^{}]|\{[^{}]*\})*)\}")
_FENCE = re.compile(r"```[ \t]*(?P<lang>[\w+-]*)[ \t]*\r?\n(?P<body>.*?)(?:```|\Z)", re.S)


def extract_answer(text: str) -> str | None:
    """The last `ANSWER: ...` line, else a \\boxed{} value, else 'the answer is ...'. None if no answer is stated."""
    lines = _ANSWER_LINE.findall(text)
    if lines:
        value = lines[-1]
        boxed = _BOXED.search(value)
        return clean(boxed.group(1) if boxed else value) or None
    boxed_all = _BOXED.findall(text)
    if boxed_all:
        return clean(boxed_all[-1])
    phrases = _ANSWER_PHRASE.findall(text)
    return (clean(phrases[-1]) or None) if phrases else None


def extract_code(text: str) -> str | None:
    """The code in a reply: every Python fence joined, else the reply itself if it parses as Python."""
    blocks = [m["body"] for m in _FENCE.finditer(text) if m["lang"].lower() in ("", "python", "py", "python3")]
    source = "\n\n".join(block.strip("\n") for block in blocks if block.strip())
    if source:
        return source
    try:
        ast.parse(text)
    except (SyntaxError, ValueError):
        return None
    return text.strip() if re.search(r"\b(def|import|print|return)\b", text) else None


def clean(value: str) -> str:
    value = value.strip().strip("*_`").strip()
    value = re.sub(r"\\(?:text|mathrm|mathbf)\{([^{}]*)\}", r"\1", value)
    value = re.sub(r"\\[dt]?frac\{([^{}]+)\}\{([^{}]+)\}", r"\1/\2", value)
    value = value.replace("\\(", "").replace("\\)", "").replace("\\%", "%").replace("$", "").replace("−", "-")
    return re.sub(r"\s+", " ", value).strip().rstrip(".").strip()


def parse_number(value: str) -> float | None:
    """The number an answer states, ignoring units and currency: '1,250 J' is 1250, '3/4' is 0.75.

    An answer that states two different numbers is ambiguous and gives None, except in `x = 5` and `a ≈ b`,
    where the last one counts.
    """
    text = clean(value)
    if not text:
        return None
    if re.search(r"[=≈]", text):
        text = re.split(r"[=≈]", text)[-1].strip()
    scientific = _SCIENTIFIC.search(text)
    if scientific:
        return _finite(float(scientific["m"].replace("−", "-")) * 10 ** int(scientific["e"].replace("−", "-")))
    mixed = re.match(r"^\s*(-?\d+)\s+(\d+)\s*/\s*(\d+)\b", text)
    if mixed and int(mixed[3]):
        whole, part = int(mixed[1]), Fraction(int(mixed[2]), int(mixed[3]))
        return float(whole - part if text.lstrip().startswith("-") else whole + part)
    fraction = _FRACTION.search(text)
    if fraction and float(fraction["b"]):
        return _finite(float(fraction["a"]) / float(fraction["b"]))
    # A digit inside a unit (m/s^2, m2, CO2) is not part of the answer.
    numbers = []
    for match in _PLAIN.finditer(text):
        token = match.group()
        if not re.search(r"\d", token):
            continue
        before = text[: match.start()]
        if re.search(r"(?:[A-Za-zµΩ]|\^|\*\*|[A-Za-z]-)$", before) and not token.startswith(("-", "+")):
            continue
        if before.endswith("^"):
            continue
        numbers.append(float(token.replace(",", "").replace("−", "-")))
    if not numbers or any(n != numbers[0] for n in numbers):
        return None
    return _finite(numbers[0])


def _finite(value: float) -> float | None:
    return value if math.isfinite(value) else None


def parse_list(value: str) -> list[str]:
    text = clean(value).strip("[](){}")
    text = re.sub(r"\s+(?:and|then)\s+", ",", text, flags=re.I)
    parts = re.split(r"\s*(?:,|;|->|→|>|<|\|)\s*", text)
    return [_word(p) for p in parts if _word(p)]


def _word(value: str) -> str:
    text = re.sub(r"[^\w.+/ -]", "", clean(value).casefold()).strip(" .")
    return re.sub(r"^(?:the|a|an)\s+", "", text)


def answer_key(value: str | None, kind: AnswerKind, choices: list[str] | None = None) -> str | None:
    """A canonical form: two answers with the same key say the same thing. None when the answer cannot be read."""
    if value is None or not value.strip():
        return None
    if kind is AnswerKind.NUMBER:
        number = parse_number(value)
        if number is None:
            return None
        return format(0.0 if number == 0 else number, ".6g")
    if kind is AnswerKind.LIST:
        return ",".join(parse_list(value)) or None
    if kind is AnswerKind.CHOICE and choices:
        word = _word(value)
        exact = [c for c in choices if _word(c) == word]
        if exact:
            return _word(exact[0])
        named = [c for c in choices if re.search(rf"(?<!\w){re.escape(_word(c))}(?!\w)", word)]
        return _word(named[0]) if len(named) == 1 else None
    if kind is AnswerKind.CODE:
        try:
            return ast.dump(ast.parse(value))
        except (SyntaxError, ValueError):
            return None
    return _word(value) or None


def same_answer(a: str | None, b: str | None, kind: AnswerKind, tolerance: float = 1e-3, choices: list[str] | None = None) -> bool:
    """Whether two answers agree. Numbers may differ by `tolerance`, relative to the larger one."""
    if a is None or b is None:
        return False
    if kind is AnswerKind.NUMBER:
        x, y = parse_number(a), parse_number(b)
        return x is not None and y is not None and close(x, y, tolerance)
    ka, kb = answer_key(a, kind, choices), answer_key(b, kind, choices)
    return ka is not None and ka == kb


def close(x: float, y: float, tolerance: float) -> bool:
    return math.isclose(x, y, rel_tol=tolerance, abs_tol=1e-9)
