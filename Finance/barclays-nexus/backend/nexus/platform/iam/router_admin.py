from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.core.context import Actor
from nexus.core.db import get_db
from nexus.platform.iam import service as iam
from nexus.platform.iam.deps import require
from nexus.platform.iam.models import Permission, User
from nexus.platform.iam.schemas import PermissionOut, RoleOut, RolesUpdate, UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/api/v1/admin", tags=["Administration"])


def _user_out(u: User) -> UserOut:
    return UserOut(
        id=u.id, username=u.username, email=u.email, full_name=u.full_name, job_title=u.job_title, desk_id=u.desk_id,
        region=u.region, is_active=u.is_active, is_synthetic=u.is_synthetic, mfa_enabled=u.mfa_enabled,
        last_login_at=u.last_login_at, locked_until=u.locked_until, roles=sorted(u.role_codes),
    )


@router.get("/users", response_model=list[UserOut])
def list_users(q: str | None = Query(default=None, max_length=100), db: Session = Depends(get_db),
               _: Actor = Depends(require("admin.users.read"))) -> list[UserOut]:
    return [_user_out(u) for u in iam.list_users(db, q=q)]


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserCreate, db: Session = Depends(get_db), actor: Actor = Depends(require("admin.users.manage"))) -> UserOut:
    user = iam.create_user(
        db, actor, username=body.username, email=body.email, full_name=body.full_name, password=body.password,
        roles=set(body.roles), job_title=body.job_title, desk_id=body.desk_id, region=body.region,
    )
    return _user_out(user)


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: uuid.UUID, body: UserUpdate, db: Session = Depends(get_db),
                actor: Actor = Depends(require("admin.users.manage"))) -> UserOut:
    return _user_out(iam.update_user(db, actor, user_id, body.model_dump(exclude_unset=True)))


@router.put("/users/{user_id}/roles", response_model=UserOut, summary="Replace a user's roles (SoD-checked)")
def set_roles(user_id: uuid.UUID, body: RolesUpdate, db: Session = Depends(get_db),
              actor: Actor = Depends(require("admin.users.manage"))) -> UserOut:
    return _user_out(iam.set_user_roles(db, actor, user_id, set(body.roles)))


@router.get("/roles", response_model=list[RoleOut])
def list_roles(db: Session = Depends(get_db), _: Actor = Depends(require("admin.roles.read"))) -> list[RoleOut]:
    return [RoleOut(code=r.code, name=r.name, description=r.description, permissions=sorted(p.code for p in r.permissions))
            for r in iam.list_roles(db)]


@router.get("/permissions", response_model=list[PermissionOut])
def list_permissions(db: Session = Depends(get_db), _: Actor = Depends(require("admin.roles.read"))) -> list[PermissionOut]:
    rows = db.execute(select(Permission).order_by(Permission.category, Permission.code)).scalars()
    return [PermissionOut(code=p.code, category=p.category, description=p.description) for p in rows]
