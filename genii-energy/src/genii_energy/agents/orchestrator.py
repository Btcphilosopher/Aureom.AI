"""Runs a list of study requests through the agents that own them and records what they tell each other."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from genii_energy.agents.core import Finding, Handover, Message, Verdict, describe, examine, handovers, owner
from genii_energy.model.system import EnergySystem
from genii_energy.studies.core import StudyError, StudyResult, run_study

Execute = Callable[[str, dict[str, Any], EnergySystem | None], StudyResult]


def local(study: str, inputs: dict[str, Any], system: EnergySystem | None) -> StudyResult:
    return run_study(study, inputs, system)


class Orchestrator:
    """One shared model, one ledger of messages."""

    def __init__(self, system: EnergySystem | None, execute: Execute = local) -> None:
        self.system, self.execute = system, execute
        self.messages: list[Message] = []
        self.results: list[StudyResult] = []
        self.verdicts: list[Verdict] = []
        self.findings: list[Finding] = []
        self.errors: list[str] = []

    def send(self, message: Message) -> None:
        self.messages.append(message)

    def run(self, study: str, inputs: dict[str, Any], why: str = "", sender: str = "interpreter") -> StudyResult | None:
        agent = owner(study)
        self.send(Message(sender=sender, receiver=agent.key, kind="request", subject=why or study, study=study, body={"inputs": inputs}))
        try:
            result = self.execute(study, inputs, self.system)
        except StudyError as e:
            self.errors.append(str(e))
            self.send(Message(sender=agent.key, receiver=sender, kind="finding", subject=f"The study cannot run: {e}", study=study))
            return None
        self.results.append(result)
        self.send(Message(sender=agent.key, receiver="validation", kind="result", subject=describe(result), study=study, body={k.key: k.value for k in result.kpis[:8]}))
        verdict = examine(result, self.system)
        self.verdicts.append(verdict)
        self.send(Message(sender="validation", receiver=agent.key, kind="finding", subject=f"Verdict: {verdict.status}", study=study, body={"reasons": verdict.reasons[:6], "usable": verdict.usable}))
        for c in result.checks:
            if c.status in ("fail", "warning"):
                self.findings.append(Finding(agent=agent.key, level="critical" if c.status == "fail" else "warning", text=f"{c.label}: {c.detail}" if c.detail else c.label, study=study))
        return result

    def next_steps(self) -> list[Handover]:
        """Hand over to the agents whose field the results touch."""
        done = {r.study for r in self.results}
        out: list[Handover] = []
        for r in self.results:
            for h in handovers(r, self.system, done | {x.study for x in out}):
                out.append(h)
                self.send(Message(sender=h.sender, receiver=h.receiver, kind="handover", subject=h.reason, study=h.study, body={"instruction": h.instruction}))
        return out[:4]
