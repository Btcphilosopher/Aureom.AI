import time

import pyotp
import pytest

from nexus.core.config import DEV_SECRET, Settings
from nexus.modules.crm.policy import lei_is_valid, lei_with_check_digits
from nexus.platform.iam import security


def test_password_hash_roundtrip_and_rejects_wrong_password():
    h = security.hash_password("Correct-Horse-9")
    assert h.startswith("$argon2id$")
    assert security.verify_password(h, "Correct-Horse-9")
    assert not security.verify_password(h, "correct-horse-9")
    assert not security.verify_password(None, "anything")


def test_password_policy():
    assert security.password_problems("short") != []
    assert security.password_problems("alllowercaseletters") != []
    assert security.password_problems("j.smith-Secret-2026", username="j.smith") == ["must not contain the username"]
    assert security.password_problems("Nexus-Demo-2026!") == []


def test_totp_accepts_current_code_and_blocks_replay():
    secret = security.new_totp_secret()
    now = time.time()
    code = pyotp.TOTP(secret).at(now)
    step = security.verify_totp(secret, code, last_used_step=None, at_time=now)
    assert step is not None
    assert security.verify_totp(secret, code, last_used_step=step, at_time=now) is None  # replay
    assert security.verify_totp(secret, "000000" if code != "000000" else "111111", last_used_step=None, at_time=now) is None
    assert security.verify_totp(secret, "12ab56", last_used_step=None, at_time=now) is None


def test_lei_check_digits():
    lei = lei_with_check_digits("SYNT00NX0000000001")
    assert len(lei) == 20 and lei_is_valid(lei)
    tampered = lei[:5] + ("A" if lei[5] != "A" else "B") + lei[6:]
    assert not lei_is_valid(tampered)
    assert not lei_is_valid("TOO-SHORT")
    # Published example LEI format check (ISO 17442 Annex): computed digits must satisfy mod 97 == 1.
    assert int("".join(str(int(c, 36)) for c in lei)) % 97 == 1


@pytest.mark.parametrize("env", ["staging", "production"])
def test_production_refuses_insecure_defaults(env):
    with pytest.raises(ValueError, match="Insecure configuration"):
        Settings(environment=env, secret_key=DEV_SECRET)
    ok = Settings(environment=env, secret_key="x" * 40, cookie_secure=True,
                  database_url="postgresql+psycopg://nexus:strong@db/nexus")
    assert ok.environment == env


@pytest.mark.parametrize("raw", ["http://a.example, http://b.example", '["http://a.example", "http://b.example"]'])
def test_allowed_origins_parse_from_environment(monkeypatch, raw):
    # .env.example documents a comma-separated list; JSON must keep working too.
    monkeypatch.setenv("NEXUS_ALLOWED_ORIGINS", raw)
    assert Settings().allowed_origins == ["http://a.example", "http://b.example"]
