"""OpenPGP operations performed through GPGME.

These functions run inside the supervised worker process
(:mod:`london_cipher.core.isolation`) for anything that streams files or
parses untrusted input.  They receive a :class:`Backend` (context factory)
and a :class:`Channel` (progress / cancellation / passphrase brokering).

Data is streamed through GPGME callback data objects, so memory use is
bounded regardless of file size, progress is measured on bytes actually
consumed, and cancellation is checked on every block.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from .backend import Backend, Channel, convert_key, normalize_fingerprint
from .errors import (
    BackendError,
    InputRejected,
    KeyNotFound,
    LCError,
    OperationCancelled,
    OutputError,
    PolicyViolation,
)
from .fileout import AtomicOutput
from .models import (
    DecryptionReport,
    DecryptRecipient,
    EncryptionReport,
    ImportOutcome,
    ImportPreview,
    RecipientSummary,
    SignatureReport,
    SignReport,
    SigStatus,
    VerificationReport,
)
from .paths import sanitize_filename
from .policy import assess_recipient, assess_signer

import gpg  # noqa: E402  (Backend() already verified availability)
from gpg import constants as C  # noqa: E402
from gpg import errors as E  # noqa: E402

MESSAGE_LIMIT = 16 * 1024 * 1024          # in-memory message operations
KEY_IMPORT_LIMIT = 8 * 1024 * 1024        # key blocks (preview + import)
DISK_RESERVE = 64 * 1024 * 1024           # stop writing when free space drops below this
TAR_MAGIC_OFFSET = 257


# --------------------------------------------------------------------------
# Streaming adapters
# --------------------------------------------------------------------------

class _Reader:
    def __init__(self, f, total: int | None, channel: Channel, phase: str):
        self.f, self.total, self.channel, self.phase = f, total, channel, phase
        self.done = 0
        self.abort_exc: BaseException | None = None

    def read(self, amount, hook=None):
        try:
            self.channel.check_cancel()
            b = self.f.read(amount)
            self.done += len(b)
            self.channel.progress(self.done, self.total, self.phase)
            return b
        except BaseException as e:
            self.abort_exc = e
            raise

    def seek(self, offset, whence, hook=None):
        pos = self.f.seek(offset, whence)
        self.done = pos
        return pos

    def release(self, hook=None):
        pass

    def data(self) -> "gpg.Data":
        seek = self.seek if hasattr(self.f, "seekable") and self.f.seekable() else None
        return gpg.Data(cbs=(self.read, None, seek, self.release))


class _Writer:
    def __init__(self, f, channel: Channel, *, limit: int | None = None, space_dir: str | None = None):
        self.f, self.channel, self.limit, self.space_dir = f, channel, limit, space_dir
        self.written = 0
        self._next_space_check = 0
        self.abort_exc: BaseException | None = None

    def write(self, data, hook=None):
        try:
            self.channel.check_cancel()
            n = len(data)
            if self.limit is not None and self.written + n > self.limit:
                raise InputRejected(
                    f"Output exceeds the in-memory limit of {self.limit // (1024 * 1024)} MiB; "
                    "use the file workflow for large content.")
            if self.space_dir and self.written >= self._next_space_check:
                self._next_space_check = self.written + 32 * 1024 * 1024
                if shutil.disk_usage(self.space_dir).free < DISK_RESERVE + n:
                    raise OutputError("Not enough free disk space for the output; operation stopped "
                                      "(possible decompression expansion).")
            self.f.write(data)
            self.written += n
            return n
        except BaseException as e:
            self.abort_exc = e
            raise

    def release(self, hook=None):
        pass

    def data(self) -> "gpg.Data":
        return gpg.Data(cbs=(None, self.write, None, self.release))


class _BytesSink:
    def __init__(self):
        self.parts: list[bytes] = []

    def write(self, b):
        self.parts.append(bytes(b))

    def getvalue(self) -> bytes:
        return b"".join(self.parts)


def _clear_callback_exc(*datas):
    for d in datas:
        try:
            d._callback_excinfo = None
        except Exception:
            pass


def gpg_reported_failure(backend: Backend) -> str | None:
    """Return the first FAILURE status gpg emitted, if any.

    GnuPG signals a failed run with ``FAILURE <location> <code>`` (and a
    non-zero exit).  We observed GPGME 1.18 returning *success* for a
    truncated AEAD ciphertext although gpg had emitted ``FAILURE gpg-exit``
    (after DECRYPTION_OKAY/GOODMDC).  London Cipher therefore treats any
    FAILURE status as decisive for decrypt, encrypt and sign operations."""
    for kw, args in backend.statuses:
        if kw == "FAILURE":
            return args or "gpg-exit"
    return None


def _raise_mapped(backend: Backend, ctx, exc: Exception, operation: str, *adapters) -> None:
    for a in adapters:
        if a is not None and a.abort_exc is not None and isinstance(a.abort_exc, LCError):
            raise a.abort_exc
    if backend.channel.cancelled:
        raise OperationCancelled("Operation cancelled.")
    if isinstance(exc, LCError):
        raise exc
    diag = backend.diagnostics(ctx)
    raise backend.map_error(exc, operation=operation, diagnostics=diag, ctx=ctx) from None


# --------------------------------------------------------------------------
# Key helpers
# --------------------------------------------------------------------------

def _get_key(ctx, fpr: str, *, secret: bool = False):
    fpr = normalize_fingerprint(fpr)
    try:
        k = ctx.get_key(fpr, secret=secret)
    except Exception:
        raise KeyNotFound(f"Key {fpr} is not in this keyring" + (" with a secret part." if secret else ".")) from None
    if (k.fpr or "").upper() != fpr:
        raise KeyNotFound("Key lookup did not return the exact fingerprint requested.")
    return k


def _resolve_recipients(ctx, fprs: list[str]):
    keys, summaries = [], []
    seen = set()
    for f in fprs:
        k = _get_key(ctx, f)
        if k.fpr in seen:
            continue
        seen.add(k.fpr)
        info = convert_key(k)
        assessment = assess_recipient(info)
        if not assessment.usable:
            raise PolicyViolation(f"Recipient {info.fingerprint} is unsuitable: " + " ".join(assessment.reasons))
        keys.append(k)
        summaries.append(RecipientSummary(
            fingerprint=info.fingerprint,
            identity=info.primary_uid.uid if info.primary_uid else "",
            encryption_subkey=assessment.subkeys[-1].fingerprint if assessment.subkeys else None,
        ))
    return keys, summaries


def _resolve_signer(ctx, fpr: str):
    k = _get_key(ctx, fpr, secret=False)
    info = convert_key(ctx.get_key(k.fpr, secret=False))
    # need the secret listing to know secret availability per subkey
    try:
        sk = ctx.get_key(k.fpr, secret=True)
        info = convert_key(sk)
    except Exception:
        pass
    a = assess_signer(info)
    if not a.usable:
        raise PolicyViolation(f"Signing key {info.fingerprint} is unsuitable: " + " ".join(a.reasons))
    return k, info


# --------------------------------------------------------------------------
# Signature classification
# --------------------------------------------------------------------------

_SUMMARY_BITS = [
    ("VALID", "VALID"), ("GREEN", "GREEN"), ("RED", "RED"), ("KEY_REVOKED", "KEY_REVOKED"),
    ("KEY_EXPIRED", "KEY_EXPIRED"), ("SIG_EXPIRED", "SIG_EXPIRED"), ("KEY_MISSING", "KEY_MISSING"),
    ("CRL_MISSING", "CRL_MISSING"), ("CRL_TOO_OLD", "CRL_TOO_OLD"), ("BAD_POLICY", "BAD_POLICY"),
    ("SYS_ERROR", "SYS_ERROR"), ("TOFU_CONFLICT", "TOFU_CONFLICT"),
]


def _summary_flags(summary: int) -> list[str]:
    flags = []
    for attr, name in _SUMMARY_BITS:
        bit = getattr(C.sigsum, attr, 0)
        if bit and summary & bit:
            flags.append(name)
    return flags


def classify_signature(sig) -> SigStatus:
    code = gpg.errors.GPGMEError(sig.status).getcode() if sig.status else 0
    flags = _summary_flags(sig.summary)
    if sig.wrong_key_usage:
        return SigStatus.INVALID
    if code == 0:
        if "KEY_REVOKED" in flags:
            return SigStatus.REVOKED_KEY
        if "KEY_EXPIRED" in flags:
            return SigStatus.EXPIRED_KEY
        if "SIG_EXPIRED" in flags:
            return SigStatus.EXPIRED_SIGNATURE
        if "RED" in flags:
            return SigStatus.INVALID
        return SigStatus.VALID
    if code == E.BAD_SIGNATURE or "RED" in flags:
        return SigStatus.INVALID
    if code == E.NO_PUBKEY or "KEY_MISSING" in flags:
        return SigStatus.MISSING_KEY
    if code in (E.UNSUPPORTED_ALGORITHM, E.PUBKEY_ALGO, E.DIGEST_ALGO):
        return SigStatus.UNSUPPORTED_ALGORITHM
    if code == E.SIG_EXPIRED:
        return SigStatus.EXPIRED_SIGNATURE
    if code == E.KEY_EXPIRED:
        return SigStatus.EXPIRED_KEY
    if code == E.CERT_REVOKED:
        return SigStatus.REVOKED_KEY
    return SigStatus.INCOMPLETE


def _signature_reports(ctx, verify_result) -> list[SignatureReport]:
    out = []
    if verify_result is None:
        return out
    for s in verify_result.signatures:
        status = classify_signature(s)
        fpr = (s.fpr or "").upper()
        primary, claimed, key_exp, key_rev = None, None, False, False
        if status != SigStatus.MISSING_KEY and fpr:
            try:
                k = ctx.get_key(fpr, secret=False)
                info = convert_key(k)
                primary = info.fingerprint
                claimed = info.primary_uid.uid if info.primary_uid else None
                key_exp, key_rev = info.expired, info.revoked
            except Exception:
                pass
        try:
            hash_name = gpg.core.hash_algo_name(s.hash_algo) or str(s.hash_algo)
        except Exception:
            hash_name = str(s.hash_algo)
        try:
            pk_name = gpg.core.pubkey_algo_name(s.pubkey_algo) or str(s.pubkey_algo)
        except Exception:
            pk_name = str(s.pubkey_algo)
        backend_status = "Success" if not s.status else gpg.errors.GPGMEError(s.status).getstring()
        out.append(SignatureReport(
            status=status,
            fingerprint=fpr,
            primary_fingerprint=primary,
            claimed_identity=claimed,
            created=int(s.timestamp or 0),
            expires=int(s.exp_timestamp or 0),
            pubkey_algo=pk_name,
            hash_algo=hash_name,
            summary_flags=_summary_flags(s.summary),
            gnupg_validity={0: "unknown", 1: "undefined", 2: "never", 3: "marginal", 4: "full", 5: "ultimate"}.get(int(s.validity), str(s.validity)),
            key_expired=key_exp or (status == SigStatus.EXPIRED_KEY),
            key_revoked=key_rev or (status == SigStatus.REVOKED_KEY),
            backend_status=backend_status,
        ))
    return out


# --------------------------------------------------------------------------
# Encryption
# --------------------------------------------------------------------------

def _encrypt_stream(backend: Backend, channel: Channel, reader: _Reader, writer: _Writer, *,
                    recipients: list[str], signer: str | None, armor: bool, symmetric: bool):
    ctx = backend.context(armor=armor)
    if symmetric:
        if recipients:
            raise PolicyViolation("Passphrase-based encryption is a separate mode; remove public-key recipients.")
        keys, summaries = [], []
    else:
        if not recipients:
            raise PolicyViolation("Select at least one recipient key.")
        keys, summaries = _resolve_recipients(ctx, recipients)
    signer_fpr = None
    if signer:
        sk, sinfo = _resolve_signer(ctx, signer)
        ctx.signers = [sk]
        signer_fpr = sinfo.fingerprint
    flags = C.ENCRYPT_NO_ENCRYPT_TO
    if symmetric:
        flags |= C.ENCRYPT_SYMMETRIC
    else:
        # Recipient suitability and identity review are enforced by London
        # Cipher's policy and the explicit pre-execution review; GnuPG owner
        # trust is never modified.
        flags |= C.ENCRYPT_ALWAYS_TRUST
    din, dout = reader.data(), writer.data()
    try:
        if signer:
            ctx.op_encrypt_sign(keys, flags, din, dout)
        else:
            ctx.op_encrypt(keys, flags, din, dout)
    except Exception as exc:
        _clear_callback_exc(din, dout)
        _raise_mapped(backend, ctx, exc, "encrypt", reader, writer)
    if gpg_reported_failure(backend):
        raise backend.map_error(RuntimeError("gpg reported failure"), operation="encrypt",
                                diagnostics=backend.diagnostics(ctx))
    res = ctx.op_encrypt_result()
    if res.invalid_recipients:
        raise PolicyViolation("GnuPG rejected recipient(s): " +
                              ", ".join((r.fpr or "?") for r in res.invalid_recipients))
    if signer:
        sres = ctx.op_sign_result()
        if sres.invalid_signers or not sres.signatures:
            raise PolicyViolation("Signing failed: the signing key was rejected by GnuPG.")
    return summaries, signer_fpr


def encrypt_file(backend: Backend, channel: Channel, *, src: str, out_tmp: str, recipients: list[str],
                 signer: str | None = None, armor: bool = False, symmetric: bool = False,
                 sender_fingerprints: list[str] | None = None) -> EncryptionReport:
    total = os.path.getsize(src)
    with open(src, "rb") as fin, AtomicOutput.open_for_writing(out_tmp) as fout:
        reader = _Reader(fin, total, channel, "Encrypting")
        writer = _Writer(fout, channel, space_dir=os.path.dirname(out_tmp))
        summaries, signer_fpr = _encrypt_stream(backend, channel, reader, writer, recipients=recipients,
                                                signer=signer, armor=armor, symmetric=symmetric)
    sender = set(sender_fingerprints or [])
    return EncryptionReport(
        mode="passphrase" if symmetric else "public-key",
        recipients=summaries, signed_by=signer_fpr, armor=armor,
        input_name=os.path.basename(src), input_bytes=reader.done, output_bytes=writer.written,
        includes_sender=bool(sender & {s.fingerprint for s in summaries}),
    )


def encrypt_folder(backend: Backend, channel: Channel, *, folder: str, out_tmp: str, recipients: list[str],
                   signer: str | None = None, armor: bool = False, symmetric: bool = False,
                   sender_fingerprints: list[str] | None = None) -> EncryptionReport:
    """Encrypt a folder as a POSIX tar stream (no plaintext temp file)."""
    from .archive import TarStreamer, scan_folder

    manifest = scan_folder(Path(folder))
    streamer = TarStreamer(Path(folder), manifest)
    streamer.start()
    try:
        with streamer.reader_file() as fin, AtomicOutput.open_for_writing(out_tmp) as fout:
            reader = _Reader(fin, manifest.estimated_tar_size, channel, "Archiving and encrypting")
            writer = _Writer(fout, channel, space_dir=os.path.dirname(out_tmp))
            summaries, signer_fpr = _encrypt_stream(backend, channel, reader, writer, recipients=recipients,
                                                    signer=signer, armor=armor, symmetric=symmetric)
    finally:
        streamer.stop()
    streamer.raise_if_failed()
    sender = set(sender_fingerprints or [])
    return EncryptionReport(
        mode="passphrase" if symmetric else "public-key",
        recipients=summaries, signed_by=signer_fpr, armor=armor,
        input_name=os.path.basename(os.path.normpath(folder)) + "/", input_bytes=reader.done,
        output_bytes=writer.written,
        includes_sender=bool(sender & {s.fingerprint for s in summaries}),
        archive_manifest=manifest.to_dict(),
    )


def encrypt_message(backend: Backend, channel: Channel, *, text: bytes, recipients: list[str],
                    signer: str | None = None, symmetric: bool = False,
                    sender_fingerprints: list[str] | None = None) -> EncryptionReport:
    if len(text) > MESSAGE_LIMIT:
        raise InputRejected("Message is too large for the message editor; use file encryption.")
    import io
    sink = _BytesSink()
    reader = _Reader(io.BytesIO(text), len(text), channel, "Encrypting message")
    writer = _Writer(sink, channel, limit=MESSAGE_LIMIT * 2)
    summaries, signer_fpr = _encrypt_stream(backend, channel, reader, writer, recipients=recipients,
                                            signer=signer, armor=True, symmetric=symmetric)
    sender = set(sender_fingerprints or [])
    return EncryptionReport(
        mode="passphrase" if symmetric else "public-key", recipients=summaries, signed_by=signer_fpr,
        armor=True, input_name="(message)", input_bytes=len(text), output_bytes=writer.written,
        ciphertext=sink.getvalue(), includes_sender=bool(sender & {s.fingerprint for s in summaries}),
    )


# --------------------------------------------------------------------------
# Decryption
# --------------------------------------------------------------------------

def _decrypted_with(backend: Backend) -> str | None:
    for kw, args in backend.statuses:
        if kw == "DECRYPTION_KEY":
            parts = args.split()
            if len(parts) >= 2:
                return parts[1].upper()
    return None


def _decrypt_stream(backend: Backend, channel: Channel, reader: _Reader, writer: _Writer):
    ctx = backend.context()
    din, dout = reader.data(), writer.data()
    try:
        ctx.op_decrypt_ext(C.DECRYPT_VERIFY, din, dout)
    except Exception as exc:
        _clear_callback_exc(din, dout)
        _raise_mapped(backend, ctx, exc, "decrypt", reader, writer)
    failure = gpg_reported_failure(backend)
    if failure:
        from .errors import IntegrityFailure
        diag = backend.diagnostics(ctx)
        if backend.status_seen("BEGIN_DECRYPTION") or backend.decryption_began(ctx):
            raise IntegrityFailure(
                "Integrity check FAILED: GnuPG reported an error after decryption began (the data is "
                "truncated, corrupted or modified). Output withheld.", diagnostic=diag)
        raise backend.map_error(RuntimeError(f"gpg FAILURE {failure}"), operation="decrypt", diagnostics=diag)
    dres = ctx.op_decrypt_result()
    vres = ctx.op_verify_result()
    if dres.unsupported_algorithm:
        from .errors import UnsupportedAlgorithm
        raise UnsupportedAlgorithm(f"Unsupported algorithm: {dres.unsupported_algorithm}")
    algo = (dres.symkey_algo or "").upper()
    mode = algo.split(".", 1)[1] if "." in algo else ""
    aead = mode in ("OCB", "EAX", "GCM")
    mdc = mode == "CFB" and not dres.legacy_cipher_nomdc
    # Success here means: GPGME returned no error, gpg emitted no FAILURE
    # status (checked above), and the data was integrity protected.
    integrity_ok = (aead or mdc) and not backend.status_seen("DECRYPTION_FAILED") and not backend.status_seen("BADMDC")
    if aead:
        detail = f"Authenticated encryption ({mode}, LibrePGP AEAD) verified by GnuPG"
    elif mdc:
        detail = "Modification detection code (SEIPD v1 / MDC) verified by GnuPG"
    else:
        detail = "No integrity protection present"
    if not integrity_ok:
        # GnuPG 2.4 refuses unprotected ciphertext by default; London Cipher
        # never disables that check.  Treat anything else as a failure.
        from .errors import IntegrityFailure
        raise IntegrityFailure("Integrity protection could not be confirmed; output withheld.",
                               diagnostic=backend.diagnostics(ctx))
    recipients = []
    decrypted_with = _decrypted_with(backend)
    for r in dres.recipients:
        try:
            pk_algo = gpg.core.pubkey_algo_name(r.pubkey_algo) or str(r.pubkey_algo)
        except Exception:
            pk_algo = str(r.pubkey_algo)
        status = "ok" if not r.status else gpg.errors.GPGMEError(r.status).getstring()
        kfpr, kid = None, None
        try:
            k = ctx.get_key(r.keyid, secret=False)  # key ID used only to *annotate* a packet
            info = convert_key(k)
            kfpr, kid = info.fingerprint, (info.primary_uid.uid if info.primary_uid else None)
        except Exception:
            pass
        recipients.append(DecryptRecipient(keyid=(r.keyid or "").upper(), pubkey_algo=pk_algo, status=status,
                                           known_fingerprint=kfpr, known_identity=kid))
        if not r.status and decrypted_with is None:
            try:  # the key that actually decrypted must have its secret part here
                decrypted_with = convert_key(ctx.get_key(r.keyid, secret=True)).fingerprint
            except Exception:
                pass
    sigs = _signature_reports(ctx, vres)
    verification = VerificationReport(signatures=sigs, complete=True) if sigs else None
    return DecryptionReport(
        decryption_ok=True, integrity_ok=integrity_ok, integrity_detail=detail,
        cipher=dres.symkey_algo or None, symmetric=not dres.recipients,
        recipients=recipients, decrypted_with=decrypted_with,
        embedded_filename=sanitize_filename(dres.file_name, fallback="") or None if dres.file_name else None,
        is_mime=bool(dres.is_mime), verification=verification,
        diagnostics=backend.diagnostics(ctx),
    )


def decrypt_file(backend: Backend, channel: Channel, *, src: str, out_tmp: str) -> DecryptionReport:
    total = os.path.getsize(src)
    with open(src, "rb") as fin, AtomicOutput.open_for_writing(out_tmp) as fout:
        reader = _Reader(fin, total, channel, "Decrypting")
        writer = _Writer(fout, channel, space_dir=os.path.dirname(out_tmp))
        report = _decrypt_stream(backend, channel, reader, writer)
    report.bytes_written = writer.written
    report.input_name = os.path.basename(src)
    with open(out_tmp, "rb") as f:
        head = f.read(512)
    report.looks_like_archive = len(head) >= 262 and head[TAR_MAGIC_OFFSET:TAR_MAGIC_OFFSET + 5] == b"ustar"
    return report


def decrypt_message(backend: Backend, channel: Channel, *, data: bytes) -> DecryptionReport:
    if len(data) > MESSAGE_LIMIT:
        raise InputRejected("Encrypted message is too large for the message view; use file decryption.")
    import io
    sink = _BytesSink()
    reader = _Reader(io.BytesIO(data), len(data), channel, "Decrypting message")
    writer = _Writer(sink, channel, limit=MESSAGE_LIMIT)
    report = _decrypt_stream(backend, channel, reader, writer)
    report.plaintext = sink.getvalue()
    report.bytes_written = writer.written
    report.input_name = "(message)"
    return report


# --------------------------------------------------------------------------
# Signing and verification
# --------------------------------------------------------------------------

def _sign_stream(backend, channel, reader, writer, *, signer: str, armor: bool, mode: int):
    ctx = backend.context(armor=armor, textmode=(mode == C.SIG_MODE_CLEAR))
    sk, sinfo = _resolve_signer(ctx, signer)
    ctx.signers = [sk]
    din, dout = reader.data(), writer.data()
    try:
        ctx.op_sign(din, dout, mode)
    except Exception as exc:
        _clear_callback_exc(din, dout)
        _raise_mapped(backend, ctx, exc, "sign", reader, writer)
    if gpg_reported_failure(backend):
        raise backend.map_error(RuntimeError("gpg reported failure"), operation="sign",
                                diagnostics=backend.diagnostics(ctx))
    res = ctx.op_sign_result()
    if res.invalid_signers or not res.signatures:
        raise PolicyViolation("GnuPG did not produce a signature with the selected key.")
    s = res.signatures[0]
    try:
        hash_name = gpg.core.hash_algo_name(s.hash_algo)
    except Exception:
        hash_name = str(s.hash_algo)
    return sinfo.fingerprint, hash_name, int(s.timestamp or 0)


def sign_file(backend: Backend, channel: Channel, *, src: str, out_tmp: str, signer: str,
              armor: bool = True) -> SignReport:
    total = os.path.getsize(src)
    with open(src, "rb") as fin, AtomicOutput.open_for_writing(out_tmp) as fout:
        reader = _Reader(fin, total, channel, "Signing")
        writer = _Writer(fout, channel)
        fpr, hash_name, ts = _sign_stream(backend, channel, reader, writer, signer=signer, armor=armor,
                                          mode=C.SIG_MODE_DETACH)
    return SignReport(signer_fingerprint=fpr, mode="detached", armor=armor, hash_algo=hash_name, created=ts,
                      input_name=os.path.basename(src), input_bytes=reader.done)


def sign_message(backend: Backend, channel: Channel, *, text: bytes, signer: str) -> SignReport:
    if len(text) > MESSAGE_LIMIT:
        raise InputRejected("Message is too large for the message editor.")
    import io
    sink = _BytesSink()
    reader = _Reader(io.BytesIO(text), len(text), channel, "Signing message")
    writer = _Writer(sink, channel, limit=MESSAGE_LIMIT * 2)
    fpr, hash_name, ts = _sign_stream(backend, channel, reader, writer, signer=signer, armor=True,
                                      mode=C.SIG_MODE_CLEAR)
    return SignReport(signer_fingerprint=fpr, mode="clearsign", armor=True, hash_algo=hash_name, created=ts,
                      input_name="(message)", input_bytes=len(text), signature=sink.getvalue())


def verify_detached(backend: Backend, channel: Channel, *, data_path: str, sig_path: str) -> VerificationReport:
    if os.path.getsize(sig_path) > KEY_IMPORT_LIMIT:
        raise InputRejected("The signature file is implausibly large for a detached signature.")
    with open(sig_path, "rb") as f:
        sig_bytes = f.read()
    total = os.path.getsize(data_path)
    ctx = backend.context()
    with open(data_path, "rb") as fin:
        reader = _Reader(fin, total, channel, "Verifying")
        dsig, ddata = gpg.Data(sig_bytes), reader.data()
        try:
            ctx.op_verify(dsig, ddata, None)
        except Exception as exc:
            _clear_callback_exc(ddata)
            _raise_mapped(backend, ctx, exc, "verify", reader)
    sigs = _signature_reports(ctx, ctx.op_verify_result())
    note = "" if sigs else "No signature was found in the signature file."
    return VerificationReport(signatures=sigs, complete=bool(sigs), note=note,
                              data_name=os.path.basename(data_path), signature_name=os.path.basename(sig_path),
                              diagnostics=backend.diagnostics(ctx))


def verify_message(backend: Backend, channel: Channel, *, data: bytes) -> VerificationReport:
    """Verify a clearsigned or inline-signed message and return its content."""
    if len(data) > MESSAGE_LIMIT:
        raise InputRejected("Signed message is too large for the message view.")
    ctx = backend.context()
    sink = _BytesSink()
    writer = _Writer(sink, channel, limit=MESSAGE_LIMIT)
    dout = writer.data()
    try:
        ctx.op_verify(gpg.Data(data), None, dout)
    except Exception as exc:
        _clear_callback_exc(dout)
        _raise_mapped(backend, ctx, exc, "verify", writer)
    sigs = _signature_reports(ctx, ctx.op_verify_result())
    return VerificationReport(signatures=sigs, complete=bool(sigs),
                              note="" if sigs else "No signature was found in the message.",
                              data_name="(message)", diagnostics=backend.diagnostics(ctx),
                              plaintext=sink.getvalue())


# --------------------------------------------------------------------------
# Key import (untrusted input)
# --------------------------------------------------------------------------

def _check_key_data(data: bytes) -> None:
    if not data:
        raise InputRejected("No key data was provided.")
    if len(data) > KEY_IMPORT_LIMIT:
        raise InputRejected(f"Key data exceeds the {KEY_IMPORT_LIMIT // (1024 * 1024)} MiB limit.")
    stripped = data.lstrip()
    if stripped.startswith(b"-----BEGIN PGP "):
        if b"PRIVATE KEY BLOCK" not in stripped[:64] and b"PUBLIC KEY BLOCK" not in stripped[:64]:
            raise InputRejected("The armoured block is not a public or private key block.")
        return
    if not (data[0] & 0x80):
        raise InputRejected("The data is neither an armoured key block nor binary OpenPGP data.")


def import_preview(backend: Backend, channel: Channel, *, data: bytes) -> ImportPreview:
    _check_key_data(data)
    ctx = backend.context()
    try:
        keys = [convert_key(k) for k in ctx.keylist(source=gpg.Data(data))]
    except Exception as exc:
        _raise_mapped(backend, ctx, exc, "import-preview")
    if not keys:
        raise InputRejected("No OpenPGP keys were found in the data.")
    now = int(time.time())
    existing = {}
    lctx = backend.context()
    for k in keys:
        try:
            existing[k.fingerprint] = convert_key(lctx.get_key(k.fingerprint))
        except Exception:
            pass
    warnings = []
    contains_secret = any(k.has_secret for k in keys)
    if contains_secret:
        warnings.append("This data contains SECRET key material. Import it only if it is your own key.")
    for k in keys:
        tag = k.fingerprint
        if k.revoked:
            warnings.append(f"{tag}: the key is REVOKED.")
        if k.expired or (k.primary.expires and k.primary.expires <= now):
            warnings.append(f"{tag}: the key has EXPIRED.")
        if not k.encryption_subkeys(now):
            warnings.append(f"{tag}: no usable encryption subkey (cannot be used as a recipient).")
        if any(0 < s.length < 2048 and s.algorithm_family.upper().startswith(("RSA", "DSA", "ELG")) for s in k.subkeys):
            warnings.append(f"{tag}: contains a key shorter than 2048 bits.")
        if not k.uids:
            warnings.append(f"{tag}: has no user ID.")
        if k.fingerprint in existing:
            warnings.append(f"{tag}: already in your keyring; importing may add user IDs, subkeys, "
                            "signatures or revocations to it.")
        if len(k.uids) > 20:
            warnings.append(f"{tag}: has an unusually large number of user IDs ({len(k.uids)}).")
    warnings.append("Importing a key does not verify who controls it. Check the fingerprint through an "
                    "independent channel before relying on it.")
    return ImportPreview(keys=keys, contains_secret=contains_secret, size=len(data), warnings=warnings)


def import_keys(backend: Backend, channel: Channel, *, data: bytes, expected_fingerprints: list[str]) -> ImportOutcome:
    """Import exactly the keys the user reviewed (re-previewed and compared)."""
    preview = import_preview(backend, channel, data=data)
    found = sorted(k.fingerprint for k in preview.keys)
    if found != sorted(normalize_fingerprint(f) for f in expected_fingerprints):
        raise InputRejected("The key data no longer matches what was reviewed; import refused.")
    ctx = backend.context()
    try:
        ctx.op_import(gpg.Data(data))
    except Exception as exc:
        _raise_mapped(backend, ctx, exc, "import")
    r = ctx.op_import_result()
    problems = []
    fprs = []
    for imp in r.imports:
        if imp.result:
            problems.append(f"{imp.fpr}: {gpg.errors.GPGMEError(imp.result).getstring()}")
        elif imp.fpr and imp.fpr.upper() not in fprs:
            fprs.append(imp.fpr.upper())
    return ImportOutcome(
        considered=r.considered, imported=r.imported, unchanged=r.unchanged, new_user_ids=r.new_user_ids,
        new_subkeys=r.new_sub_keys, new_signatures=r.new_signatures, new_revocations=r.new_revocations,
        secret_read=r.secret_read, secret_imported=r.secret_imported, secret_unchanged=r.secret_unchanged,
        not_imported=r.not_imported, fingerprints=fprs, problems=problems,
    )


def import_revocation(backend: Backend, channel: Channel, *, data: bytes, target_fingerprint: str) -> ImportOutcome:
    """Apply a revocation certificate to one selected key.

    The certificate is first applied in a *disposable* keyring that contains
    only the target's public key.  Only if that revokes the target do we
    import - and then we import the target key as exported from the
    disposable keyring, never the user-supplied bytes, so a "certificate"
    that bundles other keys or revocations cannot affect anything else.

    GnuPG stores its automatically generated certificates with a leading ':'
    on the armour header so they cannot be imported by accident; the caller
    must have asked the user before stripping it (see KeyManager)."""
    from .backend import BackendConfig, disposable_keyring

    if len(data) > 64 * 1024:
        raise InputRejected("A revocation certificate is small; this input is too large.")
    target = normalize_fingerprint(target_fingerprint)
    ctx = backend.context()
    before = convert_key(_get_key(ctx, target))
    if before.revoked:
        raise PolicyViolation("This key is already revoked.")
    pub = gpg.Data()
    backend.context().op_export_ext([target], 0, pub)
    pub.seek(0, os.SEEK_SET)
    pub_bytes = pub.read()
    with disposable_keyring(prefix="lc-revchk-") as tmp:
        tb = Backend(BackendConfig(str(tmp), backend.config.passphrase_mode, True), Channel())
        tctx = tb.context()
        try:
            tctx.op_import(gpg.Data(pub_bytes))
            tctx.op_import(gpg.Data(data))
        except Exception as exc:
            _raise_mapped(tb, tctx, exc, "import")
        present = [convert_key(k) for k in tb.context().keylist()]
        if [k.fingerprint for k in present] != [target]:
            raise InputRejected("The certificate contains additional keys; refused.")
        if not present[0].revoked:
            raise InputRejected("The certificate does not revoke the selected key (it may belong to another key).")
        revoked = gpg.Data()
        tb.context().op_export_ext([target], 0, revoked)
        revoked.seek(0, os.SEEK_SET)
        revoked_bytes = revoked.read()
    try:
        ctx.op_import(gpg.Data(revoked_bytes))
    except Exception as exc:
        _raise_mapped(backend, ctx, exc, "import")
    r = ctx.op_import_result()
    after = convert_key(backend.context().get_key(target))
    if not after.revoked:
        raise BackendError("GnuPG did not record the revocation.")
    return ImportOutcome(
        considered=r.considered, imported=r.imported, unchanged=r.unchanged, new_user_ids=r.new_user_ids,
        new_subkeys=r.new_sub_keys, new_signatures=r.new_signatures, new_revocations=r.new_revocations,
        secret_read=r.secret_read, secret_imported=r.secret_imported, secret_unchanged=r.secret_unchanged,
        not_imported=r.not_imported, fingerprints=[target],
    )


# Registry used by the isolation layer (only these names may be invoked).
OPERATIONS = {
    "encrypt_file": encrypt_file,
    "encrypt_folder": encrypt_folder,
    "encrypt_message": encrypt_message,
    "decrypt_file": decrypt_file,
    "decrypt_message": decrypt_message,
    "sign_file": sign_file,
    "sign_message": sign_message,
    "verify_detached": verify_detached,
    "verify_message": verify_message,
    "import_preview": import_preview,
    "import_keys": import_keys,
    "import_revocation": import_revocation,
}


def register(name: str):
    def deco(fn):
        OPERATIONS[name] = fn
        return fn
    return deco
