"""Runtime configuration, read from the environment (prefix ``GENII_ENERGY_``) or a ``.env`` file."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GENII_ENERGY_", env_file=".env", extra="ignore", use_attribute_docstrings=True)

    env: Literal["local", "production"] = "local"
    """production: a secret key is required and cookies are sent over HTTPS only."""
    home: Path = Path(".genii-energy")
    """Database file, encryption key and reports of a local installation."""
    host: str = "127.0.0.1"
    """Address the server listens on. 0.0.0.0 makes it reachable from other computers."""
    port: int = 8440
    """Port the server listens on."""
    cors_origins: list[str] = Field(default_factory=list)
    """JSON list of other web addresses whose pages may call the API. Normally empty."""

    database_url: str | None = None
    """SQLAlchemy URL. Empty: SQLite in the home folder."""
    redis_url: str | None = None
    """Wakes workers and open pages sooner. Nothing depends on it."""

    secret_key: str | None = None
    """Fernet key for stored credentials. In production it must be set; locally one is made in the home folder."""
    session_hours: int = 12
    """How long a sign-in lasts."""
    secure_cookies: bool | None = None
    """Send the session cookie over HTTPS only. Empty: yes in production."""
    trusted_hosts: list[str] = Field(default_factory=list)
    """JSON list of host names the server answers to. Empty: any."""

    proxy: str | None = None
    """Address of a reverse proxy in front of the server. Its X-Forwarded headers are then believed; nobody else's are."""

    workers: int = 1
    """Worker processes that `serve` starts. 0 when workers run on their own."""
    inline: bool = False
    """Run jobs in the request instead of a worker. For tests and notebooks."""
    lease_seconds: int = 900
    """After this time without a sign of life from its worker, a job is given to another one."""
    parallel: int = Field(0, ge=0)
    """Processes that calculate the independent steps of a demonstration side by side. 0: up to three, one fewer than
    the processors. 1: one after the other in the worker itself."""

    language_model: Literal["auto", "claude", "off"] = "auto"
    """auto: use Claude when the SDK is installed and finds a credential."""
    anthropic_model: str = "claude-opus-5-6"
    """Model that interprets instructions when Claude is used."""

    genii_finance_url: str | None = None
    """Address of GENII FINANCE. Empty: shown as not configured."""
    genii_enterprise_url: str | None = None
    """Address of GENII ENTERPRISE. Empty: shown as not configured."""
    connector_timeout: float = 30.0
    """Seconds to wait for an outside data source."""

    @property
    def database(self) -> str:
        if self.database_url:
            return self.database_url
        self.home.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.home / 'genii-energy.db').resolve()}"

    @property
    def cookies_secure(self) -> bool:
        return self.env == "production" if self.secure_cookies is None else self.secure_cookies

    @property
    def side_by_side(self) -> int:
        return self.parallel or max(1, min(3, (os.cpu_count() or 1) - 1))

    def key(self) -> bytes:
        """The encryption key. A production installation never invents one."""
        if self.secret_key:
            return self.secret_key.encode()
        if self.env == "production":
            raise RuntimeError("GENII_ENERGY_SECRET_KEY is not set. Create one with: genii-energy key")
        self.home.mkdir(parents=True, exist_ok=True)
        path = self.home / "secret.key"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
        return path.read_bytes().strip()


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()
