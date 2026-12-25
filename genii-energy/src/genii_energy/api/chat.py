"""The conversation: instructions in words, answered with changes, studies and their record."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, BackgroundTasks, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from genii_energy.api import shapes
from genii_energy.api.deps import Reader, Talker, Work, refuse
from genii_energy.db import tables as t
from genii_energy.db.base import now
from genii_energy.studies.core import load_engines

router = APIRouter(prefix="/conversations", tags=["Conversation"])


class NewConversation(BaseModel):
    model_id: str | None = None
    title: str = Field("New conversation", min_length=1, max_length=160)


class Update(BaseModel):
    title: str | None = Field(None, min_length=1, max_length=160)
    model_id: str | None = None
    close_model: bool = False


class Instruction(BaseModel):
    text: str = Field(min_length=1, max_length=8000)


def mine(repo: Any, id_: str) -> t.Conversation:
    """A conversation belongs to one person."""
    row = repo.get(t.Conversation, id_)
    if row.user_id != repo.user_id:
        raise refuse(404, "conversation", "There is no such conversation")
    return row


@router.get("")
def conversations(repo: Reader) -> list[dict[str, Any]]:
    """Conversations of the person, newest first."""
    return [shapes.row(x, "last_study") for x in repo.find(t.Conversation, t.Conversation.user_id == repo.user_id, order=t.Conversation.updated_at.desc())]


@router.get("/examples")
def examples(repo: Reader) -> list[dict[str, Any]]:
    """Instructions that every study understands."""
    return [{"study": s.id, "title": s.title, "agent": s.agent, "needs_model": s.needs_model, "text": text} for s in load_engines().values() for text in s.examples]


@router.post("", status_code=201)
def create(given: NewConversation, repo: Talker) -> dict[str, Any]:
    """Start a conversation, with or without a model."""
    if given.model_id:
        repo.get(t.EnergyModel, given.model_id)
    return shapes.row(repo.add(t.Conversation(user_id=repo.user_id, model_id=given.model_id, title=given.title, updated_at=now())))


@router.patch("/{conversation_id}")
def update(conversation_id: str, given: Update, repo: Talker) -> dict[str, Any]:
    """Rename a conversation, or open or close a model in it."""
    x = mine(repo, conversation_id)
    if given.title:
        x.title = given.title
    if given.model_id:
        repo.get(t.EnergyModel, given.model_id)
        if given.model_id != x.model_id:
            x.model_id, x.focus = given.model_id, []
    elif given.close_model:
        x.model_id, x.focus = None, []
    return shapes.row(x)


@router.delete("/{conversation_id}")
def remove(conversation_id: str, repo: Talker) -> dict[str, Any]:
    """Delete a conversation. Models and runs that came from it stay."""
    mine(repo, conversation_id)
    repo.s.execute(delete(t.Conversation).where(t.Conversation.id == conversation_id))
    return {"ok": True}


@router.get("/{conversation_id}/messages")
def messages(conversation_id: str, repo: Reader, limit: int = Query(100, ge=1, le=500)) -> list[dict[str, Any]]:
    """Instructions with their replies, plans and the stages they went through."""
    mine(repo, conversation_id)
    rows = repo.find(t.ChatMessage, t.ChatMessage.conversation_id == conversation_id, limit=limit)[::-1]
    found = [i for m in rows for i in m.run_ids]
    runs = {r.id: shapes.run(r) for r in repo.find(t.StudyRun, t.StudyRun.id.in_(found), limit=2000)} if found else {}
    return [{**shapes.message(m), "runs": [runs[i] for i in m.run_ids if i in runs]} for m in rows]


@router.post("/{conversation_id}/messages", status_code=202)
def say(conversation_id: str, given: Instruction, repo: Talker, work: Work, later: BackgroundTasks) -> dict[str, Any]:
    """Give an instruction in words. The reply arrives under the same identifier."""
    x = mine(repo, conversation_id)
    if repo.s.scalar(select(t.ChatMessage.id).where(t.ChatMessage.conversation_id == x.id, t.ChatMessage.state.in_(("queued", "running"))).limit(1)):
        raise refuse(409, "busy", "The last instruction is still being worked on")
    m = repo.add(t.ChatMessage(conversation_id=x.id, text=given.text.strip(), model_id=x.model_id))
    x.updated_at = now()
    work.submit(repo, "message", m.id)
    later.add_task(work.go)
    return {**shapes.message(m), "runs": []}
