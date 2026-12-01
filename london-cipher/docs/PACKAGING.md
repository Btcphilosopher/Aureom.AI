# Packaging

GnuPG is **never bundled**. It is a separate GPL program, it must receive
security updates from the platform, and gpg-agent and pinentry integrate with
the user's desktop session. Every package below expects GnuPG (and, for the
wheel, GPGME) to be installed on the target system.

## 1. Python wheel — verified

```bash
. .venv/bin/activate
pip wheel . --no-deps --no-build-isolation -w dist
```

This produces `dist/london_cipher-0.1.0-py3-none-any.whl` (pure Python). To install it on a target:

```bash
pip install --no-build-isolation "gpg>=2.0"      # compiled against the target's GPGME
pip install london_cipher-0.1.0-py3-none-any.whl
london-cipher
```

**Verified:** the wheel was installed into a fresh virtual environment, then
`london-cipher capabilities` and `london-cipher demo` (12/12 steps) were run
from that installation.

## 2. PyInstaller one-folder application — verified on Linux

```bash
pip install pyinstaller
cd packaging
pyinstaller london-cipher.spec --noconfirm
```

The output is `packaging/dist/london-cipher/` (about 198 MB). It contains the
Python runtime, PySide6/Qt, the compiled `gpg` binding and `libgpgme`.

* The entry point is `packaging/launcher.py`. It calls
  `multiprocessing.freeze_support()`, which is required because operations run
  in `spawn` worker processes.
* **Verified:** with PyInstaller 6.22.3, the frozen binary ran
  `capabilities`, the full 12-step demonstration (exercising frozen worker
  processes), and the offscreen GUI screenshot driver (16 screens).

### Distributing the folder

* **Linux:** ship the folder as a tarball, or wrap it in an AppImage or Flatpak.
  A Flatpak needs host access to `gpg` and `gpg-agent`, or a GnuPG built into
  the sandbox. Desktop entry: `Exec=london-cipher`.
* **macOS (untested):** add a `BUNDLE(...)` step to the spec to produce
  `London Cipher.app`. Sign it with a Developer ID (`codesign --deep
  --options runtime`) and notarise it (`xcrun notarytool`). Users install
  GnuPG separately (GPG Suite or Homebrew).
* **Windows (untested):** build on Windows against Gpg4win's GPGME, then sign
  the executable (`signtool sign /fd sha256 /tr <timestamp-url>`) and wrap it
  in an installer (MSIX or Inno Setup) that checks for Gpg4win.

## 3. Release checklist

* Build on the oldest OS version you support, so the bundled libraries stay compatible.
* Run `python -m pytest` (including the interop tests) on the build host.
* Run `london-cipher demo` with the packaged binary.
* Publish SHA-256 checksums and an OpenPGP detached signature for every
  artefact. London Cipher can produce the signature itself; publish the
  release key's fingerprint through an independent channel.
* Review the licences of everything bundled (see [LICENSING.md](LICENSING.md)).
  PySide6/Qt (LGPLv3) must remain replaceable by the user: the one-folder
  layout keeps the Qt libraries as separate files.
* Never include keyrings, test keys or `artifacts/` in a package. Test and
  demonstration identities are generated at run time in disposable keyrings.
