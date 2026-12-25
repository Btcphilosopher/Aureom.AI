"""Studies: what exists, asking for a run, reading and comparing results, scenarios, reports and the demonstration."""

from __future__ import annotations

import csv
import io
import json
from typing import Any, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Response
from pydantic import BaseModel, Field, ValidationError

from genii_energy.agents import AGENTS
from genii_energy.agents.core import examine, handovers
from genii_energy.api import shapes
from genii_energy.api.deps import Reader, Records, Runs, Work, refuse
from genii_energy.api.models import named
from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.jobs.runner import store_traces
from genii_energy.model.system import ModelOperation
from genii_energy.studies.core import StudyResult, get_study, load_engines

router = APIRouter(tags=["Studies"])


class NewRun(BaseModel):
    study: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    model_id: str | None = None
    version: int | None = None


class NewScenario(BaseModel):
    model_id: str
    name: str = Field(min_length=1, max_length=160)
    description: str = Field("", max_length=5000)
    study: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    operations: list[ModelOperation] = Field(default_factory=list, max_length=500)


class NewReport(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    introduction: str = Field("", max_length=10000)
    run_ids: list[str] = Field(min_length=1, max_length=40)
    model_id: str | None = None
    version: int | None = None


def checked(study: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """Refuse bad inputs before anything is queued."""
    if study not in load_engines():
        raise refuse(404, "study", "There is no such study")
    try:
        get_study(study).input.model_validate(inputs)
    except ValidationError as e:
        raise refuse(422, "inputs", "; ".join(f"{'.'.join(map(str, x['loc'])) or 'input'}: {x['msg']}" for x in e.errors()[:6])) from None
    return inputs


@router.get("/studies")
def studies(repo: Reader) -> list[dict[str, Any]]:
    """Every study with its inputs, units, limits and examples in words."""
    return [s.describe() for s in load_engines().values()]


@router.get("/agents")
def agents(repo: Reader) -> list[dict[str, Any]]:
    """The agents, what each answers for and its studies."""
    return [{"key": a.key, "title": a.title, "mission": a.mission, "studies": [s.id for s in a.studies]} for a in AGENTS.values()]


@router.post("/runs", status_code=202)
def start(given: NewRun, repo: Runs, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Queue a study. The result arrives under the same identifier."""
    inputs = checked(given.study, given.inputs)
    if get_study(given.study).needs_model and not given.model_id:
        raise refuse(422, "model", "This study needs an open model")
    run = repo.queue_run(given.study, inputs, given.model_id, given.version)
    work.submit(repo, "study", run.id)
    repo.audit("study.run", "run", run.id, study=given.study, model=given.model_id)
    later.add_task(work.go)
    return shapes.run(run)


@router.get("/runs")
def runs(repo: Reader, model_id: str | None = None, study: str | None = None, agent: str | None = None, limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)) -> list[dict[str, Any]]:
    """Runs, newest first, by model, study or agent."""
    where = [getattr(t.StudyRun, k) == v for k, v in (("model_id", model_id), ("study", study), ("agent", agent)) if v]
    return [shapes.run(r) for r in repo.find(t.StudyRun, *where, limit=limit, offset=offset)]


@router.get("/runs/compare")
def compare(repo: Reader, ids: str = Query(max_length=400)) -> dict[str, Any]:
    """The same quantities of several runs side by side."""
    found = [repo.get(t.StudyRun, i) for i in dict.fromkeys(ids.split(","))][:8]
    rows: dict[str, dict[str, Any]] = {}
    for r in found:
        for k in r.kpis:
            row = rows.setdefault(f"{k['key']}|{k['unit']}", {"label": k["label"], "unit": k["unit"], "values": {}})
            row["values"][r.id] = k["value"]
    changed = sorted({k for r in found for k in r.inputs if len({json.dumps(x.inputs.get(k), sort_keys=True) for x in found}) > 1})
    names = {s.id: s.name for s in repo.find(t.Scenario, t.Scenario.id.in_([r.scenario_id for r in found if r.scenario_id]))}
    return {"runs": [{**shapes.run(r), "scenario": names.get(r.scenario_id)} for r in found], "rows": list(rows.values()), "inputs": [{"input": k, "values": {r.id: r.inputs.get(k) for r in found}} for k in changed]}


@router.get("/runs/{run_id}")
def get_run(run_id: str, repo: Reader) -> dict[str, Any]:
    """A run with its result, checks, assumptions and what the validation agent says."""
    r = repo.get(t.StudyRun, run_id)
    out = shapes.run(r, full=True)
    if r.result:
        result = StudyResult.model_validate(r.result)
        system = repo.system_of(r)
        out["verdict_by_validation"] = examine(result, system).model_dump()
        out["next_steps"] = [h.model_dump() for h in handovers(result, system, {r.study})]
    return out


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, repo: Runs) -> dict[str, Any]:
    """Take a run out of the queue, or ignore its result when it has begun."""
    r = repo.get(t.StudyRun, run_id, lock=True)
    if r.state not in ("queued", "running"):
        raise refuse(409, "finished", "This run has already ended")
    r.state, r.finished_at = "cancelled", now()
    repo.changed("run", run_id, state="cancelled")
    return shapes.run(r)


@router.get("/runs/{run_id}/export")
def export(run_id: str, repo: Reader, format: Literal["json", "csv"] = "json") -> Response:
    """The result as JSON, or its values and tables as CSV."""
    result = repo.result(run_id)
    if format == "json":
        return Response(result.model_dump_json(indent=1), media_type="application/json", headers={"Content-Disposition": f'attachment; filename="{result.study}-{run_id[:8]}.json"'})
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["# Study", result.title])
    w.writerow(["# Record", run_id])
    w.writerow(["# Engine", f"{result.engine.name} {result.engine.version}"])
    w.writerow(["# Synthetic model", "yes" if result.synthetic else "no"])
    w.writerow([])
    w.writerow(["Quantity", "Value", "Unit"])
    w.writerows([_safe(k.label), _safe(k.value), k.unit] for k in result.kpis)
    for table in result.tables:
        w.writerow([])
        w.writerow([_safe(table.title)])
        w.writerow([_safe(f"{c.label} ({c.unit})" if c.unit else c.label) for c in table.columns])
        w.writerows([_safe(r.get(c.key)) for c in table.columns] for r in table.rows)
    for chart in result.charts:
        w.writerow([])
        w.writerow([_safe(chart.title), chart.y_unit])
        w.writerow([_safe(chart.x_label), *(_safe(x.label) for x in chart.traces)])
        w.writerows([x, *(tr.values[i] for tr in chart.traces)] for i, x in enumerate(chart.x))
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{result.study}-{run_id[:8]}.csv"'})


def _safe(value: Any) -> Any:
    """Text that a spreadsheet would run as a formula is written as text."""
    return f"'{value}" if isinstance(value, str) and value[:1] in "=+-@\t\r" else value


@router.post("/runs/{run_id}/series", status_code=201)
def keep_series(run_id: str, repo: Records) -> dict[str, Any]:
    """Store the curves of a result as time series, marked as simulation."""
    r = repo.get(t.StudyRun, run_id)
    ids = store_traces(repo, repo.result(run_id), r.model_id, r.study)
    if not ids:
        raise refuse(422, "series", "This result has no curves over time")
    return {"series_ids": ids}


# --- Scenarios ---


@router.get("/scenarios")
def scenarios(repo: Reader, model_id: str | None = None) -> list[dict[str, Any]]:
    """Stored scenarios with their runs."""
    out = []
    for x in repo.find(t.Scenario, *([t.Scenario.model_id == model_id] if model_id else [])):
        history = repo.find(t.StudyRun, t.StudyRun.scenario_id == x.id, limit=20)
        out.append({**shapes.row(x), "runs": [shapes.run(r) for r in history]})
    return out


@router.post("/scenarios", status_code=201)
def add_scenario(given: NewScenario, repo: Runs) -> dict[str, Any]:
    """A named study with its inputs and, if wanted, changes to the model that apply only here."""
    checked(given.study, given.inputs)
    system = repo.system(given.model_id)
    given.operations = named(system, given.operations)
    system.apply(given.operations)
    row = repo.add(t.Scenario(**given.model_dump(mode="json")))
    repo.audit("scenario.create", "scenario", row.id, name=given.name, study=given.study)
    return {**shapes.row(row), "runs": []}


@router.post("/scenarios/{scenario_id}/run", status_code=202)
def run_scenario(scenario_id: str, repo: Runs, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Run the study of a scenario again, with its changes applied to the current version."""
    x = repo.get(t.Scenario, scenario_id)
    run = repo.queue_run(x.study, dict(x.inputs), x.model_id, None, scenario_id=x.id)
    work.submit(repo, "study", run.id)
    later.add_task(work.go)
    return shapes.run(run)


# --- Reports ---


@router.get("/reports")
def reports(repo: Reader) -> list[dict[str, Any]]:
    """Reports and their state."""
    return [shapes.report(r) for r in repo.find(t.Report)]


@router.post("/reports", status_code=202)
def add_report(given: NewReport, repo: Runs, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Write a report from finished runs."""
    found = [repo.get(t.StudyRun, i) for i in given.run_ids]
    if missing := [r.title for r in found if r.result is None]:
        raise refuse(422, "runs", f"Without a result: {', '.join(missing)}")
    models = {(r.model_id, r.version) for r in found if r.model_id}
    model_id, version = (given.model_id, given.version) if given.model_id else next(iter(models)) if len(models) == 1 else (None, None)
    if model_id:
        repo.version(model_id, version)
    row = repo.add(t.Report(model_id=model_id, version=version, title=given.title, introduction=given.introduction, parts=[{"run_id": r.id} for r in found], author=repo.actor))
    work.submit(repo, "report", row.id)
    repo.audit("report.create", "report", row.id, title=given.title, runs=len(found))
    later.add_task(work.go)
    return shapes.report(row)


@router.get("/reports/{report_id}")
def get_report(report_id: str, repo: Reader) -> dict[str, Any]:
    """A report without its pages."""
    return shapes.report(repo.get(t.Report, report_id))


@router.get("/reports/{report_id}/{form}")
def download(report_id: str, form: Literal["html", "pdf"], repo: Reader) -> Response:
    """The report as a web page or as PDF."""
    r = repo.get(t.Report, report_id)
    body = r.html if form == "html" else r.pdf
    if body is None:
        raise refuse(409, "not_ready", "The report is not ready")
    if form == "html":
        return Response(body, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"})
    name = "".join(c if c.isascii() and c.isalnum() else "-" for c in r.title.lower()).strip("-")[:80] or "report"
    return Response(body, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}.pdf"'})


# --- Demonstration ---


@router.get("/demonstrations")
def demonstrations(repo: Reader) -> list[dict[str, Any]]:
    """Demonstrations that were started."""
    return [shapes.row(d) for d in repo.find(t.Demonstration, limit=20)]


@router.post("/demonstrations", status_code=202)
def demonstrate(repo: Runs, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Build and study the synthetic system in fourteen steps."""
    from genii_energy.demo import blank

    if repo.count(t.Demonstration, t.Demonstration.state.in_(("queued", "running"))):
        raise refuse(409, "running", "A demonstration is already running")
    d = repo.add(t.Demonstration(requested_by=repo.user_id, steps=blank()))
    work.submit(repo, "demo", d.id)
    repo.audit("demonstration.start", "demonstration", d.id)
    later.add_task(work.go)
    return shapes.row(d)


@router.get("/demonstrations/{demo_id}")
def demonstration(demo_id: str, repo: Reader) -> dict[str, Any]:
    """The fourteen steps with their state, summary and runs."""
    return shapes.row(repo.get(t.Demonstration, demo_id))
