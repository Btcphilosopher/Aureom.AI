"""Application configuration.

All settings are read from environment variables (prefix-free) or a `.env` file.
Secrets MUST be supplied via the environment in production; the defaults below are
only safe for local demonstration.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "Philosopher's College London — School Register"
    environment: str = Field(default="development", description="development | test | production")

    database_url: str = "postgresql+psycopg://pcl:pcl@localhost:5432/school_register"

    # Signing key for access tokens. MUST be overridden in production.
    secret_key: str = "dev-only-change-me-0f8a7c1e2b3d4f5a6b7c8d9e0f1a2b3c"
    # 32-byte base64 key used for AES-256-GCM field and document encryption.
    # MUST be overridden in production (see docs/SECURITY.md for key rotation).
    data_encryption_key: str = "ZGV2LW9ubHktZGF0YS1rZXktY2hhbmdlLW1lLTMyYg=="

    access_token_minutes: int = 30
    session_idle_minutes: int = 60
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    # Roles for which MFA enrolment is mandatory before the account can be used
    # (enforced when ENFORCE_MFA=true).
    enforce_mfa: bool = False
    mfa_required_roles: str = "SYSTEM_ADMIN,NETWORK_ADMIN,SCHOOL_ADMIN,DSL"

    cors_origins: str = "http://localhost:5173,http://localhost:8080"

    document_storage_path: Path = Path("./storage/documents")
    max_upload_bytes: int = 15 * 1024 * 1024

    # Small-cell suppression threshold for anonymised statistics.
    small_cell_threshold: int = 3

    # Optional LLM assistance for drafting narrative text. Disabled by default.
    # Only pseudonymised, minimised data is ever sent (see app/services/assistant.py).
    ai_llm_provider: str = "none"  # none | anthropic
    ai_llm_model: str = "claude-opus-5-5"

    demo_mode: bool = True

    def production_problems(self) -> list[str]:
        """Settings that make a production deployment unsafe. Empty outside production."""
        if self.environment != "production":
            return []
        defaults = Settings.model_fields
        problems = []
        if self.secret_key == defaults["secret_key"].default or len(self.secret_key) < 32:
            problems.append("SECRET_KEY must be set to a random value of at least 32 characters")
        if self.data_encryption_key == defaults["data_encryption_key"].default:
            problems.append("DATA_ENCRYPTION_KEY must be set (32 random bytes, base64)")
        if self.demo_mode:
            problems.append("DEMO_MODE must be false")
        if not self.enforce_mfa:
            problems.append("ENFORCE_MFA must be true")
        return problems

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def mfa_required_role_set(self) -> set[str]:
        return {r.strip() for r in self.mfa_required_roles.split(",") if r.strip()}


@lru_cache
def get_settings() -> Settings:
    return Settings()
