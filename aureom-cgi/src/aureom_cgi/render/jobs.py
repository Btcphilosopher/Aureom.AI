"""Final-render jobs.

Each job renders from an **immutable snapshot** (``snapshot.json`` written
read-only into the job folder) in its **own worker process**, so the user can
keep editing while it runs and a crash or cancellation affects only that job.

A job is ``completed`` only after every expected frame file has been found
and validated (format, size, alpha). Starting a process or creating a folder
never counts as completion. Cancellation asks the worker to stop between
frames, then terminates the process if it does not exit within a grace
period; ``.partial`` files are removed and completed frames are kept so the
job can be resumed. Jobs found ``running`` when a project is reopened are
marked ``interrupted`` and can be resumed (only missing frames are rendered).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from ..core.ids import new_id
from ..core.scene import Document
from ..engine.client import CANCELLED, COMPLETED, EngineClient
from ..engine.config import EngineConfig, user_data_dir
from ..engine.snapshot import engine_scene, write_snapshot
from ..project.store import atomic_write_bytes
from .validate import EXT, frame_path, summarize_ranges, validate_frame, validate_sequence

JOB_SCHEMA = "aureom.renderjob/1"
ACTIVE = ("queued", "starting", "running", "cancelling")
_SAMPLE_RE = re.compile(r"Sample (\d+)/(\d+)")


def _utc():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class RenderJob:
    id: str
    kind: str                      # still | animation
    label: str
    project_id: str
    scene_revision: int
    frames: list
    output_dir: str
    file_stem: str
    digits: int
    format: str
    engine: str
    samples: int
    width: int
    height: int
    transparent: bool
    fps_num: int
    fps_den: int
    snapshot_path: str
    created_utc: str = field(default_factory=_utc)
    state: str = "queued"
    completed_frames: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    validation: dict = field(default_factory=dict)
    started_utc: str | None = None
    finished_utc: str | None = None
    worker_pid: int | None = None
    progress: float = 0.0
    frame_progress: float = 0.0
    message: str = ""
    runs: int = 0
    schema: str = JOB_SCHEMA

    @property
    def manifest_path(self) -> Path:
        return Path(self.output_dir) / "job.json"

    def frame_file(self, frame: int) -> Path:
        return frame_path(Path(self.output_dir), self.file_stem, self.digits, frame, self.format)

    def save(self):
        atomic_write_bytes(self.manifest_path, json.dumps(asdict(self), indent=1).encode("utf-8"))

    @classmethod
    def load(cls, path: Path) -> "RenderJob":
        d = json.loads(Path(path).read_text("utf-8"))
        if d.get("schema") != JOB_SCHEMA:
            raise ValueError(f"{path}: not a render job manifest")
        return cls(**d)

    @property
    def missing_frames(self) -> list[int]:
        done = set(self.completed_frames)
        return [f for f in self.frames if f not in done]

    def summary(self) -> str:
        n, total = len(self.completed_frames), len(self.frames)
        s = f"{self.label}: {self.state} — {n}/{total} frames"
        if self.state in ("cancelled", "failed", "interrupted") and self.missing_frames:
            s += f" (missing {summarize_ranges(self.missing_frames)})"
        return s


class RenderManager:
    def __init__(self, engine_config: Callable[[], EngineConfig | None], on_update: Callable[[RenderJob], None] | None = None,
                 log_sink: Callable[[str, str, str], None] | None = None, allow_debug: bool = False,
                 command_override: Callable[[RenderJob], list] | None = None):
        self.engine_config = engine_config
        self.on_update = on_update or (lambda job: None)
        self.log_sink = log_sink or (lambda job_id, level, line: None)
        self.allow_debug = allow_debug
        self.command_override = command_override
        self.jobs: dict[str, RenderJob] = {}
        self._runs: dict[str, tuple] = {}
        self._cancel_requested: set[str] = set()
        self._lock = threading.RLock()

    # ------------------------------------------------------------ creation
    def create_job(self, doc: Document, project_root: Path | None, kind: str, frames: list[int] | None = None,
                   label: str | None = None, current_frame: int | None = None) -> RenderJob:
        if kind not in ("still", "animation"):
            raise ValueError("kind must be 'still' or 'animation'")
        r, tl = doc.render, doc.timeline
        if doc.active_camera_id is None or doc.active_camera_id not in doc.objects:
            raise ValueError("no active scene camera: choose the camera to render through")
        if frames is None:
            frames = [current_frame if current_frame is not None else tl["frame_start"]] if kind == "still" else \
                list(range(tl["frame_start"], tl["frame_end"] + 1))
        if not frames or any(isinstance(f, bool) or not isinstance(f, int) for f in frames):
            raise ValueError("frames must be a non-empty list of integers")
        fmt = r["still_format"] if kind == "still" else r["sequence_format"]
        jid = new_id("job")
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        base = (Path(project_root) / r["output_dir"]) if project_root else (user_data_dir() / "renders" / doc.project_id)
        out = base / f"{stamp}-{kind}-{jid[3:11]}"
        out.mkdir(parents=True, exist_ok=False)
        snap = write_snapshot(engine_scene(doc, project_root), out / "snapshot.json")
        job = RenderJob(
            id=jid, kind=kind, label=label or (f"Still frame {frames[0]}" if kind == "still" else
                                               f"Animation {frames[0]}–{frames[-1]}"),
            project_id=doc.project_id, scene_revision=doc.revision, frames=list(frames), output_dir=str(out),
            file_stem="still_" if kind == "still" else "frame_", digits=4, format=fmt, engine=r["final_engine"],
            samples=r["final_samples"], width=int(r["resolution_x"] * r["percentage"] / 100),
            height=int(r["resolution_y"] * r["percentage"] / 100), transparent=bool(r["transparent_background"]),
            fps_num=tl["fps_num"], fps_den=tl["fps_den"], snapshot_path=str(snap))
        job.save()
        self.jobs[job.id] = job
        self.on_update(job)
        return job

    # ------------------------------------------------------------ running
    def start(self, job: RenderJob, frames: list[int] | None = None) -> None:
        cfg = self.engine_config()
        if cfg is None and self.command_override is None:
            raise RuntimeError("no Blender engine configured")
        with self._lock:
            if job.id in self._runs:
                raise RuntimeError("job is already running")
            self._cancel_requested.discard(job.id)

        def log(level, line, jid=job.id):
            m = _SAMPLE_RE.search(line)
            if m:
                job.frame_progress = int(m.group(1)) / max(1, int(m.group(2)))
            self.log_sink(jid, level, line)

        client = EngineClient(cfg, role=f"render-{job.id}", auto_restart=False, log_sink=log,
                              allow_debug=self.allow_debug,
                              command=self.command_override(job) if self.command_override else None)
        todo = frames or job.missing_frames or list(job.frames)
        job.state, job.runs, job.started_utc, job.finished_utc = "starting", job.runs + 1, _utc(), None
        job.errors, job.message = [], f"starting render worker for {len(todo)} frame(s)"
        job.save()
        self.on_update(job)
        client.start(wait_ready=False)
        job.worker_pid = client.pid
        params = {"scene_path": job.snapshot_path, "frames": todo, "output_dir": job.output_dir,
                  "file_stem": job.file_stem, "digits": job.digits, "format": job.format, "engine": job.engine,
                  "samples": job.samples, "skip_existing": True}

        def on_progress(h, msg, job=job):
            d = msg.get("data") or {}
            if "frame" in d:
                ok, reason, _ = validate_frame(Path(d["path"]), job.width, job.height, job.format, job.transparent)
                with self._lock:
                    if ok and d["frame"] not in job.completed_frames:
                        job.completed_frames.append(d["frame"])
                        job.completed_frames.sort()
                    elif not ok:
                        job.errors.append(f"frame {d['frame']}: {reason}")
            job.state = "running" if job.id not in self._cancel_requested else "cancelling"
            job.progress = len(job.completed_frames) / max(1, len(job.frames))
            job.frame_progress = 0.0
            job.message = msg.get("message") or ""
            job.save()
            self.on_update(job)

        def on_done(h, job=job, client=client):
            threading.Thread(target=self._finalize, args=(job, h, client), daemon=True).start()

        h = client.submit("render_frames", params, job.project_id, job.scene_revision, staleness="none",
                          on_done=on_done, on_progress=on_progress)
        with self._lock:
            self._runs[job.id] = (client, h)
        job.state = "running"
        job.save()
        self.on_update(job)

    def _finalize(self, job: RenderJob, h, client: EngineClient):
        client.stop()
        with self._lock:
            self._runs.pop(job.id, None)
            cancelled = job.id in self._cancel_requested
        self._cleanup_partials(job)
        v = validate_sequence(Path(job.output_dir), job.file_stem, job.digits, job.frames, job.format, job.width,
                              job.height, job.transparent)
        job.completed_frames = v["valid"]
        job.validation = {"missing": v["missing"], "invalid": v["invalid"], "complete": v["complete"],
                          "checked_utc": _utc()}
        if isinstance(h.result, dict):
            job.diagnostics = h.result.get("diagnostics", [])
        if cancelled or h.state == CANCELLED:
            job.state = "cancelled"
            job.message = f"cancelled; {len(v['valid'])} of {len(job.frames)} frames kept"
        elif h.state == COMPLETED and v["complete"]:
            job.state = "completed"
            job.message = f"all {len(job.frames)} frame(s) rendered and validated"
        elif h.state == COMPLETED:
            job.state = "failed"
            job.message = ("the renderer reported success but output validation failed: missing "
                           f"{summarize_ranges(v['missing'])}" + (f", invalid {len(v['invalid'])}" if v["invalid"] else ""))
        else:
            err = h.error or {}
            job.state = "failed"
            job.message = f"{err.get('code', h.state)}: {err.get('message', '')}"
            job.errors.append(job.message)
        job.progress = len(job.completed_frames) / max(1, len(job.frames))
        job.finished_utc = _utc()
        job.worker_pid = None
        job.save()
        self.on_update(job)

    def _cleanup_partials(self, job: RenderJob):
        for p in Path(job.output_dir).glob("*.partial"):
            try:
                p.unlink()
            except OSError:
                pass

    def cancel(self, job: RenderJob, grace_s: float = 3.0) -> None:
        with self._lock:
            run = self._runs.get(job.id)
            if run is None:
                return
            self._cancel_requested.add(job.id)
        client, h = run
        job.state, job.message = "cancelling", "cancelling…"
        job.save()
        self.on_update(job)
        client.cancel(h)

        def enforce():
            if not h.wait(grace_s):
                # The worker is inside a frame render and cannot stop cooperatively: terminate it.
                if client.worker is not None:
                    client.worker.kill()
        threading.Thread(target=enforce, daemon=True).start()

    def wait(self, job: RenderJob, timeout: float | None = None) -> bool:
        end = None if timeout is None else time.time() + timeout
        while True:
            with self._lock:
                running = job.id in self._runs
            if not running and job.state not in ACTIVE:
                return True
            if end is not None and time.time() > end:
                return False
            time.sleep(0.05)

    def resume(self, job: RenderJob) -> None:
        if job.state in ACTIVE:
            raise RuntimeError("job is still running")
        missing = job.missing_frames
        if not missing:
            raise RuntimeError("nothing to resume: all frames are present")
        self.start(job, frames=missing)

    def is_running(self, job: RenderJob) -> bool:
        with self._lock:
            return job.id in self._runs

    def shutdown(self):
        for jid in list(self._runs):
            self.cancel(self.jobs[jid], grace_s=1.0)

    # ------------------------------------------------------------ recovery
    def scan(self, renders_root: Path) -> list[RenderJob]:
        """Load job manifests under ``renders_root``; mark orphaned active jobs
        as interrupted and revalidate their output."""
        found = []
        root = Path(renders_root)
        if not root.is_dir():
            return found
        for mp in sorted(root.glob("*/job.json")):
            try:
                job = RenderJob.load(mp)
            except (ValueError, OSError, json.JSONDecodeError, TypeError):
                continue
            if job.id in self._runs:
                found.append(self.jobs[job.id])
                continue
            v = validate_sequence(Path(job.output_dir), job.file_stem, job.digits, job.frames, job.format, job.width,
                                  job.height, job.transparent)
            if job.state in ACTIVE:
                self._cleanup_partials(job)
                job.state = "interrupted"
                job.message = (f"interrupted (application closed or crashed); {len(v['valid'])} of "
                               f"{len(job.frames)} frames valid — resume to render the rest")
            job.completed_frames = v["valid"]
            job.validation = {"missing": v["missing"], "invalid": v["invalid"], "complete": v["complete"],
                              "checked_utc": _utc()}
            job.save()
            self.jobs[job.id] = job
            found.append(job)
        return found
