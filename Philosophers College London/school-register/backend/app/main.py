from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api import academic, admin, admissions, attendance, auth, movement, people, records, register, structure, students
from app.core.config import get_settings
from app.core.db import engine

settings = get_settings()
if problems := settings.production_problems():
    raise RuntimeError("Refusing to start in production: " + "; ".join(problems))

DESCRIPTION = """
**PHILOSOPHER'S COLLEGE LONDON — SCHOOL REGISTER**

Universal school register, permanent Child ID and longitudinal educational record API.

*One Child ID. Every Academic Year. Every School. One Continuous Educational Record.*

All endpoints except `/api/health` and `/api/auth/login` require a bearer token. Access is
role-based and scoped to institutions; every significant action is written to a tamper-evident
audit log. No child data is exposed publicly.
"""

app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=DESCRIPTION,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
    openapi_url="/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Robots-Tag"] = "noindex, nofollow, noarchive"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if request.url.path.startswith("/api/") and not request.url.path.startswith("/api/docs"):
        response.headers.setdefault("Cache-Control", "no-store")
    if settings.environment == "production":
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


@app.exception_handler(IntegrityError)
async def integrity_error(request: Request, exc: IntegrityError):
    # Constraint violations are surfaced as 409 without leaking SQL.
    constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
    return JSONResponse(status_code=409, content={"detail": "The change conflicts with existing records"
                                                  + (f" ({constraint})" if constraint else "")})


for r in (auth, students, register, admissions, structure, attendance, academic, people, movement, records, admin):
    app.include_router(r.router, prefix="/api")


@app.get("/api/health", tags=["System"])
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "service": "school-register", "demo_mode": settings.demo_mode}


@app.get("/robots.txt", include_in_schema=False)
def robots():
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse("User-agent: *\nDisallow: /\n")
