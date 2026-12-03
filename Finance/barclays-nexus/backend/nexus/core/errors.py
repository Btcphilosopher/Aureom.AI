"""Domain errors and their RFC 7807 (application/problem+json) representation.

Services raise these; the API layer turns them into problem documents with a stable ``code`` that clients
can branch on. Unexpected exceptions become a 500 without leaking internals.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

log = logging.getLogger("nexus.errors")


class NexusError(Exception):
    status = 400
    code = "BAD_REQUEST"
    title = "Bad request"

    def __init__(self, detail: str, *, code: str | None = None, extra: dict[str, Any] | None = None):
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code
        self.extra = extra or {}


class ValidationFailed(NexusError):
    status, code, title = 422, "VALIDATION_FAILED", "Validation failed"


class NotFound(NexusError):
    status, code, title = 404, "NOT_FOUND", "Not found"


class Unauthenticated(NexusError):
    status, code, title = 401, "UNAUTHENTICATED", "Authentication required"


class Forbidden(NexusError):
    status, code, title = 403, "FORBIDDEN", "Not permitted"


class Conflict(NexusError):
    status, code, title = 409, "CONFLICT", "Conflict"


class GuardFailed(NexusError):
    """A lifecycle transition was refused by one or more business guards."""

    status, code, title = 409, "GUARD_FAILED", "Transition blocked"


class SegregationOfDuties(NexusError):
    status, code, title = 403, "SEGREGATION_OF_DUTIES", "Segregation of duties"


def _problem(request: Request, status: int, code: str, title: str, detail: str, **extra: Any) -> JSONResponse:
    body = {
        "type": f"https://nexus.example/problems/{code.lower().replace('_', '-')}",
        "title": title,
        "status": status,
        "code": code,
        "detail": detail,
        "instance": request.url.path,
        "request_id": getattr(request.state, "request_id", None),
        **extra,
    }
    return JSONResponse(body, status_code=status, media_type="application/problem+json")


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(NexusError)
    async def _nexus(request: Request, exc: NexusError) -> JSONResponse:
        return _problem(request, exc.status, exc.code, exc.title, exc.detail, **exc.extra)

    @app.exception_handler(RequestValidationError)
    async def _validation(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg"), "type": e.get("type")} for e in exc.errors()
        ]
        return _problem(request, 422, "VALIDATION_FAILED", "Validation failed", "Request is invalid", errors=errors)

    @app.exception_handler(StarletteHTTPException)
    async def _http(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "NOT_FOUND", 405: "METHOD_NOT_ALLOWED"}.get(exc.status_code, "HTTP_ERROR")
        return _problem(request, exc.status_code, code, str(exc.detail), str(exc.detail))

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        log.exception("Unhandled error", extra={"request_id": getattr(request.state, "request_id", None)})
        return _problem(request, 500, "INTERNAL_ERROR", "Internal error", "An unexpected error occurred")
