from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=512)


class LoginResponse(BaseModel):
    token: str = Field(description="Bearer token for API clients. Browsers use the httpOnly cookie instead.")
    csrf_token: str
    mfa_required: bool
    expires_at: datetime


class MfaCode(BaseModel):
    code: str = Field(pattern=r"^\d{6}$")


class MfaEnrolment(BaseModel):
    secret: str
    otpauth_uri: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class Me(BaseModel):
    id: uuid.UUID
    username: str
    email: str
    full_name: str
    job_title: str | None
    desk_id: uuid.UUID | None
    desk_code: str | None
    region: str | None
    roles: list[str]
    permissions: list[str]
    mfa_enabled: bool
    session_expires_at: datetime
    csrf_token: str


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    username: str
    email: str
    full_name: str
    job_title: str | None
    desk_id: uuid.UUID | None
    region: str | None
    is_active: bool
    is_synthetic: bool
    mfa_enabled: bool
    last_login_at: datetime | None
    locked_until: datetime | None
    roles: list[str]


class UserCreate(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9._-]{3,64}$")
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=255)
    full_name: str = Field(min_length=2, max_length=120)
    password: str
    roles: list[str] = Field(min_length=1)
    job_title: str | None = None
    desk_id: uuid.UUID | None = None
    region: str | None = Field(default=None, max_length=8)


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    job_title: str | None = None
    desk_id: uuid.UUID | None = None
    region: str | None = Field(default=None, max_length=8)
    is_active: bool | None = None


class RolesUpdate(BaseModel):
    roles: list[str]


class DirectoryEntry(BaseModel):
    id: uuid.UUID
    username: str
    full_name: str
    job_title: str | None
    desk_code: str | None
    roles: list[str]


class RoleOut(BaseModel):
    code: str
    name: str
    description: str
    permissions: list[str]


class PermissionOut(BaseModel):
    code: str
    category: str
    description: str
