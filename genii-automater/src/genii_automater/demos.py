"""Five demonstrations that do real work against the local test environment.

Every organisation, person and account in them is fictional. The supplier portal, the CRM and the mail server
are small applications started on this computer for the length of the demonstration.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import click
from openpyxl import load_workbook
from rich.markup import escape

from .config import Settings
from .console import Desk, out
from .documents.extraction import load_document
from .security.permissions import Identity
from .testenv import samples
from .testenv.app import TestEnvironment
from .workflows import templates
from .workflows.scheduler import Scheduler

Check = tuple[str, bool]
Decide = Callable[[dict[str, Any]], tuple[bool, str, dict[str, Any]]] | None
TITLES = {
    "a": "Supplier registration forms", "b": "Invoice processing", "c": "Executive sales report", "d": "Customer onboarding", "e": "Email replies",
}  # fmt: skip


def stand_in(request: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    """Answers for the person when the demonstration runs with --approve. It only ever acts on the test environment."""
    preview = request["preview"]
    if request["kind"] == "approval":
        given = {a["field"]: True for a in preview.get("attestations") or [] if a["type"] == "checkbox"}
        out.print(
            "  [magenta]Approved automatically (--approve)[/]" + (", with the declaration on the form" if given else "")
        )
        return True, "demonstration", {"attestations": given} if given else {}
    answers: dict[str, Any] = {}
    for q in preview["fields"]:
        if q["found"] not in (None, ""):
            answers[q["name"]] = q["found"]
        elif q["type"] == "date":
            answers[q["name"]] = (date.today() + timedelta(days=200)).isoformat()
        elif q["required"]:
            answers[q["name"]] = "Not applicable"
        out.print(
            f"  [magenta]Answered automatically (--approve)[/] {escape(q['label'])}: {escape(str(answers.get(q['name'], 'left empty')))}"
        )
    return True, "", answers


class Stage:
    """A demonstration's own installation, connected to the test environment."""

    def __init__(self, desk: Desk, env: TestEnvironment, folder: Path, decide: Decide) -> None:
        self.desk, self.env, self.folder, self.decide = desk, env, folder, decide
        self.input, self.output = folder / "input", folder / "output"
        self.input.mkdir(parents=True)

    @property
    def who(self) -> Identity:
        return self.desk.who

    async def follow(self, execution_id: str) -> dict[str, Any]:
        ex = await self.desk.see_through(execution_id, decide=self.decide)
        self.collect(ex)
        return ex

    async def start(self, definition: Any, inputs: dict[str, Any], minutes: float) -> dict[str, Any]:
        made = self.desk.orc.create(self.who, definition, manual_minutes=minutes)
        return await self.follow(self.desk.orc.start(self.who, made["id"], inputs)["id"])

    def collect(self, ex: dict[str, Any]) -> None:
        """Put copies of what a run made into the demonstration's output folder."""

        def walk(v: Any) -> None:
            if isinstance(v, dict):
                for x in v.values():
                    walk(x)
            elif isinstance(v, list):
                for x in v:
                    walk(x)
            elif isinstance(v, str) and v.startswith("runs/"):
                source = self.desk.path(v)
                if source.is_file():
                    self.output.mkdir(exist_ok=True)
                    shutil.copy2(source, self.output / source.name)

        walk(ex["outputs"])


async def forms(s: Stage) -> list[Check]:
    company = samples.company_workbook(s.input / "Harrowmere company information.xlsx")
    form = samples.supplier_form_pdf(s.input / "Supplier registration form.pdf")
    before = form.read_bytes()
    given = s.desk.bring_in([company, form])
    out.print("\n[bold]1. The form as a PDF file[/]")
    first = await s.start(templates.file_forms(), {"forms": [given[1]], "source": given[0]}, 25)
    out.print("\n[bold]2. The same registration on the supplier portal[/]")
    d = templates.web_form(
        url=f"{s.env.url}/portal/register/1", domains=["127.0.0.1"], submit=True, name="Register on the supplier portal"
    )
    second = await s.start(d, {"source": given[0]}, 25)
    sent = s.env.state.registrations
    review = first["outputs"]["forms"][0]["review"] if first["state"] == "completed" else []
    return [
        (
            "the PDF form was completed on a copy; the blank form is unchanged",
            first["state"] == "completed" and form.read_bytes() == before,
        ),
        (
            "every value in it names its source",
            bool(review)
            and all(r["source"] or r["status"] == "attestation" or r["value"] in (None, "") for r in review),
        ),
        (
            "the declaration on the PDF is still open for a person",
            any(r["status"] == "attestation" and r["value"] is None for r in review),
        ),
        (
            "the portal holds exactly one registration, sent after approval",
            second["state"] == "completed" and len(sent) == 1,
        ),
        (
            "the registration on the portal has the company number from the workbook",
            bool(sent) and sent[0]["regNo"] == "09482716",
        ),
    ]


async def invoices(s: Stage) -> list[Check]:
    folder = s.input / "invoices"
    made = samples.invoices(folder)
    ex = await s.start(
        templates.invoice_processing(known_suppliers=samples.SUPPLIERS),
        {"folder": s.desk.bring_in([folder])[0]},
        45,
    )
    if ex["state"] != "completed":
        return [("the invoices were processed", False)]
    found = [a["message"] for a in ex["outputs"]["anomalies"]]
    book = load_workbook(s.desk.path(ex["outputs"]["workbook"]), data_only=False)
    return [
        (
            f"all {len(made)} invoices are in the workbook",
            book["Invoices"].max_row == len(made) + 1,
        ),
        ("the invoice that does not add up was flagged", any("1,854.00" in m for m in found)),
        ("the duplicate invoice was flagged", any("also appears" in m for m in found)),
        ("the unknown supplier was flagged", any("is not on the approved supplier list" in m for m in found)),
        (
            "the summary report exists in Word and PDF",
            {Path(p).suffix for p in ex["outputs"]["reports"]} == {".docx", ".pdf"},
        ),
    ]


async def report(s: Stage) -> list[Check]:
    folder = s.input / "workbooks"
    books = samples.sales_workbooks(folder)
    given = s.desk.bring_in([folder])[0]
    files = sorted(s.desk.rt.workspace(s.who.org_id).relative(f) for f in s.desk.path(given).iterdir())
    ex = await s.start(
        templates.performance_reporting(title="Executive sales report", review=False, from_folder=False, email_to=[]),
        {"workbooks": files},
        180,
    )
    if ex["state"] != "completed":
        return [("the report was completed", False)]
    reports = {Path(p).suffix: s.desk.path(p) for p in ex["outputs"]["reports"]}
    text = load_document(reports[".pdf"]).text
    from docx import Document

    return [
        (
            f"{len(books)} workbooks with different column names were combined",
            all(b.stem.split("-")[0].title() in text for b in books),
        ),
        (
            "the figures in the workbook are formulas over the consolidated data",
            _has_formulas(s.desk.path(ex["outputs"]["workbook"])),
        ),
        ("the Word report holds its charts", len(Document(str(reports[".docx"])).inline_shapes) >= 2),
        ("the PDF report states the total revenue", "3,419,617" in text),
        ("everything is together in one new folder", len(list(s.output.iterdir())) == 3),
    ]


def _has_formulas(path: Path) -> bool:
    return any(
        isinstance(c.value, str) and c.value.startswith("=")
        for ws in load_workbook(path)
        for row in ws.iter_rows()
        for c in row
    )


async def onboarding(s: Stage) -> list[Check]:
    rt, state = s.desk.rt, s.env.state
    rt.secrets.put(s.who.org_id, "crm", state.crm_token, s.who.user_id)
    rt.connectors.add(s.who.org_id, s.who.user_id, "crm", "rest", s.env.crm_connector())
    rt.connectors.add(s.who.org_id, s.who.user_id, "mail", "imap_smtp", s.env.mail_connector())
    w = rt.workspace(s.who.org_id)
    for make, name in ((samples.welcome_template, "welcome.docx"), (samples.agreement_template, "agreement.docx")):
        w.import_file(make(s.input / name), "templates")
    incoming = w.files / "incoming"
    incoming.mkdir(exist_ok=True)
    made = s.desk.orc.create(
        s.who,
        templates.customer_onboarding(
            agreement="templates/agreement.docx", letter="templates/welcome.docx", watch="incoming"
        ),
        manual_minutes=35,
    )
    scheduler = Scheduler(rt, s.desk.orc)
    await scheduler.run_triggers()  # the first look only notes what is already in the folder
    record = s.input / "new-customer.json"
    record.write_text(json.dumps(samples.CUSTOMER, indent=2))
    shutil.copy(record, incoming / record.name)
    out.print("A new customer record arrives in the watched folder.")
    runs: list[dict[str, Any]] = []
    for _ in range(40):
        await scheduler.run_triggers()
        if runs := s.desk.orc.executions(s.who, automation_id=made["id"]):
            break
        await asyncio.sleep(0.25)
    if not runs:
        return [("the new file started the workflow", False)]
    early = len(state.customers), len(state.mail)
    # Nothing may have happened in the CRM or by email before the decision.
    quiet: list[bool] = []

    def watched(request: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        quiet.append((len(state.customers), len(state.mail)) == early)
        from .console import ask_person

        return s.decide(request) if s.decide else ask_person(request)

    ex = await s.desk.see_through(runs[0]["id"], decide=watched)
    s.collect(ex)
    if ex["state"] != "completed":
        return [
            ("the onboarding was completed", False),
            ("nothing was created or sent", (len(state.customers), len(state.mail)) == early),
        ]
    customer = state.customers.get(ex["outputs"].get("reference"), {})
    mail = state.mail[-1] if state.mail else None
    return [
        ("the new file started the workflow by itself", runs[0]["trigger"] == "folder"),
        ("nothing was created or sent before the approval", all(quiet) and bool(quiet)),
        (
            "the CRM holds the customer with the approved values",
            customer.get("registration_number") == samples.CUSTOMER["registration_number"],
        ),
        (
            "the mail server received one welcome email with the agreement attached",
            len(state.mail) == early[1] + 1 and mail is not None and next(mail.iter_attachments(), None) is not None,
        ),
        (
            "the audit report names who approved",
            s.who.name
            in load_document(next(s.desk.path(p) for p in ex["outputs"]["audit"] if p.endswith(".pdf"))).text,
        ),
        ("the audit trail is intact", rt.audit.verify(s.who.org_id)["intact"]),
    ]


async def emails(s: Stage) -> list[Check]:
    rt = s.desk.rt
    box = rt.workspace(s.who.org_id).files / "mailbox"
    rt.connectors.add(
        s.who.org_id, s.who.user_id, "inbox", "maildir", {"address": "operations@northgate.example", "path": str(box)}
    )
    provider = rt.connectors.get(s.who.org_id, "inbox").provider()  # type: ignore[attr-defined]
    samples.fill_mailbox(provider, "operations@northgate.example", date.today())
    plan = await s.desk.planner.plan(s.who, "identify emails requiring a response and prepare drafts")
    before = len(s.env.state.mail)
    ex = await s.start(plan.definition, plan.default_inputs, 40)
    if ex["state"] != "completed":
        return [("drafts were prepared", False)]
    drafts = ex["outputs"]["drafts"]
    return [
        ("drafts were prepared", len(drafts) > 0),
        ("every draft is in the Drafts folder of the mailbox", len(list((box / ".Drafts").glob("*/*"))) == len(drafts)),
        ("no email was sent", len(s.env.state.mail) == before),
    ]


DEMOS: dict[str, Callable[[Stage], Awaitable[list[Check]]]] = {
    "a": forms,
    "b": invoices,
    "c": report,
    "d": onboarding,
    "e": emails,
}


async def run_demos(which: str, *, approve: bool, home: Path, settings: dict[str, Any] | None = None) -> int:
    """Run one or all, check the results independently of the engine, and return a process exit code."""
    chosen = list(DEMOS) if which == "all" else list(dict.fromkeys(which.lower()))
    if unknown := [c for c in chosen if c not in DEMOS]:
        raise click.ClickException(f"there is no demonstration '{unknown[0]}'; choose from {', '.join(DEMOS)} or all")
    base = home.resolve() / datetime.now().strftime("%Y%m%d-%H%M%S")
    results: dict[str, list[Check]] = {}
    with TestEnvironment() as env:
        config = Settings(
            home=base / "installation",
            llm_provider="none",
            database_url=None,
            queue_backend="local",
            allowed_private_hosts=["127.0.0.1", "localhost"],
            **(settings or {}),
        )
        async with Desk(config) as desk:
            for c in chosen:
                out.print()
                out.rule(f"[bold]Demonstration {c.upper()}: {TITLES[c]}[/]")
                results[c] = await DEMOS[c](
                    Stage(desk, env, base / TITLES[c].lower().replace(" ", "-"), stand_in if approve else None)
                )
    out.print()
    out.rule("[bold]Checked afterwards, outside the engine[/]")
    for c, checks in results.items():
        out.print(f"[bold]{c.upper()} {TITLES[c]}[/]")
        for text, ok in checks:
            out.print(f"  {'[green]yes[/]' if ok else '[red]no[/] '} {escape(text)}")
    out.print(f"\nFiles: {base}", soft_wrap=True)
    out.print(
        f"To see these runs in the control centre: GENII_HOME={base / 'installation'} genii-automater serve",
        soft_wrap=True,
    )
    return 0 if all(ok for checks in results.values() for _, ok in checks) else 1
