"""Standard mail accounts and local mailboxes. The provider logic lives in ``office.email``."""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import Field, SecretStr

from ..core.errors import NotConfigured
from ..office.email import Draft, ImapSmtpProvider, MaildirProvider, MailProvider, SearchQuery
from ..security.permissions import Level, Scope
from .base import CallContext, Connector, Model, OperationSpec


class DraftParams(Draft):
    """Attachments are named by their path in the project workspace."""


def with_files(params: dict[str, Any], ctx: CallContext) -> Draft:
    """Attachments may only come from the workspace, whatever path the request names."""
    draft = Draft.model_validate(params)
    return draft.model_copy(update={"attachments": [str(ctx.workspace.resolve(a)) for a in draft.attachments]})


MAIL_OPERATIONS = [
    OperationSpec("search", Level.READ, "Search messages", SearchQuery, "messages", scopes=(Scope.EMAIL_READ,)),
    OperationSpec("save_draft", Level.PREPARE, "Save a message to Drafts without sending it", DraftParams, "id", scopes=(Scope.EMAIL_DRAFT,)),
    OperationSpec("send", Level.COMMIT, "Send a message", DraftParams, "id", idempotent=False, scopes=(Scope.EMAIL_SEND,)),
]  # fmt: skip


class MailConnector(Connector):
    category = "Email"
    mail = {"search": "search", "save_draft": "save_draft", "send": "send"}

    @property
    def address(self) -> str:
        return str(self.cfg.address)

    def provider(self) -> MailProvider:
        raise NotImplementedError

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return MAIL_OPERATIONS

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        self.operation(operation)
        await self.limit.wait()
        p = self.provider()
        if operation == "search":
            found = await asyncio.to_thread(p.search, SearchQuery.model_validate(params))
            return {"messages": [m.model_dump(mode="json") for m in found]}
        draft = with_files(params, ctx)
        return {"id": await asyncio.to_thread(p.save_draft if operation == "save_draft" else p.send, draft)}


class ImapSmtpConfig(Model):
    address: str
    username: str = ""
    password: SecretStr = SecretStr("")
    imap_host: str = ""
    imap_port: int = 993
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "ssl", "none"] = Field(
        "starttls", description="'none' is only accepted for a server on this machine"
    )
    drafts_folder: str = "Drafts"


class ImapSmtpConnector(MailConnector):
    kind, title = "imap_smtp", "Mail account (IMAP and SMTP)"
    auth = "Username and password or app password, over TLS"
    config = ImapSmtpConfig

    @property
    def mail_abilities(self) -> set[str]:
        c: ImapSmtpConfig = self.cfg
        return ({"search", "save_draft"} if c.imap_host else set()) | ({"send"} if c.smtp_host else set())

    tested = "Tested against local servers: Dovecot for reading and drafts, a small SMTP receiver for sending."

    def provider(self) -> MailProvider:
        c: ImapSmtpConfig = self.cfg
        if c.smtp_security == "none" and c.smtp_host not in ("127.0.0.1", "localhost", "::1"):
            raise NotConfigured("unencrypted SMTP is only allowed for a server on this machine")
        return ImapSmtpProvider(**{**c.model_dump(exclude={"password"}), "password": c.password.get_secret_value()})

    async def check(self) -> str:
        c: ImapSmtpConfig = self.cfg
        done = []
        if c.imap_host:
            await asyncio.to_thread(self.provider().search, SearchQuery(limit=1))
            done.append("signed in to read mail")
        if c.smtp_host:
            import smtplib

            def hello() -> None:
                with (smtplib.SMTP_SSL if c.smtp_security == "ssl" else smtplib.SMTP)(
                    c.smtp_host, c.smtp_port, timeout=15
                ) as s:
                    s.noop()

            try:
                await asyncio.to_thread(hello)
            except OSError as exc:
                raise NotConfigured(f"could not reach {c.smtp_host}: {exc}") from exc
            done.append("the sending server answered")
        if not done:
            raise NotConfigured("neither a receiving nor a sending server is set")
        return "; ".join(done)


class MaildirConfig(Model):
    path: str = Field(description="Folder on this computer")
    address: str


class MaildirConnector(MailConnector):
    kind, title = "maildir", "Local mailbox folder"
    tested = "Tested with real mailbox folders."
    mail = {"search": "search", "save_draft": "save_draft"}
    auth = "None"
    config = MaildirConfig

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return MAIL_OPERATIONS[:2]  # a folder cannot send

    def provider(self) -> MailProvider:
        from pathlib import Path

        return MaildirProvider(Path(self.cfg.path), self.cfg.address)

    async def check(self) -> str:
        n = len(await asyncio.to_thread(self.provider().search, SearchQuery(limit=1000)))
        return f"{n} messages in the inbox"
