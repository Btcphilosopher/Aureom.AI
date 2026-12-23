import csv
import io
from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel

from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from . import service

router = APIRouter(prefix="/reporting", tags=["Reporting"])


class Period(BaseModel):
    period_from: date
    period_to: date


@router.get("/executive")
def executive(ctx: Ctx = Depends(permit("reporting.executive"))):
    with ctx.tx(readonly=True) as db:
        return service.executive(db)


@router.get("/views")
def views(ctx: Ctx = Depends(permit("reporting.executive"))):
    """The caller's own view comes first; management may open the others."""
    own = [service.ROLE_VIEWS[r] for r in ctx.user.roles if r in service.ROLE_VIEWS]
    return {"own": own[0] if own else None, "views": allowed(ctx)}


def allowed(ctx: Ctx) -> list[str]:
    own = [service.ROLE_VIEWS[r] for r in ctx.user.roles if r in service.ROLE_VIEWS]
    return service.VIEWS if set(ctx.user.roles) & {"CEO", "CFO", "CRO", "AUDITOR"} else own or ["CEO"]


@router.get("/views/{name}")
def view(name: str, ctx: Ctx = Depends(permit("reporting.executive"))):
    if name not in allowed(ctx):
        raise DomainError("FORBIDDEN")
    with ctx.tx(readonly=True) as db:
        return service.view(db, name)


@router.get("/reports")
def reports(frequency: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("accounting.view", "reporting.executive"))):
    with ctx.tx() as db:
        return page(db, "id, code, frequency, period_from, period_to, created_at", "reporting.reports", Where().add("frequency=%s", frequency), "period_to DESC, id DESC", limit, offset)


@router.post("/reports", status_code=201)
def generate(body: Period, ctx: Ctx = Depends(permit("reporting.executive"))):
    if body.period_from > body.period_to:
        raise DomainError("VALIDATION", field="period_from")
    with ctx.tx() as db:
        if body.period_to > db.today:
            raise DomainError("VALIDATION", field="period_to")
        r = db.insert("reporting.reports", code=f"ADHOC_{ctx.user.user_id}_{body.period_from:%y%m%d}_{db.val('SELECT count(*) FROM reporting.reports')}", frequency="AD_HOC", period_from=body.period_from, period_to=body.period_to, content=service.build(db, body.period_from, body.period_to))
        db.audit("report.generated", "report", r["id"], code=r["code"])
        return r


@router.get("/reports/{report_id}")
def report(report_id: int, format: str = "json", ctx: Ctx = Depends(permit("accounting.view", "reporting.executive"))):
    with ctx.tx() as db:
        r = db.need("SELECT * FROM reporting.reports WHERE id=%s", (report_id,))
        if format != "csv":
            return r
        db.audit("report.exported", "report", report_id)
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["section", "line", "amount"])
    b = r["content"]["balance_sheet"]
    for block in ("assets", "liabilities", "equity"):
        w.writerows([block, x["line"], x["amount"]] for x in b[block])
    w.writerows(["income_statement", k, v] for k, v in r["content"]["income_statement"].items() if k not in ("from", "to"))
    w.writerows(["risk", k, v] for k, v in r["content"].get("risk", {}).items())
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{r["code"]}_{r["period_to"]}.csv"'})
