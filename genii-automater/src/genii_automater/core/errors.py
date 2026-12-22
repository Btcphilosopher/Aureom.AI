"""Error taxonomy. The executor decides retry, suspension and failure from the error's type alone."""

from __future__ import annotations

from typing import Any


class GeniiError(Exception):
    """Base class. ``code`` is stable and safe to show through the API."""

    code = "error"

    def __init__(self, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail


class TransientError(GeniiError):
    """A failure that happened before any side effect and may succeed if tried again."""

    code = "transient"


class StepTimeout(TransientError):
    code = "timeout"


class ValidationFailed(GeniiError):
    code = "validation_failed"


class VerificationFailed(GeniiError):
    """The step ran but its result did not check out."""

    code = "verification_failed"


class PermissionDenied(GeniiError):
    code = "permission_denied"


class DuplicateOperation(GeniiError):
    """An identical commit has already been made."""

    code = "duplicate_operation"


class OutcomeUnknown(GeniiError):
    """A commit was started and never confirmed. It must be checked by a person, never repeated blindly."""

    code = "outcome_unknown"


class NotConfigured(GeniiError):
    """A connector, credential or optional component is unavailable."""

    code = "not_configured"


class NotFound(GeniiError):
    code = "not_found"


class Conflict(GeniiError):
    code = "conflict"


class PlanningFailed(GeniiError):
    code = "planning_failed"


class HumanInterventionRequired(GeniiError):
    """CAPTCHA, MFA, sign-in or consent. GENII never tries to get past these."""

    code = "human_intervention_required"
