# London Cipher — Security model

This document states what London Cipher protects, what it relies on, and what
it does not protect. It also records behaviours of the cryptographic backend
that were observed during implementation and that shape the design.

London Cipher has **not** been independently audited. Nothing here is a
certification.

## 1. Division of responsibility

| Layer | Responsible for |
|---|---|
| **GnuPG 2.4** (gpg, gpg-agent, pinentry) | All OpenPGP cryptography: key generation, random numbers, encryption, decryption, integrity protection (MDC / AEAD), signatures, passphrase-based key protection (S2K), secret-key storage in `private-keys-v1.d`, passphrase caching. |
| **GPGME 1.18 + `gpg` 2.0.0 Python binding** | The API London Cipher uses to drive GnuPG. |
| **London Cipher core** | Choosing which keys may be used (policy), recipient review, safe handling of paths and outputs, withholding unverified output, isolation and cancellation of operations, honest reporting, metadata storage. |
| **London Cipher UI** | Presenting results so that distinct properties are never merged into one badge, and making dangerous actions deliberate. |

London Cipher contains no cipher, hash, packet format, RNG or passphrase
scheme of its own. Its only storage format is a SQLite metadata database,
which holds no secrets. Backups use GnuPG's standard export formats.

## 2. Five distinct properties

London Cipher reports each of these separately and never infers one from another.

| Property | Meaning | Established by | Shown as |
|---|---|---|---|
| **Confidentiality** | Only holders of a recipient secret key (or the passphrase) can read the content. | GnuPG encryption to the reviewed recipient subkeys. | Encryption result: recipients and their encryption subkeys. |
| **Integrity** | The ciphertext was not modified or truncated. | GnuPG's MDC (SEIPD v1) or AEAD (OCB) check, plus London Cipher treating any gpg `FAILURE` as fatal. | "Integrity check: PASSED / FAILED". |
| **Signature validity** | The data matches a signature made by a particular key, and that key was usable. | GnuPG signature verification. | "Cryptographic validity" with eight outcomes (§6). |
| **Key ownership** | Which key (full fingerprint) made the signature or will receive the message. | Full fingerprints only; short key IDs are never accepted as identification. | Full grouped fingerprint everywhere. |
| **Trust in a person's identity** | That the key really belongs to the person named in its user ID. | **You**, by checking the fingerprint through an independent channel. | "Signer identity (your label)": Unverified / Fingerprint checked / Locally approved / Your own key / Revoked / Expired. |

**A valid signature does not establish the signer's real-world identity.**
Anyone can create a key with any name and e-mail address in it. The user ID
is displayed as a *claim*. Identity labels are London Cipher's own records.
They are kept apart from GnuPG's web-of-trust, which London Cipher displays
but never modifies.

## 3. Threat model

**In scope (designed against):**

* An attacker who reads, copies or stores encrypted files or messages (confidentiality).
* An attacker who modifies, truncates or substitutes ciphertext, signatures or
  signed files in transit or at rest (integrity / signature checks; output withheld).
* Malicious input files: crafted key blocks (size limit, preview, re-check at
  import, nothing imported automatically), crafted ciphertext (bounded memory,
  stall containment, disk-space guard), crafted archives (path traversal,
  links, special files, entry and size limits), crafted file names (sanitised).
* Key substitution: a second key that claims the same e-mail address (never
  auto-selected, warned about); recipients identified only by full fingerprint.
* Accidental exposure: overwriting files, auto-opening decrypted active content,
  secrets in logs, crash reports or configuration, careless secret-key export.

**Out of scope (not protected against):**

* A compromised computer: malware, keyloggers, a malicious administrator or
  root, a compromised GnuPG, Python, Qt or operating-system installation.
* Physical or forensic memory analysis, swap or hibernation files, cold-boot attacks.
* Side channels, coercion, and attacks on the people involved.
* Traffic analysis and metadata (§5).
* A recipient who chooses to disclose what they decrypt.

## 4. What is protected, concretely

* **Recipients are exactly what you reviewed.** Encryption uses
  `GPGME_ENCRYPT_NO_ENCRYPT_TO`, so `encrypt-to` lines in a `gpg.conf` cannot
  silently add recipients. A test cross-checks the produced PKESK packets with
  `gpg --list-packets`.
* **Unsuitable keys are refused, with a reason** (`core/policy.py`). Blocked:
  revoked, expired, invalid or disabled keys; keys without a usable encryption
  subkey; RSA, DSA or ElGamal keys under 2048 bits. Warned (and acknowledged
  explicitly in the review): an unverified identity, expiry within 30 days,
  several keys sharing an e-mail address. A setting can turn "unverified" into
  a block.
* **Decrypted output is withheld until GnuPG has finished successfully.**
  GnuPG streams plaintext before the final authentication tag or MDC is
  checked; we observed 1.9 MB of a 2 MB plaintext emitted before an integrity
  failure. London Cipher writes to a private temporary file (mode 0600) in the
  destination folder. That file is finalised under its real name only after
  (a) GPGME returns without error, (b) gpg emitted **no** `FAILURE` status, and
  (c) the data was integrity-protected (MDC or AEAD). In every other case the
  temporary file is deleted.
* **No overwriting.** Outputs never replace existing files. A colliding name
  gets " (1)", " (2)" and so on, and finalisation uses `link()` (POSIX) or
  `rename()` (Windows), both of which fail if the target exists.
* **Nothing is opened automatically.** Message plaintext is shown only as plain
  text (never rich text or HTML). Binary content is not displayed. Files are
  never opened; "Show containing folder" opens the folder only. Decrypted tar
  archives are not extracted automatically: a separate dialog shows every
  entry and refuses absolute paths, `..`, links, devices and FIFOs, and
  oversized or over-long archives.
* **Source files are never modified or deleted** by any workflow.
* **Embedded file names are untrusted.** The name stored inside an OpenPGP
  message is sanitised and shown, but never used to choose the output path.
* **Folder archives leak less.** Owner names and IDs are not stored in the tar
  stream, and no plaintext archive is written to disk: the tar is streamed
  straight into GnuPG.

## 5. What is *not* hidden by encryption

Encryption protects the **content only**. It does not hide:

* recipient key IDs (in every OpenPGP message, unless `--throw-keyids`, which
  this release does not use);
* the approximate size of the content;
* file names, sizes and timestamps of the encrypted files on disk or in transit;
* e-mail headers (sender, recipients, subject, dates) when messages are mailed;
* who communicates with whom, and when (traffic patterns).

The encryption review and result screens repeat this.

## 6. Verification outcomes

Every signature is classified into exactly one of:

`VALID` · `INVALID` · `PUBLIC KEY MISSING` · `UNSUPPORTED ALGORITHM` ·
`KEY EXPIRED` · `KEY REVOKED` · `SIGNATURE EXPIRED` · `INCOMPLETE`

The classification uses GPGME's per-signature status code and summary bits
(`ops.classify_signature`; the full table is tested in
`test_classification_table`). Alongside it, the UI shows the signing subkey
fingerprint, the primary key fingerprint, the claimed identity, the signature
time, the key status, GnuPG's own validity, algorithms, and GnuPG's diagnostic
text. Identity is a separate row with its own label. Status is always a glyph
**and** a word; colour only reinforces it.

## 7. Passphrases and secrets

* **Preferred mode: gpg-agent with a graphical pinentry.** The passphrase never
  enters London Cipher's process. GnuPG's agent handles entry and caching.
  "Automatic" mode selects this whenever a graphical pinentry (`pinentry-qt`,
  `-gnome3`, `-mac`, `-w32` …) is installed.
* **Fallback: in-app dialog (GnuPG loopback pinentry).** The passphrase is typed
  into a Qt password field, passed to GPGME's passphrase callback, and from
  there to gpg-agent. With process isolation, it also crosses the local pipe
  between the UI process and the worker process. It is never written to disk,
  placed on a command line, or logged.
* **Never stored:** there is no column for passphrases or keys in the SQLite
  schema, and `Store.set_pref` refuses preference names that suggest secrets.
  A test runs passphrase-protected operations and scans the database file for
  the passphrase.
* **Memory clearing is not guaranteed.** Python strings are immutable and may
  be copied by the interpreter, by Qt (`QLineEdit` buffers, input methods) and
  by GPGME. London Cipher clears the password fields after use and drops its
  references, but it **cannot guarantee zeroisation** of secret material in
  memory, swap or crash dumps.
* **Clipboard:** copying is always an explicit button. Optional timed clearing
  (default 45 s) clears the clipboard only if it still holds what London
  Cipher copied. Clipboard managers, synchronised clipboards and remote-desktop
  tools may keep their own copies, which London Cipher cannot reach.
* **Private-key material is never shown** in previews. Import previews list
  only metadata, and say plainly when secret material is present.
* **Secret-key export** requires choosing a destination, a review screen
  (fingerprint, full destination path, a warning about synchronised folders),
  explicit checkboxes, and typing the last 8 characters of the fingerprint. The
  export is GnuPG's own passphrase-protected format; a key created without a
  passphrase is exported unprotected.

## 8. Keyrings

* **Dedicated application keyring by default** (`~/.local/share/london-cipher/gnupg`
  on Linux), created with mode 0700. Its `gpg.conf` sets `no-auto-key-retrieve`,
  `no-auto-key-import` and `auto-key-locate local`.
* **An existing GnuPG keyring is used only when explicitly chosen** (the
  `--existing-keyring` command-line flag, or Settings with a confirmation). It
  is never modified by London Cipher's managed settings, but operations you
  perform will change it.
* **Disposable keyrings** (demonstration, tests, backup-restore checks,
  revocation dry runs) are created with mode 0700 in a short path, have their
  agents stopped, and are removed afterwards. Demo keyrings left behind by a
  killed session are cleaned up the next time demo mode starts.
* **Importing never grants trust.** Tests assert that owner trust stays
  `unknown` after importing both public and secret keys.

## 9. Revocation, deletion and backup — what they do *not* do

* **Revoking locally does not notify anyone.** The revocation takes effect in
  this keyring; others learn of it only when you send them the updated public
  key or the certificate.
* **Applying a revocation certificate is dry-run first.** It is applied in a
  disposable keyring that holds only the target key. Only then is the target
  key, as exported from that dry run, imported into the real keyring. A
  "certificate" that bundles other keys or revocations therefore cannot affect
  anything else. GnuPG's `:` accidental-import guard is removed only after an
  explicit confirmation.
* **Deleting a key is not revoking it.** Others can still encrypt to it.
  Deleting a *secret* key makes everything encrypted to it permanently
  unreadable unless a backup exists. The UI states both points and requires a
  typed confirmation.
* **Deletion is not secure erasure.** Removing temporary files, backups or
  exports is ordinary deletion. On SSDs (wear levelling), copy-on-write file
  systems, journaling, snapshots and synchronised folders, earlier copies can
  persist. SQLite runs with `secure_delete=ON`, but that is not an erasure
  guarantee either.
* **Backups are only useful if you can restore them.** The backup assistant
  test-restores the secret key into a temporary keyring and performs an
  encrypt/decrypt and sign/verify round trip, which needs the passphrase.

## 10. Process, filesystem and logging controls

* **Structured subprocess calls only.** The narrow adapter runs `gpgconf`
  (stop or reload agents) and `gpg --list-config`. Executables are resolved
  from GPGME's own configuration (`gpgme_get_dirinfo`), never from `PATH`.
  Calls use argument lists without a shell, a minimal environment, a timeout,
  and a NUL check. No secrets are ever passed as arguments.
* **Paths:** symbolic links are refused as sources; FIFOs, devices and sockets
  are refused; folders are accepted only through the explicit archive workflow.
  The worker opens temporary outputs with `O_NOFOLLOW`. Names from untrusted
  sources have control, bidirectional-override and separator characters
  removed, and Windows-reserved names neutralised.
* **Permissions:** decrypted outputs, secret exports, revocation-certificate
  copies, the metadata database and the diagnostic log are mode 0600, and
  private directories are 0700.
* **Cancellation:** each data block checks for cancellation. If the worker
  does not stop within 3 s, its process group is killed and the parent removes
  the temporary output. Cancelling a 256 MiB encryption took 0.77 s in the recorded demonstration.
* **Logs:** the diagnostic log (`diagnostics.log`) passes every record through
  a redacting filter. The filter removes armoured blocks and secret-looking
  assignments, hides quoted user IDs and e-mail addresses, shortens long hex
  identifiers, and replaces the home directory with `~`. Unhandled-exception
  reports go through the same filter. User-facing backend diagnostics keep
  fingerprints and user IDs (the user needs them) but still remove armoured
  blocks.
* **The activity record** (SQLite) stores operation type, outcome, file base
  names (optional) and fingerprints. It never stores plaintext or passphrases,
  but it is still sensitive metadata, and it can be disabled or cleared.

## 11. Network

The first release is **fully offline**. GPGME contexts are created with the
`offline` flag, the managed keyring disables automatic key retrieval, and no
code path contacts a key server, WKD, update server, telemetry or analytics
service. No cloud AI is involved in any operation. Key discovery (WKD and
keyservers) is a deferred feature. If added, it must be opt-in, show its
source, and feed into the normal import preview.

## 12. Backend behaviours observed during implementation

These were reproduced on Ubuntu 24.04 with GnuPG 2.4.4, GPGME 1.18.0 and the
`gpg` 2.0.0 binding. The evidence is in `docs/VERIFICATION.md` and the tests.

| # | Observation | Consequence in London Cipher |
|---|---|---|
| B1 | When gpg exits before reading all of its input (for example a corrupted ≥ ~4.5 MB ciphertext), **GPGME 1.18 busy-loops** in `poll()`, because the closed pipe returns `POLLERR`, which is never handled. `gpgme_cancel_async` does not break the loop. (strace: `poll([{fd=12, events=POLLOUT}]) = 1 ([{revents=POLLERR}])`, repeating.) Related upstream reports: [T7660](https://dev.gnupg.org/T7660), [T7084](https://dev.gnupg.org/T7084), [T7688](https://static.dev.gnupg.org/T7688.html). | Operations on files and untrusted data run in a supervised worker process. After gpg's `FAILURE gpg-exit`, the supervisor waits 3 s, kills the worker's process group, and reports `Decryption FAILED`. |
| B2 | For a **truncated** OCB ciphertext, gpg reports `gcry_cipher_checktag failed` and exits with status 2, **but GPGME 1.18 returns success**. | Any `FAILURE` status from gpg is treated as a failed operation, and the output is discarded. Tested in `test_truncated_ciphertext`. |
| B3 | On OCB tag failure, gpg 2.4.4 still emits `DECRYPTION_OKAY` and `GOODMDC` before `FAILURE gpg-exit`. | Neither status line is ever treated as proof of integrity. |
| B4 | gpg streams plaintext before integrity is known. | Output is written to a private temporary file and withheld until success (§4). |
| B5 | The `gpg` binding decodes status-line arguments as strict UTF-8 and aborts the whole operation on failure. With GPGME's `full-status`, attacker-controlled bytes (for example Sequoia's binary `salt@notations.sequoia-pgp.org` notation) made valid signatures fail to verify. | `full-status` is not used. The default status forwarding still delivers gpg's `FAILURE` lines, and everything else is read from GPGME's result structures. Regression-tested with Sequoia-made signatures. |
| B6 | GnuPG 2.4 keys advertise LibrePGP's AEAD feature by default, so GnuPG 2.4 senders use the OCB packet (type 20). **Sequoia `sq` 0.33 refuses to decrypt it** ("AEAD Encrypted Data Packet v1 is not considered secure"), while RNP 0.17 accepts it. | The key profiles explain the trade-off. The "broad interoperability" profile uses GnuPG's own `setpref` to publish preferences without OCB (MDC stays advertised); messages to such keys use SEIPD v1, which sq, rnp and GnuPG all decrypt (tested). |
| B7 | The binding's `create_key(passphrase=None)` silently creates an **unprotected** key (it sets `GPGME_CREATE_NOPASSWD`). | London Cipher always passes `passphrase=True` (agent or loopback). An unprotected key needs an explicit, warned opt-in. |

## 13. Standards context

* **RFC 9580** (July 2024) is the current IETF OpenPGP specification. It
  obsoletes RFC 4880, 5581 and 6637 and defines version 6 keys
  ([rfc-editor.org/info/rfc9580](https://www.rfc-editor.org/info/rfc9580)).
* **GnuPG 2.4 does not implement RFC 9580 v6 keys.** It follows the separate
  LibrePGP draft (v5 keys, OCB packet type 20)
  ([draft-koch-librepgp](https://datatracker.ietf.org/doc/draft-koch-librepgp/);
  [Debian wiki](https://wiki.debian.org/OpenPGP/Sequoia)). In practice, GnuPG
  2.4 *generates v4 keys*, and the incompatibility shows up as the OCB packet
  (B6).
* London Cipher therefore describes key profiles in terms of compatibility
  trade-offs, and does not name a universal "strongest" setting.

The official gnupg.org and rfc-editor.org sites could not be reached from the
build environment. API facts were checked against the installed `gpgme.h`
(1.18.0), the binding's source, Debian package copyright files, and the
installed tools' behaviour; standards facts were taken from search results
pointing to the sources linked above.
