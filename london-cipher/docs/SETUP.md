# Platform setup

London Cipher needs four things:

1. **GnuPG 2.2 or newer** (gpg, gpg-agent, gpgconf), from the operating system or
   a trusted distribution. GnuPG is not bundled.
2. **GPGME** (library and development headers), the API London Cipher uses to drive GnuPG.
3. The official GPGME Python binding **`gpg`** (the gpgmepy project, PyPI name
   `gpg`, version ≥ 2.0 recommended). It is compiled locally against your
   GPGME with SWIG.
4. **PySide6** 6.6 or newer.

Optional: a graphical **pinentry** (`pinentry-qt`, `pinentry-gnome3`,
`pinentry-mac`, Gpg4win's pinentry). With one installed, passphrases are
entered in GnuPG's own dialog and never pass through London Cipher.

Python 3.10 or newer is required (tested with 3.13).

## Linux (Debian / Ubuntu) — verified

```bash
sudo apt install gnupg libgpgme-dev swig pinentry-qt python3-venv python3-dev build-essential
```

```bash
cd london-cipher
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip setuptools wheel
```

```bash
# Build the official binding against the system GPGME, using the system SWIG.
# (--no-build-isolation avoids pip trying to compile SWIG from source.)
pip install --no-build-isolation "gpg>=2.0"
python -c "import gpg; print(gpg.version.versionstr, gpg.core.check_version(None))"
```

```bash
pip install -e ".[test]"
london-cipher
```

On a minimal system or container, Qt may also need: `libegl1 libgl1
libxkbcommon0 libxkbcommon-x11-0 libfontconfig1 libdbus-1-3 libxcb-cursor0
fonts-dejavu-core`.

Ubuntu's own `python3-gpg` package also works, but only with Ubuntu's system
Python. With another Python (pyenv, deadsnakes, `/usr/local`), build the
binding as shown above.

### Fedora

```bash
sudo dnf install gnupg2 gpgme-devel swig pinentry-qt python3-devel gcc
```

Then follow the same virtual-environment steps. (Not tested in this release.)

## macOS (not tested in this release)

```bash
brew install gnupg gpgme swig pinentry-mac
echo "pinentry-program $(brew --prefix)/bin/pinentry-mac" >> ~/.local/share/london-cipher/gnupg/gpg-agent.conf
```

Then create the virtual environment and run `pip install --no-build-isolation
"gpg>=2.0"`. If the build cannot find `gpgme.h`, set
`CFLAGS=-I$(brew --prefix)/include` and `LDFLAGS=-L$(brew --prefix)/lib`.
When a graphical pinentry is found, London Cipher writes `pinentry-program`
into its *own* application keyring automatically.

## Windows (not tested in this release)

Install [Gpg4win](https://gpg4win.org), which provides GnuPG, GPGME and
pinentry. Building the `gpg` Python binding on Windows requires the GPGME
development files and SWIG, and is not routinely supported upstream. Treat
Windows as **platform-dependent and unverified**. The isolation layer falls
back to terminating the worker process (there are no POSIX process groups),
and output finalisation uses `os.rename`, which refuses to overwrite.

## Where things are stored

| Item | Linux default | Notes |
|---|---|---|
| Application keyring | `~/.local/share/london-cipher/gnupg` | mode 0700; a GnuPG home dedicated to London Cipher |
| Metadata database | `~/.local/share/london-cipher/london-cipher.sqlite3` | mode 0600; preferences, contacts, activity; no secrets |
| Diagnostic log | `~/.local/share/london-cipher/diagnostics.log` | mode 0600; redacted |

Set `LONDON_CIPHER_DATA_DIR` to use another location. On macOS the base is
`~/Library/Application Support/London Cipher`; on Windows, `%LOCALAPPDATA%\London Cipher`.

## Using your existing GnuPG keyring

Only when explicitly requested:

```bash
london-cipher --existing-keyring ~/.gnupg
```

Alternatively, use Settings → Keyring → "Use an existing GnuPG keyring…" (a
confirmation is required, and it takes effect after a restart). London Cipher
does not write its managed `gpg.conf` into an existing keyring.

## Headless use and tests

```bash
QT_QPA_PLATFORM=offscreen python -m pytest            # full suite
python -m pytest -m "not slow and not interop"         # quick subset
london-cipher demo                                     # scripted demonstration, no GUI
london-cipher capabilities                             # JSON capability report
```

The interoperability tests need Sequoia's `sq` and RNP (`apt install sq rnp`).
They are skipped automatically when those tools are missing.
