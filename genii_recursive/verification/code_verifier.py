"""Checks of programs: the examples of the question, a second run in one interpreter, probing, and static analysis."""

from __future__ import annotations

import ast
import asyncio
import builtins
import hashlib
import importlib.util
import json
import math
import re
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

from ..core.cognitive_state import Candidate, Check, Outcome, RunContext
from ..core.problem_representation import ProblemState
from ..infrastructure.sandbox import CallReport

MAX_PROBES = 12


def same_value(got: str | None, expected: str) -> bool:
    """Whether a returned value equals an expected one. Both are Python literals; floats may differ slightly."""
    if got is None:
        return False
    try:
        return _equal(ast.literal_eval(got), ast.literal_eval(expected))
    except (ValueError, SyntaxError, MemoryError, RecursionError, TypeError):
        return got.strip() == expected.strip()


def _equal(a: object, b: object) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return a == b or math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-9)
        return False
    if isinstance(a, bool) != isinstance(b, bool):
        return False
    if isinstance(a, (list, tuple)) and type(a) is type(b):
        assert isinstance(b, (list, tuple))
        return len(a) == len(b) and all(_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_equal(a[k], b[k]) for k in a)
    return a == b


def static_problems(code: str, entry_point: str | None, arity: int | None) -> list[str]:
    """Faults that show without running the program."""
    try:
        tree = ast.parse(code)
    except (SyntaxError, ValueError, RecursionError) as error:
        return [f"the program is not valid Python: {error}"]
    problems = []
    functions = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if entry_point:
        function = functions.get(entry_point)
        if function is None:
            problems.append(f"there is no function called {entry_point}")
        else:
            a = function.args
            most, least = len(a.posonlyargs) + len(a.args), len(a.posonlyargs) + len(a.args) - len(a.defaults)
            if arity is not None and not a.vararg and not least <= arity <= most:
                problems.append(f"{entry_point} takes {most} arguments, the examples pass {arity}")
            if not any(isinstance(n, (ast.Return, ast.Yield, ast.YieldFrom)) for n in ast.walk(function)):
                problems.append(f"{entry_point} never returns a value")
    for name in functions.values():
        for default in [*name.args.defaults, *name.args.kw_defaults]:
            if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                problems.append(f"{name.name} has a mutable default argument, which is shared between calls")
    undefined = sorted(_undefined(tree))
    if undefined:
        problems.append(f"undefined names: {', '.join(undefined)}")
    return problems


def _undefined(tree: ast.Module) -> set[str]:
    """Names that are read but bound nowhere in the program. Scopes are ignored, so nothing is reported wrongly."""
    bound = set(dir(builtins)) | {"__name__", "__file__"}
    read = set()
    for node in ast.walk(tree):
        match node:
            case ast.Name(ctx=ast.Load()):
                read.add(node.id)
            case ast.Name():
                bound.add(node.id)
            case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef():
                bound.add(node.name)
            case ast.arg():
                bound.add(node.arg)
            case ast.alias():
                if node.name == "*":
                    return set()
                bound.add((node.asname or node.name).split(".")[0])
            case (
                ast.ExceptHandler(name=str() as name) | ast.MatchAs(name=str() as name)
                | ast.MatchStar(name=str() as name) | ast.MatchMapping(rest=str() as name)
            ):  # fmt: skip
                bound.add(name)
    return read - bound


def probes(calls: list[str], limit: int = MAX_PROBES) -> list[str]:
    """New calls made from the examples by changing one argument at a time: emptied, reversed, repeated, moved by one."""
    made: list[str] = []
    for call in calls:
        node = ast.parse(call, mode="eval").body
        if not isinstance(node, ast.Call):
            continue
        for i, argument in enumerate(node.args):
            try:
                value = ast.literal_eval(argument)
            except (ValueError, SyntaxError, TypeError):
                continue
            for changed in _changes(value):
                arguments = [ast.unparse(a) for a in node.args]
                arguments[i] = repr(changed)
                probe = f"{ast.unparse(node.func)}({', '.join(arguments)})"
                if probe not in made and probe not in calls:
                    made.append(probe)
    # Spread over the examples, not only the changes of the first.
    step = max(1, len(made) / limit)
    return [made[int(k * step)] for k in range(min(limit, len(made)))]


def _changes(value: object) -> Iterator[object]:
    match value:
        case bool():
            yield not value
        case int():
            yield from (value + 1, max(0, value - 1), value * 2)
        case float():
            yield from (value + 0.5, value * 2)
        case str() if value:
            yield from (value[::-1], value * 2, value[: len(value) // 2])
        case list() if value:
            yield from (value[::-1], value + value, value[:1], value[: len(value) // 2])
        case tuple() if value:
            yield value[::-1]


class CodeVerifier:
    async def checks(self, candidate: Candidate, state: ProblemState, context: RunContext) -> list[Check]:
        if not candidate.code:
            return []
        calls = [e.call for e in state.examples]
        arity = None
        if calls and isinstance(node := ast.parse(calls[0], mode="eval").body, ast.Call):
            arity = len(node.args) if not node.keywords else None
        found = static_problems(candidate.code, state.entry_point, arity)
        results = [
            Check(
                name="static_analysis", outcome=Outcome.FAIL if found else Outcome.PASS, basis="calculation",
                detail="; ".join(found) or "no faults found without running it",
            )
        ]  # fmt: skip
        typed, tests = await asyncio.gather(self._types(candidate.code), self._examples(candidate, state, context))
        return results + tests + ([typed] if typed else [])

    async def _examples(self, candidate: Candidate, state: ProblemState, context: RunContext) -> list[Check]:
        assert candidate.code
        calls = [e.call for e in state.examples]
        extra = probes(calls)
        if not calls:
            return []
        report = await context.call_code(candidate.code, calls + extra)
        if report.problem:
            outcome = Outcome.INCONCLUSIVE if report.unavailable else Outcome.FAIL
            return [Check(name="examples", outcome=outcome, conclusive=not report.unavailable, basis="problem",
                          detail=report.problem, total=len(calls))]  # fmt: skip
        self._sign(candidate, report)
        failed = []
        for example, result in zip(state.examples, report.results, strict=False):
            if not same_value(result.value, example.expected):
                got = f"raised {result.error}" if result.error else f"returned {result.value}"
                failed.append(f"{example.call} {got}, expected {example.expected}")
        checks = [
            Check(name="examples", outcome=Outcome.FAIL if failed else Outcome.PASS, conclusive=True, basis="problem",
                  detail="; ".join(failed[:4]) or f"all {len(calls)} examples of the question pass",
                  passed=len(calls) - len(failed), total=len(calls))
        ]  # fmt: skip
        crashed = [f"{r.call} raised {r.error}" for r in report.results[len(calls) :] if r.error]
        if extra:
            checks.append(
                Check(name="probing", outcome=Outcome.FAIL if crashed else Outcome.PASS, basis="calculation",
                      detail="; ".join(crashed[:3]) or f"{len(extra)} further inputs run without an error",
                      passed=len(extra) - len(crashed), total=len(extra))
            )  # fmt: skip
        checks.append(await self._integration(candidate, calls, report, context))
        return checks

    async def _integration(self, candidate: Candidate, calls: list[str], alone: CallReport, context: RunContext) -> Check:
        """The same calls twice in one interpreter must give what each gave on its own."""
        assert candidate.code
        together = await context.call_code(candidate.code, calls * 2, shared=True)
        apart = {r.call: (r.value, r.error) for r in alone.results}
        leaks = [r.call for r in together.results if apart.get(r.call) != (r.value, r.error)]
        if together.problem:
            return Check(name="integration", outcome=Outcome.INCONCLUSIVE, detail=together.problem)
        return Check(
            name="integration", outcome=Outcome.FAIL if leaks else Outcome.PASS, basis="calculation",
            detail=f"{leaks[0]} depends on earlier calls" if leaks else "results do not depend on earlier calls",
        )  # fmt: skip

    @staticmethod
    def _sign(candidate: Candidate, report: CallReport) -> None:
        """Programs that return the same everywhere they were tried are the same answer, however they are written."""
        behaviour = json.dumps([(r.call, r.value, bool(r.error)) for r in report.results])
        candidate.answer_key = "code:" + hashlib.sha256(behaviour.encode()).hexdigest()[:16]

    @staticmethod
    async def _types(code: str) -> Check | None:
        """mypy, if it is installed. It reads the program and does not run it."""
        if importlib.util.find_spec("mypy") is None:
            return None
        with tempfile.TemporaryDirectory(prefix="genii-types-") as folder:
            Path(folder, "candidate.py").write_text(code, encoding="utf-8", errors="replace")
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "mypy", "--config-file=", "--check-untyped-defs", "--ignore-missing-imports",
                "--no-error-summary", "--no-color-output", f"--cache-dir={Path(tempfile.gettempdir(), 'genii-mypy')}",
                "candidate.py", cwd=folder, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            )  # fmt: skip
            try:
                out, _ = await asyncio.wait_for(process.communicate(), 30)
            except TimeoutError:
                process.kill()
                await process.wait()
                return None
        wanted = r"\[(?:operator|index|union-attr|arg-type|call-arg|return-value|attr-defined|name-defined)\]"
        errors = [re.sub(r"^candidate\.py:", "line ", x) for x in out.decode().splitlines() if re.search(wanted, x)]
        return Check(
            name="types", outcome=Outcome.FAIL if errors else Outcome.PASS, basis="calculation",
            detail="; ".join(errors[:3]) or "the types are consistent",
        )  # fmt: skip
