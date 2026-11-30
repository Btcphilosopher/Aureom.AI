"""Autosave and crash recovery.

* Each running application session registers itself in
  ``<user data>/sessions/<session>.json`` (pid, host, project path, autosave
  location). A clean exit removes the record.
* Autosave writes the document with the same atomic bundle writer as Save to
  ``<project>.aureomcgi/autosave/autosave.aureomcgi`` (or, for an unsaved
  project, ``<user data>/autosave/<project_id>.aureomcgi``) plus
  ``autosave_info.json``.
* On start-up, session records whose process is no longer running are crash
  leftovers. If their autosave is newer than the last explicit save, the user
  is offered recovery; restored documents are marked unsaved.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import shutil
import socket
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from ..core.scene import Document
from ..engine.config import user_data_dir
from .store import EXTENSION, LoadResult, ProjectError, atomic_write_bytes, load_project, read_manifest, save_project

DEFAULT_INTERVAL_S = 60.0


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259          # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def sessions_dir() -> Path:
    d = user_data_dir() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def autosave_location(project_path: Path | None, project_id: str) -> Path:
    if project_path is not None:
        return Path(project_path) / "autosave" / f"autosave{EXTENSION}"
    d = user_data_dir() / "autosave"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{project_id}{EXTENSION}"


class SessionRecord:
    def __init__(self):
        self.session_id = uuid.uuid4().hex
        self.path = sessions_dir() / f"{self.session_id}.json"
        self.data = {"session_id": self.session_id, "pid": os.getpid(), "host": socket.gethostname(),
                     "started_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(), "project_path": None,
                     "project_id": None, "autosave_path": None}

    def update(self, **kw):
        self.data.update({k: (str(v) if isinstance(v, Path) else v) for k, v in kw.items()})
        atomic_write_bytes(self.path, json.dumps(self.data, indent=1).encode())

    def close(self):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


@dataclass
class RecoveryCandidate:
    session_file: Path
    project_path: Path | None
    project_id: str
    autosave_path: Path
    autosave_revision: int
    autosave_time: str
    saved_time: str | None
    name: str

    def describe(self) -> str:
        where = str(self.project_path) if self.project_path else "unsaved project"
        return (f"'{self.name}' ({where}) — autosaved {self.autosave_time} at revision {self.autosave_revision}; "
                f"last explicit save {self.saved_time or 'never'}")


class Autosaver:
    def __init__(self, interval_s: float = DEFAULT_INTERVAL_S):
        self.interval_s = interval_s
        self.last_time = time.monotonic()
        self.last_revision: int | None = None
        self.last_path: Path | None = None
        self.count = 0

    def due(self, doc: Document, dirty: bool, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        return dirty and doc.revision != self.last_revision and now - self.last_time >= self.interval_s

    def autosave(self, doc: Document, project_path: Path | None) -> Path:
        target = autosave_location(project_path, doc.project_id)
        if target.exists():
            try:
                if read_manifest(target).get("project_id") != doc.project_id:
                    shutil.rmtree(target)
            except ProjectError:
                shutil.rmtree(target, ignore_errors=True)
        save_project(doc, target)
        info = {"revision": doc.revision, "time_utc": _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat(),
                "project_path": str(project_path) if project_path else None, "project_id": doc.project_id,
                "name": doc.name}
        atomic_write_bytes(target / "autosave_info.json", json.dumps(info, indent=1).encode())
        self.last_time = time.monotonic()
        self.last_revision = doc.revision
        self.last_path = target
        self.count += 1
        return target


def find_recoverable(current_session: str | None = None) -> list[RecoveryCandidate]:
    out = []
    host = socket.gethostname()
    for f in sorted(sessions_dir().glob("*.json")):
        try:
            rec = json.loads(f.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if rec.get("session_id") == current_session:
            continue
        if rec.get("host") == host and pid_alive(int(rec.get("pid", -1))):
            continue                                  # still running
        ap = rec.get("autosave_path")
        if not ap or not (Path(ap) / "autosave_info.json").exists():
            f.unlink(missing_ok=True)
            continue
        info = json.loads((Path(ap) / "autosave_info.json").read_text("utf-8"))
        saved_time, saved_rev = None, None
        pp = rec.get("project_path")
        if pp and (Path(pp) / "manifest.json").exists():
            try:
                m = read_manifest(Path(pp))
                saved_time, saved_rev = m.get("modified_utc"), m.get("revision")
            except ProjectError:
                pass
        if saved_time and saved_time >= info["time_utc"] and saved_rev == info["revision"]:
            f.unlink(missing_ok=True)                 # autosave is not newer than the saved project
            continue
        out.append(RecoveryCandidate(f, Path(pp) if pp else None, info["project_id"], Path(ap), info["revision"],
                                     info["time_utc"], saved_time, info.get("name", "Untitled")))
    return out


def restore(candidate: RecoveryCandidate) -> LoadResult:
    """Load the autosaved document. Assets resolve against the original
    project folder (the caller re-associates the document with it)."""
    res = load_project(candidate.autosave_path)
    if candidate.project_path is not None:
        from .assets import check_assets
        res.missing_assets = [r for r in check_assets(res.document, candidate.project_path) if r["status"] != "ok"]
    candidate.session_file.unlink(missing_ok=True)
    return res


def discard(candidate: RecoveryCandidate) -> None:
    candidate.session_file.unlink(missing_ok=True)
    if candidate.project_path is None:
        shutil.rmtree(candidate.autosave_path, ignore_errors=True)
