"""Additional isolated operations: backup restore verification.

Registered into :data:`london_cipher.core.ops.OPERATIONS` on import.
"""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field

from .backend import Backend, BackendConfig, Channel, convert_key, disposable_keyring
from .errors import InputRejected, LCError
from .ops import KEY_IMPORT_LIMIT, register

import gpg  # noqa: E402
from gpg import constants as C  # noqa: E402


@dataclass
class RestoreCheck:
    name: str
    ok: bool
    detail: str


@dataclass
class RestoreReport:
    fingerprints: list[str]
    checks: list[RestoreCheck] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)


@register("verify_backup")
def verify_backup(backend: Backend, channel: Channel, *, secret_key_path: str,
                  expected_fingerprint: str | None = None) -> RestoreReport:
    """Restore a protected secret-key backup into a *temporary* keyring and
    prove it works with a round trip (encrypt -> decrypt, sign -> verify).
    The temporary keyring is shut down and removed afterwards."""
    size = os.path.getsize(secret_key_path)
    if size > KEY_IMPORT_LIMIT:
        raise InputRejected("The backup file is larger than the key import limit.")
    with open(secret_key_path, "rb") as f:
        data = f.read()
    report = RestoreReport(fingerprints=[])
    with disposable_keyring(prefix="lc-restore-") as home:
        tb = Backend(BackendConfig(str(home), backend.config.passphrase_mode, True), channel)
        ctx = tb.context()
        try:
            ctx.op_import(gpg.Data(data))
        except Exception as exc:
            raise tb.map_error(exc, operation="import", diagnostics=tb.diagnostics(ctx)) from None
        r = ctx.op_import_result()
        secret_keys = [convert_key(k) for k in tb.context().keylist(secret=True)]
        report.checks.append(RestoreCheck(
            "Import into temporary keyring", r.secret_imported > 0 and bool(secret_keys),
            f"{r.secret_imported} secret key(s) imported, {r.imported} public key(s)."))
        if not secret_keys:
            return report
        key = secret_keys[0]
        report.fingerprints = [k.fingerprint for k in secret_keys]
        if expected_fingerprint:
            match = expected_fingerprint.upper() in report.fingerprints
            report.checks.append(RestoreCheck("Fingerprint matches the key that was backed up", match,
                                              key.fingerprint))
        probe = secrets.token_bytes(48)
        try:
            ectx = tb.context()
            pub = ectx.get_key(key.fingerprint)
            cipher = gpg.Data()
            ectx.op_encrypt([pub], C.ENCRYPT_ALWAYS_TRUST | C.ENCRYPT_NO_ENCRYPT_TO, gpg.Data(probe), cipher)
            cipher.seek(0, os.SEEK_SET)
            ct = cipher.read()
            dctx = tb.context()
            plain = gpg.Data()
            dctx.op_decrypt_ext(0, gpg.Data(ct), plain)
            plain.seek(0, os.SEEK_SET)
            ok = plain.read() == probe
            report.checks.append(RestoreCheck("Encrypt to restored key, decrypt with restored secret key", ok,
                                              "Round trip matched." if ok else "Decrypted data did not match."))
        except LCError:
            raise
        except Exception as exc:
            err = tb.map_error(exc, operation="decrypt", diagnostics="")
            report.checks.append(RestoreCheck("Encrypt/decrypt round trip", False, err.message))
            return report
        try:
            sctx = tb.context(armor=True)
            sctx.signers = [sctx.get_key(key.fingerprint, secret=True)]
            sig = gpg.Data()
            sctx.op_sign(gpg.Data(probe), sig, C.SIG_MODE_DETACH)
            sig.seek(0, os.SEEK_SET)
            sig_bytes = sig.read()
            vctx = tb.context()
            vctx.op_verify(gpg.Data(sig_bytes), gpg.Data(probe), None)
            vres = vctx.op_verify_result()
            good = bool(vres.signatures) and all(s.status == 0 for s in vres.signatures)
            report.checks.append(RestoreCheck("Sign with restored key, verify signature", good,
                                              "Signature verified." if good else "Verification failed."))
        except LCError:
            raise
        except Exception as exc:
            err = tb.map_error(exc, operation="sign", diagnostics="")
            report.checks.append(RestoreCheck("Sign/verify round trip", False, err.message))
    return report
