from nexus.platform.iam.permissions import PERMISSIONS, ROLES, permissions_for_roles, sod_conflicts


def test_every_role_uses_known_permissions():
    for role in ROLES.values():
        assert role.permissions <= PERMISSIONS.keys(), role.code


def test_no_role_holds_conflicting_decision_rights():
    # A single role must never be able to both originate/structure and approve its own risk.
    for role in ROLES.values():
        decides = {p for p in role.permissions if p.startswith("approval.decide.")}
        assert len(decides) <= 1, f"{role.code} can decide several approval types"
        if decides:
            assert not role.permissions & {"transaction.create", "transaction.structure", "transaction.execute"}, role.code


def test_admin_has_no_business_access():
    perms = ROLES["SYSTEM_ADMIN"].permissions
    assert not any(p.startswith(("transaction.", "client.", "approval.")) for p in perms)


def test_sod_conflicts_detected():
    assert sod_conflicts({"TRADER", "RISK_OFFICER"}) == ["RISK_OFFICER and TRADER are incompatible"]
    assert sod_conflicts({"STRUCTURER", "CREDIT_OFFICER"})
    assert sod_conflicts({"SYSTEM_ADMIN", "EXECUTIVE"}) == ["SYSTEM_ADMIN must not be combined with any other role"]
    assert sod_conflicts({"AUDITOR", "OPERATIONS"})
    assert sod_conflicts({"RISK_OFFICER", "LEGAL_COUNSEL"}) == []
    assert sod_conflicts({"SYSTEM_ADMIN"}) == []


def test_permissions_union():
    perms = permissions_for_roles({"RISK_OFFICER", "LEGAL_COUNSEL"})
    assert {"approval.decide.RISK", "approval.decide.LEGAL", "transaction.document"} <= perms
