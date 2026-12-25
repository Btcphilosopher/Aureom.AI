"""Command line: serve, work, set up, check, and use the engines without a server."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Annotated, Any

import typer

from genii_energy.config import settings

app = typer.Typer(help="GENII Energy: energy systems modelling, engineering and operations analysis.", no_args_is_help=True, add_completion=False)


def _logs() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "alembic", "matplotlib", "fontTools"):
        logging.getLogger(name).setLevel(logging.WARNING)


@app.command()
def serve(host: str | None = None, port: int | None = None, workers: Annotated[int | None, typer.Option(help="Worker processes to start with the server")] = None) -> None:
    """Start the pages, the API and the workers."""
    import uvicorn

    from genii_energy.api.app import create_app

    _logs()
    config = settings()
    web = create_app(config)
    n = 0 if config.inline else config.workers if workers is None else workers
    # Numerical libraries take every core unless told otherwise, and then the workers slow each other down.
    share = str(max(1, (os.cpu_count() or 1) // max(1, n)))
    env = {**dict.fromkeys(("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"), share), **os.environ}
    # The server hands a signal on after it has closed, and that has to reach the workers too.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    started = [subprocess.Popen([sys.executable, "-m", "genii_energy.cli", "worker", "--parent", str(os.getpid())], env=env) for _ in range(n)]
    typer.echo(f"GENII Energy on http://{host or config.host}:{port or config.port} with {n} worker{'' if n == 1 else 's'}")
    try:
        uvicorn.run(web, host=host or config.host, port=port or config.port, log_level="warning", proxy_headers=bool(config.proxy), forwarded_allow_ips=config.proxy, ws_max_size=65536)
    finally:
        for p in started:
            p.terminate()
        for p in started:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


@app.command()
def worker(once: Annotated[bool, typer.Option(help="Stop when the queue is empty")] = False, parent: Annotated[int | None, typer.Option(hidden=True)] = None) -> None:
    """Do queued work: studies, instructions, reports and imports."""
    from genii_energy.jobs.worker import work

    _logs()
    stop = threading.Event()

    def end(*_: Any) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, end)
    signal.signal(signal.SIGINT, end)

    def watch() -> None:
        while os.getppid() == parent:
            if stop.wait(2):
                return
        stop.set()

    if parent:
        # A worker that `serve` started must not outlive it, also when the server dies while the worker still loads.
        threading.Thread(target=watch, daemon=True).start()
    work(settings(), stop, once)


@app.command()
def setup(organisation: str = typer.Option(..., prompt=True), name: str = typer.Option(..., prompt=True), email: str = typer.Option(..., prompt=True), password: str = typer.Option(..., prompt=True, hide_input=True, confirmation_prompt=True)) -> None:
    """Create the first administrator."""
    from fastapi import HTTPException

    from genii_energy.api.auth import Setup, create_owner, someone
    from genii_energy.db.base import Database
    from genii_energy.db.migrate import upgrade

    db = Database(settings().database)
    upgrade(db)
    with db.session() as s:
        if someone(s):
            typer.echo("This installation is already set up.", err=True)
            raise typer.Exit(1)
        try:
            create_owner(s, Setup(organisation=organisation, name=name, email=email, password=password))
        except HTTPException as e:
            typer.echo(e.detail["message"], err=True)  # type: ignore[index]
            raise typer.Exit(1) from None
    typer.echo(f"{organisation} is ready. Sign in as {email}.")


@app.command()
def key() -> None:
    """Print a new encryption key for GENII_ENERGY_SECRET_KEY."""
    from cryptography.fernet import Fernet

    typer.echo(Fernet.generate_key().decode())


@app.command()
def migrate(check: Annotated[bool, typer.Option(help="Only compare the database with the code")] = False, new: Annotated[str, typer.Option(help="Write a migration with this message")] = "") -> None:
    """Bring the database to the current schema."""
    from genii_energy.db import migrate as m
    from genii_energy.db.base import Database

    db = Database(settings().database)
    if check:
        found = m.drift(db)
        typer.echo("\n".join(map(str, found)) or "The database agrees with the code.")
        raise typer.Exit(1 if found else 0)
    m.upgrade(db)
    if new:
        m.revise(db, new)
    typer.echo("The database is current.")


@app.command()
def benchmark(case: str = "all", as_json: Annotated[bool, typer.Option("--json")] = False, out: Annotated[Path | None, typer.Option(help="Also write a page with the values and the time of the main studies")] = None) -> None:
    """Run the engines against published and hand-calculated values."""
    from genii_energy.studies.core import run_study

    r = run_study("system.benchmarks", {"case": case})
    if out:
        from genii_energy.reference import benchmark_page

        out.write_text(benchmark_page(r), encoding="utf-8")
    if as_json:
        typer.echo(r.model_dump_json(indent=1))
    else:
        for row in r.tables[0].rows:
            typer.echo(f"{'ok  ' if row['ok'] else 'FAIL'} {row['case'][:38]:38} {row['quantity'][:44]:44} {row['computed']:>14.6g} {row['reference']:>14.6g} {row['unit']}")
        typer.echo(r.summary)
    raise typer.Exit(0 if r.verdict == "pass" else 1)


@app.command()
def demo(folder: Annotated[Path, typer.Argument(help="Where the report, the model and the results go")] = Path("demonstration")) -> None:
    """Run the fourteen steps of the demonstration and write its report, without a server."""
    import tempfile

    from genii_energy.config import Settings
    from genii_energy.db import tables as t
    from genii_energy.db.base import Base, Database
    from genii_energy.db.repository import Repository
    from genii_energy.jobs.runner import Runner

    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as place:
        db = Database(f"sqlite:///{place}/demo.db")
        Base.metadata.create_all(db.engine)
        runner = Runner(db, Settings(inline=True, language_model="off", home=Path(place)))
        with db.session() as s:
            o = t.Organisation(name="Demonstration")
            s.add(o)
            s.flush()
            repo = Repository(s, o.id, None, "GENII Energy")
            d = repo.add(t.Demonstration())
            org, demo_id = o.id, d.id
        shown = {0}

        def progress() -> None:
            while not done.wait(0.5):
                with db.session() as s:
                    for x in Repository(s, org).get(t.Demonstration, demo_id).steps:
                        if x["state"] == "done" and x["number"] not in shown:
                            shown.add(x["number"])
                            typer.echo(f"{x['number']:2}. {x['title']} ({x['seconds']} s)\n    {x['summary']}")

        done = threading.Event()
        watcher = threading.Thread(target=progress, daemon=True)
        watcher.start()
        try:
            runner.demonstration(org, demo_id)
        finally:
            done.wait(0.6)
            done.set()
            watcher.join(5)
        with db.session() as s:
            repo = Repository(s, org)
            d = repo.get(t.Demonstration, demo_id)
            r = repo.get(t.Report, d.report_id)
            (folder / "report.html").write_bytes(r.html or b"")
            (folder / "report.pdf").write_bytes(r.pdf or b"")
            (folder / "model.json").write_text(json.dumps(repo.version(d.model_id or "").document, indent=1, ensure_ascii=False), encoding="utf-8")
            results = {x["title"]: [repo.result(i).model_dump(mode="json", exclude={"data", "software", "started_at", "seconds"}) for i in x["run_ids"]] for x in d.steps}
            (folder / "results.json").write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    typer.echo(f"Written to {folder}/")


@app.command()
def scenario(files: Annotated[list[Path], typer.Argument(help="Scenario files: a reference system, changes to it, a study and the values it gave")], record: Annotated[bool, typer.Option(help="Write the values of this run into the file")] = False) -> None:
    """Repeat stored scenarios and compare with the values they gave before."""
    from genii_energy.scenarios import load, play
    from genii_energy.studies.core import StudyError

    good = True
    for path in files:
        try:
            given = load(path)
            result, rows = play(given)
        except (OSError, ValueError, StudyError) as e:
            typer.echo(f"{path}\n  {e}", err=True)
            good = False
            continue
        typer.echo(f"{given.title}\n  {result.summary}")
        if record:
            given.verdict = result.verdict
            given.expected = {k.key: k.value for k in result.kpis if isinstance(k.value, int | float)}
            path.write_text(json.dumps(given.model_dump(mode="json"), indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
            continue
        for r in rows:
            typer.echo(f"  {'ok  ' if r.ok else 'FAIL'} {r.label[:44]:44} {r.value:>14.6g} {r.expected:>14.6g} {r.unit}")
        same = result.verdict == given.verdict if given.verdict else result.verdict != "fail"
        if not same:
            typer.echo(f"  FAIL The checks say {result.verdict}, not {given.verdict or 'pass'}")
        good = good and same and all(r.ok for r in rows)
    raise typer.Exit(0 if good else 1)


@app.command()
def reference(folder: Annotated[Path, typer.Argument(help="Where the pages go")] = Path("docs/reference")) -> None:
    """Write the lists of studies, components, settings and endpoints, as they are in the code."""
    from genii_energy.reference import pages

    folder.mkdir(parents=True, exist_ok=True)
    for name, text in pages().items():
        (folder / name).write_text(text, encoding="utf-8")
        typer.echo(str(folder / name))


@app.command()
def ask(text: Annotated[list[str] | None, typer.Argument(help="One instruction, or several one after another")] = None, file: Annotated[Path | None, typer.Option(help="A file with one instruction on each line. Lines that start with # are remarks")] = None, model: Annotated[Path | None, typer.Option(help="A model in GENII JSON to start from")] = None, save: Annotated[Path | None, typer.Option(help="Where to write the model afterwards")] = None) -> None:
    """Give instructions in words. They are carried out here, without a server or a database."""
    from genii_energy.model.interchange import from_json
    from genii_energy.nlp.compiler import Session
    from genii_energy.nlp.pipeline import Pipeline, follow

    lines = [*(text or []), *([x.strip() for x in file.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")] if file else [])]
    if not lines:
        raise typer.BadParameter("Give an instruction, or a file of them")
    session = Session(system=from_json(model.read_text(encoding="utf-8")) if model else None)
    for line in lines:
        turn = Pipeline().run(line, session)
        session = follow(session, turn)
        typer.echo(f"> {line}\n{turn.reply}\n")
        for a in turn.plan.assumptions:
            typer.echo(f"  assumed: {a.text}")
        for q in turn.plan.questions:
            if q.text not in turn.reply:
                typer.echo(f"  open: {q.text}")
        typer.echo("")
    if save and session.system:
        save.write_text(session.system.model_dump_json(indent=1), encoding="utf-8")


@app.command()
def study(name: Annotated[str, typer.Argument(help="For example grid.power_flow. Empty lists them")] = "", inputs: Annotated[str, typer.Option(help="Inputs as JSON")] = "{}", model: Annotated[str, typer.Option(help="A model file or the name of a reference system")] = "") -> None:
    """Run one study and print its record."""
    from genii_energy.model.interchange import from_json
    from genii_energy.studies.core import StudyError, load_engines, run_study
    from genii_energy.templates import TEMPLATES, template

    if not name:
        for s in load_engines().values():
            typer.echo(f"{s.id:36} {s.title}")
        return
    system = None if not model else template(model) if model in TEMPLATES else from_json(Path(model).read_text(encoding="utf-8"))
    try:
        r = run_study(name, json.loads(inputs), system)
    except (StudyError, KeyError) as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(1) from None
    typer.echo(r.model_dump_json(indent=1))


@app.command()
def openapi() -> None:
    """Print the description of the API."""
    from genii_energy.reference import api_description

    typer.echo(json.dumps(api_description(), indent=1))


if __name__ == "__main__":
    app()
