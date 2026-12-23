"""Customer master data for individuals and companies."""
from ...shared import crypto
from ...shared.db import Db
from ...shared.errors import DomainError
from ...shared.validators import validate_nip, validate_pesel, validate_regon
from ..compliance import service as compliance


def _customer(db: Db, kind: str, name: str, data: dict) -> dict:
    n = db.val("SELECT nextval(pg_get_serial_sequence('crm.customers','id')) + 100000")
    return db.insert("crm.customers", number=f"K{n}", kind=kind, display_name=name, email=data.get("email"), phone=data.get("phone"), street=data.get("street"),
                     city=data.get("city"), postcode=data.get("postcode"), country=data.get("country", "PL"), branch_id=data["branch_id"],
                     manager_id=data.get("manager_id"), pep=data.get("pep", False), created_by=db.user_id)


def create_individual(db: Db, d: dict) -> dict:
    pesel = validate_pesel(d["pesel"], d["birth_date"]) if d.get("pesel") else None
    if d["birth_date"].replace(year=d["birth_date"].year + 18) > db.today:
        raise DomainError("VALIDATION", field="birth_date", reason="under_18")
    c = _customer(db, "INDIVIDUAL", f"{d['first_name']} {d['last_name']}", d)
    db.insert("crm.individuals", customer_id=c["id"], first_name=d["first_name"], last_name=d["last_name"], birth_date=d["birth_date"],
              pesel_enc=crypto.encrypt(pesel, "pesel"), pesel_index=crypto.blind_index(pesel) if pesel else None, id_doc_type=d.get("id_doc_type"),
              id_doc_enc=crypto.encrypt(d.get("id_doc_number"), "id_doc"), id_doc_expires=d.get("id_doc_expires"), nationality=d.get("nationality", "PL"),
              occupation=d.get("occupation"), monthly_income=d.get("monthly_income"), monthly_obligations=d.get("monthly_obligations") or 0)
    return _created(db, c)


def create_company(db: Db, d: dict) -> dict:
    nip, regon = validate_nip(d["nip"]), validate_regon(d["regon"]) if d.get("regon") else None
    owners = d.get("beneficial_owners", [])
    if sum(o["share_pct"] for o in owners) > 100:
        raise DomainError("VALIDATION", field="beneficial_owners")
    c = _customer(db, "COMPANY", d["legal_name"], d)
    db.insert("crm.companies", customer_id=c["id"], legal_name=d["legal_name"], legal_form=d["legal_form"], krs=d.get("krs"), nip=nip, regon=regon, pkd=d.get("pkd"),
              industry=d.get("industry"), incorporated_on=d.get("incorporated_on"), employees=d.get("employees"), annual_revenue=d.get("annual_revenue"))
    for o in owners:
        db.insert("crm.beneficial_owners", customer_id=c["id"], **o)
        compliance.screen(db, o["full_name"], customer_id=c["id"])
    return _created(db, c)


def _created(db: Db, c: dict) -> dict:
    compliance.screen(db, c["display_name"], customer_id=c["id"])
    db.audit("customer.created", "customer", c["id"], number=c["number"], kind=c["kind"])
    db.emit("customer.created", c["id"], number=c["number"])
    return c


def full_profile(db: Db, customer_id: int, sensitive: bool) -> dict:
    c = db.need("""SELECT c.*, b.name AS branch, e.first_name || ' ' || e.last_name AS manager FROM crm.customers c JOIN org.branches b ON b.id=c.branch_id
        LEFT JOIN org.employees e ON e.id=c.manager_id WHERE c.id=%s""", (customer_id,))
    if c["kind"] == "INDIVIDUAL":
        i = db.one("SELECT * FROM crm.individuals WHERE customer_id=%s", (customer_id,))
        pesel, doc = crypto.decrypt(i.pop("pesel_enc"), "pesel"), crypto.decrypt(i.pop("id_doc_enc"), "id_doc")
        i.pop("pesel_index")
        i["pesel"] = pesel if sensitive or not pesel else "•••••••" + pesel[-4:]
        i["id_doc_number"] = doc if sensitive or not doc else "•••••" + doc[-3:]
        c["individual"] = i
        if sensitive and (pesel or doc):  # reading identity numbers is itself recorded
            db.audit("customer.identity_viewed", "customer", customer_id)
    else:
        c["company"] = db.one("SELECT * FROM crm.companies WHERE customer_id=%s", (customer_id,))
        c["beneficial_owners"] = db.all("SELECT * FROM crm.beneficial_owners WHERE customer_id=%s ORDER BY share_pct DESC", (customer_id,))
        c["financials"] = db.all("SELECT * FROM crm.financial_statements WHERE customer_id=%s ORDER BY fiscal_year DESC", (customer_id,))
    return c


def holdings(db: Db, customer_id: int) -> dict:
    accounts = db.all("""SELECT a.id, a.number, a.name, a.kind, a.product_code, p.name_en AS product_en, p.name_pl AS product_pl, p.family, a.currency, a.status,
          a.block_debit, a.block_credit, a.credit_limit, a.matures_on, COALESCE(a.interest_rate, p.interest_rate, 0) AS interest_rate, a.opened_on,
          h.role, b.balance, b.held, b.available, round(b.balance * fx.mid(a.currency, core.business_date()), 2) AS balance_pln
        FROM core.accounts a JOIN core.account_holders h ON h.account_id=a.id JOIN core.account_balances b ON b.account_id=a.id
        LEFT JOIN core.products p ON p.code=a.product_code WHERE h.customer_id=%s AND (a.kind='CUSTOMER' OR p.family='CREDIT_CARD') ORDER BY a.status, a.id""", (customer_id,))
    loans = db.all("""SELECT l.id, l.number, l.product_code, lp.name_en AS product_en, lp.name_pl AS product_pl, l.principal, l.currency, l.annual_rate, l.maturity_date, l.status,
          l.days_past_due, l.stage, b.balance AS outstanding, round(b.balance * fx.mid(l.currency, core.business_date()), 2) AS outstanding_pln,
          (SELECT min(due_date) FROM lending.schedule s WHERE s.loan_id=l.id AND s.status<>'PAID') AS next_due,
          (SELECT principal+interest-paid_principal-paid_interest FROM lending.schedule s WHERE s.loan_id=l.id AND s.status<>'PAID' ORDER BY no LIMIT 1) AS next_amount
        FROM lending.loans l JOIN lending.products lp ON lp.code=l.product_code JOIN core.account_balances b ON b.account_id=l.account_id WHERE l.customer_id=%s ORDER BY l.id""", (customer_id,))
    cards = db.all("SELECT id, account_id, kind, last4, embossed_name, expires_on, status, daily_limit, online_enabled, contactless_enabled FROM core.cards WHERE customer_id=%s ORDER BY id", (customer_id,))
    return {"accounts": accounts, "loans": loans, "cards": cards,
            "totals": {"deposits_pln": sum(a["balance_pln"] for a in accounts if a["kind"] == "CUSTOMER"), "loans_pln": sum(x["outstanding_pln"] for x in loans)}}
