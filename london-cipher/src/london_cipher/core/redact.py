"""Redaction helpers for diagnostics and logs.

Diagnostic logs must not contain plaintext, passphrases, secret keys or
unnecessary personal identifiers.  The primary control is that the code never
passes such values to the logger.  This module is a second line of defence:
it scrubs armoured OpenPGP blocks, e-mail addresses, the user's home
directory, things that look like passphrase assignments, and shortens long
hexadecimal identifiers.
"""

from __future__ import annotations

import logging
import os
import re

_ARMOR_RE = re.compile(
    r":?-----BEGIN PGP [A-Z ,0-9/]+-----.*?(?:-----END PGP [A-Z ,0-9/]+-----|\Z)",
    re.DOTALL,
)
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(pass(?:phrase|word)?|secret|pin|token)\b(\s*[:=]\s*)(\S+)"
)
_LONG_HEX_RE = re.compile(r"\b[0-9A-Fa-f]{16,64}\b")
# A user ID in GnuPG diagnostics is quoted: "Name <mail>"
_QUOTED_UID_RE = re.compile(r'"[^"\n]{1,200}<[^>\n]{1,200}>"')


def shorten_hex(match: re.Match) -> str:
    value = match.group(0)
    return "…" + value[-8:].upper()


def redact(text: str | None, *, keep_fingerprints: bool = False) -> str:
    """Return ``text`` with sensitive content removed.

    ``keep_fingerprints`` leaves long hex identifiers untouched (used for
    user-facing backend diagnostics, where full fingerprints are required).
    """
    if not text:
        return ""
    out = str(text)
    out = _ARMOR_RE.sub("[armoured OpenPGP block redacted]", out)
    out = _SECRET_ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", out)
    out = _QUOTED_UID_RE.sub('"[user id redacted]"', out)
    out = _EMAIL_RE.sub("[email redacted]", out)
    home = os.path.expanduser("~")
    if home and home not in ("/", "~") and len(home) > 1:
        out = out.replace(home, "~")
    if not keep_fingerprints:
        out = _LONG_HEX_RE.sub(shorten_hex, out)
    return out


def redact_for_display(text: str | None) -> str:
    """Lighter redaction for diagnostics shown to the user on screen: removes
    armoured blocks and secret-looking assignments, keeps user IDs and full
    fingerprints (which the user needs to interpret the result)."""
    if not text:
        return ""
    out = _ARMOR_RE.sub("[armoured OpenPGP block removed]", str(text))
    return _SECRET_ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}[redacted]", out)


class RedactingFilter(logging.Filter):
    """Logging filter that redacts every record's rendered message."""

    def filter(self, record: logging.LogRecord) -> bool:  # pragma: no branch
        try:
            rendered = record.getMessage()
        except Exception:  # malformed format args - never leak them
            rendered = str(record.msg)
        record.msg = redact(rendered)
        record.args = ()
        if record.exc_info:
            # Render the traceback now, redacted, and drop the live exc_info
            # (tracebacks do not include local variable values, but the
            # exception message itself might).
            formatter = logging.Formatter()
            record.exc_text = redact(formatter.formatException(record.exc_info))
            record.exc_info = None
        return True


def install_redacting_logging(log_file: str | None = None, level: int = logging.INFO) -> logging.Logger:
    """Configure the ``london_cipher`` logger with redaction on every handler."""
    logger = logging.getLogger("london_cipher")
    logger.setLevel(level)
    logger.propagate = False
    for h in list(logger.handlers):
        logger.removeHandler(h)
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        fd = os.open(log_file, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.close(fd)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    for h in handlers:
        h.addFilter(RedactingFilter())
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(h)
    return logger
