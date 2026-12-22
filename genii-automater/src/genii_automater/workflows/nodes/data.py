"""Databases, APIs and connected applications."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

from pydantic import Field, field_validator
from sqlalchemy import select

from ...connectors.base import CallContext, Connector, OperationSpec, validated
from ...connectors.databases import statement_level
from ...connectors.http import Auth, HttpClient
from ...core.errors import PermissionDenied, ValidationFailed
from ...security.permissions import Level, Operation, Scope
from ...storage.models import CommitLedger
from .base import Check, Node, NodeResult, Params, StepContext, register


class ConnectorParams(Params):
    connector: str
    operation: str
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("params")
    @classmethod
    def _only_known(cls, value: dict[str, Any]) -> dict[str, Any]:
        """A value nobody supplied is left out. Sending it as empty would wipe what the application holds."""
        return {k: v for k, v in value.items() if v is not None}


class _ConnectorNode(Node[ConnectorParams]):
    """The connector's own manifest decides how consequential an operation is. A block only sets the most it allows."""

    category = "Applications"
    application = "Connected application"
    params = ConnectorParams
    outputs = {"result": "What the application answered"}

    def _find(self, p: ConnectorParams, ctx: StepContext) -> tuple[Connector, OperationSpec]:
        c = ctx.runtime.connectors.get(ctx.org_id, p.connector)
        return c, c.operation(p.operation)

    def operation(self, p: ConnectorParams, ctx: StepContext) -> Operation:
        c, spec = self._find(p, ctx)
        if spec.level > self.level:
            raise PermissionDenied(
                f"'{p.operation}' on '{p.connector}' is level {int(spec.level)} ({spec.level.label}); this block allows level {int(self.level)}"
            )  # fmt: skip
        level = max(spec.level, Level.MODIFY) if self.level >= Level.MODIFY else spec.level
        return Operation(
            f"{p.connector}.{p.operation}",
            level,
            spec.required_scopes(),
            spec.description,
            c.name,
            spec.idempotent,
            bool(spec.undo),
        )

    async def preview(self, p: ConnectorParams, ctx: StepContext) -> dict[str, Any]:
        c, spec = self._find(p, ctx)
        validated(spec, p.params)
        return {
            "connector": c.name,
            "operation": spec.name,
            "description": spec.description,
            "values": c.shown(spec, p.params),
        }

    def commit_key(self, p: ConnectorParams, ctx: StepContext) -> str | None:
        c, spec = self._find(p, ctx)
        return c.commit_key(spec, p.params)

    async def run(self, p: ConnectorParams, ctx: StepContext) -> NodeResult:
        c, spec = self._find(p, ctx)
        validated(spec, p.params)
        out = await c.call(p.operation, p.params, call_context(ctx))
        back = c.undo_params(spec, p.params, out) if spec.undo else None
        undo = None if back is None else {"connector": p.connector, "operation": spec.undo, "params": back}
        return NodeResult({"result": out, **{k: v for k, v in out.items() if k != "result"}}, undo=undo)

    async def undo(self, undo: dict[str, Any], ctx: StepContext) -> str:
        c = ctx.runtime.connectors.get(ctx.org_id, undo["connector"])
        spec = c.operation(undo["operation"])
        if not ctx.identity.has(*spec.required_scopes()):
            raise PermissionDenied(f"reversing this needs permission for '{spec.name}'")
        await c.call(spec.name, undo["params"], call_context(ctx))
        return f"'{spec.name}' was run on {c.name}"


def call_context(ctx: StepContext) -> CallContext:
    return CallContext(ctx.workspace, ctx.outdir, ctx.execution_id)


@register
class ConnectorRead(_ConnectorNode):
    type, title = "connector.read", "Read from an application"
    description = "Runs a read-only operation of a connected application"
    level, scopes = Level.PREPARE, (Scope.CONNECTOR_READ,)


@register
class ConnectorWrite(_ConnectorNode):
    type, title = "connector.write", "Update an application"
    description = "Creates or changes a record in a connected application, after approval"
    level, scopes, idempotent = Level.MODIFY, (Scope.CONNECTOR_WRITE,), False


@register
class ConnectorCommit(_ConnectorNode):
    type, title = "connector.commit", "Commit in an application"
    description = "Runs an operation that cannot be undone or that others will see, always after approval"
    level, scopes, idempotent = Level.COMMIT, (Scope.CONNECTOR_COMMIT,), False


class NewOnlyParams(Params):
    connector: str
    operation: str
    items: list[dict[str, Any]] = Field(description="Records about to be entered")


@register
class NewOnly(Node[NewOnlyParams]):
    type, title, category = "connector.new", "Leave out what is already entered", "Applications"
    description = "Splits records into those still to be entered in an application and those an earlier run entered"
    application, scopes = "GENII", (Scope.CONNECTOR_READ,)
    params = NewOnlyParams
    outputs = {"items": "Still to be entered", "count": "How many", "done": "Entered by an earlier run"}
    typical_seconds = 0.2

    async def run(self, p: NewOnlyParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.get(ctx.org_id, p.connector)
        spec = c.operation(p.operation)
        keys = [c.commit_key(spec, {k: v for k, v in item.items() if v is not None}) for item in p.items]
        names = [k and f"{p.connector}.{p.operation}:{k}"[:300] for k in keys]
        with ctx.runtime.db.session() as s:
            earlier = set(
                s.scalars(
                    select(CommitLedger.key).where(
                        CommitLedger.org_id == ctx.org_id,
                        CommitLedger.state == "done",
                        CommitLedger.execution_id != ctx.execution_id,
                        CommitLedger.key.in_([n for n in names if n]),
                    )
                )
            )
        done = [n in earlier for n in names]
        new = [item for item, d in zip(p.items, done, strict=True) if not d]
        return NodeResult(
            {"items": new, "count": len(new), "done": [i for i, d in zip(p.items, done, strict=True) if d]}
        )


class QueryParams(Params):
    connector: str
    sql: str = Field(description="One statement, with :name in place of values")
    values: dict[str, Any] = Field(default_factory=dict)


@register
class DatabaseQuery(Node[QueryParams]):
    type, title, category = "db.query", "Database query", "Data"
    description = "Reads rows from a connected database. Values are always passed separately from the statement"
    application, scopes = "Database", (Scope.DATA_READ,)
    params = QueryParams
    outputs = {"rows": "Records", "row_count": "How many"}

    async def run(self, p: QueryParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.get(ctx.org_id, p.connector)
        return NodeResult(await c.call("query", {"sql": p.sql, "values": p.values}, call_context(ctx)))


@register
class DatabaseExecute(Node[QueryParams]):
    type, title, category = "db.execute", "Database update", "Data"
    description = (
        "Inserts rows or updates matching rows, after approval. Deleting or restructuring counts as a commitment"
    )
    application, level, scopes, idempotent = "Database", Level.MODIFY, (Scope.DATA_WRITE,), False
    params = QueryParams
    outputs = {"row_count": "Rows changed"}

    def operation(self, p: QueryParams, ctx: StepContext) -> Operation:
        level = max(statement_level(p.sql), Level.MODIFY)
        scopes = (Scope.DATA_WRITE, Scope.CONNECTOR_COMMIT) if level == Level.COMMIT else (Scope.DATA_WRITE,)
        return Operation(f"{p.connector}.execute", level, scopes, self.title, p.connector, False)

    async def run(self, p: QueryParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.get(ctx.org_id, p.connector)
        name = "execute_destructive" if statement_level(p.sql) == Level.COMMIT else "execute"
        return NodeResult(await c.call(name, {"sql": p.sql, "values": p.values}, call_context(ctx)))


class RequestParams(Params):
    url: str
    query: dict[str, Any] = Field(default_factory=dict)
    allowed_domains: list[str] = Field(default_factory=list)


@register
class ApiRequest(Node[RequestParams]):
    type, title, category = "api.request", "API request", "Data"
    description = "Reads JSON or text from a public address. Changing data goes through a connector, which declares what it can do"
    application, scopes = "Web API", (Scope.CONNECTOR_READ,)
    params = RequestParams
    outputs = {"json": "Parsed answer", "text": "Text", "status": "Status code"}

    async def run(self, p: RequestParams, ctx: StepContext) -> NodeResult:
        host = urlsplit(p.url).hostname or ""
        if p.allowed_domains and host not in p.allowed_domains:
            raise PermissionDenied(f"'{host}' is not one of the domains this step may use")
        client = HttpClient(p.url, Auth(), ctx.runtime.settings.allowed_private_hosts, ctx.runtime.web_limit)
        try:
            r = await client.request("GET", p.url, params=p.query or None)
        finally:
            await client.close()
        if len(r.content) > 5_000_000:
            raise ValidationFailed("the answer is larger than 5 MB")
        try:
            body = r.json()
        except json.JSONDecodeError:
            body = None
        return NodeResult({"json": body, "text": r.text[:100_000] if body is None else "", "status": r.status_code})

    async def verify(self, p: RequestParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [Check("the address answered", result.output["status"] < 300)]
