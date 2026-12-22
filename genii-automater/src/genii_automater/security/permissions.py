"""Permission levels, scopes, roles and identities.

An operation's level comes from code (node classes and connector manifests), never from a workflow
definition or from model output. That is what keeps a planner, or text inside a document, from
downgrading a consequential action.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum, StrEnum


class Level(IntEnum):
    READ = 1
    PREPARE = 2
    MODIFY = 3
    COMMIT = 4

    @property
    def label(self) -> str:
        return {1: "Read", 2: "Prepare", 3: "Modify", 4: "Commit"}[int(self)]


class Scope(StrEnum):
    FILES_READ = "files:read"
    FILES_WRITE = "files:write"
    FILES_MOVE = "files:move"
    DOCUMENTS = "documents:process"
    FORMS_PREPARE = "forms:prepare"
    FORMS_SUBMIT = "forms:submit"
    BROWSER = "browser:use"
    BROWSER_COMMIT = "browser:commit"
    DESKTOP = "desktop:use"
    EMAIL_READ = "email:read"
    EMAIL_DRAFT = "email:draft"
    EMAIL_SEND = "email:send"
    DATA_READ = "data:read"
    DATA_WRITE = "data:write"
    CONNECTOR_READ = "connector:read"
    CONNECTOR_WRITE = "connector:write"
    CONNECTOR_COMMIT = "connector:commit"
    AUTOMATION_EDIT = "automation:edit"
    AUTOMATION_RUN = "automation:run"
    APPROVE = "approvals:decide"
    ADMIN = "admin"


_READ = {
    Scope.FILES_READ,
    Scope.DOCUMENTS,
    Scope.EMAIL_READ,
    Scope.DATA_READ,
    Scope.CONNECTOR_READ,
}
_OPERATE = _READ | {
    Scope.FILES_WRITE,
    Scope.FILES_MOVE,
    Scope.FORMS_PREPARE,
    Scope.FORMS_SUBMIT,
    Scope.BROWSER,
    Scope.BROWSER_COMMIT,
    Scope.DESKTOP,
    Scope.EMAIL_DRAFT,
    Scope.EMAIL_SEND,
    Scope.DATA_WRITE,
    Scope.CONNECTOR_WRITE,
    Scope.CONNECTOR_COMMIT,
    Scope.AUTOMATION_EDIT,
    Scope.AUTOMATION_RUN,
}

ROLE_SCOPES: dict[str, frozenset[Scope]] = {
    # Viewers see dashboards and history. They cannot run or approve anything.
    "viewer": frozenset(_READ),
    # Operators build and run automations. Holding a commit scope lets an operator *request*
    # a commit; a Level 4 step still waits for an approval decision.
    "operator": frozenset(_OPERATE),
    "approver": frozenset(_OPERATE | {Scope.APPROVE}),
    "admin": frozenset(Scope),
}


@dataclass(frozen=True)
class Identity:
    user_id: str
    org_id: str
    role: str
    name: str = ""
    email: str = ""
    scopes: frozenset[Scope] = field(default_factory=frozenset)

    def has(self, *scopes: Scope) -> bool:
        return all(s in self.scopes for s in scopes)

    @classmethod
    def for_role(
        cls, user_id: str, org_id: str, role: str, name: str = "", email: str = "", limit: list[str] | None = None
    ) -> Identity:
        scopes = ROLE_SCOPES[role]
        if limit is not None:  # an API key may narrow its owner's scopes, never widen them
            scopes = scopes & frozenset(Scope(s) for s in limit)
        return cls(user_id=user_id, org_id=org_id, role=role, name=name, email=email, scopes=scopes)


@dataclass(frozen=True)
class Operation:
    """What a step is about to do, as declared by trusted code."""

    name: str
    level: Level
    scopes: tuple[Scope, ...]
    description: str = ""
    application: str = "GENII"
    #: Safe to run again after a crash or timeout.
    idempotent: bool = True
    reversible: bool = False
