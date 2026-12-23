"""Compares single-pass reasoning with every form of recursion the engine offers, on the same problems.

A  single      one attempt
B  multi_pass  the model rereads and rewrites its own solution
C  recursive   criticism, improvement and verification of one line of reasoning
D  parallel    three strategies side by side with verification, no recursion
E  full        everything, with the policies learned from the training problems
V  vote        a control: several samples of A and a majority vote, which costs about as much as recursion

All systems have the same model, problems and limits, and they share the first attempt. The right answers are only used
here, after a run has ended.
"""

from __future__ import annotations

import asyncio
import json
import platform
import re
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..core.answers import AnswerKind, answer_key, extract_answer, extract_code, same_answer
from ..core.cognitive_state import Candidate, RunContext, Verdict
from ..core.config import BudgetSettings, Settings
from ..core.problem_representation import ProblemRepresenter
from ..core.reasoning_engine import ReasoningEngine
from ..core.recursive_controller import Hypothesis, Memory, Profile, Recall, RecursiveEngine, RunRecord, observations_from
from ..hypotheses.strategies import first_choice
from ..infrastructure.generation_cache import GenerationCache
from ..infrastructure.model_adapter import GenerationRequest
from ..infrastructure.sandbox import Sandbox
from ..infrastructure.task_scheduler import Services, build_scheduler
from ..memory.reasoning_memory import ReasoningMemory
from ..meta.compute_allocator import ComputeAllocator
from ..meta.strategy_selector import StrategySelector
from ..verification.logical_verifier import question
from .calibration import CorrectnessModel
from .tasks import Task, build, is_held_out

SYSTEMS = ["single", "multi_pass", "vote", "recursive", "parallel", "full"]
LETTERS = {"single": "A", "multi_pass": "B", "vote": "V", "recursive": "C", "parallel": "D", "full": "E"}
_BARE = {"representation": False, "hypotheses": False, "decomposition": False, "memory": False}

REVIEW = (
    "You are given a problem and the solution you wrote for it. Read the solution again step by step and look for mistakes. "
    "Then write the complete solution once more, corrected where needed."
)
HOW_SURE = "How likely is it that the proposed answer is correct? Reply with a percentage only, such as 35%."
CONFIDENCE = (
    "You estimate whether answers to problems are correct. You do not solve the problem and do not repeat the answer. "
    "Reply with a percentage from 0% (certainly wrong) to 100% (certainly right) and nothing else."
)


class Step(BaseModel):
    """The answer a system would have given if it had been stopped after this cycle."""

    index: int
    right: bool
    answered: bool
    confidence: float | None = None
    quality: float | None = None
    # Everything spent up to here, including what came before the first cycle.
    tokens: int = 0


class Change(BaseModel):
    """One attempt to improve a solution, whether or not it was kept."""

    cycle: int
    strategy: str
    right_before: bool
    right_after: bool
    accepted: bool
    quality_before: float
    quality_after: float
    tokens: int = 0


class Attempt(BaseModel):
    """What one candidate was worth. `evidence` is what the engine knew about it."""

    strategy: str
    method: str
    cycle: int
    answer: str | None
    right: bool
    verdict: Verdict
    confidence: float
    evidence: dict[str, float] = Field(default_factory=dict)
    tokens: int = 0


class Row(BaseModel):
    """One problem solved by one system."""

    task: str
    family: str
    domain: str
    held_out: bool
    system: str
    answer: str | None
    truth: str
    right: bool
    confidence: float | None = None
    # Accepted by GENII-VERIFIER. None for the systems that have no verifier.
    accepted: bool | None = None
    stop: str | None = None
    tokens: int = 0
    completion_tokens: int = 0
    model_calls: int = 0
    tool_runs: int = 0
    # Time in the model, added up. Taken from the calls as they were first made.
    model_seconds: float = 0
    steps: list[Step] = Field(default_factory=list)
    changes: list[Change] = Field(default_factory=list)
    attempts: list[Attempt] = Field(default_factory=list)
    error: str | None = None


class ReadOnlyMemory:
    """Test problems may use what training left in memory. They add nothing, so their order does not matter."""

    def __init__(self, memory: Memory) -> None:
        self.memory = memory

    async def recall(self, state: Any) -> Recall:
        return await self.memory.recall(state)

    async def store(self, record: RunRecord) -> None:
        return None

    async def close(self) -> None:
        await self.memory.close()


def profile_of(system: str, cycles: int, strategies: list[str] | None = None) -> Profile:
    match system:
        case "single":
            return Profile(name="single", **_BARE, strategies=["first"], max_iterations=0, alternatives=False, verification=False)
        case "recursive":
            return Profile(name="recursive", **_BARE, strategies=["first"], max_iterations=cycles, alternatives=False)
        case "parallel":
            return Profile(name="parallel", **_BARE, strategies=strategies, max_iterations=0, alternatives=False)
        case "full":
            return Profile(name="full", max_iterations=cycles)
        case _:
            raise ValueError(f"{system} is not a profile of the engine")


class Benchmark:
    def __init__(
        self, settings: Settings, folder: Path, *, cycles: int = 3, max_tokens: int = 14_000, samples: int = 4,
        parallel: int = 12, services: Services | None = None, report: Callable[[str], None] = print,
    ) -> None:  # fmt: skip
        self.folder = folder
        self.cycles = cycles
        self.samples = samples
        self.parallel = parallel
        self.report = report
        # Problems share the machine, so a clock would punish the ones that wait. Tokens and calls are the limit.
        self.budget = BudgetSettings(max_tokens=max_tokens, max_model_calls=40, max_seconds=86_400, max_tool_runs=200)
        self.settings = settings.model_copy(deep=True)
        self.settings.state_dir = str(folder / "state")
        self.settings.memory.url = f"sqlite:///{folder / 'cache' / 'memory.db'}"
        self.settings.meta.exploration = 0.0
        for model in (self.settings.models.generator, self.settings.models.critic, self.settings.models.verifier):
            if model:
                model.timeout_seconds = 86_400  # many calls wait for their turn at the server
        self.services = services or Services.from_settings(self.settings)
        self.scheduler = build_scheduler(self.settings, self.services)
        self.cache = GenerationCache(folder / "cache" / "generations.jsonl")
        self.reasoning = ReasoningEngine(self.settings.recursion.max_answer_tokens)
        self.representer = ProblemRepresenter()
        self.sandbox: Sandbox = self.services.sandbox
        self._scores: dict[tuple[str, str | None], bool] = {}
        (folder / "cache" / "records").mkdir(parents=True, exist_ok=True)

    # The engine, untrained or with what training left behind

    def engine(self, trained: bool, memory: Memory | None) -> RecursiveEngine:
        state = self.settings.state_path
        return RecursiveEngine(
            self.settings, services=self.services, scheduler=self.scheduler, memory=memory, cache=self.cache,
            correctness=CorrectnessModel.load(state) if trained else CorrectnessModel.default(),
            selector=StrategySelector.load(state, min_observations=self.settings.meta.min_observations) if trained else StrategySelector(),
            allocator=ComputeAllocator.load(state) if trained else ComputeAllocator(),
        )  # fmt: skip

    # Scoring

    async def is_right(self, task: Task, answer: str | None) -> bool:
        key = task.id, answer
        if key not in self._scores:
            self._scores[key] = await task.is_right(answer, self.sandbox)
        return self._scores[key]

    # Running

    async def run(self, split: str, tasks: list[Task], systems: list[str], *, trained: bool) -> list[Row]:
        """Every system on every task. What an earlier, interrupted run finished is not repeated."""
        path = self.folder / f"{split}.jsonl"
        rows = read_rows(path)
        done = {(r.task, r.system) for r in rows}
        todo = [(t, s) for t in interleave(tasks) for s in systems if (t.id, s) not in done]
        memory: Memory = ReasoningMemory(self.settings.memory)
        engine = self.engine(trained, ReadOnlyMemory(memory) if split == "test" else memory)
        gate, started = asyncio.Semaphore(self.parallel), time.monotonic()
        failures: list[str] = []

        async def one(task: Task, system: str) -> None:
            async with gate:
                row = await self._solve(engine, task, system)
            if row.error:
                # A server that failed is not a wrong answer. The problem is left open and tried again next time.
                failures.append(row.error)
                self.report(f"failed  {LETTERS[system]}  {task.id}: {row.error.strip().splitlines()[0][:200]}")
                return
            rows.append(row)
            with path.open("a", encoding="utf-8") as file:
                file.write(row.model_dump_json() + "\n")
            left = len(todo) - (len(rows) - len(done))
            mark = "right" if row.right else "wrong"
            self.report(f"{time.monotonic() - started:6.0f}s  {LETTERS[system]}  {mark}  {row.tokens:6d} tokens  {task.id}  ({left} left)")

        await asyncio.gather(*(one(t, s) for t, s in todo))
        await memory.close()
        if failures:
            raise RuntimeError(f"{len(failures)} runs failed. Start the benchmark again to repeat only those")
        order = {t.id: i for i, t in enumerate(tasks)}
        return sorted((r for r in rows if r.task in order), key=lambda r: (order[r.task], SYSTEMS.index(r.system)))

    async def _solve(self, engine: RecursiveEngine, task: Task, system: str) -> Row:
        base = {
            "task": task.id, "family": task.family, "domain": task.domain.value, "held_out": is_held_out(task), "system": system,
            "truth": task.truth,
        }  # fmt: skip
        if system in ("multi_pass", "vote", "single"):
            return await self._without_engine(engine, task, system, base)
        strategies = None
        if system == "parallel":
            fixed = StrategySelector(learned=False)
            strategies = [s.name for s in fixed.choose(self.representer.read(task.problem), self.settings.recursion.max_branches)]
        record = await engine.solve(task.problem, profile=profile_of(system, self.cycles, strategies), budget=self.budget)
        name = f"{task.id}__{system}".replace("/", "_")
        (self.folder / "cache" / "records" / f"{name}.json").write_text(record.model_dump_json())
        return await self._row(task, record, base)

    async def _row(self, task: Task, record: RunRecord, base: dict[str, Any]) -> Row:
        node = record.root
        by_id = {c.id: c for c in node.candidates}
        right = {c.id: await self.is_right(task, c.answer) for c in node.candidates}
        spent = record.usage.tokens - sum(c.tokens for c in node.cycles)
        steps = []
        for cycle in node.cycles:
            spent += cycle.tokens
            best = by_id.get(cycle.best_id or "")
            steps.append(
                Step(
                    index=cycle.index, right=right[best.id] if best else False, answered=bool(best and best.answer),
                    confidence=node.quality[best.id].accuracy if best else None, quality=cycle.quality, tokens=spent,
                )
            )  # fmt: skip
        changes, attempts = [], []
        for step in node.iterations:
            candidate = by_id[step.candidate_id]
            attempts.append(
                Attempt(
                    strategy=candidate.strategy, method=candidate.method, cycle=step.index, answer=candidate.answer,
                    right=right[candidate.id], verdict=step.report.verdict, confidence=node.quality[candidate.id].accuracy,
                    evidence=node.quality[candidate.id].evidence, tokens=step.tokens,
                )
            )  # fmt: skip
            if step.base_id:
                changes.append(
                    Change(
                        cycle=step.index, strategy=candidate.strategy, right_before=right[step.base_id], right_after=right[candidate.id],
                        accepted=step.accepted, quality_before=step.quality.total - (step.delta or 0), quality_after=step.quality.total,
                        tokens=step.tokens,
                    )
                )  # fmt: skip
        answer = record.synthesis.answer if record.synthesis else None
        return Row(
            **base, answer=answer, right=await self.is_right(task, answer),
            confidence=record.synthesis.confidence if record.synthesis else None,
            accepted=bool(record.synthesis and record.synthesis.verdict is Verdict.ACCEPTED), stop=record.stop,
            tokens=record.usage.tokens, completion_tokens=record.usage.completion_tokens, model_calls=record.usage.model_calls,
            tool_runs=record.usage.tool_runs, model_seconds=round(record.usage.model_seconds, 2), steps=steps, changes=changes,
            attempts=attempts, error=record.detail if record.status == "failed" else None,
        )  # fmt: skip

    async def _without_engine(self, engine: RecursiveEngine, task: Task, system: str, base: dict[str, Any]) -> Row:
        """A, B and the vote only need the model, not the engine."""
        state = self.representer.read(task.problem)
        strategy = first_choice(state)
        context = RunContext(self.scheduler, self.services.models, self.budget, cache=self.cache)
        hypothesis = Hypothesis(strategy=strategy.name, proposed_solution=strategy.summary)

        async def attempt(seed: int = 0, temperature: float = 0.0) -> Candidate:
            return await self.reasoning.execute(hypothesis, state, context, "root", f"b{seed}", temperature=temperature, seed=seed)

        first = await attempt()
        answers, steps, changes = [first.answer], [], []

        async def note(index: int) -> None:
            steps.append(
                Step(
                    index=index, right=await self.is_right(task, answers[-1]), answered=answers[-1] is not None, tokens=context.usage.tokens
                )
            )

        await note(0)
        answer = first.answer
        if system == "multi_pass":
            text = first.reasoning
            for index in range(1, self.cycles + 1):
                user = f"{question(state)}\n\nYour solution:\n{text}"
                request = GenerationRequest.ask(f"{REVIEW}\n{strategy.instruction}", user, max_tokens=self.reasoning.max_answer_tokens)
                reply = await context.generate("generator", "review", request, "root")
                revised = extract_code(reply.text) if state.answer_kind is AnswerKind.CODE else extract_answer(reply.text)
                # A reply without an answer does not replace one that has it.
                text, answer = (reply.text, revised) if revised is not None else (text, answer)
                answers.append(answer)
                await note(index)
                changes.append(
                    Change(
                        cycle=index, strategy=strategy.name, right_before=steps[-2].right, right_after=steps[-1].right, accepted=True,
                        quality_before=0, quality_after=0, tokens=reply.tokens,
                    )
                )  # fmt: skip
                if len(answers) >= 3 and answers[-1] == answers[-2] == answers[-3]:
                    break
        elif system == "vote" and state.answer_kind is not AnswerKind.CODE:
            # Two programs are never the same text, so there is nothing to count for them. The first one stands.
            drawn = await asyncio.gather(*(attempt(seed, 0.8) for seed in range(1, self.samples + 1)))
            groups: list[list[str]] = []
            for given in (c.answer for c in [first, *drawn]):
                if given is None or answer_key(given, state.answer_kind, state.choices) is None:
                    continue
                for group in groups:
                    if same_answer(group[0], given, state.answer_kind, state.tolerance, state.choices):
                        group.append(given)
                        break
                else:
                    groups.append([given])
            answer = max(groups, key=len)[0] if groups else None
            answers.append(answer)
            await note(1)
            stated = max(map(len, groups)) / (self.samples + 1) if groups else 0.0
        usage = context.usage.model_copy(deep=True)
        if system == "vote" and state.answer_kind is not AnswerKind.CODE:
            confidence: float | None = stated
        else:
            confidence = await self._stated_confidence(context, question(state), answer)
        for step in steps[-1:]:
            step.confidence = confidence
        return Row(
            **base, answer=answer, right=await self.is_right(task, answer), confidence=confidence, tokens=usage.tokens,
            completion_tokens=usage.completion_tokens, model_calls=usage.model_calls, model_seconds=round(usage.model_seconds, 2),
            steps=steps, changes=changes,
        )  # fmt: skip

    async def _stated_confidence(self, context: RunContext, asked: str, answer: str | None) -> float | None:
        """What the model says when asked how sure it is. The only confidence a system without checks has. Not charged."""
        if answer is None:
            return 0.0
        request = GenerationRequest.ask(CONFIDENCE, f"{asked}\n\nProposed answer: {answer}\n\n{HOW_SURE}", max_tokens=8)
        reply = await context.generate("generator", "confidence", request, "root")
        # Only a percentage counts. A model that repeats its answer instead has not said how sure it is.
        found = re.search(r"(\d{1,3})(?:\.\d+)?\s*%", reply.text)
        return min(100, int(found[1])) / 100 if found else None

    # Learning from the training problems

    def learn(self, rows: list[Row], tasks: list[Task]) -> dict[str, Any]:
        """Fit the confidence, the choice of strategies and the value of cycles. Uses training problems only."""
        state = self.settings.state_path
        attempts = [(a, r) for r in rows for a in r.attempts if a.evidence]
        model = CorrectnessModel.fitted(
            [a.evidence for a, _ in attempts], [a.right for a, _ in attempts],
            f"fitted to {len(attempts)} solutions of {len({r.task for r in rows})} training problems",
        )  # fmt: skip
        model.save(state)
        selector, allocator = StrategySelector(), ComputeAllocator()
        by_task = {t.id: t for t in tasks}
        for row in rows:
            record = self.record_of(row)
            if record is None:
                continue
            given = {(a.strategy, a.answer): a.right for a in row.attempts}

            def right(c: Candidate, given: dict[Any, bool] = given) -> bool | None:
                return given.get((c.strategy, c.answer))

            root_only = record.model_copy(update={"nodes": {record.root_id: record.root}})
            for observation in observations_from(root_only, right, "ground_truth"):
                selector.observe(observation)
            for change in row.changes:
                after = change.right_after if change.accepted else change.right_before
                allocator.record(by_task[row.task].domain.value, change.cycle, change.right_before, after)
        selector.save(state)
        allocator.save(state)
        return {"solutions": len(attempts), "strategies": selector.summary(), "correctness": model.model_dump()}

    def record_of(self, row: Row) -> RunRecord | None:
        path = self.folder / "cache" / "records" / f"{row.task}__{row.system}.json".replace("/", "_")
        return RunRecord.model_validate_json(path.read_text()) if path.exists() else None

    # Latency

    async def latency(self, tasks: list[Task], systems: list[str]) -> list[dict[str, Any]]:
        """Wall-clock time with nothing else running and nothing remembered. Slow, so only for a few problems."""
        rows: list[dict[str, Any]] = []
        kept = self.cache
        try:
            for task in tasks:
                for system in systems:
                    self.cache = GenerationCache()
                    engine = self.engine(True, None)
                    started = time.monotonic()
                    await self._solve_plain(engine, task, system)
                    rows.append({"task": task.id, "system": system, "seconds": round(time.monotonic() - started, 2)})
                    self.report(f"latency  {LETTERS[system]}  {rows[-1]['seconds']:7.1f}s  {task.id}")
        finally:
            self.cache = kept
        (self.folder / "latency.json").write_text(json.dumps(rows, indent=1) + "\n")
        return rows

    async def _solve_plain(self, engine: RecursiveEngine, task: Task, system: str) -> None:
        if system in ("single", "multi_pass", "vote"):
            await self._without_engine(engine, task, system, dict.fromkeys(("task", "family", "domain", "truth"), "") | {
                "held_out": False, "system": system})  # fmt: skip
            return
        fixed = StrategySelector(learned=False)
        names = [s.name for s in fixed.choose(self.representer.read(task.problem), self.settings.recursion.max_branches)]
        await engine.solve(task.problem, profile=profile_of(system, self.cycles, names), budget=self.budget)

    async def close(self) -> None:
        await self.scheduler.close()
        await self.services.close()


def interleave(tasks: list[Task]) -> list[Task]:
    """One task of each domain in turn, so that an interrupted benchmark is still balanced."""
    groups: dict[str, list[Task]] = {}
    for task in tasks:
        groups.setdefault(task.domain.value, []).append(task)
    longest = max(map(len, groups.values()), default=0)
    return [g[i] for i in range(longest) for g in groups.values() if i < len(g)]


def read_rows(path: Path) -> list[Row]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(Row.model_validate_json(line))
        except ValueError:
            continue  # cut short when an earlier run was stopped
    return rows


async def run_benchmark(
    settings: Settings, folder: Path, *, train: int = 7, test: int = 10, systems: list[str] | None = None, seed: int = 2026,
    cycles: int = 3, max_tokens: int = 14_000, parallel: int = 12, latency: int = 0, report: Callable[[str], None] = print,
) -> Path:  # fmt: skip
    """Train, learn, test, and write the tables. `train` and `test` are numbers of problems per domain."""
    from .performance_metrics import write_tables

    folder.mkdir(parents=True, exist_ok=True)
    benchmark = Benchmark(settings, folder, cycles=cycles, max_tokens=max_tokens, parallel=parallel, report=report)
    chosen = systems or SYSTEMS
    try:
        if await benchmark.sandbox.backend() == "none":
            raise RuntimeError(f"Programs cannot be scored without a sandbox: {benchmark.sandbox.reason}")
        meta = {
            "models": {role: benchmark.services.models.get(role).identity for role in ("generator", "critic", "verifier")},
            "train_per_domain": train, "test_per_domain": test, "systems": chosen, "seed": seed, "cycles": cycles,
            "budget": benchmark.budget.model_dump(), "samples": benchmark.samples, "machine": f"{platform.machine()}, {platform.system()}",
            "started": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()) + " UTC",
        }  # fmt: skip
        (folder / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
        if train:
            tasks = build("train", train, seed)
            rows = await benchmark.run("train", tasks, ["full"], trained=False)
            learned = benchmark.learn(rows, tasks)
            (folder / "learned.json").write_text(json.dumps(learned, indent=1) + "\n")
            report(f"learned from {learned['solutions']} solutions")
        tasks = build("test", test, seed)
        rows = await benchmark.run("test", tasks, chosen, trained=train > 0)
        if latency:
            await benchmark.latency([t for t in interleave(tasks)][: 4 * latency], chosen)
    finally:
        await benchmark.close()
    counts = Counter(r.system for r in rows)
    report("finished: " + ", ".join(f"{LETTERS[s]} {counts[s]}" for s in chosen))
    return write_tables(folder)
