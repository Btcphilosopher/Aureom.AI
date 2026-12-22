"""Any JSON API, described operation by operation. CRM, ERP, accounting and HR systems connect this way."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from typing import Any, Literal
from urllib.parse import quote

from pydantic import Field

from ..core.errors import ValidationFailed
from ..security.permissions import Level
from .base import AnyParams, CallContext, Connector, Model, OperationSpec
from .http import HttpClient, HttpConfig

_FLOOR = {"GET": Level.READ, "POST": Level.MODIFY, "PUT": Level.MODIFY, "PATCH": Level.MODIFY, "DELETE": Level.COMMIT}


class RestField(Model):
    """A value an operation accepts, described so that a record can be mapped to it and checked."""

    name: str
    label: str = ""
    type: Literal["text", "email", "phone", "date", "number", "integer", "currency", "url", "country"] = "text"
    required: bool = False


class RestOperation(Model):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"]
    path: str = Field(description="Path with {placeholders} filled from the parameters")
    description: str = ""
    #: May raise the level above the minimum for the method, never lower it.
    level: int | None = Field(None, ge=1, le=4)
    required: list[str] = Field(default_factory=list)
    fields: list[RestField] = Field(default_factory=list, description="The values this operation accepts")
    key: list[str] = Field(default_factory=list, description="Fields that identify the record, to prevent duplicates")
    undo: str = Field("", description="Operation that reverses this one, called with fields of its response")


class RestConfig(HttpConfig):
    category: str = "API"
    operations: dict[str, RestOperation] = Field(default_factory=dict)
    check: str = Field("", description="A GET operation used to test the connection")


class RestConnector(Connector):
    kind, title, category = "rest", "REST API", "API"
    auth = "Bearer token, API key, basic or OAuth 2.0"
    config = RestConfig
    rate = (120, 60.0)
    transport: Any = None

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.http = HttpClient(
            self.cfg.base_url, self.cfg.auth, self.settings.allowed_private_hosts, self.limit, transport=self.transport
        )

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return []

    def shown(self, op: OperationSpec, params: dict[str, Any]) -> dict[str, Any]:
        order = [f.name for f in self.cfg.operations[op.name].fields]
        return {k: params[k] for k in [*(n for n in order if n in params), *(n for n in params if n not in order)]}

    def operations(self) -> dict[str, OperationSpec]:
        out = {}
        for name, o in self.cfg.operations.items():
            level = Level(max(o.level or 1, _FLOOR[o.method]))
            out[name] = OperationSpec(
                name, level, o.description or f"{o.method} {o.path}", AnyParams, idempotent=o.method in ("GET", "PUT", "PATCH", "DELETE"),
                key=tuple(o.key), undo=o.undo,
            )  # fmt: skip
        return out

    async def check(self) -> str:
        if not self.cfg.check:
            raise ValidationFailed("name a read operation under 'check' to test this connection")
        spec = self.operation(self.cfg.check)
        if spec.level != Level.READ:
            raise ValidationFailed("the connection test must be a read operation")
        await self.call(self.cfg.check, {}, None)  # type: ignore[arg-type]
        return f"'{self.cfg.check}' answered"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        o: RestOperation = self.cfg.operations[self.operation(operation).name]
        needed = {*o.required, *(f.name for f in o.fields if f.required)}
        missing = [k for k in sorted(needed) if params.get(k) in (None, "")]
        if missing:
            raise ValidationFailed(f"'{operation}' needs {', '.join(missing)}")
        rest = dict(params)
        path = re.sub(r"\{(\w+)\}", lambda m: quote(str(_take(rest, m[1], operation)), safe=""), o.path)
        r = await self.http.request(o.method, path, params=rest if o.method == "GET" else None, json=rest if o.method not in ("GET", "DELETE") else None)  # fmt: skip
        body = r.json() if "json" in r.headers.get("content-type", "") else {"text": r.text[:20_000]}
        return body if isinstance(body, dict) else {"items": body}

    async def close(self) -> None:
        await self.http.close()


def _take(params: dict[str, Any], name: str, operation: str) -> Any:
    value = params.pop(name, None)
    if value in (None, ""):
        raise ValidationFailed(f"'{operation}' needs '{name}'")
    return value


class WebhookConfig(HttpConfig):
    signing_secret: str = Field("", description="Signs the body with HMAC-SHA256 in the X-Genii-Signature header")


class WebhookPayload(Model):
    event: str
    data: dict[str, Any] = Field(default_factory=dict)


class WebhookConnector(Connector):
    kind, title, category = "webhook", "Outgoing webhook", "API"
    auth = "HMAC signature, and optionally a bearer token or API key"
    config = WebhookConfig
    tested = "Tested against a local receiver."

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.http = HttpClient(self.cfg.base_url, self.cfg.auth, self.settings.allowed_private_hosts, self.limit)

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return [
            OperationSpec(
                "post", Level.COMMIT, "Send an event to the configured address", WebhookPayload, idempotent=False
            )
        ]

    async def check(self) -> str:
        self.http.guard.check(self.cfg.base_url)
        return "the address is allowed; nothing was sent"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        self.operation(operation)
        body = json.dumps(params, sort_keys=True, default=str).encode()
        headers = {"Content-Type": "application/json"}
        if self.cfg.signing_secret:
            headers["X-Genii-Signature"] = (
                "sha256=" + hmac.new(self.cfg.signing_secret.encode(), body, hashlib.sha256).hexdigest()
            )
        r = await self.http.request("POST", self.cfg.base_url, content=body, headers=headers)
        return {"status": r.status_code}

    async def close(self) -> None:
        await self.http.close()
