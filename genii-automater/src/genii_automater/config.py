"""Runtime configuration, read from the environment (prefix ``GENII_``) or a ``.env`` file."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from cryptography.fernet import Fernet
from dotenv import dotenv_values
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from .intelligence.genii_adapter import SubsystemConnection


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GENII_", env_file=".env", extra="ignore")

    env: Literal["local", "production"] = "local"
    home: Path = Path(".genii")
    api_host: str = "127.0.0.1"
    api_port: int = 8420
    cors_origins: list[str] = Field(default_factory=list)

    database_url: str | None = None
    queue_backend: Literal["local", "celery"] = "local"
    redis_url: str | None = None

    master_key: str | None = None
    require_second_person: bool = False
    approve_level3: bool = True
    approval_ttl_hours: int = 72
    retention_days: int = 90
    session_hours: int = 12

    llm_provider: Literal["auto", "anthropic", "gemini", "none"] = "auto"
    anthropic_model: str = "claude-opus-5-6"
    gemini_model: str | None = None
    llm_send_documents: bool = False
    #: Address of a running GENII service. Its token is read from GENII_PLATFORM_TOKEN.
    platform_url: str | None = None
    #: Individually connected GENII subsystems, as JSON: {"neural_mesh": {"kind": "http", "url": "..."}}
    subsystems: dict[str, SubsystemConnection] = Field(default_factory=dict)
    #: Name or folder of a Sentence Transformers model for matching unfamiliar form labels.
    sentence_model: str | None = None

    browser_engine: Literal["chromium", "firefox", "webkit"] = "chromium"
    browser_headless: bool = True
    browser_timeout_ms: int = 15_000
    #: Corporate proxy the browser's traffic goes out through, as http://host:port.
    browser_upstream_proxy: str | None = None
    browser_max_sessions: int = 4
    #: Hosts on loopback/private networks that browser and API steps may reach.
    #: Everything private is refused unless listed, to stop workflow data steering requests inward.
    allowed_private_hosts: list[str] = Field(default_factory=list)

    desktop_enabled: bool = True
    #: Off by default: desktop steps run in their own virtual display, never on the user's screen.
    desktop_allow_host_display: bool = False
    desktop_allowed_apps: list[str] = Field(
        # A terminal would give a workflow the whole computer, so none is listed.
        default_factory=lambda: ["libreoffice", "soffice", "localc", "lowriter", "limpress"]
    )

    auto_accept_confidence: float = 0.85
    review_confidence: float = 0.55
    max_parallel_steps: int = 4
    default_step_timeout: float = 300.0
    lease_seconds: int = 60
    #: How often schedules, triggers and interrupted runs are looked at.
    scheduler_seconds: float = 5.0
    #: Directory of the built control centre, when it is not the one shipped with the package.
    frontend_dir: Path | None = None

    @model_validator(mode="after")
    def _production_requirements(self) -> Settings:
        if self.env == "production":
            missing = []
            if not self.master_key:
                missing.append("GENII_MASTER_KEY")
            if not self.database_url or self.database_url.startswith("sqlite"):
                missing.append("GENII_DATABASE_URL (PostgreSQL)")
            if missing:
                raise ValueError("production mode requires: " + ", ".join(missing))
        if self.queue_backend == "celery" and not self.redis_url:
            raise ValueError("GENII_QUEUE_BACKEND=celery requires GENII_REDIS_URL")
        return self

    @property
    def resolved_database_url(self) -> str:
        return self.database_url or f"sqlite:///{(self.home / 'genii.db').resolve()}"

    @property
    def workspaces_dir(self) -> Path:
        return self.home / "workspaces"

    def ensure_dirs(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        self.workspaces_dir.mkdir(parents=True, exist_ok=True)

    def load_master_key(self) -> bytes:
        """Return the encryption key. Local installs get a generated key file readable only by the owner."""
        if self.master_key:
            return self.master_key.encode()
        self.ensure_dirs()
        path = self.home / "master.key"
        if not path.exists():
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
        return path.read_bytes().strip()


@lru_cache
def get_settings() -> Settings:
    # API keys and tokens are read from the environment by name, by us and by the vendors' SDKs, so those
    # written in .env are put there. A variable that is already set wins, as it does for the settings.
    for name, value in dotenv_values(".env").items():
        if value and name.lower().removeprefix("genii_") not in Settings.model_fields:
            os.environ.setdefault(name, value)
    return Settings()
