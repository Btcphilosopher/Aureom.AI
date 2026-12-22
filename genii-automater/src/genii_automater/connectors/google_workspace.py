"""Google Workspace: Drive, Sheets, Docs, Gmail and Calendar through the official APIs."""

from __future__ import annotations

import base64
import json
from datetime import datetime
from email import message_from_bytes, policy
from mimetypes import guess_type
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import Field, SecretStr

from ..core.errors import ValidationFailed
from ..office.email import Draft, SearchQuery, _from_mime, build_mime
from ..security.isolation import safe_filename, unique_path
from ..security.permissions import Level
from .base import CallContext, Connector, Model, OperationSpec
from .http import Auth, HttpClient
from .mail import with_files
from .microsoft365 import OFFICE_OPERATIONS, UNTESTED, DriveUpload, FilePath, NewEvent, Period

_EXPORT = {
    "application/vnd.google-apps.spreadsheet": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", ".xlsx"),
    "application/vnd.google-apps.document": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", ".docx"),
    "application/vnd.google-apps.presentation": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", ".pptx"),
}  # fmt: skip


class GoogleConfig(Model):
    client_id: str
    client_secret: SecretStr
    refresh_token: SecretStr
    address: str = Field(description="The account's email address")
    calendar: str = "primary"


class SheetRead(Model):
    spreadsheet: str = Field(description="Spreadsheet id")
    range: str = Field(description="Such as Sheet1!A1:D20")


class SheetWrite(SheetRead):
    values: list[list[Any]]


class DocRead(Model):
    document: str = Field(description="Document id")


class DocCreate(Model):
    title: str
    text: str = ""


class GoogleWorkspaceConnector(Connector):
    kind, title, category = "google_workspace", "Google Workspace", "Office suite"
    auth = "OAuth 2.0 (Google Cloud client with a refresh token)"
    config = GoogleConfig
    rate = (60, 60.0)
    tested = UNTESTED
    mail = {"search": "mail_search", "save_draft": "mail_save_draft", "send": "mail_send"}
    transport: Any = None

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        c: GoogleConfig = self.cfg
        auth = Auth(
            type="oauth2", token_url="https://oauth2.googleapis.com/token", client_id=c.client_id,  # noqa: S106 - a URL
            client_secret=c.client_secret.get_secret_value(), refresh_token=c.refresh_token.get_secret_value(),
        )  # fmt: skip
        self.http = HttpClient(
            "https://www.googleapis.com", auth, self.settings.allowed_private_hosts, self.limit, transport=self.transport,
            other_hosts=("sheets.googleapis.com", "docs.googleapis.com", "gmail.googleapis.com"),
        )  # fmt: skip

    @property
    def address(self) -> str:
        return str(self.cfg.address)

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return [
            *OFFICE_OPERATIONS.values(),
            OperationSpec("sheets_read", Level.READ, "Read cells from a spreadsheet", SheetRead, "values, address"),
            OperationSpec("sheets_write", Level.MODIFY, "Write cells in a spreadsheet", SheetWrite, "address"),
            OperationSpec("docs_read", Level.READ, "Read the text of a document", DocRead, "title, text"),
            OperationSpec("docs_create", Level.MODIFY, "Create a document", DocCreate, "id", idempotent=False, key=("title",)),
        ]  # fmt: skip

    async def check(self) -> str:
        r = await self.http.request("GET", "drive/v3/about", params={"fields": "user(displayName,emailAddress)"})
        return f"signed in as {r.json()['user']['emailAddress']}"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        spec = self.operation(operation)
        return dict(await getattr(self, f"_{operation}")(spec.params.model_validate(params), ctx))

    async def _find(self, path: str) -> dict[str, Any]:
        """Walk a slash-separated path from the top of the drive. A name shared by several files is refused."""
        found: dict[str, Any] = {"id": "root", "name": "", "mimeType": "application/vnd.google-apps.folder"}
        for part in [p for p in path.split("/") if p]:
            name = part.replace("\\", "\\\\").replace("'", "\\'")
            q = {
                "q": f"'{found['id']}' in parents and name = '{name}' and trashed = false",
                "fields": "files(id,name,mimeType,size)",
            }
            files = (await self.http.request("GET", "drive/v3/files", params=q)).json()["files"]
            if len(files) != 1:
                raise ValidationFailed(f"'{part}' matches {len(files)} files in Drive; exactly one is needed")
            found = files[0]
        return found

    async def _files_list(self, p: FilePath, ctx: CallContext) -> dict[str, Any]:
        folder = await self._find(p.path)
        q = {
            "q": f"'{folder['id']}' in parents and trashed = false",
            "fields": "files(id,name,mimeType,size)",
            "pageSize": "200",
        }
        items = (await self.http.request("GET", "drive/v3/files", params=q)).json()["files"]
        return {"files": [{"id": i["id"], "name": i["name"], "size": i.get("size"), "folder": i["mimeType"].endswith(".folder")} for i in items]}  # fmt: skip

    async def _files_download(self, p: FilePath, ctx: CallContext) -> dict[str, Any]:
        item = await self._find(p.path)
        if item["mimeType"] in _EXPORT:
            mime, suffix = _EXPORT[item["mimeType"]]
            r = await self.http.request("GET", f"drive/v3/files/{item['id']}/export", params={"mimeType": mime})
            name = f"{item['name']}{suffix}"
        else:
            r = await self.http.request("GET", f"drive/v3/files/{item['id']}", params={"alt": "media"})
            name = item["name"]
        target = unique_path(Path(ctx.outdir) / safe_filename(name))
        target.write_bytes(r.content)
        return {"file": ctx.workspace.relative(target)}

    async def _files_upload(self, p: DriveUpload, ctx: CallContext) -> dict[str, Any]:
        source = ctx.workspace.resolve(p.file)
        folder = await self._find(p.folder)
        meta = json.dumps({"name": source.name, "parents": [folder["id"]]}).encode()
        kind = guess_type(source.name)[0] or "application/octet-stream"
        edge = b"genii-part"
        body = (
            b"--" + edge + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n" + meta + b"\r\n--" + edge
            + b"\r\nContent-Type: " + kind.encode() + b"\r\n\r\n" + source.read_bytes() + b"\r\n--" + edge + b"--"
        )  # fmt: skip
        r = await self.http.request(
            "POST", "upload/drive/v3/files", params={"uploadType": "multipart"}, content=body,
            headers={"Content-Type": f"multipart/related; boundary={edge.decode()}"},
        )  # fmt: skip
        return {"id": r.json()["id"]}

    async def _sheets_read(self, p: SheetRead, ctx: CallContext) -> dict[str, Any]:
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{quote(p.spreadsheet, safe='')}/values/{quote(p.range, safe='')}"
        body = (await self.http.request("GET", url)).json()
        return {"values": body.get("values", []), "address": body["range"]}

    async def _sheets_write(self, p: SheetWrite, ctx: CallContext) -> dict[str, Any]:
        url = f"https://sheets.googleapis.com/v4/spreadsheets/{quote(p.spreadsheet, safe='')}/values/{quote(p.range, safe='')}"
        # RAW: text that looks like a formula stays text.
        body = (
            await self.http.request("PUT", url, params={"valueInputOption": "RAW"}, json={"values": p.values})
        ).json()
        return {"address": body["updatedRange"], "cells": body.get("updatedCells", 0)}

    async def _docs_read(self, p: DocRead, ctx: CallContext) -> dict[str, Any]:
        body = (
            await self.http.request("GET", f"https://docs.googleapis.com/v1/documents/{quote(p.document, safe='')}")
        ).json()
        text = "".join(
            e.get("textRun", {}).get("content", "")
            for block in body.get("body", {}).get("content", [])
            for e in block.get("paragraph", {}).get("elements", [])
        )
        return {"title": body["title"], "text": text}

    async def _docs_create(self, p: DocCreate, ctx: CallContext) -> dict[str, Any]:
        base = "https://docs.googleapis.com/v1/documents"
        ident = (await self.http.request("POST", base, json={"title": p.title})).json()["documentId"]
        if p.text:
            insert = {"requests": [{"insertText": {"location": {"index": 1}, "text": p.text}}]}
            await self.http.request("POST", f"{base}/{ident}:batchUpdate", json=insert)
        return {"id": ident}

    async def _calendar_list(self, p: Period, ctx: CallContext) -> dict[str, Any]:
        def utc(t: datetime) -> str:
            return t.isoformat() if t.tzinfo else f"{t.isoformat()}Z"

        q = {"timeMin": utc(p.start), "timeMax": utc(p.end), "singleEvents": "true", "orderBy": "startTime"}
        items = (
            await self.http.request(
                "GET", f"calendar/v3/calendars/{quote(self.cfg.calendar, safe='')}/events", params=q
            )
        ).json()["items"]

        def when(v: dict[str, str]) -> str:
            return v.get("dateTime") or v.get("date", "")

        return {
            "events": [
                {"id": i["id"], "subject": i.get("summary", ""), "start": when(i["start"]), "end": when(i["end"])}
                for i in items
            ]
        }

    async def _calendar_create(self, p: NewEvent, ctx: CallContext) -> dict[str, Any]:
        def when(t: datetime) -> dict[str, str]:
            return {"dateTime": t.replace(tzinfo=None).isoformat(), "timeZone": p.timezone}

        body = {
            "summary": p.subject,
            "description": p.body,
            "start": when(p.start),
            "end": when(p.end),
            "attendees": [{"email": a} for a in p.attendees],
        }
        path = f"calendar/v3/calendars/{quote(self.cfg.calendar, safe='')}/events"
        return {"id": (await self.http.request("POST", path, params={"sendUpdates": "all"}, json=body)).json()["id"]}

    async def _mail_search(self, p: SearchQuery, ctx: CallContext) -> dict[str, Any]:
        gmail = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
        terms = [
            p.text,
            f"from:{p.sender}" if p.sender else "",
            f"subject:({p.subject})" if p.subject else "",
            "is:unread" if p.unread_only else "",
        ]
        terms += [f"after:{p.since:%Y/%m/%d}" if p.since else "", f"in:{p.folder.lower()}"]
        q = {"q": " ".join(t for t in terms if t), "maxResults": str(min(p.limit, 100))}
        ids = [m["id"] for m in (await self.http.request("GET", gmail, params=q)).json().get("messages", [])]
        out = []
        for i in ids:
            m = (await self.http.request("GET", f"{gmail}/{i}", params={"format": "raw"})).json()
            raw = message_from_bytes(base64.urlsafe_b64decode(m["raw"] + "=="), policy=policy.default)
            out.append(_from_mime(raw, i, p.folder, "UNREAD" in m.get("labelIds", [])).model_dump(mode="json"))
        return {"messages": out}

    def _raw(self, p: Draft, ctx: CallContext) -> dict[str, str]:
        d = with_files(p.model_dump(), ctx)
        mime = build_mime(d, self.address)
        if d.bcc:
            mime["Bcc"] = ", ".join(d.bcc)  # Gmail reads recipients from the headers and removes this one
        return {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode()}

    async def _mail_save_draft(self, p: Draft, ctx: CallContext) -> dict[str, Any]:
        r = await self.http.request(
            "POST", "https://gmail.googleapis.com/gmail/v1/users/me/drafts", json={"message": self._raw(p, ctx)}
        )
        return {"id": r.json()["id"]}

    async def _mail_send(self, p: Draft, ctx: CallContext) -> dict[str, Any]:
        r = await self.http.request(
            "POST", "https://gmail.googleapis.com/gmail/v1/users/me/messages/send", json=self._raw(p, ctx)
        )
        return {"id": r.json()["id"]}

    async def close(self) -> None:
        await self.http.close()
