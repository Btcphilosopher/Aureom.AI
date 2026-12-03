"""Application configuration.

All settings come from environment variables prefixed ``NEXUS_`` (12-factor). Outside development and
test, startup refuses insecure combinations so a misconfigured deployment fails loudly instead of
running with development defaults.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

Environment = Literal["development", "test", "staging", "production"]

DEV_SECRET = "dev-only-insecure-secret-change-me-0000000000000000"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NEXUS_", env_file=".env", extra="ignore")

    environment: Environment = "development"
    app_name: str = "Barclays Nexus"
    version: str = "0.1.0"

    database_url: str = "postgresql+psycopg://nexus:nexus_dev_only@localhost:5432/nexus"
    db_pool_size: int = 10
    db_echo: bool = False

    # Secret used to derive the key that encrypts sensitive fields at rest (e.g. MFA secrets).
    secret_key: str = DEV_SECRET

    # Sessions
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    session_cookie_name: str = "nexus_session"
    csrf_cookie_name: str = "nexus_csrf"
    csrf_header_name: str = "X-Nexus-CSRF"
    cookie_secure: bool = False

    # Login protection
    max_failed_logins: int = 5
    lockout_minutes: int = 15

    # MFA: when true, users without enrolled MFA can only reach the enrolment endpoints.
    mfa_enforced: bool = False
    mfa_issuer: str = "Barclays Nexus"

    # Browser origins allowed to call the API / open WebSockets.
    # Comma-separated in the environment (NoDecode stops pydantic-settings expecting JSON); a JSON list also works.
    allowed_origins: Annotated[list[str], NoDecode] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # Only enable behind a trusted reverse proxy that sets X-Forwarded-For.
    trust_forwarded_for: bool = False

    # Data mode shown in the UI and API. Only SYNTHETIC is supported until real feeds are integrated.
    data_mode: Literal["SYNTHETIC"] = "SYNTHETIC"

    # Background outbox dispatcher
    outbox_poll_seconds: float = 1.0
    run_background_tasks: bool = True

    # Approvals pending longer than this are flagged as overdue on the dashboard.
    approval_sla_hours: int = 24

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            text = v.strip()
            if text.startswith("["):
                return json.loads(text)
            return [o.strip() for o in text.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _guard_non_dev(self) -> "Settings":
        if self.environment in ("staging", "production"):
            problems = []
            if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
                problems.append("NEXUS_SECRET_KEY must be set to a unique value of at least 32 characters")
            if not self.cookie_secure:
                problems.append("NEXUS_COOKIE_SECURE must be true")
            if "nexus_dev_only" in self.database_url:
                problems.append("NEXUS_DATABASE_URL uses the development password")
            if problems:
                raise ValueError(f"Insecure configuration for {self.environment}: " + "; ".join(problems))
        return self

    @property
    def is_dev_like(self) -> bool:
        return self.environment in ("development", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
