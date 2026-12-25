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
    model_config = SettingsConfigDict(env_prefix="GENII_ENERGY_", env_file=".env", extra="ignore")

    env: Literal["local", "production"] = "local"
    home: Path = Path(".genii-energy")
    """Database file, encryption key and reports of a local installation."""
    host: str = "127.0.0.1"
    port: int = 8440
    cors_origins: list[str] = Field(default_factory=list)

    database_url: str | None = None
    """SQLAlchemy URL. Empty: SQLite in the home folder."""
    redis_url: str | None = None
    """Wakes workers and open pages sooner. Nothing depends on it."""

    secret_key: str | None = None
    """Fernet key for stored credentials. In production it must be set; locally one is made in the home folder."""
    session_hours: int = 12
    secure_cookies: bool | None = None
    trusted_hosts: list[str] = Field(default_factory=list)

    workers: int = 1
    """Worker processes that `serve` starts. 0 when workers run on their own."""
    inline: bool = False
    """Run jobs in the request instead of a worker. For tests and notebooks."""
    lease_seconds: int = 900

    language_model: Literal["auto", "claude", "off"] = "auto"
    """auto: use Claude when the SDK is installed and finds a credential."""
    anthropic_model: str = "claude-opus-5-6"

    genii_finance_url: str | None = None
    genii_enterprise_url: str | None = None
    connector_timeout: float = 30.0

    @property
    def database(self) -> str:
        if self.database_url:
            return self.database_url
        self.home.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.home / 'genii-energy.db').resolve()}"

    @property
    def cookies_secure(self) -> bool:
        return self.env == "production" if self.secure_cookies is None else self.secure_cookies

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
