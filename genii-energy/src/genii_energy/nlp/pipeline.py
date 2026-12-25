"""The twelve stages from an instruction to an explained result.

The pipeline owns no state and no database. It takes the open model and the conversation, and returns what changed, what
ran and what to say. Whoever calls it decides how studies are executed and what is stored.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from genii_energy.agents import Orchestrator
from genii_energy.agents.core import Finding, Handover, Message, Verdict
from genii_energy.agents.orchestrator import Execute, local
from genii_energy.model.components import Bus, DistributionNetwork, ExternalGrid, Generator, Load, Storage
from genii_energy.model.system import EnergySystem, ModelError
from genii_energy.model.validation import validate
from genii_energy.nlp import commands as c
from genii_energy.nlp.compiler import Compiler, Session
from genii_energy.nlp.explain import compose
from genii_energy.nlp.lexicon import mentions
from genii_energy.nlp.quantities import quantities
from genii_energy.nlp.rules import RuleInterpreter
from genii_energy.studies.core import StudyResult, count, get_study, load_engines
from genii_energy.templates import template

STAGES = (
    "Interpretation", "Intent", "Entities", "Parameters and units", "Engineering context", "Structured specification",
    "Constraints and dimensions", "Solver selection", "Execution", "Numerical validation", "Visualisation", "Explanation",
)  # fmt: skip


class Interpreter(Protocol):
    name: str

    def interpret(self, text: str, session: Session) -> list[c.Command]: ...


@dataclass
class Stage:
    number: int
    name: str
    status: Literal["done", "skipped", "warning", "failed"]
    summary: str
    detail: dict[str, Any] = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class Turn:
    """Everything one instruction led to."""

    text: str
    reply: str = ""
    plan: c.Plan = field(default_factory=c.Plan)
    stages: list[Stage] = field(default_factory=list)
    system: EnergySystem | None = None
    changed: bool = False
    results: list[StudyResult] = field(default_factory=list)
    verdicts: list[Verdict] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    messages: list[Message] = field(default_factory=list)
    next_steps: list[Handover] = field(default_factory=list)
    explained_by: Literal["record", "claude"] = "record"

    @property
    def ok(self) -> bool:
        return not self.plan.problems and all(v.usable for v in self.verdicts)


class Pipeline:
    def __init__(self, interpreter: Interpreter | None = None, execute: Execute = local, on_stage: Callable[[Stage], None] | None = None, on_change: Callable[[c.Plan, EnergySystem], None] | None = None) -> None:
        self.rules = RuleInterpreter()
        self.interpreter = interpreter
        self.execute = execute
        self.on_stage = on_stage or (lambda _: None)
        self.on_change = on_change or (lambda *_: None)
        """Called with a changed model before any study runs on it, so that the caller can store it first."""

    def run(self, text: str, session: Session) -> Turn:
        turn = Turn(text=text, system=session.system)
        clock = [time.perf_counter()]

        def stage(name: str, summary: str, status: Literal["done", "skipped", "warning", "failed"] = "done", **detail: Any) -> None:
            now = time.perf_counter()
            s = Stage(STAGES.index(name) + 1, name, status, summary, detail, round(now - clock[0], 3))
            clock[0] = now
            turn.stages.append(s)
            self.on_stage(s)

        # 1 to 4: what the words say
        commands, by, fallback = self._interpret(text, session)
        unused = list(getattr(by, "unused", []))
        stage("Interpretation", f"{count(len(commands), 'command')} read by the {'language model' if by.name == 'claude' else 'rules'}" + (f". {fallback}" if fallback else ""), "warning" if fallback else "done", interpreter=by.name, commands=[x.model_dump(exclude_defaults=True) for x in commands])
        plan = c.Plan(interpreter=by.name, commands=commands)  # type: ignore[arg-type]
        stage("Intent", plan.intent)
        found = [{"text": m.text, "asset": m.asset.label} for m in mentions(text)]
        stage("Entities", ", ".join(dict.fromkeys(f["text"] for f in found)) or "None named", "done" if found else "skipped", found=found)
        amounts = quantities(text)
        stage("Parameters and units", ", ".join(q.text.strip() for q in amounts) or "None given", "done" if amounts else "skipped", quantities=[{"text": q.text.strip(), "value": q.value, "unit": q.unit} for q in amounts])

        # 5 and 6: what they mean for the open model
        s = session.system
        stage("Engineering context", f"{s.name}, {count(len(s.components), 'component')}" if s and s.components else "No model is open", focus=[s.components[i].name for i in session.focus[-3:] if i in s.components] if s else [], last_study=session.last_study.study if session.last_study else None)
        plan = Compiler(session, by.name).run(commands)  # type: ignore[arg-type]
        plan.unused += unused
        plan.assumptions += [c.Assumption(text=x) for x in getattr(by, "notes", [])]
        turn.plan = plan
        stage("Structured specification", f"{count(len(plan.operations), 'model operation')}, {count(len(plan.studies), 'study', 'studies')}, {count(len(plan.assumptions), 'assumption')}", operations=[o.model_dump(exclude_defaults=True) for o in plan.operations[:60]], studies=[x.model_dump() for x in plan.studies])

        # 7: can it exist
        system, problem = self._apply(plan, session)
        if problem:
            plan.problems.append(problem)
            plan.operations, plan.studies, plan.new_model = [], [], False
            stage("Constraints and dimensions", problem, "failed")
        else:
            turn.changed = system is not session.system
            turn.system = system
            if turn.changed and system is not None:
                self.on_change(plan, system)
            found_ = validate(system) if system and system.components else []
            errors = [f.message for f in found_ if f.level == "error"]
            warnings = [f.message for f in found_ if f.level == "warning"]
            unusedtext = f"Nothing used: {', '.join(plan.unused)}. " if plan.unused else ""
            stage("Constraints and dimensions", unusedtext + ("; ".join(errors[:3]) if errors else f"Units and limits hold, {count(len(warnings), 'remark')}" if system else "No model involved"), "warning" if errors or plan.unused else "done", errors=errors, warnings=warnings)
            if turn.changed and not errors:
                self._look(plan, system)

        # 8 to 10: numbers
        studies = load_engines()
        if plan.studies:
            stage("Solver selection", ", ".join(studies[x.study].title for x in plan.studies), studies=[{"study": x.study, "agent": studies[x.study].agent, "why": x.why} for x in plan.studies])
        else:
            stage("Solver selection", "No calculation was asked for", "skipped")
        office = Orchestrator(turn.system, self.execute)
        for x in plan.studies:
            office.run(x.study, x.inputs, x.why)
        turn.results, turn.verdicts, turn.findings, turn.messages = office.results, office.verdicts, office.findings, office.messages
        if plan.studies:
            stage("Execution", "; ".join([f"{r.title}: {r.engine.name}, {r.seconds:.2g} s" for r in turn.results] + office.errors), "failed" if office.errors else "done", engines=[r.engine.model_dump() for r in turn.results], errors=office.errors)
            checks = sum(v.checks for v in turn.verdicts)
            bad = sum(1 for r in turn.results for x in r.checks if x.status in ("fail", "warning"))
            stage("Numerical validation", f"{count(checks, 'check')}, {bad} to look at" if checks else "Nothing to check", "failed" if any(not v.usable for v in turn.verdicts) else "warning" if bad else "done" if checks else "skipped", verdicts=[v.model_dump() for v in turn.verdicts])
        else:
            stage("Execution", "Nothing ran", "skipped")
            stage("Numerical validation", "No result to check", "skipped")
        charts = [ch.title for r in turn.results for ch in r.charts]
        stage("Visualisation", ", ".join(charts[:6]) or ("The map and the single-line diagram follow the model" if turn.changed else "Text only"), "done" if charts or turn.changed else "skipped", charts=charts, tables=[t.title for r in turn.results for t in r.tables])

        # 12: say it
        turn.next_steps = office.next_steps()
        turn.reply = compose(plan, turn.results, office.errors)
        note = "Written from the record"
        if self.interpreter is not None and hasattr(self.interpreter, "explain") and turn.results:
            try:
                turn.reply = self.interpreter.explain(text, plan, turn.results, office.errors)  # type: ignore[attr-defined]
                turn.explained_by, note = "claude", "Written by the language model; every number is in the record"
            except Exception as e:
                note = f"Written from the record. {e}"
        stage("Explanation", note, next_steps=[h.model_dump() for h in turn.next_steps])
        return turn

    def _interpret(self, text: str, session: Session) -> tuple[list[c.Command], Any, str]:
        if self.interpreter is not None:
            try:
                return self.interpreter.interpret(text, session), self.interpreter, ""
            except Exception as e:
                return self.rules.interpret(text, session), self.rules, f"{e}. The rules took over"
        return self.rules.interpret(text, session), self.rules, ""

    @staticmethod
    def _apply(plan: c.Plan, session: Session) -> tuple[EnergySystem | None, str]:
        if not plan.new_model and not plan.operations:
            return session.system, ""
        if plan.new_model:
            base = template(plan.template) if plan.template else EnergySystem(name=plan.model_name or "New model")
        else:
            base = session.system or EnergySystem()
        try:
            return base.apply(plan.operations) if plan.operations else base, ""
        except (ModelError, ValueError) as e:
            return session.system, f"The change was not made: {e}"

    @staticmethod
    def _look(plan: c.Plan, system: EnergySystem | None) -> None:
        """After a change, a power flow shows what it does to the network."""
        if system is None or any(x.study.startswith(("grid.", "microgrid.", "system.")) for x in plan.studies) or plan.template:
            return
        fed = any(True for _ in system.of(ExternalGrid)) or any(g.grid_forming for g in system.of(Generator, Storage) if hasattr(g, "grid_forming"))
        if not fed or not 1 < sum(1 for _ in system.of(Bus)) <= 200:
            return
        loaded = any(True for _ in system.of(Load, DistributionNetwork))
        plan.studies.append(c.StudyRequest(study="grid.power_flow", inputs={} if loaded else {"wind_percent": 100.0, "solar_percent": 100.0}, why="Shows what the change does to the network"))


def follow(session: Session, turn: Turn) -> Session:
    """The conversation after a turn."""
    with suppress(AttributeError):
        session.system = turn.system
    session.focus = [i for i in turn.plan.focus if turn.system and i in turn.system.components]
    asked = [x for x in turn.plan.studies if x.why != "Shows what the change does to the network"]
    if asked:
        last = session.last_study = asked[-1]
        if not turn.changed and not get_study(last.study).needs_model and not last.why.startswith("About") and not (turn.system and {str(v) for v in last.inputs.values()} & turn.system.components.keys()):
            session.focus.append(f"study:{last.study}")
    if turn.results:
        session.results = turn.results
    return session
