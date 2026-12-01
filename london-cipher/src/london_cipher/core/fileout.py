"""Atomic, non-overwriting output files.

Outputs are written to a private temporary file (mode 0600) in the
destination directory and only become visible under their final name after
the backend operation has fully succeeded, including integrity checks.  The
finalisation never replaces an existing file: it uses ``os.link`` (POSIX,
fails if the target exists) or ``os.rename`` on Windows (which also refuses
to replace).  On failure or cancellation the temporary file is removed.

Note: removing a temporary file is ordinary deletion, not secure erasure.
On SSDs, copy-on-write and synchronised file systems, earlier blocks may
persist.  See docs/SECURITY_MODEL.md.
"""

from __future__ import annotations

import errno
import logging
import os
import tempfile
from pathlib import Path

from .errors import OutputError

log = logging.getLogger(__name__)

TEMP_PREFIX = ".lc-partial-"
TEMP_SUFFIX = ".tmp"


class AtomicOutput:
    """A temporary output that is finalised exclusively, or discarded."""

    def __init__(self, final_path: Path, *, sensitive: bool):
        self.final_path = Path(final_path)
        self.sensitive = sensitive
        directory = self.final_path.parent
        fd, tmp = tempfile.mkstemp(prefix=TEMP_PREFIX, suffix=TEMP_SUFFIX, dir=directory)
        os.close(fd)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        self.temp_path = Path(tmp)
        self._done = False

    # The temp file is created by the parent; the worker opens it for writing
    # with O_NOFOLLOW so it cannot be redirected through a symlink swap.
    @staticmethod
    def open_for_writing(path: str | os.PathLike):
        flags = os.O_WRONLY | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
        return os.fdopen(fd, "wb", buffering=1024 * 1024)

    def commit(self) -> Path:
        if self._done:
            raise OutputError("Output already finalised.")
        try:
            with open(self.temp_path, "rb") as f:
                os.fsync(f.fileno())
        except OSError:
            pass
        if not self.sensitive and os.name == "posix":
            umask = os.umask(0)
            os.umask(umask)
            os.chmod(self.temp_path, 0o666 & ~umask)
        try:
            if os.name == "nt":
                os.rename(self.temp_path, self.final_path)  # fails if target exists
            else:
                try:
                    os.link(self.temp_path, self.final_path)  # fails if target exists
                except OSError as e:
                    if e.errno in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV) or e.errno == getattr(errno, "EMLINK", -1):
                        # File system without hard links: create the name
                        # exclusively, then move the content over it.
                        fd = os.open(self.final_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                        os.close(fd)
                        os.replace(self.temp_path, self.final_path)
                    else:
                        raise
                else:
                    os.unlink(self.temp_path)
        except FileExistsError:
            self.abort()
            raise OutputError(
                f"'{self.final_path.name}' appeared while the operation was running; "
                "nothing was overwritten and the result was discarded."
            ) from None
        except OSError as e:
            self.abort()
            raise OutputError(f"Could not finalise output: {e.strerror}") from None
        self._done = True
        return self.final_path

    def abort(self) -> None:
        if self._done:
            return
        self._done = True
        try:
            os.unlink(self.temp_path)
        except FileNotFoundError:
            pass
        except OSError as e:  # pragma: no cover - reported, not fatal
            log.warning("Could not remove temporary output: %s", e.strerror)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.abort()
        return False


def leftover_temp_files(directory: Path) -> list[Path]:
    """Temporary outputs left in ``directory`` (e.g. after a crash)."""
    return sorted(p for p in Path(directory).glob(TEMP_PREFIX + "*" + TEMP_SUFFIX))
