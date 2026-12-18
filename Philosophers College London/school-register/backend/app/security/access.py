"""Scope-aware role-based access control.

A user holds role assignments, each scoped GLOBAL, to an institution GROUP (which
covers every school in that group and its descendant groups), or to one INSTITUTION.
A permission is exercisable at an institution if any assignment that grants it covers
that institution. Access to a child is purpose-limited: a user can open a child's
record only if the child has (or had) an enrolment at an institution in scope.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.security.catalogue import CLASS_LIMITED_FOR_TEACHERS


@dataclass
class Grant:
    role_code: str
    permissions: frozenset[str]
    is_global: bool
    institutions: frozenset[uuid.UUID]


@dataclass
class Principal:
    user: m.User
    grants: list[Grant] = field(default_factory=list)
    session_id: uuid.UUID | None = None
    ip_address: str | None = None
    actor_type: str = "USER"

    # ---- permission queries -------------------------------------------------------
    @property
    def id(self) -> uuid.UUID:
        return self.user.id

    @property
    def permissions(self) -> set[str]:
        out: set[str] = set()
        for g in self.grants:
            out |= g.permissions
        return out

    @property
    def role_codes(self) -> set[str]:
        return {g.role_code for g in self.grants}

    def has(self, perm: str) -> bool:
        return any(perm in g.permissions for g in self.grants)

    def institutions_for(self, perm: str) -> set[uuid.UUID] | None:
        """Institutions where `perm` applies. None means every institution (global)."""
        out: set[uuid.UUID] = set()
        for g in self.grants:
            if perm in g.permissions:
                if g.is_global:
                    return None
                out |= g.institutions
        return out

    def can_at(self, perm: str, institution_id: uuid.UUID | None) -> bool:
        scope = self.institutions_for(perm)
        if scope is None:
            return True
        return institution_id is not None and institution_id in scope

    def class_limited(self, perm: str, institution_id: uuid.UUID) -> bool:
        """True if the user's only route to `perm` here is a TEACHER role (so it is limited to own classes)."""
        if perm not in CLASS_LIMITED_FOR_TEACHERS:
            return False
        for g in self.grants:
            if perm in g.permissions and g.role_code != "TEACHER" and (g.is_global or institution_id in g.institutions):
                return False
        return True

    def require(self, perm: str, institution_id: uuid.UUID | None = None) -> None:
        ok = self.has(perm) if institution_id is None else self.can_at(perm, institution_id)
        if not ok:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Missing permission: {perm}")


def _group_descendants(db: Session) -> dict[uuid.UUID, set[uuid.UUID]]:
    groups = db.execute(select(m.InstitutionGroup.id, m.InstitutionGroup.parent_id)).all()
    children: dict[uuid.UUID, list[uuid.UUID]] = {}
    for gid, parent in groups:
        if parent:
            children.setdefault(parent, []).append(gid)
    out: dict[uuid.UUID, set[uuid.UUID]] = {}
    for gid, _ in groups:
        stack, seen = [gid], set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(children.get(cur, []))
        out[gid] = seen
    return out


def build_principal(db: Session, user: m.User) -> Principal:
    descendants: dict[uuid.UUID, set[uuid.UUID]] | None = None
    inst_by_group: dict[uuid.UUID, set[uuid.UUID]] = {}
    grants: list[Grant] = []
    today = date.today()
    for a in user.role_assignments:
        if a.expires_at and a.expires_at.date() < today:
            continue
        perms = frozenset(p.code for p in a.role.permissions)
        if a.scope_type == "GLOBAL":
            grants.append(Grant(a.role.code, perms, True, frozenset()))
        elif a.scope_type == "INSTITUTION":
            grants.append(Grant(a.role.code, perms, False, frozenset({a.institution_id})))
        else:
            if descendants is None:
                descendants = _group_descendants(db)
                for iid, gid in db.execute(select(m.Institution.id, m.Institution.group_id)).all():
                    if gid:
                        inst_by_group.setdefault(gid, set()).add(iid)
            insts: set[uuid.UUID] = set()
            for gid in descendants.get(a.group_id, {a.group_id}):
                insts |= inst_by_group.get(gid, set())
            grants.append(Grant(a.role.code, perms, False, frozenset(insts)))
    return Principal(user=user, grants=grants)


# ---- student-level access --------------------------------------------------------------
def student_institutions(db: Session, student_id: uuid.UUID) -> set[uuid.UUID]:
    return set(db.scalars(select(m.Enrolment.institution_id).where(m.Enrolment.student_id == student_id)).all())


def shared_institutions_via_transfer(db: Session, student_id: uuid.UUID, receiving: set[uuid.UUID] | None,
                                     category: str) -> set[uuid.UUID]:
    """Sending institutions whose records of `category` were shared with an accessible receiving school."""
    rows = db.execute(
        select(m.SchoolTransfer.from_institution_id, m.SchoolTransfer.to_institution_id, m.SchoolTransfer.record_categories)
        .where(m.SchoolTransfer.student_id == student_id, m.SchoolTransfer.status == "COMPLETED")
    ).all()
    out: set[uuid.UUID] = set()
    for src, dst, cats in rows:
        if src and category in (cats or []) and (receiving is None or dst in receiving):
            out.add(src)
    return out


def ensure_student_access(db: Session, principal: Principal, student: m.Student, perm: str = "student.read") -> None:
    scope = principal.institutions_for(perm)
    if scope is None:
        return
    if not scope or not (student_institutions(db, student.id) & scope):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Student not found")


def visible_record_institutions(db: Session, principal: Principal, student_id: uuid.UUID, perm: str,
                                category: str) -> set[uuid.UUID] | None:
    """Institutions whose `category` records about this child the principal may see.

    Own-scope institutions plus sending schools that shared that category in a completed transfer.
    Returns None for unrestricted (global) access.
    """
    scope = principal.institutions_for(perm)
    if scope is None:
        return None
    return scope | shared_institutions_via_transfer(db, student_id, scope, category)


def teacher_can_access_student(db: Session, principal: Principal, student_id: uuid.UUID,
                               institution_id: uuid.UUID) -> bool:
    """For class-limited teachers: is the child in a class (current year) the teacher is assigned to?"""
    q = (
        select(m.ClassMembership.id)
        .join(m.TeacherAssignment, m.TeacherAssignment.class_id == m.ClassMembership.class_id)
        .where(
            m.ClassMembership.student_id == student_id,
            m.ClassMembership.institution_id == institution_id,
            m.ClassMembership.status == "ACTIVE",
            m.TeacherAssignment.user_id == principal.id,
        )
        .limit(1)
    )
    return db.scalar(q) is not None


def ensure_can_record(db: Session, principal: Principal, perm: str, student_id: uuid.UUID,
                      institution_id: uuid.UUID) -> None:
    principal.require(perm, institution_id)
    if principal.class_limited(perm, institution_id) and not teacher_can_access_student(
        db, principal, student_id, institution_id
    ):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Teachers may only record for pupils in their assigned classes")
