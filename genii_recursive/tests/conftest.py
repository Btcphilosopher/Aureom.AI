"""A model that follows a script, so that a test decides which mistake is made and when. Everything else is real:
the sandbox, the solver, the checks and the scheduler."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest

from genii_recursive.core.config import SandboxSettings, Settings
from genii_recursive.core.recursive_controller import RecursiveEngine
from genii_recursive.infrastructure.model_adapter import GenerationRequest, ModelRegistry, ScriptedAdapter
from genii_recursive.infrastructure.sandbox import Sandbox
from genii_recursive.infrastructure.task_scheduler import Services

MARKS = {
    "representation": "You analyse problems",
    "hypotheses": "You plan how to solve",
    "decomposition": "You break a problem",
    "criticism": "You review a solution",
    "equations": "You translate a problem into equations",
    "constraints": "You translate a puzzle",
    "program": "Write a short Python program",
    "code": "Write the Python function",
    "backwards": "First estimate how large",
    "direct": "Solve the problem. Reason in at most 8",
}


def purpose_of(request: GenerationRequest) -> str:
    system = request.messages[0].content
    for purpose, mark in MARKS.items():
        if mark in system:
            return "improvement" if "An earlier" in request.messages[1].content else purpose
    return "other"


class Script:
    """Replies by purpose. A list is used up one reply at a time, and its last entry is repeated."""

    def __init__(self, **replies: Any) -> None:
        self.replies = {k: list(v) if isinstance(v, list) else [v] for k, v in replies.items()}
        self.asked: list[tuple[str, GenerationRequest]] = []

    def __call__(self, request: GenerationRequest) -> str:
        purpose = purpose_of(request)
        self.asked.append((purpose, request))
        queue = self.replies.get(purpose)
        if not queue:
            return "{}"
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if callable(reply):
            reply = reply(request)
        return reply if isinstance(reply, str) else json.dumps(reply)

    def count(self, purpose: str) -> int:
        return sum(p == purpose for p, _ in self.asked)


def equations(*statements: str, target: str) -> dict[str, Any]:
    import re

    names = sorted({n for s in [*statements, target] for n in re.findall(r"[a-z_]+", s)} - {"sqrt", "pi"})
    return {"symbols": [{"name": n, "meaning": n} for n in names], "statements": list(statements), "target": target}


@pytest.fixture
def settings(tmp_path: Any) -> Settings:
    return Settings.model_validate(
        {"state_dir": str(tmp_path / "state"), "memory": {"url": f"sqlite:///{tmp_path / 'memory.db'}"},
         "budget": {"max_seconds": 60}, "meta": {"exploration": 0}, "sandbox": {"timeout_seconds": 5}}
    )  # fmt: skip


@pytest.fixture
def make_engine(settings: Settings) -> Callable[..., RecursiveEngine]:
    """An engine whose generator and verifier follow scripts. Without a second script both are the same model."""

    def make(generator: Script, verifier: Script | None = None, **options: Any) -> RecursiveEngine:
        adapters: dict[str, Any] = {"generator": ScriptedAdapter(generator, "small")}
        if verifier:
            adapters["critic"] = adapters["verifier"] = ScriptedAdapter(verifier, "other")
        services = Services(ModelRegistry(adapters), Sandbox(settings.sandbox))
        return RecursiveEngine(options.pop("settings", settings), services=services, **options)

    return make


@pytest.fixture(scope="session")
def sandbox_available() -> bool:
    import asyncio

    return asyncio.run(Sandbox(SandboxSettings()).backend()) != "none"
