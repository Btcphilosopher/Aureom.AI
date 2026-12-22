"""Email. Reading, drafting and sending are three different permissions."""

from __future__ import annotations

from typing import Any

from pydantic import Field

from ...core.errors import NotConfigured
from ...office.email import Draft, Message, SearchQuery, build_mime, conversations, draft_digest, triage
from ...security.permissions import Level, Scope
from .base import Check, Node, NodeResult, Params, StepContext, register
from .data import call_context


class SearchParams(SearchQuery):
    account: str = Field("", description="Connector to use; the only mail account when empty")


@register
class EmailSearch(Node[SearchParams]):  # type: ignore[type-var]
    type, title, category = "email.search", "Search email", "Email"
    description = "Finds messages and works out what each one asks for"
    application, scopes = "Email", (Scope.EMAIL_READ,)
    params = SearchParams  # type: ignore[assignment]
    outputs = {
        "messages": "Messages",
        "count": "How many",
        "triage": "Category, tasks, deadlines and whether a reply is needed",
        "needs_reply": "Messages that need a reply",
    }
    typical_seconds = 4

    async def run(self, p: SearchParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.mail_account(ctx.org_id, p.account)
        query = p.model_dump(mode="json", exclude={"account"})
        found = (await c.call(c.mail["search"], query, call_context(ctx)))["messages"]
        messages = [Message.model_validate(m) for m in found]
        # Only the newest message of a conversation can still be waiting for an answer.
        latest = {thread[-1].id for thread in conversations(messages)}
        sorted_out = [triage(m, c.address) for m in messages]
        for t in sorted_out:
            t.needs_reply = t.needs_reply and t.message_id in latest
        waiting = {t.message_id for t in sorted_out if t.needs_reply}
        return NodeResult({
            "messages": found, "count": len(found), "triage": [t.model_dump(mode="json") for t in sorted_out],
            "needs_reply": [m for m in found if m["id"] in waiting], "warnings": [w for t in sorted_out for w in t.warnings],
        })  # fmt: skip


class DraftParams(Params):
    to: list[str] = Field(min_length=1)
    subject: str
    body: str
    cc: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list, description="Files in the project workspace")
    account: str = ""

    def draft(self, ctx: StepContext) -> Draft:
        return Draft(
            to=self.to,
            cc=self.cc,
            subject=self.subject,
            body=self.body,
            attachments=[ctx.rel(ctx.path(a)) for a in self.attachments],
        )


@register
class EmailDraft(Node[DraftParams]):
    type, title, category = "email.draft", "Prepare an email", "Email"
    description = "Prepares a message and saves it to Drafts when a mail account is connected. Nothing is sent"
    application, level, scopes = "Email", Level.PREPARE, (Scope.EMAIL_DRAFT,)
    params = DraftParams
    outputs = {
        "message": "The message, ready for a sending step",
        "file": "A copy to open in any mail program",
        "saved": "Whether it is in Drafts",
    }

    async def run(self, p: DraftParams, ctx: StepContext) -> NodeResult:
        draft = p.draft(ctx)
        full = draft.model_copy(update={"attachments": [str(ctx.path(a)) for a in draft.attachments]})
        saved, address = False, "drafts@localhost"
        try:
            c = ctx.runtime.connectors.mail_account(ctx.org_id, p.account)
            address = c.address
            if not getattr(c.cfg, "smtp_host", "") or c.cfg.imap_host:  # a send-only account has no Drafts folder
                await c.call(c.mail["save_draft"], draft.model_dump(), call_context(ctx))
                saved = True
        except NotConfigured:
            if p.account:
                raise
        path = ctx.new_file(f"{draft.subject or 'message'}.eml", "drafts")
        path.write_bytes(build_mime(full, address).as_bytes())
        return NodeResult({"message": draft.model_dump(), "file": ctx.rel(path), "saved": saved})


class RepliesParams(Params):
    messages: list[dict[str, Any]]
    signature: str = ""
    account: str = ""


@register
class EmailReplies(Node[RepliesParams]):
    type, title, category = "email.replies", "Prepare replies", "Email"
    description = "Drafts a reply to each message, leaving a marked gap wherever a fact is needed. Nothing is sent"
    application, level, scopes = "Email", Level.PREPARE, (Scope.EMAIL_READ, Scope.EMAIL_DRAFT)
    params = RepliesParams
    outputs = {"drafts": "Messages", "count": "How many", "saved": "How many are in Drafts"}
    typical_seconds = 8

    async def run(self, p: RepliesParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.mail_account(ctx.org_id, p.account)
        out = []
        for i, raw in enumerate(p.messages, start=1):
            await ctx.progress(f"reply {i} of {len(p.messages)}")
            m = Message.model_validate(raw)
            t = triage(m, c.address)
            draft, how = await ctx.runtime.reasoning.reply(m, t, p.signature or ctx.identity.name)
            await c.call(c.mail["save_draft"], draft.model_dump(), call_context(ctx))
            out.append(
                {
                    "to": draft.to,
                    "subject": draft.subject,
                    "body": draft.body,
                    "in_reply_to": m.subject,
                    "written_by": how,
                    "deadlines": [str(d) for d in t.deadlines],
                }
            )
        return NodeResult({"drafts": out, "count": len(out), "saved": len(out)})

    async def verify(self, p: RepliesParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [Check("every message has a draft", result.output["count"] == len(p.messages))]


@register
class EmailSend(Node[DraftParams]):
    type, title, category = "email.send", "Send an email", "Email"
    description = "Sends exactly the message that was approved"
    application, level, scopes, idempotent = "Email", Level.COMMIT, (Scope.EMAIL_SEND,), False
    params = DraftParams
    outputs = {"id": "Message id", "to": "Recipients"}

    async def preview(self, p: DraftParams, ctx: StepContext) -> dict[str, Any]:
        c = ctx.runtime.connectors.mail_account(ctx.org_id, p.account)
        files = [{"file": ctx.rel(f), "size": f.stat().st_size} for f in ctx.paths(p.attachments)]
        return {"from": c.address, "to": p.to, "cc": p.cc, "subject": p.subject, "body": p.body, "attachments": files}

    def files(self, p: DraftParams, ctx: StepContext) -> list[Any]:
        return ctx.paths(p.attachments)

    def commit_key(self, p: DraftParams, ctx: StepContext) -> str | None:
        """The same message to the same people on the same day is a duplicate, whichever run sends it."""
        draft = p.draft(ctx).model_copy(update={"attachments": [str(f) for f in ctx.paths(p.attachments)]})
        return f"{ctx.scope.get('today', '')}:{draft_digest(draft)}"

    async def run(self, p: DraftParams, ctx: StepContext) -> NodeResult:
        c = ctx.runtime.connectors.mail_account(ctx.org_id, p.account)
        if "send" not in c.mail:
            raise NotConfigured(f"'{c.name}' is a local folder and cannot send")
        out = await c.call(c.mail["send"], p.draft(ctx).model_dump(), call_context(ctx))
        return NodeResult({"id": out.get("id", ""), "to": p.to})
