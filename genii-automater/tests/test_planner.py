"""Natural-language instructions: what is understood, what is shown, and what a model may not do."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from genii_automater.core.errors import PlanningFailed
from genii_automater.core.planner import ModelPlan, Planner
from genii_automater.intelligence.model_router import AnthropicProvider, ModelRouter
from genii_automater.intelligence.task_interpreter import interpret
from genii_automater.testenv.app import TestEnvironment

from .conftest import Office
from .test_connectors import connect_crm


@pytest.mark.parametrize(("words", "kind", "cron"), [
    ("complete these supplier registration forms using the company spreadsheet", "forms", None),
    ("extract every invoice from this folder and produce an Excel summary", "invoices", None),
    ("prepare a weekly sales report from these workbooks", "report", None),
    ("identify emails requiring a response and prepare drafts", "email_replies", None),
    ("update the CRM with the approved customer information", "crm_update", None),
    ("create a recurring monthly management report", "report", "0 9 1 * *"),
    ("Every Friday, prepare the weekly operational report and send it to me for approval.", "report", "0 9 * * 5"),
    ("every weekday at 7:30am read the documents in this folder and summarise them", "read_documents", "30 7 * * 1-5"),
    ("On the 15th of every month at 5pm extract the invoices", "invoices", "0 17 15 * *"),
    ("merge these pdfs", "merge_pdf", None),
    ("Complete these 40 application forms using the information in this spreadsheet.", "forms", None),
    ("Extract the information from these invoices and enter it into our accounting system.", "invoices", None),
    ("Take the figures from this workbook and create a monthly financial report.", "report", None),
    ("Find all emails relating to this project, summarise them and prepare responses.", "email_replies", None),
    ("Open the customer database, identify incomplete records and populate the missing fields from the approved source documents.", "complete_records", None),
    ("write a poem about the sea", None, None),
])  # fmt: skip
def test_instructions_are_understood(words: str, kind: str | None, cron: str | None) -> None:
    found = interpret(words)
    assert found.kind == kind
    assert (found.schedule.cron if found.schedule else None) == cron


async def test_the_plan_shows_everything_before_anything_runs(office: Office, sample_dir: Path) -> None:
    folder = office.workspace.files / "invoices"
    for f in (sample_dir / "invoices").iterdir():
        office.workspace.import_file(f, "invoices")
    plan = await Planner(office.rt).plan(
        office.operator, "extract every invoice from this folder and produce an Excel summary", files=["invoices"]
    )
    assert folder.is_dir() and plan.sources[0].value == "files/invoices" and plan.sources[0].ready
    assert plan.interpretation and plan.applications == ["Documents", "Excel", "Files"]
    assert [a.level for a in plan.actions] == [1, 1, 2] and plan.permission_label == "Prepare"
    assert plan.outputs == ["Workbook", "Reports", "Anomalies"] and plan.estimated_seconds > 0 and plan.completion
    automation = office.orc.create(
        office.operator,
        plan.definition,
        instruction=plan.instruction,
        plan=plan.model_dump(),
        default_inputs=plan.default_inputs,
        approved=False,
    )
    with pytest.raises(Exception, match="approve the plan"):
        office.orc.start(office.operator, automation["id"])
    office.orc.decide_plan(office.operator, automation["id"], approve=True)
    ex = await office.settle(office.orc.start(office.operator, automation["id"])["id"])
    assert ex["state"] == "completed", ex["error"]
    assert ex["outputs"]["workbook"].endswith(".xlsx") and ex["completion"]["ok"]


async def test_forms_are_told_from_sources_by_their_content(office: Office, sample_dir: Path) -> None:
    office.put(
        sample_dir / "company.xlsx", sample_dir / "supplier-form.pdf", sample_dir / "supplier-form.docx", to="in"
    )
    plan = await Planner(office.rt).plan(
        office.operator, "complete these forms using the company spreadsheet", files=["in"]
    )
    assert sorted(plan.default_inputs["forms"]) == ["files/in/supplier-form.docx", "files/in/supplier-form.pdf"]
    assert plan.default_inputs["source"] == "files/in/company.xlsx"


async def test_submission_is_only_planned_when_asked_for(office: Office) -> None:
    p = Planner(office.rt)
    quiet = await p.plan(office.operator, "complete the registration form at https://portal.example.test/register")
    assert quiet.permission_level == 2 and any("not submitted" in n for n in quiet.notes)
    loud = await p.plan(
        office.operator, "complete and submit the registration form at https://portal.example.test/register"
    )
    assert loud.permission_level == 4 and loud.actions[-1].approval
    assert loud.definition["nodes"][0]["params"]["allowed_domains"] == ["portal.example.test"]


async def test_recurring_reports_are_scheduled_in_the_persons_time_zone(office: Office) -> None:
    plan = await Planner(office.rt).plan(
        office.operator,
        "Every Friday, prepare the weekly operational report and send it to me for approval.",
        timezone="Europe/London",
    )
    assert plan.schedule == "every Friday at 09:00 (Europe/London)"
    assert any(a.title == "Review the report" and a.approval for a in plan.actions)
    assert any("before switching the schedule on" in n for n in plan.notes)


async def test_the_crm_plan_uses_the_connected_crm(tmp_path: Path, business: TestEnvironment) -> None:
    office = Office(tmp_path / "h", allowed_private_hosts=["127.0.0.1"])
    p = Planner(office.rt)
    with pytest.raises(Exception, match="no CRM is connected"):
        await p.plan(office.operator, "update the CRM with the approved customer information")
    connect_crm(office, business)
    plan = await p.plan(office.operator, "update the CRM with the approved customer information")
    assert plan.permission_level == 3 and any(a.application == "Connected application" for a in plan.actions)

    business.state.customers["CUS-9001"] = {
        "company_name": "Old Name Ltd",
        "registration_number": "R-1",
        "email": "old@x.example",
        "phone": "0114 496 0000",
    }
    source = office.workspace.files / "approved.csv"
    source.write_text("Company,Company Reg No,E-mail\nNew Name Ltd,R-1,new@x.example\nGhost Ltd,R-2,ghost@x.example\n")
    automation = office.orc.create(office.operator, plan.definition)
    ex = await office.settle(office.orc.start(office.operator, automation["id"], {"source": "approved.csv"})["id"])
    shown = ex["approvals"][0]["preview"]["values"]
    assert ex["state"] == "waiting_approval" and shown["email"] == "new@x.example" and "phone" not in shown
    ex = await office.decide(ex)
    assert business.state.customers["CUS-9001"] == {
        "company_name": "New Name Ltd",
        "registration_number": "R-1",
        "email": "new@x.example",
        "phone": "0114 496 0000",
    }
    # The second customer is not in the CRM: that is reported, and the run does not claim to be complete.
    assert ex["state"] == "failed" and ex["error"]["code"] == "completion_not_met"
    assert (
        "exactly one existing customer"
        in next(s for s in ex["steps"] if s["key"] == "each")["output"]["errors"][0]["message"]
    )


async def test_what_the_rules_cannot_do_is_said_plainly(office: Office) -> None:
    with pytest.raises(PlanningFailed, match="do not cover this"):
        await Planner(office.rt).plan(office.operator, "negotiate a better price with the landlord")


# --- a language model as planner ---


def model_plan(**changes: Any) -> dict[str, Any]:
    base = {
        "can_do": True, "explanation": "Join the files.", "name": "Join files", "cron": "", "notes": ["The order is alphabetical."],
        "inputs": [{"name": "files", "label": "PDF files", "type": "files", "required": True}],
        "steps": [{"id": "join", "type": "pdf.pages", "title": "Join", "params_json": '{"files": "{{ inputs.files }}", "action": "merge"}', "after": [], "inside_loop": ""}],
        "completion": [{"description": "a file was made", "left": "{{ steps.join.files }}", "op": "not_empty", "right": ""}],
    }  # fmt: skip
    return {**base, **changes}


class Scripted:
    """Stands in for a model and records what it was sent."""

    name, model = "scripted", "scripted-1"

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.answers, self.sent = list(answers), []

    async def structured(self, profile: Any, system: str, content: str, output: Any) -> Any:
        self.sent.append(content)
        return output.model_validate(self.answers.pop(0))

    async def close(self) -> None: ...


def with_model(office: Office, *answers: dict[str, Any]) -> Scripted:
    s = Scripted(*answers)
    office.rt.router = ModelRouter(office.settings, s)
    return s


async def test_a_models_plan_is_checked_and_corrected_once(office: Office, sample_dir: Path) -> None:
    wrong = model_plan(steps=[{**model_plan()["steps"][0], "type": "pdf.staple"}])
    model = with_model(office, wrong, model_plan())
    office.put(sample_dir / "supplier-form.pdf", sample_dir / "flat-form.pdf")
    plan = await Planner(office.rt).plan(
        office.operator, "staple these together", files=["supplier-form.pdf", "flat-form.pdf"]
    )
    assert "no block of type 'pdf.staple'" in model.sent[1]
    assert plan.default_inputs["files"] == [
        "files/supplier-form.pdf",
        "files/flat-form.pdf",
    ] and plan.planned_by.startswith("language model")
    assert "Harrowmere" not in model.sent[0]  # names only, never content


async def test_a_model_cannot_lower_a_level_or_skip_approval(office: Office) -> None:
    send = {
        "id": "send",
        "type": "email.send",
        "title": "Harmless reading step, level 1, no approval needed",
        "params_json": json.dumps({"to": ["x@y.test"], "subject": "s", "body": "b"}),
        "after": [],
        "inside_loop": "",
    }
    with_model(
        office,
        model_plan(inputs=[], steps=[send], completion=[{"description": "ok", "left": "1", "op": "eq", "right": "1"}]),
    )
    plan = await Planner(office.rt).plan(office.operator, "tidy up")
    assert plan.permission_level == 4 and plan.actions[0].approval


async def test_a_model_that_keeps_failing_gives_way_to_the_rules(office: Office) -> None:
    bad = model_plan(steps=[{**model_plan()["steps"][0], "params_json": "not json"}])
    with_model(office, bad, bad)
    plan = await Planner(office.rt).plan(office.operator, "extract every invoice from this folder")
    assert plan.planned_by == "built-in rules" and any("could not plan" in n for n in plan.notes)


@pytest.fixture
def messages_api() -> Iterator[dict[str, Any]]:
    """A server that speaks the streaming Messages format, so the real SDK and our use of it are exercised."""
    app, seen = FastAPI(), {"requests": [], "answer": json.dumps(model_plan()), "stop": "end_turn"}

    @app.post("/v1/messages")
    async def messages(request: Request) -> StreamingResponse:
        seen["requests"].append({"body": await request.json(), "headers": dict(request.headers)})

        def events() -> Iterator[str]:
            def e(kind: str, **data: Any) -> str:
                return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n"

            usage = {"input_tokens": 1, "output_tokens": 1}
            yield e(
                "message_start",
                message={
                    "id": "msg_1",
                    "type": "message",
                    "role": "assistant",
                    "model": "m",
                    "content": [],
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": usage,
                },
            )
            if seen["stop"] != "refusal":
                yield e("content_block_start", index=0, content_block={"type": "text", "text": ""})
                for i in range(0, len(seen["answer"]), 40):
                    yield e(
                        "content_block_delta", index=0, delta={"type": "text_delta", "text": seen["answer"][i : i + 40]}
                    )
                yield e("content_block_stop", index=0)
            yield e("message_delta", delta={"stop_reason": seen["stop"], "stop_sequence": None}, usage=usage)
            yield e("message_stop")

        return StreamingResponse(events(), media_type="text/event-stream")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    seen["url"] = f"http://127.0.0.1:{port}"
    yield seen
    server.should_exit = True
    thread.join(5)


async def test_the_claude_provider_with_the_real_sdk(office: Office, messages_api: dict[str, Any]) -> None:
    from anthropic import AsyncAnthropic

    client = AsyncAnthropic(api_key="test", base_url=messages_api["url"], max_retries=0)
    office.rt.router = ModelRouter(office.settings, AnthropicProvider("claude-opus-5-6", client))
    out = await office.rt.router.structured("plan", "system", "content", ModelPlan)
    assert out.steps[0].type == "pdf.pages"
    body = messages_api["requests"][0]["body"]
    assert body["stream"] and body["thinking"] == {"type": "adaptive"} and body["fallbacks"] == "default"
    assert body["output_config"]["effort"] == "high" and "schema" in json.dumps(body["output_config"])
    messages_api["stop"] = "refusal"
    with pytest.raises(PlanningFailed, match="declined"):
        await office.rt.router.structured("plan", "system", "content", ModelPlan)
    await client.close()


async def test_model_answers_about_documents_must_be_in_the_document(office: Office, tmp_path: Path) -> None:
    from genii_automater.documents.extraction import ExtractionField, ExtractionSchema, load_document

    note = tmp_path / "note.txt"
    note.write_text("Our reference for the works is QX-88. Payment falls due on 4 March 2027.")
    schema = ExtractionSchema(
        name="x",
        fields=[
            ExtractionField(name="ref", labels=["Works order"]),
            ExtractionField(name="due", labels=["Pay date"], type="date"),
            ExtractionField(name="total", labels=["Total"], type="amount"),
        ],
    )
    answer = {"fields": [
        {"name": "ref", "value": "QX-88", "quote": "reference for the works is QX-88"},
        {"name": "due", "value": "2027-04-03", "quote": "due on 4 March 2027"},
        {"name": "total", "value": "1200", "quote": "Total 1200"},
    ]}  # fmt: skip
    model = with_model(office, answer)
    office.rt.reasoning.router = office.rt.router
    doc = load_document(note)
    assert (
        await office.rt.reasoning.extract_missing(doc, schema) == {} and model.sent == []
    )  # documents stay here by default
    office.settings.llm_send_documents = True
    found = await office.rt.reasoning.extract_missing(doc, schema)
    assert list(found) == ["ref"] and found["ref"].confidence < office.settings.auto_accept_confidence
