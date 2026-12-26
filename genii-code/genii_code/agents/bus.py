"""Structured messages between agents. Everything on the bus is stored and shown to the user."""

from __future__ import annotations

from collections.abc import Callable

from genii_code.agents.roster import name_of
from genii_code.core.models import AgentMessage
from genii_code.project.store import Store


class MessageBus:
    def __init__(self, store: Store, project: Callable[[], str | None], emit: Callable[..., None]) -> None:
        self._store, self._project, self._emit = store, project, emit

    def send(self, sender: str, recipient: str, kind: str, subject: str, body: str = "", paths: list[str] | None = None, reply_to: str | None = None) -> AgentMessage:
        message = AgentMessage(sender=sender, recipient=recipient, kind=kind, subject=subject, body=body, paths=paths or [], reply_to=reply_to)  # type: ignore[arg-type]
        if slug := self._project():
            self._store.add_record("message", slug, message)
        self._emit("agent.message", f"{name_of(sender)} → {name_of(recipient)}: {subject}", agent=sender, item=message.model_dump(mode="json"))
        return message
