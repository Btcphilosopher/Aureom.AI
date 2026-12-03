"""Canonical permission catalogue, role definitions and segregation-of-duties rules.

This module is the single source of truth. The ``0001_foundation`` migration and the seed synchronise the
database tables (``iam.permission``, ``iam.role``, ``iam.role_permission``) from these definitions so the
admin UI can display them, but authorisation decisions always resolve permissions from the database rows
assigned to the user's roles.
"""

from __future__ import annotations

from dataclasses import dataclass

APPROVAL_TYPES = ("RISK", "CREDIT", "LEGAL", "COMPLIANCE")

PERMISSIONS: dict[str, tuple[str, str]] = {
    # code: (category, description)
    "dashboard.view": ("Dashboard", "View the executive dashboard"),
    # Clients
    "client.read": ("Clients", "View client records"),
    "client.read_restricted": ("Clients", "View clients behind an information barrier"),
    "client.create": ("Clients", "Create client records"),
    "client.update": ("Clients", "Update descriptive client data"),
    "client.kyc_manage": ("Clients", "Set KYC status and client activation (compliance function)"),
    # Transaction Record
    "transaction.read": ("Transactions", "View transactions on own desk or owned by self"),
    "transaction.read_all": ("Transactions", "View transactions on all desks"),
    "transaction.create": ("Transactions", "Register new transactions (enquiries)"),
    "transaction.originate": ("Transactions", "Move transactions from origination into structuring"),
    "transaction.structure": ("Transactions", "Amend economic terms; move between structuring and pricing; reopen"),
    "transaction.submit": ("Transactions", "Submit transactions for risk and credit approval"),
    "transaction.document": ("Transactions", "Progress transactions through documentation"),
    "transaction.execute": ("Transactions", "Execute transactions (simulated until venue integration)"),
    "transaction.lifecycle": ("Transactions", "Post-trade lifecycle: maturity, termination, closure"),
    "transaction.cancel": ("Transactions", "Cancel pre-trade transactions"),
    # Approvals
    "approval.read": ("Approvals", "View approval requests"),
    **{f"approval.decide.{t}": ("Approvals", f"Decide {t.lower()} approvals") for t in APPROVAL_TYPES},
    # Governance
    "audit.read": ("Governance", "View the audit log"),
    "audit.verify": ("Governance", "Verify audit-chain integrity"),
    "admin.users.read": ("Administration", "View users"),
    "admin.users.manage": ("Administration", "Create, update and deactivate users; assign roles"),
    "admin.roles.read": ("Administration", "View roles and permissions"),
    # Module workspaces (functionality arrives in later phases; access is defined now)
    "sales.read": ("Modules", "Sales & Origination workspace"),
    "product.read": ("Modules", "Product Marketplace"),
    "structuring.use": ("Modules", "Derivative Structuring"),
    "pricing.read": ("Modules", "Pricing Engine"),
    "execution.read": ("Modules", "Trading & Execution"),
    "contract.read": ("Modules", "Contract Management"),
    "obligation.read": ("Modules", "Obligations Manager"),
    "settlement.read": ("Modules", "Payments & Settlement"),
    "collateral.read": ("Modules", "Collateral Management"),
    "portfolio.read": ("Modules", "Portfolio Management"),
    "risk.read": ("Modules", "Risk Analytics"),
    "compliance.read": ("Modules", "Compliance & Regulatory"),
    "ai.use": ("Modules", "AI Intelligence"),
    "report.read": ("Modules", "Reporting"),
}


@dataclass(frozen=True)
class RoleDef:
    code: str
    name: str
    description: str
    permissions: frozenset[str]


def _role(code: str, name: str, description: str, *perms: str) -> RoleDef:
    unknown = set(perms) - PERMISSIONS.keys()
    if unknown:
        raise ValueError(f"Role {code} references unknown permissions: {sorted(unknown)}")
    return RoleDef(code, name, description, frozenset(perms))


_BUSINESS_READ = ("dashboard.view", "client.read", "transaction.read", "approval.read", "ai.use")

ROLES: dict[str, RoleDef] = {
    r.code: r
    for r in [
        _role(
            "SYSTEM_ADMIN", "System Administrator", "User and access administration. No business decisions.",
            "admin.users.read", "admin.users.manage", "admin.roles.read", "audit.read", "audit.verify",
        ),
        _role(
            "EXECUTIVE", "Executive", "Read-only oversight across desks.",
            *_BUSINESS_READ, "transaction.read_all", "sales.read", "product.read", "pricing.read",
            "execution.read", "contract.read", "obligation.read", "settlement.read", "collateral.read",
            "portfolio.read", "risk.read", "compliance.read", "report.read",
        ),
        _role(
            "RELATIONSHIP_MANAGER", "Relationship Manager", "Client coverage and origination.",
            *_BUSINESS_READ, "client.create", "client.update", "transaction.create", "transaction.originate",
            "transaction.cancel", "sales.read", "product.read", "pricing.read", "contract.read",
            "obligation.read", "portfolio.read", "report.read",
        ),
        _role(
            "SALES", "Derivatives Sales", "Product sales and origination.",
            *_BUSINESS_READ, "transaction.create", "transaction.originate", "transaction.cancel",
            "sales.read", "product.read", "pricing.read",
        ),
        _role(
            "STRUCTURER", "Structurer", "Designs and prices derivative packages; submits for approval.",
            *_BUSINESS_READ, "transaction.read_all", "transaction.create", "transaction.structure",
            "transaction.submit", "transaction.document", "transaction.cancel", "product.read",
            "structuring.use", "pricing.read", "risk.read",
        ),
        _role(
            "QUANT", "Quantitative Analyst", "Model development and pricing analytics.",
            "dashboard.view", "transaction.read", "transaction.read_all", "ai.use", "product.read",
            "structuring.use", "pricing.read", "risk.read",
        ),
        _role(
            "TRADER", "Trader", "Executes and risk-manages transactions on their desk.",
            *_BUSINESS_READ, "transaction.execute", "execution.read", "pricing.read", "risk.read",
            "portfolio.read", "product.read",
        ),
        _role(
            "RISK_OFFICER", "Market Risk Officer", "Independent market-risk approval and limits.",
            *_BUSINESS_READ, "transaction.read_all", "approval.decide.RISK", "risk.read", "pricing.read",
            "portfolio.read", "collateral.read", "report.read",
        ),
        _role(
            "CREDIT_OFFICER", "Credit Risk Officer", "Counterparty credit approval.",
            *_BUSINESS_READ, "transaction.read_all", "approval.decide.CREDIT", "risk.read", "collateral.read",
            "portfolio.read", "report.read",
        ),
        _role(
            "LEGAL_COUNSEL", "Legal Counsel", "Documentation, negotiation and legal approval.",
            *_BUSINESS_READ, "transaction.read_all", "transaction.document", "approval.decide.LEGAL",
            "contract.read", "obligation.read",
        ),
        _role(
            "COMPLIANCE_OFFICER", "Compliance Officer", "Regulatory and conduct approval; information barriers.",
            *_BUSINESS_READ, "client.read_restricted", "client.kyc_manage", "transaction.read_all",
            "approval.decide.COMPLIANCE",
            "compliance.read", "contract.read", "audit.read", "audit.verify", "report.read",
        ),
        _role(
            "OPERATIONS", "Operations", "Post-trade lifecycle, settlement and collateral.",
            *_BUSINESS_READ, "transaction.read_all", "transaction.lifecycle", "execution.read",
            "contract.read", "obligation.read", "settlement.read", "collateral.read", "portfolio.read",
        ),
        _role(
            "AUDITOR", "Internal Auditor", "Independent read-only access including the audit log.",
            "dashboard.view", "client.read", "client.read_restricted", "transaction.read",
            "transaction.read_all", "approval.read", "audit.read", "audit.verify", "admin.users.read",
            "admin.roles.read", "compliance.read", "report.read", "contract.read", "obligation.read",
            "settlement.read", "collateral.read", "portfolio.read", "risk.read",
        ),
    ]
}

# Roles that may never be held by the same person.
_SOD_PAIRS: set[frozenset[str]] = {
    frozenset(p)
    for p in [
        ("TRADER", "RISK_OFFICER"),
        ("TRADER", "CREDIT_OFFICER"),
        ("TRADER", "OPERATIONS"),
        ("TRADER", "COMPLIANCE_OFFICER"),
        ("STRUCTURER", "RISK_OFFICER"),
        ("STRUCTURER", "CREDIT_OFFICER"),
        ("RELATIONSHIP_MANAGER", "CREDIT_OFFICER"),
        ("SALES", "CREDIT_OFFICER"),
        ("SALES", "COMPLIANCE_OFFICER"),
        ("RELATIONSHIP_MANAGER", "COMPLIANCE_OFFICER"),
        ("STRUCTURER", "COMPLIANCE_OFFICER"),
    ]
}
# Roles that must be held alone (independence of administration and audit).
_EXCLUSIVE_ROLES = {"SYSTEM_ADMIN", "AUDITOR"}


def sod_conflicts(role_codes: set[str]) -> list[str]:
    """Return human-readable descriptions of segregation-of-duties conflicts in a role set."""
    problems: list[str] = []
    for role in sorted(_EXCLUSIVE_ROLES & role_codes):
        if len(role_codes) > 1:
            problems.append(f"{role} must not be combined with any other role")
    for pair in _SOD_PAIRS:
        if pair <= role_codes:
            a, b = sorted(pair)
            problems.append(f"{a} and {b} are incompatible")
    return sorted(problems)


def permissions_for_roles(role_codes: set[str]) -> frozenset[str]:
    perms: set[str] = set()
    for code in role_codes:
        perms |= ROLES[code].permissions
    return frozenset(perms)
