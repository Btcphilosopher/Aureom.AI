"""Encryption at rest, the secret store, and redaction.

Workflow definitions refer to secrets as ``secret://name``. The reference is resolved inside the
connector at the moment of use; previews, audit events, step records and prompts only see the reference.
"""

from __future__ import annotations

import json
import re
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select

from ..core.errors import NotConfigured, NotFound
from ..storage.database import Database
from ..storage.models import SecretRecord, new_id

SECRET_PREFIX = "secret://"  # noqa: S105 - a URI scheme, not a credential
_SENSITIVE_KEY = re.compile(
    r"pass(word|phrase|wd)?$|secret|token|api_?key|authorization|cookie|credential|private_?key|"
    r"card_?number|cvv|cvc|(^|_)pin$",
    re.I,
)
REDACTED = "[redacted]"


class Vault:
    def __init__(self, key: bytes) -> None:
        self._fernet = Fernet(key)

    def seal(self, value: Any) -> bytes:
        return self._fernet.encrypt(json.dumps(value).encode())

    def open(self, sealed: bytes) -> Any:
        try:
            return json.loads(self._fernet.decrypt(bytes(sealed)))
        except InvalidToken as exc:
            raise NotConfigured("stored data cannot be decrypted: GENII_MASTER_KEY does not match") from exc


class SecretStore:
    def __init__(self, db: Database, vault: Vault) -> None:
        self._db = db
        self._vault = vault

    def put(self, org_id: str, name: str, value: str, user_id: str) -> None:
        with self._db.session() as s:
            row = s.scalar(select(SecretRecord).where(SecretRecord.org_id == org_id, SecretRecord.name == name))
            if row:
                row.sealed = self._vault.seal(value)
            else:
                s.add(
                    SecretRecord(
                        id=new_id("sec"), org_id=org_id, name=name, sealed=self._vault.seal(value), created_by=user_id
                    )
                )

    def get(self, org_id: str, name: str) -> str:
        with self._db.session() as s:
            row = s.scalar(select(SecretRecord).where(SecretRecord.org_id == org_id, SecretRecord.name == name))
            if row is None:
                raise NotConfigured(f"secret '{name}' has not been stored")
            return str(self._vault.open(row.sealed))

    def resolve(self, org_id: str, value: Any) -> Any:
        """Replace ``secret://name`` references anywhere inside a connector configuration."""
        if isinstance(value, str) and value.startswith(SECRET_PREFIX):
            return self.get(org_id, value[len(SECRET_PREFIX) :])
        if isinstance(value, dict):
            return {k: self.resolve(org_id, v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.resolve(org_id, v) for v in value]
        return value

    def names(self, org_id: str) -> list[dict[str, Any]]:
        with self._db.session() as s:
            rows = s.scalars(select(SecretRecord).where(SecretRecord.org_id == org_id).order_by(SecretRecord.name))
            return [{"name": r.name, "created_at": r.created_at.isoformat()} for r in rows]

    def delete(self, org_id: str, name: str) -> None:
        with self._db.session() as s:
            row = s.scalar(select(SecretRecord).where(SecretRecord.org_id == org_id, SecretRecord.name == name))
            if row is None:
                raise NotFound(f"no secret named '{name}'")
            s.delete(row)


def redact(value: Any) -> Any:
    """Copy of ``value`` with anything stored under a credential-like key removed."""
    if isinstance(value, dict):
        return {
            k: (REDACTED if v and _SENSITIVE_KEY.search(str(k)) and not isinstance(v, dict | list) else redact(v))
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value
