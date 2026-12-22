"""The control centre in a real browser, against a real server: what a person does from the first sign-in on."""

from __future__ import annotations

import io
import json
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import openpyxl
import pytest
import uvicorn
from playwright.sync_api import Browser, Page, expect, sync_playwright
from sqlalchemy import select

from genii_automater.api.app import create_app
from genii_automater.config import Settings
from genii_automater.storage.models import Organisation
from genii_automater.testenv import samples
from genii_automater.testenv.app import TestEnvironment
from genii_automater.workflows.definition import WorkflowDefinition

DIST = Path(__file__).parents[1] / "frontend" / "dist" / "index.html"
pytestmark = pytest.mark.skipif(not DIST.exists(), reason="the control centre has not been built (npm run build)")
PASSWORD = "a long enough password"


class Site:
    def __init__(self, home: Path) -> None:
        settings = Settings(home=home, _env_file=None, llm_provider="none", scheduler_seconds=0.2, allowed_private_hosts=["127.0.0.1"])  # type: ignore[call-arg]  # fmt: skip
        self.app = create_app(settings)
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=0, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> Site:
        self.thread.start()
        while not self.server.started:
            assert self.thread.is_alive()
            time.sleep(0.02)
        port = self.server.servers[0].sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.code = self.app.state.auth.setup_code
        return self

    def __exit__(self, *_: object) -> None:
        self.server.should_exit = True
        self.thread.join(20)


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    with sync_playwright() as p:
        b = p.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    with Site(tmp_path / "home") as s:
        yield s


@pytest.fixture
def page(browser: Browser, site: Site) -> Iterator[Page]:
    """Signed in as the first administrator. Any script error or refused request on the way fails the test."""
    context = browser.new_context(viewport={"width": 1360, "height": 900}, locale="en-GB", accept_downloads=True)
    p = context.new_page()
    p.set_default_timeout(8_000)
    wrong: list[str] = []
    p.on("pageerror", lambda e: wrong.append(str(e)))
    p.on("console", lambda m: wrong.append(m.text) if m.type == "error" and "401" not in m.text else None)
    p.goto(f"{site.url}/#setup={site.code}")
    p.get_by_label("Organisation").fill("Aster & Vale")
    p.get_by_label("Your name").fill("Ada Byron")
    p.get_by_label("Email").fill("ada@example.test")
    p.get_by_label("Password").fill(PASSWORD)
    p.get_by_role("button", name="Set up").click()
    expect(p.get_by_role("heading", name="Hello, Ada")).to_be_visible()
    assert site.code not in p.url
    yield p
    context.close()
    assert not wrong, wrong


def call(page: Page, method: str, path: str, body: Any = None) -> Any:
    origin = "/".join(page.url.split("/")[:3])
    r = page.request.fetch(f"{origin}/api/v1{path}", method=method, headers={"x-genii": "1", "content-type": "application/json"}, data=None if body is None else json.dumps(body))  # fmt: skip
    assert r.ok, r.text()
    return r.json() if r.status != 204 else None


def put(page: Page, *paths: Path, folder: str) -> None:
    """Files in a folder of the workspace, sent with the browser's own session."""
    origin = "/".join(page.url.split("/")[:3])
    cookies = {c["name"]: c["value"] for c in page.context.cookies()}
    files = [("files", (p.name, p.read_bytes())) for p in paths]
    r = httpx.post(f"{origin}/api/v1/files", headers={"x-genii": "1"}, cookies=cookies, files=files, data={"folder": folder})  # fmt: skip
    assert r.is_success, r.text


def test_from_an_instruction_to_a_finished_workbook(page: Page, sample_dir: Path) -> None:
    page.get_by_label("What should be done?").fill(
        "Extract every invoice from this folder and produce an Excel summary"
    )
    page.locator("input[type=file]").set_input_files(sorted((sample_dir / "invoices").iterdir()))
    expect(page.locator(".slip .chip").first).to_be_visible()
    page.get_by_role("button", name="Show the plan").click()

    # The plan says what it will do before anything has run.
    expect(page.get_by_role("heading", name="New automation")).to_be_visible()
    expect(page.get_by_text("Highest level")).to_be_visible()
    assert call(page, "GET", "/executions") == []

    page.get_by_role("button", name="Approve and run").click()
    expect(page.locator(".page-head").get_by_text("Completed")).to_be_visible()
    link = page.locator(".chip", has_text=".xlsx").first
    with page.expect_download() as d:
        link.get_by_role("link", name="Download").click()
    book = openpyxl.load_workbook(io.BytesIO(Path(d.value.path()).read_bytes()))
    assert len(book.sheetnames) > 1

    # A step opens to show what it read and what was checked.
    page.get_by_role("button", name="Read and check each invoice").click()
    expect(page.get_by_text("Result", exact=True).first).to_be_visible()
    page.get_by_role("tab", name="Audit trail").click()
    expect(page.get_by_text("Execution completed")).to_be_visible()


def test_a_form_with_gaps_asks_instead_of_guessing(page: Page, sample_dir: Path) -> None:
    page.get_by_role("link", name="Form Engine").click()
    for name, file in (("Choose a file", "supplier-form.pdf"), ("Choose files", "company.xlsx")):
        page.get_by_role("button", name=name).click()
        dialog = page.get_by_role("dialog")
        dialog.locator("input[type=file]").set_input_files(sample_dir / file)
        dialog.get_by_label(f"Choose {file}").check()
        dialog.get_by_role("button", name=f"Use {file}").click()
    page.get_by_role("button", name="Prepare the form").click()

    expect(page.get_by_text("to settle before the form is complete")).to_be_visible()
    row = page.get_by_role("row").filter(has_text="Registered company name")
    expect(row).to_contain_text("company.xlsx, Company Details!B1")  # every value names its source
    question = page.locator(".panel.attention")
    expect(question).to_contain_text("Insurance expiry date")
    question.get_by_label("Insurance expiry date").fill("31/03/2027")
    question.get_by_role("button", name="Add to the form").click()
    expect(page.get_by_text("Everything required is there")).to_be_visible()
    expect(page.get_by_text("Left for a person to declare")).to_be_visible()
    expect(page.locator(".pictures img").first).to_be_visible()


def test_building_changing_and_testing_a_workflow(page: Page, sample_dir: Path) -> None:
    page.get_by_role("link", name="Workflow Builder").click()
    page.get_by_role("dialog").get_by_role("listitem").filter(has_text="Read and sort documents").get_by_role("button", name="Use").click()  # fmt: skip
    title = page.locator("#flow-name")
    expect(title).to_have_value("Read and sort documents")
    title.fill("Sort the post")
    expect(page.get_by_text("Ready to run")).to_be_visible()

    # A new step is connected to the last one. Until it has what it needs, the workflow cannot run.
    before = page.locator(".react-flow__node").count()
    page.get_by_role("complementary", name="Blocks").get_by_role("button", name="Notification").click()
    expect(page.locator(".react-flow__node")).to_have_count(before + 1)
    expect(page.get_by_text("to settle")).to_be_visible()
    expect(page.get_by_role("button", name="Run", exact=True)).to_be_disabled()
    page.get_by_role("complementary", name="Settings").get_by_label("Title").fill("The post is sorted")
    expect(page.get_by_text("Ready to run")).to_be_visible()

    page.get_by_role("button", name="Preview").click()
    expect(page.get_by_role("dialog")).to_contain_text("Highest level")
    page.keyboard.press("Escape")

    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.get_by_text("Version 1", exact=True)).to_be_visible()
    title.fill("Sort the morning post")
    expect(page.get_by_text("Version 1, changed")).to_be_visible()

    # Leaving with unsaved work asks first.
    page.get_by_role("link", name="Memory").click()
    page.get_by_role("dialog").get_by_role("button", name="Stay here").click()
    page.keyboard.press("Control+s")
    expect(page.get_by_text("Version 2", exact=True)).to_be_visible()

    page.get_by_role("button", name="Versions").click()
    page.get_by_role("dialog").get_by_role("listitem").filter(has_text="Created").get_by_role("button", name="Open").click()  # fmt: skip
    expect(title).to_have_value("Sort the post")
    page.get_by_role("button", name="Undo").click()
    expect(title).to_have_value("Sort the morning post")

    put(page, sample_dir / "company.xlsx", sample_dir / "supplier-form.pdf", folder="post")
    page.get_by_role("button", name="Test", exact=True).click()
    page.get_by_role("button", name="Choose a folder").click()
    chooser = page.get_by_role("dialog", name="Choose a folder")
    chooser.get_by_label("Choose post").check()
    chooser.get_by_role("button", name="Use post").click()
    page.get_by_role("dialog", name="Test run").get_by_role("button", name="Test", exact=True).click()
    expect(page.locator(".page-head").get_by_text("Completed")).to_be_visible()
    expect(page.locator(".page-head").get_by_text("Test run")).to_be_visible()


def test_a_workflow_file_is_opened_and_saved(page: Page, tmp_path: Path) -> None:
    example = Path(__file__).parents[1] / "examples" / "invoice_processing" / "workflow.json"
    broken = tmp_path / "broken.json"
    broken.write_text("{}")
    page.goto(page.url.rstrip("/") + "/builder")
    dialog = page.get_by_role("dialog", name="Start from")
    dialog.locator("input[type=file]").set_input_files(broken)
    expect(dialog.get_by_role("alert")).to_have_text("This file does not hold a workflow")
    dialog.locator("input[type=file]").set_input_files(example)
    expect(page.locator(".react-flow__node")).to_have_count(3)
    expect(page.get_by_text("Ready to run")).to_be_visible()
    page.locator(".react-flow__node").filter(has_text="Read and check each invoice").click()
    expect(page.get_by_role("complementary", name="Settings").get_by_label("Name")).to_have_value(
        "Read and check each invoice"
    )
    with page.expect_download() as d:
        page.get_by_role("button", name="Save as a file").click()
    assert d.value.suggested_filename == "Invoice processing.json"
    kept = json.loads(Path(d.value.path()).read_text())
    assert WorkflowDefinition.model_validate(kept).nodes[1].type == "invoice.extract"


def test_nothing_is_changed_before_the_shown_content_is_approved(
    page: Page, site: Site, tmp_path: Path, sample_dir: Path
) -> None:
    with TestEnvironment() as env:
        call(page, "POST", "/secrets", {"name": "crm", "value": env.state.crm_token})
        call(page, "POST", "/connectors", {"name": "crm", "kind": "rest", "config": env.crm_connector()})
        call(page, "POST", "/connectors", {"name": "mail", "kind": "imap_smtp", "config": env.mail_connector()})
        page.get_by_role("link", name="Integrations").click()
        page.get_by_role("listitem").filter(has_text="REST API").get_by_role("button", name="Check").click()
        expect(page.get_by_role("listitem").filter(has_text="REST API").get_by_text("Working")).to_be_visible()

        # A person starts the onboarding of a customer from its record.
        record = tmp_path / "new-customer.json"
        record.write_text(json.dumps(samples.CUSTOMER))
        put(page, record, sample_dir / "agreement.docx", sample_dir / "welcome.docx", folder="new")
        template = next(t for t in call(page, "GET", "/workflows/templates") if t["id"] == "customer_onboarding")
        made = call(page, "POST", "/automations", {"definition": {**template["definition"], "trigger": None}})
        page.goto(f"{site.url}/automations/{made['id']}")
        page.get_by_role("button", name="Run", exact=True).click()
        for label, name in {
            "New customer record": record.name,
            "agreement template": "agreement.docx",
            "letter template": "welcome.docx",
        }.items():
            page.get_by_role("button", name=f"{label} Choose a file").click()
            chooser = page.get_by_role("dialog", name="Choose a file")
            chooser.get_by_role("button", name="new", exact=True).click()
            chooser.get_by_label(f"Choose {name}").check()
            chooser.get_by_role("button", name=f"Use {name}").click()
        page.get_by_role("dialog").get_by_role("button", name="Run", exact=True).click()

        # The run stops by itself, shows what it is about to do, and has done none of it.
        request = page.locator(".panel.attention")
        expect(request).to_contain_text(samples.CUSTOMER["registration_number"])
        expect(request).to_contain_text("Create the customer in the CRM")
        expect(request).to_contain_text("Send the welcome email")
        assert not env.state.customers and not env.state.mail
        expect(page.locator(".rail .tally")).to_have_text("1")

        page.get_by_role("link", name="Approval Queue").click()
        page.get_by_role("button", name="Approve", exact=True).click()
        expect(page.get_by_text("Nothing is waiting for a decision.")).to_be_visible()
        page.get_by_role("link", name="Execution History").click()
        page.get_by_role("link", name="Customer onboarding").click()
        expect(page.locator(".page-head").get_by_text("Completed")).to_be_visible()
        assert [c["registration_number"] for c in env.state.customers.values()] == [
            samples.CUSTOMER["registration_number"]
        ]
        assert len(env.state.mail) == 1


def test_a_viewer_can_look_but_not_act(page: Page, site: Site, browser: Browser) -> None:
    person = {"email": "vik@example.test", "name": "Vik Holm", "role": "viewer", "password": PASSWORD}
    page.get_by_role("link", name="Settings").click()
    page.get_by_role("tab", name="People").click()
    page.get_by_role("button", name="Add a person").click()
    dialog = page.get_by_role("dialog")
    dialog.get_by_label("Name").fill(person["name"])
    dialog.get_by_label("Email").fill(person["email"])
    dialog.get_by_label("Role").select_option("viewer")
    dialog.get_by_label("First password").fill(PASSWORD)
    dialog.get_by_role("button", name="Add", exact=True).click()
    expect(page.get_by_role("cell", name=person["email"])).to_be_visible()

    other = browser.new_page()
    other.goto(site.url)
    other.get_by_label("Email").fill(person["email"])
    other.get_by_label("Password").fill("not the password")
    other.get_by_role("button", name="Sign in").click()
    expect(other.locator(".note.critical")).to_be_visible()
    other.get_by_label("Password").fill(PASSWORD)
    other.get_by_role("button", name="Sign in").click()
    expect(other.get_by_role("heading", name="Hello, Vik")).to_be_visible()
    expect(other.get_by_label("What should be done?")).to_have_count(0)
    other.goto(f"{site.url}/settings")
    expect(other.get_by_role("tab", name="Rules")).to_be_visible()
    expect(other.get_by_role("tab", name="People")).to_have_count(0)
    other.close()


def test_a_batch_is_approved_as_one_table(page: Page, site: Site, sample_dir: Path) -> None:
    put(page, *sorted((sample_dir / "invoices").iterdir()), folder="invoices")
    with TestEnvironment() as env:
        rt, me = site.app.state.rt, call(page, "GET", "/auth/me")["user_id"]
        with rt.db.session() as db:
            org = db.scalars(select(Organisation.id)).one()
        rt.secrets.put(org, "accounting", env.state.crm_token, me)
        rt.connectors.add(org, me, "books", "rest", env.accounting_connector())
        say = "Extract the information from these invoices and enter it into our accounting system."
        made = call(page, "POST", "/automations", {"instruction": say, "files": ["invoices"]})
        call(page, "POST", f"/automations/{made['id']}/plan/approve")
        call(page, "POST", f"/automations/{made['id']}/run", {"inputs": made["default_inputs"]})
        page.goto(f"{site.url}/approvals")
        page.get_by_text("Enter the checked invoices").first.click(timeout=60_000)
        table = page.locator("table.dense")
        expect(table.locator("tbody tr")).to_have_count(5)
        # The amount to be paid is in view without scrolling sideways.
        panel, amount = page.locator(".scroll:has(table.dense)").bounding_box(), table.get_by_text("5578.1").bounding_box()  # fmt: skip
        assert panel and amount and amount["x"] + amount["width"] <= panel["x"] + panel["width"]
        assert not env.state.bills
        page.get_by_role("button", name="Approve").click()
        expect(page.get_by_text("Nothing is waiting", exact=False).first).to_be_visible(timeout=30_000)
        for _ in range(100):
            if len(env.state.bills) == 5:
                break
            page.wait_for_timeout(100)
        assert len(env.state.bills) == 5
