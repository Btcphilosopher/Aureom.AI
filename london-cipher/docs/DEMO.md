# Demonstration

## Scripted demonstration (no GUI)

```bash
london-cipher demo                    # add --keep to inspect the keyrings, --out DIR for JSON results
```

Alice (sender), Bob (recipient) and Charlie (unrelated recipient) each get a
**separate disposable keyring**, as three different people would have. Every
user ID is labelled `DEVELOPMENT ONLY - London Cipher demonstration` and uses
the reserved `example.invalid` domain. Each passphrase is random for the run,
is supplied through GnuPG's loopback callback, and is never printed. All
keyrings are destroyed at the end.

| # | Step | What it demonstrates |
|---|---|---|
| 1 | Generate keys | Primary [C] + signing subkey [S] + encryption subkey [E] for each person; full fingerprints |
| 2 | Export and import a public key | Bob exports; Alice previews (fingerprint, claimed identity, secret presence, expiry, warnings) and imports; the label stays *Unverified* |
| 3 | Check a recipient fingerprint | The fingerprint Bob reads out over an independent channel (simulated) matches → Alice marks it *Fingerprint checked*; GnuPG trust is unchanged |
| 4 | Encrypt a message to Bob | Pre-execution review lists the actual recipient keys and encryption subkeys; Alice includes herself and signs |
| 5 | Decrypt with Bob's private key | Decryption, integrity (AEAD OCB), signature present, signature valid, and signer identity (*Unverified* from Bob's side) all reported separately |
| 6 | Charlie cannot decrypt | `NoSecretKey`; no plaintext produced |
| 7 | Sign a file | Detached armoured signature by Alice's signing subkey |
| 8 | Verify the signature | *Valid* cryptographically, *Unverified* identity, then *Fingerprint checked* after Bob checks — the signature stays *Valid* throughout |
| 9 | Modify the file | One flipped bit → *INVALID* |
| 10 | Reject unsuitable recipients | Sign-only key ("no encryption subkey") and revoked key ("revoked by its owner") are refused by policy |
| 11 | Cancel a large-file operation | 256 MiB encryption cancelled once progress passes 10 % (29.8 MiB in the recorded run); stopped in 0.77 s; no partial or temporary files |
| 12 | Restore a protected key backup | Backup assistant exports public / SECRET / revocation / contacts; restore into a temporary keyring; encrypt→decrypt and sign→verify round trip |

The latest transcript is in [verification/demo-transcript.txt](verification/demo-transcript.txt).

## Exploring the GUI with development identities

```bash
london-cipher --demo-keyring
```

This opens the app as Alice in a disposable keyring that already holds Bob's
and Charlie's public keys. A banner on the Workspace shows Alice's random
development passphrase, which you type into the in-app passphrase dialog. The
keyrings are removed when the app exits; keyrings left by a killed session are
removed the next time demo mode starts.

Useful files to try are in [`../fixtures`](../fixtures/README.md): Unicode
file names, a folder for the archive workflow, malformed key data, and hostile
tar archives that extraction must refuse.

## Screenshots

Generated from the real UI by `QT_QPA_PLATFORM=offscreen london-cipher --screenshots DIR`
(see `src/london_cipher/ui/screenshots.py`), which performs real operations on
a demo keyring.

| | |
|---|---|
| ![Workspace](screenshots/01-workspace.png) Workspace: security status and drop zone | ![Keys](screenshots/02-keys.png) Keys: primary key vs. signing / encryption subkeys |
| ![Review](screenshots/03-encrypt-review.png) Pre-encryption review of actual recipient keys | ![Encrypt](screenshots/04-encrypt-result.png) Encryption result and metadata notice |
| ![Decrypt](screenshots/05-decrypt-message.png) Decryption: separate rows for each property | ![Verify](screenshots/06-verify-valid-unverified.png) Valid signature, unverified identity |
| ![Tampered](screenshots/07-verify-tampered.png) Modified file → INVALID | ![Integrity](screenshots/09-decrypt-files-integrity.png) Integrity failure: nothing written |
| ![Contacts](screenshots/10-contacts.png) Contacts and identity labels | ![Fingerprint](screenshots/11-fingerprint-check.png) Fingerprint check against an independent channel |
| ![Import](screenshots/12-import-preview.png) Import preview before anything is imported | ![Keygen](screenshots/13-keygen.png) Key generation profiles |
| ![Created](screenshots/14-key-created.png) After generation: export, revocation certificate, backup | ![Settings](screenshots/16-settings.png) Settings and capability matrix |
