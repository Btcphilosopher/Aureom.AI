"""Explicit folder-archive workflow.

Encrypting a folder is an explicit choice: the folder is packed as a POSIX
(pax) tar stream that is fed straight into GnuPG - no plaintext archive is
written to disk.  Only regular files and directories are included; symbolic
links, devices, FIFOs and sockets are skipped and reported.  Owner names and
numeric IDs are not recorded.

Decrypting never extracts automatically.  A decrypted tar file can be
inspected and then extracted through :func:`extract_archive`, which validates
every member (no absolute paths, no ``..``, no links or special files) and
enforces entry-count, size and depth limits before writing anything.
"""

from __future__ import annotations

import os
import shutil
import stat
import tarfile
import threading
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .errors import InputRejected, OutputError
from .paths import sanitize_filename, unique_path


@dataclass
class ArchiveLimits:
    max_entries: int = 50_000
    max_total_bytes: int = 16 * 1024 ** 3
    max_file_bytes: int = 8 * 1024 ** 3
    max_depth: int = 64
    max_name_bytes: int = 4096


@dataclass
class FolderManifest:
    root_name: str
    files: list[tuple[str, int]] = field(default_factory=list)  # (relative posix path, size)
    directories: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (path, reason)
    total_bytes: int = 0

    @property
    def estimated_tar_size(self) -> int:
        n = len(self.files) + len(self.directories) + 1
        data = sum(((s + 511) // 512) * 512 for _, s in self.files)
        return data + n * 1536 + 10240  # header + pax header per entry, end blocks

    def to_dict(self) -> dict:
        return {"root": self.root_name, "file_count": len(self.files), "directory_count": len(self.directories),
                "total_bytes": self.total_bytes, "skipped": self.skipped[:200]}


def scan_folder(folder: Path, limits: ArchiveLimits | None = None) -> FolderManifest:
    limits = limits or ArchiveLimits()
    folder = Path(folder)
    if folder.is_symlink():
        raise InputRejected("The selected folder is a symbolic link; select the real folder.")
    if not folder.is_dir():
        raise InputRejected("Not a folder.")
    root = sanitize_filename(folder.name, fallback="archive")
    m = FolderManifest(root_name=root)
    for dirpath, dirnames, filenames in os.walk(folder, followlinks=False):
        rel_dir = Path(dirpath).relative_to(folder)
        for d in list(dirnames):
            p = Path(dirpath) / d
            if p.is_symlink():
                m.skipped.append((str(rel_dir / d), "symbolic link"))
                dirnames.remove(d)
            else:
                m.directories.append((PurePosixPath(*rel_dir.parts) / d).as_posix())
        for fname in filenames:
            p = Path(dirpath) / fname
            rel = (PurePosixPath(*rel_dir.parts) / fname).as_posix()
            st = p.lstat()
            if stat.S_ISLNK(st.st_mode):
                m.skipped.append((rel, "symbolic link"))
                continue
            if not stat.S_ISREG(st.st_mode):
                m.skipped.append((rel, "not a regular file"))
                continue
            m.files.append((rel, st.st_size))
            m.total_bytes += st.st_size
        if len(m.files) + len(m.directories) > limits.max_entries:
            raise InputRejected(f"The folder has more than {limits.max_entries} entries.")
    return m


class TarStreamer:
    """Writes a tar stream of a folder into a pipe from a background thread."""

    def __init__(self, folder: Path, manifest: FolderManifest):
        self.folder, self.manifest = Path(folder), manifest
        self._r, self._w = os.pipe()
        self._thread = threading.Thread(target=self._run, name="tar-stream", daemon=True)
        self._error: BaseException | None = None
        self._stop = threading.Event()

    def _tarinfo(self, name: str, *, is_dir: bool, size: int = 0, mtime: float = 0) -> tarfile.TarInfo:
        ti = tarfile.TarInfo(name)
        ti.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
        ti.size = 0 if is_dir else size
        ti.mode = 0o700 if is_dir else 0o600
        ti.mtime = int(mtime)
        ti.uid = ti.gid = 0
        ti.uname = ti.gname = ""
        return ti

    def _run(self):
        try:
            with os.fdopen(self._w, "wb", buffering=1024 * 1024) as out, \
                    tarfile.open(fileobj=out, mode="w|", format=tarfile.PAX_FORMAT) as tar:
                root = self.manifest.root_name
                tar.addfile(self._tarinfo(root, is_dir=True, mtime=self.folder.stat().st_mtime))
                for d in self.manifest.directories:
                    if self._stop.is_set():
                        return
                    tar.addfile(self._tarinfo(f"{root}/{d}", is_dir=True,
                                              mtime=(self.folder / d).stat().st_mtime))
                for rel, size in self.manifest.files:
                    if self._stop.is_set():
                        return
                    path = self.folder / rel
                    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                    with os.fdopen(fd, "rb") as f:
                        st = os.fstat(f.fileno())
                        if not stat.S_ISREG(st.st_mode) or st.st_size != size:
                            raise InputRejected(f"'{rel}' changed while being archived.")
                        tar.addfile(self._tarinfo(f"{root}/{rel}", is_dir=False, size=size, mtime=st.st_mtime), f)
        except BrokenPipeError:
            pass  # reader stopped (cancellation / failure)
        except BaseException as e:  # reported to the caller
            self._error = e

    def start(self):
        self._thread.start()

    def reader_file(self):
        return os.fdopen(self._r, "rb", buffering=0)

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=10)

    def raise_if_failed(self):
        if self._error is not None:
            if isinstance(self._error, InputRejected):
                raise self._error
            raise InputRejected(f"Could not archive the folder: {self._error}")


# --------------------------------------------------------------------------
# Inspection and extraction (separate, explicit workflow)
# --------------------------------------------------------------------------

@dataclass
class ArchiveEntry:
    name: str
    kind: str
    size: int


@dataclass
class ArchiveInspection:
    entries: list[ArchiveEntry]
    total_bytes: int
    problems: list[str]

    @property
    def safe(self) -> bool:
        return not self.problems


def _member_problem(m: tarfile.TarInfo, limits: ArchiveLimits) -> str | None:
    name = m.name
    if len(name.encode("utf-8", "surrogateescape")) > limits.max_name_bytes:
        return f"{name[:60]}...: name too long"
    if "\x00" in name:
        return "member name contains NUL"
    if name.startswith(("/", "\\")) or (len(name) > 1 and name[1] == ":"):
        return f"{name}: absolute path"
    parts = PurePosixPath(name.replace("\\", "/")).parts
    if any(p == ".." for p in parts):
        return f"{name}: contains '..' (path traversal)"
    if len(parts) > limits.max_depth:
        return f"{name}: nesting deeper than {limits.max_depth}"
    if m.issym() or m.islnk():
        return f"{name}: link entries are not extracted"
    if not (m.isreg() or m.isdir()):
        return f"{name}: special file (device, FIFO) is not extracted"
    if m.isreg() and m.size > limits.max_file_bytes:
        return f"{name}: larger than the per-file limit"
    return None


def inspect_archive(path: Path, limits: ArchiveLimits | None = None) -> ArchiveInspection:
    limits = limits or ArchiveLimits()
    entries, problems, total = [], [], 0
    try:
        with tarfile.open(path, mode="r:") as tar:  # plain tar only; no implicit decompression
            for i, m in enumerate(tar):
                if i >= limits.max_entries:
                    problems.append(f"more than {limits.max_entries} entries")
                    break
                kind = "dir" if m.isdir() else "file" if m.isreg() else "link" if (m.issym() or m.islnk()) else "special"
                entries.append(ArchiveEntry(m.name, kind, m.size if m.isreg() else 0))
                p = _member_problem(m, limits)
                if p:
                    problems.append(p)
                if m.isreg():
                    total += m.size
                    if total > limits.max_total_bytes:
                        problems.append("total extracted size exceeds the limit")
                        break
    except tarfile.TarError as e:
        raise InputRejected(f"Not a valid tar archive: {e}") from None
    return ArchiveInspection(entries=entries, total_bytes=total, problems=problems)


def extract_archive(path: Path, destination_parent: Path, limits: ArchiveLimits | None = None) -> Path:
    """Extract a validated archive into a *new* folder under ``destination_parent``."""
    limits = limits or ArchiveLimits()
    inspection = inspect_archive(path, limits)
    if not inspection.safe:
        raise InputRejected("Archive failed validation: " + "; ".join(inspection.problems[:10]))
    free = shutil.disk_usage(destination_parent).free
    if inspection.total_bytes + 64 * 1024 * 1024 > free:
        raise OutputError("Not enough free disk space to extract this archive.")
    base = sanitize_filename(Path(path).name.removesuffix(".tar") + " (extracted)", fallback="extracted")
    dest = unique_path(Path(destination_parent), base)
    dest.mkdir(mode=0o700)
    written = 0
    try:
        with tarfile.open(path, mode="r:") as tar:
            for m in tar:
                if _member_problem(m, limits):  # re-check while streaming
                    raise InputRejected("Archive changed during extraction.")
                rel = PurePosixPath(m.name.replace("\\", "/"))
                safe_parts = [sanitize_filename(p, fallback="_") for p in rel.parts if p not in ("", ".")]
                if not safe_parts:
                    continue
                target = dest.joinpath(*safe_parts)
                if os.path.commonpath([dest.resolve(), target.parent.resolve()]) != str(dest.resolve()):
                    raise InputRejected("Archive member resolves outside the destination.")
                if m.isdir():
                    target.mkdir(mode=0o700, parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                src = tar.extractfile(m)
                if src is None:
                    continue
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                with os.fdopen(fd, "wb") as out:
                    while True:
                        chunk = src.read(1024 * 1024)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limits.max_total_bytes:
                            raise InputRejected("Extraction exceeded the size limit.")
                        out.write(chunk)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    return dest
