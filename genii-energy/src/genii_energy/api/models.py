"""Energy-system models: versions, changes, exchange formats, reviews and records of their assets."""

from __future__ import annotations

import itertools
import re
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field, ValidationError

from genii_energy.agents.core import review
from genii_energy.api import shapes
from genii_energy.api.deps import Db, Editor, Reader, Records, Reviewer, Who, refuse
from genii_energy.db import tables as t
from genii_energy.model import interchange
from genii_energy.model.components import KINDS
from genii_energy.model.drafts import draft
from genii_energy.model.system import EnergySystem, ModelOperation
from genii_energy.model.validation import validate
from genii_energy.nlp.answers import capacities
from genii_energy.templates import TEMPLATES, template

router = APIRouter(prefix="/models", tags=["Models"])


class NewModel(BaseModel):
    name: str = Field("", max_length=160)
    template: str | None = None
    system: EnergySystem | None = None


class Rename(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=160)
    archived: bool | None = None


class Operations(BaseModel):
    base_version: int
    operations: list[ModelOperation] = Field(min_length=1, max_length=5000)
    summary: str = Field("", max_length=2000)


class Draft(BaseModel):
    kind: str
    values: dict[str, Any] = Field(default_factory=dict)


class Version(BaseModel):
    version: int


class Review(BaseModel):
    version: int
    level: Literal["validated", "independently_reviewed", "operationally_approved", "certified"]
    decision: Literal["approved", "rejected"]
    comment: str = Field(min_length=1, max_length=5000)
    certificate: str = Field("", max_length=200)


class Maintenance(BaseModel):
    component_id: str
    kind: Literal["inspection", "service", "repair", "replacement", "outage"]
    description: str = Field(min_length=1, max_length=5000)
    planned_start: datetime | None = None
    planned_end: datetime | None = None
    cost_gbp: float | None = Field(None, ge=0)


class MaintenanceState(BaseModel):
    state: Literal["planned", "in_progress", "done", "cancelled"]


def found(system: EnergySystem) -> list[dict[str, Any]]:
    return [{"level": f.level, "message": f.message, "component": f.component} for f in validate(system)]


def opened(repo: Any, model: t.EnergyModel, number: int | None = None) -> dict[str, Any]:
    v = repo.version(model.id, number)
    system = EnergySystem.model_validate(v.document)
    return {
        "model": shapes.model(model), "version": shapes.version(v, document=True), "validation": found(system),
        "review": [f.model_dump() for f in review(system)] if system.components else [], "capacities": capacities(system),
    }  # fmt: skip


def named(system: EnergySystem, operations: list[ModelOperation]) -> list[ModelOperation]:
    """New components without an identifier get one from their name."""
    taken = set(system.components) | {o.id for o in operations if o.id}
    out = []
    for o in operations:
        if o.op == "add" and not (o.id or o.values.get("id")):
            base = re.sub(r"[^a-z0-9]+", "-", str(o.values.get("name") or o.kind or "part").lower()).strip("-")[:40] or "part"
            new = next(x for n in itertools.count(1) if (x := base if n == 1 else f"{base}-{n}") not in taken)
            taken.add(new)
            o = o.model_copy(update={"id": new})
        out.append(o)
    return out


@router.get("")
def models(repo: Reader, archived: bool = False) -> list[dict[str, Any]]:
    """Models of the organisation with their newest version."""
    out = []
    for m in repo.find(t.EnergyModel, t.EnergyModel.archived == archived, order=t.EnergyModel.updated_at.desc()):
        v = repo.version(m.id)
        out.append({**shapes.model(m), "maturity": v.maturity, "components": len(v.document["components"])})
    return out


@router.post("", status_code=201)
def create(given: NewModel, repo: Editor) -> dict[str, Any]:
    """Create a model: empty, from a reference system or from components."""
    if given.template and given.template not in TEMPLATES:
        raise refuse(404, "template", "There is no such reference system")
    system = given.system or (template(given.template) if given.template else EnergySystem(name=given.name or "New model"))
    if given.name:
        system = system.model_copy(update={"name": given.name})
    model = repo.create_model(system, given.name, given.template)
    return opened(repo, model)


@router.post("/import", status_code=201)
def import_model(repo: Editor, file: Annotated[UploadFile, File()], name: Annotated[str, Form()] = "") -> dict[str, Any]:
    """A network from another tool: GENII JSON or a MATPOWER case."""
    raw = file.file.read()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise refuse(422, "file", "The file is not text in UTF-8") from None
    title = name or (file.filename or "Imported network").rsplit(".", 1)[0]
    try:
        if "mpc." in text:
            system = interchange.from_matpower(text, title)
        elif text.lstrip().startswith("{"):
            system = interchange.from_json(text)
            system = system.model_copy(update={"name": name or system.name})
        else:
            raise refuse(422, "file", "Known formats are GENII JSON and MATPOWER cases (.m)")
    except ValidationError as e:
        first = e.errors()[0]
        raise refuse(422, "file", f"The file describes something this model cannot hold: {'.'.join(map(str, first['loc'])) or 'network'}: {first['msg']}") from None
    model = repo.create_model(system, title if name else "", None, f"Imported from {file.filename}")
    return opened(repo, model)


@router.get("/{model_id}")
def get_model(model_id: str, repo: Reader, version: int | None = None) -> dict[str, Any]:
    """A model with one version of its network and what the validation says about it."""
    return opened(repo, repo.get(t.EnergyModel, model_id), version)


@router.patch("/{model_id}")
def rename(model_id: str, given: Rename, repo: Editor) -> dict[str, Any]:
    """Rename or archive a model."""
    m = repo.get(t.EnergyModel, model_id)
    if given.name is not None:
        m.name = given.name
    if given.archived is not None:
        m.archived = given.archived
    repo.audit("model.update", "model", m.id, **given.model_dump(exclude_none=True))
    repo.changed("model", m.id)
    return shapes.model(m)


@router.get("/{model_id}/versions")
def versions(model_id: str, repo: Reader) -> list[dict[str, Any]]:
    """Versions with author, summary, digest and maturity."""
    repo.get(t.EnergyModel, model_id)
    return [shapes.version(v) for v in repo.find(t.ModelVersion, t.ModelVersion.model_id == model_id, order=t.ModelVersion.number.desc())]


@router.post("/{model_id}/operations")
def change(model_id: str, given: Operations, repo: Editor) -> dict[str, Any]:
    """Apply changes to a version. All or none are made, and somebody else's newer version is never overwritten."""
    before = repo.system(model_id, given.base_version)
    operations = named(before, given.operations)
    words = given.summary or ", ".join(f"{o.op} {(o.values or {}).get('name') or o.id or ''}".strip() for o in operations[:5])
    repo.commit(model_id, given.base_version, before.apply(operations), operations, words)
    return opened(repo, repo.get(t.EnergyModel, model_id))


@router.post("/{model_id}/draft")
def propose(model_id: str, given: Draft, repo: Reader) -> dict[str, Any]:
    """A complete component from the values given so far, with the reason for every other value. Nothing is stored."""
    try:
        op = draft(repo.system(model_id), given.kind, given.values)
        component = KINDS[given.kind].model_validate({**op.values, "kind": given.kind})
    except ValidationError as e:
        p = e.errors()[0]
        raise refuse(422, "values", f"{'.'.join(str(x) for x in p['loc'])}: {p['msg']}") from None
    except (ValueError, KeyError, TypeError) as e:
        raise refuse(422, "values", str(e).strip("'\"")) from None
    return component.model_dump(mode="json")


@router.post("/{model_id}/restore")
def restore(model_id: str, given: Version, repo: Editor) -> dict[str, Any]:
    """Make an old version the newest one. Nothing is lost: it becomes a new version."""
    repo.restore(model_id, given.version)
    return opened(repo, repo.get(t.EnergyModel, model_id))


@router.post("/{model_id}/undo")
def undo(model_id: str, repo: Editor) -> dict[str, Any]:
    """Go back to the version before the last change, as a new version."""
    if repo.undo(model_id) is None:
        raise refuse(409, "first_version", "This is the first version, so there is nothing to undo")
    return opened(repo, repo.get(t.EnergyModel, model_id))


@router.get("/{model_id}/compare")
def compare(model_id: str, old: int, new: int, repo: Reader) -> list[dict[str, Any]]:
    """Components added, removed and changed between two versions."""
    return repo.compare(model_id, old, new)


@router.get("/{model_id}/geojson")
def geojson(model_id: str, repo: Reader, version: int | None = None) -> dict[str, Any]:
    """Components with a position, for maps and geographic tools."""
    return interchange.to_geojson(repo.system(model_id, version))


@router.get("/{model_id}/export")
def export(model_id: str, repo: Reader, format: Literal["json", "matpower", "csv", "pandapower", "geojson"] = "json", version: int | None = None) -> Response:
    """The model as GENII JSON, MATPOWER case, pandapower network, CSV or GeoJSON."""
    import json

    system = repo.system(model_id, version)
    body, media, ending = {
        "json": lambda: (system.model_dump_json(indent=1), "application/json", "json"),
        "matpower": lambda: (interchange.to_matpower(system), "text/plain; charset=utf-8", "m"),
        "csv": lambda: (interchange.to_csv_zip(system), "application/zip", "zip"),
        "pandapower": lambda: (interchange.to_pandapower(system), "application/json", "json"),
        "geojson": lambda: (json.dumps(interchange.to_geojson(system)), "application/geo+json", "geojson"),
    }[format]()
    safe = "".join(c if c.isascii() and (c.isalnum() or c in "-_") else "-" for c in system.name.lower()).strip("-") or "model"
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{safe}.{ending}"'})


@router.get("/{model_id}/assets")
def assets(model_id: str, repo: Reader, kind: str | None = None, search: str = Query("", max_length=100)) -> list[dict[str, Any]]:
    """The asset register of the current version, from the relational tables."""
    from sqlalchemy import select

    repo.get(t.EnergyModel, model_id)
    where = [t.Asset.model_id == model_id]
    if kind:
        where.append(t.Asset.kind == kind)
    if search:
        where.append(t.Asset.name.ilike(f"%{search}%"))
    rows = [shapes.row(a) for a in repo.find(t.Asset, *where, order=t.Asset.name, limit=5000)]
    for k in {r["kind"] for r in rows}:
        table = t.TYPED[k]
        typed = {x["asset_id"]: dict(x) for x in repo.s.execute(select(table).where(table.c.asset_id.in_([r["id"] for r in rows if r["kind"] == k]))).mappings()}
        for r in rows:
            if r["kind"] == k:
                r["values"] = {a: b for a, b in typed.get(r["id"], {}).items() if a != "asset_id"}
    return rows


# --- Reviews ---


@router.get("/{model_id}/reviews")
def reviews(model_id: str, repo: Reader) -> list[dict[str, Any]]:
    """Decisions of named people about versions of the model."""
    repo.get(t.EnergyModel, model_id)
    numbers = {v.id: v.number for v in repo.find(t.ModelVersion, t.ModelVersion.model_id == model_id, limit=5000)}
    return [{**shapes.row(a), "version": numbers[a.version_id]} for a in repo.find(t.Approval, t.Approval.version_id.in_(list(numbers)))] if numbers else []


@router.post("/{model_id}/reviews", status_code=201)
def add_review(model_id: str, given: Review, repo: Reviewer, p: Who) -> dict[str, Any]:
    """A named person takes responsibility for the next step of maturity of one version."""
    v = repo.version(model_id, given.version)
    repo.approve(v, given.level, given.decision, given.comment, given.certificate, p.organisation.require_second_person)
    return shapes.version(v)


# --- Maintenance and events ---


@router.get("/{model_id}/maintenance")
def maintenance(model_id: str, repo: Reader, component_id: str | None = None) -> list[dict[str, Any]]:
    """Planned and finished maintenance of the assets."""
    repo.get(t.EnergyModel, model_id)
    where = [t.MaintenanceRecord.model_id == model_id] + ([t.MaintenanceRecord.component_id == component_id] if component_id else [])
    return [shapes.row(x) for x in repo.find(t.MaintenanceRecord, *where)]


@router.post("/{model_id}/maintenance", status_code=201)
def add_maintenance(model_id: str, given: Maintenance, repo: Records) -> dict[str, Any]:
    """Plan maintenance of an asset."""
    if given.component_id not in repo.version(model_id).document["components"]:
        raise refuse(404, "component", "There is no such component in the model")
    if given.planned_start and given.planned_end and given.planned_end < given.planned_start:
        raise refuse(422, "period", "The work ends before it starts")
    row = repo.add(t.MaintenanceRecord(model_id=model_id, author=repo.actor, **given.model_dump()))
    repo.audit("maintenance.create", "component", given.component_id, model=model_id, kind=given.kind)
    return shapes.row(row)


@router.patch("/{model_id}/maintenance/{record_id}")
def set_maintenance(model_id: str, record_id: str, given: MaintenanceState, repo: Records) -> dict[str, Any]:
    """Move a maintenance record on: planned, in progress, done or cancelled."""
    row = repo.get(t.MaintenanceRecord, record_id)
    if row.model_id != model_id:
        raise refuse(404, "record", "There is no such record")
    row.state = given.state
    repo.audit("maintenance.update", "component", row.component_id, model=model_id, state=given.state)
    return shapes.row(row)


@router.get("/{model_id}/events")
def events(model_id: str, repo: Reader, s: Db, limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
    """Events of a model, newest first. Each states its mode, such as simulation."""
    repo.get(t.EnergyModel, model_id)
    return [shapes.row(x) for x in repo.find(t.OperationalEvent, t.OperationalEvent.model_id == model_id, order=t.OperationalEvent.at.desc(), limit=limit)]
