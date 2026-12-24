"""The recursion itself. Runs the cycle on every node of a problem tree until a stopping rule ends it.

representation -> decomposition -> hypotheses -> reasoning -> criticism -> improvement -> verification -> quality
                                                                  ^                                          |
                                                                  +------------ another cycle ---------------+
"""

from __future__ import annotations

import asyncio
import time
import traceback
from collections.abc import Callable
from typing import Any, Literal, Protocol

from pydantic import BaseModel, Field

from ..critic.genii_critic import GeniiCritic
from ..decomposition.dependency_graph import DependencyGraph
from ..decomposition.problem_tree import Decomposer, NodeState, ProblemNode, ProblemTree
from ..decomposition.task_allocator import TaskAllocator
from ..evaluation.calibration import CorrectnessModel
from ..hypotheses.candidate_manager import CandidateManager
from ..hypotheses.generator import HypothesisGenerator
from ..hypotheses.hypothesis_ranker import HypothesisRanker
from ..hypotheses.strategies import STRATEGIES, first_choice
from ..infrastructure.events import Event, EventLog
from ..infrastructure.generation_cache import GenerationCache
from ..infrastructure.model_adapter import ModelRegistry
from ..infrastructure.task_scheduler import Services, TaskScheduler, build_scheduler
from ..meta.compute_allocator import ComputeAllocator
from ..meta.meta_reasoning import Finding, MetaReasoner, Plan
from ..meta.strategy_selector import Observation, StrategySelector
from ..optimisation.convergence_monitor import ConvergenceMonitor
from ..optimisation.genii_optimiser import GeniiOptimiser, resolve
from ..optimisation.quality import QualityEvaluator
from ..optimisation.recursive_improvement import judge
from ..verification.genii_verifier import GeniiVerifier
from ..verification.logical_verifier import IndependentReadings
from .cognitive_state import (
    Branch,
    BranchState,
    Candidate,
    Critique,
    Cycle,
    Hypothesis,
    Iteration,
    Quality,
    RunContext,
    RunStopped,
    Stop,
    Usage,
    Verdict,
    VerificationReport,
    new_id,
)
from .config import BudgetSettings, Settings
from .problem_representation import Problem, ProblemRepresenter, ProblemState
from .reasoning_engine import ReasoningEngine
from .synthesis import GeniiSynthesis, Synthesis

RunStatus = Literal["running", "finished", "cancelled", "failed"]


class Profile(BaseModel):
    """Which parts of the engine are switched on. The benchmark compares profiles; normal use has everything."""

    name: str = "full"
    representation: bool = True
    hypotheses: bool = True
    decomposition: bool = True
    # Whether earlier results may be used. A finished run is kept in memory either way.
    memory: bool = True
    # Fixed strategies instead of GENII-META's choice. `first` stands for what a single pass would use.
    strategies: list[str] | None = None
    max_branches: int | None = None
    max_iterations: int | None = None
    # Open further branches with other strategies when a line of reasoning is stuck.
    alternatives: bool = True
    critic_model: bool = True
    critic_rules: bool = True
    verification: bool = True


class Recall(BaseModel):
    """What memory contributes to a new problem."""

    # Worked problems whose solution was verified.
    verified: list[str] = Field(default_factory=list)
    # Approaches that failed on similar problems. Advice, not fact.
    warnings: list[str] = Field(default_factory=list)
    sources: list[dict[str, Any]] = Field(default_factory=list)


class Memory(Protocol):
    async def recall(self, state: ProblemState) -> Recall: ...

    async def store(self, record: RunRecord) -> None: ...

    async def close(self) -> None: ...


class NodeRecord(BaseModel):
    node: ProblemNode
    state: ProblemState | None = None
    plan: Plan | None = None
    findings: list[Finding] = Field(default_factory=list)
    recall: Recall | None = None
    branches: list[Branch] = Field(default_factory=list)
    candidates: list[Candidate] = Field(default_factory=list)
    reports: dict[str, VerificationReport] = Field(default_factory=dict)
    quality: dict[str, Quality] = Field(default_factory=dict)
    iterations: list[Iteration] = Field(default_factory=list)
    cycles: list[Cycle] = Field(default_factory=list)
    best_id: str | None = None
    refused_dependencies: list[tuple[str, str]] = Field(default_factory=list)


class RunRecord(BaseModel):
    """Everything a run did. This is what memory stores and the dashboard shows."""

    id: str
    status: RunStatus = "running"
    problem: Problem
    profile: str = "full"
    root_id: str
    nodes: dict[str, NodeRecord] = Field(default_factory=dict)
    synthesis: Synthesis | None = None
    stop: Stop | None = None
    detail: str = ""
    usage: Usage = Field(default_factory=Usage)
    budget: BudgetSettings = Field(default_factory=BudgetSettings)
    started_at: float = 0
    seconds: float = 0
    models: dict[str, str] = Field(default_factory=dict)

    @property
    def root(self) -> NodeRecord:
        return self.nodes[self.root_id]


class _NodeWork:
    """The live state of one node."""

    def __init__(self, node: ProblemNode, recursion: Any) -> None:
        self.node = node
        self.state: ProblemState | None = None
        self.plan: Plan | None = None
        self.findings: list[Finding] = []
        self.recall: Recall | None = None
        self.manager = CandidateManager(node.id)
        self.monitor = ConvergenceMonitor(recursion)
        self.readings: IndependentReadings | None = None
        self.best: Candidate | None = None
        self.conflicts: list[str] = []
        self.knowledge = ""
        self.token_limit: int | None = None
        self.limit: RunStopped | None = None
        self.refused: list[tuple[str, str]] = []
        self.solved_children = 1.0


class Run:
    """One problem being solved. `record()` can be taken at any time, `cancel()` ends it with the best result so far."""

    def __init__(self, engine: RecursiveEngine, problem: Problem, context: RunContext, profile: Profile) -> None:
        self.id = new_id("run")
        self.engine = engine
        self.problem = problem
        self.context = context
        self.profile = profile
        self.tree = ProblemTree(problem.text)
        self.work = {self.tree.root_id: _NodeWork(self.tree.root, engine.settings.recursion)}
        self.status: RunStatus = "running"
        self.synthesis: Synthesis | None = None
        self.stop: Stop | None = None
        self.detail = ""
        self.started_at = time.time()
        self.seconds: float | None = None

    @property
    def log(self) -> EventLog:
        return self.context.log

    def cancel(self) -> None:
        self.context.cancel()

    def record(self) -> RunRecord:
        nodes = {
            key: NodeRecord(
                node=w.node, state=w.state, plan=w.plan, findings=w.findings, recall=w.recall,
                branches=list(w.manager.branches.values()), candidates=list(w.manager.candidates.values()),
                reports=w.manager.reports, quality=w.manager.quality, iterations=w.manager.iterations,
                cycles=w.monitor.cycles, best_id=w.best.id if w.best else None, refused_dependencies=w.refused,
            )
            for key, w in self.work.items()
        }  # fmt: skip
        models = self.context.models
        return RunRecord(
            id=self.id, status=self.status, problem=self.problem, profile=self.profile.name, root_id=self.tree.root_id,
            nodes=nodes, synthesis=self.synthesis, stop=self.stop, detail=self.detail, usage=self.context.usage,
            budget=self.context.budget, started_at=self.started_at,
            seconds=self.seconds if self.seconds is not None else self.context.seconds,
            models={role: models.get(role).identity for role in ("generator", "critic", "verifier")},
        ).model_copy(deep=True)  # fmt: skip


class RecursiveEngine:
    """GENII-RECURSIVE INTELLIGENCE. Holds what is shared between runs: models, sandbox, memory, learned policies."""

    def __init__(
        self,
        settings: Settings,
        *,
        services: Services | None = None,
        scheduler: TaskScheduler | None = None,
        memory: Memory | None = None,
        correctness: CorrectnessModel | None = None,
        selector: StrategySelector | None = None,
        allocator: ComputeAllocator | None = None,
        cache: GenerationCache | None = None,
    ) -> None:
        self.settings = settings
        self.services = services or Services.from_settings(settings)
        self.scheduler = scheduler or build_scheduler(settings, self.services)
        self.memory = memory
        self.cache = cache
        folder = settings.state_path
        self.correctness = correctness or CorrectnessModel.load(folder)
        self.selector = selector or StrategySelector.load(
            folder, learned=settings.meta.learned_policy, min_observations=settings.meta.min_observations
        )
        self.allocator = allocator or ComputeAllocator.load(folder)
        self.meta = MetaReasoner(self.selector, self.allocator, settings.meta, settings.recursion)
        self.representer = ProblemRepresenter()
        self.decomposer = Decomposer(settings.recursion.max_children, settings.recursion.max_nodes)
        self.generator = HypothesisGenerator()
        self.reasoning = ReasoningEngine(settings.recursion.max_answer_tokens)
        self.verifier = GeniiVerifier()
        self.optimiser = GeniiOptimiser(self.reasoning)
        self.quality = QualityEvaluator(self.correctness)
        self.ranker = HypothesisRanker(settings.recursion.prune_margin)
        self.synthesis = GeniiSynthesis()

    @property
    def models(self) -> ModelRegistry:
        return self.services.models

    async def close(self) -> None:
        await self.scheduler.close()
        await self.services.close()
        if self.memory:
            await self.memory.close()

    def start(
        self, problem: Problem, profile: Profile | None = None, budget: BudgetSettings | None = None, seed: int = 0,
        listener: Callable[[Event], None] | None = None,
    ) -> Run:  # fmt: skip
        """Prepare a run. Nothing happens until `execute`."""
        context = RunContext(self.scheduler, self.models, budget or self.settings.budget, EventLog(listener), self.cache, seed)
        return Run(self, problem, context, profile or Profile())

    async def solve(self, problem: Problem, **options: Any) -> RunRecord:
        return await self.execute(self.start(problem, **options))

    async def execute(self, run: Run) -> RunRecord:
        root = run.work[run.tree.root_id]
        run.log.add("run_started", root.node.id, problem=run.problem.text[:300], profile=run.profile.name)
        status: RunStatus = "finished"
        try:
            await self._solve_node(run, root)
        except RunStopped as stopped:
            root.limit = root.limit or stopped
        except asyncio.CancelledError:
            run.cancel()
            root.limit = root.limit or RunStopped(Stop.CANCELLED, "The run was cancelled")
            status = "cancelled"
            raise
        except Exception as error:
            status, run.stop = "failed", Stop.FAILED
            run.detail = f"{type(error).__name__}: {error}"
            run.log.add("run_failed", detail=run.detail, trace=traceback.format_exc()[-2000:])
            if not isinstance(error, (RuntimeError, OSError)):
                raise
        finally:
            status = self._conclude(run, root, status)
            try:
                if status == "finished":
                    await self._remember(run)
            finally:
                # Last of all: who sees a run as finished may count on its result being in memory.
                self._announce(run, root, status)
        return run.record()

    async def _remember(self, run: Run) -> None:
        if self.memory is None:
            return
        try:
            await self.memory.store(run.record().model_copy(update={"status": "finished"}))
        except Exception as error:
            # The answer is there and must not be lost because it could not be stored.
            run.log.add("memory_failed", detail=f"{type(error).__name__}: {error}"[:500])
            run.detail = f"{run.detail} The result could not be stored in memory: {type(error).__name__}".strip()

    def _conclude(self, run: Run, root: _NodeWork, status: RunStatus) -> RunStatus:
        if root.limit:
            run.stop, run.detail = root.limit.stop, root.limit.detail
            if root.limit.stop is Stop.CANCELLED:
                status = "cancelled"
        if root.state and status != "failed":
            parts = [(c.title, c.answer, c.state is NodeState.SOLVED) for c in run.tree.children(root.node.id)]
            run.synthesis = self.synthesis.combine(root.state, root.manager, root.best, self.correctness.calibrated, root.conflicts, parts)
        for work in run.work.values():
            for branch in work.manager.branches.values():
                if branch.state in (BranchState.REASONING, BranchState.CRITICISING, BranchState.IMPROVING,
                                    BranchState.VERIFYING, BranchState.WAITING):  # fmt: skip
                    self._branch(run, branch, BranchState.STOPPED, "the run ended")
        run.seconds = run.context.seconds
        return status

    def _announce(self, run: Run, root: _NodeWork, status: RunStatus) -> None:
        run.status = status
        answer = run.synthesis.answer if run.synthesis else None
        run.log.add("run_finished", root.node.id, status=run.status, stop=run.stop, detail=run.detail,
                    answer=(answer or "")[:500], tokens=run.context.usage.tokens, seconds=round(run.seconds or 0, 3))  # fmt: skip
        run.log.close()

    # One node

    async def _solve_node(self, run: Run, work: _NodeWork) -> bool:
        node, context = work.node, run.context
        try:
            await self._prepare(run, work)
            await self._first_attempts(run, work)
            await self._recurse(run, work)
        except RunStopped as stopped:
            work.limit = stopped
        if work.limit:
            run.log.add("node_stopped", node.id, stop=work.limit.stop, detail=work.limit.detail)
            node.stop, node.detail = work.limit.stop, work.limit.detail
        if work.best is None and work.manager.candidates:
            self._rank(run, work)
        self._settle(run, work)
        if work.limit and work.limit.stop in (Stop.CANCELLED, Stop.TIMEOUT) and node.parent_id:
            raise work.limit
        if node.parent_id is None:
            run.stop = run.stop or (Stop(node.stop) if node.stop else None)
            run.detail = run.detail or node.detail
            context.usage.by_node.setdefault(node.id, 0)
        return node.state in (NodeState.SOLVED, NodeState.UNVERIFIED)

    def _settle(self, run: Run, work: _NodeWork) -> None:
        node, best = work.node, work.best
        if best is None or best.answer is None:
            self._node(run, node, NodeState.CANCELLED if run.context.cancelled else NodeState.FAILED)
            return
        node.answer = best.answer
        node.confidence = work.manager.quality[best.id].accuracy
        verdict = work.manager.reports[best.id].verdict
        states = {Verdict.ACCEPTED: NodeState.SOLVED, Verdict.INCONCLUSIVE: NodeState.UNVERIFIED}
        self._node(run, node, states.get(verdict, NodeState.FAILED))

    async def _prepare(self, run: Run, work: _NodeWork) -> None:
        """Layers 1 and 2: represent the problem, recall what is known about it, take it apart if that helps."""
        node, context, profile = work.node, run.context, run.profile
        self._node(run, node, NodeState.RUNNING)
        problem = run.problem
        if node.parent_id is not None:
            # A part inherits the subject of the whole, not the form of its answer.
            parent = run.work[node.parent_id].state
            problem = Problem(text=node.text, domain=parent.domain if parent else None, dataset=run.problem.dataset)
        if profile.representation:
            work.state = state = await self.representer.represent(problem, context, node.id)
        else:
            work.state = state = self.representer.read(problem)
        run.log.add("represented", node.id, domain=state.domain, answer_kind=state.answer_kind)
        work.readings = IndependentReadings(state, node.id)
        if self.memory and profile.memory:
            work.recall = await self.memory.recall(state)
            if work.recall.sources:
                run.log.add("memory_recalled", node.id, sources=work.recall.sources)
        work.plan = self.meta.plan(state, context, node.depth, profile.max_branches)
        if profile.strategies is not None:
            work.plan.strategies = [first_choice(state).name if s == "first" else s for s in profile.strategies]
        run.log.add("planned", node.id, strategies=work.plan.strategies,
                    findings=[f.model_dump() for f in work.plan.findings])  # fmt: skip
        if work.plan.decompose and profile.decomposition:
            await self._decompose(run, work, state)
        work.knowledge = self._knowledge(run, work)

    async def _decompose(self, run: Run, work: _NodeWork, state: ProblemState) -> None:
        node, context = work.node, run.context
        edges = await self.decomposer.decompose(run.tree, node, state, context)
        children = run.tree.children(node.id)
        if not children:
            return
        graph = DependencyGraph(node.children, edges)
        work.refused = graph.refused
        for child in children:
            child.needs = graph.needs(child.id)
            run.work[child.id] = child_work = _NodeWork(child, self.settings.recursion)
            # The parts together may use at most 60% of what is left. The whole still has to be solved afterwards.
            child_work.token_limit = int(0.6 * context.tokens_left / len(children))
        run.log.add("decomposed", node.id, children=[c.model_dump(mode="json") for c in children],
                    levels=graph.levels(), critical_path=graph.critical_path())  # fmt: skip
        for child in children:
            self._node(run, child, NodeState.WAITING if child.needs else NodeState.PENDING)

        async def solve(key: str) -> bool:
            return await self._solve_node(run, run.work[key])

        def skipped(key: str) -> None:
            run.tree.nodes[key].detail = "a part it depends on was not solved"
            self._node(run, run.tree.nodes[key], NodeState.SKIPPED)

        try:
            await TaskAllocator(self.settings.recursion.max_branches).run(graph, solve, skipped)
        except* RunStopped as group:
            raise group.exceptions[0] from None
        work.solved_children = sum(c.state is NodeState.SOLVED for c in children) / len(children)

    def _knowledge(self, run: Run, work: _NodeWork) -> str:
        """What is handed to every attempt: results of other parts, and verified solutions of similar problems."""
        node, lines = work.node, []
        sources = [*run.tree.children(node.id), *(run.tree.nodes[n] for n in node.needs)]
        solved = [s for s in sources if s.answer is not None and s.state in (NodeState.SOLVED, NodeState.UNVERIFIED)]
        if solved:
            lines.append("Results so far:")
            for s in solved:
                mark = "verified" if s.state is NodeState.SOLVED else "not verified, check it before use"
                lines.append(f"- {s.text} Answer: {s.answer} ({mark})")
        if work.recall and work.recall.verified:
            lines.append("Similar problems that were solved and verified. Their numbers do not apply here:")
            lines += [f"- {v}" for v in work.recall.verified]
        return "\n".join(lines)

    async def _first_attempts(self, run: Run, work: _NodeWork) -> None:
        """Layer 3 and the execution of each hypothesis, side by side. This is cycle 0."""
        assert work.state and work.plan
        strategies = [STRATEGIES[name] for name in work.plan.strategies]
        if run.profile.hypotheses:
            warnings = work.recall.warnings if work.recall else None
            hypotheses = await self.generator.generate(work.state, strategies, run.context, work.node.id, warnings)
        else:
            hypotheses = [Hypothesis(strategy=s.name, proposed_solution=s.summary) for s in strategies]
        tokens, started = run.context.usage.by_node[work.node.id], time.monotonic()
        await self._side_by_side(run, work, [self._attempt(run, work, h, 0) for h in hypotheses])
        self._close_cycle(run, work, 0, tokens, started)

    async def _recurse(self, run: Run, work: _NodeWork) -> None:
        """Cycles of criticism, improvement and verification, until a rule stops them."""
        assert work.state
        recursion = self.settings.recursion
        limit = run.profile.max_iterations if run.profile.max_iterations is not None else recursion.max_iterations
        work.monitor.settings = recursion.model_copy(update={"max_iterations": limit})
        cycle = 0
        while True:
            run.context.check()
            quality = work.manager.quality[work.best.id] if work.best else None
            verdict = work.manager.reports[work.best.id].verdict if work.best else None
            gain = self.meta.expected_gain(work.state, cycle + 1, quality.accuracy if quality else 0.0)
            decision = work.monitor.decide(quality, verdict, self._open(run, work), gain)
            if not decision.go_on:
                assert decision.stop
                work.node.stop, work.node.detail = decision.stop, decision.detail
                run.log.add("recursion_stopped", work.node.id, stop=decision.stop, detail=decision.detail, cycles=cycle)
                return
            if work.token_limit and run.context.usage.by_node[work.node.id] >= work.token_limit:
                raise RunStopped(Stop.BUDGET, f"This part used its share of {work.token_limit} tokens")
            cycle += 1
            tokens, started = run.context.usage.by_node[work.node.id], time.monotonic()
            await self._side_by_side(run, work, self._next_steps(run, work, cycle))
            self._close_cycle(run, work, cycle, tokens, started)

    def _open(self, run: Run, work: _NodeWork) -> int:
        """Lines of reasoning that a cycle could still advance, counting one that could be started."""
        assert work.state
        other = run.profile.alternatives and self.meta.alternative(work.state, self._used(work)) is not None
        return len(work.manager.active()) + bool(other)

    @staticmethod
    def _used(work: _NodeWork) -> set[str]:
        return {b.strategy for b in work.manager.branches.values()}

    def _next_steps(self, run: Run, work: _NodeWork, cycle: int) -> list[Any]:
        """Improve every open branch. Start another approach when none is open or the open ones are stuck."""
        assert work.state
        branches = work.manager.active()
        steps: list[Any] = [self._improve(run, work, b, cycle) for b in branches]
        stuck = not branches or (work.monitor.improvement is not None and work.monitor.improvement <= 0)
        if stuck and run.profile.alternatives and (other := self.meta.alternative(work.state, self._used(work))):
            hypothesis = Hypothesis(strategy=other.name, proposed_solution=other.summary)
            run.log.add("alternative_chosen", work.node.id, strategy=other.name)
            steps.append(self._attempt(run, work, hypothesis, cycle))
        return steps

    async def _side_by_side(self, run: Run, work: _NodeWork, steps: list[Any]) -> None:
        """Run the branches of a cycle together. When a limit is reached, the results of the others still count."""
        results = await asyncio.gather(*steps, return_exceptions=True)
        failures = [r for r in results if isinstance(r, BaseException) and not isinstance(r, RunStopped)]
        if failures:
            raise failures[0]
        for result in results:
            if isinstance(result, RunStopped):
                work.limit = result

    # One branch

    async def _attempt(self, run: Run, work: _NodeWork, hypothesis: Hypothesis, cycle: int) -> None:
        """S(0) of a new branch."""
        assert work.state
        branch = work.manager.open_branch(hypothesis)
        started, tokens = time.monotonic(), run.context.usage.by_node[work.node.id]
        self._branch(run, branch, BranchState.REASONING)
        notes = [work.knowledge] if work.knowledge else []
        if run.profile.hypotheses and hypothesis.verification_procedure:
            notes.append(f"Suggested approach: {hypothesis.proposed_solution}\nThen check: {hypothesis.verification_procedure}")
        try:
            candidate = await self.reasoning.execute(
                hypothesis, work.state, run.context, work.node.id, branch.id, cycle, notes="\n\n".join(notes)
            )
            self._branch(run, branch, BranchState.VERIFYING)
            report = await self._verify(run, work, candidate)
        except RunStopped as stopped:
            self._branch(run, branch, BranchState.STOPPED, stopped.detail)
            raise
        quality = self._evaluate(run, work, candidate, report, None)
        work.manager.add(candidate, report, quality)
        branch.current_id = candidate.id
        self._keep(run, work, Iteration(
            index=cycle, node_id=work.node.id, branch_id=branch.id, base_id=None, candidate_id=candidate.id,
            report=report, quality=quality, accepted=True, reason="first version of this branch",
            tokens=run.context.usage.by_node[work.node.id] - tokens, seconds=time.monotonic() - started,
        ))  # fmt: skip
        self._branch(run, branch, self._resting(report))

    async def _improve(self, run: Run, work: _NodeWork, branch: Branch, cycle: int) -> None:
        """S(t+1) = Optimise(S(t), Critique(S(t)), Evidence), then the decision which of the two stands."""
        assert work.state and branch.current_id
        manager, context = work.manager, run.context
        base = manager.candidates[branch.current_id]
        before, old = manager.reports[base.id], manager.quality[base.id]
        started, tokens = time.monotonic(), context.usage.by_node[work.node.id]
        critic = GeniiCritic(use_model=run.profile.critic_model, use_rules=run.profile.critic_rules)
        try:
            self._branch(run, branch, BranchState.CRITICISING)
            critique = await critic.criticise(base, work.state, before, context, work.conflicts)
            manager.critiques[base.id] = critique
            repeated = work.monitor.note_issues(branch.id, critique.issues)
            run.log.add("criticised", work.node.id, branch.id, candidate=base.id, repeated=repeated,
                        issues=[i.model_dump(mode="json") for i in critique.issues])  # fmt: skip
            if repeated:
                work.findings += self.meta.review(work.state, work.monitor.cycles, before.verdict, True)
            if not critique.open_issues and before.verdict is not Verdict.REJECTED:
                self._branch(run, branch, BranchState.STOPPED, "the critic found nothing to put right")
                return
            self._branch(run, branch, BranchState.IMPROVING)
            revised = await self.optimiser.improve(
                base, critique, before, work.state, branch, context, cycle,
                ruled_out=self._ruled_out(work), knowledge=work.knowledge,
            )  # fmt: skip
            self._branch(run, branch, BranchState.VERIFYING)
            after = await self._verify(run, work, revised)
        except RunStopped as stopped:
            self._branch(run, branch, BranchState.STOPPED, stopped.detail)
            raise
        resolve(critique, after, revised)
        new = self._evaluate(run, work, revised, after, None)
        manager.add(revised, after, new)
        if run.profile.verification:
            accepted, reason = judge(base, revised, work.state, before, after, old, new)
        else:
            accepted, reason = revised.problem is None, "accepted without verification"
        if accepted:
            branch.current_id = revised.id
        self._keep(run, work, Iteration(
            index=cycle, node_id=work.node.id, branch_id=branch.id, base_id=base.id, candidate_id=revised.id,
            critique=critique, report=after, quality=new, delta=new.total - old.total, accepted=accepted, reason=reason,
            tokens=context.usage.by_node[work.node.id] - tokens, seconds=time.monotonic() - started,
        ))  # fmt: skip
        standing = after if accepted else before
        if repeated and not accepted and run.profile.alternatives:
            self._branch(run, branch, BranchState.STOPPED, "the same fault came back after it was corrected")
        else:
            self._branch(run, branch, self._resting(standing))

    async def _verify(self, run: Run, work: _NodeWork, candidate: Candidate) -> VerificationReport:
        assert work.state and work.readings
        if not run.profile.verification:
            return VerificationReport(candidate_id=candidate.id, reason="not verified")
        report = await self.verifier.verify(candidate, work.state, run.context, work.readings)
        run.log.add("verified", work.node.id, candidate.branch_id, candidate=candidate.id, verdict=report.verdict,
                    reason=report.reason, checks=[c.model_dump(mode="json") for c in report.checks])  # fmt: skip
        return report

    def _evaluate(self, run: Run, work: _NodeWork, candidate: Candidate, report: VerificationReport, critique: Critique | None) -> Quality:
        assert work.state
        return self.quality.evaluate(
            candidate, work.state, report, critique,
            self.ranker.support(candidate, work.manager.current(), work.state),
            self.settings.weights_for(work.state.domain.value),
            self.models.independent("generator", "verifier"), work.solved_children,
        )  # fmt: skip

    # After a cycle

    def _rank(self, run: Run, work: _NodeWork) -> None:
        """Evaluate every standing version again, since what the others found has changed, and pick the best."""
        assert work.state
        manager = work.manager
        standing = manager.current() or list(manager.candidates.values())
        for candidate in standing:
            critique = manager.critiques.get(candidate.id)
            manager.quality[candidate.id] = self._evaluate(run, work, candidate, manager.reports[candidate.id], critique)
        work.best = self.ranker.order(standing, manager.quality, manager.reports)[0] if standing else None

    def _close_cycle(self, run: Run, work: _NodeWork, index: int, tokens: int, started: float) -> None:
        assert work.state
        manager, monitor = work.manager, work.monitor
        previous = monitor.cycles[-1].quality if monitor.cycles else None
        self._rank(run, work)
        best = work.best
        if best:
            pruned = self.ranker.prune(manager.active(), best, manager.quality, manager.reports, manager.candidates, work.state)
            for branch in pruned:
                run.log.add("branch", work.node.id, branch.id, state=branch.state, note=branch.note)
        work.conflicts = self.ranker.conflicts(manager.current(), manager.reports, work.state)
        quality = manager.quality[best.id].total if best else 0.0
        cycle = Cycle(
            index=index, best_id=best.id if best else None, answer=best.answer if best else None,
            answer_key=best.answer_key if best else None, quality=quality,
            delta=None if previous is None else quality - previous, conflicts=work.conflicts,
            tokens=run.context.usage.by_node[work.node.id] - tokens, seconds=time.monotonic() - started,
        )  # fmt: skip
        monitor.record(cycle)
        verdict = manager.reports[best.id].verdict if best else None
        work.findings += self.meta.review(work.state, monitor.cycles, verdict, repeated=False)
        run.log.add("cycle", work.node.id, **cycle.model_dump(mode="json"))
        if work.limit:
            raise work.limit

    @staticmethod
    def _ruled_out(work: _NodeWork) -> list[str]:
        """Answers that a decisive check has refuted."""
        found = []
        for candidate in work.manager.candidates.values():
            report = work.manager.reports[candidate.id]
            if candidate.answer and report.verdict is Verdict.REJECTED and any(c.conclusive for c in report.checks):
                found.append(candidate.answer[:60])
        return list(dict.fromkeys(found))

    # Keeping track

    @staticmethod
    def _resting(report: VerificationReport) -> BranchState:
        states = {Verdict.ACCEPTED: BranchState.ACCEPTED, Verdict.REJECTED: BranchState.REJECTED}
        return states.get(report.verdict, BranchState.WAITING)

    @staticmethod
    def _keep(run: Run, work: _NodeWork, iteration: Iteration) -> None:
        work.manager.iterations.append(iteration)
        candidate = work.manager.candidates[iteration.candidate_id]
        run.log.add("iteration", work.node.id, iteration.branch_id, index=iteration.index, candidate=candidate.id,
                    base=iteration.base_id, answer=(candidate.answer or "")[:300], problem=candidate.problem,
                    verdict=iteration.report.verdict, quality=iteration.quality.model_dump(), delta=iteration.delta,
                    accepted=iteration.accepted, reason=iteration.reason)  # fmt: skip

    @staticmethod
    def _branch(run: Run, branch: Branch, state: BranchState, note: str = "") -> None:
        branch.state = state
        branch.note = note
        run.log.add("branch", branch.node_id, branch.id, state=state, strategy=branch.strategy, note=note)

    @staticmethod
    def _node(run: Run, node: ProblemNode, state: NodeState) -> None:
        node.state = state
        run.log.add("node", node.id, state=state, title=node.title, answer=(node.answer or "")[:200])


def observations_from(record: RunRecord, right: Callable[[Candidate], bool | None], label: str) -> list[Observation]:
    """What each strategy achieved by itself, before any improvement. `right` may answer None for `not known`."""
    found = []
    for node in record.nodes.values():
        if node.state is None:
            continue
        for iteration in node.iterations:
            if iteration.base_id is not None:
                continue
            candidate = next(c for c in node.candidates if c.id == iteration.candidate_id)
            success = right(candidate)
            if success is not None:
                found.append(Observation(strategy=candidate.strategy, signature=node.state.signature, success=success,
                                         label=label, tokens=iteration.tokens))  # fmt: skip
    return found
