"""Relational data model for the School Register.

Design principles (see docs/ARCHITECTURE.md):
  * `students` is the permanent identity record. It is independent of any school.
  * `enrolments` are school-specific; a student may have many over a lifetime.
  * `class_memberships` hold each academic-year placement and are never overwritten
    by progression — a new row is created for each year.
  * Every operational record (attendance, assessment, report, support) carries
    both `student_id` and the `institution_id` / `enrolment_id` it belongs to, so
    access can be purpose-limited per institution.
  * The Child ID is immutable (enforced by a database trigger) and is never reused:
    students are never hard-deleted, and identifiers are unique across all time.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.crypto import EncryptedText
from app.core.db import Base

JSONType = JSON().with_variant(JSONB(), "postgresql")


def _check(column: str, values: list[str], name: str) -> CheckConstraint:
    quoted = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({quoted})", name=name)


def uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# --------------------------------------------------------------------------------------
# Institutions
# --------------------------------------------------------------------------------------
GROUP_LEVELS = ["NETWORK", "AUTHORITY", "GROUP"]
INSTITUTION_TYPES = [
    "NURSERY", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION",
    "INDEPENDENT", "SPECIAL", "INTERNATIONAL", "ALL_THROUGH",
]


class IdScheme(Base, TimestampMixin):
    """Configurable Child ID format. The issued string never changes once assigned."""

    __tablename__ = "id_schemes"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    prefix: Mapped[str] = mapped_column(String(10), nullable=False, unique=True)
    digits: Mapped[int] = mapped_column(Integer, nullable=False, default=8)
    separator: Mapped[str] = mapped_column(String(2), nullable=False, default="-")
    check_digit: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # SEQUENTIAL issues 1, 2, 3...; RANDOM draws an unused number with a CSPRNG so IDs are not enumerable.
    allocation: Mapped[str] = mapped_column(String(12), nullable=False, default="SEQUENTIAL")
    next_value: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1)
    issued_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    __table_args__ = (
        _check("allocation", ["SEQUENTIAL", "RANDOM"], "ck_id_scheme_allocation"),
        CheckConstraint("digits BETWEEN 4 AND 14", name="ck_id_scheme_digits"),
        CheckConstraint("next_value >= 1", name="ck_id_scheme_next"),
        CheckConstraint("prefix ~ '^[A-Z0-9]{2,10}$'", name="ck_id_scheme_prefix"),
    )


class InstitutionGroup(Base, TimestampMixin):
    __tablename__ = "institution_groups"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    level: Mapped[str] = mapped_column(String(20), nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institution_groups.id", ondelete="RESTRICT"))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    parent: Mapped[InstitutionGroup | None] = relationship(remote_side="InstitutionGroup.id")
    __table_args__ = (_check("level", GROUP_LEVELS, "ck_group_level"),)


class Institution(Base, TimestampMixin):
    __tablename__ = "institutions"
    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    code: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    institution_type: Mapped[str] = mapped_column(String(30), nullable=False)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institution_groups.id", ondelete="RESTRICT"), index=True)
    id_scheme_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("id_schemes.id", ondelete="RESTRICT"))
    address: Mapped[str | None] = mapped_column(Text)
    phone: Mapped[str | None] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(200))
    headteacher: Mapped[str | None] = mapped_column(String(200))
    participating: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    settings: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    group: Mapped[InstitutionGroup | None] = relationship()
    id_scheme: Mapped[IdScheme | None] = relationship()
    __table_args__ = (_check("institution_type", INSTITUTION_TYPES, "ck_institution_type"),)


class Campus(Base, TimestampMixin):
    __tablename__ = "campuses"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    address: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("institution_id", "name", name="uq_campus_name"),)


class Department(Base, TimestampMixin):
    __tablename__ = "departments"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="CASCADE"), index=True)
    campus_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("campuses.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    __table_args__ = (UniqueConstraint("institution_id", "name", name="uq_department_name"),)


# --------------------------------------------------------------------------------------
# Users, roles & permissions
# --------------------------------------------------------------------------------------
SCOPE_TYPES = ["GLOBAL", "GROUP", "INSTITUTION"]


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[uuid.UUID] = uuid_pk()
    email: Mapped[str] = mapped_column(String(254), nullable=False, unique=True)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    job_title: Mapped[str | None] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(200), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mfa_secret: Mapped[str | None] = mapped_column(EncryptedText)
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_access_review_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    role_assignments: Mapped[list[UserRoleAssignment]] = relationship(
        back_populates="user", cascade="all, delete-orphan", lazy="selectin",
        primaryjoin="UserRoleAssignment.user_id == User.id",
    )


class Role(Base):
    __tablename__ = "roles"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(50), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    permissions: Mapped[list[Permission]] = relationship(secondary="role_permissions", lazy="selectin")


class Permission(Base):
    __tablename__ = "permissions"
    id: Mapped[uuid.UUID] = uuid_pk()
    code: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class RolePermission(Base):
    __tablename__ = "role_permissions"
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True)
    permission_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True)


class UserRoleAssignment(Base, TimestampMixin):
    """A role granted to a user within a scope (global, an institution group, or one school)."""

    __tablename__ = "user_role_assignments"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="RESTRICT"))
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False)
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institution_groups.id", ondelete="CASCADE"))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="CASCADE"))
    granted_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    user: Mapped[User] = relationship(back_populates="role_assignments", foreign_keys=[user_id])
    role: Mapped[Role] = relationship(lazy="selectin")
    institution: Mapped[Institution | None] = relationship(lazy="selectin")
    group: Mapped[InstitutionGroup | None] = relationship(lazy="selectin")
    __table_args__ = (
        _check("scope_type", SCOPE_TYPES, "ck_assignment_scope"),
        CheckConstraint(
            "(scope_type = 'GLOBAL' AND group_id IS NULL AND institution_id IS NULL) OR "
            "(scope_type = 'GROUP' AND group_id IS NOT NULL AND institution_id IS NULL) OR "
            "(scope_type = 'INSTITUTION' AND institution_id IS NOT NULL AND group_id IS NULL)",
            name="ck_assignment_scope_target",
        ),
    )


class UserSession(Base):
    """Server-side session record so tokens can be revoked and idle sessions expired."""

    __tablename__ = "user_sessions"
    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(300))


# --------------------------------------------------------------------------------------
# Permanent child identity
# --------------------------------------------------------------------------------------
STUDENT_STATUSES = ["ACTIVE", "LEFT", "ALUMNI", "MERGED", "INACTIVE"]


class Student(Base, TimestampMixin):
    """The permanent identity of a child. Independent of any school enrolment."""

    __tablename__ = "students"
    id: Mapped[uuid.UUID] = uuid_pk()
    child_id: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    id_scheme_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("id_schemes.id", ondelete="RESTRICT"))
    legal_first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    middle_names: Mapped[str | None] = mapped_column(String(200))
    legal_surname: Mapped[str] = mapped_column(String(100), nullable=False)
    preferred_name: Mapped[str | None] = mapped_column(String(100))
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(60))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    town: Mapped[str | None] = mapped_column(String(100))
    postcode: Mapped[str | None] = mapped_column(String(16))
    country: Mapped[str | None] = mapped_column(String(60), default="United Kingdom")
    photo_document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("student_documents.id", ondelete="SET NULL", use_alter=True, name="fk_student_photo")
    )
    original_registration_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    enrolments: Mapped[list[Enrolment]] = relationship(back_populates="student", order_by="Enrolment.start_date")
    __table_args__ = (
        _check("status", STUDENT_STATUSES, "ck_student_status"),
        CheckConstraint("(status = 'MERGED') = (merged_into_id IS NOT NULL)", name="ck_student_merge"),
        Index("ix_students_name", func.lower(text("legal_surname")), func.lower(text("legal_first_name"))),
        Index("ix_students_dob", "date_of_birth"),
    )


IDENTIFIER_TYPES = ["CHILD_ID", "ADMISSION_NUMBER", "UPN", "ULN", "LEGACY", "EXTERNAL"]


class StudentIdentifier(Base):
    """Every identifier ever issued to a child. Rows are never deleted, so values are never reused."""

    __tablename__ = "student_identifiers"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    identifier_type: Mapped[str] = mapped_column(String(30), nullable=False)
    value: Mapped[str] = mapped_column(String(64), nullable=False)
    institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"))
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str | None] = mapped_column(String(300))
    __table_args__ = (
        _check("identifier_type", IDENTIFIER_TYPES, "ck_identifier_type"),
        Index(
            "uq_identifier_global", "identifier_type", "value", unique=True,
            postgresql_where=text("identifier_type IN ('CHILD_ID','UPN','ULN')"),
        ),
        Index(
            "uq_identifier_per_institution", "identifier_type", "institution_id", "value", unique=True,
            postgresql_where=text("identifier_type NOT IN ('CHILD_ID','UPN','ULN')"),
        ),
        Index("ix_identifier_value", "value"),
    )


class StudentIdentityHistory(Base):
    """Field-level history of identity changes. Corrections never silently destroy history."""

    __tablename__ = "student_identity_history"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    field_name: Mapped[str] = mapped_column(String(60), nullable=False)
    old_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    change_type: Mapped[str] = mapped_column(String(30), nullable=False, default="UPDATE")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text)
    changed_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (
        _check("change_type", ["CREATE", "UPDATE", "CORRECTION", "NAME_CHANGE", "MERGE"], "ck_identity_change_type"),
    )


class IdentityReconciliation(Base, TimestampMixin):
    """A possible duplicate pair awaiting an authorised human decision."""

    __tablename__ = "identity_reconciliations"
    id: Mapped[uuid.UUID] = uuid_pk()
    primary_student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    candidate_student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"))
    admission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admissions.id", ondelete="SET NULL"))
    score: Mapped[float] = mapped_column(Float, nullable=False)
    reasons: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="SCAN")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")
    decision: Mapped[str | None] = mapped_column(String(30))
    decision_note: Mapped[str | None] = mapped_column(Text)
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        _check("status", ["OPEN", "RESOLVED"], "ck_recon_status"),
        _check("source", ["SCAN", "ADMISSION", "AI_ASSISTANT", "IMPORT"], "ck_recon_source"),
    )


# --------------------------------------------------------------------------------------
# Academic structure
# --------------------------------------------------------------------------------------
class AcademicYear(Base, TimestampMixin):
    __tablename__ = "academic_years"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    label: Mapped[str] = mapped_column(String(20), nullable=False)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PLANNING")
    __table_args__ = (
        UniqueConstraint("institution_id", "label", name="uq_academic_year_label"),
        CheckConstraint("end_date > start_date", name="ck_academic_year_dates"),
        _check("status", ["PLANNING", "CURRENT", "CLOSED"], "ck_academic_year_status"),
        Index("uq_one_current_year", "institution_id", unique=True, postgresql_where=text("status = 'CURRENT'")),
    )


class Term(Base):
    __tablename__ = "terms"
    id: Mapped[uuid.UUID] = uuid_pk()
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    term_type: Mapped[str] = mapped_column(String(20), nullable=False, default="TERM")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date] = mapped_column(Date, nullable=False)
    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="ck_term_dates"),
        _check("term_type", ["TERM", "HALF_TERM", "HOLIDAY", "INSET"], "ck_term_type"),
    )


PHASES = ["EARLY_YEARS", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION"]


class YearGroup(Base):
    __tablename__ = "year_groups"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    code: Mapped[str] = mapped_column(String(10), nullable=False)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    phase: Mapped[str] = mapped_column(String(20), nullable=False)
    is_final: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        UniqueConstraint("institution_id", "code", name="uq_year_group_code"),
        UniqueConstraint("institution_id", "ordinal", name="uq_year_group_ordinal"),
        _check("phase", PHASES, "ck_year_group_phase"),
    )


class SchoolClass(Base, TimestampMixin):
    __tablename__ = "classes"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"), index=True)
    year_group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    room: Mapped[str | None] = mapped_column(String(60))
    year_group: Mapped[YearGroup] = relationship(lazy="joined")
    __table_args__ = (
        UniqueConstraint("academic_year_id", "year_group_id", "name", name="uq_class_name"),
        CheckConstraint("capacity > 0 AND capacity <= 200", name="ck_class_capacity"),
    )


class TeacherAssignment(Base, TimestampMixin):
    __tablename__ = "teacher_assignments"
    id: Mapped[uuid.UUID] = uuid_pk()
    class_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("classes.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), index=True)
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="CLASS_TEACHER")
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    user: Mapped[User] = relationship(lazy="joined")
    __table_args__ = (
        _check("role", ["CLASS_TEACHER", "CO_TEACHER", "TEACHING_ASSISTANT", "SUBJECT_TEACHER"], "ck_teacher_role"),
        UniqueConstraint("class_id", "user_id", "role", name="uq_teacher_assignment"),
    )


# --------------------------------------------------------------------------------------
# Admissions, enrolments and placements
# --------------------------------------------------------------------------------------
ADMISSION_STATUSES = [
    "DRAFT", "SUBMITTED", "DUPLICATE_REVIEW", "VALIDATED", "WAITING_LIST", "APPROVED", "REJECTED", "WITHDRAWN",
]


class Admission(Base, TimestampMixin):
    __tablename__ = "admissions"
    id: Mapped[uuid.UUID] = uuid_pk()
    application_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    proposed_year_group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"))
    proposed_class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="SET NULL"))
    proposed_admission_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    entry_route: Mapped[str] = mapped_column(String(20), nullable=False, default="NEW")
    legal_first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    middle_names: Mapped[str | None] = mapped_column(String(200))
    legal_surname: Mapped[str] = mapped_column(String(100), nullable=False)
    preferred_name: Mapped[str | None] = mapped_column(String(100))
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=False)
    preferred_language: Mapped[str | None] = mapped_column(String(60))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    town: Mapped[str | None] = mapped_column(String(100))
    postcode: Mapped[str | None] = mapped_column(String(16))
    previous_school: Mapped[str | None] = mapped_column(String(200))
    guardians: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    validation_errors: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    duplicate_candidates: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    matched_student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"))
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    waiting_list_position: Mapped[int | None] = mapped_column(Integer)
    notes: Mapped[str | None] = mapped_column(Text)
    decision_reason: Mapped[str | None] = mapped_column(Text)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        _check("status", ADMISSION_STATUSES, "ck_admission_status"),
        _check("entry_route", ["NEW", "READMISSION", "TRANSFER_IN"], "ck_admission_route"),
    )


ENROLMENT_STATUSES = ["ACTIVE", "COMPLETED", "TRANSFERRED_OUT", "WITHDRAWN", "LEFT"]


class Enrolment(Base, TimestampMixin):
    """A child's membership of one institution for a continuous period."""

    __tablename__ = "enrolments"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    admission_number: Mapped[str] = mapped_column(String(30), nullable=False)
    enrolment_type: Mapped[str] = mapped_column(String(20), nullable=False, default="MAIN")
    entry_route: Mapped[str] = mapped_column(String(20), nullable=False, default="ADMISSION")
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    admission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admissions.id", ondelete="SET NULL"))
    transfer_in_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("school_transfers.id", ondelete="SET NULL", use_alter=True, name="fk_enrolment_transfer_in")
    )
    student: Mapped[Student] = relationship(back_populates="enrolments")
    institution: Mapped[Institution] = relationship(lazy="joined")
    __table_args__ = (
        _check("status", ENROLMENT_STATUSES, "ck_enrolment_status"),
        _check("enrolment_type", ["MAIN", "TEMPORARY", "DUAL"], "ck_enrolment_type"),
        _check("entry_route", ["ADMISSION", "TRANSFER_IN", "READMISSION", "MIGRATION"], "ck_enrolment_route"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="ck_enrolment_dates"),
        CheckConstraint("(status = 'ACTIVE') = (end_date IS NULL)", name="ck_enrolment_open_iff_active"),
        UniqueConstraint("institution_id", "admission_number", name="uq_enrolment_admission_number"),
        # A child can hold at most one active MAIN enrolment anywhere in the network.
        Index(
            "uq_one_active_main_enrolment", "student_id", unique=True,
            postgresql_where=text("status = 'ACTIVE' AND enrolment_type = 'MAIN'"),
        ),
    )


class ClassMembership(Base, TimestampMixin):
    """A child's placement for an academic year (year group + class). Historical rows are never overwritten."""

    __tablename__ = "class_memberships"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"), index=True)
    year_group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"))
    class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="RESTRICT"), index=True)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    placement_reason: Mapped[str] = mapped_column(String(30), nullable=False, default="ADMISSION")
    end_reason: Mapped[str | None] = mapped_column(String(30))
    school_class: Mapped[SchoolClass | None] = relationship(lazy="joined")
    year_group: Mapped[YearGroup] = relationship(lazy="joined")
    academic_year: Mapped[AcademicYear] = relationship(lazy="joined")
    __table_args__ = (
        _check("status", ["ACTIVE", "ENDED"], "ck_membership_status"),
        _check(
            "placement_reason",
            ["ADMISSION", "PROGRESSION", "REPEAT", "CLASS_CHANGE", "YEAR_GROUP_CHANGE", "TRANSFER_IN", "READMISSION", "MIGRATION"],
            "ck_membership_reason",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="ck_membership_dates"),
        CheckConstraint("(status = 'ACTIVE') = (end_date IS NULL)", name="ck_membership_open_iff_active"),
        Index(
            "uq_one_active_membership_per_enrolment", "enrolment_id", unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
    )


class ProgressionRun(Base, TimestampMixin):
    __tablename__ = "progression_runs"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    from_academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    to_academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        _check("status", ["DRAFT", "APPROVED", "APPLIED", "CANCELLED"], "ck_progression_run_status"),
        CheckConstraint("from_academic_year_id <> to_academic_year_id", name="ck_progression_years_differ"),
    )


class ProgressionDecision(Base, TimestampMixin):
    __tablename__ = "progression_decisions"
    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("progression_runs.id", ondelete="CASCADE"), index=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"))
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    from_membership_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("class_memberships.id", ondelete="RESTRICT"))
    outcome: Mapped[str] = mapped_column(String(20), nullable=False, default="PROMOTE")
    target_year_group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"))
    target_class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="RESTRICT"))
    note: Mapped[str | None] = mapped_column(Text)
    reviewed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        _check("outcome", ["PROMOTE", "REPEAT", "ACCELERATE", "LEAVE", "HOLD"], "ck_progression_outcome"),
        UniqueConstraint("run_id", "student_id", name="uq_progression_decision"),
    )


# --------------------------------------------------------------------------------------
# Attendance
# --------------------------------------------------------------------------------------
ATTENDANCE_CATEGORIES = [
    "PRESENT", "LATE", "APPROVED_EDUCATIONAL", "AUTHORISED_ABSENCE", "UNAUTHORISED_ABSENCE",
    "NOT_REQUIRED", "REMOTE",
]


class AttendanceCode(Base):
    __tablename__ = "attendance_codes"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="CASCADE"))
    code: Mapped[str] = mapped_column(String(4), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    counts_as_present: Mapped[bool] = mapped_column(Boolean, nullable=False)
    counts_as_possible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    __table_args__ = (
        _check("category", ATTENDANCE_CATEGORIES, "ck_attendance_category"),
        Index("uq_attendance_code_global", "code", unique=True, postgresql_where=text("institution_id IS NULL")),
        Index(
            "uq_attendance_code_institution", "institution_id", "code", unique=True,
            postgresql_where=text("institution_id IS NOT NULL"),
        ),
    )


class AttendanceRecord(Base):
    __tablename__ = "attendance_records"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"))
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"))
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="RESTRICT"))
    term_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("terms.id", ondelete="SET NULL"))
    date: Mapped[date] = mapped_column(Date, nullable=False)
    session: Mapped[str] = mapped_column(String(2), nullable=False)
    code_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("attendance_codes.id", ondelete="RESTRICT"))
    minutes_late: Mapped[int | None] = mapped_column(Integer)
    departure_time: Mapped[str | None] = mapped_column(String(5))
    note: Mapped[str | None] = mapped_column(String(500))
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    code: Mapped[AttendanceCode] = relationship(lazy="joined")
    __table_args__ = (
        _check("session", ["AM", "PM"], "ck_attendance_session"),
        CheckConstraint("minutes_late IS NULL OR minutes_late >= 0", name="ck_attendance_minutes_late"),
        UniqueConstraint("enrolment_id", "date", "session", name="uq_attendance_mark"),
        Index("ix_attendance_student_date", "student_id", "date"),
        Index("ix_attendance_class_date", "class_id", "date"),
        Index("ix_attendance_institution_year", "institution_id", "academic_year_id"),
    )


# --------------------------------------------------------------------------------------
# Parents & guardians
# --------------------------------------------------------------------------------------
class ParentGuardian(Base, TimestampMixin):
    __tablename__ = "parent_guardians"
    id: Mapped[uuid.UUID] = uuid_pk()
    title: Mapped[str | None] = mapped_column(String(20))
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    surname: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), index=True)
    phone_primary: Mapped[str | None] = mapped_column(String(40))
    phone_secondary: Mapped[str | None] = mapped_column(String(40))
    address_line1: Mapped[str | None] = mapped_column(String(200))
    address_line2: Mapped[str | None] = mapped_column(String(200))
    town: Mapped[str | None] = mapped_column(String(100))
    postcode: Mapped[str | None] = mapped_column(String(16))
    preferred_contact_method: Mapped[str] = mapped_column(String(20), nullable=False, default="EMAIL")
    preferred_language: Mapped[str | None] = mapped_column(String(60))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        _check("preferred_contact_method", ["EMAIL", "PHONE", "SMS", "LETTER", "APP"], "ck_guardian_contact_method"),
    )


class StudentGuardianRelationship(Base, TimestampMixin):
    """Link between a child and an adult. Ended rather than deleted, so history is retained."""

    __tablename__ = "student_guardian_relationships"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    guardian_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("parent_guardians.id", ondelete="RESTRICT"), index=True)
    relationship_type: Mapped[str] = mapped_column(String(40), nullable=False)
    has_parental_responsibility: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_emergency_contact: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    contact_priority: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    can_collect: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    lives_with_child: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    receives_correspondence: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # Sensitive: only visible with guardian.read_sensitive. Encrypted at rest.
    contact_restrictions: Mapped[str | None] = mapped_column(EncryptedText)
    legal_order_note: Mapped[str | None] = mapped_column(EncryptedText)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_to: Mapped[date | None] = mapped_column(Date)
    end_reason: Mapped[str | None] = mapped_column(String(200))
    guardian: Mapped[ParentGuardian] = relationship(lazy="joined")
    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="ck_guardian_rel_dates"),
        CheckConstraint("contact_priority BETWEEN 1 AND 20", name="ck_guardian_priority"),
        Index(
            "uq_active_guardian_relationship", "student_id", "guardian_id", unique=True,
            postgresql_where=text("valid_to IS NULL"),
        ),
    )


# --------------------------------------------------------------------------------------
# Academic records
# --------------------------------------------------------------------------------------
class AcademicSubject(Base):
    __tablename__ = "academic_subjects"
    id: Mapped[uuid.UUID] = uuid_pk()
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    code: Mapped[str] = mapped_column(String(20), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    area: Mapped[str] = mapped_column(String(40), nullable=False, default="GENERAL")
    __table_args__ = (UniqueConstraint("institution_id", "code", name="uq_subject_code"),)


class StudentSubject(Base):
    __tablename__ = "student_subjects"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_subjects.id", ondelete="RESTRICT"))
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    teaching_group: Mapped[str | None] = mapped_column(String(60))
    level: Mapped[str | None] = mapped_column(String(60))
    subject: Mapped[AcademicSubject] = relationship(lazy="joined")
    __table_args__ = (UniqueConstraint("student_id", "subject_id", "academic_year_id", name="uq_student_subject"),)


class AssessmentRecord(Base, TimestampMixin):
    __tablename__ = "assessment_records"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    term_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("terms.id", ondelete="SET NULL"))
    subject_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_subjects.id", ondelete="RESTRICT"))
    assessment_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    assessed_on: Mapped[date] = mapped_column(Date, nullable=False)
    score: Mapped[float | None] = mapped_column(Numeric(7, 2))
    max_score: Mapped[float | None] = mapped_column(Numeric(7, 2))
    grade: Mapped[str | None] = mapped_column(String(20))
    attainment: Mapped[str | None] = mapped_column(String(40))
    comment: Mapped[str | None] = mapped_column(Text)
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    subject: Mapped[AcademicSubject] = relationship(lazy="joined")
    __table_args__ = (
        _check(
            "assessment_type",
            ["FORMATIVE", "SUMMATIVE", "COURSEWORK", "READING", "PROJECT", "BASELINE", "MOCK_EXAM"],
            "ck_assessment_type",
        ),
        CheckConstraint(
            "score IS NULL OR max_score IS NULL OR (score >= 0 AND score <= max_score)", name="ck_assessment_score"
        ),
    )


class ExaminationResult(Base, TimestampMixin):
    __tablename__ = "examination_results"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    subject_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("academic_subjects.id", ondelete="RESTRICT"))
    qualification: Mapped[str] = mapped_column(String(60), nullable=False)
    awarding_body: Mapped[str | None] = mapped_column(String(120))
    series: Mapped[str] = mapped_column(String(60), nullable=False)
    subject_title: Mapped[str] = mapped_column(String(160), nullable=False)
    grade: Mapped[str] = mapped_column(String(20), nullable=False)
    points: Mapped[float | None] = mapped_column(Numeric(6, 2))
    awarded_on: Mapped[date | None] = mapped_column(Date)
    certificate_number: Mapped[str | None] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(30), nullable=False, default="MANUAL")
    external_reference: Mapped[str | None] = mapped_column(String(120))
    verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        _check("source", ["MANUAL", "PCL_EXAM_SYSTEM", "AWARDING_BODY_IMPORT", "TRANSFER"], "ck_exam_source"),
        Index(
            "uq_exam_external_ref", "source", "external_reference", unique=True,
            postgresql_where=text("external_reference IS NOT NULL"),
        ),
    )


class AcademicReport(Base, TimestampMixin):
    __tablename__ = "academic_reports"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    term_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("terms.id", ondelete="SET NULL"))
    report_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    class_teacher_comment: Mapped[str | None] = mapped_column(Text)
    headteacher_comment: Mapped[str | None] = mapped_column(Text)
    subject_comments: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    attendance_summary: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        _check("report_type", ["TERM", "ANNUAL", "TRANSITION", "LEAVING", "INTERIM"], "ck_report_type"),
        _check("status", ["DRAFT", "PUBLISHED", "SUPERSEDED"], "ck_report_status"),
    )


class Achievement(Base, TimestampMixin):
    __tablename__ = "achievements"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    academic_year_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("academic_years.id", ondelete="RESTRICT"))
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    issuer: Mapped[str | None] = mapped_column(String(200))
    awarded_on: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        _check("category", ["AWARD", "CERTIFICATE", "QUALIFICATION", "ACHIEVEMENT", "COMPETITION"], "ck_achievement_category"),
    )


# --------------------------------------------------------------------------------------
# Educational support (sensitive — separately permissioned, encrypted narrative)
# --------------------------------------------------------------------------------------
SUPPORT_SENSITIVITY = ["SUPPORT", "SAFEGUARDING"]


class EducationalSupportRecord(Base, TimestampMixin):
    __tablename__ = "educational_support_records"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    sensitivity: Mapped[str] = mapped_column(String(20), nullable=False, default="SUPPORT")
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    details: Mapped[str | None] = mapped_column(EncryptedText)
    professional_decision: Mapped[str | None] = mapped_column(EncryptedText)
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    review_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (
        _check("sensitivity", SUPPORT_SENSITIVITY, "ck_support_sensitivity"),
        _check(
            "category",
            [
                "LEARNING_SUPPORT", "ACCOMMODATION", "ADDITIONAL_TEACHING", "PASTORAL", "INTERVENTION",
                "INDIVIDUAL_LEARNING_PLAN", "SUPPORT_REVIEW", "SAFEGUARDING_ADMIN",
            ],
            "ck_support_category",
        ),
        _check("status", ["ACTIVE", "CLOSED"], "ck_support_status"),
        CheckConstraint(
            "category <> 'SAFEGUARDING_ADMIN' OR sensitivity = 'SAFEGUARDING'", name="ck_safeguarding_sensitivity"
        ),
    )


class SupportPlan(Base, TimestampMixin):
    __tablename__ = "support_plans"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    plan_type: Mapped[str] = mapped_column(String(40), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    objectives: Mapped[str | None] = mapped_column(EncryptedText)
    provisions: Mapped[str | None] = mapped_column(EncryptedText)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    next_review_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    __table_args__ = (
        _check("plan_type", ["INDIVIDUAL_LEARNING_PLAN", "PASTORAL_SUPPORT_PLAN", "INTERVENTION_PLAN", "ACCESS_ARRANGEMENTS"], "ck_plan_type"),
        _check("status", ["DRAFT", "ACTIVE", "UNDER_REVIEW", "CLOSED"], "ck_plan_status"),
    )


# --------------------------------------------------------------------------------------
# Transfers, leaving & alumni
# --------------------------------------------------------------------------------------
TRANSFER_TYPES = [
    "WITHIN_NETWORK", "BETWEEN_GROUPS", "INTO_NETWORK", "OUT_OF_NETWORK", "INTERNATIONAL", "TEMPORARY_PLACEMENT",
]
TRANSFER_STATUSES = ["DRAFT", "REQUESTED", "UNDER_REVIEW", "APPROVED", "COMPLETED", "REJECTED", "CANCELLED"]
TRANSFER_CATEGORIES = ["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC", "REPORTS", "SUPPORT"]


class SchoolTransfer(Base, TimestampMixin):
    __tablename__ = "school_transfers"
    id: Mapped[uuid.UUID] = uuid_pk()
    transfer_number: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    transfer_type: Mapped[str] = mapped_column(String(30), nullable=False)
    from_institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    from_enrolment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    to_institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    to_enrolment_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"))
    external_institution_name: Mapped[str | None] = mapped_column(String(200))
    external_institution_country: Mapped[str | None] = mapped_column(String(60))
    external_contact: Mapped[str | None] = mapped_column(String(200))
    proposed_year_group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"))
    proposed_class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="RESTRICT"))
    effective_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="DRAFT")
    reason: Mapped[str | None] = mapped_column(Text)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    record_categories: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_note: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    package_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("student_documents.id", ondelete="SET NULL"))
    package_sha256: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        _check("transfer_type", TRANSFER_TYPES, "ck_transfer_type"),
        _check("status", TRANSFER_STATUSES, "ck_transfer_status"),
        CheckConstraint(
            "to_institution_id IS NOT NULL OR external_institution_name IS NOT NULL", name="ck_transfer_destination"
        ),
        CheckConstraint(
            "from_institution_id IS NULL OR to_institution_id IS NULL OR from_institution_id <> to_institution_id",
            name="ck_transfer_distinct",
        ),
    )


LEAVING_REASONS = [
    "TRANSFERRED", "COMPLETED_PRIMARY", "COMPLETED_SECONDARY", "COMPLETED_SIXTH_FORM", "MOVED_ABROAD",
    "WITHDRAWN", "ELECTIVE_HOME_EDUCATION", "OTHER",
]


class LeavingRecord(Base, TimestampMixin):
    __tablename__ = "leaving_records"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    enrolment_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("enrolments.id", ondelete="RESTRICT"), unique=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    leaving_date: Mapped[date] = mapped_column(Date, nullable=False)
    leaving_reason: Mapped[str] = mapped_column(String(30), nullable=False)
    reason_detail: Mapped[str | None] = mapped_column(EncryptedText)
    destination_institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"))
    destination_name: Mapped[str | None] = mapped_column(String(200))
    destination_country: Mapped[str | None] = mapped_column(String(60))
    final_year_group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("year_groups.id", ondelete="RESTRICT"))
    final_class_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("classes.id", ondelete="RESTRICT"))
    final_attendance: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    final_report_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("academic_reports.id", ondelete="SET NULL"))
    transfer_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("school_transfers.id", ondelete="SET NULL"))
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    __table_args__ = (_check("leaving_reason", LEAVING_REASONS, "ck_leaving_reason"),)


class AlumniRecord(Base, TimestampMixin):
    __tablename__ = "alumni_records"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"), index=True)
    leaving_record_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("leaving_records.id", ondelete="RESTRICT"))
    cohort_label: Mapped[str] = mapped_column(String(20), nullable=False)
    leaving_year: Mapped[int] = mapped_column(Integer, nullable=False)
    final_year_group_name: Mapped[str | None] = mapped_column(String(60))
    contact_consent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alumni_email: Mapped[str | None] = mapped_column(String(254))
    notes: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("student_id", "institution_id", name="uq_alumni_student_institution"),)


# --------------------------------------------------------------------------------------
# Documents & consent
# --------------------------------------------------------------------------------------
DOCUMENT_CATEGORIES = [
    "BIRTH_CERTIFICATE", "PROOF_OF_ADDRESS", "ADMISSION_FORM", "PHOTO", "REPORT", "TRANSFER_PACKAGE",
    "CERTIFICATE", "SUPPORT", "CORRESPONDENCE", "OTHER",
]


class StudentDocument(Base):
    __tablename__ = "student_documents"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    admission_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("admissions.id", ondelete="SET NULL"))
    institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"))
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(120), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    retain_until: Mapped[date | None] = mapped_column(Date)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deletion_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (_check("category", DOCUMENT_CATEGORIES, "ck_document_category"),)


class ConsentRecord(Base, TimestampMixin):
    __tablename__ = "consent_records"
    id: Mapped[uuid.UUID] = uuid_pk()
    student_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    consent_type: Mapped[str] = mapped_column(String(40), nullable=False)
    granted: Mapped[bool] = mapped_column(Boolean, nullable=False)
    given_by_guardian_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("parent_guardians.id", ondelete="SET NULL"))
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    expires_on: Mapped[date | None] = mapped_column(Date)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    note: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        _check(
            "consent_type",
            ["PHOTOGRAPH_ADMIN", "PHOTOGRAPH_PUBLICITY", "EDUCATIONAL_VISITS", "DATA_SHARING_TRANSFER",
             "AI_ASSISTED_PROCESSING", "ALUMNI_CONTACT", "BIOMETRICS", "OTHER"],
            "ck_consent_type",
        ),
    )


# --------------------------------------------------------------------------------------
# Governance: audit, retention, data subject requests
# --------------------------------------------------------------------------------------
class AuditLog(Base):
    """Append-only, hash-chained audit trail. UPDATE/DELETE are blocked by a database trigger."""

    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    actor_type: Mapped[str] = mapped_column(String(10), nullable=False, default="USER")
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    user_email: Mapped[str | None] = mapped_column(String(254))
    action: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(60), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64))
    student_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    institution_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, index=True)
    purpose: Mapped[str | None] = mapped_column(String(300))
    ip_address: Mapped[str | None] = mapped_column(String(64))
    details: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    prev_hash: Mapped[str | None] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (_check("actor_type", ["USER", "SYSTEM", "AI"], "ck_audit_actor"),)


class RetentionPolicy(Base, TimestampMixin):
    __tablename__ = "retention_policies"
    id: Mapped[uuid.UUID] = uuid_pk()
    record_type: Mapped[str] = mapped_column(String(60), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    trigger_event: Mapped[str] = mapped_column(String(60), nullable=False)
    retention_years: Mapped[int | None] = mapped_column(Integer)
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    legal_basis: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (_check("action", ["RETAIN", "REVIEW", "ANONYMISE", "DELETE"], "ck_retention_action"),)


class DataSubjectRequest(Base, TimestampMixin):
    __tablename__ = "data_subject_requests"
    id: Mapped[uuid.UUID] = uuid_pk()
    reference: Mapped[str] = mapped_column(String(30), nullable=False, unique=True)
    student_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("students.id", ondelete="RESTRICT"), index=True)
    institution_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("institutions.id", ondelete="RESTRICT"))
    request_type: Mapped[str] = mapped_column(String(20), nullable=False)
    requester_name: Mapped[str] = mapped_column(String(200), nullable=False)
    requester_relationship: Mapped[str] = mapped_column(String(60), nullable=False)
    received_on: Mapped[date] = mapped_column(Date, nullable=False)
    due_on: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="RECEIVED")
    identity_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(Text)
    handled_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        _check("request_type", ["ACCESS", "RECTIFICATION", "ERASURE", "RESTRICTION", "OBJECTION", "PORTABILITY"], "ck_dsr_type"),
        _check("status", ["RECEIVED", "VERIFYING", "IN_PROGRESS", "COMPLETED", "REFUSED", "EXTENDED"], "ck_dsr_status"),
    )
