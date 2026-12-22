"""Command line. ``genii-automater --help`` lists everything; ``genii automate ...`` takes plain words."""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Annotated, Any

import click
import typer
from rich import box
from rich.markup import escape
from rich.table import Table

from .config import Settings, get_settings
from .core.errors import GeniiError, ValidationFailed
from .security.permissions import ROLE_SCOPES

app = typer.Typer(
    help="GENII AUTOMATER: office automation under your control.", no_args_is_help=True, add_completion=False
)
approvals_app = typer.Typer(help="Requests waiting for a person.", no_args_is_help=True)
browser_app = typer.Typer(help="Browser profiles and sign-ins.", no_args_is_help=True)
connector_app = typer.Typer(help="Connections to other applications.", no_args_is_help=True)
secret_app = typer.Typer(help="Stored credentials.", no_args_is_help=True)
audit_app = typer.Typer(help="The audit trail.", no_args_is_help=True)
user_app = typer.Typer(help="Accounts.", no_args_is_help=True)
for name, sub in (
    ("approvals", approvals_app),
    ("browser", browser_app),
    ("connector", connector_app),
    ("secret", secret_app),
    ("audit", audit_app),
    ("user", user_app),
):
    app.add_typer(sub, name=name)

Project = Annotated[str, typer.Option("--project", "-p", help="Project whose files and memory are used")]


def _run(work: Callable[[Any], Awaitable[Any]]) -> Any:
    """Open the installation, do the work, and turn known errors into one plain line."""
    from .console import Desk

    async def go() -> Any:
        async with Desk() as desk:
            return await work(desk)

    return asyncio.run(go())


# --- automating ---


@app.command()
def automate(
    words: Annotated[list[str], typer.Argument(help="What should be done, in plain words")],
    file: Annotated[
        list[Path] | None,
        typer.Option("--file", "-f", exists=True, help="A file or folder to work with; repeat for several"),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Approve the plan. Consequential steps are still asked about one by one")
    ] = False,
    plan_only: Annotated[bool, typer.Option("--plan", help="Only show the plan")] = False,
    test: Annotated[
        bool, typer.Option("--test", help="Run without changing anything outside the output folder")
    ] = False,
    project: Project = "default",
    timezone: Annotated[str, typer.Option(help="Time zone of schedules")] = "",
) -> None:
    """Plan an instruction, show the plan, and carry it out once you approve."""
    from .console import decide_plan, documents_in, missing_inputs, out, show_plan, wants_current_folder

    instruction = " ".join(words)
    paths = list(file or [])
    interactive = sys.stdin.isatty()
    if not paths and wants_current_folder(instruction):
        here = Path.cwd()
        n = len(documents_in(here))
        if n and (yes or not interactive or click.confirm(f"Use the {n} files in {here}?", default=True)):
            paths = [here]
            out.print(f"Using the {n} files in {here}", soft_wrap=True)

    async def work(desk: Any) -> int:
        given = desk.bring_in(paths, project)
        plan = await desk.planner.plan(
            desk.who, instruction, files=given, project_id=project, timezone=timezone or local_timezone()
        )
        show_plan(plan)
        if plan_only:
            return 0
        if interactive and not yes:
            plan = await decide_plan(desk, plan, project)
            if plan is None:
                out.print("Rejected. Nothing was saved or run.")
                return 0
            missing_inputs(desk, plan, project)
        approved = yes or interactive
        saved = desk.orc.create(
            desk.who, plan.definition, instruction=instruction, plan=plan.model_dump(mode="json"), project_id=project, default_inputs=plan.default_inputs,
            manual_minutes=plan.manual_minutes, approved=approved,
        )  # fmt: skip
        if not approved:
            out.print(
                f"\nSaved as {saved['id']}, waiting for you to approve the plan. Add --yes to approve it here.",
                soft_wrap=True,
            )
            return 0
        if saved["schedule"]:
            out.print(
                f"\nSaved. It runs {plan.schedule} while 'genii-automater serve' is running. Next: {saved['next_run_at']}"
            )
            for k, v in plan.default_inputs.items():
                if isinstance(v, str) and v.startswith("files/"):
                    out.print(
                        f"  [dim]{k.replace('_', ' ')}[/] {escape(str(desk.path(v, project)))} (put new files here)",
                        soft_wrap=True,
                    )
            if not interactive or not click.confirm("Run it once now?", default=False):
                return 0
        ex = await desk.see_through(desk.orc.start(desk.who, saved["id"], test_mode=test)["id"])
        return 0 if ex["state"] in ("completed", "waiting_approval", "waiting_input") else 1

    raise typer.Exit(_run(work))


def local_timezone() -> str:
    import os

    if tz := os.environ.get("TZ"):
        return tz.lstrip(":")
    try:
        return str(Path("/etc/localtime").resolve()).split("zoneinfo/")[1]
    except (IndexError, OSError):
        return "UTC"


@app.command()
def automations() -> None:
    """List saved automations."""

    async def work(desk: Any) -> None:
        t = Table(box=box.SIMPLE_HEAD)
        for c in ("Id", "Name", "Version", "Schedule", "Last run"):
            t.add_column(c, overflow="fold", no_wrap=c == "Id")
        for a in desk.orc.automations(desk.who):
            state = a["last_run"]["state"] if a["last_run"] else ("plan to approve" if not a["plan_approved"] else "")
            t.add_row(
                a["id"], escape(a["name"]), str(a["version"]), a["schedule"]["cron"] if a["schedule"] else "", state
            )
        _print(t)

    _run(work)


@app.command()
def run(
    automation_id: str, values: Annotated[list[str] | None, typer.Option("--input", "-i", help="name=value")] = None,
    file: Annotated[list[str] | None, typer.Option("--file", "-f", help="name=path; the file is copied into the workspace")] = None,
    test: bool = False, approve_plan: Annotated[bool, typer.Option(help="Approve the plan if it is still waiting")] = False,
) -> None:  # fmt: skip
    """Run a saved automation."""

    async def work(desk: Any) -> int:
        inputs: dict[str, Any] = {}
        project = desk.orc.automation(desk.who, automation_id)["project_id"]
        for v in values or []:
            k, _, x = v.partition("=")
            inputs[k] = x
        for v in file or []:
            k, _, x = v.partition("=")
            found = desk.bring_in([Path(x).expanduser()], project)[0]
            inputs[k] = (
                [*inputs[k], found] if isinstance(inputs.get(k), list) else [inputs[k], found] if k in inputs else found
            )
        if approve_plan:
            desk.orc.decide_plan(desk.who, automation_id, approve=True)
        ex = await desk.see_through(desk.orc.start(desk.who, automation_id, inputs, test_mode=test)["id"])
        return 0 if ex["state"] in ("completed", "waiting_approval", "waiting_input") else 1

    raise typer.Exit(_run(work))


@app.command()
def runs(state: str = "", limit: int = 20) -> None:
    """List recent runs."""

    async def work(desk: Any) -> None:
        t = Table(box=box.SIMPLE_HEAD)
        for c in ("Id", "Automation", "State", "Started", "Seconds"):
            t.add_column(c, overflow="fold", no_wrap=c == "Id")
        for e in desk.orc.executions(desk.who, state=state or None, limit=limit):
            t.add_row(
                e["id"],
                escape(e["automation"]),
                e["state"].replace("_", " "),
                (e["started_at"] or "")[:16].replace("T", " "),
                str(e["active_seconds"]),
            )
        _print(t)

    _run(work)


@app.command()
def show(execution_id: str, as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Show one run with its steps."""
    from .console import show_result, show_step

    async def work(desk: Any) -> None:
        ex = desk.orc.execution(desk.who, execution_id)
        if as_json:
            print(json.dumps(ex, indent=2, ensure_ascii=False))
            return
        for s in ex["steps"]:
            if s["state"] in ("completed", "failed", "skipped"):
                show_step(s)
        show_result(ex, desk)

    _run(work)


@app.command("export")
def export_workflow(automation_id: str, target: Annotated[Path | None, typer.Argument()] = None) -> None:
    """Write a saved workflow to a file, or to the screen, to keep it or to use it elsewhere."""

    async def work(desk: Any) -> str:
        return json.dumps(desk.orc.automation(desk.who, automation_id)["definition"], indent=2, ensure_ascii=False)

    text = _run(work)
    if target is None:
        print(text)
        return
    if target.exists() and not click.confirm(f"{target} exists. Replace it?", default=False):
        raise typer.Exit(1)
    target.write_text(text + "\n", encoding="utf-8")


@app.command("import")
def import_workflow(
    source: Annotated[Path, typer.Argument(exists=True, dir_okay=False)],
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Approve the workflow as it is shown")] = False,
    project: Project = "default",
) -> None:
    """Save a workflow from a file. It shows what the workflow does and runs nothing."""
    from .console import out, show_plan
    from .workflows.definition import WorkflowDefinition

    async def work(desk: Any) -> None:
        try:
            definition = WorkflowDefinition.model_validate_json(source.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValidationFailed(f"{source.name} is not a workflow: {str(exc).splitlines()[0]}") from exc
        show_plan(await desk.planner.describe(desk.who, definition, interpretation=definition.description or definition.name, by="the file", project_id=project))  # fmt: skip
        approved = yes or (sys.stdin.isatty() and click.confirm("Approve this workflow?", default=False))
        saved = desk.orc.create(desk.who, definition, project_id=project, approved=approved)
        wait = "" if approved else ", waiting for you to approve it. Its first run needs --approve-plan."
        out.print(f"\nSaved as {saved['id']}{wait}", soft_wrap=True)

    _run(work)


@app.command()
def samples(
    kind: Annotated[str, typer.Argument(help="invoices, forms, sales or customer")],
    folder: Annotated[Path, typer.Argument(help="A new or empty folder")],
) -> None:
    """Write fictional sample files to try the examples with."""
    from .testenv import samples as make

    if folder.exists() and any(folder.iterdir()):
        raise click.ClickException(f"{folder} is not empty")
    folder.mkdir(parents=True, exist_ok=True)
    if kind == "invoices":
        make.invoices(folder)
    elif kind == "sales":
        make.sales_workbooks(folder)
    elif kind == "forms":
        make.company_workbook(folder / "company-information.xlsx")
        make.supplier_form_pdf(folder / "supplier-registration.pdf")
        make.supplier_form_docx(folder / "vendor-onboarding.docx")
    elif kind == "customer":
        (folder / "new-customer.json").write_text(json.dumps(make.CUSTOMER, indent=2) + "\n", encoding="utf-8")
        make.agreement_template(folder / "agreement.docx")
        make.welcome_template(folder / "welcome.docx")
    else:
        raise click.ClickException(f"there are no samples called '{kind}'")
    for p in sorted(folder.iterdir()):
        print(p)


def _control(action: str) -> Callable[[str], None]:
    def command(execution_id: str) -> None:
        async def work(desk: Any) -> int:
            from .console import out

            if action == "resume":
                desk.orc.resume(desk.who, execution_id)
                ex = await desk.see_through(execution_id)
                return 0 if ex["state"] != "failed" else 1
            if action == "undo":
                done = await desk.orc.roll_back(desk.who, execution_id)
                for s in done["steps"]:
                    out.print(
                        f"  {'undone    ' if s['undone'] else 'not undone'} {escape(s['step'])}: {escape(str(s['detail']))}"
                    )
                return 0
            ex = getattr(desk.orc, action)(desk.who, execution_id)
            out.print(f"{ex['id']}: {ex['state']}{' (stopping)' if ex['control'] else ''}")
            return 0

        raise typer.Exit(_run(work))

    return command


app.command("pause", help="Pause a run after the steps now under way.")(_control("pause"))
app.command("resume", help="Continue a paused run, or retry a failed one from the failed step.")(_control("resume"))
app.command("cancel", help="Stop a run.")(_control("cancel"))
app.command("undo", help="Reverse the steps of a finished run that can be reversed.")(_control("undo"))


# --- requests ---


@approvals_app.command("list")
def approvals_list() -> None:
    """Requests waiting for a person."""

    async def work(desk: Any) -> None:
        t = Table(box=box.SIMPLE_HEAD)
        for c in ("Id", "Kind", "Level", "Request", "Automation"):
            t.add_column(c, overflow="fold", no_wrap=c == "Id")
        for a in desk.rt.approvals.list(desk.who.org_id):
            t.add_row(a["id"], a["kind"], str(a["level"]), escape(a["title"]), escape(a["automation"]))
        _print(t)

    _run(work)


@approvals_app.command("answer")
def approvals_answer(
    approval_id: str, approve: Annotated[bool, typer.Option("--approve", help="Approve without a further question")] = False,
    reject: Annotated[str, typer.Option("--reject", help="Reject, for this reason")] = "",
    answers: Annotated[str, typer.Option("--answers", help="Answers or declarations as JSON")] = "",
) -> None:  # fmt: skip
    """See a request in full, decide, and follow the run onwards."""
    from .console import ask_person, show_request

    async def work(desk: Any) -> int:
        a = desk.rt.approvals.get(desk.who.org_id, approval_id)
        show_request(a)
        given = json.loads(answers) if answers else {}
        decision: tuple[bool, str, dict[str, Any]]
        if reject:
            decision = (False, reject, {})
        elif approve or answers:
            decision = (True, "", given if a["kind"] == "input" else {"attestations": given} if given else {})
        else:
            decision = ask_person(a)
        desk.orc.decide(desk.who, approval_id, approve=decision[0], reason=decision[1], response=decision[2])
        ex = await desk.see_through(a["execution_id"])
        return 0 if ex["state"] != "failed" else 1

    raise typer.Exit(_run(work))


# --- serving ---


@app.command()
def serve(host: str = "", port: int = 0) -> None:
    """Start the control centre, the API and the scheduler."""
    import uvicorn

    from .api.app import create_app

    s = get_settings()
    s.api_host, s.api_port = host or s.api_host, port or s.api_port
    print(f"GENII AUTOMATER on http://{'localhost' if s.api_host == '127.0.0.1' else s.api_host}:{s.api_port}")
    uvicorn.run(create_app(s), host=s.api_host, port=s.api_port, log_level="warning", proxy_headers=False)


@app.command()
def worker(concurrency: int = 2) -> None:
    """Carry out queued runs (with GENII_QUEUE_BACKEND=celery)."""
    if get_settings().queue_backend != "celery":
        raise typer.BadParameter(
            "set GENII_QUEUE_BACKEND=celery and GENII_REDIS_URL first; without them 'serve' carries out runs itself"
        )
    from .worker import main as work

    work(concurrency)


@app.command()
def migrate() -> None:
    """Bring the database schema up to date."""
    from .storage.database import Database

    s = get_settings()
    s.ensure_dirs()
    db = Database(s.resolved_database_url)
    print(f"schema at revision {db.migrate()}")
    db.dispose()


@app.command()
def doctor(as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Check what works on this computer."""
    from .console import out
    from .doctor import examine

    found = asyncio.run(examine(get_settings()))
    if as_json:
        print(json.dumps([f.__dict__ for f in found], indent=2))
    else:
        t = Table(box=box.SIMPLE_HEAD)
        for c in ("", "Check", "Result", "To change this"):
            t.add_column(c, overflow="fold")
        mark = {"ok": "[green]ok[/]", "optional": "[yellow]not available[/]", "problem": "[red]problem[/]"}
        for f in found:
            t.add_row(mark[f.status], f.name, escape(f.detail), escape(f.remedy))
        out.print(t)
    raise typer.Exit(1 if any(f.status == "problem" for f in found) else 0)


@app.command()
def demo(
    which: Annotated[
        str, typer.Argument(help="a forms, b invoices, c reports, d customer onboarding, e email, or all")
    ] = "all",
    approve: Annotated[
        bool, typer.Option("--approve", help="Answer the demonstration's requests automatically")
    ] = False,
    home: Annotated[Path, typer.Option(help="Where the demonstration keeps its own installation")] = Path(
        ".genii-demo"
    ),
) -> None:
    """Run the demonstrations against the local test environment."""
    from .demos import run_demos

    raise typer.Exit(asyncio.run(run_demos(which, approve=approve, home=home)))


@app.command()
def keygen() -> None:
    """Print a new encryption key for GENII_MASTER_KEY."""
    from cryptography.fernet import Fernet

    print(Fernet.generate_key().decode())


@app.command("train-matcher")
def train_matcher(epochs: int = 0) -> None:
    """Train the local label encoder on this package's own vocabulary. Needs PyTorch."""
    from .intelligence.embeddings import train

    s = get_settings()
    s.ensure_dirs()
    kw: dict[str, Any] = {"epochs": epochs} if epochs else {}
    print(json.dumps(train(s.home / "models" / "label-encoder.pt", **kw), indent=2, default=str))


# --- setting up ---


@browser_app.command("profiles")
def browser_profiles() -> None:
    """List browser profiles."""

    async def work(desk: Any) -> None:
        for p in desk.rt.browsers.profiles(desk.who.org_id):
            print(f"{p['name']}: {', '.join(p['allowed_domains'])}{' (signed in)' if p['signed_in_state'] else ''}")

    _run(work)


@browser_app.command("profile")
def browser_profile(
    name: str,
    domains: Annotated[list[str], typer.Argument(help="Sites this profile may visit")],
    keep_sign_in: bool = True,
) -> None:
    """Create or change a browser profile."""

    async def work(desk: Any) -> None:
        p = desk.rt.browsers.save_profile(desk.who.org_id, name, domains, keep_sign_in, desk.who.user_id)
        print(f"{p['name']}: {', '.join(p['allowed_domains'])}")

    _run(work)


@browser_app.command("signin")
def browser_signin(profile: str, url: str) -> None:
    """Open a visible browser so that you can sign in yourself, including any second factor or CAPTCHA."""

    async def work(desk: Any) -> None:
        folder = desk.rt.workspace(desk.who.org_id).run_dir("sign-in")
        p = desk.rt.browsers.profile(desk.who.org_id, profile)
        if not p["persist_session"]:
            raise click.ClickException(f"profile '{profile}' does not keep sign-ins")
        async with desk.rt.browsers.session(
            org_id=desk.who.org_id, outdir=folder, allowed_domains=p["allowed_domains"], profile=profile, headless=False
        ) as s:
            await s.page.goto(url)
            await asyncio.to_thread(input, "Sign in in the browser window, then press Enter here. ")
        desk.rt.audit.record(desk.who.org_id, desk.who.user_id, "browser.signed_in_by_person", profile=profile)
        print("The sign-in is saved, encrypted, for this profile. Continue the run that was waiting.")

    _run(work)


@connector_app.command("kinds")
def connector_kinds() -> None:
    """What can be connected, and how far each has been tested."""
    from .connectors.registry import ConnectorRegistry

    for m in ConnectorRegistry.manifests():
        print(f"{m['kind']:18} {m['title']}. {m['tested']}")


@connector_app.command("list")
def connector_list() -> None:
    """Connections and their last check."""

    async def work(desk: Any) -> None:
        for c in desk.rt.connectors.list(desk.who.org_id):
            print(f"{c['name']:18} {c['kind']:18} {c['status']}: {c['status_detail']}")

    _run(work)


@connector_app.command("add")
def connector_add(
    name: str,
    kind: str,
    config: Annotated[Path, typer.Argument(exists=True, help="JSON file; credentials as secret://NAME")],
) -> None:
    """Save a connection and try it."""

    async def work(desk: Any) -> int:
        desk.rt.connectors.add(desk.who.org_id, desk.who.user_id, name, kind, json.loads(config.read_text()))
        c = await desk.rt.connectors.check(desk.who.org_id, desk.who.user_id, name)
        print(f"{c['status']}: {c['status_detail']}")
        return 0 if c["status"] == "verified" else 1

    raise typer.Exit(_run(work))


@connector_app.command("check")
def connector_check(name: str) -> None:
    """Try a connection."""

    async def work(desk: Any) -> int:
        c = await desk.rt.connectors.check(desk.who.org_id, desk.who.user_id, name)
        print(f"{c['status']}: {c['status_detail']}")
        return 0 if c["status"] == "verified" else 1

    raise typer.Exit(_run(work))


@secret_app.command("set")
def secret_set(name: str) -> None:
    """Store a credential, encrypted. It is asked for, so that it stays out of the shell's history."""
    value = click.prompt("Value", hide_input=True) if sys.stdin.isatty() else sys.stdin.read().strip()

    async def work(desk: Any) -> None:
        desk.rt.secrets.put(desk.who.org_id, name, value, desk.who.user_id)
        desk.rt.audit.record(desk.who.org_id, desk.who.user_id, "secret.saved", name=name)
        print(f"Stored. Use it as secret://{name}")

    _run(work)


@secret_app.command("list")
def secret_list() -> None:
    """Names of stored credentials."""

    async def work(desk: Any) -> None:
        for s in desk.rt.secrets.names(desk.who.org_id):
            print(s["name"])

    _run(work)


@audit_app.command("verify")
def audit_verify() -> None:
    """Check that no recorded event was changed or removed."""

    async def work(desk: Any) -> int:
        r = desk.rt.audit.verify(desk.who.org_id)
        print(f"{r['events']} events, intact" if r["intact"] else f"the trail is broken at event {r['first_bad_seq']}")
        return 0 if r["intact"] else 1

    raise typer.Exit(_run(work))


@audit_app.command("export")
def audit_export(target: Path) -> None:
    """Write the whole trail to a JSON Lines file."""

    async def work(desk: Any) -> None:
        events, before = [], None
        while page := desk.rt.audit.events(desk.who.org_id, limit=1000, before=before):
            events += page
            before = page[-1]["seq"]
        with target.open("x", encoding="utf-8") as fh:
            for e in reversed(events):
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")
        print(f"{len(events)} events in {target}")

    _run(work)


@user_app.command("add")
def user_add(
    email: str, name: str, role: Annotated[str, typer.Option(help=", ".join(ROLE_SCOPES))] = "operator"
) -> None:
    """Add a colleague who can sign in to the control centre."""
    from .api.authentication import hash_password
    from .storage.repositories import Accounts

    password = click.prompt("Password", hide_input=True, confirmation_prompt=True)

    async def work(desk: Any) -> None:
        made = Accounts(desk.rt.db).create_user(desk.who.org_id, email, name, role, hash_password(password))
        desk.rt.audit.record(desk.who.org_id, desk.who.user_id, "user.created", user_id=made.user_id, role=role)
        print(f"{made.email} can sign in as {role}")

    _run(work)


def _print(table: Table) -> None:
    from .console import out

    out.print(table if table.row_count else "Nothing yet.")


def cli() -> None:
    """Entry point of ``genii-automater``."""
    try:
        app()
    except GeniiError as exc:
        print(f"{exc.message[:1].upper()}{exc.message[1:]}", file=sys.stderr)
        sys.exit(1)


def genii() -> None:
    """Entry point of ``genii``. Only ``genii automate`` is ours; other commands belong to the GENII terminal."""
    if sys.argv[1:2] == ["automate"]:
        return cli()
    try:
        from genii_terminal.main import main as terminal  # type: ignore[import-not-found]
    except ImportError:
        return cli()
    result = terminal()
    sys.exit(result if isinstance(result, int) else 0)


__all__ = ["Settings", "app", "cli", "genii"]

if __name__ == "__main__":
    cli()
