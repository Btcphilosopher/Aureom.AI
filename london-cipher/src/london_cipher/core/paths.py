"""Filesystem locations, path validation and safe output naming."""

from __future__ import annotations

import os
import re
import stat
import sys
import unicodedata
from pathlib import Path

from .errors import InputRejected, OutputError

APP_DIR_NAME = "london-cipher"

# Extensions that indicate OpenPGP data produced by common tools.
CIPHERTEXT_SUFFIXES = (".gpg", ".pgp", ".asc")
SIGNATURE_SUFFIXES = (".sig", ".asc")

_WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def app_data_dir() -> Path:
    """Per-user data directory (not synchronised by default on any platform)."""
    override = os.environ.get("LONDON_CIPHER_DATA_DIR")
    if override:
        return Path(override)
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "London Cipher"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "London Cipher"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / APP_DIR_NAME


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` (mode 0700) or verify an existing one is private.

    Refuses symlinks and, on POSIX, directories owned by another user or
    readable by group/others (GnuPG itself warns about unsafe homedirs).
    """
    path = Path(path)
    if path.is_symlink():
        raise InputRejected(f"Refusing to use a symbolic link as a private directory: {path}")
    if not path.exists():
        path.mkdir(mode=0o700, parents=True)
    if not path.is_dir():
        raise InputRejected(f"Not a directory: {path}")
    if os.name == "posix":
        st = path.stat()
        if st.st_uid != os.getuid():
            raise InputRejected(f"Directory is owned by another user: {path}")
        if stat.S_IMODE(st.st_mode) & 0o077:
            os.chmod(path, 0o700)
    return path


def validate_source_file(path: str | os.PathLike, *, allow_symlink: bool = False) -> Path:
    """Validate a user-selected input file.

    * must exist and be a regular file (no FIFOs, devices, sockets, dirs);
    * symbolic links are refused unless explicitly allowed, in which case the
      resolved target must itself be a regular file.
    """
    p = Path(path)
    try:
        lst = p.lstat()
    except FileNotFoundError:
        raise InputRejected(f"File not found: {p.name}") from None
    if stat.S_ISLNK(lst.st_mode):
        if not allow_symlink:
            raise InputRejected(
                f"'{p.name}' is a symbolic link. Select the target file directly "
                "(links are refused to avoid reading an unexpected file)."
            )
        p = p.resolve(strict=True)
        lst = p.stat()
    if stat.S_ISDIR(lst.st_mode):
        raise InputRejected(
            f"'{p.name}' is a folder. Use the explicit folder-archive workflow to encrypt folders."
        )
    if not stat.S_ISREG(lst.st_mode):
        raise InputRejected(f"'{p.name}' is not a regular file (device, pipe or socket).")
    return p


def validate_output_dir(path: str | os.PathLike) -> Path:
    d = Path(path)
    if not d.exists():
        raise OutputError(f"Output folder does not exist: {d}")
    if d.is_symlink():
        d = d.resolve(strict=True)
    if not d.is_dir():
        raise OutputError(f"Output location is not a folder: {d}")
    if not os.access(d, os.W_OK | os.X_OK):
        raise OutputError(f"Output folder is not writable: {d}")
    return d


def sanitize_filename(name: str | None, *, fallback: str = "decrypted-output", max_len: int = 180) -> str:
    """Make an untrusted file name safe to use as a single path component.

    Used for names embedded in OpenPGP literal data packets or archives, which
    are attacker-controlled.  Strips directory components, control and
    bidirectional-override characters, leading dots, Windows-reserved names
    and trailing dots/spaces.
    """
    if not name:
        return fallback
    name = unicodedata.normalize("NFC", str(name))
    # Keep only the last path component for either separator.
    name = re.split(r"[\\/]", name)[-1]
    cleaned = []
    for ch in name:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn"):
            continue  # control, format (incl. RTL override), surrogate, private, unassigned
        if ch in '<>:"|?*':
            ch = "_"
        cleaned.append(ch)
    name = "".join(cleaned).strip().lstrip(".").rstrip(". ")
    if not name or name in (".", ".."):
        return fallback
    stem = name.split(".")[0].upper()
    if stem in _WINDOWS_RESERVED:
        name = "_" + name
    if len(name.encode("utf-8")) > max_len:
        base, dot, ext = name.rpartition(".")
        if dot and len(ext) <= 16 and base:
            keep = max_len - len(ext.encode()) - 1
            name = _truncate_utf8(base, keep) + "." + ext
        else:
            name = _truncate_utf8(name, max_len)
    return name


def _truncate_utf8(s: str, max_bytes: int) -> str:
    out = s.encode("utf-8")[:max_bytes]
    return out.decode("utf-8", errors="ignore")


def encrypted_name(src: Path, *, armor: bool) -> str:
    return src.name + (".asc" if armor else ".gpg")


def signature_name(src: Path, *, armor: bool) -> str:
    return src.name + (".asc" if armor else ".sig")


def decrypted_name(src: Path) -> str:
    name = src.name
    lower = name.lower()
    for suf in CIPHERTEXT_SUFFIXES:
        if lower.endswith(suf) and len(name) > len(suf):
            return sanitize_filename(name[: -len(suf)])
    return sanitize_filename(name + ".decrypted")


def unique_path(directory: Path, name: str) -> Path:
    """Return a non-existing path in ``directory`` based on ``name``.

    Never returns an existing file: collisions get " (1)", " (2)", ...
    The caller still finalises with an exclusive operation, so a race with
    another process cannot cause an overwrite.
    """
    directory = Path(directory)
    candidate = directory / name
    if not os.path.lexists(candidate):
        return candidate
    stem, dot, ext = name.partition(".")
    for i in range(1, 10_000):
        alt = f"{stem} ({i}){dot}{ext}"
        candidate = directory / alt
        if not os.path.lexists(candidate):
            return candidate
    raise OutputError("Could not find a free output file name.")


SYNC_FOLDER_HINTS = ("dropbox", "onedrive", "icloud", "google drive", "googledrive", "nextcloud", "owncloud", "mega", "box sync", "pcloud", "sync")


def looks_synchronised(path: Path) -> bool:
    """Heuristic: is this path inside a cloud-synchronised folder?"""
    parts = [p.lower() for p in Path(path).resolve().parts]
    return any(any(h in part for h in SYNC_FOLDER_HINTS) for part in parts)
