"""Blocks a person places in the workflow builder, each run by the engine on real files, pages and programs."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from openpyxl import Workbook, load_workbook

from genii_automater.testenv.app import TestEnvironment
from genii_automater.workflows.builder import Builder

from .conftest import Office


@pytest_asyncio.fixture
async def local(tmp_path: Path) -> AsyncIterator[Office]:
    """Allowed to reach this machine, where the supplier portal runs."""
    o = Office(
        tmp_path / "home", allowed_private_hosts=["127.0.0.1"], desktop_allowed_apps=["xterm"], browser_timeout_ms=5000
    )
    yield o
    await o.dispatcher.stop()
    await o.rt.close()


async def block(office: Office, type: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run one block, approving it if it asks, and return the whole execution."""
    b = Builder("One block", "")
    b.step("it", type, params=params)
    b.output(result="{{ steps.it }}")
    b.complete_when("the block has run", "{{ steps.it }}", "not_empty")
    ex = await office.run(b.build())
    while ex["state"] == "waiting_approval":
        ex = await office.decide(ex)
    return ex


async def result(office: Office, type: str, **params: Any) -> dict[str, Any]:
    ex = await block(office, type, params)
    assert ex["state"] == "completed", ex["error"]
    return dict(ex["outputs"]["result"])


# --- spreadsheets, documents and lists -----------------------------------------------------------


@pytest.fixture
def prices(office: Office) -> Path:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Prices"
    for row in (("Item", "Price"), ("Gauge", 120), ("Sensor", 80), ("Cable", "=B2/10")):
        ws.append(row)
    path = office.workspace.files / "prices.xlsx"
    wb.save(path)
    return path


async def test_cells_are_changed_after_approval_and_can_be_put_back(office: Office, prices: Path) -> None:
    original = prices.read_bytes()
    b = Builder("New prices", "")
    b.step("it", "spreadsheet.update", params={"file": "prices.xlsx", "changes": [
        {"sheet": "Prices", "cell": "B2", "value": 125.5}, {"sheet": "Prices", "cell": "A3", "value": "=HYPERLINK(1)"},
        {"sheet": "Prices", "cell": "B3", "value": None}]})  # fmt: skip
    b.complete_when("the file is written", "{{ steps.it.file }}", "not_empty")
    ex = await office.run(b.build())
    assert ex["state"] == "waiting_approval" and prices.read_bytes() == original
    (ask,) = ex["approvals"]
    assert ask["level"] == 3 and ask["preview"]["changes"][0] == {"cell": "Prices!B2", "before": 120, "after": 125.5}
    ex = await office.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    ws = load_workbook(prices)["Prices"]
    assert (ws["B2"].value, ws["B3"].value, ws["B4"].value) == (125.5, None, "=B2/10")
    assert ws["A3"].value == "=HYPERLINK(1)" and ws["A3"].data_type != "f"  # text from outside never becomes a formula

    report = await office.orc.roll_back(office.approver, ex["id"])
    assert report["undone"] == 1 and prices.read_bytes() == original


async def test_a_sheet_that_is_not_there_is_reported_before_anyone_is_asked(office: Office, prices: Path) -> None:
    change = {"sheet": "Costs", "cell": "B2", "value": 1}
    ex = await block(office, "spreadsheet.update", {"file": "prices.xlsx", "changes": [change]})
    assert ex["state"] == "failed" and "Costs" in ex["error"]["message"] and not ex["approvals"]


async def test_reading_a_spreadsheet(office: Office, prices: Path) -> None:
    out = await result(office, "spreadsheet.read", file="prices.xlsx", limit=2)
    assert out["columns"] == ["Item", "Price"] and out["count"] == 3 and out["truncated"]
    assert out["rows"][0] == {"Item": "Gauge", "Price": 120}


async def test_comparing_documents(office: Office, sample_dir: Path) -> None:
    office.put(sample_dir / "agreement.docx", sample_dir / "welcome.docx", sample_dir / "supplier-form.pdf")
    same = await result(office, "document.compare", first="agreement.docx", second="agreement.docx")
    assert same["identical"] and not same["differences"]
    other = await result(office, "document.compare", first="agreement.docx", second="welcome.docx")
    assert not other["identical"] and other["differences"]
    mixed = await result(office, "document.compare", first="agreement.docx", second="supplier-form.pdf")
    assert not mixed["identical"]
    itself = await result(office, "document.compare", first="supplier-form.pdf", second="supplier-form.pdf")
    assert itself["identical"]


async def test_working_through_a_list(office: Office) -> None:
    orders = [
        {"id": "a", "who": {"region": "North"}, "value": 10},
        {"id": "b", "who": {"region": "South"}, "value": 30.25},
        {"id": "c", "who": {"region": "North"}, "value": 20},
        {"id": "d", "who": {}, "value": 1},
    ]
    out = await result(
        office,
        "transform",
        items=orders,
        where={"all": [{"left": "{{ item.value }}", "op": "gt", "right": 5}]},
        sort_by="value",
        descending=True,
        sum=["value"],
        group_by="who.region",
        map="{{ index }}: {{ item.id }}",
    )
    assert out["items"] == ["0: b", "1: c", "2: a"] and out["totals"] == {"value": 60.25}
    assert {k: len(v) for k, v in out["groups"].items()} == {"South": 1, "North": 2}
    top = await result(office, "transform", items=orders, sort_by="who.region", limit=3, set={"period": "May"})
    assert [r["id"] for r in top["items"]] == ["a", "c", "b"] and top["values"] == {"period": "May"}


async def test_files_are_archived_and_moved_back(office: Office, prices: Path) -> None:
    ex = await block(office, "archive", {"files": ["prices.xlsx"], "folder": "done/2026"})
    assert ex["state"] == "completed", ex["error"]
    moved = office.workspace.files / "done" / "2026" / "prices.xlsx"
    assert moved.is_file() and not prices.exists()
    prices.write_text("a newer file with the same name")
    kept = await office.orc.roll_back(office.approver, ex["id"])
    assert kept["undone"] == 0 and moved.is_file()  # nothing newer is overwritten
    prices.unlink()
    assert (await office.orc.roll_back(office.approver, ex["id"]))["undone"] == 1 and prices.is_file()


# --- the web -------------------------------------------------------------------------------------


async def test_an_api_is_read(local: Office, business: TestEnvironment) -> None:
    url = f"{business.url}/crm/api/customers"
    refused = await block(local, "api.request", {"url": url})
    assert refused["state"] == "failed"  # no credential is ever added by this block
    page = await result(local, "api.request", url=business.url, allowed_domains=["127.0.0.1"])
    assert page["status"] == 200 and page["json"] is None and page["text"]
    other = await block(local, "api.request", {"url": url, "allowed_domains": ["example.com"]})
    assert other["error"]["code"] == "permission_denied"


async def test_a_signed_in_website_is_read_and_a_file_downloaded(local: Office, business: TestEnvironment) -> None:
    site, state = business.url, business.state
    local.rt.secrets.put(local.org, "portal", state.password, local.admin.user_id)
    login = {"url": f"{site}/account/login", "username": state.username, "password": "secret://portal"}
    local.rt.browsers.save_profile(local.org, "visitor", ["127.0.0.1"], False, local.admin.user_id)
    ex = await block(local, "browser.sign_in", {**login, "profile": "visitor"})
    assert ex["state"] == "failed" and "keep sign-ins" in ex["error"]["message"]

    local.rt.browsers.save_profile(local.org, "orders", ["127.0.0.1"], True, local.admin.user_id)
    ex = await block(local, "browser.sign_in", {**login, "profile": "orders"})
    assert ex["state"] == "completed", ex["error"]
    assert state.password not in str(ex)

    orders = {"url": f"{site}/account/orders", "profile": "orders"}
    read = await result(local, "browser.read", **orders, next_page={"text": "Next page"})
    assert len(read["tables"][0]["rows"]) == 24
    out = await result(
        local,
        "browser.action",
        **orders,
        steps=[
            {"action": "click", "target": {"text": "Next page"}},
            {"action": "wait_for", "value": "ORD-1012"},
            {"action": "read_table"},
            {"action": "download", "target": {"text": "Download all orders"}},
        ],
        expect={"url_contains": "p=2", "no_errors": True},
    )
    assert out["tables"][0]["rows"][0][0] == "ORD-1010" and out["expectation"]["ok"]
    (file,) = out["downloads"]
    assert str(local.settings.home) not in str(out)
    assert local.workspace.resolve(file).read_text().count("\n") == 25


async def test_a_consequential_button_needs_its_own_block(local: Office, business: TestEnvironment) -> None:
    close = {"action": "click", "target": {"visual": "Close period"}}
    params = {"url": f"{business.url}/legacy", "steps": [close]}
    ex = await block(local, "browser.action", params)
    assert ex["state"] == "failed" and ex["error"]["code"] == "permission_denied"

    b = Builder("Close the period", "")
    b.step("it", "browser.commit", params={**params, "expect": {"text": "Period closed"}})
    b.complete_when("closed", "{{ steps.it.expectation.ok }}", "is_true")
    ex = await local.run(b.build())
    assert ex["state"] == "waiting_approval"
    (ask,) = ex["approvals"]
    assert ask["level"] == 4 and ask["preview"]["steps"] == ["click 'Close period'"]
    ex = await local.decide(ex)
    assert ex["state"] == "completed", ex["error"]

    missing = {"url": f"{business.url}/legacy", "steps": [{"action": "wait_for", "value": "Never shown"}]}
    ex = await block(local, "browser.action", missing)
    assert ex["state"] == "failed" and "Never shown" in ex["error"]["message"]

    # The button was pressed but the page did not show the expected result: a person has to say what happened.
    unclear = {**params, "expect": {"text": "Period closed and posted"}}
    b = Builder("Close another period", "")
    b.step("it", "browser.commit", params=unclear)
    b.complete_when("closed", "{{ steps.it.expectation.ok }}", "is_true")
    ex = await local.decide(await local.run(b.build()))
    assert ex["state"] == "waiting_input", ex["error"]
    question = next(a for a in ex["approvals"] if a["state"] == "pending")["preview"]
    assert "page shows 'Period closed and posted'" in question["message"] and question["screenshots"]


async def test_reading_a_web_form(local: Office, business: TestEnvironment) -> None:
    out = await result(local, "browser.analyse_form", url=f"{business.url}/portal/register/1")
    assert out["fields"] > 5 and "Registered company name" in str(out["form"])


# --- the desktop ---------------------------------------------------------------------------------


@pytest.mark.desktop
async def test_a_desktop_program_produces_a_file(local: Office) -> None:
    actions = [
        {"kind": "launch", "app": "xterm", "window": "xterm"},
        {"kind": "type", "text": "echo Stock counted > count.txt\n"},
        {"kind": "wait", "seconds": 1},
    ]
    out = await result(local, "desktop.action", actions=actions, produces=["count.txt"])
    assert local.workspace.resolve(out["files"][0]).read_text() == "Stock counted\n" and out["screenshots"]
    ex = await block(local, "desktop.action", {"actions": actions, "produces": ["missing.txt"]})
    assert ex["state"] == "failed" and "missing.txt" in ex["error"]["message"]
