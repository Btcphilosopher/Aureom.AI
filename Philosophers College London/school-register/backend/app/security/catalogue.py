"""Permission and role catalogue. Seeded into the database and used for RBAC checks."""
from __future__ import annotations

PERMISSIONS: dict[str, tuple[str, bool]] = {
    # code: (description, is_sensitive)
    "register.read": ("View the school register and basic student details", False),
    "student.read": ("Open a student record (identity, enrolment, journey)", False),
    "student.create": ("Register a child directly (outside admissions)", False),
    "student.update_identity": ("Correct or update a child's identity information", False),
    "identity.reconcile": ("Review possible duplicates and merge identity records", True),
    "admissions.read": ("View admission applications", False),
    "admissions.manage": ("Create, edit and validate admission applications", False),
    "admissions.approve": ("Approve admissions and issue Child IDs", False),
    "enrolment.manage": ("Allocate classes and manage placements", False),
    "academic_year.manage": ("Create academic years, terms, year groups and classes", False),
    "progression.approve": ("Approve and apply end-of-year progression", False),
    "attendance.read": ("View attendance", False),
    "attendance.record": ("Record attendance marks", False),
    "attendance.amend": ("Amend attendance marks for any class in scope", False),
    "academic.read": ("View assessments, examinations and reports", False),
    "academic.record": ("Enter assessments, results and report comments", False),
    "reports.publish": ("Publish academic reports and transcripts", False),
    "support.read": ("View educational support records and plans", True),
    "support.manage": ("Create and update educational support records", True),
    "safeguarding.read": ("View safeguarding-administrative records", True),
    "safeguarding.manage": ("Record safeguarding-administrative records", True),
    "guardian.read": ("View parent/guardian contacts", False),
    "guardian.manage": ("Add, edit and end guardian relationships", False),
    "guardian.read_sensitive": ("View contact restrictions and legal-order notes", True),
    "transfer.read": ("View school transfers", False),
    "transfer.initiate": ("Initiate a school transfer", False),
    "transfer.approve": ("Approve a transfer as the receiving school", False),
    "leaving.manage": ("Record school leaving", False),
    "alumni.read": ("Search the alumni register", False),
    "documents.read": ("View and download non-sensitive documents", False),
    "documents.upload": ("Upload documents", False),
    "documents.read_sensitive": ("View and download sensitive documents", True),
    "stats.read": ("View aggregate statistics and dashboards", False),
    "export.aggregate": ("Export anonymised statistical reports", False),
    "export.identifiable": ("Export identifiable pupil-level data", True),
    "ai.use": ("Use the AI administrative assistant", False),
    "admin.institutions": ("Manage institutions, campuses and Child ID schemes", False),
    "admin.users": ("Manage user accounts and role assignments", True),
    "audit.read": ("View the audit log", True),
    "governance.manage": ("Manage retention policies and data subject requests", True),
}

ALL = list(PERMISSIONS)

_TEACHER = [
    "register.read", "student.read", "attendance.read", "attendance.record", "academic.read", "academic.record",
    "guardian.read", "documents.read", "stats.read", "ai.use",
]
_REGISTRAR = [
    "register.read", "student.read", "student.create", "student.update_identity", "admissions.read",
    "admissions.manage", "enrolment.manage", "attendance.read", "attendance.record", "attendance.amend",
    "guardian.read", "guardian.manage", "transfer.read", "transfer.initiate", "leaving.manage", "alumni.read",
    "documents.read", "documents.upload", "stats.read", "ai.use", "academic.read",
]
_SCHOOL_ADMIN = sorted(
    set(_REGISTRAR)
    | {
        "admissions.approve", "identity.reconcile", "academic_year.manage", "progression.approve",
        "academic.record", "reports.publish", "transfer.approve", "guardian.read_sensitive",
        "export.aggregate", "export.identifiable", "audit.read", "admin.users",
    }
)

ROLES: dict[str, tuple[str, str, list[str]]] = {
    "SYSTEM_ADMIN": ("System Administrator", "Full platform administration (global scope).", ALL),
    "NETWORK_ADMIN": (
        "Network Administrator",
        "Cross-school administration and reporting for an education network or school group.",
        sorted(set(_SCHOOL_ADMIN) | {"admin.institutions", "governance.manage"}),
    ),
    "SCHOOL_ADMIN": ("School Administrator", "Administration of a single school.", _SCHOOL_ADMIN),
    "REGISTRAR": ("Registrar / Admissions Officer", "Admissions, register maintenance and contacts.", _REGISTRAR),
    "TEACHER": ("Teacher", "Attendance and academic recording for assigned classes.", _TEACHER),
    "SENCO": (
        "Learning Support Lead (SENCo)",
        "Educational support records and plans.",
        sorted(set(_TEACHER) | {"support.read", "support.manage", "documents.read_sensitive", "guardian.read_sensitive"}),
    ),
    "DSL": (
        "Designated Safeguarding Lead",
        "Safeguarding-administrative records in addition to support records.",
        sorted(
            set(_TEACHER)
            | {"support.read", "support.manage", "safeguarding.read", "safeguarding.manage",
               "documents.read_sensitive", "guardian.read_sensitive"}
        ),
    ),
    "DPO": (
        "Data Protection Officer",
        "Audit, retention and data subject request handling.",
        ["register.read", "student.read", "audit.read", "governance.manage", "stats.read", "export.aggregate",
         "documents.read", "alumni.read"],
    ),
    "AUDITOR": ("Auditor (read-only)", "Read-only access to the audit trail and statistics.", ["audit.read", "stats.read"]),
}

# Permissions that a TEACHER may only exercise for students in classes they are assigned to.
CLASS_LIMITED_FOR_TEACHERS = {"attendance.record", "academic.record"}
