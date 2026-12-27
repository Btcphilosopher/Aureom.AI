"""Writing into directories that sandboxed programs can change as well.

A program could leave a symbolic link where a file or directory is expected and so redirect a write to
anywhere on the machine. These functions walk down one directory at a time and never follow a link.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import stat
from pathlib import Path


class LinkInPath(ValueError):
    def __init__(self, path: str) -> None:
        super().__init__(f"{path} leads through a symbolic link, so it is not written.")


def _parent(root: Path, parts: list[str], *, create: bool) -> int:
    """A descriptor of the directory that holds the last part."""
    descriptor = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for i, part in enumerate(parts[:-1]):
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o755, dir_fd=descriptor)
            try:
                following = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=descriptor)
            except NotADirectoryError as exc:
                raise LinkInPath("/".join(parts[: i + 1])) from exc
            os.close(descriptor)
            descriptor = following
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _parts(relative: str) -> list[str]:
    parts = relative.split("/")
    if not relative or any(p in ("", ".", "..") for p in parts):
        raise ValueError(f"Not a relative path: {relative!r}")
    return parts


def write_inside(root: Path, relative: str, data: str | bytes, *, executable: bool | None = None) -> None:
    """Replace or create a file. It is complete or unchanged at any time; a link in its place is replaced, not followed."""
    parts = _parts(relative)
    parent = _parent(root, parts, create=True)
    temporary = f".genii-{secrets.token_hex(6)}"
    try:
        if executable is None:
            with contextlib.suppress(FileNotFoundError):
                present = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                executable = stat.S_ISREG(present.st_mode) and bool(present.st_mode & 0o100)
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data.encode() if isinstance(data, str) else data)
                os.fchmod(handle.fileno(), 0o755 if executable else 0o644)
            os.replace(temporary, parts[-1], src_dir_fd=parent, dst_dir_fd=parent)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=parent)
            raise
    finally:
        os.close(parent)


def link_inside(root: Path, relative: str, target: str) -> None:
    """Create a symbolic link, as version control does when it checks one out."""
    parts = _parts(relative)
    remove_inside(root, relative)
    parent = _parent(root, parts, create=True)
    try:
        os.symlink(target, parts[-1], dir_fd=parent)
    finally:
        os.close(parent)


def remove_inside(root: Path, relative: str) -> None:
    """Delete a file or link, if it is there."""
    parts = _parts(relative)
    with contextlib.suppress(FileNotFoundError):
        parent = _parent(root, parts, create=False)
        try:
            os.unlink(parts[-1], dir_fd=parent)
        finally:
            os.close(parent)
