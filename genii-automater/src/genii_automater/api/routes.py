"""The HTTP interface. Every operation goes through the same services as the command line."""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
import shutil
import tempfile
from pathlib import Path
from typing import Annotated, Any

import anyio
from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import select, text, update

from ..browser.session import BrowserSession
from ..core.errors import Conflict, GeniiError, NotFound, ValidationFailed
from ..core.orchestrator import Orchestrator, need
from ..core.planner import Plan, Planner
from ..core.runtime import Runtime
from ..core.state import ExecutionState
from ..desktop.controller import availability
from ..documents.ocr import ocr_available
from ..office.convert import soffice
from ..process_intelligence.observer import read_log
from ..process_intelligence.recommendations import ProcessIntelligence
from ..security.isolation import safe_filename
from ..security.permissions import ROLE_SCOPES, Identity, Level, Scope
from ..storage.models import Execution as ExecutionRow
from ..storage.models import Notification, Organisation, utcnow
from ..storage.repositories import Accounts, documents, notifications, overview
from ..workflows import templates
from ..workflows.builder import validate
from ..workflows.nodes import catalogue, get_node
from ..workflows.nodes.base import StepContext
from ..workflows.triggers import webhook_event, webhook_token
from . import schemas as m
from .authentication import COOKIE, Authentication, Unauthenticated, current_identity, same_origin, token_from

MAX_UPLOAD = 100 * 1024 * 1024
MAX_HOOK = 1024 * 1024
#: Shown by the browser itself. Everything else is only ever downloaded.
INLINE = {"application/pdf", "image/png", "image/jpeg", "image/webp", "image/gif"}


def runtime(request: Request) -> Runtime:
    rt: Runtime = request.app.state.rt
    return rt


def orchestrator(request: Request) -> Orchestrator:
    orc: Orchestrator = request.app.state.orc
    return orc


def authentication(request: Request) -> Authentication:
    auth: Authentication = request.app.state.auth
    return auth


Me = Annotated[Identity, Depends(current_identity)]
RT = Annotated[Runtime, Depends(runtime)]
Orc = Annotated[Orchestrator, Depends(orchestrator)]
Auth = Annotated[Authentication, Depends(authentication)]

public = APIRouter(prefix="/api/v1")
api = APIRouter(prefix="/api/v1", dependencies=[Depends(current_identity)])


def client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


# --- health and sign-in ---------------------------------------------------------------------------


@public.get("/health", tags=["system"])
async def health(rt: RT, response: Response) -> dict[str, Any]:
    """Whether the service can do its work. Says nothing about its contents."""

    def database() -> bool:
        try:
            with rt.db.session() as s:
                s.execute(text("select 1"))
            return True
        except Exception:
            return False

    ok = await asyncio.to_thread(database)
    if not ok:
        response.status_code = 503
    return {"status": "ok" if ok else "unavailable", "database": ok, "version": "0.1.0"}


@public.get("/auth/status", tags=["account"])
def auth_status(auth: Auth) -> dict[str, bool]:
    return {"setup_required": auth.setup_required()}


def _cookie(request: Request, response: Response, token: str, hours: int) -> None:
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, token, max_age=hours * 3600, httponly=True, samesite="strict", secure=secure, path="/")


@public.post("/auth/setup", tags=["account"])
def set_up(body: m.Setup, request: Request, response: Response, auth: Auth, rt: RT) -> dict[str, bool]:
    _cookie(
        request,
        response,
        auth.set_up(body.code, body.organisation, body.name, body.email, body.password, client(request)),
        rt.settings.session_hours,
    )
    return {"ok": True}


@public.post("/auth/login", tags=["account"])
def sign_in(body: m.SignIn, request: Request, response: Response, auth: Auth, rt: RT) -> dict[str, bool]:
    _cookie(request, response, auth.sign_in(body.email, body.password, client(request)), rt.settings.session_hours)
    return {"ok": True}


@api.post("/auth/logout", tags=["account"])
def sign_out(request: Request, response: Response, auth: Auth) -> dict[str, bool]:
    auth.sign_out(token_from(request)[0])
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@api.get("/auth/me", tags=["account"])
def me(who: Me, rt: RT) -> m.Me:
    with rt.db.session() as s:
        name = s.get_one(Organisation, who.org_id).name
    return m.Me(
        user_id=who.user_id, name=who.name, email=who.email, role=who.role, organisation=name, scopes=sorted(who.scopes)
    )


@api.post("/auth/password", tags=["account"])
def change_password(body: m.PasswordChange, who: Me, auth: Auth) -> dict[str, bool]:
    auth.change_password(who, body.current, body.new)
    return {"ok": True}


@api.get("/auth/keys", tags=["account"])
def keys(who: Me, auth: Auth) -> list[dict[str, Any]]:
    return auth.keys(who)


@api.post("/auth/keys", tags=["account"], status_code=201)
def create_key(body: m.NewKey, who: Me, auth: Auth) -> dict[str, Any]:
    return auth.create_key(who, body.label, body.scopes, body.days)


@api.delete("/auth/keys/{key_id}", tags=["account"], status_code=204)
def revoke_key(key_id: str, who: Me, auth: Auth) -> None:
    auth.revoke_key(who, key_id)


@api.get("/users", tags=["account"])
def users(who: Me, rt: RT) -> list[dict[str, Any]]:
    need(who, Scope.ADMIN)
    return Accounts(rt.db).users(who.org_id)


@api.post("/users", tags=["account"], status_code=201)
def create_user(body: m.NewUser, who: Me, rt: RT) -> dict[str, Any]:
    from .authentication import hash_password

    need(who, Scope.ADMIN)
    made = Accounts(rt.db).create_user(who.org_id, body.email, body.name, body.role, hash_password(body.password))
    rt.audit.record(who.org_id, who.user_id, "user.created", user_id=made.user_id, role=body.role)
    return {"id": made.user_id, "email": made.email, "name": made.name, "role": made.role, "disabled": False}


@api.patch("/users/{user_id}", tags=["account"])
def change_user(user_id: str, body: m.UserChange, who: Me, rt: RT, auth: Auth) -> dict[str, Any]:
    need(who, Scope.ADMIN)
    accounts = Accounts(rt.db)
    accounts.change_user(who.org_id, user_id, role=body.role, disabled=body.disabled)
    if body.password:
        auth.set_password(who.org_id, user_id, body.password, actor=who.user_id)
    rt.audit.record(who.org_id, who.user_id, "user.changed", user_id=user_id, role=body.role, disabled=body.disabled)
    return next(u for u in accounts.users(who.org_id) if u["id"] == user_id)


# --- overview ---------------------------------------------------------------------------------------


@api.get("/overview", tags=["overview"])
def get_overview(who: Me, rt: RT, days: Annotated[int, Query(ge=1, le=365)] = 30) -> dict[str, Any]:
    return overview(rt.db, who.org_id, days=days)


@api.get("/notifications", tags=["overview"])
def get_notifications(who: Me, rt: RT) -> list[dict[str, Any]]:
    return notifications(rt.db, who.org_id)


@api.post("/notifications/read", tags=["overview"], status_code=204)
def read_notifications(who: Me, rt: RT) -> None:
    with rt.db.session() as s:
        s.execute(update(Notification).where(Notification.org_id == who.org_id).values(read=True))


# --- planning and automations -------------------------------------------------------------------------


def planner(request: Request) -> Planner:
    p: Planner = request.app.state.planner
    return p


@api.post("/plan", tags=["automations"])
async def plan(body: m.PlanRequest, who: Me, p: Annotated[Planner, Depends(planner)]) -> Plan:
    """Show what an instruction would do. Nothing is saved and nothing runs."""
    need(who, Scope.AUTOMATION_EDIT)
    return await p.plan(who, body.instruction, files=body.files, project_id=body.project_id, timezone=body.timezone)


@api.post("/automations", tags=["automations"], status_code=201, response_model=m.Automation)
async def create_automation(body: m.NewAutomation, who: Me, orc: Orc, p: Annotated[Planner, Depends(planner)]) -> Any:
    """From an instruction, the automation waits for its plan to be approved. A definition is taken as it is."""
    need(who, Scope.AUTOMATION_EDIT)
    if body.definition is not None:
        plan = None
        if body.instruction:  # a plan the person has changed before saving
            from ..workflows.definition import WorkflowDefinition

            checked = orc._checked(body.definition)
            assert isinstance(checked, WorkflowDefinition)
            plan = (
                await p.describe(
                    who,
                    checked,
                    instruction=body.instruction,
                    defaults=body.default_inputs,
                    by="a person",
                    project_id=body.project_id,
                )
            ).model_dump(mode="json")
        return orc.create(
            who, body.definition, instruction=body.instruction, plan=plan, project_id=body.project_id, default_inputs=body.default_inputs,
            manual_minutes=body.manual_minutes, approved=plan is None,
        )  # fmt: skip
    if not body.instruction:
        raise ValidationFailed("give an instruction or a definition")
    made = await p.plan(who, body.instruction, files=body.files, project_id=body.project_id, timezone=body.timezone)
    return orc.create(
        who, made.definition, instruction=made.instruction, plan=made.model_dump(mode="json"), project_id=body.project_id,
        default_inputs={**made.default_inputs, **body.default_inputs}, manual_minutes=body.manual_minutes if body.manual_minutes is not None else made.manual_minutes, approved=False,
    )  # fmt: skip


@api.get("/automations", tags=["automations"], response_model=list[m.Automation])
def list_automations(who: Me, orc: Orc, archived: bool = False) -> Any:
    return orc.automations(who, include_archived=archived)


@api.get("/automations/{automation_id}", tags=["automations"], response_model=m.Automation)
def get_automation(automation_id: str, who: Me, orc: Orc) -> Any:
    return orc.automation(who, automation_id)


@api.patch("/automations/{automation_id}", tags=["automations"], response_model=m.Automation)
def change_automation(automation_id: str, body: m.AutomationChange, who: Me, orc: Orc) -> Any:
    return orc.update(
        who, automation_id, definition=body.definition, note=body.note, enabled=body.enabled, default_inputs=body.default_inputs,
        manual_minutes=body.manual_minutes, base_version=body.base_version,
    )  # fmt: skip


@api.delete("/automations/{automation_id}", tags=["automations"], status_code=204)
def archive_automation(automation_id: str, who: Me, orc: Orc) -> None:
    """Archives it. Its history stays."""
    orc.archive(who, automation_id)


@api.post("/automations/{automation_id}/plan/approve", tags=["automations"], response_model=m.Automation)
def approve_plan(automation_id: str, who: Me, orc: Orc) -> Any:
    return orc.decide_plan(who, automation_id, approve=True)


@api.post("/automations/{automation_id}/plan/reject", tags=["automations"], response_model=m.Automation)
def reject_plan(automation_id: str, body: m.Reason, who: Me, orc: Orc) -> Any:
    return orc.decide_plan(who, automation_id, approve=False, reason=body.reason)


@api.post("/automations/{automation_id}/run", tags=["automations"], status_code=202, response_model=m.ExecutionDetail)
async def run_automation(automation_id: str, body: m.RunRequest, who: Me, orc: Orc) -> Any:
    return orc.start(who, automation_id, body.inputs, test_mode=body.test_mode)


def _open_runs(orc: Orchestrator, who: Identity, automation_id: str, states: set[ExecutionState]) -> list[str]:
    orc.automation(who, automation_id)
    found = [e["id"] for e in orc.executions(who, automation_id=automation_id, limit=500) if e["state"] in states]
    if not found:
        raise Conflict("this automation has no run for which that is possible")
    return found


_LIVE = {ExecutionState.PENDING, ExecutionState.RUNNING, ExecutionState.WAITING_APPROVAL, ExecutionState.WAITING_INPUT}


@api.post("/automations/{automation_id}/pause", tags=["automations"], response_model=list[m.Execution])
async def pause_automation(automation_id: str, who: Me, orc: Orc) -> Any:
    """Pauses every run of this automation that is under way."""
    return [orc.pause(who, e) for e in _open_runs(orc, who, automation_id, _LIVE)]


@api.post("/automations/{automation_id}/resume", tags=["automations"], response_model=list[m.Execution])
async def resume_automation(automation_id: str, who: Me, orc: Orc) -> Any:
    return [orc.resume(who, e) for e in _open_runs(orc, who, automation_id, {ExecutionState.PAUSED})]


@api.post("/automations/{automation_id}/cancel", tags=["automations"], response_model=list[m.Execution])
async def cancel_automation(automation_id: str, body: m.Reason, who: Me, orc: Orc) -> Any:
    return [
        orc.cancel(who, e, body.reason) for e in _open_runs(orc, who, automation_id, _LIVE | {ExecutionState.PAUSED})
    ]


@api.get("/automations/{automation_id}/versions", tags=["automations"])
def versions(automation_id: str, who: Me, orc: Orc) -> list[dict[str, Any]]:
    return orc.versions(who, automation_id)


@api.post("/automations/{automation_id}/versions/{version}/restore", tags=["automations"], response_model=m.Automation)
def restore_version(automation_id: str, version: int, who: Me, orc: Orc) -> Any:
    return orc.restore(who, automation_id, version)


@api.get("/automations/{automation_id}/webhook", tags=["automations"])
def webhook_address(automation_id: str, request: Request, who: Me, orc: Orc, rt: RT) -> dict[str, str]:
    """The address that starts this automation. Anyone who has it can do so."""
    need(who, Scope.AUTOMATION_EDIT)
    if ((orc.automation(who, automation_id)["trigger"]) or {}).get("kind") != "webhook":
        raise Conflict("this automation is not started by a webhook")
    token = webhook_token(rt.settings.load_master_key(), automation_id)
    return {"url": f"{str(request.base_url).rstrip('/')}/api/v1/hooks/{automation_id}/{token}"}


@public.post("/hooks/{automation_id}/{token}", tags=["automations"], status_code=202)
async def receive_hook(automation_id: str, token: str, request: Request, rt: RT) -> dict[str, str]:
    import hmac

    from ..storage.models import Automation, User

    if not hmac.compare_digest(token, webhook_token(rt.settings.load_master_key(), automation_id)):
        raise NotFound("no such address")
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_HOOK:
            raise ValidationFailed("the message is larger than 1 MB")
    try:
        value = json.loads(body or b"null")
    except ValueError as exc:
        raise ValidationFailed("the message must be JSON") from exc
    with rt.db.session() as s:
        row = s.get(Automation, automation_id)
        owner = s.get(User, row.owner_id) if row else None
    if row is None or owner is None or owner.disabled or (row.trigger or {}).get("kind") != "webhook":
        raise NotFound("no such address")
    who = Identity.for_role(owner.id, owner.org_id, owner.role, owner.name, owner.email)
    run = request.app.state.orc.start(who, automation_id, trigger="webhook", event=webhook_event(value))
    return {"execution_id": run["id"]}


# --- workflows -----------------------------------------------------------------------------------------


@api.get("/workflows/nodes", tags=["workflows"])
def nodes() -> list[dict[str, Any]]:
    return catalogue()


@api.get("/workflows/templates", tags=["workflows"])
def workflow_templates() -> list[dict[str, Any]]:
    return templates.catalogue()


@api.post("/workflows/validate", tags=["workflows"])
def validate_workflow(body: m.WorkflowCheck) -> dict[str, Any]:
    return validate(body.definition).model_dump(mode="json")


@api.post("/workflows/execute", tags=["workflows"], status_code=202, response_model=m.ExecutionDetail)
async def execute_workflow(body: m.WorkflowRun, who: Me, orc: Orc) -> Any:
    """Save a definition and run it at once. The usual checks and approvals apply."""
    made = orc.create(who, body.definition, project_id=body.project_id)
    return orc.start(who, made["id"], body.inputs, test_mode=body.test_mode)


# --- runs ----------------------------------------------------------------------------------------------


@api.get("/executions", tags=["executions"], response_model=list[m.Execution])
def list_executions(
    who: Me, orc: Orc, automation_id: str | None = None, state: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100, offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:  # fmt: skip
    return orc.executions(who, automation_id=automation_id, state=state, limit=limit, offset=offset)


@api.get("/executions/{execution_id}", tags=["executions"], response_model=m.ExecutionDetail)
def get_execution(execution_id: str, who: Me, orc: Orc) -> Any:
    return orc.execution(who, execution_id)


@api.post("/executions/{execution_id}/pause", tags=["executions"], response_model=m.ExecutionDetail)
async def pause(execution_id: str, who: Me, orc: Orc) -> Any:
    return orc.pause(who, execution_id)


@api.post("/executions/{execution_id}/resume", tags=["executions"], response_model=m.ExecutionDetail)
async def resume(execution_id: str, who: Me, orc: Orc) -> Any:
    return orc.resume(who, execution_id)


@api.post("/executions/{execution_id}/cancel", tags=["executions"], response_model=m.ExecutionDetail)
async def cancel(execution_id: str, body: m.Reason, who: Me, orc: Orc) -> Any:
    return orc.cancel(who, execution_id, body.reason)


@api.post("/executions/{execution_id}/rollback", tags=["executions"])
async def roll_back(execution_id: str, who: Me, orc: Orc) -> dict[str, Any]:
    return await orc.roll_back(who, execution_id)


@api.get("/executions/{execution_id}/audit", tags=["executions"])
def execution_audit(execution_id: str, who: Me, orc: Orc, rt: RT) -> list[dict[str, Any]]:
    orc.execution(who, execution_id, steps=False)
    return rt.audit.events(who.org_id, execution_id=execution_id, limit=1000)


@api.get("/executions/{execution_id}/view", tags=["executions"])
async def live_view(execution_id: str, who: Me, orc: Orc, rt: RT) -> Response:
    """What the run's browser shows right now."""
    orc.execution(who, execution_id, steps=False)
    session = rt.browser_sessions.get(execution_id)
    if session is None or session.closed:
        raise NotFound("this run has no browser open in this process")
    return Response(await _shot(session), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


async def _shot(session: BrowserSession) -> bytes:
    data: bytes = await session.page.screenshot(type="jpeg", quality=60, timeout=5000)
    return data


# --- approvals -------------------------------------------------------------------------------------------


@api.get("/approvals", tags=["approvals"], response_model=list[m.Approval])
def list_approvals(who: Me, rt: RT, state: str | None = "pending", execution_id: str | None = None) -> Any:
    return rt.approvals.list(who.org_id, state=state or None, execution_id=execution_id)


@api.get("/approvals/{approval_id}", tags=["approvals"], response_model=m.Approval)
def get_approval(approval_id: str, who: Me, rt: RT) -> Any:
    return rt.approvals.get(who.org_id, approval_id)


def _response(rt: Runtime, who: Identity, approval_id: str, body: m.Decision) -> dict[str, Any]:
    if rt.approvals.get(who.org_id, approval_id)["kind"] == "input":
        return body.answers
    return {"attestations": body.attestations} if body.attestations else {}


@api.post("/approvals/{approval_id}/approve", tags=["approvals"], response_model=m.Approval)
async def approve(approval_id: str, body: m.Decision, who: Me, orc: Orc, rt: RT) -> Any:
    """Approve exactly what the preview shows, or answer the questions of an information request."""
    return orc.decide(
        who, approval_id, approve=True, reason=body.reason, response=_response(rt, who, approval_id, body)
    )


@api.post("/approvals/{approval_id}/reject", tags=["approvals"], response_model=m.Approval)
async def reject(approval_id: str, body: m.Reason, who: Me, orc: Orc) -> Any:
    return orc.decide(who, approval_id, approve=False, reason=body.reason)


# --- forms and documents ------------------------------------------------------------------------------------


async def direct(rt: Runtime, who: Identity, node_type: str, params: dict[str, Any], project_id: str, answers: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """Carry out one reading or preparing block outside a workflow. Anything above Level 2 needs a workflow."""
    node = get_node(node_type)
    if node.level > Level.PREPARE:
        raise ValidationFailed("this can only be done in a workflow")
    need(who, *node.scopes)
    try:
        p = node.params.model_validate(params)
    except ValidationError as exc:
        raise ValidationFailed("; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())) from exc
    workspace = rt.workspace(who.org_id, project_id)
    ident = f"direct-{who.user_id}"
    ctx = StepContext(rt, who, project_id, ident, node_type, workspace, workspace.run_dir(ident), answers=answers or {})
    result = await asyncio.wait_for(node.run(p, ctx), node.timeout or rt.settings.default_step_timeout)
    checks = await node.verify(p, result, ctx)
    rt.audit.record(
        who.org_id,
        who.user_id,
        f"direct.{node_type}",
        level=int(node.level),
        project_id=project_id,
        params=params,
        ok=all(c.ok for c in checks),
    )
    return {**result.output, "checks": [{"description": c.description, "ok": c.ok, "detail": c.detail} for c in checks]}


@api.post("/forms/analyse", tags=["forms"])
async def analyse_form(body: m.AnalyseForm, who: Me, rt: RT) -> dict[str, Any]:
    """Recognise a form's fields, types, rules and conditions."""
    if body.file:
        return await direct(rt, who, "form.analyse", {"file": body.file}, body.project_id)
    if not body.url:
        raise ValidationFailed("give a file or an address")
    from urllib.parse import urlsplit

    host = urlsplit(body.url).hostname or ""
    return await direct(
        rt,
        who,
        "browser.analyse_form",
        {"url": body.url, "allowed_domains": [host], "profile": body.profile},
        body.project_id,
    )


@api.post("/forms/populate", tags=["forms"])
async def populate_form(body: m.PopulateForm, who: Me, rt: RT) -> dict[str, Any]:
    """Prepare a completed copy with the source and confidence of every value. Gaps are reported, never filled in."""
    params = {"form": body.form, "sources": body.sources, "record": body.record, "subject": body.subject, "ask": False}
    return await direct(rt, who, "form.fill", params, body.project_id, body.answers)


@api.post("/documents/extract", tags=["documents"])
async def extract_document(body: m.ExtractDocument, who: Me, rt: RT) -> dict[str, Any]:
    """Classify and read a document, or find the named fields. Invoices are read and checked as invoices."""
    if body.fields:
        return await direct(rt, who, "document.extract", {"file": body.file, "fields": body.fields}, body.project_id)
    read = await direct(rt, who, "document.read", {"file": body.file}, body.project_id)
    if read["type"] in ("invoice", "credit_note"):
        found = await direct(rt, who, "invoice.extract", {"files": [body.file]}, body.project_id)
        read["invoice"] = found["invoices"][0] if found["invoices"] else None
    return read


@api.get("/documents", tags=["documents"])
def list_documents(
    who: Me, rt: RT, kind: str | None = None, limit: Annotated[int, Query(ge=1, le=500)] = 100
) -> list[dict[str, Any]]:
    return documents(rt.db, who.org_id, kind=kind, limit=limit)


# --- files ----------------------------------------------------------------------------------------------------

Project = Annotated[str, Query(pattern=m.PROJECT)]


@api.get("/projects", tags=["files"])
def projects(who: Me, rt: RT) -> list[str]:
    base = rt.settings.workspaces_dir / safe_filename(who.org_id)
    return sorted({"default", *(p.name for p in base.iterdir() if p.is_dir())} if base.exists() else {"default"})


@api.get("/files", tags=["files"])
def list_files(who: Me, rt: RT, path: str = "files", project_id: Project = "default") -> dict[str, Any]:
    need(who, Scope.FILES_READ)
    w = rt.workspace(who.org_id, project_id)
    folder = w.resolve(path)
    if not folder.is_dir():
        raise ValidationFailed("this is a file, not a folder")
    entries = []
    for f in sorted(folder.iterdir(), key=lambda f: (f.is_file(), f.name.lower())):
        if f.name.startswith(".") or f.is_symlink():
            continue
        st = f.stat()
        entries.append(
            {
                "name": f.name,
                "path": w.relative(f),
                "folder": f.is_dir(),
                "size": st.st_size if f.is_file() else None,
                "modified": st.st_mtime,
            }
        )
    return {"path": w.relative(folder), "entries": entries}


@api.post("/files", tags=["files"], status_code=201)
async def upload(
    who: Me, rt: RT, files: Annotated[list[UploadFile], File()], folder: Annotated[str, Form()] = "", project_id: Annotated[str, Form(pattern=m.PROJECT)] = "default",
) -> dict[str, list[str]]:  # fmt: skip
    """Add files to the workspace. A file of the same name is kept; the new one gets a number."""
    need(who, Scope.FILES_WRITE)
    w = rt.workspace(who.org_id, project_id)
    target = w.resolve(folder or ".", must_exist=False)
    if not (target == w.files or w.files in target.parents):
        raise ValidationFailed("files can only be added under 'files'")
    saved = []
    with tempfile.TemporaryDirectory(prefix="genii-upload-") as tmp:
        for f in files:
            path = Path(tmp) / safe_filename(f.filename or "file")
            size = 0
            with path.open("wb") as out:
                while chunk := await f.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        raise ValidationFailed(f"{f.filename} is larger than {MAX_UPLOAD // 2**20} MB")
                    out.write(chunk)
            saved.append(w.relative(await asyncio.to_thread(w.import_file, path, w.relative(target))))
    rt.audit.record(who.org_id, who.user_id, "files.added", project_id=project_id, files=saved)
    return {"files": saved}


@api.delete("/files", tags=["files"], status_code=204)
def delete_file(who: Me, rt: RT, path: str, project_id: Project = "default") -> None:
    """Remove a file or folder that was added. Run records are only removed by retention."""
    need(who, Scope.FILES_WRITE)
    w = rt.workspace(who.org_id, project_id)
    target = w.resolve(path)
    if w.files not in target.parents:
        raise ValidationFailed("only files under 'files' can be removed")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    rt.audit.record(who.org_id, who.user_id, "files.removed", project_id=project_id, path=path)


@api.get("/files/content", tags=["files"])
def file_content(who: Me, rt: RT, path: str, project_id: Project = "default", inline: bool = False) -> FileResponse:
    need(who, Scope.FILES_READ)
    target = rt.workspace(who.org_id, project_id).resolve(path)
    if not target.is_file():
        raise NotFound("no such file")
    kind = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
    show = inline and kind in INLINE
    return FileResponse(
        target, media_type=kind if show else "application/octet-stream", filename=target.name, content_disposition_type="inline" if show else "attachment",
        headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox", "Cache-Control": "private, no-store"},
    )  # fmt: skip


# --- connections ------------------------------------------------------------------------------------------------


@api.get("/connectors", tags=["connectors"])
def list_connectors(who: Me, rt: RT) -> list[dict[str, Any]]:
    return rt.connectors.list(who.org_id)


@api.get("/connectors/kinds", tags=["connectors"])
def connector_kinds(rt: RT) -> list[dict[str, Any]]:
    """What can be connected, with operations, permissions, authentication, limits, and whether it has been tested."""
    return rt.connectors.manifests()


@api.post("/connectors", tags=["connectors"], status_code=201)
async def add_connector(body: m.NewConnector, who: Me, rt: RT) -> dict[str, Any]:
    """Save a connection and try it. Its status says what happened."""
    need(who, Scope.ADMIN)
    rt.connectors.add(who.org_id, who.user_id, body.name, body.kind, body.config)
    return await rt.connectors.check(who.org_id, who.user_id, body.name)


@api.post("/connectors/{name}/check", tags=["connectors"])
async def check_connector(name: str, who: Me, rt: RT) -> dict[str, Any]:
    need(who, Scope.CONNECTOR_READ)
    return await rt.connectors.check(who.org_id, who.user_id, name)


@api.delete("/connectors/{name}", tags=["connectors"], status_code=204)
def remove_connector(name: str, who: Me, rt: RT) -> None:
    need(who, Scope.ADMIN)
    rt.connectors.remove(who.org_id, who.user_id, name)


@api.get("/secrets", tags=["connectors"])
def list_secrets(who: Me, rt: RT) -> list[dict[str, Any]]:
    """Names only. A stored value is never shown again."""
    need(who, Scope.ADMIN)
    return rt.secrets.names(who.org_id)


@api.post("/secrets", tags=["connectors"], status_code=204)
def save_secret(body: m.NewSecret, who: Me, rt: RT) -> None:
    need(who, Scope.ADMIN)
    rt.secrets.put(who.org_id, body.name, body.value, who.user_id)
    rt.audit.record(who.org_id, who.user_id, "secret.saved", name=body.name)


@api.delete("/secrets/{name}", tags=["connectors"], status_code=204)
def delete_secret(name: str, who: Me, rt: RT) -> None:
    need(who, Scope.ADMIN)
    rt.secrets.delete(who.org_id, name)
    rt.audit.record(who.org_id, who.user_id, "secret.deleted", name=name)


# --- browser and desktop ------------------------------------------------------------------------------------------


@api.get("/browser/profiles", tags=["browser"])
def browser_profiles(who: Me, rt: RT) -> list[dict[str, Any]]:
    return rt.browsers.profiles(who.org_id)


@api.post("/browser/profiles", tags=["browser"], status_code=201)
def save_profile(body: m.NewProfile, who: Me, rt: RT) -> dict[str, Any]:
    need(who, Scope.BROWSER, Scope.AUTOMATION_EDIT)
    made = rt.browsers.save_profile(who.org_id, body.name, body.allowed_domains, body.persist_session, who.user_id)
    rt.audit.record(
        who.org_id, who.user_id, "browser.profile_saved", name=body.name, allowed_domains=body.allowed_domains
    )
    return made


@api.delete("/browser/profiles/{name}", tags=["browser"], status_code=204)
def delete_profile(name: str, who: Me, rt: RT) -> None:
    need(who, Scope.BROWSER, Scope.AUTOMATION_EDIT)
    rt.browsers.delete_profile(who.org_id, name)
    rt.audit.record(who.org_id, who.user_id, "browser.profile_deleted", name=name)


@api.get("/browser/sessions", tags=["browser"])
def browser_sessions(who: Me, rt: RT, orc: Orc) -> list[dict[str, Any]]:
    """Browsers open now, in this process, for this organisation's runs."""
    out = []
    with rt.db.session() as s:
        mine = set(
            s.scalars(
                select(ExecutionRow.id).where(
                    ExecutionRow.org_id == who.org_id, ExecutionRow.id.in_(list(rt.browser_sessions))
                )
            )
        )
    for ident, session in list(rt.browser_sessions.items()):
        if ident in mine and not session.closed:
            run = orc.execution(who, ident, steps=False)
            out.append(
                {
                    "execution_id": ident,
                    "automation": run["automation"],
                    "url": session.page.url,
                    "profile": session.profile,
                }
            )
    return out


@api.post("/browser/sessions/{execution_id}/terminate", tags=["browser"], status_code=204)
async def terminate_session(execution_id: str, who: Me, rt: RT, orc: Orc) -> None:
    need(who, Scope.BROWSER, Scope.AUTOMATION_RUN)
    orc.execution(who, execution_id, steps=False)
    session = rt.browser_sessions.get(execution_id)
    if session is None:
        raise NotFound("this run has no browser open in this process")
    rt.audit.record(who.org_id, who.user_id, "browser.terminated", execution_id=execution_id)
    await session.close()


# --- processes ------------------------------------------------------------------------------------------------------


def intelligence(request: Request) -> ProcessIntelligence:
    p: ProcessIntelligence = request.app.state.process
    return p


Process = Annotated[ProcessIntelligence, Depends(intelligence)]


@api.get("/process", tags=["process"])
async def process_analysis(who: Me, p: Process, days: Annotated[int, Query(ge=1, le=3650)] = 180) -> dict[str, Any]:
    return await p.analyse(who, days=days)


@api.post("/process/log", tags=["process"])
async def analyse_log(who: Me, p: Process, file: Annotated[UploadFile, File()]) -> dict[str, Any]:
    """Analyse a task history handed over as CSV. The history itself is not stored."""
    need(who, Scope.AUTOMATION_EDIT)
    data = await file.read(MAX_HOOK * 10 + 1)
    if len(data) > MAX_HOOK * 10:
        raise ValidationFailed("the file is larger than 10 MB")
    try:
        log = read_log(data.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ValidationFailed("the file must be a CSV file in UTF-8") from exc
    return await p.analyse(who, log=log)


@api.get("/process/consents", tags=["process"])
def consents(who: Me, p: Process) -> list[dict[str, Any]]:
    return p.observer.consents(who)


@api.post("/process/consents", tags=["process"], status_code=201)
def give_consent(body: m.Consent, who: Me, p: Process) -> dict[str, Any]:
    """Agree to have your own activity recorded. Nobody can agree for someone else."""
    return p.observer.consent(who, purpose=body.purpose, applications=body.applications, days=body.days)


@api.delete("/process/consents/{consent_id}", tags=["process"])
def revoke_consent(consent_id: str, who: Me, p: Process, keep_events: bool = False) -> dict[str, int]:
    return {"events_deleted": p.observer.revoke(who, consent_id, delete_events=not keep_events)}


@api.post("/process/events", tags=["process"], status_code=201)
def record_events(body: m.Activities, who: Me, p: Process) -> dict[str, int]:
    return {"recorded": p.observer.record(who, body.events)}


@api.post("/process/recommendations/{recommendation_id}/accept", tags=["process"], status_code=201)
async def accept_recommendation(recommendation_id: str, body: m.Accept, who: Me, p: Process) -> dict[str, Any]:
    need(who, Scope.AUTOMATION_EDIT)
    return await p.accept(who, await p.find(who, recommendation_id), timezone=body.timezone)


@api.post("/process/recommendations/{recommendation_id}/dismiss", tags=["process"], status_code=204)
def dismiss_recommendation(recommendation_id: str, who: Me, p: Process) -> None:
    need(who, Scope.AUTOMATION_EDIT)
    p.dismiss(who, recommendation_id)


# --- memory, audit, settings -------------------------------------------------------------------------------------------


@api.get("/memory", tags=["memory"])
def list_memory(
    who: Me, rt: RT, kind: str | None = None, project_id: str | None = None, q: str = ""
) -> list[dict[str, Any]]:
    return rt.memory.list(who, kind=kind, project_id=project_id, text=q)


@api.patch("/memory/{memory_id}", tags=["memory"])
def correct_memory(memory_id: str, body: m.MemoryChange, who: Me, rt: RT) -> dict[str, Any]:
    return rt.memory.correct(who, memory_id, body.value)


@api.delete("/memory/{memory_id}", tags=["memory"], status_code=204)
def forget(memory_id: str, who: Me, rt: RT) -> None:
    rt.memory.forget(who, memory_id)


@api.get("/audit", tags=["audit"])
def audit(
    who: Me, rt: RT, limit: Annotated[int, Query(ge=1, le=1000)] = 200, before: int | None = None
) -> list[dict[str, Any]]:
    need(who, Scope.APPROVE)
    names = {u["id"]: u["name"] for u in Accounts(rt.db).users(who.org_id)}
    return [
        {**e, "actor_name": names.get(e["actor"], e["actor"])}
        for e in rt.audit.events(who.org_id, limit=limit, before=before)
    ]


@api.get("/audit/verify", tags=["audit"])
def verify_audit(who: Me, rt: RT) -> dict[str, Any]:
    """Recompute the chain of the audit trail."""
    need(who, Scope.APPROVE)
    return rt.audit.verify(who.org_id)


@api.get("/system", tags=["system"])
async def system(who: Me, rt: RT) -> dict[str, Any]:
    """What this installation can do and how it is set up. No secrets."""
    s = rt.settings
    desktop, why = availability(s)
    return {
        "environment": s.env, "database": "SQLite" if rt.db.is_sqlite else rt.db.engine.dialect.name, "queue": s.queue_backend,
        "language_model": rt.router.status(), "subsystems": await rt.genii.statuses(),
        "browser": {"engine": s.browser_engine, "headless": s.browser_headless, "sessions": s.browser_max_sessions},
        "desktop": {"available": desktop, "detail": why, "applications": s.desktop_allowed_apps, "host_display": s.desktop_allow_host_display},
        "ocr": ocr_available(), "libreoffice": soffice() is not None, "allowed_private_hosts": s.allowed_private_hosts,
        "policy": {
            "approve_level3": s.approve_level3, "require_second_person": s.require_second_person, "approval_ttl_hours": s.approval_ttl_hours,
            "retention_days": s.retention_days, "session_hours": s.session_hours, "auto_accept_confidence": s.auto_accept_confidence, "review_confidence": s.review_confidence,
        },
        "roles": {r: sorted(v) for r, v in ROLE_SCOPES.items()}, "time": utcnow().isoformat(),
    }  # fmt: skip


# --- live updates ---------------------------------------------------------------------------------------------------------


@public.websocket("/events")
async def events(socket: WebSocket) -> None:
    """Everything that happens in the caller's organisation, as it happens."""
    token, cookie = token_from(socket)
    try:
        if not token or (cookie and not same_origin(socket)):
            raise Unauthenticated("sign in to continue")
        who = await asyncio.to_thread(socket.app.state.auth.identify, token)
    except GeniiError:
        await socket.close(code=4401)
        return
    await socket.accept()

    async with anyio.create_task_group() as group:

        async def until_closed() -> None:
            with contextlib.suppress(WebSocketDisconnect):
                while True:
                    await socket.receive_text()
            group.cancel_scope.cancel()

        group.start_soon(until_closed)
        try:
            async with socket.app.state.rt.events.subscribe(who.org_id) as queue:
                await socket.send_json({"type": "ready"})
                while True:
                    try:
                        event = await asyncio.wait_for(queue.get(), 25)
                    except TimeoutError:
                        await asyncio.to_thread(
                            socket.app.state.auth.identify, token
                        )  # an ended session ends the stream
                        event = {"type": "ping"}
                    await socket.send_text(json.dumps(event, default=str))
        except Unauthenticated:
            await socket.close(code=4401)
        except WebSocketDisconnect:
            pass
        group.cancel_scope.cancel()
