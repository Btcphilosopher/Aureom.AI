"""Error types used across the core layer.

Every error carries a short, user-presentable ``message`` (already safe to
show: no plaintext, passphrases or key material) and an optional
``diagnostic`` string, which is passed through :func:`redact` before it is
stored.  Errors must survive pickling because operations run in a supervised
child process (see :mod:`london_cipher.core.isolation`).
"""

from __future__ import annotations

from .redact import redact


class LCError(Exception):
    """Base class for London Cipher errors."""

    code = "error"

    def __init__(self, message: str, diagnostic: str | None = None, **details):
        super().__init__(message)
        self.message = message
        self.diagnostic = redact(diagnostic) if diagnostic else None
        self.details = details

    def __reduce__(self):  # keep subclass + attributes across processes
        return (_rebuild_error, (self.__class__, self.message, self.diagnostic, self.details))

    def __str__(self) -> str:
        return self.message


def _rebuild_error(cls, message, diagnostic, details):
    err = cls.__new__(cls)
    Exception.__init__(err, message)
    err.message = message
    err.diagnostic = diagnostic
    err.details = details
    return err


class BackendUnavailable(LCError):
    code = "backend-unavailable"


class InputRejected(LCError):
    """Input failed validation (size limit, path problem, malformed data)."""

    code = "input-rejected"


class PolicyViolation(LCError):
    """A key or option is unsuitable under the documented policy."""

    code = "policy"


class OperationCancelled(LCError):
    code = "cancelled"


class OutputError(LCError):
    code = "output"


class BackendError(LCError):
    """GnuPG/GPGME reported a failure."""

    code = "backend"


class BadPassphrase(BackendError):
    code = "bad-passphrase"


class NoSecretKey(BackendError):
    code = "no-secret-key"


class DecryptionFailed(BackendError):
    """Decryption did not complete; no output is kept."""

    code = "decrypt-failed"


class IntegrityFailure(DecryptionFailed):
    """Ciphertext failed authentication / integrity protection."""

    code = "integrity"


class UnsupportedAlgorithm(BackendError):
    code = "unsupported-algorithm"


class BackendStalled(BackendError):
    """GnuPG exited but the GPGME call did not return; process terminated."""

    code = "stalled"


class KeyNotFound(LCError):
    code = "key-not-found"
