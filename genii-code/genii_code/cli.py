"""Command line interface. `genii-code "Build ..."` runs the same jobs as the web interface."""

from __future__ import annotations

import json
import os
import sys
import threading
import webbrowser
from typing import Annotated

import typer
from rich.console import Console
from rich.markup import escape
from rich.prompt import Confirm
from rich.table import Table

from genii_code import __version__
from genii_code.agents.roster import name_of
from genii_code.config import Settings
from genii_code.core.models import Event, Job, Mode

app = typer.Typer(no_args_is_help=True, add_completion=False, help="GENII CODE: describe software in your own words; get a repository that was really built and tested.")
console = Console(highlight=False)
MARK = {"done": "[green]✓[/]", "failed": "[red]✗[/]", "warning": "[yellow]![/]", "stopped": "[yellow]■[/]"}
STATE = {"proven": "[green]✓ proven[/]", "failed": "[red]✗ failed[/]", "stale": "[yellow]↻ stale[/]", "none": "–", "not_applicable": "[dim]n/a[/]"}


def _engine():
    from genii_code.orchestration.engine import Engine

    return Engine(Settings.load())


class Watcher:
    """Prints a job's progress and answers its approval requests from the terminal."""

    def __init__(self, engine, *, yes: bool, verbose: bool) -> None:
        self.engine, self.yes, self.verbose = engine, yes, verbose
        self.waiting: list[dict] = []
        self.changed = threading.Condition()
        self.finished = False

    def __call__(self, event: Event) -> None:
        data = event.data
        if event.type == "step.started":
            console.print(f"[bold]{escape(event.message)}[/] [dim]{name_of(event.agent or '')}[/]")
        elif event.type == "step.finished":
            console.print(f"  {MARK.get(data['state'], '')} {escape(event.message)} [dim]{data['seconds']} s[/]")
        elif event.type == "exec.finished":
            record = data["record"]
            color = "green" if record["exit_code"] == 0 and not record["killed"] else "red"
            console.print(f"  [{color}]{data['component']} {data['phase']}[/] {escape(record['command'][:110])} [dim]{record['seconds']:.1f} s, exit {record['exit_code']}{', ' + record['killed'] if record['killed'] else ''}[/]")
        elif event.type == "tests.finished":
            r = data["report"]
            console.print(f"  {data['component']}: {r['passed']} passed, {r['failed']} failed, {r['skipped']} skipped" if r["executed"] else f"  {data['component']}: not run. {escape(r['reason'] or '')}")
        elif event.type == "exec.output" and self.verbose:
            console.print(escape(data["text"]), end="", style="dim")
        elif event.type in ("agent.text", "agent.tool"):
            console.print(f"  [dim]{name_of(event.agent or '')}:[/] {escape(event.message[:300])}")
        elif event.type == "approval.requested":
            with self.changed:
                self.waiting.append(data["approval"])
                self.changed.notify()
        elif event.type == "job.finished":
            with self.changed:
                self.finished = True
                self.changed.notify()

    def attend(self) -> None:
        while True:
            with self.changed:
                self.changed.wait_for(lambda: self.waiting or self.finished)
                if not self.waiting:
                    return
                approval = self.waiting.pop(0)
            console.print(f"\n[yellow bold]? {escape(approval['title'])}[/]")
            if approval["detail"]:
                console.print(escape(approval["detail"]))
            for row in approval["payload"].get("diff", []):
                console.print(f"  {row['action']} {escape(row['path'])} [green]+{row['added']}[/] [red]−{row['removed']}[/]" + (" [cyan]merged with your edits[/]" if row["merge"] == "merged" else ""))
            if self.yes:
                console.print("[dim]Approved by --yes.[/]")
                self.engine.approvals.answer(approval["id"], True)
                continue
            if not sys.stdin.isatty():
                console.print("[red]Declined, because there is no terminal to ask on. Use --yes to approve in advance.[/]")
                self.engine.approvals.answer(approval["id"], False)
                continue
            if approval["payload"].get("diff") and Confirm.ask("Show the differences?", default=False, console=console):
                for row in approval["payload"]["diff"]:
                    console.print(escape(row["diff"]))
            self.engine.approvals.answer(approval["id"], Confirm.ask("Approve?", default=False, console=console))


def _run(instruction: str, project: str | None, mode: Mode, yes: bool, verbose: bool) -> Job:
    engine = _engine()
    watcher = Watcher(engine, yes=yes, verbose=verbose)
    engine.bus.subscribe(watcher)
    try:
        job = engine.submit(instruction, project, mode)
        try:
            watcher.attend()
        except KeyboardInterrupt:
            engine.cancel(job.id)
        job = engine.wait(job.id)
    finally:
        engine.close()
    style = {"completed": "green", "failed": "red"}.get(job.status, "yellow")
    console.print(f"\n[{style} bold]{job.status.replace('_', ' ').capitalize()}.[/] {escape(job.summary)}")
    if answer := job.result.get("answer"):
        console.print(escape(answer))
    if job.error and job.error != job.summary:
        console.print(escape(job.error), style="red")
    if job.project:
        console.print(f"[dim]Project {job.project} in {engine.settings.projects_dir / job.project / 'repo'}[/]")
    return job


@app.command()
def ask(
    instruction: Annotated[str, typer.Argument(help="What should be built, changed, tested, fixed, explained or exported.")],
    project: Annotated[str | None, typer.Option("--project", "-p", help="Project to work on. Without it, a new project is created.")] = None,
    mode: Annotated[Mode, typer.Option("--mode", "-m")] = Mode.ASSISTED,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Approve everything this job asks for, including deletions and commits.")] = False,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show live tool output.")] = False,
) -> None:
    """Carry out an instruction."""
    try:
        job = _run(instruction, project, mode, yes, verbose)
    except ValueError as exc:
        console.print(escape(str(exc)), style="red")
        raise typer.Exit(2) from exc
    except RuntimeError as exc:
        console.print(escape(str(exc)), style="red")
        raise typer.Exit(2) from exc
    raise typer.Exit({"completed": 0, "needs_input": 3}.get(job.status, 1))


@app.command()
def projects() -> None:
    """List the projects."""
    engine = _engine()
    table = Table("Project", "Title", "Changed")
    for item in engine.store.projects():
        table.add_row(item["slug"], item["title"], item["updated_at"][:16].replace("T", " "))
    console.print(table)
    engine.close()


@app.command()
def status(project: str) -> None:
    """Show what is proven about each component, and the state of each requirement."""
    from genii_code.testing.evidence import Ledger, as_of_now

    engine = _engine()
    try:
        opened = engine.project(project)
    except RuntimeError as exc:
        console.print(escape(str(exc)), style="red")
        raise typer.Exit(2) from exc
    table = Table("Component", "Generated", "Compiled", "Tested", "Benchmarked", "Verified")
    evidence = Ledger(opened, engine.store).status()
    for row in evidence:
        cells = [STATE[level["state"]] + (f"\n[dim]{escape(level['summary'])}[/]" if level.get("summary") and level["state"] != "not_applicable" else "") for level in row["levels"].values()]
        table.add_row(row["component"], *cells)
    console.print(table)
    memory = opened.memory
    if memory.specification:
        table = Table("", "Requirement", "State", "Reason")
        for r in as_of_now(memory.specification.requirements, evidence):
            table.add_row(r.id, escape(r.text), r.status.value.replace("_", " "), escape(r.note or ""))
        console.print(table)
    engine.close()


@app.command()
def languages(verify: Annotated[bool, typer.Option("--verify", help="Build and test a small project in every installed language now.")] = False) -> None:
    """Show which languages can really be built and tested on this machine."""
    from genii_code.execution.toolchains import status as current
    from genii_code.execution.toolchains import verify_all

    settings = Settings.load()
    if verify:
        verify_all(settings, on_result=lambda c: console.print(f"{c.name}: {c.status} [dim]{c.seconds:.1f} s[/] {escape(c.detail)}"))
    table = Table("Language", "State", "Versions", "Detail")
    for item in current(settings):
        color = {"verified": "green", "failed": "red", "installed": "yellow"}.get(item.status, "dim")
        table.add_row(item.name, f"[{color}]{item.status}[/]", "\n".join(f"{k} {v}" for k, v in item.versions.items()), escape(item.detail))
    console.print(table)


@app.command()
def serve(
    port: Annotated[int, typer.Option(help="Port on this computer.")] = 8765,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
) -> None:
    """Start the web interface on this computer. It is not reachable from the network."""
    import uvicorn

    from genii_code.api.app import create_app, token_for

    settings = Settings.load()
    url = f"http://127.0.0.1:{port}/#token={token_for(settings)}"
    console.print(f"GENII CODE is running at [bold]{url}[/]\nThe address contains your access key. Do not share it.")
    if open_browser and not os.environ.get("CI"):
        threading.Timer(1.0, webbrowser.open, (url,)).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=port, log_level="warning", ws_max_size=4_000_000)


@app.command()
def version() -> None:
    """Show the version, the isolation in use and the configured model."""
    from genii_code.execution.sandbox import isolation_backend
    from genii_code.llm import describe

    settings = Settings.load()
    print(json.dumps({"version": __version__, "home": str(settings.home), "isolation": isolation_backend(settings), "model": describe(settings)}, indent=2))


def main() -> None:
    """`genii-code "Build ..."` is short for `genii-code ask "Build ..."`."""
    if len(sys.argv) > 1 and " " in sys.argv[1].strip():
        sys.argv.insert(1, "ask")
    app()


if __name__ == "__main__":
    main()
