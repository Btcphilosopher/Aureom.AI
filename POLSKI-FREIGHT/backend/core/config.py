"""Runtime configuration. Every value comes from a PF_* environment variable."""

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
DEV_SECRET = "development-only-secret-key-change-me-please"
DEV_FERNET = "cG9sc2tpLWZyZWlnaHQtZGV2LW9ubHkta2V5LTAwMDE="


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PF_", env_file=ROOT / ".env", extra="ignore")

    environment: str = "development"
    database_url: str = "postgresql+psycopg://polski:polski@localhost:5432/polski_freight"
    redis_url: str = "redis://localhost:6379/0"
    secret_key: str = DEV_SECRET
    # Fernet key used for stored documents and MFA secrets.
    encryption_key: str = DEV_FERNET
    access_token_minutes: int = 15
    refresh_token_days: int = 14
    matching_engine_url: str = "http://localhost:8081"
    route_engine_url: str = "http://localhost:8082"
    document_dir: Path = ROOT / "var" / "documents"
    max_upload_bytes: int = 15 * 1024 * 1024
    # Shared secret with which telematics gateways and payment providers sign requests.
    telematics_secret: str = "development-telematics-secret"
    payment_webhook_secret: str = "development-payment-secret"
    cors_origins: list[str] = []
    login_attempts_per_15min: int = 10
    public_tracking_per_minute: int = 30
    # Moves demo vehicles along their planned routes; positions are stored as "simulated".
    simulate_telematics: bool = False
    # Optional raster tiles for the public tracking map. Empty: bundled vector outlines only.
    map_tile_url: str = ""
    map_tile_attribution: str = "© OpenStreetMap contributors"

    @model_validator(mode="after")
    def refuse_development_secrets(self):
        if self.environment == "production":
            defaults = {
                "PF_SECRET_KEY": self.secret_key == DEV_SECRET,
                "PF_ENCRYPTION_KEY": self.encryption_key == DEV_FERNET,
                "PF_TELEMATICS_SECRET": self.telematics_secret.startswith("development"),
                "PF_PAYMENT_WEBHOOK_SECRET": self.payment_webhook_secret.startswith("development"),
            }
            missing = [name for name, is_default in defaults.items() if is_default]
            if missing:
                raise ValueError(f"production requires {', '.join(missing)}")
        return self


@lru_cache
def settings() -> Settings:
    return Settings()
