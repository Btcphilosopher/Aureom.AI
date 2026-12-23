import uuid
from datetime import date, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from ...shared import approvals
from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from . import regulatory, service

router = APIRouter(prefix="/compliance", tags=["Compliance"])


class Review(BaseModel):
    checklist: dict[str, bool]
    proposed_risk: str = Field(pattern="^(LOW|MEDIUM|HIGH|PROHIBITED)$")
    notes: str | None = Field(default=None, max_length=4000)


class Resolution(BaseModel):
    confirmed: bool
    resolution: str = Field(min_length=5, max_length=2000)


class AlertAction(BaseModel):
    status: str = Field(pattern="^(INVESTIGATING|DISMISSED|REPORTED)$")
    outcome: str = Field(min_length=5, max_length=4000)


class ReportRequest(BaseModel):
    code: str
    period_from: date
    period_to: date


class Gdpr(BaseModel):
    customer_id: int
    kind: str = Field(pattern="^(ACCESS|RECTIFICATION|ERASURE|PORTABILITY|OBJECTION)$")
    detail: str | None = None


class GdprOutcome(BaseModel):
    outcome: str = Field(min_length=5, max_length=2000)
    refuse: bool = False


class NameCheck(BaseModel):
    name: str = Field(min_length=3, max_length=200)


@router.get("/dashboard")
def dashboard(ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx(readonly=True) as db:
        return {"kyc": db.all("SELECT kyc_status, count(*) AS n FROM crm.customers GROUP BY 1 ORDER BY 1"),
                "risk": db.all("SELECT risk_class, count(*) AS n FROM crm.customers GROUP BY 1 ORDER BY 1"),
                "alerts": db.all("SELECT rule_code, severity, count(*) FILTER (WHERE status IN ('OPEN','INVESTIGATING')) AS open, count(*) AS total FROM compliance.alerts GROUP BY 1,2 ORDER BY 4 DESC"),
                "open_alerts": db.val("SELECT count(*) FROM compliance.alerts WHERE status IN ('OPEN','INVESTIGATING')"),
                "open_screenings": db.val("SELECT count(*) FROM compliance.screenings WHERE status='POTENTIAL_MATCH'"),
                "reviews_due": db.val("SELECT count(*) FROM crm.customers WHERE kyc_status='VERIFIED' AND kyc_next_review < core.business_date() + 60"),
                "reported": db.val("SELECT count(*) FROM compliance.alerts WHERE status='REPORTED'"),
                "gdpr_open": db.val("SELECT count(*) FROM compliance.gdpr_requests WHERE status='OPEN'"),
                "held_payments": db.val("SELECT count(*) FROM payments.payments WHERE status='HELD'")}


@router.get("/kyc/{customer_id}/requirements")
def requirements(customer_id: int, ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx() as db:
        c = db.need("SELECT kind, kyc_status FROM crm.customers WHERE id=%s", (customer_id,))
        level, reasons = service.minimum_risk(db, customer_id)
        return {"checklist": service.CHECKLIST[c["kind"]], "minimum_risk": level, "reasons": reasons, "kyc_status": c["kyc_status"],
                "screenings": db.all("""SELECT s.*, w.full_name AS listed_name, w.list_code FROM compliance.screenings s LEFT JOIN compliance.watchlist w ON w.id=s.watchlist_id
                    WHERE customer_id=%s ORDER BY s.id DESC""", (customer_id,))}


@router.post("/kyc/{customer_id}/reviews", status_code=201)
def submit_review(customer_id: int, body: Review, ctx: Ctx = Depends(permit("compliance.operate"))):
    with ctx.tx() as db:
        return service.submit_review(db, customer_id, body.checklist, body.proposed_risk, body.notes)


@router.get("/screenings")
def screenings(status: str = "POTENTIAL_MATCH", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("compliance.view"))):
    w = Where().add("s.status=%s", status)
    with ctx.tx() as db:
        return page(db, "s.*, w.full_name AS listed_name, w.list_code, w.country AS listed_country, c.display_name AS customer, p.reference AS payment_reference",
                    """compliance.screenings s LEFT JOIN compliance.watchlist w ON w.id=s.watchlist_id LEFT JOIN crm.customers c ON c.id=s.customer_id
                    LEFT JOIN payments.payments p ON p.id=s.payment_id""", w, "s.id DESC", limit, offset)


@router.post("/screenings/check")
def check_name(body: NameCheck, ctx: Ctx = Depends(permit("compliance.operate"))):
    with ctx.tx() as db:
        r = service.screen(db, body.name)
        db.audit("screening.manual", "screening", r["id"], name=body.name)
        return r


@router.post("/screenings/{screening_id}/resolve")
def resolve_screening(screening_id: int, body: Resolution, ctx: Ctx = Depends(permit("compliance.approve", step_up=True))):
    with ctx.tx() as db:
        return service.resolve_screening(db, screening_id, body.confirmed, body.resolution)


@router.get("/alerts")
def alerts(status: str = "", severity: str = "", rule: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("compliance.view"))):
    w = Where().add("a.status=%s", status).add("a.severity=%s", severity).add("a.rule_code=%s", rule)
    with ctx.tx() as db:
        return page(db, "a.*, c.display_name AS customer, c.number AS customer_number, p.reference AS payment_reference, u.display_name AS assignee",
                    "compliance.alerts a LEFT JOIN crm.customers c ON c.id=a.customer_id LEFT JOIN payments.payments p ON p.id=a.payment_id LEFT JOIN iam.users u ON u.id=a.assigned_to",
                    w, "a.status IN ('DISMISSED','REPORTED'), array_position(ARRAY['CRITICAL','HIGH','MEDIUM','LOW'], a.severity), a.id DESC", limit, offset)


@router.post("/alerts/{alert_id}/action")
def alert_action(alert_id: int, body: AlertAction, ctx: Ctx = Depends(permit("compliance.operate"))):
    if body.status == "REPORTED" and not ctx.user.can("compliance.approve"):  # only the MLRO files with GIIF
        raise DomainError("FORBIDDEN", required=["compliance.approve"])
    with ctx.tx() as db:
        return service.close_alert(db, alert_id, body.status, body.outcome)


# ── regulatory reporting ──
@router.get("/reports/catalogue")
def catalogue(ctx: Ctx = Depends(permit("compliance.view"))):
    return [{"code": k, "authority": a, "name_en": en, "name_pl": pl, "frequency": f} for k, (a, en, pl, f) in regulatory.REPORTS.items()]


@router.get("/reports")
def reports(limit: int = 100, ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx() as db:
        return db.all("""SELECT r.id, r.code, r.authority, r.period_end, r.version, r.status, r.validation, r.created_at, u.display_name AS author
            FROM compliance.regulatory_reports r LEFT JOIN iam.users u ON u.id=r.created_by ORDER BY r.id DESC LIMIT %s""", (min(limit, 500),))


@router.get("/reports/{report_id}")
def report(report_id: int, ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx() as db:
        return db.need("SELECT * FROM compliance.regulatory_reports WHERE id=%s", (report_id,))


@router.post("/reports", status_code=201)
def create_report(body: ReportRequest, ctx: Ctx = Depends(permit("compliance.operate"))):
    if body.code not in regulatory.REPORTS or body.period_from > body.period_to:
        raise DomainError("VALIDATION", field="code")
    with ctx.tx() as db:
        content, checks = regulatory.build(db, body.code, body.period_from, body.period_to)
        version = db.val("SELECT COALESCE(max(version),0)+1 FROM compliance.regulatory_reports WHERE code=%s AND period_end=%s", (body.code, body.period_to))
        r = db.insert("compliance.regulatory_reports", code=body.code, authority=regulatory.REPORTS[body.code][0], period_end=body.period_to, version=version,
                      status="VALIDATED" if all(c["passed"] for c in checks) else "DRAFT", content=content, validation=checks, created_by=ctx.user.user_id)
        db.audit("report.created", "regulatory_report", r["id"], code=body.code, period_end=body.period_to)
        return r


@router.post("/reports/{report_id}/submit")
def submit_report(report_id: int, ctx: Ctx = Depends(permit("compliance.operate"))):
    with ctx.tx() as db:
        r = db.need("SELECT * FROM compliance.regulatory_reports WHERE id=%s FOR UPDATE", (report_id,))
        if r["status"] == "DRAFT":
            raise DomainError("REPORT_INVALID", validation=r["validation"])
        if r["status"] != "VALIDATED":
            raise DomainError("INVALID_STATE", status=r["status"])
        db.exec("UPDATE compliance.regulatory_reports SET status='IN_APPROVAL' WHERE id=%s", (report_id,))
        return approvals.request(db, "compliance.report", "regulatory_report", report_id, f"{r['authority']} · {r['code']} · {r['period_end']} v{r['version']}", "compliance.approve")


def _reject_report(db, req, comment):
    db.exec("UPDATE compliance.regulatory_reports SET status='VALIDATED' WHERE id=%s", (int(req["entity_id"]),))


@approvals.operation("compliance.report", on_reject=_reject_report)
def _approve_report(db, req):
    db.exec("UPDATE compliance.regulatory_reports SET status='APPROVED' WHERE id=%s", (int(req["entity_id"]),))


# ── GDPR and open banking ──
@router.get("/gdpr")
def gdpr(ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx() as db:
        return db.all("SELECT g.*, c.display_name AS customer FROM compliance.gdpr_requests g JOIN crm.customers c ON c.id=g.customer_id ORDER BY g.status<>'OPEN', g.due_on LIMIT 200")


@router.post("/gdpr", status_code=201)
def create_gdpr(body: Gdpr, ctx: Ctx = Depends(permit("compliance.operate"))):
    with ctx.tx() as db:
        r = db.insert("compliance.gdpr_requests", **body.model_dump(), due_on=db.today + timedelta(days=30))
        db.audit("gdpr.opened", "customer", body.customer_id, kind=body.kind)
        return r


@router.get("/gdpr/{request_id}/export")
def gdpr_export(request_id: int, ctx: Ctx = Depends(permit("compliance.approve", step_up=True))):
    with ctx.tx() as db:
        r = db.need("SELECT customer_id, kind FROM compliance.gdpr_requests WHERE id=%s", (request_id,))
        db.audit("gdpr.exported", "customer", r["customer_id"], request=request_id)
        return service.gdpr_export(db, r["customer_id"])


@router.post("/gdpr/{request_id}/complete")
def complete_gdpr(request_id: int, body: GdprOutcome, ctx: Ctx = Depends(permit("compliance.approve", step_up=True))):
    with ctx.tx() as db:
        return service.complete_gdpr(db, request_id, body.outcome, body.refuse)


@router.get("/consents")
def consents(ctx: Ctx = Depends(permit("compliance.view"))):
    with ctx.tx() as db:
        return db.all("""SELECT p.*, c.display_name AS customer, p.revoked_at IS NULL AND p.expires_at > now() AS active FROM compliance.psd2_consents p
            JOIN crm.customers c ON c.id=p.customer_id ORDER BY p.granted_at DESC LIMIT 200""")


@router.post("/consents/{consent_id}/revoke")
def revoke_consent(consent_id: uuid.UUID, ctx: Ctx = Depends(permit("compliance.operate"))):
    with ctx.tx() as db:
        r = db.need("UPDATE compliance.psd2_consents SET revoked_at=now() WHERE id=%s AND revoked_at IS NULL RETURNING id, customer_id", (consent_id,))
        db.audit("consent.revoked", "customer", r["customer_id"], consent=consent_id)
        return r
