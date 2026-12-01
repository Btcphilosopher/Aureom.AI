"""Plain data models exchanged between the core, the worker process and the UI.

All models are dataclasses made of builtin types so they pickle cleanly
across the process boundary and can be rendered without touching GPGME.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum


def fmt_fingerprint(fpr: str | None) -> str:
    """Group a fingerprint in blocks of four for display (never truncated)."""
    if not fpr:
        return "(unknown)"
    f = fpr.upper()
    groups = [f[i:i + 4] for i in range(0, len(f), 4)]
    if len(groups) == 10:  # v4: conventional 5 + 5 layout
        return " ".join(groups[:5]) + "  " + " ".join(groups[5:])
    return " ".join(groups)


def fmt_time(ts: int | None) -> str:
    if not ts:
        return "never"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


# --------------------------------------------------------------------------
# Keys
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SubkeyInfo:
    fingerprint: str
    keyid: str
    algorithm: str          # GnuPG algorithm string, e.g. "ed25519", "cv25519", "rsa3072"
    algorithm_family: str   # e.g. "EdDSA", "ECDH", "RSA"
    length: int
    curve: str | None
    capabilities: str       # subset of "CSEA"
    created: int
    expires: int            # 0 = does not expire
    revoked: bool
    expired: bool
    invalid: bool
    disabled: bool
    is_primary: bool
    has_secret: bool
    is_cardkey: bool

    @property
    def role(self) -> str:
        roles = []
        if "C" in self.capabilities:
            roles.append("certify")
        if "S" in self.capabilities:
            roles.append("sign")
        if "E" in self.capabilities:
            roles.append("encrypt")
        if "A" in self.capabilities:
            roles.append("authenticate")
        kind = "Primary key" if self.is_primary else "Subkey"
        return f"{kind} ({', '.join(roles) or 'no usage flags'})"

    def usable_for(self, cap: str, now: int | None = None) -> bool:
        now = now or int(time.time())
        if cap not in self.capabilities:
            return False
        if self.revoked or self.invalid or self.disabled or self.expired:
            return False
        if self.expires and self.expires <= now:
            return False
        return True


@dataclass(frozen=True)
class UserIdInfo:
    uid: str
    name: str
    email: str
    comment: str
    revoked: bool
    invalid: bool
    validity: str           # GnuPG validity (web-of-trust), displayed separately


@dataclass(frozen=True)
class KeyInfo:
    fingerprint: str
    uids: tuple[UserIdInfo, ...]
    subkeys: tuple[SubkeyInfo, ...]  # subkeys[0] is the primary key
    has_secret: bool
    revoked: bool
    expired: bool
    invalid: bool
    disabled: bool
    owner_trust: str        # GnuPG owner trust (displayed only; never changed by the app)

    @property
    def primary(self) -> SubkeyInfo:
        return self.subkeys[0]

    @property
    def primary_uid(self) -> UserIdInfo | None:
        for u in self.uids:
            if not u.revoked and not u.invalid:
                return u
        return self.uids[0] if self.uids else None

    @property
    def display_name(self) -> str:
        u = self.primary_uid
        if not u:
            return "(no user ID)"
        return u.name or u.email or u.uid

    @property
    def emails(self) -> list[str]:
        return [u.email.lower() for u in self.uids if u.email]

    @property
    def expires(self) -> int:
        return self.primary.expires

    def encryption_subkeys(self, now: int | None = None) -> list[SubkeyInfo]:
        return [s for s in self.subkeys if s.usable_for("E", now)]

    def signing_subkeys(self, now: int | None = None) -> list[SubkeyInfo]:
        return [s for s in self.subkeys if s.usable_for("S", now)]

    @property
    def status_labels(self) -> list[str]:
        labels = []
        if self.revoked:
            labels.append("REVOKED")
        if self.expired:
            labels.append("EXPIRED")
        if self.invalid:
            labels.append("INVALID")
        if self.disabled:
            labels.append("DISABLED")
        if not labels:
            labels.append("ACTIVE")
        if self.has_secret:
            labels.append("SECRET KEY AVAILABLE")
        return labels


# --------------------------------------------------------------------------
# Key generation
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class KeyProfile:
    id: str
    label: str
    primary_algo: str
    sign_algo: str
    encrypt_algo: str
    advertise_librepgp_aead: bool
    description: str


KEY_PROFILES: dict[str, KeyProfile] = {
    p.id: p
    for p in (
        KeyProfile(
            "gnupg-default",
            "Curve25519 — GnuPG 2.4 default preferences",
            "ed25519", "ed25519", "cv25519", True,
            "Ed25519 certification and signing keys with a Curve25519 (ECDH) encryption subkey, "
            "using GnuPG 2.4's own default preferences. GnuPG 2.4 advertises LibrePGP AEAD (OCB) "
            "support on these keys, so other GnuPG 2.3+ users will send OCB-encrypted messages to "
            "you. Implementations that follow RFC 9580 only (for example Sequoia, OpenPGP.js 6) "
            "cannot read OCB packets if this secret key is later used with them.",
        ),
        KeyProfile(
            "curve25519-interop",
            "Curve25519 — broad interoperability (no OCB preference)",
            "ed25519", "ed25519", "cv25519", False,
            "Same keys as the GnuPG default, but the preference list is set (through GnuPG's own "
            "setpref command) without the LibrePGP AEAD/OCB feature. Senders then use the "
            "integrity-protected SEIPD v1 (MDC) format that every current OpenPGP implementation reads. "
            "Very old software (GnuPG 1.4, pre-2014 tools) cannot use Curve25519 keys at all.",
        ),
        KeyProfile(
            "rsa3072",
            "RSA 3072 — legacy compatibility",
            "rsa3072", "rsa3072", "rsa3072", False,
            "RSA keys are supported by essentially every OpenPGP implementation, including old ones "
            "and many hardware tokens. Keys and signatures are larger and generation is slower than "
            "Curve25519. Preferences are set without the OCB feature for compatibility.",
        ),
        KeyProfile(
            "rsa4096",
            "RSA 4096 — legacy compatibility, larger keys",
            "rsa4096", "rsa4096", "rsa4096", False,
            "As RSA 3072 with larger keys: slower operations and larger signatures. Not a universal "
            "'strongest' choice; it is offered where an organisation's policy requires RSA 4096.",
        ),
    )
}

INTEROP_PREFERENCES = "AES256 AES192 AES SHA512 SHA384 SHA256 SHA224 ZLIB BZIP2 ZIP Uncompressed"


@dataclass
class KeyGenSpec:
    name: str
    email: str = ""
    comment: str = ""
    profile: str = "gnupg-default"
    expires_seconds: int = 2 * 365 * 24 * 3600   # 0 = no expiry
    protect_with_passphrase: bool = True

    def user_id(self) -> str:
        name = self.name.strip()
        uid = name
        if self.comment.strip():
            uid += f" ({self.comment.strip()})"
        if self.email.strip():
            uid += f" <{self.email.strip()}>"
        return uid


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------

@dataclass
class ImportPreview:
    keys: list[KeyInfo]
    contains_secret: bool
    size: int
    warnings: list[str] = field(default_factory=list)


@dataclass
class ImportOutcome:
    considered: int
    imported: int
    unchanged: int
    new_user_ids: int
    new_subkeys: int
    new_signatures: int
    new_revocations: int
    secret_read: int
    secret_imported: int
    secret_unchanged: int
    not_imported: int
    fingerprints: list[str]
    problems: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Signatures and verification
# --------------------------------------------------------------------------

class SigStatus(str, Enum):
    VALID = "valid"
    INVALID = "invalid"
    MISSING_KEY = "missing-key"
    UNSUPPORTED_ALGORITHM = "unsupported-algorithm"
    EXPIRED_KEY = "expired-key"
    REVOKED_KEY = "revoked-key"
    EXPIRED_SIGNATURE = "expired-signature"
    INCOMPLETE = "incomplete"


SIG_STATUS_TEXT = {
    SigStatus.VALID: "Valid signature — the data matches and the signing key was usable",
    SigStatus.INVALID: "INVALID signature — the data or signature has been altered, or the signature is not from this key",
    SigStatus.MISSING_KEY: "Cannot check — the signer's public key is not in this keyring",
    SigStatus.UNSUPPORTED_ALGORITHM: "Cannot check — unsupported algorithm",
    SigStatus.EXPIRED_KEY: "Cryptographically good, but the signing key has EXPIRED",
    SigStatus.REVOKED_KEY: "Cryptographically good, but the signing key has been REVOKED",
    SigStatus.EXPIRED_SIGNATURE: "Cryptographically good, but the signature itself has EXPIRED",
    SigStatus.INCOMPLETE: "Verification incomplete — see diagnostics",
}


class IdentityState(str, Enum):
    """Application-level identity labels (separate from GnuPG's trust model)."""

    UNVERIFIED = "unverified"
    FINGERPRINT_CHECKED = "fingerprint_checked"
    LOCALLY_APPROVED = "locally_approved"
    REVOKED = "revoked"
    EXPIRED = "expired"
    UNKNOWN_KEY = "unknown_key"
    OWN_KEY = "own_key"


IDENTITY_TEXT = {
    IdentityState.UNVERIFIED: "Unverified — the key's claimed identity has not been checked",
    IdentityState.FINGERPRINT_CHECKED: "Fingerprint checked through an independent channel",
    IdentityState.LOCALLY_APPROVED: "Locally approved by you",
    IdentityState.REVOKED: "Key revoked",
    IdentityState.EXPIRED: "Key expired",
    IdentityState.UNKNOWN_KEY: "Unknown key — not in this keyring",
    IdentityState.OWN_KEY: "Your own key — its secret part is in this keyring",
}


@dataclass
class SignatureReport:
    status: SigStatus
    fingerprint: str                 # as reported by GnuPG (signing (sub)key fingerprint or key ID)
    primary_fingerprint: str | None  # primary key fingerprint when the key is known
    claimed_identity: str | None     # user ID on the key - a claim, not a verified identity
    created: int
    expires: int
    pubkey_algo: str
    hash_algo: str
    summary_flags: list[str]
    gnupg_validity: str              # GnuPG web-of-trust validity, shown separately
    key_expired: bool
    key_revoked: bool
    backend_status: str              # GPGME status text for this signature
    identity_state: IdentityState = IdentityState.UNVERIFIED
    identity_note: str = ""

    @property
    def cryptographically_good(self) -> bool:
        return self.status in (SigStatus.VALID, SigStatus.EXPIRED_KEY, SigStatus.REVOKED_KEY, SigStatus.EXPIRED_SIGNATURE)


@dataclass
class VerificationReport:
    signatures: list[SignatureReport]
    complete: bool
    note: str = ""
    data_name: str = ""
    signature_name: str = ""
    diagnostics: str = ""
    plaintext: bytes | None = None   # for signed messages (clearsigned / inline)

    @property
    def signature_present(self) -> bool:
        return bool(self.signatures)


# --------------------------------------------------------------------------
# Encryption / decryption / signing results
# --------------------------------------------------------------------------

@dataclass
class RecipientSummary:
    fingerprint: str
    identity: str
    encryption_subkey: str | None
    identity_state: IdentityState = IdentityState.UNVERIFIED


@dataclass
class EncryptionReport:
    mode: str                            # "public-key" or "passphrase"
    recipients: list[RecipientSummary]
    signed_by: str | None
    armor: bool
    input_name: str
    input_bytes: int
    output_path: str | None = None
    output_bytes: int = 0
    ciphertext: bytes | None = None      # message mode only
    includes_sender: bool = False
    archive_manifest: dict | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class DecryptRecipient:
    keyid: str
    pubkey_algo: str
    status: str                 # backend status for this recipient ("ok", "No secret key", ...)
    known_fingerprint: str | None = None
    known_identity: str | None = None


@dataclass
class DecryptionReport:
    decryption_ok: bool
    integrity_ok: bool
    integrity_detail: str
    cipher: str | None
    symmetric: bool
    recipients: list[DecryptRecipient]
    decrypted_with: str | None
    embedded_filename: str | None
    is_mime: bool
    verification: VerificationReport | None
    output_path: str | None = None
    output_written: bool = False
    bytes_written: int = 0
    plaintext: bytes | None = None
    input_name: str = ""
    diagnostics: str = ""
    looks_like_archive: bool = False

    @property
    def signature_present(self) -> bool:
        return bool(self.verification and self.verification.signatures)


@dataclass
class SignReport:
    signer_fingerprint: str
    mode: str               # "detached" | "clearsign" | "inline"
    armor: bool
    hash_algo: str
    created: int
    input_name: str
    input_bytes: int
    output_path: str | None = None
    signature: bytes | None = None


@dataclass
class PassphraseRequest:
    """Information shown when the backend asks for a passphrase (loopback mode)."""

    uid_hint: str
    info: str
    previous_was_bad: bool
    purpose: str = ""


@dataclass
class OperationProgress:
    done: int
    total: int | None          # None = indeterminate
    phase: str
