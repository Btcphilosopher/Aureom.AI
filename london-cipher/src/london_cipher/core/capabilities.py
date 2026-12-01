"""Backend capability matrix (static design facts + runtime probe)."""

from __future__ import annotations

import platform
import sys

from .backend import backend_versions, disposable_keyring, list_backend_algorithms

# status: supported | partial | deferred | platform-dependent
CAPABILITIES: list[dict] = [
    {"area": "Key generation", "status": "supported", "mechanism": "GPGME gpgme_op_createkey / createsubkey",
     "notes": "Primary [C] + signing subkey [S] + encryption subkey [E]. Profiles: Curve25519 (GnuPG default "
              "preferences), Curve25519 without OCB preference (setpref via gpgme_op_interact), RSA 3072/4096."},
    {"area": "Key import (file / paste) with preview", "status": "supported",
     "mechanism": "gpgme_op_keylist_from_data_start (preview), gpgme_op_import",
     "notes": "Isolated worker; 8 MiB limit; preview re-checked before import; never changes trust."},
    {"area": "Public key export", "status": "supported", "mechanism": "gpgme_op_export_ext", "notes": "Full or minimal."},
    {"area": "Secret key export", "status": "supported", "mechanism": "gpgme_op_export (GPGME_EXPORT_MODE_SECRET)",
     "notes": "GnuPG's protected format; explicit confirmation and destination review required."},
    {"area": "Expiry change", "status": "supported", "mechanism": "gpgme_op_setexpire", "notes": "Primary and subkeys."},
    {"area": "Revocation certificate creation", "status": "partial",
     "mechanism": "GnuPG creates one automatically at generation (openpgp-revocs.d)",
     "notes": "London Cipher offers a protected copy. Creating a new certificate for an imported key is deferred "
              "(GPGME has no API; gpg --gen-revoke is interactive)."},
    {"area": "Revocation certificate import / application", "status": "supported",
     "mechanism": "gpgme_op_import after a dry run in a disposable keyring",
     "notes": "Only the target key is updated; GnuPG's ':' guard is stripped only after confirmation."},
    {"area": "Key deletion", "status": "supported", "mechanism": "gpgme_op_delete_ext", "notes": "Local only; does not revoke."},
    {"area": "Subkey inspection", "status": "supported", "mechanism": "gpgme keylist", "notes": ""},
    {"area": "Message encryption (armoured)", "status": "supported", "mechanism": "gpgme_op_encrypt / encrypt_sign",
     "notes": "GPGME_ENCRYPT_NO_ENCRYPT_TO so only reviewed recipients are used."},
    {"area": "File encryption (single / multiple / folder archive)", "status": "supported",
     "mechanism": "gpgme callback data (streaming)", "notes": "Folder = explicit POSIX tar stream, no plaintext temp file."},
    {"area": "Passphrase (symmetric) encryption", "status": "supported", "mechanism": "GPGME_ENCRYPT_SYMMETRIC",
     "notes": "Separate mode; GnuPG's iterated+salted S2K."},
    {"area": "Decryption with integrity enforcement", "status": "supported",
     "mechanism": "gpgme_op_decrypt_ext + status lines (DECRYPTION_INFO, FAILURE)",
     "notes": "Output withheld until success; any FAILURE status is decisive (GPGME 1.18 can report success "
              "for truncated AEAD data)."},
    {"area": "Detached signatures (create / verify)", "status": "supported", "mechanism": "gpgme_op_sign / op_verify",
     "notes": "Eight distinct verification outcomes; identity shown separately."},
    {"area": "Clearsigned / inline-signed messages", "status": "supported", "mechanism": "gpgme_op_sign (CLEAR) / op_verify", "notes": ""},
    {"area": "Encrypted-and-signed messages", "status": "supported", "mechanism": "gpgme_op_encrypt_sign / decrypt_ext(VERIFY)", "notes": ""},
    {"area": "Agent / pinentry passphrase entry", "status": "platform-dependent",
     "mechanism": "gpg-agent with a graphical pinentry; fallback loopback dialog",
     "notes": "Requires pinentry-qt/gnome3/mac/w32. Without one, the in-app loopback dialog is used."},
    {"area": "Cancellation of long operations", "status": "supported", "mechanism": "supervised worker process",
     "notes": "Callback abort, then process-group termination after 3 s."},
    {"area": "Backup assistant + restore test", "status": "supported",
     "mechanism": "GnuPG exports; restore into disposable keyring; round trip", "notes": ""},
    {"area": "Network key discovery (WKD / keyservers)", "status": "deferred",
     "mechanism": "-", "notes": "First release is fully offline; managed keyring disables auto retrieval."},
    {"area": "Smartcards / hardware tokens", "status": "deferred", "mechanism": "-", "notes": "Cards may work through gpg-agent but are untested."},
    {"area": "RFC 9580 v6 keys", "status": "deferred", "mechanism": "-",
     "notes": "GnuPG 2.4 does not generate v6 keys (it implements LibrePGP v4/v5 formats)."},
    {"area": "Windows / macOS builds", "status": "platform-dependent", "mechanism": "-",
     "notes": "Design is portable; only Linux was built and tested here. The 'gpg' binding must be compiled "
              "against the platform's GPGME."},
]


def capability_report() -> dict:
    versions = backend_versions()
    with disposable_keyring(prefix="lc-cap-") as home:
        algos = list_backend_algorithms(home)
    try:
        import PySide6
        qt = PySide6.__version__
    except Exception:  # pragma: no cover
        qt = "not installed"
    return {
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "pyside6": qt,
        **versions,
        "algorithms": algos,
        "capabilities": CAPABILITIES,
    }
