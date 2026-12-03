"""Health probes, system information, navigation, reference data and global search."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

from nexus.core import clock
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.db import get_db, session_factory
from nexus.platform import navigation
from nexus.platform.iam.deps import current_actor
from nexus.platform.refdata import service as refdata
from nexus.platform.search import service as search

router = APIRouter(tags=["System"])


@router.get("/health/live", summary="Liveness probe")
def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", summary="Readiness probe (database reachable and migrated)")
def ready() -> JSONResponse:
    try:
        with session_factory()() as db:
            head = db.execute(text("SELECT version_num FROM alembic_version")).scalar()
        return JSONResponse({"status": "ready", "migration": head})
    except Exception as exc:  # noqa: BLE001 - report not-ready rather than crash the probe
        return JSONResponse({"status": "not_ready", "error": type(exc).__name__}, status_code=503)


@router.get("/api/v1/system/info", summary="Environment, version and data mode (public)")
def info() -> dict[str, object]:
    s = get_settings()
    return {
        "app_name": s.app_name, "version": s.version, "environment": s.environment, "data_mode": s.data_mode,
        "server_time": clock.now().isoformat(), "mfa_enforced": s.mfa_enforced,
        "notice": "Development build. All clients, users, transactions and FX reference rates are synthetic. "
                  "No connection to real market data, payment systems, venues or counterparties.",
    }


@router.get("/api/v1/navigation", summary="Workspaces available to the caller")
def nav(actor: Actor = Depends(current_actor)) -> dict[str, list[dict]]:
    return navigation.for_actor(actor)


class DeskOut(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    asset_class: str
    region: str


class CurrencyOut(BaseModel):
    code: str
    name: str
    minor_units: int


@router.get("/api/v1/refdata/desks", response_model=list[DeskOut], tags=["Reference data"])
def desks(db: Session = Depends(get_db), _: Actor = Depends(current_actor)) -> list[DeskOut]:
    return [DeskOut.model_validate(d, from_attributes=True) for d in refdata.list_desks(db)]


@router.get("/api/v1/refdata/currencies", response_model=list[CurrencyOut], tags=["Reference data"])
def currencies(db: Session = Depends(get_db), _: Actor = Depends(current_actor)) -> list[CurrencyOut]:
    return [CurrencyOut.model_validate(c, from_attributes=True) for c in refdata.list_currencies(db)]


@router.get("/api/v1/search", tags=["Search"], summary="Search clients, transactions, approvals and users")
def global_search(q: str = Query(min_length=1, max_length=100), db: Session = Depends(get_db),
                  actor: Actor = Depends(current_actor)) -> dict[str, list[dict[str, str]]]:
    return {kind: [h.as_dict() for h in hits] for kind, hits in search.search(db, actor, q).items()}
