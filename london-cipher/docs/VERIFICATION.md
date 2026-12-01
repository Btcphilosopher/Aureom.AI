# Verification results

All results below were produced on **2026-12-01** in this environment:

| Component | Version |
|---|---|
| OS | Ubuntu 24.04.5 LTS, x86-64 (Linux 6.18) |
| Python | 3.13.18 |
| GnuPG | 2.4.4 (`/usr/bin/gpg`) |
| GPGME | 1.18.0 |
| `gpg` binding (gpgmepy) | 2.0.0, compiled locally with SWIG 4.2.0 |
| PySide6 / Qt | 6.12.1 (offscreen platform for UI tests) |
| Independent implementations | Sequoia `sq` 0.33.0, RNP 0.17.0 |

Nothing here constitutes an independent security audit or production certification.

## 1. Automated tests — 86 passed, 0 failed, 0 skipped

Full output: [verification/test-results.txt](verification/test-results.txt)
(`QT_QPA_PLATFORM=offscreen python -m pytest tests -v`, 129 s).

| File | Tests | Covers |
|---|---:|---|
| `test_vertical_slice.py` | 1 | Import public key → encrypt file → decrypt via backend → integrity → safe 0600 output, no temp files |
| `test_decrypt_failures.py` | 9 | Corrupted ciphertext (50 KB and 12 MiB), truncated ciphertext, wrong key (10 KB and 12 MiB), non-OpenPGP input, wrong passphrase, cancelled passphrase prompt, cancellation of a 256 MiB encryption |
| `test_roundtrips.py` | 14 | Message encrypt+sign round trip, sender without self-encryption cannot decrypt, multiple recipients, recipient packets cross-checked with `gpg --list-packets`, passphrase mode kept separate, Unicode file names (3), output collisions, symlink/dir/FIFO rejection, short key IDs rejected, sign-only key rejected, "require verified" setting, clearsigned message and forgery |
| `test_signatures.py` | 7 | Valid signature + unverified identity, identity after fingerprint check, modified file → invalid, missing public key, no signature present, expired and revoked signing keys, full classification table |
| `test_keys.py` | 20 | Key structure ([C] / [S] / [E]), revocation certificate stored, OCB preference on default vs. interop profile, RSA profile, spec validation, preview never imports, import must match the review, secret-key presence flagged and trust not granted, 5 malformed inputs, size limit, same-email keys never auto-selected, expiry changes, secret export confirmation / no overwrite / synchronised folder refusal, local deletion, revocation with stored certificate, revocation certificate for another key rejected |
| `test_backup_archive_store.py` | 12 | Backup + restore round trip (and wrong passphrase), folder archive round trip and validated extraction, 5 malicious archives, entry limit, store never holds the passphrase, 0600 permissions, contact states, redaction, logging filter |
| `test_interop.py` | 7 | GnuPG CLI, Sequoia and RNP in both directions (see §3) |
| `test_large.py` | 1 | 1 GiB round trip with bounded memory (see §4) |
| `test_fixtures.py` | 9 | Shipped fixtures contain no key material and behave as documented |
| `test_ui.py` | 6 | Nine-page navigation, recipient selection stable when keys change, status shown with words (not only colour), passphrase broker, drop classification, real worker thread → isolated process → passphrase → result |

### Required test areas

| Required | Where |
|---|---|
| Encryption round trips | vertical slice, roundtrips, large |
| Multiple recipients | `test_multiple_recipients_each_decrypt`, `test_recipient_packets_match_review` |
| Signature tampering | `test_modified_file_fails_verification`, `test_clearsigned_message`, interop (sq / rnp reject tampered) |
| Wrong passphrases | `test_wrong_passphrase`, backup restore with wrong passphrase |
| Missing keys | `test_missing_public_key`, `test_charlie_cannot_decrypt` |
| Expired and revoked keys | `test_expired_and_revoked_signing_keys`, `test_revoke_own_key_with_stored_certificate`, demo step 10 |
| Corrupted ciphertext | `test_corrupted_ciphertext_is_rejected_without_output`, `test_truncated_ciphertext`, `test_not_openpgp_data` |
| Unicode filenames | `test_unicode_filenames` (3 cases), folder archive with Unicode name |
| Large files | `test_one_gib_roundtrip_bounded_memory`, 12 MiB failure cases |
| Cancellation | `test_cancel_large_encryption_cleans_up`, `test_passphrase_prompt_cancelled`, demo step 11 |
| Output collisions | `test_output_collisions_never_overwrite`, secret export never overwrites |
| Temporary-file cleanup | `leftover_temp_files` assertions in failure, cancellation, collision and large-file tests |
| Secret redaction | `test_redaction`, `test_logging_filter_redacts`, `test_store_never_holds_secrets` |

After the suite finished, no `gpg-agent` processes and no temporary keyrings
were left on the system (checked with `ps` and `ls /tmp/lc-*`).

## 2. Demonstration — 12/12 steps passed

Transcript: [verification/demo-transcript.txt](verification/demo-transcript.txt);
machine-readable: [verification/demo-results.json](verification/demo-results.json).

| # | Step | Result |
|---|---|---|
| 1 | Generate keys | PASS |
| 2 | Export and import a public key | PASS (label stays *unverified*) |
| 3 | Check a recipient fingerprint | PASS (*fingerprint_checked*; GnuPG trust unchanged) |
| 4 | Encrypt a message to Bob | PASS (review shows recipient fingerprints and encryption subkeys) |
| 5 | Decrypt using Bob's private key | PASS (integrity: AES256.OCB AEAD; signature *valid*; signer identity *unverified*) |
| 6 | Charlie cannot decrypt | PASS (`NoSecretKey`, no output) |
| 7 | Sign a file | PASS (detached, SHA512, Ed25519 signing subkey) |
| 8 | Verify the signature | PASS (*valid*; identity *unverified*, then *fingerprint_checked*) |
| 9 | Modify the file | PASS (*invalid*) |
| 10 | Reject unsuitable recipient keys | PASS (sign-only and revoked keys refused, with reasons) |
| 11 | Cancel a large-file operation | PASS (256 MiB, cancelled after 29.8 MiB (12 % progress), stopped in 0.77 s, folder empty) |
| 12 | Restore a protected key backup | PASS (4 restore checks OK; temporary keyring destroyed) |

The same demonstration also passed (12/12) when run from the **installed
wheel** in a fresh virtual environment, and from the **PyInstaller frozen
build** (see §5).

## 3. Interoperability

Raw results: [verification/interop-results.json](verification/interop-results.json).

| Scenario | Result |
|---|---|
| London Cipher encrypts a file (armoured) → `gpg --decrypt` (GnuPG CLI) | pass |
| London Cipher encrypts + signs to a **Sequoia-generated** key → `sq decrypt` | pass |
| `sq encrypt` + sign to a London Cipher key → London Cipher decrypts | pass (integrity OK; signature classified) |
| London Cipher detached signature → `sq verify` | pass |
| London Cipher detached signature → `rnp --verify` | pass |
| Same signature, tampered file → `sq verify` / `rnp --verify` | rejected / rejected |
| `sq sign --detached` → London Cipher verifies | *valid*, identity *unverified* |
| GnuPG 2.4 encrypts to a **gnupg-default** profile key (OCB packet) → `rnp --decrypt` | pass |
| GnuPG 2.4 encrypts to a **gnupg-default** profile key (OCB packet) → `sq decrypt` | **fail**: "AEAD Encrypted Data Packet v1 is not considered secure" |
| GnuPG 2.4 encrypts to a **curve25519-interop** profile key (SEIPD v1 / MDC) → `sq decrypt` / `rnp --decrypt` | pass / pass |

The OCB row is the expected, documented incompatibility between GnuPG 2.4
(LibrePGP) and RFC 9580-only implementations. It is why the
"broad interoperability" key profile exists.

## 4. Large files and bounded memory

`test_one_gib_roundtrip_bounded_memory` (1 GiB of non-repeating data):

| Measure | Result |
|---|---|
| Encrypt | 22.7 s (45 MiB/s) |
| Decrypt | 9.9 s (103 MiB/s) |
| Peak RSS of any child process (workers and gpg) during the test session | 95 MiB (52 MiB when the test runs alone); the test fails above 256 MiB |
| Progress reports | measured on bytes actually consumed; monotonic; final value = file size |
| SHA-256 of the output | equals the input |

Corrupted 12 MiB ciphertext, which makes GPGME 1.18 stall without isolation:
`Decryption FAILED` reported after ≈3.9 s (the 3 s stall grace), with no
output and no temporary files left.

## 5. Packaging

| Check | Result |
|---|---|
| `pip wheel . --no-deps` | `london_cipher-0.1.0-py3-none-any.whl` built |
| Wheel in a fresh venv: `london-cipher capabilities`, `london-cipher demo` | OK; 12/12 |
| PyInstaller 6.22.3 one-folder build (`packaging/london-cipher.spec`) | 198 MB folder |
| Frozen binary: `capabilities`, `demo --large-mib 16`, `--screenshots` (offscreen GUI) | OK; 12/12; 16 screens |

The first frozen build failed because `__main__.py` uses relative imports.
`packaging/launcher.py` fixes this, and it also calls
`multiprocessing.freeze_support()` for the spawn-based workers.

## 6. User interface

The UI was driven end-to-end offscreen on a demo keyring, using real
operations. The 16 screenshots in [`screenshots/`](screenshots) were produced
that way (index in [DEMO.md](DEMO.md#screenshots)). Visual review of those
screenshots found and fixed: a review dialog whose important columns were off
screen (now one card per recipient), unstyled scrollbars, a white scroll-area
background, and widgets spreading over empty tab space. The UI tests in §1
check structure and behaviour, not pixels.

## 7. Defects found in the backend stack during verification

See [SECURITY_MODEL.md §12](SECURITY_MODEL.md#12-backend-behaviours-observed-during-implementation)
for details and mitigations: B1 (GPGME busy loop on gpg early exit), B2 (GPGME
success for truncated AEAD data), B3 (`DECRYPTION_OKAY`/`GOODMDC` before
failure), B4 (plaintext streamed before integrity is known), B5 (binding's
strict UTF-8 status decoding broke Sequoia signatures under `full-status`),
B6 (OCB interop), B7 (binding creates unprotected keys when `passphrase=None`).

Defects found in London Cipher itself during verification, now fixed and
covered by tests:

* Applying a revocation certificate meant for a different key could revoke
  that other key as a side effect. It now does a dry run in a disposable
  keyring and imports only the target key.
* Truncated ciphertext was accepted, because of B2. Any gpg `FAILURE` is now decisive.
* Passphrase-only mode silently ignored selected recipients; it now refuses the combination.

## 8. Not verified

* Windows and macOS: not built or run.
* Agent / graphical-pinentry mode: implemented, but this environment has no
  graphical pinentry, so all automated runs used the loopback (in-app) mode.
* Real drag-and-drop with a window manager: drop classification is tested; the
  Qt drag events were not driven by a real desktop session.
* Smartcards, keyservers and WKD (not implemented), and RFC 9580 v6 keys.
* Accessibility with screen readers (status rows expose glyph *and* text, but
  were not tested with assistive technology).
* GnuPG documentation pages on gnupg.org could not be fetched from this
  environment; see SECURITY_MODEL.md §13 for how facts were checked instead.
