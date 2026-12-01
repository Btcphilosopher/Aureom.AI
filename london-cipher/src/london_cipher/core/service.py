"""High-level façade used by the desktop UI and the demonstration runner.

Responsibilities:
* path validation and safe, atomic, non-overwriting outputs;
* running backend operations in the supervised worker process;
* applying the recipient policy and the application identity labels;
* recording a redacted activity entry for each operation.

It contains no Qt code and no cryptography of its own.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from . import archive
from .backend import (
    BackendConfig,
    LocalChannel,
    forget_cached_passphrases,
    normalize_fingerprint,
    prepare_keyring,
    stop_agent,
)
from .errors import InputRejected, LCError, OutputError, PolicyViolation
from .fileout import AtomicOutput
from .isolation import Callbacks, run_isolated
from .keys import KeyManager
from .models import (
    DecryptionReport,
    EncryptionReport,
    IdentityState,
    ImportOutcome,
    ImportPreview,
    KeyInfo,
    SignReport,
    VerificationReport,
)
from .paths import (
    decrypted_name,
    encrypted_name,
    looks_synchronised,
    sanitize_filename,
    signature_name,
    unique_path,
    validate_output_dir,
    validate_source_file,
)
from .policy import KeyAssessment, assess_recipient, assess_signer
from .store import Store

log = logging.getLogger(__name__)

GRAPHICAL_PINENTRIES = ("pinentry-qt", "pinentry-qt5", "pinentry-gnome3", "pinentry-gtk-2", "pinentry-gtk",
                        "pinentry-mac", "pinentry-w32", "pinentry-fltk")
_PINENTRY_DIRS = ("/usr/bin", "/usr/local/bin", "/opt/homebrew/bin", "/opt/local/bin",
                  "/usr/local/MacGPG2/libexec/pinentry-mac.app/Contents/MacOS")


def find_graphical_pinentry() -> str | None:
    for d in _PINENTRY_DIRS:
        for name in GRAPHICAL_PINENTRIES:
            p = os.path.join(d, name)
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def resolve_passphrase_mode(preference: str) -> str:
    """auto -> 'agent' when a graphical pinentry is installed, else 'loopback'."""
    if preference in ("agent", "loopback"):
        return preference
    return "agent" if find_graphical_pinentry() else "loopback"


@dataclass
class RecipientReview:
    key: KeyInfo
    assessment: KeyAssessment
    identity: IdentityState
    contact_names: list[str]


class CipherService:
    def __init__(self, home: Path, *, store: Store | None = None, passphrase_mode: str = "loopback",
                 managed: bool = True, label: str = "Application keyring"):
        self.home = Path(home)
        self.managed = managed
        self.label = label
        prepare_keyring(self.home, managed=managed)
        self.passphrase_mode = resolve_passphrase_mode(passphrase_mode)
        if managed and self.passphrase_mode == "agent":
            self._configure_agent_pinentry()
        self.config = BackendConfig(str(self.home), self.passphrase_mode, True)
        self.keys = KeyManager(self.config)
        self.store = store

    # ------------------------------------------------------------------
    def _configure_agent_pinentry(self) -> None:
        conf = self.home / "gpg-agent.conf"
        pin = find_graphical_pinentry()
        if pin and not conf.exists():
            fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"# Managed by London Cipher\npinentry-program {pin}\n")

    def shutdown(self) -> None:
        stop_agent(self.home)

    def forget_passphrases(self) -> bool:
        return forget_cached_passphrases(self.home)

    def _record(self, op: str, outcome: str, summary: str, **details) -> None:
        if self.store is not None:
            try:
                self.store.record(op, outcome, summary, details)
            except Exception as e:  # pragma: no cover - never block an operation on bookkeeping
                log.warning("Activity record failed: %s", type(e).__name__)

    # ------------------------------------------------------------------
    # Identity labels (application level, separate from GnuPG trust)
    # ------------------------------------------------------------------
    def identity_state(self, key: KeyInfo | None) -> IdentityState:
        if key is None:
            return IdentityState.UNKNOWN_KEY
        if key.revoked:
            return IdentityState.REVOKED
        now = int(time.time())
        if key.expired or (key.primary.expires and key.primary.expires <= now):
            return IdentityState.EXPIRED
        if key.has_secret:
            return IdentityState.OWN_KEY
        if self.store is None:
            return IdentityState.UNVERIFIED
        return self.store.stored_state(key.fingerprint)

    def _annotate(self, verification: VerificationReport | None) -> None:
        if not verification:
            return
        for s in verification.signatures:
            key = None
            if s.primary_fingerprint:
                try:
                    key = self.keys.get(s.primary_fingerprint)
                except LCError:
                    key = None
            s.identity_state = self.identity_state(key)
            if self.store is not None and key is not None:
                names = self.store.contact_names_for(key.fingerprint)
                if names:
                    s.identity_note = "Contact: " + ", ".join(names)

    # ------------------------------------------------------------------
    # Recipient review
    # ------------------------------------------------------------------
    def review_recipients(self, fingerprints: list[str]) -> list[RecipientReview]:
        all_keys = self.keys.list_keys()
        email_counts: dict[str, int] = {}
        for k in all_keys:
            for e in set(k.emails):
                email_counts[e] = email_counts.get(e, 0) + 1
        out = []
        for f in fingerprints:
            key = self.keys.get(f)
            ident = self.identity_state(key)
            same = max((email_counts.get(e, 0) for e in key.emails), default=0)
            a = assess_recipient(key, identity_state=ident, same_email_keys=same)
            if a.usable and self.store is not None and self.store.get_pref("require_verified_recipients") \
                    and ident not in (IdentityState.FINGERPRINT_CHECKED, IdentityState.LOCALLY_APPROVED,
                                      IdentityState.OWN_KEY):
                a.usable = False
                a.reasons.append("Settings require a checked or approved fingerprint for every recipient.")
            names = self.store.contact_names_for(key.fingerprint) if self.store else []
            out.append(RecipientReview(key, a, ident, names))
        return out

    def _enforce_recipients(self, fingerprints: list[str]) -> list[str]:
        fprs = [normalize_fingerprint(f) for f in fingerprints]
        for r in self.review_recipients(fprs):
            if not r.assessment.usable:
                raise PolicyViolation(f"Recipient {r.key.fingerprint} cannot be used: " + " ".join(r.assessment.reasons))
        return fprs

    def _mode_recipients(self, recipients: list[str], symmetric: bool) -> list[str]:
        if symmetric:
            if recipients:
                raise PolicyViolation("Passphrase-based encryption is a separate mode: it cannot be combined "
                                      "with public-key recipients. Remove the recipients or switch mode.")
            return []
        if not recipients:
            raise PolicyViolation("Select at least one recipient key (or choose passphrase-based encryption).")
        return self._enforce_recipients(recipients)

    def own_fingerprints(self) -> list[str]:
        return [k.fingerprint for k in self.keys.own_keys()]

    # ------------------------------------------------------------------
    # File operations
    # ------------------------------------------------------------------
    def encrypt_file(self, src, out_dir, recipients: list[str], *, signer: str | None = None, armor: bool = False,
                     symmetric: bool = False, callbacks: Callbacks | None = None) -> EncryptionReport:
        source = validate_source_file(src)
        out_dir = validate_output_dir(out_dir)
        fprs = self._mode_recipients(recipients, symmetric)
        if signer:
            signer = normalize_fingerprint(signer)
            a = assess_signer(self.keys.get(signer))
            if not a.usable:
                raise PolicyViolation("Signing key cannot be used: " + " ".join(a.reasons))
        final = unique_path(out_dir, encrypted_name(source, armor=armor))
        out = AtomicOutput(final, sensitive=False)
        try:
            report: EncryptionReport = run_isolated("encrypt_file", self.config, dict(
                src=str(source), out_tmp=str(out.temp_path), recipients=fprs, signer=signer, armor=armor,
                symmetric=symmetric, sender_fingerprints=self.own_fingerprints()), callbacks)
            out.commit()
        except BaseException as e:
            out.abort()
            self._record("encrypt", "failed" if not isinstance(e, LCError) or e.code != "cancelled" else "cancelled",
                         f"Encrypt {source.name}: {e}", files=[source.name], recipients=fprs)
            raise
        report.output_path = str(final)
        self._annotate_recipients(report)
        self._record("encrypt", "success", f"Encrypted {source.name} -> {final.name}", files=[source.name, final.name],
                     recipients=fprs, signer=signer, mode=report.mode)
        return report

    def encrypt_folder(self, folder, out_dir, recipients: list[str], *, signer: str | None = None,
                       armor: bool = False, symmetric: bool = False,
                       callbacks: Callbacks | None = None) -> EncryptionReport:
        folder = Path(folder)
        manifest = archive.scan_folder(folder)  # validates & applies limits before starting
        out_dir = validate_output_dir(out_dir)
        fprs = self._mode_recipients(recipients, symmetric)
        final = unique_path(out_dir, sanitize_filename(folder.name, fallback="archive") + ".tar" + (".asc" if armor else ".gpg"))
        out = AtomicOutput(final, sensitive=False)
        try:
            report: EncryptionReport = run_isolated("encrypt_folder", self.config, dict(
                folder=str(folder), out_tmp=str(out.temp_path), recipients=fprs, signer=signer, armor=armor,
                symmetric=symmetric, sender_fingerprints=self.own_fingerprints()), callbacks)
            out.commit()
        except BaseException as e:
            out.abort()
            self._record("encrypt-folder", "failed", f"Encrypt folder {folder.name}: {e}", files=[folder.name])
            raise
        report.output_path = str(final)
        self._annotate_recipients(report)
        self._record("encrypt-folder", "success", f"Encrypted folder {folder.name} ({len(manifest.files)} files) -> {final.name}",
                     files=[folder.name, final.name], recipients=fprs)
        return report

    def _annotate_recipients(self, report: EncryptionReport) -> None:
        for r in report.recipients:
            try:
                r.identity_state = self.identity_state(self.keys.get(r.fingerprint))
            except LCError:
                r.identity_state = IdentityState.UNKNOWN_KEY

    def decrypt_file(self, src, out_dir, *, callbacks: Callbacks | None = None) -> DecryptionReport:
        source = validate_source_file(src)
        out_dir = validate_output_dir(out_dir)
        final = unique_path(out_dir, decrypted_name(source))
        out = AtomicOutput(final, sensitive=True)
        try:
            report: DecryptionReport = run_isolated("decrypt_file", self.config,
                                                    dict(src=str(source), out_tmp=str(out.temp_path)), callbacks)
            # Only reached when GnuPG reported success *and* integrity was confirmed.
            out.commit()
        except BaseException as e:
            out.abort()
            self._record("decrypt", "failed", f"Decrypt {source.name}: {e}", files=[source.name])
            raise
        report.output_path = str(final)
        report.output_written = True
        self._annotate(report.verification)
        self._record("decrypt", "success", f"Decrypted {source.name} -> {final.name}", files=[source.name, final.name],
                     signers=[s.fingerprint for s in (report.verification.signatures if report.verification else [])])
        return report

    def sign_file(self, src, out_dir, signer: str, *, armor: bool = True,
                  callbacks: Callbacks | None = None) -> SignReport:
        source = validate_source_file(src)
        out_dir = validate_output_dir(out_dir)
        signer = normalize_fingerprint(signer)
        a = assess_signer(self.keys.get(signer))
        if not a.usable:
            raise PolicyViolation("Signing key cannot be used: " + " ".join(a.reasons))
        final = unique_path(out_dir, signature_name(source, armor=armor))
        out = AtomicOutput(final, sensitive=False)
        try:
            report: SignReport = run_isolated("sign_file", self.config, dict(
                src=str(source), out_tmp=str(out.temp_path), signer=signer, armor=armor), callbacks)
            out.commit()
        except BaseException as e:
            out.abort()
            self._record("sign", "failed", f"Sign {source.name}: {e}", files=[source.name], signer=signer)
            raise
        report.output_path = str(final)
        self._record("sign", "success", f"Signed {source.name} -> {final.name}", files=[source.name, final.name], signer=signer)
        return report

    def verify_detached(self, data_path, sig_path, *, callbacks: Callbacks | None = None) -> VerificationReport:
        data = validate_source_file(data_path)
        sig = validate_source_file(sig_path)
        try:
            report: VerificationReport = run_isolated("verify_detached", self.config,
                                                      dict(data_path=str(data), sig_path=str(sig)), callbacks)
        except BaseException as e:
            self._record("verify", "failed", f"Verify {data.name}: {e}", files=[data.name, sig.name])
            raise
        self._annotate(report)
        self._record("verify", report.signatures[0].status.value if report.signatures else "no-signature",
                     f"Verified {data.name} with {sig.name}", files=[data.name, sig.name],
                     signers=[s.fingerprint for s in report.signatures])
        return report

    # ------------------------------------------------------------------
    # Message operations
    # ------------------------------------------------------------------
    def encrypt_message(self, text: str, recipients: list[str], *, signer: str | None = None, symmetric: bool = False,
                        callbacks: Callbacks | None = None) -> EncryptionReport:
        fprs = self._mode_recipients(recipients, symmetric)
        report: EncryptionReport = run_isolated("encrypt_message", self.config, dict(
            text=text.encode("utf-8"), recipients=fprs, signer=normalize_fingerprint(signer) if signer else None,
            symmetric=symmetric, sender_fingerprints=self.own_fingerprints()), callbacks)
        self._annotate_recipients(report)
        self._record("encrypt-message", "success", f"Encrypted a message ({len(text)} characters)",
                     recipients=fprs, signer=signer)
        return report

    def decrypt_message(self, armored: str | bytes, *, callbacks: Callbacks | None = None) -> DecryptionReport:
        data = armored.encode("utf-8") if isinstance(armored, str) else armored
        try:
            report: DecryptionReport = run_isolated("decrypt_message", self.config, dict(data=data), callbacks)
        except BaseException as e:
            self._record("decrypt-message", "failed", f"Decrypt message: {e}")
            raise
        self._annotate(report.verification)
        self._record("decrypt-message", "success", "Decrypted a message",
                     signers=[s.fingerprint for s in (report.verification.signatures if report.verification else [])])
        return report

    def sign_message(self, text: str, signer: str, *, callbacks: Callbacks | None = None) -> SignReport:
        signer = normalize_fingerprint(signer)
        report: SignReport = run_isolated("sign_message", self.config, dict(text=text.encode("utf-8"), signer=signer), callbacks)
        self._record("sign-message", "success", "Signed a message (clearsigned)", signer=signer)
        return report

    def verify_message(self, signed: str | bytes, *, callbacks: Callbacks | None = None) -> VerificationReport:
        data = signed.encode("utf-8") if isinstance(signed, str) else signed
        report: VerificationReport = run_isolated("verify_message", self.config, dict(data=data), callbacks)
        self._annotate(report)
        self._record("verify-message", report.signatures[0].status.value if report.signatures else "no-signature",
                     "Verified a signed message", signers=[s.fingerprint for s in report.signatures])
        return report

    # ------------------------------------------------------------------
    # Keys
    # ------------------------------------------------------------------
    def preview_import(self, data: bytes, *, callbacks: Callbacks | None = None) -> ImportPreview:
        return run_isolated("import_preview", self.config, dict(data=data), callbacks)

    def import_keys(self, data: bytes, expected_fingerprints: list[str], *,
                    callbacks: Callbacks | None = None) -> ImportOutcome:
        outcome: ImportOutcome = run_isolated("import_keys", self.config,
                                              dict(data=data, expected_fingerprints=expected_fingerprints), callbacks)
        self._record("import", "success", f"Imported {outcome.imported} key(s), {outcome.secret_imported} secret",
                     fingerprints=outcome.fingerprints)
        return outcome

    def apply_revocation(self, fingerprint: str, certificate: bytes, *, guard_strip_confirmed: bool,
                         callbacks: Callbacks | None = None) -> ImportOutcome:
        data, guarded = KeyManager.prepare_revocation_certificate(certificate)
        if guarded and not guard_strip_confirmed:
            raise PolicyViolation("This certificate still carries GnuPG's protective ':' prefix. "
                                  "Confirm explicitly that you intend to revoke the key.")
        outcome: ImportOutcome = run_isolated("import_revocation", self.config,
                                              dict(data=data, target_fingerprint=fingerprint), callbacks)
        self._record("revoke", "success", "Applied a revocation certificate", fingerprints=[normalize_fingerprint(fingerprint)])
        return outcome

    def export_public_to(self, fingerprints: list[str], directory, *, armor: bool = True, minimal: bool = False) -> Path:
        directory = validate_output_dir(directory)
        data = self.keys.export_public(fingerprints, armor=armor, minimal=minimal)
        first = self.keys.get(fingerprints[0])
        base = sanitize_filename(f"{first.display_name}-{first.fingerprint[-16:]}-public", fallback="public-key")
        final = unique_path(directory, base + (".asc" if armor else ".gpg"))
        with AtomicOutput(final, sensitive=False) as out:
            with AtomicOutput.open_for_writing(out.temp_path) as f:
                f.write(data)
            out.commit()
        self._record("export-public", "success", f"Exported public key(s) to {final.name}",
                     fingerprints=[normalize_fingerprint(f) for f in fingerprints], files=[final.name])
        return final

    def export_secret_to(self, fingerprint: str, destination: Path, *, confirmed: bool,
                         allow_synchronised: bool = False, channel: LocalChannel | None = None) -> Path:
        """Write a protected secret-key export to an explicitly reviewed path."""
        if not confirmed:
            raise PolicyViolation("Secret key export requires explicit confirmation.")
        destination = Path(destination)
        directory = validate_output_dir(destination.parent)
        if looks_synchronised(directory) and not allow_synchronised:
            raise PolicyViolation("The destination looks like a cloud-synchronised folder. "
                                  "Choose a local or removable location, or confirm explicitly.")
        if os.path.lexists(destination):
            raise OutputError("The destination file already exists; secret exports never overwrite files.")
        data = self.keys.export_secret(fingerprint, channel)
        with AtomicOutput(destination, sensitive=True) as out:
            with AtomicOutput.open_for_writing(out.temp_path) as f:
                f.write(data)
            out.commit()
        self._record("export-secret", "success", "Exported a protected secret key",
                     fingerprints=[normalize_fingerprint(fingerprint)], files=[destination.name])
        return destination

    def save_revocation_certificate_copy(self, fingerprint: str, destination: Path) -> Path:
        src = self.keys.revocation_certificate_path(fingerprint)
        if src is None:
            raise InputRejected("GnuPG has no stored revocation certificate for this key in this keyring.")
        destination = Path(destination)
        validate_output_dir(destination.parent)
        if os.path.lexists(destination):
            raise OutputError("The destination file already exists.")
        with AtomicOutput(destination, sensitive=True) as out:
            with AtomicOutput.open_for_writing(out.temp_path) as f, open(src, "rb") as s:
                f.write(s.read())
            out.commit()
        self._record("save-revocation", "success", "Saved a copy of a revocation certificate",
                     fingerprints=[normalize_fingerprint(fingerprint)])
        return destination

    def delete_key(self, fingerprint: str, *, include_secret: bool) -> None:
        self.keys.delete(fingerprint, include_secret=include_secret)
        self._record("delete-key", "success", "Deleted a key from this keyring",
                     fingerprints=[normalize_fingerprint(fingerprint)], secret=include_secret)

    # ------------------------------------------------------------------
    # Backup assistant
    # ------------------------------------------------------------------
    def create_backup(self, fingerprint: str, destination_parent, *, include_secret: bool = True,
                      include_public: bool = True, include_revocation: bool = True, include_contacts: bool = True,
                      encrypt_contacts: bool = True, confirmed: bool, allow_synchronised: bool = False,
                      channel: LocalChannel | None = None, callbacks: Callbacks | None = None) -> dict:
        if not confirmed:
            raise PolicyViolation("Backups containing secret material require explicit confirmation.")
        fpr = normalize_fingerprint(fingerprint)
        key = self.keys.get(fpr)
        parent = validate_output_dir(destination_parent)
        if looks_synchronised(parent) and not allow_synchronised:
            raise PolicyViolation("The destination looks like a cloud-synchronised folder.")
        folder = unique_path(parent, sanitize_filename(f"London Cipher backup {time.strftime('%Y-%m-%d')} {fpr[-8:]}"))
        folder.mkdir(mode=0o700)
        items = []
        try:
            stem = sanitize_filename(f"{key.display_name}-{fpr[-16:]}", fallback=fpr[-16:])
            if include_public:
                p = self.export_public_to([fpr], folder)
                items.append({"file": p.name, "sensitivity": "public",
                              "description": "Public key. Safe to share; lets others encrypt to you and verify your signatures."})
            if include_secret:
                p = self.export_secret_to(fpr, folder / f"{stem}-SECRET.asc", confirmed=True,
                                          allow_synchronised=allow_synchronised, channel=channel)
                items.append({"file": p.name, "sensitivity": "SECRET (passphrase-protected)",
                              "description": "Secret key exported by GnuPG, protected by the key's passphrase. Anyone "
                                             "with this file AND the passphrase can decrypt your messages and sign as you."})
            if include_revocation and self.keys.revocation_certificate_path(fpr):
                p = self.save_revocation_certificate_copy(fpr, folder / f"{stem}-revocation.rev")
                items.append({"file": p.name, "sensitivity": "SENSITIVE (unprotected)",
                              "description": "Revocation certificate. Anyone holding it can revoke your key - it needs "
                                             "no passphrase. Store it separately from the secret key."})
            if include_contacts and self.store is not None:
                data = json.dumps(self.store.export_contacts(), indent=2).encode("utf-8")
                if encrypt_contacts:
                    rep = run_isolated("encrypt_message", self.config, dict(
                        text=data, recipients=[fpr], signer=None, symmetric=False, sender_fingerprints=[fpr]), callbacks)
                    blob, name = rep.ciphertext, "contacts.json.asc"
                    sens = "PERSONAL (encrypted to this key)"
                else:
                    blob, name = data, "contacts.json"
                    sens = "PERSONAL (unencrypted)"
                with AtomicOutput(folder / name, sensitive=True) as out:
                    with AtomicOutput.open_for_writing(out.temp_path) as f:
                        f.write(blob)
                    out.commit()
                items.append({"file": name, "sensitivity": sens,
                              "description": "Contact labels and fingerprint-verification states (metadata about who you communicate with)."})
            readme = _backup_readme(key, items)
            with AtomicOutput(folder / "README.txt", sensitive=False) as out:
                with AtomicOutput.open_for_writing(out.temp_path) as f:
                    f.write(readme.encode("utf-8"))
                out.commit()
        except BaseException:
            # leave nothing half-written behind
            shutil.rmtree(folder, ignore_errors=True)
            raise
        self._record("backup", "success", f"Created backup folder {folder.name}", fingerprints=[fpr])
        return {"folder": str(folder), "items": items}

    def verify_backup(self, secret_key_file, *, expected_fingerprint: str | None = None,
                      callbacks: Callbacks | None = None):
        path = validate_source_file(secret_key_file)
        report = run_isolated("verify_backup", self.config,
                              dict(secret_key_path=str(path), expected_fingerprint=expected_fingerprint), callbacks)
        self._record("verify-backup", "success" if report.ok else "failed", "Tested a key backup in a temporary keyring",
                     fingerprints=report.fingerprints)
        return report


def _backup_readme(key: KeyInfo, items: list[dict]) -> str:
    lines = [
        "London Cipher - key backup",
        "==========================",
        "",
        f"Key fingerprint: {key.fingerprint}",
        f"Created: {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}",
        "",
        "Contents and sensitivity:",
    ]
    for it in items:
        lines += [f"  * {it['file']}  [{it['sensitivity']}]", f"      {it['description']}"]
    lines += [
        "",
        "All key files are standard OpenPGP exports produced by GnuPG; they can be",
        "restored with London Cipher or directly with 'gpg --import'.",
        "",
        "Storage advice:",
        "  * Keep the SECRET file and the revocation certificate in different places.",
        "  * Prefer offline or removable media you control over synchronised cloud folders.",
        "  * Deleting these files later is ordinary deletion, not secure erasure,",
        "    especially on SSDs and synchronised storage.",
        "  * Test the backup (London Cipher: Keys > Backup > Test restore) and keep",
        "    the passphrase somewhere you will still have it when you need it.",
    ]
    return "\n".join(lines) + "\n"
