from __future__ import annotations

import shutil
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio

from genii_automater.config import Settings
from genii_automater.core.dispatch import LocalDispatcher
from genii_automater.core.orchestrator import Orchestrator
from genii_automater.core.runtime import Runtime
from genii_automater.storage.repositories import Accounts
from genii_automater.testenv import samples
from genii_automater.testenv.app import TestEnvironment
from genii_automater.workflows.engine import Engine


@pytest.fixture(scope="session")
def sample_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Every sample file, generated once. Tests must treat this folder as read-only."""
    root = tmp_path_factory.mktemp("samples")
    samples.company_workbook(root / "company.xlsx")
    samples.supplier_form_pdf(root / "supplier-form.pdf")
    samples.flat_form_pdf(root / "flat-form.pdf")
    samples.supplier_form_xlsx(root / "supplier-form.xlsx")
    samples.supplier_form_docx(root / "supplier-form.docx")
    samples.welcome_template(root / "welcome.docx")
    samples.agreement_template(root / "agreement.docx")
    samples.invoices(root / "invoices")
    samples.sales_workbooks(root / "sales")
    return root


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    missing = {
        "libreoffice": shutil.which("soffice") is None,
        "desktop": shutil.which("Xvfb") is None or shutil.which("xdotool") is None,
    }
    for item in items:
        for mark, absent in missing.items():
            if absent and item.get_closest_marker(mark):
                item.add_marker(pytest.mark.skip(reason=f"{mark} tools are not installed"))


class Office:
    """One installation with an organisation, its people and a dispatcher, as tests use it."""

    def __init__(self, home: Path, **settings: Any) -> None:
        self.settings = Settings(home=home, _env_file=None, llm_provider="none", **settings)  # type: ignore[call-arg]
        self.rt = Runtime(self.settings)
        self.rt.db.create_all()
        self.accounts = Accounts(self.rt.db)
        self.org = self.accounts.create_org("Aster & Vale")
        self.admin = self.accounts.create_user(self.org, "ada@example.test", "Ada Byron", "admin")
        self.operator = self.accounts.create_user(self.org, "omar@example.test", "Omar Reyes", "operator")
        self.approver = self.accounts.create_user(self.org, "ines@example.test", "Ines Kaur", "approver")
        self.viewer = self.accounts.create_user(self.org, "vik@example.test", "Vik Holm", "viewer")
        self.engine = Engine(self.rt)
        self.dispatcher = LocalDispatcher(self.engine)
        self.orc = Orchestrator(self.rt, self.dispatcher)
        self.workspace = self.rt.workspace(self.org)

    def put(self, *paths: Path, to: str = "") -> list[str]:
        return [self.workspace.relative(self.workspace.import_file(p, to)) for p in paths]

    async def run(
        self, definition: Any, inputs: dict[str, Any] | None = None, who: Any = None, **kw: Any
    ) -> dict[str, Any]:
        """Create, start, and go on until the run finishes or waits for a person."""
        who = who or self.operator
        automation = self.orc.create(self.operator, definition)
        ex = self.orc.start(who, automation["id"], inputs, **kw)
        return await self.settle(ex["id"])

    async def settle(self, execution_id: str) -> dict[str, Any]:
        await self.dispatcher.wait_idle()
        return self.orc.execution(self.operator, execution_id)

    async def decide(self, ex: dict[str, Any], approve: bool = True, who: Any = None, **kw: Any) -> dict[str, Any]:
        pending = [a for a in ex["approvals"] if a["state"] == "pending"]
        assert len(pending) == 1, pending
        self.orc.decide(who or self.approver, pending[0]["id"], approve=approve, **kw)
        return await self.settle(ex["id"])


def steps(ex: dict[str, Any]) -> dict[str, str]:
    return {s["key"]: s["state"] for s in ex["steps"]}


@pytest_asyncio.fixture
async def office(tmp_path: Path) -> AsyncIterator[Office]:
    o = Office(tmp_path / "home")
    yield o
    await o.dispatcher.stop()
    await o.rt.close()


@pytest.fixture(scope="session")
def business() -> Iterator[TestEnvironment]:
    """The local supplier portal, CRM and mail server."""
    with TestEnvironment() as env:
        yield env
