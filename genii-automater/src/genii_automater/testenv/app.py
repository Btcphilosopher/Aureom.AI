"""A local business environment to automate against: a supplier portal, an account area, a CRM and a mail server.

It is a real web application on loopback with its own validation, sessions and records, so the browser,
API and mail steps do real work. It stands in for nobody: every organisation named here is fictional.
"""

from __future__ import annotations

import csv
import io
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from email import message_from_bytes, policy
from html import escape
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

STYLE = """
body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f6f7f8;color:#17212b}header{background:#1f3a4d;color:#fff;padding:.9rem 2rem}
header small{opacity:.8;margin-left:1rem}main{max-width:44rem;margin:2rem auto;background:#fff;padding:1.6rem 2rem;border:1px solid #d9dee2}
label,legend{font-weight:600;display:block;margin:.9rem 0 .25rem}input[type=text],input[type=email],input[type=tel],input[type=date],
input[type=password],input[type=number],select,textarea{width:100%;padding:.5rem;border:1px solid #8a97a3;font:inherit;box-sizing:border-box}
label.inline{font-weight:400;display:block}fieldset{border:0;padding:0;margin:0}button,a.button{margin-top:1.4rem;padding:.6rem 1.2rem;border:0;
background:#1f3a4d;color:#fff;font:inherit;cursor:pointer;text-decoration:none;display:inline-block}button.secondary{background:#fff;color:#1f3a4d;
border:1px solid #1f3a4d}.error{color:#a4161a;margin:.2rem 0}.summary{border:2px solid #a4161a;padding:.8rem 1rem}.hint{color:#52606d;margin:0 0 .3rem}
table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #d9dee2;padding:.45rem;text-align:left}
"""


def page(title: str, body: str, status: int = 200) -> HTMLResponse:
    html = (
        f"<!doctype html><html lang=en><head><meta charset=utf-8><title>{escape(title)}</title><style>{STYLE}</style></head>"
        f"<body><header><strong>Northgate Trading</strong><small>Local test application</small></header>"
        f"<main>{body}</main></body></html>"
    )
    return HTMLResponse(html, status)


@dataclass
class F:
    name: str
    label: str
    type: str = "text"
    required: bool = False
    options: tuple[tuple[str, str], ...] = ()
    pattern: str = ""
    message: str = ""
    hint: str = ""
    show_when: str = ""
    maxlength: int = 0


LEGAL = (("ltd", "Private limited company"), ("plc", "Public limited company"), ("llp", "Limited liability partnership"),
         ("sole", "Sole trader"), ("charity", "Charity"))  # fmt: skip
STAFF = (("a", "1 to 10"), ("b", "11 to 50"), ("c", "51 to 250"), ("d", "More than 250"))
COUNTRIES = (("GB", "United Kingdom"), ("IE", "Ireland"), ("FR", "France"), ("DE", "Germany"), ("NL", "Netherlands"))

STEPS: list[tuple[str, list[F]]] = [
    ("Company details", [
        F("companyName", "Registered company name", required=True, maxlength=120),
        F("companyType", "Type of company", "select", True, LEGAL),
        F("regNo", "Company registration number", required=True, pattern=r"[A-Z0-9]{8}", message="Enter the 8 character company number"),
        F("incorporated", "Date of incorporation", "date", True),
        F("vatRegistered", "Is the company VAT registered?", "radio", True, (("yes", "Yes"), ("no", "No"))),
        F("vatNo", "VAT registration number", required=True, pattern=r"GB ?\d{3} ?\d{4} ?\d{2}", show_when="vatRegistered=yes",
          message="Enter a VAT number such as GB 123 4567 89"),
        F("address", "Company registered address", "textarea", True),
        F("postcode", "Postcode", required=True, pattern=r"[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}", message="Enter a UK postcode"),
        F("country", "Country", "select", True, COUNTRIES),
        F("staff", "Number of employees", "select", False, STAFF),
    ]),
    ("Contact and payment", [
        F("contactName", "Main contact name", required=True),
        F("position", "Position in company"),
        F("contactEmail", "Contact email address", "email", True),
        F("contactPhone", "Telephone number", "tel", True, pattern=r"\+?[\d ()]{9,20}", message="Enter a telephone number"),
        F("accountName", "Bank account name", required=True),
        F("sortCode", "Sort code", required=True, pattern=r"\d{2}-\d{2}-\d{2}", message="Enter the sort code as 12-34-56"),
        F("accountNumber", "Account number", required=True, pattern=r"\d{8}", message="Enter the 8 digit account number"),
    ]),
    ("Insurance and declaration", [
        F("insuranceExpiry", "Insurance expiry date", "date", True),
        F("certificate", "Insurance certificate", "file", False, hint="PDF, up to 2 MB"),
        F("notes", "Anything else we should know", "textarea"),
        F("declaration", "I confirm that the information given is accurate", "checkbox", True),
    ]),
]  # fmt: skip


@dataclass
class State:
    """Everything the application knows, plus switches the tests use to make it misbehave."""

    registrations: list[dict[str, Any]] = field(default_factory=list)
    customers: dict[str, dict[str, Any]] = field(default_factory=dict)
    bills: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)
    mail: list[Any] = field(default_factory=list)
    crm_token: str = field(default_factory=lambda: secrets.token_urlsafe(18))
    username: str = "ops@northgate.example"
    password: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    mfa: bool = False
    mfa_code: str = "493027"
    #: Application change: a renamed field and a new required one.
    changed: bool = False
    #: A rule the page does not announce.
    strict_phone: bool = False
    reject_uploads: bool = False
    fail_next: int = 0
    delay: float = 0.0
    sessions: dict[str, dict[str, Any]] = field(default_factory=dict)


def _steps(state: State) -> list[tuple[str, list[F]]]:
    if not state.changed:
        return STEPS
    first = [F("legalName", "Full legal name of the business", required=True), *STEPS[0][1][1:],
             F("duns", "D-U-N-S number", required=True, pattern=r"\d{9}", message="Enter the 9 digit D-U-N-S number")]  # fmt: skip
    return [(STEPS[0][0], first), *STEPS[1:]]


def _control(f: F, value: str, error: str) -> str:
    v, ident = escape(value or ""), f"f-{f.name}"
    req = " required" if f.required and not f.show_when else ""
    described = " ".join(x for x in (f"{ident}-hint" if f.hint else "", f"{ident}-error" if error else "") if x)
    attrs = (
        f'id="{ident}" name="{f.name}"{req}'
        + (f' maxlength="{f.maxlength}"' if f.maxlength else "")
        + (f' aria-describedby="{described}"' if described else "")
        + (' aria-invalid="true"' if error else "")
    )
    star = " *" if f.required else ""
    hint = f'<p class="hint" id="{ident}-hint">{escape(f.hint)}</p>' if f.hint else ""
    note = f'<p class="error" id="{ident}-error">{escape(error)}</p>' if error else ""
    if f.type == "radio":
        body = f"<fieldset><legend>{escape(f.label)}{star}</legend>" + "".join(
            f'<label class="inline"><input type="radio" name="{f.name}" value="{o}"{req}{" checked" if o == value else ""}> {escape(t)}</label>'
            for o, t in f.options
        )
        return f"{body}{note}</fieldset>"
    if f.type == "checkbox":
        checked = " checked" if value else ""
        return f'<label class="inline"><input type="checkbox" {attrs} value="yes"{checked}> {escape(f.label)}{star}</label>{note}'
    label = f'<label for="{ident}">{escape(f.label)}{star}</label>{hint}'
    if f.type == "select":
        options = '<option value="">Select an option</option>' + "".join(
            f'<option value="{o}"{" selected" if o == value else ""}>{escape(t)}</option>' for o, t in f.options
        )
        return f"{label}<select {attrs}>{options}</select>{note}"
    if f.type == "textarea":
        return f"{label}<textarea {attrs} rows=3>{v}</textarea>{note}"
    pattern = f' pattern="{escape(f.pattern)}" title="{escape(f.message)}"' if f.pattern else ""
    accept = ' accept=".pdf"' if f.type == "file" else f' value="{v}"'
    return f'{label}<input type="{f.type}" {attrs}{pattern}{accept}>{note}'


SCRIPT = """<script>
const sync=()=>document.querySelectorAll('[data-show-when]').forEach(b=>{const [n,v]=b.dataset.showWhen.split('=');
 const c=document.querySelector(`[name="${n}"]:checked`);const on=!!c&&c.value===v;b.hidden=!on;
 b.querySelectorAll('input,select').forEach(i=>{i.required=on;i.disabled=!on})});
document.addEventListener('change',sync);sync();</script>"""


def _render_step(
    steps: list[tuple[str, list[F]]], n: int, data: dict[str, str], errors: dict[str, str]
) -> HTMLResponse:
    title, fields = steps[n - 1]
    parts = []
    for f in fields:
        control = _control(f, data.get(f.name, ""), errors.get(f.name, ""))
        parts.append(f'<div data-show-when="{f.show_when}" hidden>{control}</div>' if f.show_when else control)
    summary = ""
    if errors:
        items = "".join(f"<li>{escape(e)}</li>" for e in errors.values())
        summary = f'<div class="summary" role="alert"><strong>There is a problem</strong><ul>{items}</ul></div>'
    last = n == len(steps)
    back = "" if n == 1 else f'<a href="/portal/register/{n - 1}">Back</a> '
    button = "Submit registration" if last else "Continue"
    body = (
        f"<p>Supplier registration, step {n} of {len(steps)}</p><h1>{escape(title)}</h1>{summary}"
        f'<form method="post" enctype="multipart/form-data" novalidate>{"".join(parts)}<p>{back}<button type="submit">{button}</button></p></form>{SCRIPT}'
    )
    return page(f"Supplier registration: {title}", body, 422 if errors else 200)


def _check(state: State, fields: list[F], data: dict[str, str]) -> dict[str, str]:
    errors = {}
    for f in fields:
        if f.show_when:
            gate, _, wanted = f.show_when.partition("=")
            if data.get(gate) != wanted:
                data.pop(f.name, None)
                continue
        value = data.get(f.name, "").strip()
        if f.required and not value:
            errors[f.name] = f"{f.label}: this is required"
        elif value and f.pattern and not re.fullmatch(f.pattern, value):
            errors[f.name] = f"{f.label}: {f.message}"
        elif value and f.options and value not in {o for o, _ in f.options}:
            errors[f.name] = f"{f.label}: choose one of the options"
    if state.strict_phone and "contactPhone" not in errors and not data.get("contactPhone", "+").startswith("+"):
        errors["contactPhone"] = "Telephone number: include the country code, starting with +"
    return errors


def create_app(state: State) -> FastAPI:
    app = FastAPI(title="Northgate local test application", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def behaviour(request: Request, call_next: Any) -> Response:
        import asyncio

        state.requests.append(f"{request.method} {request.url.path}")
        if state.delay:
            await asyncio.sleep(state.delay)
        if state.fail_next > 0:
            state.fail_next -= 1
            return page("Service unavailable", "<h1>Service unavailable</h1>", 503)
        response: Response = await call_next(request)
        return response

    def session(request: Request) -> tuple[str, dict[str, Any]]:
        sid = request.cookies.get("sid", "")
        if sid not in state.sessions:
            sid = secrets.token_urlsafe(16)
            state.sessions[sid] = {}
        return sid, state.sessions[sid]

    def remember(response: Response, sid: str) -> Response:
        response.set_cookie("sid", sid, httponly=True, samesite="lax", max_age=3600)
        return response

    @app.get("/")
    def home() -> HTMLResponse:
        links = [("/portal/register/1", "Supplier registration"), ("/account/orders", "Orders"), ("/crm", "Customers"),
                 ("/legacy", "Legacy terminal")]  # fmt: skip
        return page(
            "Northgate",
            "<h1>Northgate</h1><ul>" + "".join(f'<li><a href="{u}">{t}</a></li>' for u, t in links) + "</ul>",
        )

    # --- supplier portal ---

    @app.get("/portal/register/{n}")
    def step_form(n: int, request: Request) -> Response:
        steps = _steps(state)
        if not 1 <= n <= len(steps):
            raise HTTPException(404)
        sid, sess = session(request)
        if n > sess.get("reached", 0) + 1:
            return remember(RedirectResponse(f"/portal/register/{sess.get('reached', 0) + 1}", 303), sid)
        return remember(_render_step(steps, n, sess.setdefault("form", {}), {}), sid)

    @app.post("/portal/register/{n}")
    async def step_save(n: int, request: Request) -> Response:
        steps = _steps(state)
        sid, sess = session(request)
        data: dict[str, str] = sess.setdefault("form", {})
        posted = await request.form()
        fields = steps[n - 1][1]
        errors: dict[str, str] = {}
        for f in fields:
            raw = posted.get(f.name)
            if f.type == "file":
                if raw is not None and not isinstance(raw, str) and raw.filename:
                    content = await raw.read()
                    if state.reject_uploads:
                        errors[f.name] = f"{f.label}: the upload failed, please try again"
                    elif not content.startswith(b"%PDF"):
                        errors[f.name] = f"{f.label}: only PDF files are accepted"
                    else:
                        data[f.name] = raw.filename
                        sess["certificate_size"] = len(content)
                continue
            data[f.name] = str(raw or "")
        errors = {**_check(state, fields, data), **errors}
        if errors:
            return remember(_render_step(steps, n, data, errors), sid)
        sess["reached"] = max(sess.get("reached", 0), n)
        if n < len(steps):
            return remember(RedirectResponse(f"/portal/register/{n + 1}", 303), sid)
        if sess.get("reached", 0) < len(steps):
            return remember(RedirectResponse("/portal/register/1", 303), sid)
        number = data.get("regNo", "")
        if any(r["regNo"] == number for r in state.registrations):
            error = {"regNo": f"A registration for company {number} has already been received"}
            return remember(_render_step(steps, n, data, error), sid)
        reference = f"SUP-{len(state.registrations) + 1:04d}"
        state.registrations.append({**data, "reference": reference, "certificate_size": sess.get("certificate_size")})
        sess.clear()
        return remember(RedirectResponse(f"/portal/submitted/{reference}", 303), sid)

    @app.get("/portal/submitted/{reference}")
    def submitted(reference: str) -> HTMLResponse:
        if not any(r["reference"] == reference for r in state.registrations):
            raise HTTPException(404)
        return page(
            "Registration received",
            f"<h1>Registration received</h1><p>Thank you. Your reference is <strong>{escape(reference)}</strong>.</p>",
        )

    # --- account area with sign-in, MFA and a table ---

    @app.get("/account/login")
    def login_form(error: str = "") -> HTMLResponse:
        note = '<p class="error" role="alert">The email address or password is not right</p>' if error else ""
        return page("Sign in", f"""<h1>Sign in</h1>{note}<form method=post><label for=u>Email address</label>
            <input id=u name=username type=email autocomplete=username required><label for=p>Password</label>
            <input id=p name=password type=password autocomplete=current-password required><button>Sign in</button></form>""")  # fmt: skip

    @app.post("/account/login")
    async def login(request: Request) -> Response:
        form = await request.form()
        if form.get("username") != state.username or not secrets.compare_digest(
            str(form.get("password")), state.password
        ):
            return RedirectResponse("/account/login?error=1", 303)
        sid, sess = session(request)
        sess["user"], sess["mfa_ok"] = state.username, not state.mfa
        return remember(RedirectResponse("/account/verify" if state.mfa else "/account/orders", 303), sid)

    @app.get("/account/verify")
    def verify_form() -> HTMLResponse:
        return page("Two-step verification", """<h1>Two-step verification</h1><form method=post>
            <label for=c>Enter the 6 digit code from your authenticator app</label>
            <input id=c type=text name=code autocomplete=one-time-code inputmode=numeric required><button>Verify</button></form>""")  # fmt: skip

    @app.post("/account/verify")
    async def verify(request: Request) -> Response:
        sid, sess = session(request)
        if (await request.form()).get("code") != state.mfa_code:
            return RedirectResponse("/account/verify", 303)
        sess["mfa_ok"] = True
        return remember(RedirectResponse("/account/orders", 303), sid)

    ORDERS = [
        (f"ORD-{1000 + i}", f"2026-11-{i + 1:02d}", ["Gauges", "Sensors", "Calibration"][i % 3], 120.5 + i * 37.25)
        for i in range(24)
    ]

    def signed_in(request: Request) -> bool:
        sess = state.sessions.get(request.cookies.get("sid", ""), {})
        return bool(sess.get("user") and sess.get("mfa_ok"))

    @app.get("/account/orders")
    def orders(request: Request, p: int = 1) -> Response:
        if not signed_in(request):
            return RedirectResponse("/account/login", 303)
        rows = ORDERS[(p - 1) * 10 : p * 10]
        body = "".join(f"<tr><td>{a}</td><td>{b}</td><td>{c}</td><td>£{d:,.2f}</td></tr>" for a, b, c, d in rows)
        nav = f'<a href="?p={p + 1}">Next page</a>' if p * 10 < len(ORDERS) else ""
        return page("Orders", f"""<h1>Orders</h1><table><thead><tr><th>Order</th><th>Date</th><th>Product</th><th>Value</th></tr></thead>
            <tbody>{body}</tbody></table><p>{nav}</p><p><a href="/account/orders.csv" download>Download all orders</a></p>""")  # fmt: skip

    @app.get("/account/orders.csv")
    def orders_csv(request: Request) -> Response:
        if not signed_in(request):
            raise HTTPException(403)
        out = io.StringIO()
        csv.writer(out).writerows([("Order", "Date", "Product", "Value"), *ORDERS])
        return Response(
            out.getvalue(), media_type="text/csv", headers={"Content-Disposition": 'attachment; filename="orders.csv"'}
        )

    @app.get("/captcha")
    def captcha() -> HTMLResponse:
        return page("Check", """<h1>One more step</h1><p>Please verify you are human to continue.</p>
            <div class="g-recaptcha" data-sitekey="local-test"><label class=inline><input type=checkbox> I'm not a robot</label></div>""")  # fmt: skip

    @app.get("/legacy")
    def legacy() -> HTMLResponse:
        """A canvas-only screen: no elements for the DOM route to find."""
        return page("Legacy terminal", """<canvas id=c width=680 height=260></canvas><p id=out></p><script>
            const c=document.getElementById('c'),g=c.getContext('2d');g.fillStyle='#fff';g.fillRect(0,0,680,260);g.fillStyle='#17212b';
            g.font='28px Arial';g.fillText('Stock terminal',30,50);g.strokeRect(30,90,240,56);g.fillText('Refresh stock',50,128);
            g.strokeRect(330,90,240,56);g.fillText('Close period',360,128);
            c.onclick=e=>{const r=c.getBoundingClientRect(),x=e.clientX-r.left,y=e.clientY-r.top;
             if(y>90&&y<146)document.getElementById('out').textContent=x>30&&x<270?'Stock refreshed':x>330&&x<570?'Period closed':''}</script>""")  # fmt: skip

    @app.get("/redirect-out")
    def redirect_out(to: str) -> Response:
        return RedirectResponse(to, 302)

    @app.get("/leaky")
    def leaky(to: str) -> HTMLResponse:
        """A page that tries to send data to another host."""
        return page(
            "Leaky",
            f'<h1>Leaky page</h1><img src="{escape(to)}?q=image"><script>fetch({to!r}+"?q=fetch",{{mode:"no-cors"}}).catch(()=>0)</script>',
        )

    # --- CRM ---

    def crm_auth(request: Request) -> None:
        if request.headers.get("authorization") != f"Bearer {state.crm_token}":
            raise HTTPException(401, "a valid access token is required")

    @app.get("/crm")
    def crm_page() -> HTMLResponse:
        rows = "".join(
            f"<tr><td>{escape(k)}</td><td>{escape(str(v['company_name']))}</td><td>{escape(str(v.get('contact_name', '')))}</td><td>{escape(str(v.get('status', '')))}</td></tr>"
            for k, v in state.customers.items()
        )
        return page(
            "Customers",
            f"<h1>Customers</h1><table><thead><tr><th>Reference</th><th>Company</th><th>Contact</th><th>Status</th></tr></thead><tbody>{rows}</tbody></table>",
        )

    @app.get("/crm/api/customers")
    def crm_list(request: Request, registration_number: str = "") -> dict[str, Any]:
        crm_auth(request)
        found = [
            {"id": k, **v}
            for k, v in state.customers.items()
            if registration_number in ("", v.get("registration_number"))
        ]
        return {"items": found}

    @app.post("/crm/api/customers")
    async def crm_create(request: Request) -> JSONResponse:
        crm_auth(request)
        body = await request.json()
        missing = [k for k in ("company_name", "registration_number", "email") if not body.get(k)]
        if missing:
            raise HTTPException(422, f"missing: {', '.join(missing)}")
        for k, v in state.customers.items():
            if v.get("registration_number") == body["registration_number"]:
                raise HTTPException(409, f"customer {k} already has this registration number")
        ref = f"CUS-{len(state.customers) + 1:04d}"
        state.customers[ref] = {**body, "status": body.get("status", "active")}
        return JSONResponse({"id": ref, **state.customers[ref]}, 201)

    @app.get("/crm/api/customers/{ref}")
    def crm_get(ref: str, request: Request) -> dict[str, Any]:
        crm_auth(request)
        if ref not in state.customers:
            raise HTTPException(404)
        return {"id": ref, **state.customers[ref]}

    @app.patch("/crm/api/customers/{ref}")
    async def crm_update(ref: str, request: Request) -> dict[str, Any]:
        crm_auth(request)
        if ref not in state.customers:
            raise HTTPException(404)
        state.customers[ref].update(await request.json())
        return {"id": ref, **state.customers[ref]}

    @app.delete("/crm/api/customers/{ref}")
    def crm_delete(ref: str, request: Request) -> dict[str, Any]:
        crm_auth(request)
        if state.customers.pop(ref, None) is None:
            raise HTTPException(404)
        return {"deleted": ref}

    @app.get("/crm/api/changes")
    def crm_changes(request: Request) -> dict[str, Any]:
        crm_auth(request)
        return {"count": len(state.customers)}

    # --- accounting ---

    @app.get("/accounting/api/bills")
    def bills(request: Request) -> dict[str, Any]:
        crm_auth(request)
        return {"items": [{"id": k, **v} for k, v in state.bills.items()]}

    @app.post("/accounting/api/bills")
    async def enter_bill(request: Request) -> JSONResponse:
        crm_auth(request)
        body = await request.json()
        for k, v in state.bills.items():
            if (v["vendor"], v["invoice_no"]) == (body["vendor"], body["invoice_no"]):
                raise HTTPException(409, f"bill {k} already has this invoice number")
        ref = f"BILL-{len(state.bills) + 1:04d}"
        state.bills[ref] = body
        return JSONResponse({"id": ref, **body}, 201)

    @app.delete("/accounting/api/bills/{ref}")
    def remove_bill(ref: str, request: Request) -> dict[str, Any]:
        crm_auth(request)
        if state.bills.pop(ref, None) is None:
            raise HTTPException(404)
        return {"deleted": ref}

    return app


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestEnvironment:
    """Runs the application and an SMTP server on loopback for as long as the context is open."""

    __test__ = False  # not a pytest class

    def __init__(self, port: int = 0, smtp_port: int = 0) -> None:
        self.state = State()
        self.port, self.smtp_port = port or free_port(), smtp_port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(
            create_app(self.state), host="127.0.0.1", port=self.port, log_level="warning", lifespan="off"
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._smtp: Any = None

    def crm_connector(self, secret: str = "crm") -> dict[str, Any]:
        """Settings that connect the REST adapter to this CRM."""
        fields = [
            {"name": "company_name", "label": "Company name"}, {"name": "registration_number", "label": "Company registration number"},
            {"name": "address", "label": "Registered office address"}, {"name": "contact_name", "label": "Contact name"},
            {"name": "email", "label": "Email address", "type": "email"}, {"name": "phone", "label": "Telephone", "type": "phone"},
        ]  # fmt: skip
        needed = {"company_name", "registration_number", "email"}
        return {
            "base_url": self.url, "category": "CRM", "auth": {"type": "bearer", "token": f"secret://{secret}"}, "check": "list_customers",
            "operations": {
                "list_customers": {"method": "GET", "path": "/crm/api/customers", "description": "Find customers"},
                "get_customer": {"method": "GET", "path": "/crm/api/customers/{id}", "description": "Read one customer"},
                "create_customer": {
                    "method": "POST", "path": "/crm/api/customers", "description": "Add a customer", "key": ["registration_number"], "undo": "delete_customer",
                    "fields": [{**f, "required": f["name"] in needed} for f in fields],
                },
                "update_customer": {
                    "method": "PATCH", "path": "/crm/api/customers/{id}", "description": "Change a customer", "key": ["registration_number"],
                    "fields": fields,
                },
                "delete_customer": {"method": "DELETE", "path": "/crm/api/customers/{id}", "description": "Remove a customer"},
            },
        }  # fmt: skip

    def accounting_connector(self, secret: str = "accounting") -> dict[str, Any]:
        """Settings that connect the REST adapter to the accounting service. Its field names differ from ours."""
        fields = [
            {"name": "vendor", "label": "Supplier name", "required": True}, {"name": "invoice_no", "label": "Invoice number", "required": True},
            {"name": "issued", "label": "Invoice date", "type": "date", "required": True}, {"name": "payable_by", "label": "Due date", "type": "date"},
            {"name": "currency", "label": "Currency", "required": True}, {"name": "net", "label": "Net amount", "type": "number"},
            {"name": "vat", "label": "Tax amount", "type": "number"}, {"name": "total", "label": "Gross amount", "type": "number", "required": True},
            {"name": "po", "label": "Purchase order"},
        ]  # fmt: skip
        return {
            "base_url": self.url, "category": "Accounting", "auth": {"type": "bearer", "token": f"secret://{secret}"}, "check": "list_bills",
            "operations": {
                "list_bills": {"method": "GET", "path": "/accounting/api/bills", "description": "List supplier bills"},
                "enter_bill": {
                    "method": "POST", "path": "/accounting/api/bills", "description": "Enter a supplier bill", "key": ["vendor", "invoice_no"], "undo": "remove_bill",
                    "fields": fields,
                },
                "remove_bill": {"method": "DELETE", "path": "/accounting/api/bills/{id}", "description": "Remove a supplier bill"},
            },
        }  # fmt: skip

    def mail_connector(self, address: str = "operations@northgate.example") -> dict[str, Any]:
        return {"address": address, "smtp_host": "127.0.0.1", "smtp_port": self.smtp_port, "smtp_security": "none"}

    async def handle_DATA(self, server: Any, session: Any, envelope: Any) -> str:
        self.state.mail.append(message_from_bytes(envelope.content, policy=policy.default))
        return "250 Message accepted for delivery"

    def start(self) -> TestEnvironment:
        from aiosmtpd.controller import Controller

        self._thread.start()
        self._smtp = Controller(self, hostname="127.0.0.1", port=self.smtp_port)
        self._smtp.start()
        deadline = time.monotonic() + 15
        while not self._server.started:
            if time.monotonic() > deadline or not self._thread.is_alive():
                raise RuntimeError("the local test application did not start")
            time.sleep(0.02)
        return self

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(10)
        if self._smtp:
            self._smtp.stop()
            self._smtp = None

    def __enter__(self) -> TestEnvironment:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
