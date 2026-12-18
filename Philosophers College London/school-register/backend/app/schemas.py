"""Request bodies (validated input). Responses are serialised dictionaries documented per endpoint."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Name = Field(min_length=1, max_length=100)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---- auth ----------------------------------------------------------------------------------
class LoginIn(StrictModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class MfaVerifyIn(StrictModel):
    challenge: str
    code: str = Field(pattern=r"^\d{6}$")


class MfaCodeIn(StrictModel):
    code: str = Field(pattern=r"^\d{6}$")


class PasswordChangeIn(StrictModel):
    current_password: str
    new_password: str = Field(min_length=12, max_length=200)


# ---- students ------------------------------------------------------------------------------
class IdentityFields(StrictModel):
    legal_first_name: str = Name
    middle_names: str | None = Field(default=None, max_length=200)
    legal_surname: str = Name
    preferred_name: str | None = Field(default=None, max_length=100)
    date_of_birth: date
    preferred_language: str | None = Field(default=None, max_length=60)
    address_line1: str | None = Field(default=None, max_length=200)
    address_line2: str | None = Field(default=None, max_length=200)
    town: str | None = Field(default=None, max_length=100)
    postcode: str | None = Field(default=None, max_length=16)
    country: str | None = Field(default=None, max_length=60)


class DirectRegistrationIn(IdentityFields):
    institution_id: uuid.UUID
    academic_year_id: uuid.UUID
    year_group_id: uuid.UUID
    class_id: uuid.UUID | None = None
    start_date: date
    confirm_no_duplicate: bool = False
    reconciliation_note: str | None = None


class IdentityUpdateIn(StrictModel):
    changes: dict[str, str | date | None]
    reason: str = Field(min_length=5, max_length=1000)
    change_type: Literal["UPDATE", "CORRECTION", "NAME_CHANGE"] = "UPDATE"
    evidence: str | None = Field(default=None, max_length=500)


class PlacementChangeIn(StrictModel):
    year_group_id: uuid.UUID
    class_id: uuid.UUID | None = None
    effective_date: date
    reason: str = Field(min_length=3, max_length=500)


class ConsentIn(StrictModel):
    consent_type: Literal["PHOTOGRAPH_ADMIN", "PHOTOGRAPH_PUBLICITY", "EDUCATIONAL_VISITS", "DATA_SHARING_TRANSFER",
                          "AI_ASSISTED_PROCESSING", "ALUMNI_CONTACT", "BIOMETRICS", "OTHER"]
    granted: bool
    given_by_guardian_id: uuid.UUID | None = None
    effective_from: date | None = None
    expires_on: date | None = None
    note: str | None = Field(default=None, max_length=500)


# ---- admissions ----------------------------------------------------------------------------
class GuardianOnApplication(StrictModel):
    title: str | None = None
    first_name: str = Name
    surname: str = Name
    relationship_type: str = Field(default="Parent", max_length=40)
    email: EmailStr | None = None
    phone_primary: str | None = Field(default=None, max_length=40)
    phone_secondary: str | None = Field(default=None, max_length=40)
    address_line1: str | None = None
    town: str | None = None
    postcode: str | None = None
    has_parental_responsibility: bool = True
    is_emergency_contact: bool = True
    can_collect: bool = True
    lives_with_child: bool = True
    contact_priority: int = Field(default=1, ge=1, le=20)


class AdmissionIn(StrictModel):
    institution_id: uuid.UUID
    academic_year_id: uuid.UUID | None = None
    proposed_year_group_id: uuid.UUID | None = None
    proposed_class_id: uuid.UUID | None = None
    proposed_admission_date: date | None = None
    entry_route: Literal["NEW", "READMISSION", "TRANSFER_IN"] = "NEW"
    legal_first_name: str = Name
    middle_names: str | None = None
    legal_surname: str = Name
    preferred_name: str | None = None
    date_of_birth: date
    preferred_language: str | None = None
    address_line1: str | None = None
    town: str | None = None
    postcode: str | None = None
    previous_school: str | None = None
    guardians: list[GuardianOnApplication] = []
    notes: str | None = None


class AdmissionUpdateIn(StrictModel):
    academic_year_id: uuid.UUID | None = None
    proposed_year_group_id: uuid.UUID | None = None
    proposed_class_id: uuid.UUID | None = None
    proposed_admission_date: date | None = None
    legal_first_name: str | None = None
    middle_names: str | None = None
    legal_surname: str | None = None
    preferred_name: str | None = None
    date_of_birth: date | None = None
    preferred_language: str | None = None
    address_line1: str | None = None
    town: str | None = None
    postcode: str | None = None
    previous_school: str | None = None
    guardians: list[GuardianOnApplication] | None = None
    notes: str | None = None


class DuplicateDecisionIn(StrictModel):
    decision: Literal["LINK_EXISTING", "CONFIRM_NEW"]
    student_id: uuid.UUID | None = None
    note: str = Field(min_length=3, max_length=1000)


class AdmissionDecisionIn(StrictModel):
    status: Literal["REJECTED", "WITHDRAWN", "WAITING_LIST"]
    reason: str | None = None


# ---- academic structure --------------------------------------------------------------------
class TermIn(StrictModel):
    name: str
    term_type: Literal["TERM", "HALF_TERM", "HOLIDAY", "INSET"] = "TERM"
    start_date: date
    end_date: date


class AcademicYearIn(StrictModel):
    institution_id: uuid.UUID
    label: str = Field(pattern=r"^\d{4}/\d{2}$")
    start_date: date
    end_date: date
    terms: list[TermIn] | None = None
    copy_classes_from: uuid.UUID | None = None
    make_current: bool = False


class ClassIn(StrictModel):
    academic_year_id: uuid.UUID
    year_group_id: uuid.UUID
    name: str = Field(min_length=1, max_length=60)
    capacity: int = Field(default=30, ge=1, le=200)
    room: str | None = None


class ClassUpdateIn(StrictModel):
    name: str | None = None
    capacity: int | None = Field(default=None, ge=1, le=200)
    room: str | None = None


class YearGroupIn(StrictModel):
    institution_id: uuid.UUID
    code: str = Field(max_length=10)
    name: str = Field(max_length=60)
    ordinal: int
    phase: Literal["EARLY_YEARS", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION"]
    is_final: bool = False


class TeacherAssignmentIn(StrictModel):
    user_id: uuid.UUID
    role: Literal["CLASS_TEACHER", "CO_TEACHER", "TEACHING_ASSISTANT", "SUBJECT_TEACHER"] = "CLASS_TEACHER"


class ProgressionRunIn(StrictModel):
    from_academic_year_id: uuid.UUID
    to_academic_year_id: uuid.UUID


class ProgressionDecisionIn(StrictModel):
    outcome: Literal["PROMOTE", "REPEAT", "ACCELERATE", "LEAVE", "HOLD"]
    target_class_id: uuid.UUID | None = None
    note: str | None = None


class ApplyRunIn(StrictModel):
    make_target_current: bool = True


# ---- attendance ----------------------------------------------------------------------------
class MarkIn(StrictModel):
    enrolment_id: uuid.UUID
    code: str = Field(max_length=4)
    minutes_late: int | None = Field(default=None, ge=0, le=600)
    departure_time: str | None = Field(default=None, pattern=r"^\d{2}:\d{2}$")
    note: str | None = Field(default=None, max_length=500)


class RegisterIn(StrictModel):
    date: date
    session: Literal["AM", "PM"]
    marks: list[MarkIn]


class AttendanceCodeIn(StrictModel):
    institution_id: uuid.UUID | None = None
    code: str = Field(min_length=1, max_length=4)
    label: str
    category: Literal["PRESENT", "LATE", "APPROVED_EDUCATIONAL", "AUTHORISED_ABSENCE", "UNAUTHORISED_ABSENCE",
                      "NOT_REQUIRED", "REMOTE"]
    counts_as_present: bool
    counts_as_possible: bool = True
    sort_order: int = 100


# ---- academic records ----------------------------------------------------------------------
class AssessmentIn(StrictModel):
    institution_id: uuid.UUID
    subject_id: uuid.UUID
    assessment_type: Literal["FORMATIVE", "SUMMATIVE", "COURSEWORK", "READING", "PROJECT", "BASELINE", "MOCK_EXAM"]
    title: str = Field(max_length=200)
    assessed_on: date
    score: float | None = Field(default=None, ge=0)
    max_score: float | None = Field(default=None, gt=0)
    grade: str | None = Field(default=None, max_length=20)
    attainment: str | None = Field(default=None, max_length=40)
    comment: str | None = None


class AssessmentUpdateIn(StrictModel):
    title: str | None = None
    score: float | None = None
    max_score: float | None = None
    grade: str | None = None
    attainment: str | None = None
    comment: str | None = None


class ExamResultIn(StrictModel):
    institution_id: uuid.UUID
    subject_id: uuid.UUID | None = None
    qualification: str = Field(max_length=60)
    awarding_body: str | None = None
    series: str = Field(max_length=60)
    subject_title: str = Field(max_length=160)
    grade: str = Field(max_length=20)
    points: float | None = None
    awarded_on: date | None = None
    certificate_number: str | None = None


class ExamSystemResult(StrictModel):
    child_id: str
    institution_code: str
    qualification: str
    awarding_body: str | None = None
    series: str
    subject_title: str
    grade: str
    points: float | None = None
    awarded_on: date | None = None
    external_reference: str = Field(min_length=3, max_length=120)


class ExamSystemImportIn(StrictModel):
    results: list[ExamSystemResult]


class ReportIn(StrictModel):
    institution_id: uuid.UUID
    academic_year_id: uuid.UUID
    term_id: uuid.UUID | None = None
    report_type: Literal["TERM", "ANNUAL", "TRANSITION", "LEAVING", "INTERIM"]
    title: str = Field(max_length=200)
    class_teacher_comment: str | None = None
    headteacher_comment: str | None = None
    subject_comments: list[dict] | None = None


class ReportUpdateIn(StrictModel):
    title: str | None = None
    class_teacher_comment: str | None = None
    headteacher_comment: str | None = None
    subject_comments: list[dict] | None = None


class AchievementIn(StrictModel):
    institution_id: uuid.UUID
    category: Literal["AWARD", "CERTIFICATE", "QUALIFICATION", "ACHIEVEMENT", "COMPETITION"]
    title: str = Field(max_length=200)
    issuer: str | None = None
    awarded_on: date
    description: str | None = None


class SubjectIn(StrictModel):
    institution_id: uuid.UUID
    code: str = Field(max_length=20)
    name: str = Field(max_length=120)
    area: str = "GENERAL"


# ---- guardians -----------------------------------------------------------------------------
class GuardianIn(StrictModel):
    title: str | None = None
    first_name: str = Name
    surname: str = Name
    email: EmailStr | None = None
    phone_primary: str | None = None
    phone_secondary: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    town: str | None = None
    postcode: str | None = None
    preferred_contact_method: Literal["EMAIL", "PHONE", "SMS", "LETTER", "APP"] = "EMAIL"
    preferred_language: str | None = None


class GuardianUpdateIn(StrictModel):
    title: str | None = None
    first_name: str | None = None
    surname: str | None = None
    email: EmailStr | None = None
    phone_primary: str | None = None
    phone_secondary: str | None = None
    address_line1: str | None = None
    address_line2: str | None = None
    town: str | None = None
    postcode: str | None = None
    preferred_contact_method: Literal["EMAIL", "PHONE", "SMS", "LETTER", "APP"] | None = None
    preferred_language: str | None = None


class RelationshipIn(StrictModel):
    relationship_type: str = Field(max_length=40)
    has_parental_responsibility: bool = False
    is_emergency_contact: bool = False
    contact_priority: int = Field(default=1, ge=1, le=20)
    can_collect: bool = False
    lives_with_child: bool = False
    receives_correspondence: bool = True
    contact_restrictions: str | None = None
    legal_order_note: str | None = None


class LinkGuardianIn(RelationshipIn):
    guardian_id: uuid.UUID | None = None
    guardian: GuardianIn | None = None
    valid_from: date | None = None


class RelationshipUpdateIn(StrictModel):
    relationship_type: str | None = None
    has_parental_responsibility: bool | None = None
    is_emergency_contact: bool | None = None
    contact_priority: int | None = Field(default=None, ge=1, le=20)
    can_collect: bool | None = None
    lives_with_child: bool | None = None
    receives_correspondence: bool | None = None
    contact_restrictions: str | None = None
    legal_order_note: str | None = None


class EndRelationshipIn(StrictModel):
    end_date: date
    reason: str = Field(min_length=3, max_length=200)


# ---- support -------------------------------------------------------------------------------
class SupportRecordIn(StrictModel):
    institution_id: uuid.UUID
    category: Literal["LEARNING_SUPPORT", "ACCOMMODATION", "ADDITIONAL_TEACHING", "PASTORAL", "INTERVENTION",
                      "INDIVIDUAL_LEARNING_PLAN", "SUPPORT_REVIEW", "SAFEGUARDING_ADMIN"]
    title: str = Field(max_length=200)
    details: str | None = None
    professional_decision: str | None = None
    start_date: date
    end_date: date | None = None
    review_date: date | None = None


class SupportUpdateIn(StrictModel):
    title: str | None = None
    details: str | None = None
    professional_decision: str | None = None
    end_date: date | None = None
    review_date: date | None = None
    status: Literal["ACTIVE", "CLOSED"] | None = None


class SupportPlanIn(StrictModel):
    institution_id: uuid.UUID
    plan_type: Literal["INDIVIDUAL_LEARNING_PLAN", "PASTORAL_SUPPORT_PLAN", "INTERVENTION_PLAN", "ACCESS_ARRANGEMENTS"]
    title: str
    objectives: str | None = None
    provisions: str | None = None
    start_date: date
    next_review_date: date | None = None


# ---- transfers & leaving -------------------------------------------------------------------
TransferCategory = Literal["IDENTITY", "CONTACTS", "ENROLMENT_HISTORY", "ATTENDANCE", "ACADEMIC", "REPORTS", "SUPPORT"]


class TransferIn(StrictModel):
    student_id: uuid.UUID
    transfer_type: Literal["WITHIN_NETWORK", "BETWEEN_GROUPS", "INTO_NETWORK", "OUT_OF_NETWORK", "INTERNATIONAL",
                           "TEMPORARY_PLACEMENT"]
    to_institution_id: uuid.UUID | None = None
    external_institution_name: str | None = None
    external_institution_country: str | None = None
    external_contact: str | None = None
    proposed_year_group_id: uuid.UUID | None = None
    proposed_class_id: uuid.UUID | None = None
    effective_date: date
    end_date: date | None = None
    reason: str | None = None
    purpose: str = Field(min_length=5, max_length=1000)
    record_categories: list[TransferCategory] = ["IDENTITY", "ENROLMENT_HISTORY"]


class TransferReviewIn(StrictModel):
    decision: Literal["START_REVIEW", "APPROVE", "REJECT"]
    note: str | None = None
    year_group_id: uuid.UUID | None = None
    class_id: uuid.UUID | None = None


class NoteIn(StrictModel):
    note: str = Field(min_length=3, max_length=1000)


class EndPlacementIn(StrictModel):
    end_date: date


class LeavingIn(StrictModel):
    leaving_date: date
    leaving_reason: Literal["TRANSFERRED", "COMPLETED_PRIMARY", "COMPLETED_SECONDARY", "COMPLETED_SIXTH_FORM",
                            "MOVED_ABROAD", "WITHDRAWN", "ELECTIVE_HOME_EDUCATION", "OTHER"]
    destination_name: str | None = None
    destination_institution_id: uuid.UUID | None = None
    destination_country: str | None = None
    note: str | None = None
    alumni_contact_consent: bool = False


# ---- admin ---------------------------------------------------------------------------------
class InstitutionIn(StrictModel):
    name: str
    code: str = Field(pattern=r"^[A-Z0-9-]{2,30}$")
    institution_type: Literal["NURSERY", "PRIMARY", "SECONDARY", "SIXTH_FORM", "FURTHER_EDUCATION", "INDEPENDENT",
                              "SPECIAL", "INTERNATIONAL", "ALL_THROUGH"]
    group_id: uuid.UUID | None = None
    id_scheme_id: uuid.UUID | None = None
    address: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    headteacher: str | None = None
    participating: bool = True
    year_group_codes: list[str] = []


class InstitutionUpdateIn(StrictModel):
    name: str | None = None
    group_id: uuid.UUID | None = None
    address: str | None = None
    phone: str | None = None
    email: EmailStr | None = None
    headteacher: str | None = None
    participating: bool | None = None
    is_active: bool | None = None


class GroupIn(StrictModel):
    name: str
    code: str = Field(pattern=r"^[A-Z0-9-]{2,30}$")
    level: Literal["NETWORK", "AUTHORITY", "GROUP"]
    parent_id: uuid.UUID | None = None


class IdSchemeIn(StrictModel):
    name: str
    prefix: str = Field(pattern=r"^[A-Z0-9]{2,10}$")
    digits: int = Field(default=8, ge=4, le=14)
    separator: Literal["-", "", "/"] = "-"
    check_digit: bool = False
    allocation: Literal["SEQUENTIAL", "RANDOM"] = "SEQUENTIAL"


class CampusIn(StrictModel):
    name: str
    address: str | None = None


class UserIn(StrictModel):
    email: EmailStr
    full_name: str
    job_title: str | None = None
    password: str = Field(min_length=12)


class UserUpdateIn(StrictModel):
    full_name: str | None = None
    job_title: str | None = None
    is_active: bool | None = None


class RoleAssignmentIn(StrictModel):
    role_code: str
    scope_type: Literal["GLOBAL", "GROUP", "INSTITUTION"]
    group_id: uuid.UUID | None = None
    institution_id: uuid.UUID | None = None


class AssistantIn(StrictModel):
    prompt: str = Field(min_length=1, max_length=500)
    institution_id: uuid.UUID | None = None


class DsrIn(StrictModel):
    student_id: uuid.UUID | None = None
    institution_id: uuid.UUID | None = None
    request_type: Literal["ACCESS", "RECTIFICATION", "ERASURE", "RESTRICTION", "OBJECTION", "PORTABILITY"]
    requester_name: str
    requester_relationship: str
    received_on: date | None = None
    description: str | None = None


class DsrUpdateIn(StrictModel):
    status: Literal["RECEIVED", "VERIFYING", "IN_PROGRESS", "COMPLETED", "REFUSED", "EXTENDED"] | None = None
    identity_verified: bool | None = None
    outcome: str | None = None
    due_on: date | None = None


class ReconcileDecisionIn(StrictModel):
    decision: Literal["MERGE", "NOT_DUPLICATE"]
    note: str = Field(min_length=3, max_length=1000)


class MergeIn(StrictModel):
    primary_student_id: uuid.UUID
    duplicate_student_id: uuid.UUID
    reason: str = Field(min_length=5, max_length=1000)

    @field_validator("duplicate_student_id")
    @classmethod
    def _distinct(cls, v, info):
        if info.data.get("primary_student_id") == v:
            raise ValueError("Records must differ")
        return v
