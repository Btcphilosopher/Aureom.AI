"""Events that start runs: a new file in a folder, a new email, or a signed call to a webhook address."""

from __future__ import annotations

import hashlib
import hmac
import time
from typing import Any

from ..connectors.base import CallContext
from ..core.errors import ValidationFailed
from ..core.runtime import Runtime
from ..office.email import Message, SearchQuery
from ..storage.models import Automation

#: A file must be unchanged for this long before it counts as completely written.
SETTLE_SECONDS = 2.0
KEEP = 5000


async def poll(rt: Runtime, row: Automation) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """New events since the last look, and the state to remember. The first look only records what is already there."""
    trigger = row.trigger or {}
    if trigger.get("kind") == "folder":
        return _folder(rt, row, trigger.get("config") or {})
    if trigger.get("kind") == "email":
        return await _email(rt, row, trigger.get("config") or {})
    return [], row.trigger_state or {}


def _folder(rt: Runtime, row: Automation, config: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    workspace = rt.workspace(row.org_id, row.project_id)
    folder = workspace.resolve(config.get("path") or ".", must_exist=False)
    pattern = str(config.get("pattern") or "*")
    if ".." in pattern or pattern.startswith("/"):
        raise ValidationFailed("the pattern must stay inside the folder")
    first = row.trigger_state is None
    seen: dict[str, float] = dict((row.trigger_state or {}).get("seen") or {})
    events, now = [], time.time()
    present = {}
    for f in sorted(folder.glob(pattern)) if folder.is_dir() else []:
        if not f.is_file() or f.name.startswith((".", "~$")):
            continue
        name, stamp = workspace.relative(f), f.stat().st_mtime
        if seen.get(name) == stamp:
            present[name] = stamp
        elif first and not config.get("include_existing"):
            present[name] = stamp
        elif now - stamp >= SETTLE_SECONDS and f.stat().st_size > 0:
            present[name] = stamp
            events.append({"kind": "folder", "file": name, "value": name})
    return events, {"seen": present}


async def _email(rt: Runtime, row: Automation, config: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    c = rt.connectors.mail_account(row.org_id, config.get("account") or "")
    workspace = rt.workspace(row.org_id, row.project_id)
    query = SearchQuery(
        text=config.get("text") or "", sender=config.get("sender") or "", subject=config.get("subject") or "", limit=50
    )
    found = (await c.call(c.mail["search"], query.model_dump(mode="json"), CallContext(workspace, workspace.runs)))[
        "messages"
    ]
    first = row.trigger_state is None
    seen = list((row.trigger_state or {}).get("seen") or [])
    events = []
    for m in found:
        key = m.get("message_id") or m["id"]
        if key in seen:
            continue
        seen.append(key)
        if not first:
            message = Message.model_validate(m)
            events.append({"kind": "email", "from": message.sender, "subject": message.subject, "value": m})
    return events, {"seen": seen[-KEEP:]}


def webhook_token(key: bytes, automation_id: str) -> str:
    """The secret part of an automation's webhook address, derived so that nothing extra has to be stored."""
    return hmac.new(key, f"webhook:{automation_id}".encode(), hashlib.sha256).hexdigest()[:40]


def webhook_event(body: Any) -> dict[str, Any]:
    return {"kind": "webhook", "value": body}
