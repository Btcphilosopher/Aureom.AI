"""Microsoft 365 through Microsoft Graph: Excel, files (Word, PowerPoint), Outlook mail and calendar."""

from __future__ import annotations

import base64
from datetime import datetime
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import Field, SecretStr

from ..core.errors import NotFound, ValidationFailed
from ..office.email import Draft, SearchQuery
from ..security.isolation import safe_filename, unique_path
from ..security.permissions import Level, Scope
from .base import CallContext, Connector, Model, OperationSpec
from .http import Auth, HttpClient
from .mail import DraftParams, with_files

UNTESTED = "Requests are checked against the published API with a simulated server. It has not been run against a live account."


class M365Config(Model):
    tenant: str
    client_id: str
    client_secret: SecretStr = SecretStr("")
    refresh_token: SecretStr = Field(
        SecretStr(""), description="For delegated access. Without it the application's own permissions are used"
    )
    user: str = Field("me", description="'me' for delegated access, otherwise the account's address or id")
    address: str = ""


class FilePath(Model):
    path: str = Field("", description="Path inside OneDrive, such as Reports/2026.xlsx")


class DriveUpload(Model):
    file: str
    folder: str = ""


class RangeRead(FilePath):
    sheet: str
    range: str = Field("", description="Such as A1:D20; empty for the used range")


class RangeWrite(RangeRead):
    values: list[list[Any]]


class Period(Model):
    start: datetime
    end: datetime


class NewEvent(Model):
    subject: str
    start: datetime
    end: datetime
    timezone: str = "UTC"
    body: str = ""
    attendees: list[str] = Field(default_factory=list)


OFFICE_OPERATIONS = {
    "files_list": OperationSpec("files_list", Level.READ, "List a folder", FilePath, "files"),
    "files_download": OperationSpec("files_download", Level.PREPARE, "Copy a file into this run's output folder", FilePath, "file"),
    "files_upload": OperationSpec("files_upload", Level.MODIFY, "Add a file. An existing file is never replaced", DriveUpload, "id", idempotent=False, key=("file", "folder")),
    "calendar_list": OperationSpec("calendar_list", Level.READ, "List calendar events in a period", Period, "events"),
    "calendar_create": OperationSpec("calendar_create", Level.COMMIT, "Create an event and invite the attendees", NewEvent, "id", idempotent=False, key=("subject", "start")),
    "mail_search": OperationSpec("mail_search", Level.READ, "Search messages", SearchQuery, "messages", scopes=(Scope.EMAIL_READ,)),
    "mail_save_draft": OperationSpec("mail_save_draft", Level.PREPARE, "Save a draft without sending it", DraftParams, "id", idempotent=False, scopes=(Scope.EMAIL_DRAFT,)),
    "mail_send": OperationSpec("mail_send", Level.COMMIT, "Send a message", DraftParams, "id", idempotent=False, scopes=(Scope.EMAIL_SEND,)),
}  # fmt: skip


class Microsoft365Connector(Connector):
    kind, title, category = "microsoft365", "Microsoft 365", "Office suite"
    auth = "OAuth 2.0 (Microsoft Entra application)"
    config = M365Config
    rate = (120, 60.0)
    tested = UNTESTED
    mail = {"search": "mail_search", "save_draft": "mail_save_draft", "send": "mail_send"}
    transport: Any = None

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        c: M365Config = self.cfg
        auth = Auth(
            type="oauth2", token_url=f"https://login.microsoftonline.com/{quote(c.tenant, safe='')}/oauth2/v2.0/token", client_id=c.client_id,
            client_secret=c.client_secret.get_secret_value(), refresh_token=c.refresh_token.get_secret_value(),
            scope="offline_access Files.ReadWrite Mail.ReadWrite Mail.Send Calendars.ReadWrite" if c.refresh_token.get_secret_value() else "https://graph.microsoft.com/.default",
        )  # fmt: skip
        self.http = HttpClient(
            "https://graph.microsoft.com/v1.0", auth, self.settings.allowed_private_hosts, self.limit, transport=self.transport,
            other_hosts=("*.sharepoint.com", "*.1drv.com", "*.microsoftpersonalcontent.com"),
        )  # fmt: skip
        self.user = "me" if c.user == "me" else f"users/{quote(c.user, safe='@')}"

    @property
    def address(self) -> str:
        return str(self.cfg.address or self.cfg.user)

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return [
            *OFFICE_OPERATIONS.values(),
            OperationSpec("excel_read", Level.READ, "Read cells from a workbook", RangeRead, "values, address"),
            OperationSpec("excel_write", Level.MODIFY, "Write cells in a workbook", RangeWrite, "address"),
        ]  # fmt: skip

    async def check(self) -> str:
        r = await self.http.request("GET", f"{self.user}/drive")
        return (
            f"signed in; drive owned by {r.json().get('owner', {}).get('user', {}).get('displayName', 'this account')}"
        )

    def _item(self, path: str) -> str:
        clean = path.strip("/")
        return f"{self.user}/drive/root:/{quote(clean)}:" if clean else f"{self.user}/drive/root"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        spec = self.operation(operation)
        return dict(await getattr(self, f"_{operation}")(spec.params.model_validate(params), ctx))

    async def _files_list(self, p: FilePath, ctx: CallContext) -> dict[str, Any]:
        r = await self.http.request(
            "GET", f"{self._item(p.path)}/children", params={"$select": "id,name,size,folder,lastModifiedDateTime"}
        )
        return {
            "files": [
                {"id": i["id"], "name": i["name"], "size": i.get("size"), "folder": "folder" in i}
                for i in r.json()["value"]
            ]
        }

    async def _files_download(self, p: FilePath, ctx: CallContext) -> dict[str, Any]:
        item = (await self.http.request("GET", self._item(p.path))).json()
        link = item.get("@microsoft.graph.downloadUrl")
        if not link:
            raise NotFound(f"'{p.path}' is not a downloadable file")
        # The link is pre-authorised; the account's token must not go to the storage host.
        data = await self.http.request("GET", link, anonymous=True)
        target = unique_path(Path(ctx.outdir) / safe_filename(item["name"]))
        target.write_bytes(data.content)
        return {"file": ctx.workspace.relative(target)}

    async def _files_upload(self, p: DriveUpload, ctx: CallContext) -> dict[str, Any]:
        source = ctx.workspace.resolve(p.file)
        r = await self.http.request(
            "PUT", f"{self._item(f'{p.folder}/{source.name}')}/content", params={"@microsoft.graph.conflictBehavior": "fail"},
            content=source.read_bytes(), headers={"Content-Type": guess_type(source.name)[0] or "application/octet-stream"},
        )  # fmt: skip
        return {"id": r.json()["id"], "url": r.json().get("webUrl", "")}

    def _range(self, p: RangeRead) -> str:
        sheet = quote(p.sheet.replace("'", "''"))
        where = f"range(address='{quote(p.range)}')" if p.range else "usedRange"
        return f"{self._item(p.path)}/workbook/worksheets('{sheet}')/{where}"

    async def _excel_read(self, p: RangeRead, ctx: CallContext) -> dict[str, Any]:
        body = (await self.http.request("GET", self._range(p))).json()
        return {"values": body["values"], "address": body["address"]}

    async def _excel_write(self, p: RangeWrite, ctx: CallContext) -> dict[str, Any]:
        if not p.range:
            raise ValidationFailed("give the range to write to")
        body = (await self.http.request("PATCH", self._range(p), json={"values": p.values})).json()
        return {"address": body["address"]}

    async def _calendar_list(self, p: Period, ctx: CallContext) -> dict[str, Any]:
        q = {"startDateTime": p.start.isoformat(), "endDateTime": p.end.isoformat(), "$orderby": "start/dateTime"}
        items = (await self.http.request("GET", f"{self.user}/calendarView", params=q)).json()["value"]
        return {
            "events": [
                {"id": i["id"], "subject": i["subject"], "start": i["start"]["dateTime"], "end": i["end"]["dateTime"]}
                for i in items
            ]
        }

    async def _calendar_create(self, p: NewEvent, ctx: CallContext) -> dict[str, Any]:
        def when(t: datetime) -> dict[str, str]:
            return {"dateTime": t.replace(tzinfo=None).isoformat(), "timeZone": p.timezone}

        body = {
            "subject": p.subject, "start": when(p.start), "end": when(p.end), "body": {"contentType": "text", "content": p.body},
            "attendees": [{"emailAddress": {"address": a}, "type": "required"} for a in p.attendees],
        }  # fmt: skip
        return {"id": (await self.http.request("POST", f"{self.user}/events", json=body)).json()["id"]}

    async def _mail_search(self, p: SearchQuery, ctx: CallContext) -> dict[str, Any]:
        from ..office.email import Message

        folder = quote("inbox" if p.folder.upper() == "INBOX" else p.folder)
        filters = [f"receivedDateTime ge {p.since.isoformat()}T00:00:00Z"] if p.since else []
        filters += ["isRead eq false"] if p.unread_only else []
        q = {"$top": str(min(p.limit, 100)), "$orderby": "receivedDateTime desc"}
        if filters:
            q["$filter"] = " and ".join(filters)
        r = await self.http.request("GET", f"{self.user}/mailFolders/{folder}/messages", params=q, headers={"Prefer": 'outlook.body-content-type="text"'})  # fmt: skip
        found = [
            Message(
                id=m["id"], subject=m.get("subject") or "", sender=(m.get("from") or {}).get("emailAddress", {}).get("address", ""),
                sender_name=(m.get("from") or {}).get("emailAddress", {}).get("name", ""),
                to=[a["emailAddress"]["address"] for a in m.get("toRecipients", [])], date=m["receivedDateTime"],
                body=(m.get("body") or {}).get("content", ""), message_id=m.get("internetMessageId", ""), unread=not m.get("isRead", False),
            )
            for m in r.json()["value"]
        ]  # fmt: skip
        return {"messages": [m.model_dump(mode="json") for m in found if p.matches(m)]}

    def _message(self, d: Draft) -> dict[str, Any]:
        def people(items: list[str]) -> list[dict[str, Any]]:
            return [{"emailAddress": {"address": a}} for a in items]

        files = [
            {"@odata.type": "#microsoft.graph.fileAttachment", "name": Path(a).name, "contentBytes": base64.b64encode(Path(a).read_bytes()).decode()}
            for a in d.attachments
        ]  # fmt: skip
        return {
            "subject": d.subject, "body": {"contentType": "Text", "content": d.body}, "toRecipients": people(d.to),
            "ccRecipients": people(d.cc), "bccRecipients": people(d.bcc), "attachments": files,
        }  # fmt: skip

    async def _mail_save_draft(self, p: Draft, ctx: CallContext) -> dict[str, Any]:
        r = await self.http.request(
            "POST", f"{self.user}/messages", json=self._message(with_files(p.model_dump(), ctx))
        )
        return {"id": r.json()["id"]}

    async def _mail_send(self, p: Draft, ctx: CallContext) -> dict[str, Any]:
        await self.http.request("POST", f"{self.user}/sendMail", json={"message": self._message(with_files(p.model_dump(), ctx)), "saveToSentItems": True})  # fmt: skip
        return {"id": "", "accepted": True}

    async def close(self) -> None:
        await self.http.close()
