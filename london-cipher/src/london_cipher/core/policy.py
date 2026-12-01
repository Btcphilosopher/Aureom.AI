"""Documented key-suitability policy.

GnuPG decides which *subkey* it uses; this policy decides whether London
Cipher will offer a key at all, and what it must warn about.  It is applied
before any operation runs, so an unsuitable key is refused with a reason
rather than failing deep inside the backend.

Encryption recipients - blocking conditions:
  * primary key revoked, expired, invalid or disabled;
  * no encryption-capable subkey that is itself unrevoked, unexpired and valid;
  * RSA/ElGamal/DSA encryption keys shorter than 2048 bits.

Encryption recipients - warnings (shown in the pre-execution review):
  * the application identity state is "Unverified";
  * the key expires within 30 days;
  * several keys in the keyring claim the same e-mail address.

Signing keys - blocking conditions:
  * no secret key available for a usable signing (sub)key;
  * the key is revoked, expired, invalid or disabled.

GnuPG's own web-of-trust validity is displayed but is *not* used to gate
encryption (the app passes GPGME_ENCRYPT_ALWAYS_TRUST only after this policy
and an explicit user review).  It never modifies GnuPG owner trust.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .models import IdentityState, KeyInfo, SubkeyInfo

MIN_RSA_BITS = 2048
EXPIRY_WARNING_SECONDS = 30 * 24 * 3600
_WEAK_FAMILIES = ("RSA", "ELG", "ElGamal", "DSA")


@dataclass
class KeyAssessment:
    fingerprint: str
    usable: bool
    reasons: list[str] = field(default_factory=list)    # blocking
    warnings: list[str] = field(default_factory=list)   # non-blocking
    subkeys: list[SubkeyInfo] = field(default_factory=list)


def _blocking_key_state(key: KeyInfo, now: int) -> list[str]:
    reasons = []
    if key.revoked:
        reasons.append("The key has been revoked by its owner.")
    if key.expired or (key.primary.expires and key.primary.expires <= now):
        reasons.append("The key has expired.")
    if key.invalid:
        reasons.append("GnuPG reports the key as invalid.")
    if key.disabled:
        reasons.append("The key is disabled in this keyring.")
    return reasons


def _is_weak(sk: SubkeyInfo) -> bool:
    fam = (sk.algorithm_family or "").upper()
    return any(fam.startswith(w.upper()) for w in _WEAK_FAMILIES) and 0 < sk.length < MIN_RSA_BITS


def assess_recipient(key: KeyInfo, *, identity_state: IdentityState = IdentityState.UNVERIFIED,
                     same_email_keys: int = 0, now: int | None = None) -> KeyAssessment:
    now = now or int(time.time())
    a = KeyAssessment(fingerprint=key.fingerprint, usable=False)
    a.reasons.extend(_blocking_key_state(key, now))
    enc = [s for s in key.encryption_subkeys(now) if not _is_weak(s)]
    weak = [s for s in key.encryption_subkeys(now) if _is_weak(s)]
    if weak and not enc:
        a.reasons.append(f"The encryption key is too short ({weak[0].length} bits; minimum {MIN_RSA_BITS}).")
    elif not enc and not a.reasons:
        caps = [s for s in key.subkeys if "E" in s.capabilities]
        if not caps:
            a.reasons.append("The key has no encryption subkey (it can only sign/certify).")
        else:
            a.reasons.append("All encryption subkeys are revoked, expired or invalid.")
    a.subkeys = enc
    if not a.reasons:
        a.usable = True
        if identity_state not in (IdentityState.FINGERPRINT_CHECKED, IdentityState.LOCALLY_APPROVED,
                                  IdentityState.OWN_KEY):
            a.warnings.append("Identity not verified: you have not confirmed this fingerprint "
                              "through an independent channel.")
        soonest = min((s.expires for s in [key.primary, *enc] if s.expires), default=0)
        if soonest and soonest - now < EXPIRY_WARNING_SECONDS:
            a.warnings.append("The key (or its encryption subkey) expires within 30 days.")
        if same_email_keys > 1:
            a.warnings.append(f"{same_email_keys} keys in this keyring claim the same e-mail address. "
                              "Check that this is the fingerprint you intend.")
    return a


def assess_signer(key: KeyInfo, now: int | None = None) -> KeyAssessment:
    now = now or int(time.time())
    a = KeyAssessment(fingerprint=key.fingerprint, usable=False)
    a.reasons.extend(_blocking_key_state(key, now))
    sign = [s for s in key.signing_subkeys(now) if s.has_secret]
    if not key.has_secret:
        a.reasons.append("No secret key is available for this key in the keyring.")
    elif not sign and not a.reasons:
        a.reasons.append("No usable signing (sub)key with an available secret part.")
    a.subkeys = sign
    a.usable = not a.reasons
    return a
