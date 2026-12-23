from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared import approvals
from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from . import engine

router = APIRouter(prefix="/risk", tags=["Risk Management"])


class Shocks(BaseModel):
    rate_bp: float = Field(default=0, ge=-500, le=1000)
    fx_pct: float = Field(default=0, ge=-60, le=100)
    pd_multiplier: float = Field(default=1, ge=0.1, le=20)
    property_pct: float = Field(default=0, ge=-80, le=50)
    deposit_runoff_pct: float = Field(default=0, ge=0, le=80)
    equity_pct: float = Field(default=0, ge=-100, le=100)


class Limit(BaseModel):
    warning: Decimal = Field(ge=0)
    hard_limit: Decimal = Field(ge=0)
    reason: str = Field(min_length=10, max_length=500)


class Event(BaseModel):
    category: str = Field(pattern="^(INTERNAL_FRAUD|EXTERNAL_FRAUD|EMPLOYMENT|CLIENTS_PRODUCTS|PHYSICAL_ASSETS|SYSTEM_FAILURE|PROCESS)$")
    title: str = Field(min_length=5, max_length=200)
    detail: str | None = None
    occurred_on: date
    gross_loss: Decimal = Field(default=Decimal(0), ge=0)
    recovered: Decimal = Field(default=Decimal(0), ge=0)


def read(fn):
    def endpoint(ctx: Ctx = Depends(permit("risk.view"))):
        with ctx.tx(readonly=True) as db:
            return fn(db)
    return endpoint


for path, fn in (("limits", engine.limits), ("capital", engine.capital), ("liquidity", engine.liquidity), ("concentration", engine.concentration),
                 ("ecl", engine.expected_credit_loss), ("interest-rate", engine.interest_rate_risk)):
    router.get(f"/{path}", name=path)(read(fn))


@router.get("/var")
def var(confidence: float = 0.99, horizon: int = 10, ctx: Ctx = Depends(permit("risk.view"))):
    if confidence not in (0.95, 0.975, 0.99) or not 1 <= horizon <= 30:
        raise DomainError("VALIDATION", field="confidence")
    with ctx.tx(readonly=True) as db:
        return engine.value_at_risk(db, confidence, horizon)


@router.get("/scenarios")
def scenarios(ctx: Ctx = Depends(permit("risk.view"))):
    with ctx.tx(readonly=True) as db:
        base = engine.stress_base(db)
        return [{**s, "result": engine.stress(db, s["shocks"], base)} for s in db.all("SELECT * FROM risk.scenarios ORDER BY code<>'BASE', code")]


@router.post("/stress", status_code=201)
def stress(body: Shocks, ctx: Ctx = Depends(permit("risk.run"))):
    with ctx.tx() as db:
        r = engine.stress(db, body.model_dump())
        run = db.insert("risk.runs", kind="STRESS", run_date=db.today, params=body.model_dump(), results=r, created_by=ctx.user.user_id)
        db.audit("risk.stress_run", "risk_run", run["id"], **body.model_dump())
        return {"id": run["id"], **r}


@router.post("/runs/{kind}", status_code=201)
def run(kind: str, ctx: Ctx = Depends(permit("risk.run"))):
    models = {"ECL": engine.expected_credit_loss, "VAR": engine.value_at_risk, "CAPITAL": engine.capital, "LIQUIDITY": engine.liquidity}
    if kind not in models:
        raise DomainError("VALIDATION", field="kind")
    with ctx.tx() as db:
        r = db.insert("risk.runs", kind=kind, run_date=db.today, results=models[kind](db), created_by=ctx.user.user_id)
        db.audit("risk.model_run", "risk_run", r["id"], kind=kind)
        return r


@router.get("/runs")
def runs(ctx: Ctx = Depends(permit("risk.view"))):
    with ctx.tx() as db:
        return db.all("SELECT r.id, r.kind, r.run_date, r.params, r.created_at, u.display_name AS author FROM risk.runs r LEFT JOIN iam.users u ON u.id=r.created_by ORDER BY r.id DESC LIMIT 100")


@router.put("/limits/{code}", status_code=202)
def change_limit(code: str, body: Limit, ctx: Ctx = Depends(permit("risk.run"))):
    with ctx.tx() as db:
        limit = db.need("SELECT * FROM risk.limits WHERE code=%s", (code,))
        if (limit["direction"] == "MAX") != (body.warning <= body.hard_limit) and body.warning != body.hard_limit:
            raise DomainError("VALIDATION", field="warning")
        return approvals.request(db, "risk.limit", "risk_limit", code, f"{limit['name_pl']}: {limit['hard_limit']} → {body.hard_limit}", "risk.approve",
                                 payload={"warning": str(body.warning), "hard_limit": str(body.hard_limit), "reason": body.reason, "before": {"warning": str(limit["warning"]), "hard_limit": str(limit["hard_limit"])}})


@approvals.operation("risk.limit")
def _apply_limit(db, req):
    p = req["payload"]
    db.exec("UPDATE risk.limits SET warning=%s, hard_limit=%s, updated_at=now() WHERE code=%s", (Decimal(p["warning"]), Decimal(p["hard_limit"]), req["entity_id"]))
    db.audit("risk.limit_changed", "risk_limit", req["entity_id"], **p)


@router.get("/events")
def events(ctx: Ctx = Depends(permit("risk.view"))):
    with ctx.tx() as db:
        return db.all("SELECT e.*, u.display_name AS reporter FROM risk.operational_events e LEFT JOIN iam.users u ON u.id=e.reported_by ORDER BY occurred_on DESC, id DESC LIMIT 200")


@router.post("/events", status_code=201)
def report_event(body: Event, ctx: Ctx = Depends(permit("risk.run"))):
    with ctx.tx() as db:
        e = db.insert("risk.operational_events", **body.model_dump(), reported_by=ctx.user.user_id)
        db.audit("risk.event_reported", "operational_event", e["id"], category=body.category, loss=body.gross_loss)
        return e


@router.post("/events/{event_id}/{status}")
def move_event(event_id: int, status: str, ctx: Ctx = Depends(permit("risk.run"))):
    if status not in ("MITIGATED", "CLOSED"):
        raise DomainError("VALIDATION", field="status")
    with ctx.tx() as db:
        e = db.need("UPDATE risk.operational_events SET status=%s WHERE id=%s RETURNING *", (status, event_id))
        db.audit("risk.event_" + status.lower(), "operational_event", event_id)
        return e
