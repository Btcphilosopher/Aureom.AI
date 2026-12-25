"""Doing the work behind a job. Calculations run outside any database transaction; results are stored in short ones."""

from __future__ import annotations

import logging
import multiprocessing
import time
from collections.abc import Callable
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from genii_energy import demo
from genii_energy.agents.core import review
from genii_energy.config import Settings
from genii_energy.connectors import CONNECTORS, ConnectorError
from genii_energy.connectors.core import Client, assess, graded, mode_of
from genii_energy.db import tables as t
from genii_energy.db.base import Database, now
from genii_energy.db.repository import Conflict, NotFound, Repository
from genii_energy.jobs import queue
from genii_energy.model.system import EnergySystem
from genii_energy.model.validation import validate
from genii_energy.nlp import commands as c
from genii_energy.nlp.compiler import Session
from genii_energy.nlp.measured import Reading
from genii_energy.nlp.pipeline import Pipeline, Stage, Turn, follow
from genii_energy.reports import Part, ReportInput, as_html, as_pdf
from genii_energy.reports.figures import network_map
from genii_energy.security.crypto import Vault
from genii_energy.studies.core import StudyError, StudyResult, count, get_study, run_study
from genii_energy.templates import template

log = logging.getLogger("genii_energy.jobs")
BROKEN = "The calculation stopped with an unexpected error. The server log has the details."
WINDOW = 12
"""Results of a conversation that later questions can refer to."""


class Runner:
    def __init__(self, db: Database, settings: Settings) -> None:
        self.db, self.settings = db, settings
        self._interpreter: Any = None

    # --- Entry ---

    def submit(self, repo: Repository, kind: str, target_id: str) -> str:
        """Queue work. The caller commits, then calls `go`."""
        return repo.enqueue(kind, target_id).id

    def go(self, *job_ids: str) -> None:
        """Let the queued work start: wake the workers, or do it here."""
        if self.settings.inline:
            while job := queue.claim(self.db, "inline", self.settings.lease_seconds):
                if job[0]:
                    self.do(*job, worker="inline")
        else:
            wake(self.settings)

    def do(self, job_id: str, org: str, kind: str, target: str, worker: str) -> None:
        """Run one job and settle it, whatever happens."""
        work: Callable[[str, str], None] = {"study": self.study, "message": self.message, "report": self.report, "ingest": self.ingest, "demo": self.demonstration}[kind]
        error = ""
        try:
            work(org, target)
        except Exception as e:
            expected = isinstance(e, StudyError | ConnectorError | Conflict | NotFound)
            error = str(e) if expected else BROKEN
            if not expected:
                log.exception("Job %s (%s) failed", job_id, kind)
            self._fail(org, kind, target, error)
        queue.finish(self.db, job_id, worker, error)

    def give_up(self, org: str, kind: str, target: str) -> None:
        self._fail(org, kind, target, "The worker was lost three times while doing this")

    def _fail(self, org: str, kind: str, target: str, error: str) -> None:
        table: Any = {"study": t.StudyRun, "message": t.ChatMessage, "report": t.Report, "ingest": t.Ingestion, "demo": t.Demonstration}[kind]
        with self.db.session() as s, suppress(NotFound):
            repo = Repository(s, org)
            row = repo.get(table, target)
            if row.state == "cancelled":
                return
            row.state, row.error = "failed", error
            if hasattr(row, "finished_at"):
                row.finished_at = now()
            if kind == "demo":
                row.steps = [{**x, "state": "failed" if x["state"] == "running" else x["state"]} for x in row.steps]
            repo.changed(TOPIC[kind], target, state="failed")

    # --- Studies ---

    def _calculate(self, org: str, run_id: str, system: EnergySystem | None, ahead: Future[StudyResult] | None = None) -> StudyResult:
        """Run a stored run and store what came out. `ahead` is the same calculation, already under way elsewhere."""
        with self.db.session() as s:
            repo = Repository(s, org)
            run = repo.get(t.StudyRun, run_id)
            if run.state == "cancelled":
                raise StudyError("This run was cancelled")
            run.state = "running"
            repo.changed("run", run_id, state="running", study=run.study)
            study, inputs = run.study, dict(run.inputs)
        try:
            result = ahead.result() if ahead else run_study(study, inputs, system)
        except Exception as e:
            self._fail(org, "study", run_id, str(e) if isinstance(e, StudyError) else BROKEN)
            raise
        with self.db.session() as s:
            repo = Repository(s, org)
            run = repo.get(t.StudyRun, run_id)
            if run.state != "cancelled":
                repo.store_result(run, result)
                self._events(repo, run, result)
        return result

    @staticmethod
    def _events(repo: Repository, run: t.StudyRun, result: StudyResult) -> None:
        """What a simulation finds wrong is an event of the simulation, never of the real world."""
        for x in result.checks:
            if x.status in ("fail", "warning"):
                text = f"{result.title}: {x.label}" + (f". {x.detail}" if x.detail else "")
                repo.add(t.OperationalEvent(model_id=run.model_id, at=now(), mode="simulation", level="critical" if x.status == "fail" else "warning", text=text[:1000], run_id=run.id))

    def study(self, org: str, run_id: str) -> None:
        with self.db.session() as s:
            repo = Repository(s, org)
            run = repo.get(t.StudyRun, run_id)
            system = repo.system_of(run)
            if system is not None and run.scenario_id:
                run.model_digest = system.digest()
        self._calculate(org, run_id, system)

    # --- Instructions ---

    def interpreter(self) -> Any:
        """Claude when it is wanted and can be reached; otherwise the rules."""
        mode = self.settings.language_model
        if mode == "off":
            return None
        if self._interpreter is None:
            from genii_energy.nlp.claude import ClaudeInterpreter

            if mode == "claude" or ClaudeInterpreter.available():
                self._interpreter = ClaudeInterpreter(self.settings.anthropic_model)
            else:
                self._interpreter = False
        return self._interpreter or None

    def _readings(self, org: str, quantity: str, at: datetime | None) -> list[Reading]:
        """Measurements near a time, or the newest ones. Simulated and synthetic series are left out."""
        with self.db.session() as s:
            repo, out = Repository(s, org), []
            for x in repo.find(t.Series, t.Series.quantity == quantity, t.Series.mode.in_(("live", "historical")), t.Series.synthetic.is_(False), order=t.Series.name, limit=100):
                if at is None:
                    m = repo.latest(x.id)
                else:
                    near = [v for v in repo.values(x.id, at - timedelta(hours=1), at + timedelta(hours=1)) if v.value is not None]
                    m = min(near, key=lambda v: abs(v.at - at), default=None)
                if m and m.value is not None:
                    out.append(Reading(x.name, m.value, x.unit, m.at, x.source))
            return out

    def message(self, org: str, message_id: str) -> None:
        with self.db.session() as s:
            repo = Repository(s, org)
            m = repo.get(t.ChatMessage, message_id)
            talk = repo.get(t.Conversation, m.conversation_id)
            user = s.get(t.User, talk.user_id)
            actor = user.name if user else "system"
            text, model_id, user_id = m.text, talk.model_id, talk.user_id
            session = Session()
            version = None
            if model_id:
                row = repo.version(model_id)
                version, session.system = row.number, EnergySystem.model_validate(row.document)
            session.focus = list(talk.focus)
            session.last_study = c.StudyRequest.model_validate(talk.last_study) if talk.last_study else None
            for run_id in talk.last_runs:
                with suppress(NotFound):
                    session.results.append(repo.result(run_id))
            m.state = "running"
            repo.changed("message", message_id, state="running", conversation=talk.id)
        session.readings = lambda quantity, at: self._readings(org, quantity, at)
        state: dict[str, Any] = {"model": model_id, "version": version, "runs": []}

        def on_stage(stage: Stage) -> None:
            with self.db.session() as s:
                repo = Repository(s, org)
                m = repo.get(t.ChatMessage, message_id)
                m.stage = stage.name
                m.detail = {**m.detail, "stages": [*m.detail.get("stages", []), vars(stage)]}
                repo.changed("message", message_id, stage=stage.name, number=stage.number)

        blank = session.system is not None and not session.system.components
        kept = session.system.name if session.system else ""

        def on_change(plan: c.Plan, system: EnergySystem) -> None:
            if blank and plan.new_model:  # An open model without components is there to be filled, and keeps its name.
                plan.new_model, system = False, system.model_copy(update={"name": kept})
            with self.db.session() as s:
                repo = Repository(s, org, user_id, actor)
                if plan.new_model or not state["model"]:
                    made = repo.create_model(system, plan.model_name or system.name, plan.template, text, plan.operations)
                    state["model"], state["version"] = made.id, 1
                else:
                    state["version"] = repo.commit(state["model"], state["version"], system, plan.operations, text).number
                repo.get(t.Conversation, talk.id).model_id = state["model"]

        def execute(study: str, inputs: dict[str, Any], system: EnergySystem | None) -> StudyResult:
            with self.db.session() as s:
                needs = get_study(study).needs_model
                run = Repository(s, org, user_id, actor).queue_run(study, inputs, state["model"] if needs else None, state["version"] if needs else None, message_id=message_id)
                run_id = run.id
            state["runs"].append(run_id)
            try:
                return self._calculate(org, run_id, system)
            except StudyError:
                raise
            except Exception:
                log.exception("Study %s failed", study)
                raise StudyError(BROKEN) from None

        turn = Pipeline(self.interpreter(), execute, on_stage, on_change).run(text, session)
        reply = self._undo(org, user_id, actor, turn, state) if turn.plan.undo else turn.reply
        after = follow(session, turn)
        with self.db.session() as s:
            repo = Repository(s, org, user_id, actor)
            m, talk = repo.get(t.ChatMessage, message_id), repo.get(t.Conversation, m.conversation_id)
            m.state, m.reply, m.finished_at = "done", reply, now()
            m.model_id, m.version, m.run_ids = state["model"], state["version"], state["runs"]
            m.detail = detail(turn)
            if talk.title == "New conversation":
                talk.title = text.strip().splitlines()[0][:100]
            talk.focus, talk.updated_at = after.focus, now()
            talk.last_study = after.last_study.model_dump(mode="json") if after.last_study else None
            finished = [r for r in state["runs"] if repo.get(t.StudyRun, r).state == "done"]
            if finished:
                talk.last_runs = finished[-WINDOW:]
            repo.changed("message", message_id, state="done", conversation=talk.id, model=state["model"])

    def _undo(self, org: str, user_id: str, actor: str, turn: Turn, state: dict[str, Any]) -> str:
        if not state["model"]:
            return "No model is open, so there is nothing to undo."
        with self.db.session() as s:
            repo = Repository(s, org, user_id, actor)
            made = repo.undo(state["model"])
            if made is None:
                return "This is the first version of the model, so there is nothing to undo."
            state["version"] = made.number
            turn.system, turn.changed = EnergySystem.model_validate(made.document), True
            return f"The last change is taken back. {made.summary}, now version {made.number}."

    # --- Reports ---

    def report(self, org: str, report_id: str) -> None:
        with self.db.session() as s:
            repo = Repository(s, org)
            r = repo.get(t.Report, report_id)
            r.state = "running"
            repo.changed("report", report_id, state="running")
            parts = [Part(repo.result(x["run_id"]), x.get("title", ""), x.get("text", ""), x["run_id"]) for x in r.parts]
            system = version = None
            maturity = "conceptual"
            if r.model_id:
                v = repo.version(r.model_id, r.version)
                system, version, maturity = EnergySystem.model_validate(v.document), v.number, v.maturity
            org_row = s.get(t.Organisation, org)
            given = ReportInput(r.title, r.author, org_row.name if org_row else "", parts, system, version, maturity, r.introduction)
        flow = next((p.result for p in parts if p.result.study == "grid.power_flow" and system and p.result.model_digest == system.digest()), None)
        if system and flow:
            loading = {k: v["loading_percent"] for k, v in flow.data.get("branches", {}).items()}
            if network_map(system, loading):
                given.figures.append(("Loading of the lines in the first power flow of this report", lambda kind: network_map(system, loading, kind) or b""))
        html, pdf = as_html(given).encode(), as_pdf(given)
        with self.db.session() as s:
            repo = Repository(s, org)
            r = repo.get(t.Report, report_id)
            r.html, r.pdf, r.state = html, pdf, "done"
            repo.changed("report", report_id, state="done")

    # --- Data ---

    def ingest(self, org: str, ingestion_id: str) -> None:
        with self.db.session() as s:
            repo = Repository(s, org)
            row = repo.get(t.Ingestion, ingestion_id)
            row.state = "running"
            repo.changed("ingestion", ingestion_id, state="running")
            key, feed_key, parameters = row.connector, row.feed, dict(row.parameters)
            credential, options = connector_secrets(repo, key, self.settings)
        connector = CONNECTORS[key]
        feed = connector.feed(feed_key)
        with Client(connector, credential, options, self.settings.connector_timeout) as client:
            try:
                got = feed.fetch(client, feed.parameters.model_validate(parameters))
            except ConnectorError as e:
                if not client.urls:  # The source itself did not answer; a wrong column would not change its state.
                    with self.db.session() as s:
                        set_connection(Repository(s, org), key, "failed", str(e))
                raise
            urls = client.urls
        fetched = now()
        if not any(p.values for p in got.series) and not any(p.features for p in got.places):
            raise ConnectorError(f"{connector.title} answered, but without data for this request")
        with self.db.session() as s:
            repo = Repository(s, org)
            row = repo.get(t.Ingestion, ingestion_id)
            quality, ids, rows = {}, [], 0
            for p in got.series:
                if not p.values:
                    continue
                quality[p.key] = assess(p, fetched)
                series = repo.store_series(
                    graded(p), key=p.key, name=p.name, quantity=p.quantity, unit=p.unit, mode=mode_of(p, fetched), source=connector.title, connector=key, region=p.region,
                    interval_minutes=p.interval_minutes, fetched_at=fetched, details={"kind": "forecast" if p.forecast else "measured", "licence": connector.licence, "url": urls[-1] if urls else "", "quality": quality[p.key]},
                )  # fmt: skip
                ids.append(series.id)
                rows += len(p.values)
                if p.market and not repo.count(t.MarketProduct, t.MarketProduct.series_id == series.id):
                    repo.add(t.MarketProduct(series_id=series.id, **p.market))
            for place in got.places:
                body = {"type": "FeatureCollection", "features": place.features, "source": connector.title, "licence": connector.licence, "fetched_at": fetched.isoformat()}
                store_document(repo, f"{place.name}.geojson", "application/geo+json", dumps(body), connector.title)
                rows += len(place.features)
            row.state, row.rows, row.quality, row.series_ids, row.url, row.finished_at = "done", rows, quality, ids, "\n".join(urls)[:4000], fetched
            row.source_time = max((at for p in got.series if not p.forecast for at, _ in p.values), default=None)
            set_connection(repo, key, "connected", f"{count(rows, 'value')} read")
            repo.changed("ingestion", ingestion_id, state="done", connector=key)

    # --- Demonstration ---

    def demonstration(self, org: str, demo_id: str) -> None:
        """The steps appear one after the other. What needs only the model is calculated side by side before its turn."""
        n = self.settings.side_by_side
        if n < 2:
            return self._demonstration(org, demo_id, None)
        pool = ProcessPoolExecutor(n, mp_context=multiprocessing.get_context("spawn"))
        try:
            self._demonstration(org, demo_id, pool)
        finally:
            pool.shutdown(cancel_futures=True)

    def _demonstration(self, org: str, demo_id: str, pool: ProcessPoolExecutor | None) -> None:
        with self.db.session() as s:
            repo = Repository(s, org)
            d = repo.get(t.Demonstration, demo_id)
            user = s.get(t.User, d.requested_by) if d.requested_by else None
            user_id, actor = (user.id, user.name) if user else (None, "system")
            d.state, d.steps = "running", demo.blank()
        done: dict[int, list[StudyResult]] = {}
        ids: dict[int, list[str]] = {}

        def tell(number: int, **values: Any) -> None:
            with self.db.session() as s:
                repo = Repository(s, org)
                d = repo.get(t.Demonstration, demo_id)
                d.steps = [{**x, **values} if x["number"] == number else x for x in d.steps]
                repo.changed("demo", demo_id, step=number, state=values.get("state"))

        system = template(demo.TEMPLATE)
        ahead = {(n, i): pool.submit(run_study, study, inputs, system) for n, i, study, inputs in demo.independent()} if pool else {}
        model_id = ""
        for number, step in enumerate(demo.STEPS, 1):
            clock = time.perf_counter()
            tell(number, state="running")
            summary = ""
            if number == 1:
                with self.db.session() as s:
                    repo = Repository(s, org, user_id, actor)
                    model_id = repo.create_model(system, "Demonstration region", demo.TEMPLATE, "Built for the demonstration").id
                    repo.get(t.Demonstration, demo_id).model_id = model_id
                errors = [f for f in validate(system) if f.level == "error"]
                remarks = review(system)
                summary = f"{count(len(system.components), 'component')}. The model check found {count(len(errors), 'error')}, and the review by the agents {count(len(remarks), 'remark')}."
            elif number == 13:
                summary = self._demo_report(org, user_id, actor, demo_id, model_id, done, ids)
            elif step.reads:
                done[number], ids[number] = done[step.reads], ids[step.reads]
                summary = done[number][0].summary
                if number == 5:
                    r = done[number][0]
                    summary = f"Losses are {r.kpi('losses_mw'):.3g} MW, {100 * r.kpi('losses_mw') / r.kpi('demand_mw'):.2g} % of the demand of {r.kpi('demand_mw'):,.0f} MW."
            else:
                done[number], ids[number] = [], []
                for i, (study, inputs) in enumerate(step.studies(done)):
                    with self.db.session() as s:
                        needs = get_study(study).needs_model or inputs.get("scope") == "model"
                        run = Repository(s, org, user_id, actor).queue_run(study, inputs, model_id if needs else None, 1 if needs else None, demonstration_id=demo_id)
                        ids[number].append(run.id)
                    done[number].append(self._calculate(org, ids[number][-1], system, ahead.get((number, i))))
                if number == 2:
                    with self.db.session() as s:
                        store_traces(Repository(s, org, user_id, actor), done[2][0], model_id, "profiles")
                summary = " ".join(r.summary for r in done[number])
            spent = sum(r.seconds for r in done[number]) if number in done and not step.reads else time.perf_counter() - clock
            tell(number, state="done", summary=summary, run_ids=ids.get(number, []), seconds=round(spent, 2), verdict=worst(done.get(number, [])))
        with self.db.session() as s:
            repo = Repository(s, org, user_id, actor)
            repo.get(t.Demonstration, demo_id).state = "done"
            repo.changed("demo", demo_id, state="done")

    def _demo_report(self, org: str, user_id: str | None, actor: str, demo_id: str, model_id: str, done: dict[int, list[StudyResult]], ids: dict[int, list[str]]) -> str:
        parts = [
            {"run_id": run, "title": demo.STEPS[n - 1].title if i == 0 else r.title, "text": demo.STEPS[n - 1].purpose if i == 0 else ""}
            for n, results in done.items() if not demo.STEPS[n - 1].reads for i, (r, run) in enumerate(zip(results, ids[n], strict=True))
        ]  # fmt: skip
        with self.db.session() as s:
            repo = Repository(s, org, user_id, actor)
            r = repo.add(t.Report(model_id=model_id, version=1, title="Demonstration region: system study", parts=parts, author=actor, introduction="A synthetic system of British character, built and studied in fourteen steps. Every figure below was calculated for this report."))
            repo.get(t.Demonstration, demo_id).report_id = r.id
            repo.audit("report.create", "report", r.id, title=r.title)
            report_id = r.id
        self.report(org, report_id)
        return f"The report covers {count(len(parts), 'study', 'studies')}, as a web page and as PDF."


TOPIC = {"study": "run", "message": "message", "report": "report", "ingest": "ingestion", "demo": "demo"}


def worst(results: list[StudyResult]) -> str | None:
    order = ("pass", "warning", "fail")
    return max((r.verdict for r in results), key=order.index, default=None)


def detail(turn: Turn) -> dict[str, Any]:
    p = turn.plan
    return {
        "interpreter": p.interpreter, "explained_by": turn.explained_by, "intent": p.intent, "changed": turn.changed or p.undo, "new_model": p.new_model, "ok": turn.ok,
        "stages": [vars(x) for x in turn.stages], "done": p.done, "answers": p.answers, "assumptions": [x.model_dump(mode="json") for x in p.assumptions], "questions": [x.model_dump(mode="json") for x in p.questions],
        "problems": p.problems, "unused": p.unused, "operations": [x.model_dump(mode="json", exclude_defaults=True) for x in p.operations], "studies": [x.model_dump(mode="json") for x in p.studies],
        "verdicts": [x.model_dump(mode="json") for x in turn.verdicts], "findings": [x.model_dump(mode="json") for x in turn.findings], "messages": [x.model_dump(mode="json") for x in turn.messages],
        "next_steps": [x.model_dump(mode="json") for x in turn.next_steps],
    }  # fmt: skip


def dumps(body: Any) -> bytes:
    import json

    return json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()


def store_document(repo: Repository, name: str, media_type: str, content: bytes, author: str, model_id: str | None = None, component_id: str | None = None) -> t.Document:
    import hashlib

    return repo.add(t.Document(name=name[:200], media_type=media_type, size=len(content), sha256=hashlib.sha256(content).hexdigest(), content=content, author=author, model_id=model_id, component_id=component_id))


def store_traces(repo: Repository, result: StudyResult, model_id: str | None, name: str) -> list[str]:
    """Keep the hourly curves of a result as series. They are simulation, and stay marked as such."""
    ids = []
    for chart in result.charts:
        if len(chart.x) < 2 or not isinstance(chart.x[0], str) or chart.x[0][4:5] != "-":
            continue
        times = [datetime.fromisoformat(x) for x in chart.x]
        times = [x if x.tzinfo else x.replace(tzinfo=UTC) for x in times]
        step = round((times[1] - times[0]).total_seconds() / 60)
        for trace in chart.traces:
            rows = [(at, None if v is None else float(v), "good" if v is not None else "missing") for at, v in zip(times, trace.values, strict=True)]
            row = repo.store_series(
                rows, key=f"{name}.{model_id or 'none'}.{chart.key}.{trace.key}".lower().replace(" ", "_")[:160], name=trace.label, quantity=chart.y_label.lower(), unit=chart.y_unit, mode="simulation", source=f"{result.title}, {result.engine.name}"[:160],
                synthetic=True, model_id=model_id, interval_minutes=step, fetched_at=now(), details={"kind": "calculated", "study": result.study, "inputs": result.inputs},
            )  # fmt: skip
            ids.append(row.id)
    return ids


def connector_secrets(repo: Repository, key: str, settings: Settings) -> tuple[str | None, dict[str, Any]]:
    """The key and options of a connector, for the request that needs them and nothing else."""
    row = repo.s.scalar(repo.query(t.ConnectorConfig).where(t.ConnectorConfig.key == key))
    options = dict(row.options) if row else {}
    fixed = {"genii_finance": settings.genii_finance_url, "genii_enterprise": settings.genii_enterprise_url}.get(key)
    if fixed:
        options["base"] = fixed
    return Vault(settings.key()).open(row.credential) if row and row.credential else None, options


def set_connection(repo: Repository, key: str, state: str, message: str) -> t.ConnectorConfig:
    row = repo.s.scalar(repo.query(t.ConnectorConfig).where(t.ConnectorConfig.key == key))
    if row is None:
        row = repo.add(t.ConnectorConfig(key=key, enabled=True))
    row.state, row.message, row.tested_at = state, message[:500], now()
    repo.changed("connector", key, state=state)
    return row


# --- Waking ---


def wake(settings: Settings) -> None:
    """Tell waiting workers through Redis, if there is one. They look by themselves anyway."""
    if settings.redis_url:
        import redis

        with suppress(redis.RedisError):
            redis.from_url(settings.redis_url, socket_timeout=1).lpush("genii-energy:wake", "1")
