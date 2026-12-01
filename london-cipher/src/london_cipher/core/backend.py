"""GnuPG access through the official GPGME Python binding (``gpg``).

This module is the only place that creates GPGME contexts.  It also hosts
the *narrowly scoped* subprocess adapter for the few capabilities GPGME does
not expose (stopping/reloading a keyring's gpg-agent and listing the
backend's algorithm configuration).  That adapter:

* resolves executables from GPGME's own configuration (``gpgme_get_dirinfo``),
  never from ``PATH``;
* passes structured argument lists (no shell, no interpolation);
* runs with a minimal environment and a timeout;
* never passes passphrases or key material on the command line.
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from .errors import (
    BackendError,
    BackendUnavailable,
    BadPassphrase,
    InputRejected,
    IntegrityFailure,
    NoSecretKey,
    OperationCancelled,
    PolicyViolation,
    UnsupportedAlgorithm,
)
from .models import KeyInfo, PassphraseRequest, SubkeyInfo, UserIdInfo
from .paths import ensure_private_dir
from .redact import redact

log = logging.getLogger(__name__)

try:  # The binding is imported lazily-friendly so the UI can report its absence.
    import gpg  # type: ignore
    import gpg.gpgme as _gpgme  # type: ignore
    from gpg import constants as C  # type: ignore
    from gpg import errors as E  # type: ignore
except Exception as _exc:  # pragma: no cover - environment dependent
    gpg = None
    _IMPORT_ERROR = _exc
else:
    _IMPORT_ERROR = None


def require_binding() -> None:
    if gpg is None:
        raise BackendUnavailable(
            "The GPGME Python binding ('gpg' package) is not installed or failed to load. "
            "See docs/SETUP.md.",
            diagnostic=repr(_IMPORT_ERROR),
        )


VALIDITY_NAMES = {0: "unknown", 1: "undefined", 2: "never", 3: "marginal", 4: "full", 5: "ultimate"}

# Settings written to a *managed* application keyring.  They keep GnuPG from
# reaching the network implicitly; every network feature must be explicit.
MANAGED_GPG_CONF = """\
# This file is managed by London Cipher for its dedicated application keyring.
# It keeps the keyring offline: no automatic key retrieval or discovery.
no-auto-key-retrieve
no-auto-key-import
auto-key-locate local
"""


@dataclass(frozen=True)
class BackendConfig:
    home: str
    passphrase_mode: str = "loopback"   # "loopback" (in-app dialog) or "agent" (gpg-agent pinentry)
    offline: bool = True


# --------------------------------------------------------------------------
# Channels: progress, cancellation and passphrase brokering for operations
# --------------------------------------------------------------------------

class Channel:
    """Interface between a running operation and whoever supervises it."""

    cancelled = False

    def progress(self, done: int, total: int | None, phase: str) -> None:  # pragma: no cover
        pass

    def check_cancel(self) -> None:
        if self.cancelled:
            raise OperationCancelled("Operation cancelled.")

    def passphrase(self, request: PassphraseRequest) -> str | None:  # pragma: no cover
        return None

    def status(self, keyword: str, args: str) -> None:  # pragma: no cover
        pass


class LocalChannel(Channel):
    """In-process channel (used for trusted, bounded operations and tests)."""

    def __init__(self, *, progress=None, passphrase=None, cancel_event: threading.Event | None = None):
        self._progress = progress
        self._passphrase = passphrase
        self._cancel = cancel_event
        self.statuses: list[tuple[str, str]] = []

    @property
    def cancelled(self):  # type: ignore[override]
        return bool(self._cancel and self._cancel.is_set())

    def progress(self, done, total, phase):
        if self._progress:
            self._progress(done, total, phase)

    def passphrase(self, request):
        return self._passphrase(request) if self._passphrase else None

    def status(self, keyword, args):
        self.statuses.append((keyword, args))


# --------------------------------------------------------------------------
# Context factory
# --------------------------------------------------------------------------

class Backend:
    def __init__(self, config: BackendConfig, channel: Channel | None = None):
        require_binding()
        self.config = config
        self.channel = channel or Channel()
        self.statuses: list[tuple[str, str]] = []
        self.passphrase_requests = 0
        self.last_passphrase_cancelled = False

    def context(self, *, armor: bool = False, textmode: bool = False) -> "gpg.Context":
        ctx = gpg.Context(home_dir=self.config.home, armor=armor, textmode=textmode,
                          offline=self.config.offline)
        if self.config.passphrase_mode == "loopback":
            ctx.pinentry_mode = C.PINENTRY_MODE_LOOPBACK
            ctx.set_passphrase_cb(self._passphrase_cb)
        else:
            ctx.pinentry_mode = C.PINENTRY_MODE_DEFAULT
        # NOTE: GPGME's "full-status" flag is deliberately NOT enabled.  The
        # Python binding decodes status arguments as strict UTF-8 and aborts
        # the whole operation on failure, and full status forwards attacker-
        # controlled bytes (e.g. binary signature notations, non-UTF-8 user
        # IDs).  The default forwarding still delivers gpg's FAILURE lines;
        # everything else is read from GPGME's result structures.
        ctx.set_status_cb(self._status_cb)
        return ctx

    def _status_cb(self, keyword, args, hook=None):
        if keyword:
            self.statuses.append((keyword, args or ""))
            self.channel.status(keyword, args or "")

    def _passphrase_cb(self, hint, desc, prev_bad, hook=None):
        self.passphrase_requests += 1
        req = PassphraseRequest(uid_hint=hint or "", info=desc or "", previous_was_bad=bool(prev_bad))
        value = self.channel.passphrase(req)
        if value is None:
            self.last_passphrase_cancelled = True
            raise OperationCancelled("Passphrase entry was cancelled.")
        return value

    def status_seen(self, keyword: str) -> bool:
        return any(k == keyword for k, _ in self.statuses)

    def diagnostics(self, ctx) -> str:
        """gpg's own diagnostic output for the last operation (GPGME_AUDITLOG_DIAG)."""
        try:
            d = gpg.Data()
            _gpgme.gpgme_op_getauditlog(ctx.wrapped, d.wrapped, C.AUDITLOG_DIAG)
            d.seek(0, os.SEEK_SET)
            raw = d.read()
            return raw.decode("utf-8", errors="replace")[-8000:]
        except Exception:
            return ""

    # ---- error mapping -------------------------------------------------
    @staticmethod
    def decryption_began(ctx) -> bool:
        """True when GnuPG had already obtained a session key (so a later
        failure concerns the encrypted data itself, i.e. integrity)."""
        try:
            r = ctx.op_decrypt_result()
        except Exception:
            return False
        if r is None:
            return False
        algo = r.symkey_algo or ""
        if algo and not algo.startswith("?"):
            return True
        return any(not x.status for x in (r.recipients or []))

    def map_error(self, exc: Exception, *, operation: str, diagnostics: str = "", ctx=None) -> Exception:
        """Translate a GPGME error into a London Cipher error using the
        error code *and* the status lines gpg emitted."""
        if isinstance(exc, (OperationCancelled,)):
            return exc
        if self.channel.cancelled or self.last_passphrase_cancelled:
            return OperationCancelled("Operation cancelled.")
        code = exc.getcode() if hasattr(exc, "getcode") else None
        diag = diagnostics or str(exc)
        began_decrypt = self.status_seen("BEGIN_DECRYPTION") or (ctx is not None and self.decryption_began(ctx))
        if code in (E.CANCELED, E.FULLY_CANCELED):
            return OperationCancelled("Operation cancelled.")
        if code in (E.BAD_PASSPHRASE,) or self.status_seen("BAD_PASSPHRASE"):
            return BadPassphrase("The passphrase was not correct.", diagnostic=diag)
        if code == E.NO_PASSPHRASE:
            return BadPassphrase("No passphrase was provided.", diagnostic=diag)
        if operation == "decrypt":
            if code == E.NO_SECKEY or (self.status_seen("NO_SECKEY") and not began_decrypt):
                return NoSecretKey(
                    "This data is not encrypted to any secret key in this keyring, so it cannot be decrypted here.",
                    diagnostic=diag)
            if self.status_seen("BADMDC") or began_decrypt:
                return IntegrityFailure(
                    "Integrity check FAILED: the encrypted data is corrupted or has been modified. "
                    "Any partial output was discarded.", diagnostic=diag)
            if code in (E.NO_DATA, E.BAD_DATA, E.INV_VALUE) or self.status_seen("NODATA"):
                return InputRejected("The input is not valid OpenPGP encrypted data.", diagnostic=diag)
        if code in (E.UNSUPPORTED_ALGORITHM, E.PUBKEY_ALGO, E.DIGEST_ALGO, E.CIPHER_ALGO):
            return UnsupportedAlgorithm("The data uses an algorithm this GnuPG installation does not support.",
                                        diagnostic=diag)
        if code == E.UNUSABLE_PUBKEY:
            return PolicyViolation("GnuPG refused a recipient key as unusable.", diagnostic=diag)
        if code == E.UNUSABLE_SECKEY:
            return PolicyViolation("The selected secret key cannot be used for this operation.", diagnostic=diag)
        if code in (E.NO_DATA, E.BAD_DATA) and operation in ("verify", "import-preview", "import"):
            return InputRejected("The input is not valid OpenPGP data.", diagnostic=diag)
        return BackendError(f"GnuPG reported an error during {operation}.", diagnostic=diag)


# --------------------------------------------------------------------------
# Conversion helpers
# --------------------------------------------------------------------------

def _algo_family(algo: int) -> str:
    try:
        return gpg.core.pubkey_algo_name(algo) or str(algo)
    except Exception:
        return str(algo)


def convert_key(k) -> KeyInfo:
    subs = []
    for i, sk in enumerate(k.subkeys):
        caps = "".join(flag for flag, ok in (("C", sk.can_certify), ("S", sk.can_sign),
                                             ("E", sk.can_encrypt), ("A", sk.can_authenticate)) if ok)
        try:
            algo_str = gpg.core.pubkey_algo_string(sk) or ""
        except Exception:
            algo_str = ""
        subs.append(SubkeyInfo(
            fingerprint=(sk.fpr or "").upper(),
            keyid=(sk.keyid or "").upper(),
            algorithm=algo_str,
            algorithm_family=_algo_family(sk.pubkey_algo),
            length=int(sk.length or 0),
            curve=sk.curve or None,
            capabilities=caps,
            created=int(sk.timestamp or 0),
            expires=int(sk.expires or 0),
            revoked=bool(sk.revoked),
            expired=bool(sk.expired),
            invalid=bool(sk.invalid),
            disabled=bool(sk.disabled),
            is_primary=(i == 0),
            has_secret=bool(sk.secret),
            is_cardkey=bool(sk.is_cardkey),
        ))
    uids = tuple(
        UserIdInfo(uid=u.uid or "", name=u.name or "", email=u.email or "", comment=u.comment or "",
                   revoked=bool(u.revoked), invalid=bool(u.invalid),
                   validity=VALIDITY_NAMES.get(int(u.validity), str(u.validity)))
        for u in k.uids
    )
    return KeyInfo(
        fingerprint=(k.fpr or "").upper(),
        uids=uids,
        subkeys=tuple(subs),
        has_secret=bool(k.secret) or any(s.has_secret for s in subs),
        revoked=bool(k.revoked),
        expired=bool(k.expired),
        invalid=bool(k.invalid),
        disabled=bool(k.disabled),
        owner_trust=VALIDITY_NAMES.get(int(k.owner_trust), str(k.owner_trust)),
    )


def normalize_fingerprint(value: str) -> str:
    """Accept only a *full* fingerprint (40 hex v4, 64 hex v5/v6).

    Short and long key IDs (8/16 hex digits) are rejected: they are not
    sufficient to identify a recipient (collisions can be manufactured).
    """
    v = "".join(value.split()).upper()
    if v.startswith("0X"):
        v = v[2:]
    if not all(c in "0123456789ABCDEF" for c in v):
        raise InputRejected("A fingerprint may only contain hexadecimal digits.")
    if len(v) in (8, 16):
        raise InputRejected(
            "That is a short key ID, not a fingerprint. Key IDs can collide; "
            "London Cipher requires the full fingerprint (40 or 64 hex digits).")
    if len(v) not in (40, 64):
        raise InputRejected("A full fingerprint has 40 (v4) or 64 (v5/v6) hexadecimal digits.")
    return v


# --------------------------------------------------------------------------
# Keyrings
# --------------------------------------------------------------------------

def prepare_keyring(home: Path, *, managed: bool) -> Path:
    """Create/validate a GnuPG home directory.

    ``managed`` keyrings (the application keyring and disposable keyrings)
    receive :data:`MANAGED_GPG_CONF`.  An existing user keyring that the user
    explicitly selected is never modified.
    """
    home = ensure_private_dir(Path(home))
    if managed:
        conf = home / "gpg.conf"
        if not conf.exists():
            fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(MANAGED_GPG_CONF)
    return home


@contextlib.contextmanager
def disposable_keyring(prefix: str = "lc-"):
    """A temporary GnuPG home that is shut down and removed afterwards.

    Short base path on purpose: gpg-agent socket paths are length-limited
    when ``/run/user`` is unavailable.
    """
    base = "/tmp" if os.name == "posix" and os.path.isdir("/tmp") else None
    home = Path(tempfile.mkdtemp(prefix=prefix, dir=base))
    os.chmod(home, 0o700)
    try:
        prepare_keyring(home, managed=True)
        yield home
    finally:
        shutdown_keyring(home)


def shutdown_keyring(home: Path) -> None:
    try:
        stop_agent(home)
    finally:
        shutil.rmtree(home, ignore_errors=True)


# --------------------------------------------------------------------------
# Narrow subprocess adapter (gpgconf / gpg --list-config)
# --------------------------------------------------------------------------

def _tool_path(dirinfo_name: str) -> str:
    require_binding()
    path = _gpgme.gpgme_get_dirinfo(dirinfo_name)
    if not path or not os.path.isabs(path) or not os.path.isfile(path) or not os.access(path, os.X_OK):
        raise BackendUnavailable(f"GnuPG tool not found via GPGME configuration ({dirinfo_name}).")
    return path


def _minimal_env() -> dict:
    env = {"LANG": "C", "LC_ALL": "C"}
    if os.name == "nt":  # pragma: no cover
        for k in ("SYSTEMROOT", "PATH", "APPDATA", "LOCALAPPDATA", "USERPROFILE", "TEMP", "TMP"):
            if k in os.environ:
                env[k] = os.environ[k]
    else:
        env["PATH"] = "/usr/bin:/bin"
        for k in ("HOME", "XDG_RUNTIME_DIR"):
            if k in os.environ:
                env[k] = os.environ[k]
    return env


def run_tool(tool: str, args: list[str], *, timeout: float = 30.0) -> subprocess.CompletedProcess:
    if tool not in ("gpgconf-name", "gpg-name"):
        raise ValueError("unsupported tool")
    exe = _tool_path(tool)
    if any("\x00" in a for a in args):
        raise ValueError("NUL in argument")
    return subprocess.run([exe, *args], shell=False, capture_output=True, timeout=timeout,
                          env=_minimal_env(), stdin=subprocess.DEVNULL, check=False)


def stop_agent(home: Path) -> None:
    """Stop all GnuPG daemons for ``home`` (gpgconf --kill all)."""
    try:
        run_tool("gpgconf-name", ["--homedir", str(home), "--kill", "all"], timeout=15)
    except Exception as e:  # pragma: no cover
        log.warning("Could not stop gpg-agent: %s", redact(str(e)))


def forget_cached_passphrases(home: Path) -> bool:
    """Ask gpg-agent to drop cached passphrases (gpgconf --reload gpg-agent)."""
    r = run_tool("gpgconf-name", ["--homedir", str(home), "--reload", "gpg-agent"], timeout=15)
    return r.returncode == 0


def backend_versions() -> dict:
    require_binding()
    info = {"gpgme": gpg.core.check_version(None), "binding": gpg.version.versionstr}
    for e in gpg.core.get_engine_info():
        if e.protocol == C.PROTOCOL_OpenPGP:
            info["gnupg"] = e.version
            info["gpg_path"] = e.file_name
    return info


def list_backend_algorithms(home: Path) -> dict[str, list[str]]:
    """Algorithms the installed gpg supports (gpg --with-colons --list-config)."""
    r = run_tool("gpg-name", ["--homedir", str(home), "--batch", "--with-colons", "--list-config"], timeout=15)
    out: dict[str, list[str]] = {}
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split(":")
        if len(parts) >= 3 and parts[0] == "cfg" and parts[1] in ("pubkeyname", "ciphername", "digestname", "compressname", "curve"):
            out[parts[1]] = [x for x in parts[2].split(";") if x]
    return out
