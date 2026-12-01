# London Cipher — OpenPGP Studio

A desktop application for encrypting, decrypting, signing and verifying files
and messages with OpenPGP. **All cryptography is performed by GnuPG**, through
the official GPGME Python binding (`gpg`). London Cipher has no ciphers, packet
formats, random-number generators or passphrase schemes of its own. It
orchestrates GnuPG, enforces a documented key policy, keeps outputs safe on
disk, and reports results without blurring the important distinctions.

> **Status:** working alpha (v0.1.0), built and verified on Linux (Ubuntu 24.04,
> GnuPG 2.4.4, GPGME 1.18.0, PySide6 6.12.1). It has **not** been independently
> security-audited or certified for production use. See
> [docs/VERIFICATION.md](docs/VERIFICATION.md) for what was actually tested.

![Verification result: cryptographic validity and signer identity shown separately](docs/screenshots/06-verify-valid-unverified.png)

## The workflow

Create or import keys → verify recipient → encrypt or sign → export → decrypt or verify → inspect results.

| Area | What London Cipher does |
|---|---|
| Keys | Generates a primary **certification** key plus separate **signing** and **encryption** subkeys (Curve25519 or RSA profiles). Shows the full fingerprint and guides you through public-key export, the revocation certificate, and private-key backup. Uploads nothing. |
| Import | Previews key type, fingerprint, claimed identity, expiry, revocation, secret-key presence and warnings **before** importing. Enforces an 8 MiB limit, re-checks the data at import time, and never marks an imported key as trusted. |
| Contacts | Links people to **full fingerprints** with the labels Unverified · Fingerprint checked · Locally approved · Revoked · Expired. These labels are separate from GnuPG's trust model. Keys that share an e-mail address are shown, and the app never chooses between them. |
| Encrypt | Messages (armoured) and files: single files, several independent files, or an explicitly chosen folder archive. Supports multiple recipients and optional signing. Passphrase-only encryption is a separate mode. A review screen lists the actual recipient keys and subkeys before anything runs. |
| Decrypt | Streams through GnuPG into a private temporary file. That file becomes visible only after GnuPG confirms success **and** integrity, and is never opened or rendered automatically. |
| Sign / Verify | Detached signatures, clearsigned messages, and encrypted-and-signed messages. Verification reports eight distinct outcomes, and the signer's identity is shown separately from cryptographic validity. |
| Lifecycle | Public and secret export (secret export needs a deliberate, reviewed action), expiry changes, revocation (stored or imported certificate), local deletion, and subkey inspection. |
| Backup | An assistant exports the protected secret key, public key, revocation certificate and contacts using GnuPG's standard formats, then **test-restores the backup into a temporary keyring** with an encrypt/decrypt and sign/verify round trip. |

The interface has nine pages: Workspace · Encrypt · Decrypt · Sign · Verify ·
Keys · Contacts · Activity · Settings. The Workspace has a central
drag-and-drop area.

## Quick start (Linux)

See [docs/SETUP.md](docs/SETUP.md) for full platform instructions.

```bash
sudo apt install gnupg libgpgme-dev swig pinentry-qt python3-venv
```

```bash
python3 -m venv .venv && . .venv/bin/activate && pip install -U pip setuptools wheel
```

```bash
pip install --no-build-isolation "gpg>=2.0" && pip install -e ".[test]"
```

```bash
london-cipher                    # the desktop application (dedicated application keyring)
```

```bash
london-cipher --demo-keyring     # explore with disposable development identities
```

```bash
london-cipher demo               # the 12-step scripted demonstration (disposable keyrings)
```

```bash
python -m pytest                 # the test suite (86 tests)
```

## Architecture

```
src/london_cipher/
  core/                  no Qt imports - cryptographic orchestration and policy
    backend.py           the only place GPGME contexts are created; error mapping;
                         narrow gpgconf / gpg --list-config subprocess adapter
    isolation.py         runs operations in a supervised worker process
                         (cancellation, stall containment, passphrase brokering)
    ops.py               encrypt / decrypt / sign / verify / import via GPGME
                         callback data (bounded-memory streaming)
    service_ops.py       backup restore test (temporary keyring round trip)
    keys.py              generation profiles, listing, export, expiry, revocation, deletion
    policy.py            documented recipient / signer suitability policy
    service.py           facade: path validation, atomic outputs, labels, activity
    fileout.py, paths.py atomic non-overwriting outputs, name sanitising, symlink checks
    archive.py           explicit folder-archive workflow and validated extraction
    store.py             SQLite: preferences, contacts, activity (no secrets by design)
    redact.py            diagnostic log redaction
  ui/                    PySide6 interface (all crypto runs off the GUI thread)
  demo.py                Alice / Bob / Charlie demonstration
```

Two design decisions come from defects observed while building against the
installed stack (details in [docs/SECURITY_MODEL.md](docs/SECURITY_MODEL.md)):

1. **Operations run in a supervised worker process.** When gpg stops reading
   early (for example on a corrupted ciphertext of several MB), GPGME 1.18
   busy-loops forever on the closed pipe. The supervisor sees gpg's
   `FAILURE gpg-exit` status, terminates the worker, and reports the failure.
   This design also makes cancellation reliable.
2. **Any gpg `FAILURE` status is decisive.** For a truncated AEAD (OCB)
   ciphertext, GPGME 1.18 reported *success*, even though gpg had failed its
   authentication-tag check and exited with an error. London Cipher withholds
   the output in that case.

## Documentation

* [Security model and limitations](docs/SECURITY_MODEL.md)
* [Backend capability matrix](docs/CAPABILITY_MATRIX.md)
* [Platform setup](docs/SETUP.md) · [Packaging](docs/PACKAGING.md) · [Licensing](docs/LICENSING.md)
* [Demonstration and fixtures](docs/DEMO.md)
* [Verification results](docs/VERIFICATION.md) (tests, demo transcript, interoperability, screenshots)

## Not included in this release

* Network key discovery (WKD and keyservers). The first release is fully offline.
* Creating a new revocation certificate for an *imported* secret key. GnuPG
  creates one automatically at key generation, and London Cipher manages that one.
* Smartcards, and RFC 9580 v6 keys (GnuPG 2.4 does not generate them).
* Windows and macOS builds. The code is written to be portable, but only Linux
  was built and tested.
