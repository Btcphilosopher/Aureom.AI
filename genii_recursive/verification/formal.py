"""A small formal language, and the solver that decides what follows from a model written in it.

A formal model says what a problem states, not how to solve it. Statements are Python-like expressions. They are never
evaluated as Python: the syntax tree is translated node by node into SymPy, or into closures over finite domains, and
anything outside the whitelist is an error. Solving can still take unbounded time, so it runs through `jobs.py`, in a
process that can be killed.
"""

from __future__ import annotations

import ast
import itertools
import math
import operator
import re
from collections.abc import Callable, Iterator
from typing import Any, Literal

import sympy as sp
from pydantic import BaseModel, Field

MAX_NODES = 400
MAX_ASSIGNMENTS = 2_000_000


class FormalError(ValueError):
    """The model is not well formed, or uses something outside the language."""


class Symbol(BaseModel):
    name: str = Field(max_length=40)
    # `values` lists what the symbol can be. Without it the symbol is a number.
    domain: Literal["real", "positive", "integer", "nonnegative_integer"] = "real"
    values: list[str | int] | None = Field(default=None, max_length=200)
    meaning: str = ""


class FormalModel(BaseModel):
    symbols: list[Symbol] = Field(default_factory=list, max_length=24)
    statements: list[str] = Field(default_factory=list, max_length=60)
    target: str = ""

    @property
    def finite(self) -> bool:
        return bool(self.symbols) and all(s.values for s in self.symbols)


class FormalResult(BaseModel):
    status: Literal["unique", "several", "none", "unsupported"]
    values: list[str] = Field(default_factory=list)
    detail: str = ""


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def normalise(expression: str) -> str:
    """Accept how people write mathematics: `^`, `=`, `×`, `2x`, `and`."""
    text = expression.strip().strip("$").replace("−", "-").replace("×", "*").replace("·", "*").replace("÷", "/")
    text = text.replace("^", "**").replace("≤", "<=").replace("≥", ">=").replace("≠", "!=").replace("π", "pi")
    text = text.replace("&&", " and ").replace("||", " or ").replace("√", "sqrt")
    text = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", text)
    text = re.sub(r"(?<![<>=!:])=(?!=)", "==", text)
    text = re.sub(r"\)\s*(?=[\w(])(?!\s*(?:and|or|not|in|if)\b)", ")*", text)
    return re.sub(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?=[A-Za-z(])(?![eE][-+]?\d)", r"\1*", text)


def _parse(expression: str) -> ast.expr:
    text = normalise(expression)
    if len(text) > 600:
        raise FormalError("the expression is too long")
    try:
        tree = ast.parse(text, mode="eval")
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        raise FormalError(f"cannot read {expression!r}") from error
    if sum(1 for _ in ast.walk(tree)) > MAX_NODES:
        raise FormalError("the expression is too large")
    return tree.body


def names_in(expression: str) -> set[str]:
    called = set()
    names = set()
    for node in ast.walk(_parse(expression)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            called.add(node.func.id)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return names - called - set(_CONSTANTS)


# SymPy

_CONSTANTS: dict[str, Any] = {"pi": sp.pi, "e": sp.E, "E": sp.E}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "sqrt": sp.sqrt, "abs": sp.Abs, "exp": sp.exp, "log": sp.log, "ln": sp.log, "sin": sp.sin, "cos": sp.cos,
    "tan": sp.tan, "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "floor": sp.floor, "ceil": sp.ceiling,
    "factorial": sp.factorial, "gcd": sp.gcd, "lcm": sp.lcm, "min": sp.Min, "max": sp.Max, "binomial": sp.binomial,
    "log10": lambda x: sp.log(x, 10), "log2": lambda x: sp.log(x, 2),
}  # fmt: skip
_BINARY: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: lambda a, b: sp.floor(a / b), ast.Mod: sp.Mod,
}  # fmt: skip
_COMPARE: dict[type, Callable[[Any, Any], Any]] = {
    ast.Eq: sp.Eq, ast.NotEq: sp.Ne, ast.Lt: sp.Lt, ast.LtE: sp.Le, ast.Gt: sp.Gt, ast.GtE: sp.Ge,
}  # fmt: skip


def to_sympy(expression: str, symbols: dict[str, sp.Symbol] | None = None) -> Any:
    """Translate an expression. With `symbols`, an unknown name is an error. Without, it becomes a symbol."""
    known = dict(symbols) if symbols is not None else None
    return _sympy(_parse(expression), known)


def _sympy(node: ast.expr, symbols: dict[str, sp.Symbol] | None) -> Any:
    match node:
        case ast.Constant(value=bool()):
            return sp.true if node.value else sp.false
        case ast.Constant(value=int()):
            return sp.Integer(node.value)
        case ast.Constant(value=float()):
            return sp.Rational(repr(node.value))
        case ast.Name(id=name):
            if symbols is not None and name in symbols:
                return symbols[name]
            if name in _CONSTANTS:
                return _CONSTANTS[name]
            if symbols is not None:
                raise FormalError(f"{name} is not declared")
            return sp.Symbol(name)
        case ast.UnaryOp(op=ast.USub()):
            return -_sympy(node.operand, symbols)
        case ast.UnaryOp(op=ast.UAdd()):
            return _sympy(node.operand, symbols)
        case ast.UnaryOp(op=ast.Not()):
            return sp.Not(_sympy(node.operand, symbols))
        case ast.BinOp(op=ast.Pow()):
            base, power = _sympy(node.left, symbols), _sympy(node.right, symbols)
            if getattr(power, "is_number", False) and abs(power) > 1000:
                raise FormalError("the exponent is too large")
            return base**power
        case ast.BinOp() if type(node.op) in _BINARY:
            return _BINARY[type(node.op)](_sympy(node.left, symbols), _sympy(node.right, symbols))
        case ast.BoolOp():
            parts = [_sympy(v, symbols) for v in node.values]
            return sp.And(*parts) if isinstance(node.op, ast.And) else sp.Or(*parts)
        case ast.Compare() if all(type(op) in _COMPARE for op in node.ops):
            operands = [_sympy(v, symbols) for v in [node.left, *node.comparators]]
            pairs = zip(node.ops, itertools.pairwise(operands), strict=True)
            return sp.And(*[_COMPARE[type(op)](a, b) for op, (a, b) in pairs])
        case ast.Call(func=ast.Name(id=name), keywords=[]) if name in _FUNCTIONS:
            arguments = [_sympy(a, symbols) for a in node.args]
            if name == "factorial" and arguments and getattr(arguments[0], "is_number", False) and arguments[0] > 2000:
                raise FormalError("the factorial is too large")
            try:
                return _FUNCTIONS[name](*arguments)
            except TypeError as error:
                raise FormalError(f"{name} has the wrong number of arguments") from error
    raise FormalError(f"{ast.unparse(node)} is not part of the language")


def evaluate(expression: str) -> float | None:
    """The value of an arithmetic expression without unknowns. None if it is not one."""
    try:
        value = _arithmetic(_parse(expression))
    except (FormalError, ArithmeticError, ValueError, RecursionError):
        return None
    return value if isinstance(value, (int, float)) and math.isfinite(value) else None


_FLOAT_FUNCTIONS: dict[str, Callable[..., float]] = {
    "sqrt": math.sqrt, "abs": abs, "exp": math.exp, "ln": math.log, "log": math.log10, "sin": math.sin,
    "cos": math.cos, "tan": math.tan, "floor": math.floor, "ceil": math.ceil, "min": min, "max": max,
}  # fmt: skip
_ARITHMETIC: dict[type, Callable[[Any, Any], Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
}  # fmt: skip


def _arithmetic(node: ast.expr) -> float:
    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            return float(value) if abs(value) > 1e15 else value
        case ast.Name(id="pi"):
            return math.pi
        case ast.Name(id="e"):
            return math.e
        case ast.UnaryOp(op=ast.USub()):
            return -_arithmetic(node.operand)
        case ast.UnaryOp(op=ast.UAdd()):
            return _arithmetic(node.operand)
        case ast.BinOp(op=ast.Pow()):
            base, power = _arithmetic(node.left), _arithmetic(node.right)
            if abs(power) > 400:
                raise FormalError("the exponent is too large")
            value = float(base) ** power if abs(power) > 20 else base**power
            if isinstance(value, complex):
                raise FormalError("not a real number")
            return value
        case ast.BinOp() if type(node.op) in _ARITHMETIC:
            return _ARITHMETIC[type(node.op)](_arithmetic(node.left), _arithmetic(node.right))
        case ast.Call(func=ast.Name(id=name), keywords=[]) if name in _FLOAT_FUNCTIONS:
            return _FLOAT_FUNCTIONS[name](*[_arithmetic(a) for a in node.args])
    raise FormalError("not arithmetic")


# Finite domains

Assignment = dict[str, Any]


def _closure(node: ast.expr, names: set[str], literals: set[str]) -> Callable[[Assignment], Any]:
    """Compile an expression to a function of an assignment, over the same whitelist."""
    match node:
        case ast.Constant(value=int() | float() | str() | bool()):
            constant = node.value
            return lambda _: constant
        case ast.Name(id=name):
            if name in names:
                return lambda a: a[name]
            if name in literals:
                return lambda _: name
            if name in ("true", "false"):
                return lambda _: name == "true"
            raise FormalError(f"{name} is not declared")
        case ast.UnaryOp():
            inner = _closure(node.operand, names, literals)
            if isinstance(node.op, ast.Not):
                return lambda a: not inner(a)
            if isinstance(node.op, ast.USub):
                return lambda a: -inner(a)
        case ast.BinOp() if type(node.op) in _ARITHMETIC:
            left, right = _closure(node.left, names, literals), _closure(node.right, names, literals)
            apply = _ARITHMETIC[type(node.op)]
            return lambda a: apply(left(a), right(a))
        case ast.BoolOp():
            parts = [_closure(v, names, literals) for v in node.values]
            if isinstance(node.op, ast.And):
                return lambda a: all(p(a) for p in parts)
            return lambda a: any(p(a) for p in parts)
        case ast.Compare():
            operands = [_closure(v, names, literals) for v in [node.left, *node.comparators]]
            checks = [_FINITE_COMPARE.get(type(op)) for op in node.ops]
            if None not in checks:
                pairs = list(zip(checks, itertools.pairwise(operands), strict=True))
                return lambda a: all(check(x(a), y(a)) for check, (x, y) in pairs)  # type: ignore[misc]
        case ast.List() | ast.Tuple():
            items = [_closure(v, names, literals) for v in node.elts]
            return lambda a: [item(a) for item in items]
        case ast.Call(func=ast.Name(id=name), keywords=[]) if name in _FINITE_FUNCTIONS:
            arguments = [_closure(v, names, literals) for v in node.args]
            function = _FINITE_FUNCTIONS[name]
            return lambda a: function(*[argument(a) for argument in arguments])
    raise FormalError(f"{ast.unparse(node)} is not part of the language")


_FINITE_COMPARE: dict[type, Callable[[Any, Any], bool]] = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
    ast.GtE: operator.ge, ast.In: lambda x, xs: x in xs, ast.NotIn: lambda x, xs: x not in xs,
}  # fmt: skip


def _all_different(*values: Any) -> bool:
    items = values[0] if len(values) == 1 and isinstance(values[0], list) else values
    return len(set(items)) == len(items)


_FINITE_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "abs": abs, "min": min, "max": max, "all_different": _all_different,
    "implies": lambda p, q: (not p) or bool(q), "iff": lambda p, q: bool(p) == bool(q),
    "count": lambda *xs: sum(1 for x in xs if x), "xor": lambda p, q: bool(p) != bool(q),
}  # fmt: skip


def _finite_names(node: ast.expr, names: set[str]) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and n.id in names}


def assignments(model: FormalModel) -> Iterator[Assignment]:
    """Every assignment that satisfies all statements, by backtracking in declaration order."""
    order = [s.name for s in model.symbols]
    names = set(order)
    domains = {s.name: [_literal(v) for v in s.values or []] for s in model.symbols}
    literals = {v for values in domains.values() for v in values if isinstance(v, str)}
    size = math.prod(len(d) for d in domains.values())
    if size > MAX_ASSIGNMENTS * 1000:
        raise FormalError("there are too many combinations")
    ready: dict[int, list[Callable[[Assignment], Any]]] = {}
    for statement in model.statements:
        node = _parse(statement)
        used = _finite_names(node, names)
        last = max((order.index(n) for n in used), default=-1)
        ready.setdefault(last, []).append(_closure(node, names, literals))
    if not all(check({}) for check in ready.get(-1, [])):
        return
    visited = 0

    def search(depth: int, current: Assignment) -> Iterator[Assignment]:
        nonlocal visited
        if depth == len(order):
            yield dict(current)
            return
        for value in domains[order[depth]]:
            visited += 1
            if visited > MAX_ASSIGNMENTS:
                raise FormalError("there are too many combinations")
            current[order[depth]] = value
            if all(check(current) for check in ready.get(depth, [])):
                yield from search(depth + 1, current)
        current.pop(order[depth], None)

    yield from search(0, {})


def _literal(value: str | int) -> Any:
    if isinstance(value, str) and value.lower() in ("true", "false"):
        return value.lower() == "true"
    if isinstance(value, str) and re.fullmatch(r"-?\d+", value.strip()):
        return int(value)
    return value


# Solving

_DOMAINS: dict[str, dict[str, bool]] = {
    "real": {"real": True}, "positive": {"positive": True}, "integer": {"integer": True},
    "nonnegative_integer": {"integer": True, "nonnegative": True},
}  # fmt: skip


def _declare(model: FormalModel) -> None:
    seen = set()
    for symbol in model.symbols:
        if not _IDENTIFIER.match(symbol.name):
            raise FormalError(f"{symbol.name!r} is not a usable name")
        if symbol.name in seen:
            raise FormalError(f"{symbol.name} is declared twice")
        seen.add(symbol.name)


def solve(model: FormalModel) -> FormalResult:
    """What the target must be, given the statements: one value, several, or none at all."""
    try:
        _declare(model)
        if not model.target.strip():
            raise FormalError("the model names no target")
        return _solve_finite(model) if model.finite else _solve_equations(model)
    except FormalError as error:
        return FormalResult(status="unsupported", detail=str(error))
    except (TypeError, ValueError, NotImplementedError, ArithmeticError, RecursionError, AttributeError) as error:
        return FormalResult(status="unsupported", detail=f"the solver could not decide: {str(error)[:200]}")


def _solve_finite(model: FormalModel) -> FormalResult:
    names = {s.name for s in model.symbols}
    literals = {v for s in model.symbols for v in map(_literal, s.values or []) if isinstance(v, str)}
    target = _closure(_parse(model.target), names, literals)
    found: list[Any] = []
    for assignment in assignments(model):
        value = target(assignment)
        if value not in found:
            found.append(value)
        if len(found) > 20:
            break
    values = [_text(v) for v in found]
    if not values:
        return FormalResult(status="none", detail="the statements contradict each other")
    return FormalResult(status="unique" if len(values) == 1 else "several", values=values)


def _text(value: Any) -> str:
    if isinstance(value, list):
        return ", ".join(_text(v) for v in value)
    return str(value).lower() if isinstance(value, bool) else str(value)


def _solve_equations(model: FormalModel) -> FormalResult:
    symbols = {s.name: sp.Symbol(s.name, **_DOMAINS[s.domain]) for s in model.symbols}
    target = to_sympy(model.target, symbols)
    equations: list[Any] = []
    conditions: list[Any] = []
    for statement in model.statements:
        translated = to_sympy(statement, symbols)
        if translated is sp.true:
            continue
        if translated is sp.false:
            return FormalResult(status="none", detail=f"{statement} is false")
        parts = translated.args if isinstance(translated, sp.And) else [translated]
        for part in parts:
            (equations if isinstance(part, sp.Equality) else conditions).append(part)
    unknown = sorted(set().union(target.free_symbols, *(q.free_symbols for q in equations)), key=str)
    if not target.free_symbols:
        return _as_result([target])
    if not equations:
        return FormalResult(status="unsupported", detail="the statements do not determine the target")
    goal = sp.Symbol("genii_target", real=True)
    solutions = sp.solve([*equations, sp.Eq(goal, target)], [goal, *unknown], dict=True)
    values = []
    for solution in solutions:
        value = solution.get(goal)
        if value is None:
            continue
        holds = [_holds(c, solution) for c in conditions]
        if any(h is False for h in holds):
            continue
        if value.free_symbols:
            return FormalResult(status="unsupported", detail="the statements do not determine the target")
        values.append(value)
    if not values:
        return FormalResult(status="none", detail="no value satisfies every statement")
    return _as_result(values)


def _holds(condition: Any, solution: dict) -> bool | None:
    value = condition.subs(solution)
    return True if value is sp.true else False if value is sp.false else None


def _as_result(values: list[Any]) -> FormalResult:
    texts: list[str] = []
    for value in values:
        number = sp.N(value, 15)
        if not number.is_real:
            continue
        text = str(value) if value.is_Integer else format(float(number), ".12g")
        if text not in texts:
            texts.append(text)
    if not texts:
        return FormalResult(status="none", detail="no real value satisfies every statement")
    return FormalResult(status="unique" if len(texts) == 1 else "several", values=texts)


def substitute(equations: list[str], name: str, value: float) -> list[tuple[str, bool]]:
    """Put a value into equations in one unknown, and say for each whether it holds."""
    results = []
    for equation in equations:
        tree = _parse(equation)
        if not isinstance(tree, ast.Compare) or len(tree.ops) != 1:
            continue
        symbols = {name: sp.Symbol(name, real=True)}
        left = _sympy(tree.left, symbols).subs(symbols[name], value)
        right = _sympy(tree.comparators[0], symbols).subs(symbols[name], value)
        scale = max(1.0, abs(float(sp.N(left))), abs(float(sp.N(right))))
        difference = float(sp.N(left - right))
        holds = {
            ast.Eq: abs(difference) <= 1e-3 * scale, ast.Lt: difference < 0, ast.LtE: difference <= 1e-9 * scale,
            ast.Gt: difference > 0, ast.GtE: difference >= -1e-9 * scale,
        }.get(type(tree.ops[0]))  # fmt: skip
        if holds is not None:
            results.append((equation, holds))
    return results
