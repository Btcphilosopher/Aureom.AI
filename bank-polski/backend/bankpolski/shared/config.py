"""Environment-driven configuration. Development, test and production are separate deployments with separate keys."""
import importlib
from functools import lru_cache

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_KEY = "ZGV2LW9ubHkta2V5LWRvLW5vdC11c2UtaW4tcHJvZCE="  # base64 of 32 bytes, development only


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BP_", env_file=None)

    env: str = "development"  # development | test | production
    database_url: str = "postgresql://bp_app:dev-app@localhost:5432/bankpolski"
    owner_database_url: str = "postgresql://bp_owner:dev-owner@localhost:5432/bankpolski"
    redis_url: str = ""
    pool_size: int = 10

    kms_provider: str = "local"  # local | external (HSM / cloud KMS, see shared/crypto.py)
    master_key: str = DEV_KEY
    index_key: str = DEV_KEY

    session_minutes: int = 480
    session_idle_minutes: int = 20
    step_up_minutes: int = 5
    max_failed_logins: int = 5
    lockout_minutes: int = 15
    cors_origins: str = "http://localhost:5173"

    payment_rails: str = "simulated"      # simulated | certified adapters registered by the deployment
    market_data: str = "simulated"        # simulated | nbp
    extensions: str = ""                  # comma-separated modules that register payment rails, key providers and data sources
    bank_approval_threshold_pln: int = 1_000_000

    bank_name: str = "Bank Polski"
    bank_bic: str = "BPSKPLPX"            # fictitious; not a registered BIC
    bank_sort_prefix: str = "9990"        # not allocated to any real bank

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @model_validator(mode="after")
    def refuse_unsafe_production(self):
        if self.env not in ("development", "test", "production"):
            raise ValueError("BP_ENV must be development, test or production")
        if self.is_production:
            problems = []
            if self.kms_provider == "local" and DEV_KEY in (self.master_key, self.index_key):
                problems.append("development encryption keys")
            if "dev-app" in self.database_url:
                problems.append("development database password")
            if self.payment_rails == "simulated":
                problems.append("simulated payment rails")
            if self.market_data == "simulated":
                problems.append("simulated market data")
            if "localhost" in self.cors_origins:
                problems.append("localhost CORS origin")
            if problems:
                raise ValueError("refusing to start in production with: " + ", ".join(problems))
        return self


def load_extensions():
    """Import the bank's own adapters. They call payments.rails.register and shared.crypto.register_key_provider."""
    for name in filter(None, (n.strip() for n in settings().extensions.split(","))):
        importlib.import_module(name)


@lru_cache
def settings() -> Settings:
    return Settings()
