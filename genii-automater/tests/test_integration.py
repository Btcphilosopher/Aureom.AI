"""Whole jobs, from a plan or template to the finished files, against the local business environment."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from docx import Document
from openpyxl import load_workbook

from genii_automater.core.planner import Planner
from genii_automater.documents.extraction import load_document
from genii_automater.testenv import samples
from genii_automater.testenv.app import TestEnvironment
from genii_automater.workflows import templates

from .conftest import Office, steps

ANSWERS = {
    "text": "None",
    "multiline": "None",
    "date": "2027-01-15",
    "number": 1,
    "integer": 1,
    "currency": 1000,
    "checkbox": False,
}


def answer(preview: dict[str, Any], **known: Any) -> dict[str, Any]:
    """What a person would type for each question, preferring what was found."""
    out = {}
    for q in preview["fields"]:
        if q["name"] in known:
            out[q["name"]] = known[q["name"]]
        elif q["found"] not in (None, ""):
            out[q["name"]] = q["found"]
        elif q["options"]:
            out[q["name"]] = q["options"][0]["value"]
        elif q["required"]:
            out[q["name"]] = ANSWERS.get(q["type"], "None")
    return out


def text_of(path: Path) -> str:
    return load_document(path).text


def pending(ex: dict[str, Any]) -> dict[str, Any]:
    return next(a for a in ex["approvals"] if a["state"] == "pending")


async def test_files_forms_ask_a_person_and_are_reviewed(office: Office, sample_dir: Path) -> None:
    office.put(
        sample_dir / "company.xlsx", sample_dir / "supplier-form.pdf", sample_dir / "supplier-form.docx", to="in"
    )
    plan = await Planner(office.rt).plan(
        office.operator, "complete these forms using the company spreadsheet", files=["in"]
    )
    ex = await office.run(plan.definition, plan.default_inputs)
    asked = 0
    while ex["state"] == "waiting_input":
        asked += 1
        q = pending(ex)
        assert all(f["reason"] for f in q["preview"]["fields"]), q["preview"]
        office.orc.decide(office.operator, q["id"], approve=True, response=answer(q["preview"]))
        ex = await office.settle(ex["id"])
    assert asked == 1 and ex["state"] == "waiting_approval", ex["error"]
    shown = pending(ex)["preview"]
    assert "Harrowmere" in str(shown) and "attestations" in str(shown)
    ex = await office.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    done = [office.workspace.resolve(f["file"]) for f in ex["outputs"]["forms"]]
    assert {p.suffix for p in done} == {".pdf", ".docx"}
    assert "Harrowmere" in " ".join(
        p.text for p in Document(str(next(p for p in done if p.suffix == ".docx"))).element.body.iter() if p.text
    )


async def test_a_web_form_is_prepared_approved_and_submitted(
    tmp_path: Path, business: TestEnvironment, sample_dir: Path
) -> None:
    office = Office(tmp_path / "h", allowed_private_hosts=["127.0.0.1", "localhost"])
    office.put(sample_dir / "company.xlsx", sample_dir / "supplier-form.pdf")
    d = templates.web_form(
        url=f"{business.url}/portal/register/1",
        domains=["127.0.0.1"],
        submit=True,
        attachments={"insurance": "supplier-form.pdf"},
    )
    before = len(business.state.registrations)
    ex = await office.run(d, {"source": "company.xlsx"})
    while ex["state"] == "waiting_input":
        q = pending(ex)
        office.orc.decide(office.operator, q["id"], approve=True, response=answer(q["preview"]))
        ex = await office.settle(ex["id"])
    assert ex["state"] == "waiting_approval", (ex["error"], steps(ex))
    assert len(business.state.registrations) == before  # nothing has been submitted yet
    ask = pending(ex)
    assert ask["level"] == 4
    declarations = {a["field"]: True for a in ask["preview"].get("attestations", [])}
    ex = await office.decide(ex, response={"attestations": declarations})
    assert ex["state"] == "completed", ex["error"]
    assert len(business.state.registrations) == before + 1
    assert ex["outputs"]["reference"] in str(business.state.registrations)
    assert str(office.settings.home) not in str([ask["preview"], ex])  # where files live on the server stays private
    await office.dispatcher.stop()
    await office.rt.close()


async def test_a_sales_report_in_word_pdf_and_excel(office: Office, sample_dir: Path) -> None:
    files = office.put(*sorted((sample_dir / "sales").iterdir()), to="sales")
    plan = await Planner(office.rt).plan(
        office.operator,
        "prepare a weekly sales report from these workbooks and send it to me for approval",
        files=files,
    )
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "waiting_approval", ex["error"]
    ex = await office.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    made = [office.workspace.resolve(p) for p in [ex["outputs"]["workbook"], *ex["outputs"]["reports"]]]
    assert {p.suffix for p in made} == {".xlsx", ".docx", ".pdf"}
    text = text_of(next(p for p in made if p.suffix == ".pdf"))
    assert "Weekly sales report" in str(text) and "South" in str(text)
    assert len(Document(str(next(p for p in made if p.suffix == ".docx"))).inline_shapes) >= 2


async def test_email_replies_become_drafts_and_nothing_is_sent(office: Office) -> None:
    folder = office.workspace.files / "mail"
    office.rt.connectors.add(
        office.org, office.admin.user_id, "mail", "maildir", {"address": "ops@northgate.example", "path": str(folder)}
    )
    samples.fill_mailbox(office.rt.connectors.get(office.org, "mail").provider(), "ops@northgate.example")
    plan = await Planner(office.rt).plan(office.operator, "identify emails requiring a response and prepare drafts")
    assert plan.permission_level == 2
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "completed", ex["error"]
    drafts = ex["outputs"]["drafts"]
    assert drafts and all(d["to"] for d in drafts)


ONBOARDING = templates.customer_onboarding(agreement="templates/agreement.docx", letter="templates/welcome.docx")


def onboarding(tmp_path: Path, business: TestEnvironment, sample_dir: Path, **record: Any) -> Office:
    office = Office(tmp_path / "h", allowed_private_hosts=["127.0.0.1", "localhost"])
    office.rt.secrets.put(office.org, "crm", business.state.crm_token, office.admin.user_id)
    office.rt.connectors.add(office.org, office.admin.user_id, "crm", "rest", business.crm_connector())
    office.rt.connectors.add(office.org, office.admin.user_id, "mail", "imap_smtp", business.mail_connector())
    office.put(sample_dir / "welcome.docx", sample_dir / "agreement.docx", to="templates")
    import json

    (office.workspace.files / "customer.json").write_text(json.dumps({**samples.CUSTOMER, **record}))
    return office


async def test_customer_onboarding(tmp_path: Path, business: TestEnvironment, sample_dir: Path) -> None:
    office = onboarding(tmp_path, business, sample_dir)
    mails, customers = len(business.state.mail), len(business.state.customers)
    ex = await office.run(ONBOARDING, {"record": "customer.json"})
    assert ex["state"] == "waiting_approval", (ex["error"], steps(ex))
    assert (len(business.state.mail), len(business.state.customers)) == (mails, customers)
    ask = pending(ex)
    assert ask["level"] == 4 and samples.CUSTOMER["company_name"] in ask["title"]
    ex = await office.decide(ex)
    assert ex["state"] == "completed", ex["error"]
    assert (len(business.state.mail), len(business.state.customers)) == (mails + 1, customers + 1)
    assert ex["outputs"]["reference"] in business.state.customers
    sent = business.state.mail[-1]
    assert sent["To"] == samples.CUSTOMER["email"] and next(sent.iter_attachments()).get_filename().endswith(".pdf")
    letter = Document(str(office.workspace.resolve(ex["outputs"]["letter"])))
    assert ex["outputs"]["reference"] in " ".join(p.text for p in letter.paragraphs)
    report = str(text_of(office.workspace.resolve(next(f for f in ex["outputs"]["audit"] if f.endswith(".pdf")))))
    assert "Ines Kaur" in report and "Create the customer in the CRM" in report

    again = await office.run(ONBOARDING, {"record": "customer.json"})  # the same customer a second time
    assert (
        again["state"] == "completed" and steps(again)["create"] == "skipped" and steps(again)["already"] == "completed"
    )
    assert (len(business.state.mail), len(business.state.customers)) == (mails + 1, customers + 1)
    await office.dispatcher.stop()
    await office.rt.close()


async def test_a_rejected_onboarding_changes_nothing(
    tmp_path: Path, business: TestEnvironment, sample_dir: Path
) -> None:
    office = onboarding(tmp_path, business, sample_dir, registration_number="REJ-1")
    mails, customers = len(business.state.mail), len(business.state.customers)
    ex = await office.run(ONBOARDING, {"record": "customer.json"})
    ex = await office.decide(ex, approve=False, reason="wrong plan")
    assert ex["state"] == "rejected"
    assert (len(business.state.mail), len(business.state.customers)) == (mails, customers)
    await office.dispatcher.stop()
    await office.rt.close()


async def test_smaller_document_jobs(office: Office, sample_dir: Path) -> None:
    office.put(
        sample_dir / "company.xlsx",
        sample_dir / "supplier-form.pdf",
        sample_dir / "flat-form.pdf",
        sample_dir / "welcome.docx",
        to="mix",
    )
    p = Planner(office.rt)
    plan = await p.plan(office.operator, "read and sort the documents in this folder", files=["mix"])
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "completed", ex["error"]
    sheet = load_workbook(office.workspace.resolve(ex["outputs"]["workbook"])).active
    assert sheet is not None and sheet.max_row >= 5

    plan = await p.plan(office.operator, "merge these pdfs", files=["mix"])
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "completed", ex["error"]
    assert len(ex["outputs"]["files"]) == 1

    (office.workspace.files / "people.csv").write_text(
        "contact_name,company_name,plan,start_date,customer_reference\nIda Lund,Lund AS,Basic,2027-02-01,C-1\nRaj Bose,Bose Ltd,Plus,2027-03-01,C-2\n"
    )
    plan = await p.plan(
        office.operator,
        "write a letter from this template for every row of the spreadsheet",
        files=["mix/welcome.docx", "people.csv"],
    )
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "completed" and len(ex["outputs"]["files"]) == 2, ex["error"]


@pytest.mark.libreoffice
async def test_converting_files(office: Office, sample_dir: Path) -> None:
    files = office.put(sample_dir / "company.xlsx", sample_dir / "welcome.docx")
    plan = await Planner(office.rt).plan(office.operator, "convert these files to pdf", files=files)
    ex = await office.run(plan.definition, plan.default_inputs)
    assert ex["state"] == "completed", ex["error"]
    assert all(f.endswith(".pdf") for f in ex["outputs"]["files"])


@pytest.mark.redis
@pytest.mark.postgres
async def test_runs_on_a_worker_with_postgres_and_redis(tmp_path: Path, sample_dir: Path) -> None:
    """The API side only queues; a separate worker process does the work and reports back over Redis."""
    import asyncio

    from sqlalchemy import create_engine, make_url

    from genii_automater.core.dispatch import CeleryDispatcher

    base, redis = os.environ.get("GENII_TEST_POSTGRES_URL"), os.environ.get("GENII_TEST_REDIS_URL")
    if not base or not redis:
        pytest.skip("GENII_TEST_POSTGRES_URL and GENII_TEST_REDIS_URL are not set")
    name = f"genii_worker_{os.getpid()}"
    server = create_engine(base, isolation_level="AUTOCOMMIT")
    with server.connect() as c:
        c.exec_driver_sql(f"create database {name}")
    url = make_url(base).set(database=name).render_as_string(hide_password=False)
    redis = redis.rsplit("/", 1)[0] + "/7"
    env = {
        **os.environ, "GENII_HOME": str(tmp_path / "h"), "GENII_DATABASE_URL": url, "GENII_REDIS_URL": redis, "GENII_QUEUE_BACKEND": "celery", "GENII_LLM_PROVIDER": "none",
    }  # fmt: skip
    worker = None
    try:
        office = Office(tmp_path / "h", database_url=url, redis_url=redis, queue_backend="celery")
        office.orc.dispatcher = CeleryDispatcher(office.rt)
        folder = office.put(*sorted((sample_dir / "invoices").iterdir()), to="inv")
        worker = subprocess.Popen(  # noqa: ASYNC220
            [sys.executable, "-m", "genii_automater.main", "worker", "--concurrency", "2"],
            env=env,
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        automation = office.orc.create(office.operator, templates.invoice_processing())
        async with office.rt.events.subscribe(office.org) as queue:
            await asyncio.sleep(0.2)
            ex = office.orc.start(office.operator, automation["id"], {"folder": "files/inv"})
            end = time.monotonic() + 60
            while ex["state"] in ("pending", "running") and time.monotonic() < end:
                await asyncio.sleep(0.2)
                ex = office.orc.execution(office.operator, ex["id"])
            heard = []
            while not queue.empty():
                heard.append(queue.get_nowait()["type"])
        assert ex["state"] == "completed", ex["error"] or (worker.kill(), worker.communicate()[0].decode()[-3000:])
        assert len(folder) == 8 and heard and office.rt.audit.verify(office.org)["intact"]
        await office.rt.close()
    finally:
        if worker:
            worker.terminate()
            worker.wait(20)
        with server.connect() as c:
            c.exec_driver_sql(f"drop database {name} with (force)")
        server.dispose()
