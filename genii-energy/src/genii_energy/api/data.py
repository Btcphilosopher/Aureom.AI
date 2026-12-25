"""Time series, connectors, documents and emission factors."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import func, select

from genii_energy import catalogue as cat
from genii_energy.api import shapes
from genii_energy.api.deps import Config, Importer, Reader, Records, Work, may, refuse
from genii_energy.connectors import CONNECTORS, ConnectorError
from genii_energy.connectors.core import Client, Points, aware
from genii_energy.connectors.core import assess as quality_of
from genii_energy.connectors.registry import read_csv
from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.db.repository import Repository
from genii_energy.jobs.runner import connector_secrets, set_connection, store_document
from genii_energy.security.crypto import Vault

router = APIRouter(tags=["Data"])
Manager = Annotated[Repository, Depends(may("manage_connectors"))]
NAME = re.compile(r"[^a-z0-9]+")


class ConnectorChange(BaseModel):
    enabled: bool | None = None
    options: dict[str, str] | None = None
    credential: str | None = Field(None, max_length=4000)
    """A new key. An empty text removes the stored one. It is never sent back."""


class Ingest(BaseModel):
    feed: str
    parameters: dict[str, Any] = Field(default_factory=dict)


class Send(BaseModel):
    run_id: str


class Factor(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_]{2,64}$")
    name: str = Field(min_length=1, max_length=160)
    scope: Literal[1, 2, 3]
    value: float = Field(ge=0)
    unit: str = Field(min_length=1, max_length=32)
    year: int | None = Field(None, ge=1990, le=2100)
    source: str = Field(min_length=3, max_length=300)


# --- Series ---


@router.get("/series")
def series(repo: Reader, mode: str | None = None, quantity: str | None = None, model_id: str | None = None) -> list[dict[str, Any]]:
    """Time series with their unit, mode and source."""
    where = [getattr(t.Series, k) == v for k, v in (("mode", mode), ("quantity", quantity), ("model_id", model_id)) if v]
    rows = repo.find(t.Series, *where, order=t.Series.name, limit=2000)
    ids = [r.id for r in rows]
    spans = {x[0]: x[1:] for x in repo.s.execute(select(t.Measurement.series_id, func.min(t.Measurement.at), func.max(t.Measurement.at), func.count()).where(t.Measurement.series_id.in_(ids)).group_by(t.Measurement.series_id))} if ids else {}
    return [{**shapes.row(r), "first": spans.get(r.id, (None,))[0], "last": spans.get(r.id, (None, None))[1], "points": spans.get(r.id, (None, None, 0))[2]} for r in rows]


@router.get("/series/{series_id}/values")
def values(series_id: str, repo: Reader, start: datetime | None = None, end: datetime | None = None, limit: int = Query(5000, ge=1, le=50000)) -> dict[str, Any]:
    """Values of a series in a period."""
    row = repo.get(t.Series, series_id)
    found = repo.values(series_id, aware(start), aware(end), limit)
    return {"series": shapes.row(row), "at": [m.at for m in found], "values": [m.value for m in found], "quality": [m.quality for m in found]}


@router.post("/series/import", status_code=201)
def import_series(
    repo: Importer, file: Annotated[UploadFile, File()], time: Annotated[str, Form()], value: Annotated[str, Form()], name: Annotated[str, Form(min_length=1, max_length=200)],
    quantity: Annotated[str, Form(min_length=1, max_length=64)], unit: Annotated[str, Form(min_length=1, max_length=24)], source: Annotated[str, Form(min_length=3, max_length=160)],
    mode: Annotated[Literal["historical", "simulation"], Form()] = "historical",
) -> dict[str, Any]:  # fmt: skip
    """Two columns of a CSV file. The person who uploads it says where it comes from; it is never marked as live."""
    try:
        text = file.file.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        raise refuse(422, "file", "The file is not text in UTF-8") from None
    try:
        rows = read_csv(text, time, value)
    except ConnectorError as e:
        raise refuse(422, "file", str(e)) from None
    points = Points(NAME.sub("-", name.lower()).strip("-") or "series", name, quantity, unit, rows)  # type: ignore[arg-type]
    grade = quality_of(points)
    row = repo.store_series([(at, v, "good" if v is not None else "missing") for at, v in rows], key=f"import.{points.key}"[:160], name=name, quantity=quantity, unit=unit, mode=mode, source=source, fetched_at=now(), details={"kind": "imported", "file": file.filename, "quality": grade})
    store_document(repo, file.filename or "series.csv", "text/csv", text.encode(), repo.actor)
    repo.audit("series.import", "series", row.id, name=name, source=source, points=len(rows))
    return {**shapes.row(row), "quality": grade}


# --- Connectors ---


def show(key: str, row: t.ConnectorConfig | None, configured: bool) -> dict[str, Any]:
    c = CONNECTORS[key]
    return {
        "key": key, "title": c.title, "operator": c.operator, "home": c.home, "licence": c.licence, "summary": c.summary, "access": c.access, "auth": c.auth, "key_help": c.key_help,
        "requests_per_minute": c.per_minute, "options": c.options, "testable": c.test is not None,
        "feeds": [{"key": f.key, "title": f.title, "updates": f.updates, "schema": f.parameters.model_json_schema()} for f in c.feeds],
        "enabled": bool(row and row.enabled), "has_key": bool(row and row.credential), "values": dict(row.options) if row else {},
        "state": "files" if c.access == "files" else "not_configured" if (c.auth == "key" and not (row and row.credential)) or (c.options and not configured) else row.state if row else "untested",
        "message": row.message if row else "", "tested_at": row.tested_at if row else None,
    }  # fmt: skip


def one(repo: Repository, key: str) -> t.ConnectorConfig | None:
    if key not in CONNECTORS:
        raise refuse(404, "connector", "There is no such connector")
    return repo.s.scalar(repo.query(t.ConnectorConfig).where(t.ConnectorConfig.key == key))


@router.get("/connectors")
def connectors(repo: Reader, config: Config) -> list[dict[str, Any]]:
    """Data sources, their state and when they were last tested."""
    rows = {r.key: r for r in repo.find(t.ConnectorConfig)}
    return [show(k, rows.get(k), bool(connector_secrets(repo, k, config)[1].get("base")) if c.options else True) for k, c in CONNECTORS.items()]


@router.patch("/connectors/{key}")
def configure(key: str, given: ConnectorChange, repo: Manager, config: Config) -> dict[str, Any]:
    """Switch a source on or off and store its options and key. The key is encrypted and never returned."""
    row = one(repo, key)
    c = CONNECTORS[key]
    if c.access == "files":
        raise refuse(409, "files", f"{c.title} publishes files. Import them instead")
    if row is None:
        row = repo.add(t.ConnectorConfig(key=key))
    if given.enabled is not None:
        row.enabled = given.enabled
    if given.options is not None:
        if unknown := given.options.keys() - c.options.keys():
            raise refuse(422, "options", f"Unknown setting: {', '.join(unknown)}")
        if (base := given.options.get("base")) and not base.startswith("https://"):
            raise refuse(422, "options", "The address must start with https://")
        row.options = given.options
    if given.credential is not None:
        row.credential = Vault(config.key()).seal(given.credential.strip()) if given.credential.strip() else None
    if given.options is not None or given.credential is not None:
        row.state, row.message = "untested", ""
    repo.audit("connector.configure", "connector", key, enabled=given.enabled, options=given.options, credential="changed" if given.credential is not None else "unchanged")
    return show(key, row, bool(connector_secrets(repo, key, config)[1].get("base")) if c.options else True)


@router.post("/connectors/{key}/test")
def test(key: str, repo: Manager, config: Config) -> dict[str, Any]:
    """Ask the source for a little data now. Only this, or an import that worked, makes a connector `connected`."""
    one(repo, key)
    c = CONNECTORS[key]
    if c.test is None:
        raise refuse(409, "test", "This connector has no fixed address to test. Import something with it instead")
    credential, options = connector_secrets(repo, key, config)
    own = bool(c.options) and options.get("base") in (config.genii_finance_url, config.genii_enterprise_url)
    try:
        with Client(c, credential, options, config.connector_timeout, private=own) as client:
            state, message = "connected", c.test(client)
    except ConnectorError as e:
        state, message = "failed", str(e)
    row = set_connection(repo, key, state, message)
    repo.audit("connector.test", "connector", key, state=state, message=message[:200])
    return show(key, row, bool(options.get("base")) if c.options else True)


@router.post("/connectors/{key}/ingest", status_code=202)
def ingest(key: str, given: Ingest, repo: Importer, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Import a feed of a source."""
    row = one(repo, key)
    if row is None or not row.enabled:
        raise refuse(409, "disabled", "An administrator has to switch this connector on first")
    try:
        feed = CONNECTORS[key].feed(given.feed)
        feed.parameters.model_validate(given.parameters)
    except ConnectorError as e:
        raise refuse(404, "feed", str(e)) from None
    except ValidationError as e:
        raise refuse(422, "parameters", "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors())) from None
    job = repo.add(t.Ingestion(connector=key, feed=given.feed, parameters=given.parameters))
    work.submit(repo, "ingest", job.id)
    repo.audit("connector.ingest", "connector", key, feed=given.feed)
    later.add_task(work.go)
    return shapes.row(job)


@router.get("/ingestions")
def ingestions(repo: Reader, connector: str | None = None) -> list[dict[str, Any]]:
    """Imports with rows, quality and address of origin."""
    return [shapes.row(x) for x in repo.find(t.Ingestion, *([t.Ingestion.connector == connector] if connector else []), limit=100)]


@router.post("/connectors/{key}/send")
def send(key: Literal["genii_finance", "genii_enterprise"], given: Send, repo: Records, config: Config) -> dict[str, Any]:
    """Hand the figures of a result to GENII FINANCE or GENII ENTERPRISE. Nothing is ever traded or ordered."""
    result = repo.result(given.run_id)
    credential, options = connector_secrets(repo, key, config)
    c = CONNECTORS[key]
    if not options.get("base"):
        raise refuse(409, "not_configured", f"{c.title} is not configured")
    body = {"source": "genii-energy", "record": given.run_id, "study": result.study, "title": result.title, "summary": result.summary, "verdict": result.verdict, "synthetic": result.synthetic, "figures": [k.model_dump() for k in result.kpis]}
    with Client(c, credential, options, config.connector_timeout, private=options["base"] in (config.genii_finance_url, config.genii_enterprise_url)) as client:
        client.request("POST", "energy-results", json=body)
    repo.audit("result.send", "run", given.run_id, to=key)
    return {"ok": True}


# --- Emission factors ---


@router.get("/emission-factors")
def factors(repo: Reader) -> list[dict[str, Any]]:
    """The factors of the installation, then those the organisation added."""
    built = [{"key": f.key, "name": f.label, "value": f.value, "unit": f.unit, "scope": f.boundary, "source": f.source, "own": False} for f in cat.EMISSION_FACTORS.values()]
    return built + [{**shapes.row(x), "own": True} for x in repo.find(t.EmissionFactor)]


@router.post("/emission-factors", status_code=201)
def add_factor(given: Factor, repo: Records) -> dict[str, Any]:
    """Add an emission factor with its unit and source."""
    row = repo.add(t.EmissionFactor(**given.model_dump()))
    repo.audit("factor.create", "emission_factor", row.id, key=given.key, value=given.value, unit=given.unit, source=given.source)
    return {**shapes.row(row), "own": True}


# --- Documents ---


@router.get("/documents")
def documents(repo: Reader, model_id: str | None = None) -> list[dict[str, Any]]:
    """Files kept with models, reports and imports."""
    return [shapes.document(x) for x in repo.find(t.Document, *([t.Document.model_id == model_id] if model_id else []))]


@router.post("/documents", status_code=201)
def upload(repo: Records, file: Annotated[UploadFile, File()], model_id: Annotated[str | None, Form()] = None, component_id: Annotated[str | None, Form()] = None) -> dict[str, Any]:
    """Store a file."""
    if model_id:
        repo.get(t.EnergyModel, model_id)
    row = store_document(repo, file.filename or "document", (file.content_type or "application/octet-stream")[:100], file.file.read(), repo.actor, model_id, component_id)
    repo.audit("document.upload", "document", row.id, name=row.name, sha256=row.sha256)
    return shapes.document(row)


@router.get("/documents/{document_id}/content")
def content(document_id: str, repo: Reader) -> Response:
    """The file itself."""
    x = repo.get(t.Document, document_id)
    name = "".join(c if c.isascii() and (c.isalnum() or c in "-_. ") else "-" for c in x.name)
    # Uploaded files are only ever downloaded: shown in place, one could run scripts with the reader's session.
    return Response(x.content, media_type=x.media_type if x.media_type == "application/geo+json" else "application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{name}"'})


