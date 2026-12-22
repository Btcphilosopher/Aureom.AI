"""Which adapters exist, which are connected for an organisation, and whether they have been shown to work."""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import select

from ..config import Settings
from ..core.errors import GeniiError, NotConfigured, NotFound, ValidationFailed
from ..security.audit import AuditLog, canonical
from ..security.secrets import _SENSITIVE_KEY, SECRET_PREFIX, SecretStore, redact
from ..storage.database import Database
from ..storage.models import ConnectorConfig, new_id, utcnow
from .base import Connector, describe
from .databases import DatabaseConnector
from .files import SftpConnector
from .google_workspace import GoogleWorkspaceConnector
from .mail import ImapSmtpConnector, MaildirConnector
from .microsoft365 import Microsoft365Connector
from .rest import RestConnector, WebhookConnector

KINDS: dict[str, type[Connector]] = {
    c.kind: c
    for c in (
        RestConnector,
        WebhookConnector,
        DatabaseConnector,
        SftpConnector,
        ImapSmtpConnector,
        MaildirConnector,
        Microsoft365Connector,
        GoogleWorkspaceConnector,
    )
}


class ConnectorRegistry:
    def __init__(self, db: Database, settings: Settings, secrets: SecretStore, audit: AuditLog) -> None:
        self.db, self.settings, self.secrets, self.audit = db, settings, secrets, audit
        self._live: dict[tuple[str, str], tuple[str, Connector]] = {}

    @staticmethod
    def manifests() -> list[dict[str, Any]]:
        return [c.manifest() for c in KINDS.values()]

    def _row(self, org_id: str, name: str) -> ConnectorConfig:
        with self.db.session() as s:
            row = s.scalar(
                select(ConnectorConfig).where(ConnectorConfig.org_id == org_id, ConnectorConfig.name == name)
            )
            if row is None:
                raise NotConfigured(f"no connector called '{name}' has been set up")
            return row

    def add(self, org_id: str, user_id: str, name: str, kind: str, config: dict[str, Any]) -> dict[str, Any]:
        if kind not in KINDS:
            raise ValidationFailed(f"there is no connector type '{kind}'; choose from {', '.join(KINDS)}")
        _no_plain_secrets(config)
        KINDS[kind](
            name, self.secrets.resolve(org_id, config), self.settings
        )  # rejects bad settings before they are saved
        with self.db.session() as s:
            row = s.scalar(
                select(ConnectorConfig).where(ConnectorConfig.org_id == org_id, ConnectorConfig.name == name)
            )
            if row is None:
                row = ConnectorConfig(id=new_id("con"), org_id=org_id, name=name, kind=kind, created_by=user_id)
                s.add(row)
            row.kind, row.config, row.status, row.status_detail, row.checked_at = kind, config, "untested", "", None
            self.audit.record(org_id, user_id, "connector.saved", session=s, name=name, kind=kind, config=config)
        return self.describe(org_id, name)

    def remove(self, org_id: str, user_id: str, name: str) -> None:
        with self.db.session() as s:
            row = s.scalar(
                select(ConnectorConfig).where(ConnectorConfig.org_id == org_id, ConnectorConfig.name == name)
            )
            if row is None:
                raise NotFound(f"no connector called '{name}'")
            s.delete(row)
            self.audit.record(org_id, user_id, "connector.removed", session=s, name=name)

    def get(self, org_id: str, name: str) -> Connector:
        """A live connector. Its secrets are read now, so changed credentials take effect at once."""
        row = self._row(org_id, name)
        config = self.secrets.resolve(org_id, row.config)
        stamp = canonical([row.kind, config])
        cached = self._live.get((org_id, name))
        if cached and cached[0] == stamp:
            return cached[1]
        connector = KINDS[row.kind](name, config, self.settings)
        self._live[(org_id, name)] = (stamp, connector)
        return connector

    def mail_account(self, org_id: str, name: str = "", *, able: str = "search") -> Connector:
        """The named mail connector, or the only one set up for what is needed: search, save_draft or send."""
        doing = {"search": "read mail", "save_draft": "save drafts", "send": "send mail"}[able]
        if name:
            c = self.get(org_id, name)
            if not c.mail:
                raise ValidationFailed(f"connector '{name}' does not handle mail")
            if able not in c.mail_abilities:
                raise NotConfigured(f"the mail account '{name}' is not set up to {doing}")
            return c
        with self.db.session() as s:
            rows = s.execute(
                select(ConnectorConfig.name, ConnectorConfig.kind).where(ConnectorConfig.org_id == org_id)
            ).all()
        accounts = [r.name for r in rows if KINDS[r.kind].mail]
        if not accounts:
            raise NotConfigured("no mail account is connected")
        fit = []
        for n in accounts:
            try:
                c = self.get(org_id, n)
            except GeniiError:
                continue  # its credentials are missing, so it cannot do anything
            if able in c.mail_abilities:
                fit.append(c)
        if not fit:
            raise NotConfigured(f"no connected mail account is set up to {doing}")
        if len(fit) > 1:
            raise NotConfigured(f"say which mail account to use: {', '.join(c.name for c in fit)}")
        return fit[0]

    async def check(self, org_id: str, user_id: str, name: str) -> dict[str, Any]:
        try:
            status, detail = "verified", await self.get(org_id, name).check()
        except GeniiError as exc:
            status, detail = ("not_configured" if isinstance(exc, NotConfigured) else "failed"), exc.message
        with self.db.session() as s:
            row = s.scalar(
                select(ConnectorConfig).where(ConnectorConfig.org_id == org_id, ConnectorConfig.name == name)
            )
            assert row is not None
            row.status, row.status_detail, row.checked_at = status, detail, utcnow()
            self.audit.record(org_id, user_id, "connector.checked", session=s, name=name, status=status, result=detail)
        return self.describe(org_id, name)

    def describe(self, org_id: str, name: str) -> dict[str, Any]:
        row = self._row(org_id, name)
        cls = KINDS[row.kind]
        out = {
            "id": row.id, "name": row.name, "kind": row.kind, "title": cls.title, "category": row.config.get("category") or cls.category,
            "auth": cls.auth, "status": row.status, "status_detail": row.status_detail, "tested": cls.tested,
            "checked_at": row.checked_at.isoformat() if row.checked_at else None, "config": json.loads(canonical(redact_config(row.config))),
        }  # fmt: skip
        try:
            c = self.get(org_id, name)
            out |= {"operations": [describe(o) for o in c.operations().values()], "handles_mail": bool(c.mail)}
        except GeniiError as exc:
            out |= {
                "operations": [],
                "handles_mail": bool(cls.mail),
                "status": "not_configured",
                "status_detail": exc.message,
            }
        return out

    def list(self, org_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            names = s.scalars(
                select(ConnectorConfig.name).where(ConnectorConfig.org_id == org_id).order_by(ConnectorConfig.name)
            ).all()
        return [self.describe(org_id, n) for n in names]

    async def close(self) -> None:
        for _, c in self._live.values():
            await c.close()
        self._live.clear()


def redact_config(config: dict[str, Any]) -> Any:
    """References to secrets may be shown; anything else under a credential-like key may not."""

    def walk(value: Any, key: str = "") -> Any:
        if isinstance(value, dict):
            return {k: walk(v, k) for k, v in value.items()}
        if isinstance(value, str) and value.startswith(SECRET_PREFIX):
            return value
        return redact({key: value})[key] if key else value

    return walk(config)


_PUBLIC = {"token_url", "host_key"}


def _no_plain_secrets(value: Any, key: str = "") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _no_plain_secrets(v, k)
    elif (
        isinstance(value, str)
        and value
        and key not in _PUBLIC
        and _SENSITIVE_KEY.search(key)
        and not value.startswith(SECRET_PREFIX)
    ):
        raise ValidationFailed(f"'{key}' is a credential: store it as a secret and give {SECRET_PREFIX}name here")
