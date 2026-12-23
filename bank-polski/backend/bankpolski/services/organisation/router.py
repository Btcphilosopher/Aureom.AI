from datetime import date

from fastapi import APIRouter, Depends
from pydantic import BaseModel, EmailStr, Field

from ...shared.auth import Ctx, permit
from ...shared.web import Where, page

router = APIRouter(prefix="/organisation", tags=["Branches and Employees"])


class Branch(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9-]{3,12}$")
    name: str = Field(min_length=3, max_length=120)
    kind: str = Field(default="BRANCH", pattern="^(HEAD_OFFICE|REGIONAL|BRANCH|CORPORATE_CENTRE)$")
    voivodeship: str
    city: str
    address: str
    postcode: str = Field(pattern=r"^\d{2}-\d{3}$")
    lat: float = Field(ge=49, le=55)
    lon: float = Field(ge=14, le=24.2)
    phone: str | None = None


class Employee(BaseModel):
    first_name: str = Field(min_length=2, max_length=60)
    last_name: str = Field(min_length=2, max_length=60)
    email: EmailStr
    branch_id: int
    job_role_code: str
    hired_on: date


class EmployeeChange(BaseModel):
    branch_id: int | None = None
    job_role_code: str | None = None
    status: str | None = Field(default=None, pattern="^(ACTIVE|ON_LEAVE|LEFT)$")


class Task(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    detail: str | None = None
    department_code: str
    assignee_id: int | None = None
    priority: str = Field(default="NORMAL", pattern="^(LOW|NORMAL|HIGH|CRITICAL)$")
    due_on: date | None = None


# Branch performance comes from the ledger: balances and loans are attributed to the branch that keeps the account.
BRANCH_METRICS = """
SELECT b.*, COALESCE(e.n, 0) AS employees, COALESCE(c.n, 0) AS customers, COALESCE(m.deposits, 0) AS deposits, COALESCE(m.loans, 0) AS loans,
       COALESCE(m.accounts, 0) AS accounts, COALESCE(s.open_cases, 0) AS open_cases, s.avg_days, COALESCE(p.fees, 0) AS fee_income_30d
FROM org.branches b
LEFT JOIN (SELECT branch_id, count(*) n FROM org.employees WHERE status<>'LEFT' GROUP BY 1) e ON e.branch_id=b.id
LEFT JOIN (SELECT branch_id, count(*) n FROM crm.customers WHERE status='ACTIVE' GROUP BY 1) c ON c.branch_id=b.id
LEFT JOIN (SELECT a.branch_id, count(*) FILTER (WHERE a.kind='CUSTOMER' AND a.status<>'CLOSED') AS accounts,
             sum(ab.balance * fx.mid(a.currency, core.business_date())) FILTER (WHERE a.kind='CUSTOMER') AS deposits,
             sum(ab.balance * fx.mid(a.currency, core.business_date())) FILTER (WHERE a.kind='LOAN') AS loans
           FROM core.accounts a JOIN core.account_balances ab ON ab.account_id=a.id WHERE a.kind<>'INTERNAL' GROUP BY 1) m ON m.branch_id=b.id
LEFT JOIN (SELECT branch_id, count(*) FILTER (WHERE status<>'RESOLVED') AS open_cases,
             round(avg(extract(epoch FROM resolved_at-opened_at)/86400)::numeric, 1) AS avg_days FROM crm.service_cases GROUP BY 1) s ON s.branch_id=b.id
LEFT JOIN (SELECT a.branch_id, sum(p.fee) AS fees FROM payments.payments p JOIN core.accounts a ON a.id=p.debtor_account_id
           WHERE p.status IN ('ACCEPTED','SENT','SETTLED') AND p.booked_on > core.business_date() - 30 GROUP BY 1) p ON p.branch_id=b.id
"""


@router.get("/branches")
def branches(ctx: Ctx = Depends(permit("org.view"))):
    with ctx.tx(readonly=True) as db:
        return db.all(BRANCH_METRICS + " ORDER BY b.kind='HEAD_OFFICE' DESC, b.city, b.code")


@router.get("/branches/{branch_id}")
def branch(branch_id: int, ctx: Ctx = Depends(permit("org.view"))):
    with ctx.tx(readonly=True) as db:
        b = db.need(BRANCH_METRICS + " WHERE b.id=%s", (branch_id,))
        b["staff"] = db.all("""SELECT e.id, e.number, e.first_name, e.last_name, e.job_role_code, j.name_en, j.name_pl, e.status,
            (SELECT count(*) FROM crm.customers c WHERE c.manager_id=e.id) AS customers FROM org.employees e JOIN org.job_roles j ON j.code=e.job_role_code
            WHERE e.branch_id=%s ORDER BY e.last_name""", (branch_id,))
        return b


@router.post("/branches", status_code=201)
def create_branch(body: Branch, ctx: Ctx = Depends(permit("org.manage"))):
    with ctx.tx() as db:
        b = db.insert("org.branches", **body.model_dump(), opened_on=db.today)
        db.audit("branch.created", "branch", b["id"], code=body.code)
        return b


@router.get("/reference")
def reference(ctx: Ctx = Depends(permit("org.view", "customers.view"))):
    with ctx.tx() as db:
        return {"departments": db.all("SELECT * FROM org.departments ORDER BY code"), "job_roles": db.all("SELECT * FROM org.job_roles ORDER BY department_code, code"),
                "branches": db.all("SELECT id, code, name, city FROM org.branches WHERE status='OPEN' ORDER BY city, code")}


@router.get("/employees")
def employees(q: str = "", department: str = "", branch_id: int | None = None, status: str = "", limit: int = 50, offset: int = 0, ctx: Ctx = Depends(permit("org.view"))):
    w = (Where().add("(e.first_name || ' ' || e.last_name ILIKE %s OR e.number ILIKE %s)", f"%{q}%" if q else "").add("j.department_code=%s", department)
         .add("e.branch_id=%s", branch_id).add("e.status=%s", status))
    with ctx.tx() as db:
        return page(db, """e.id, e.number, e.first_name, e.last_name, e.email, e.status, e.hired_on, e.job_role_code, j.name_en AS job_en, j.name_pl AS job_pl,
            j.department_code, b.name AS branch, b.id AS branch_id, u.username, (SELECT count(*) FROM crm.customers c WHERE c.manager_id=e.id) AS customers""",
                    "org.employees e JOIN org.job_roles j ON j.code=e.job_role_code JOIN org.branches b ON b.id=e.branch_id LEFT JOIN iam.users u ON u.id=e.user_id",
                    w, "e.last_name, e.first_name", limit, offset)


@router.post("/employees", status_code=201)
def create_employee(body: Employee, ctx: Ctx = Depends(permit("org.manage"))):
    with ctx.tx() as db:
        n = db.val("SELECT COALESCE(max(id),0)+1 FROM org.employees")
        e = db.insert("org.employees", number=f"P{n:05d}", **body.model_dump())
        db.audit("employee.created", "employee", e["id"], job=body.job_role_code)
        return e


@router.patch("/employees/{employee_id}")
def change_employee(employee_id: int, body: EmployeeChange, ctx: Ctx = Depends(permit("org.manage"))):
    with ctx.tx() as db:
        before = db.need("SELECT branch_id, job_role_code, status, user_id FROM org.employees WHERE id=%s FOR UPDATE", (employee_id,))
        e = db.one("""UPDATE org.employees SET branch_id=COALESCE(%s,branch_id), job_role_code=COALESCE(%s,job_role_code), status=COALESCE(%s,status),
            left_on = CASE WHEN %s='LEFT' THEN %s ELSE left_on END WHERE id=%s RETURNING *""",
                   (body.branch_id, body.job_role_code, body.status, body.status, db.today, employee_id))
        if body.status == "LEFT" and before["user_id"]:  # leavers lose access immediately
            db.exec("UPDATE iam.users SET status='DISABLED' WHERE id=%s", (before["user_id"],))
            db.exec("UPDATE iam.sessions SET revoked_at=now() WHERE user_id=%s AND revoked_at IS NULL", (before["user_id"],))
        db.audit("employee.changed", "employee", employee_id, before=before, change=body.model_dump(exclude_none=True))
        return e


@router.get("/performance")
def performance(ctx: Ctx = Depends(permit("org.view"))):
    """Workload and service indicators per employee who manages customers."""
    with ctx.tx(readonly=True) as db:
        return db.all("""SELECT e.id, e.first_name || ' ' || e.last_name AS name, j.name_en AS job_en, j.name_pl AS job_pl, b.city, count(DISTINCT c.id) AS customers,
              COALESCE(sum(ab.balance * fx.mid(a.currency, core.business_date())) FILTER (WHERE a.kind='CUSTOMER'), 0) AS deposits,
              COALESCE(sum(ab.balance * fx.mid(a.currency, core.business_date())) FILTER (WHERE a.kind='LOAN'), 0) AS loans
            FROM org.employees e JOIN org.job_roles j ON j.code=e.job_role_code JOIN org.branches b ON b.id=e.branch_id JOIN crm.customers c ON c.manager_id=e.id
            LEFT JOIN core.accounts a ON a.customer_id=c.id LEFT JOIN core.account_balances ab ON ab.account_id=a.id
            GROUP BY e.id, j.name_en, j.name_pl, b.city ORDER BY deposits DESC LIMIT 100""")


@router.get("/tasks")
def tasks(status: str = "", department: str = "", limit: int = 100, offset: int = 0, ctx: Ctx = Depends(permit("org.view"))):
    w = Where().add("t.status=%s", status).add("t.department_code=%s", department)
    with ctx.tx() as db:
        return page(db, "t.*, e.first_name || ' ' || e.last_name AS assignee", "org.tasks t LEFT JOIN org.employees e ON e.id=t.assignee_id", w,
                    "t.status='DONE', array_position(ARRAY['CRITICAL','HIGH','NORMAL','LOW'], t.priority), t.due_on", limit, offset)


@router.post("/tasks", status_code=201)
def create_task(body: Task, ctx: Ctx = Depends(permit("org.view"))):
    with ctx.tx() as db:
        t = db.insert("org.tasks", **body.model_dump(), created_by=ctx.user.user_id)
        db.audit("task.created", "task", t["id"], department=body.department_code)
        return t


@router.post("/tasks/{task_id}/{status}")
def move_task(task_id: int, status: str, ctx: Ctx = Depends(permit("org.view"))):
    with ctx.tx() as db:
        t = db.need("UPDATE org.tasks SET status=%s, closed_at = CASE WHEN %s IN ('DONE','CANCELLED') THEN now() END WHERE id=%s RETURNING *", (status, status, task_id))
        db.audit("task.moved", "task", task_id, status=status)
        return t
