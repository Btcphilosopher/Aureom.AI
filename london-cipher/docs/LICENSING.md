# Licensing

**London Cipher's own licence has not been chosen yet.** The project owner
needs to choose one before distribution. `pyproject.toml` therefore declares
no `license` field.

## Dependencies

| Component | Version used | Licence | Source of this information | How it is used |
|---|---|---|---|---|
| GnuPG | 2.4.4 | GPL-3.0-or-later | Debian `copyright` file of the `gpg` package | Separate program, invoked by GPGME. Not linked, not bundled. |
| GPGME | 1.18.0 | LGPL-2.1-or-later | Debian `copyright` file of `libgpgme11t64` | Shared library (loaded by the binding; bundled by PyInstaller). |
| `gpg` Python binding (gpgmepy) | 2.0.0 | LGPL-2.1-or-later (library); GPL-2.0-or-later (tests/examples) | PyPI package metadata (`PKG-INFO`) | Python extension module. |
| PySide6 / Qt | 6.12.1 | LGPL-3.0 (or GPL / commercial) | Qt for Python licensing | Python extension modules and shared libraries. |
| SQLite | system | Public domain | sqlite.org | Through Python's `sqlite3` module. |
| Python | 3.13 | PSF License | python.org | Runtime. |
| **Test-only:** Sequoia `sq` | 0.33.0 | LGPL-2.0-or-later / GPL-2.0-or-later | Debian `copyright` file | Interoperability tests only; not distributed. |
| **Test-only:** RNP | 0.17.0 | BSD-2-Clause | Debian `copyright` file | Interoperability tests only; not distributed. |
| **Build-only:** PyInstaller | 6.22.3 | GPL-2.0 with bootloader exception | PyInstaller documentation | Packaging tool; the bootloader exception permits distributing built applications. |

## Compatibility notes (not legal advice)

* LGPL components (GPGME, the binding, Qt/PySide6) may be used by an
  application under any licence, provided recipients can replace or relink
  those libraries. PyInstaller's one-folder layout keeps them as separate
  files, and the source of LGPL components must be offered with any binary
  distribution.
* GnuPG runs as a separate executable and is not distributed with London
  Cipher, so its GPL does not extend to London Cipher.
* GPL-3.0-or-later and LGPL-3.0-or-later are both straightforwardly compatible
  with every dependency listed. A permissive licence is also possible, subject
  to the LGPL obligations above.
