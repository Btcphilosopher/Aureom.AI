from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field

from ...shared import crypto
from ...shared.auth import Ctx, permit
from ...shared.errors import DomainError
from ...shared.web import Where, page
from ..identity import service as identity
from . import service

router = APIRouter(prefix="/customers", tags=["Customers"])


class Contact(BaseModel):
    email: EmailStr | None = None
    phone: str | None = Field(default=None, pattern=r"^\+?\d{9,15}$")
    street: str | None = Field(default=None, max_length=200)
    city: str | None = Field(default=None, max_length=80)
    postcode: str | None = Field(default=None, max_length=12)


class Individual(Contact):
    first_name: str = Field(min_length=2, max_length=60)
    last_name: str = Field(min_length=2, max_length=60)
    birth_date: date
    pesel: str | None = None
    id_doc_type: str | None = Field(default=None, pattern="^(ID_CARD|PASSPORT|RESIDENCE_CARD)$")
    id_doc_number: str | None = Field(default=None, max_length=20)
    id_doc_expires: date | None = None
    nationality: str = Field(default="PL", pattern="^[A-Z]{2}$")
    country: str = Field(default="PL", pattern="^[A-Z]{2}$")
    occupation: str | None = None
    monthly_income: Decimal | None = Field(default=None, ge=0)
    monthly_obligations: Decimal | None = Field(default=None, ge=0)
    pep: bool = False
    branch_id: int


class Owner(BaseModel):
    full_name: str = Field(min_length=3, max_length=120)
    nationality: str = Field(default="PL", pattern="^[A-Z]{2}$")
    share_pct: Decimal = Field(gt=0, le=100)
    pep: bool = False


class Company(Contact):
    legal_name: str = Field(min_length=3, max_length=200)
    legal_form: str = Field(min_length=2, max_length=60)
    krs: str | None = Field(default=None, pattern=r"^\d{10}$")
    nip: str
    regon: str | None = None
    pkd: str | None = None
    industry: str | None = None
    incorporated_on: date | None = None
    employees: int | None = Field(default=None, ge=0)
    annual_revenue: Decimal | None = Field(default=None, ge=0)
    country: str = Field(default="PL", pattern="^[A-Z]{2}$")
    beneficial_owners: list[Owner] = []
    branch_id: int


class Financials(BaseModel):
    fiscal_year: int = Field(ge=1990, le=2100)
    revenue: Decimal = Field(ge=0)
    ebitda: Decimal
    net_profit: Decimal
    total_assets: Decimal = Field(ge=0)
    total_debt: Decimal = Field(ge=0)
    equity: Decimal
    debt_service: Decimal = Field(default=Decimal(0), ge=0)


class Message(BaseModel):
    subject: str = Field(min_length=2, max_length=150)
    body: str = Field(min_length=2, max_length=5000)


class Case(BaseModel):
    category: str = Field(pattern="^(COMPLAINT|ENQUIRY|CARD|PAYMENT|LOAN|TECHNICAL)$")
    subject: str = Field(min_length=3, max_length=200)
    detail: str | None = None


class PortalUser(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9._-]{3,40}$")
    display_name: str = Field(min_length=3, max_length=100)
    approver: bool = False


@router.get("")
def search(q: str = "", kind: str = "", kyc_status: str = "", risk_class: str = "", branch_id: int | None = None, limit: int = 50, offset: int = 0,
           ctx: Ctx = Depends(permit("customers.view"))):
    digits = q.replace(" ", "")
    w = (Where().add("c.kind=%s", kind).add("c.kyc_status=%s", kyc_status).add("c.risk_class=%s", risk_class).add("c.branch_id=%s", branch_id))
    if len(digits) == 11 and digits.isdigit():
        w.add("i.pesel_index=%s", crypto.blind_index(digits))
    elif q:
        w.parts.append("(c.display_name ILIKE %s OR c.number ILIKE %s OR co.nip = %s OR co.krs = %s)")
        w.params += [f"%{q}%", f"%{q}%", digits, digits]
    with ctx.tx() as db:
        return page(db, """c.id, c.number, c.kind, c.display_name, c.city, c.email, c.kyc_status, c.risk_class, c.pep, c.status, c.created_at, b.name AS branch, co.nip, co.krs, co.industry,
              (SELECT COALESCE(sum(ab.balance * fx.mid(a.currency, core.business_date())), 0) FROM core.accounts a JOIN core.account_balances ab ON ab.account_id=a.id
               WHERE a.customer_id=c.id AND a.kind='CUSTOMER') AS deposits,
              (SELECT COALESCE(sum(ab.balance * fx.mid(a.currency, core.business_date())), 0) FROM core.accounts a JOIN core.account_balances ab ON ab.account_id=a.id
               WHERE a.customer_id=c.id AND a.kind='LOAN') AS loans""",
                    """crm.customers c JOIN org.branches b ON b.id=c.branch_id LEFT JOIN crm.companies co ON co.customer_id=c.id
                    LEFT JOIN crm.individuals i ON i.customer_id=c.id""", w, "c.id DESC", limit, offset)


@router.post("/individuals", status_code=201)
def create_individual(body: Individual, ctx: Ctx = Depends(permit("customers.manage"))):
    with ctx.tx() as db:
        return service.create_individual(db, body.model_dump())


@router.post("/companies", status_code=201)
def create_company(body: Company, ctx: Ctx = Depends(permit("customers.manage"))):
    with ctx.tx() as db:
        return service.create_company(db, body.model_dump())


@router.get("/cases")
def cases(status: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("customers.service"))):
    w = Where().add("s.status=%s", status)
    with ctx.tx() as db:
        return page(db, "s.*, c.display_name AS customer, u.display_name AS assignee, s.status<>'RESOLVED' AND s.due_on < core.business_date() AS overdue",
                    "crm.service_cases s JOIN crm.customers c ON c.id=s.customer_id LEFT JOIN iam.users u ON u.id=s.assigned_to", w, "s.status='RESOLVED', s.due_on", limit, offset)


@router.post("/cases/{case_id}/resolve")
def resolve_case(case_id: int, body: Message, ctx: Ctx = Depends(permit("customers.service"))):
    with ctx.tx() as db:
        r = db.need("SELECT * FROM crm.service_cases WHERE id=%s FOR UPDATE", (case_id,))
        if r["status"] == "RESOLVED":
            raise DomainError("INVALID_STATE", status=r["status"])
        db.exec("UPDATE crm.service_cases SET status='RESOLVED', resolved_at=now(), resolution=%s, assigned_to=%s WHERE id=%s", (body.body, ctx.user.user_id, case_id))
        db.insert("crm.messages", customer_id=r["customer_id"], from_bank=True, author_id=ctx.user.user_id, subject=body.subject, body=body.body)
        db.audit("case.resolved", "service_case", case_id)
        return {"status": "RESOLVED"}


@router.get("/{customer_id}")
def profile(customer_id: int, reveal: bool = False, ctx: Ctx = Depends(permit("customers.view"))):
    if reveal and not ctx.user.can("customers.sensitive"):
        raise DomainError("FORBIDDEN")
    with ctx.tx() as db:
        c = service.full_profile(db, customer_id, reveal)
        c.update(service.holdings(db, customer_id))
        c["users"] = db.all("SELECT id, username, display_name, status, last_login_at FROM iam.users WHERE customer_id=%s", (customer_id,))
        c["cases"] = db.all("SELECT * FROM crm.service_cases WHERE customer_id=%s ORDER BY id DESC LIMIT 20", (customer_id,))
        c["reviews"] = db.all("""SELECT r.*, u.display_name AS analyst, d.display_name AS decided_by_name FROM compliance.kyc_reviews r JOIN iam.users u ON u.id=r.created_by
            LEFT JOIN iam.users d ON d.id=r.decided_by WHERE r.customer_id=%s ORDER BY r.id DESC""", (customer_id,))
        return c


@router.patch("/{customer_id}/contact")
def change_contact(customer_id: int, body: Contact, ctx: Ctx = Depends(permit("customers.manage"))):
    with ctx.tx() as db:
        before = db.need("SELECT email, phone, street, city, postcode FROM crm.customers WHERE id=%s FOR UPDATE", (customer_id,))
        after = {**before, **body.model_dump(exclude_unset=True)}
        db.exec("UPDATE crm.customers SET email=%s, phone=%s, street=%s, city=%s, postcode=%s WHERE id=%s", (*[after[k] for k in ("email", "phone", "street", "city", "postcode")], customer_id))
        db.audit("customer.contact_changed", "customer", customer_id, fields=[k for k in after if after[k] != before[k]])
        return after


@router.post("/{customer_id}/financials", status_code=201)
def add_financials(customer_id: int, body: Financials, ctx: Ctx = Depends(permit("customers.manage"))):
    with ctx.tx() as db:
        db.need("SELECT customer_id FROM crm.companies WHERE customer_id=%s", (customer_id,))
        r = db.insert("crm.financial_statements", customer_id=customer_id, **body.model_dump())
        db.audit("customer.financials_added", "customer", customer_id, year=body.fiscal_year)
        return r


@router.get("/{customer_id}/messages")
def messages(customer_id: int, ctx: Ctx = Depends(permit("customers.service"))):
    with ctx.tx() as db:
        return db.all("SELECT m.*, u.display_name AS author FROM crm.messages m LEFT JOIN iam.users u ON u.id=m.author_id WHERE m.customer_id=%s ORDER BY id DESC LIMIT 100", (customer_id,))


@router.post("/{customer_id}/messages", status_code=201)
def send_message(customer_id: int, body: Message, ctx: Ctx = Depends(permit("customers.service"))):
    with ctx.tx() as db:
        m = db.insert("crm.messages", customer_id=customer_id, from_bank=True, author_id=ctx.user.user_id, subject=body.subject, body=body.body)
        db.audit("message.sent", "customer", customer_id, message=m["id"])
        return m


@router.post("/{customer_id}/cases", status_code=201)
def open_case(customer_id: int, body: Case, ctx: Ctx = Depends(permit("customers.service"))):
    with ctx.tx() as db:
        c = db.need("SELECT branch_id FROM crm.customers WHERE id=%s", (customer_id,))
        r = db.insert("crm.service_cases", customer_id=customer_id, branch_id=c["branch_id"], due_on=db.today + timedelta(days=30), **body.model_dump())
        db.audit("case.opened", "service_case", r["id"], category=body.category)
        return r


@router.post("/{customer_id}/users", status_code=201)
def grant_portal(customer_id: int, body: PortalUser, ctx: Ctx = Depends(permit("customers.manage", step_up=True))):
    """Create electronic banking access. The initial password is shown once and an authenticator must be enrolled at first sign-in."""
    with ctx.tx() as db:
        c = db.need("SELECT kind, kyc_status FROM crm.customers WHERE id=%s", (customer_id,))
        if c["kyc_status"] != "VERIFIED":
            raise DomainError("KYC_REQUIRED")
        u = identity.create_user(db, body.username, body.display_name, "CUSTOMER", None, customer_id)
        identity.assign_roles(db, u["id"], ["CUSTOMER"] + (["CUSTOMER_APPROVER"] if body.approver and c["kind"] == "COMPANY" else []), ctx.user.user_id)
        return u
