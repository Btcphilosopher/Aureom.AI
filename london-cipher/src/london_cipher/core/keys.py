"""Key management against a keyring (trusted inputs only).

Operations on untrusted data (previewing/importing key blocks, applying a
revocation certificate from a file) run through the isolated worker; see
:mod:`london_cipher.core.service`.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .backend import Backend, BackendConfig, Channel, convert_key, normalize_fingerprint
from .errors import BackendError, InputRejected, KeyNotFound, LCError, PolicyViolation
from .models import INTEROP_PREFERENCES, KEY_PROFILES, KeyGenSpec, KeyInfo

import gpg  # noqa: E402
from gpg import constants as C  # noqa: E402

_EMAIL_RE = re.compile(r"^[^@\s<>()]+@[^@\s<>()]+\.[^@\s<>()]+$")


class KeyManager:
    def __init__(self, config: BackendConfig, channel: Channel | None = None):
        self.config = config
        self.channel = channel or Channel()

    def _backend(self, channel: Channel | None = None) -> Backend:
        return Backend(self.config, channel or self.channel)

    # ------------------------------------------------------------------
    # Listing
    # ------------------------------------------------------------------
    def list_keys(self) -> list[KeyInfo]:
        b = self._backend()
        ctx = b.context()
        mode = C.KEYLIST_MODE_LOCAL | C.KEYLIST_MODE_WITH_SECRET
        keys = [convert_key(k) for k in ctx.keylist(mode=mode)]
        keys.sort(key=lambda k: (not k.has_secret, k.display_name.lower()))
        return keys

    def get(self, fingerprint: str) -> KeyInfo:
        fpr = normalize_fingerprint(fingerprint)
        ctx = self._backend().context()
        ctx.set_keylist_mode(C.KEYLIST_MODE_LOCAL | C.KEYLIST_MODE_WITH_SECRET)
        try:
            k = ctx.get_key(fpr, secret=False)
        except Exception:
            raise KeyNotFound(f"Key {fpr} is not in this keyring.") from None
        if k.fpr.upper() != fpr:
            raise KeyNotFound("Key lookup did not return the exact fingerprint requested.")
        info = convert_key(k)
        if not info.has_secret:
            try:
                info = convert_key(ctx.get_key(fpr, secret=True))
            except Exception:
                pass
        return info

    def keys_for_email(self, email: str) -> list[KeyInfo]:
        email = email.strip().lower()
        return [k for k in self.list_keys() if email in k.emails]

    def own_keys(self) -> list[KeyInfo]:
        return [k for k in self.list_keys() if k.has_secret]

    # ------------------------------------------------------------------
    # Generation
    # ------------------------------------------------------------------
    @staticmethod
    def validate_spec(spec: KeyGenSpec) -> None:
        name = spec.name.strip()
        if not name:
            raise InputRejected("A display name is required.")
        for field_name, value in (("name", name), ("email", spec.email), ("comment", spec.comment)):
            if any(c in value for c in "<>()\n\r\x00"):
                raise InputRejected(f"The {field_name} contains characters that are not allowed in a user ID.")
        if spec.email.strip() and not _EMAIL_RE.match(spec.email.strip()):
            raise InputRejected("The e-mail identifier does not look like an address (name@domain).")
        if spec.profile not in KEY_PROFILES:
            raise InputRejected("Unknown key profile.")
        if spec.expires_seconds < 0:
            raise InputRejected("Expiry must be in the future or 'never'.")

    def generate(self, spec: KeyGenSpec, channel: Channel | None = None) -> KeyInfo:
        """Create primary (certify) + signing subkey + encryption subkey.

        The passphrase is requested by GnuPG itself (pinentry through
        gpg-agent, or the loopback callback).  Passing no passphrase is only
        possible with ``protect_with_passphrase=False``, which the UI gates
        behind an explicit warning.
        """
        self.validate_spec(spec)
        profile = KEY_PROFILES[spec.profile]
        b = self._backend(channel)
        ctx = b.context()
        expires = spec.expires_seconds > 0
        pw = True if spec.protect_with_passphrase else None
        try:
            res = ctx.create_key(spec.user_id(), algorithm=profile.primary_algo,
                                 expires_in=spec.expires_seconds if expires else 0, expires=expires,
                                 certify=True, passphrase=pw, force=True)
            fpr = res.fpr.upper()
            key = ctx.get_key(fpr, secret=True)
            ctx.create_subkey(key, algorithm=profile.sign_algo, expires_in=spec.expires_seconds if expires else 0,
                              expires=expires, sign=True, passphrase=pw)
            key = ctx.get_key(fpr, secret=True)
            ctx.create_subkey(key, algorithm=profile.encrypt_algo,
                              expires_in=spec.expires_seconds if expires else 0, expires=expires,
                              encrypt=True, passphrase=pw)
        except LCError:
            raise
        except Exception as exc:
            raise b.map_error(exc, operation="key generation", diagnostics=b.diagnostics(ctx)) from None
        if not profile.advertise_librepgp_aead:
            self._set_interop_preferences(fpr, channel)
        return self.get(fpr)

    def _set_interop_preferences(self, fpr: str, channel: Channel | None = None) -> None:
        """Use GnuPG's own ``setpref`` to publish a preference list without
        the LibrePGP AEAD (OCB) feature; MDC (SEIPD v1) stays advertised."""
        b = self._backend(channel)
        ctx = b.context()
        key = ctx.get_key(fpr, secret=True)
        state = {"sent": False}

        def edit(status, args, hook=None):
            if status == "GET_LINE" and args == "keyedit.prompt":
                if not state["sent"]:
                    state["sent"] = True
                    return "setpref " + INTEROP_PREFERENCES
                return "save"
            if status == "GET_BOOL" and args in ("keyedit.setpref.okay", "keyedit.save.okay"):
                return "y"
            return None

        try:
            ctx.interact(key, edit)
        except LCError:
            raise
        except Exception as exc:
            raise b.map_error(exc, operation="setting key preferences", diagnostics=b.diagnostics(ctx)) from None

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------
    def export_public(self, fingerprints: list[str], *, armor: bool = True, minimal: bool = False) -> bytes:
        ctx = self._backend().context(armor=armor)
        fprs = [normalize_fingerprint(f) for f in fingerprints]
        for f in fprs:
            self.get(f)
        sink = gpg.Data()
        mode = C.EXPORT_MODE_MINIMAL if minimal else 0
        ctx.op_export_ext(fprs, mode, sink)
        sink.seek(0, os.SEEK_SET)
        data = sink.read()
        if not data:
            raise KeyNotFound("Nothing was exported.")
        return data

    def export_secret(self, fingerprint: str, channel: Channel | None = None) -> bytes:
        """Export a secret key in GnuPG's protected transferable format.

        GnuPG asks for the key's passphrase (and re-protects the export with
        it).  The caller (UI) must have obtained a deliberate confirmation and
        reviewed the destination before calling this."""
        fpr = normalize_fingerprint(fingerprint)
        info = self.get(fpr)
        if not info.has_secret:
            raise PolicyViolation("There is no secret key for this fingerprint in the keyring.")
        b = self._backend(channel)
        ctx = b.context(armor=True)
        try:
            data = ctx.key_export_secret(fpr)
        except LCError:
            raise
        except Exception as exc:
            raise b.map_error(exc, operation="secret key export", diagnostics=b.diagnostics(ctx)) from None
        if not data:
            raise BackendError("GnuPG exported no secret key data.")
        return data

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def set_expiry(self, fingerprint: str, expires_seconds: int, *, subkeys: str = "all",
                   channel: Channel | None = None) -> KeyInfo:
        """Change expiry (``expires_seconds`` from now; 0 = never).

        ``subkeys``: "primary" (primary only), "all" (primary and every
        unrevoked subkey)."""
        fpr = normalize_fingerprint(fingerprint)
        info = self.get(fpr)
        if not info.has_secret:
            raise PolicyViolation("Only keys with a secret part in this keyring can change their expiry.")
        if info.revoked:
            raise PolicyViolation("A revoked key cannot be extended.")
        b = self._backend(channel)
        ctx = b.context()
        key = ctx.get_key(fpr, secret=True)
        try:
            ctx.op_setexpire(key, int(expires_seconds), None, 0)
            if subkeys == "all":
                subs = "\n".join(s.fingerprint for s in info.subkeys[1:] if not s.revoked)
                if subs:
                    ctx.op_setexpire(key, int(expires_seconds), subs, 0)
        except LCError:
            raise
        except Exception as exc:
            raise b.map_error(exc, operation="expiry change", diagnostics=b.diagnostics(ctx)) from None
        return self.get(fpr)

    def revocation_certificate_path(self, fingerprint: str) -> Path | None:
        """Path of the certificate GnuPG created automatically at key generation."""
        fpr = normalize_fingerprint(fingerprint)
        p = Path(self.config.home) / "openpgp-revocs.d" / f"{fpr}.rev"
        return p if p.is_file() else None

    @staticmethod
    def prepare_revocation_certificate(text: bytes) -> tuple[bytes, bool]:
        """Return importable certificate bytes and whether GnuPG's
        accidental-import guard (a leading ':' on the armour header) was found.

        The caller must only strip the guard after explicit user confirmation."""
        if len(text) > 64 * 1024:
            raise InputRejected("Too large for a revocation certificate.")
        guarded = b":-----BEGIN PGP PUBLIC KEY BLOCK-----" in text
        if guarded:
            text = text.replace(b":-----BEGIN PGP PUBLIC KEY BLOCK-----", b"-----BEGIN PGP PUBLIC KEY BLOCK-----", 1)
        if b"-----BEGIN PGP PUBLIC KEY BLOCK-----" not in text and not (text[:1] and text[0] & 0x80):
            raise InputRejected("This does not look like an OpenPGP revocation certificate.")
        return text, guarded

    def delete(self, fingerprint: str, *, include_secret: bool) -> None:
        """Delete a key from *this keyring only*.  Does not revoke it anywhere."""
        fpr = normalize_fingerprint(fingerprint)
        info = self.get(fpr)
        if info.has_secret and not include_secret:
            raise PolicyViolation("This key has a secret part; confirm secret-key deletion explicitly.")
        b = self._backend()
        ctx = b.context()
        key = ctx.get_key(fpr, secret=False)
        flags = C.DELETE_FORCE | (C.DELETE_ALLOW_SECRET if include_secret else 0)
        try:
            ctx.op_delete_ext(key, flags)
        except Exception as exc:
            raise b.map_error(exc, operation="key deletion", diagnostics=b.diagnostics(ctx)) from None
