from __future__ import annotations

import os
import shutil
import threading
from collections.abc import Callable, Iterator

import pytest

from genii_code.config import Settings
from genii_code.core.models import Job, Mode
from genii_code.execution.sandbox import isolation_backend
from genii_code.orchestration.engine import Engine
from genii_code.project.project import Project

NETWORK = "Create a neural network in C from scratch."


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    """An empty installation without a model, whatever the environment of the person running the tests says."""
    for name in ("GENII_DATABASE_URL", "GENII_PROVIDER", "GENII_MODEL"):
        monkeypatch.delenv(name, raising=False)
    return Settings.load(tmp_path / "home", provider="none")


@pytest.fixture
def engine(settings) -> Iterator[Engine]:
    made = Engine(settings)
    yield made
    made.close()


@pytest.fixture(autouse=True)
def _tools(request):
    """Tests marked `toolchain` are skipped, with the reason, where they cannot mean anything."""
    marker = request.node.get_closest_marker("toolchain")
    if marker is None:
        return
    if isolation_backend(Settings.load(provider="none")) != "bubblewrap":
        pytest.skip("bubblewrap is not usable here")
    for tool in marker.args:
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not installed")


class Driver:
    """Gives instructions and answers the questions, as a person at the screen would."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.asked: list = []

    def __call__(self, text: str, project: str | None = None, mode: Mode = Mode.ASSISTED, *, answer: bool | Callable[..., bool] = True, timeout: float = 300) -> Job:
        job = None
        pending: list = []
        ready = threading.Event()

        def decide(approval_id: str, approval) -> None:
            verdict = answer(approval) if callable(answer) else answer
            self.engine.approvals.answer(approval_id, verdict)

        def listen(event) -> None:
            if event.type == "approval.requested":
                approval = event.data["approval"]
                self.asked.append(approval)
                pending.append(approval)
                # From another thread: the job is still inside its request.
                threading.Thread(target=lambda: (ready.wait(), decide(approval["id"], approval)), daemon=True).start()

        stop = self.engine.bus.subscribe(listen)
        try:
            job = self.engine.submit(text, project, mode)
            ready.set()
            return self.engine.wait(job.id, timeout)
        finally:
            stop()


@pytest.fixture
def ask(engine) -> Driver:
    return Driver(engine)


@pytest.fixture
def network(ask, engine) -> Project:
    """A small real project: a neural network in C, generated, compiled and tested."""
    job = ask(NETWORK, mode=Mode.AUTONOMOUS)
    assert job.status == "completed", job.summary
    return engine.project(job.project)


def edit(project: Project, path: str, old: str, new: str) -> None:
    """A change made outside GENII CODE, for example in another editor."""
    target = project.repo / path
    text = target.read_text()
    assert old in text, f"{old!r} is not in {path}"
    target.write_text(text.replace(old, new, 1))


os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")
