"""What each role may do. A role includes everything the roles before it may do."""

from __future__ import annotations

from typing import Literal

Role = Literal["viewer", "engineer", "reviewer", "admin"]
ROLES: tuple[Role, ...] = ("viewer", "engineer", "reviewer", "admin")

PERMISSIONS: dict[str, Role] = {
    "read": "viewer",
    "converse": "engineer",
    "edit_model": "engineer",
    "run_study": "engineer",
    "write_records": "engineer",
    "import_data": "engineer",
    "review": "reviewer",
    "manage_connectors": "admin",
    "manage_users": "admin",
    "manage_organisation": "admin",
    "read_audit": "admin",
}


def allowed(role: str, permission: str) -> bool:
    return ROLES.index(role) >= ROLES.index(PERMISSIONS[permission])  # type: ignore[arg-type]


# --- Engineering maturity ---

MATURITY = ("conceptual", "preliminary", "simulated", "validated", "independently_reviewed", "operationally_approved", "certified")
MEANING = {
    "conceptual": "An idea with assumed values. No study of it has passed its checks yet.",
    "preliminary": "Main sizes are given by somebody. No study of this version has passed its checks yet.",
    "simulated": "A study of this version ran and passed its checks.",
    "validated": "A named engineer has compared the results with independent calculations or measurements.",
    "independently_reviewed": "A reviewer who did not write this version has reviewed it.",
    "operationally_approved": "An authorised person has approved it for operational use.",
    "certified": "A certification body has issued a certificate, whose reference is recorded.",
}
BY_PEOPLE = MATURITY[3:]


def rank(level: str) -> int:
    return MATURITY.index(level)
