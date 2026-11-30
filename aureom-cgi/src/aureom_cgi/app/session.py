"""The application session: one open project and the services around it.

Owns the authoritative :class:`Document`, its :class:`History` and
:class:`Editor`, the project location, autosave/recovery bookkeeping, the
long-lived engine workers, the geometry synchronisation, and the render job
manager. The GUI binds to this object; the CLI and the demo drive it directly.
"""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..core.editor import Editor
from ..core.history import History
from ..core.ids import IdFactory
from ..core.imageio import srgb_to_linear
from ..core.scene import Document, SceneError, TEXTURE_SLOTS
from ..engine.client import COMPLETED, EngineError
from ..engine.config import EngineConfig, discover_engine, user_data_dir
from ..engine.session import EngineSession
from ..engine.snapshot import engine_scene
from ..engine.sync import GeometrySync
from ..project import assets as asset_mod
from ..project.recovery import Autosaver, RecoveryCandidate, SessionRecord, restore
from ..project.store import (LoadResult, ProjectError, load_project, new_project_path, save_project)
from ..render.jobs import RenderJob, RenderManager
from ..render.video import VideoResult, assemble_mp4


@dataclass
class ImportReport:
    ok: bool
    path: str
    format: str
    object_ids: list = field(default_factory=list)
    material_ids: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    units: dict = field(default_factory=dict)
    counts: dict = field(default_factory=dict)
    error: str | None = None


class Selection:
    def __init__(self):
        self.ids: list[str] = []
        self.active: str | None = None
        self.listeners: list[Callable[[], None]] = []

    def set(self, ids, active=None):
        self.ids = list(dict.fromkeys(ids))
        self.active = active if active in self.ids else (self.ids[-1] if self.ids else None)
        for fn in list(self.listeners):
            fn()

    def prune(self, valid: set):
        if any(i not in valid for i in self.ids):
            self.set([i for i in self.ids if i in valid], self.active if self.active in valid else None)


class AppSession:
    def __init__(self, engine_config: EngineConfig | None = None, autosave_interval_s: float = 60.0,
                 allow_debug: bool = False, id_seed: str | None = None, register_session: bool = True,
                 log: Callable[[str, str, str], None] | None = None, discover: bool = True):
        self.engine_config = engine_config if engine_config is not None else (discover_engine() if discover else None)
        self.allow_debug = allow_debug
        self.log = log or (lambda source, level, line: None)
        self.id_seed = id_seed
        self.path: Path | None = None
        self.selection = Selection()
        self.current_frame = 1
        self.doc_listeners: list[Callable[[], None]] = []     # document replaced (new/open/recover)
        self.status_listeners: list[Callable[[str, dict], None]] = []
        self.autosaver = Autosaver(autosave_interval_s)
        self.record = SessionRecord() if register_session else None
        self.engine: EngineSession | None = None
        self.engine_error: str | None = None
        self.render = RenderManager(lambda: self.engine_config, on_update=self._job_updated,
                                    log_sink=lambda jid, lvl, line: self.log(f"render {jid[3:11]}", lvl, line),
                                    allow_debug=allow_debug)
        self.job_listeners: list[Callable[[RenderJob], None]] = []
        self.sync = GeometrySync(lambda: self.doc, self._submit_geometry, lambda: self.engine_snapshot())
        self.last_preview: dict | None = None
        self._install(Document(name="Untitled"))

    # ------------------------------------------------------------ document lifecycle
    def _install(self, doc: Document, path: Path | None = None, mark_saved: bool = True):
        self.doc = doc
        self.history = History(doc)
        self.editor = Editor(doc, self.history, IdFactory(self.id_seed) if self.id_seed else None)
        self.path = Path(path) if path else None
        self.selection.set([])
        self.current_frame = doc.timeline["frame_start"]
        self.sync.clear()
        doc.subscribe(lambda cs: self.selection.prune(set(self.doc.objects)))
        if mark_saved:
            self.history.mark_saved()
        self.autosaver.last_revision = doc.revision
        if self.record:
            self.record.update(project_path=self.path, project_id=doc.project_id, autosave_path=None)
        for fn in list(self.doc_listeners):
            fn()

    def new_project(self, name: str = "Untitled") -> Document:
        self._install(Document(name=name))
        return self.doc

    def open_project(self, path: Path) -> LoadResult:
        res = load_project(Path(path))
        self._install(res.document, res.path)
        if res.migrated_from is not None or res.recovered_generation is not None:
            self.history._saved_serial = -1     # on-disk data differs from memory: mark unsaved
        self.render.scan(Path(path) / self.doc.render["output_dir"])
        return res

    @property
    def project_root(self) -> Path | None:
        return self.path

    @property
    def dirty(self) -> bool:
        return self.history.is_dirty

    def save(self, path: Path | None = None, thumbnail_png: bytes | None = None) -> dict:
        target = Path(path) if path else self.path
        if target is None:
            raise ProjectError("choose a location for the new project")
        target.mkdir(parents=True, exist_ok=True)
        # copy externally referenced assets (unsaved project) into the bundle
        for aid, rel in asset_mod.adopt_external_assets(self.doc, target):
            self.history.execute("Copy asset into project", [self.editor._mutated("assets", aid, lambda d, r=rel: d.__setitem__("path", r))])
        if self.path is not None and target != self.path:
            src_assets = self.path / "assets"
            if src_assets.is_dir():
                shutil.copytree(src_assets, target / "assets", dirs_exist_ok=True)
        manifest = save_project(self.doc, target, thumbnail_png=thumbnail_png)
        self.path = target
        self.history.mark_saved()
        if self.record:
            self.record.update(project_path=self.path, project_id=self.doc.project_id)
        self._status("saved", {"path": str(target), "generation": manifest["generation"], "revision": manifest["revision"]})
        return manifest

    def autosave_tick(self, force: bool = False) -> Path | None:
        if not force and not self.autosaver.due(self.doc, self.dirty):
            return None
        p = self.autosaver.autosave(self.doc, self.path)
        if self.record:
            self.record.update(autosave_path=p, project_path=self.path, project_id=self.doc.project_id)
        self._status("autosaved", {"path": str(p), "revision": self.doc.revision})
        return p

    def recover(self, candidate: RecoveryCandidate) -> LoadResult:
        res = restore(candidate)
        self._install(res.document, candidate.project_path, mark_saved=False)
        # force "unsaved" state: recovered work is not yet in the project file
        self.history._saved_serial = -1
        self._status("recovered", {"revision": res.document.revision, "from": str(candidate.autosave_path)})
        return res

    def close(self):
        self.render.shutdown()
        if self.engine:
            self.engine.stop()
        if self.record:
            self.record.close()

    def _status(self, status: str, info: dict):
        for fn in list(self.status_listeners):
            fn(status, info)

    def _job_updated(self, job: RenderJob):
        for fn in list(self.job_listeners):
            fn(job)

    # ------------------------------------------------------------ engine
    def revision_of(self, project_id: str) -> int | None:
        return self.doc.revision if project_id == self.doc.project_id else None

    def ensure_engine(self, timeout: float = 180.0) -> EngineSession:
        if self.engine is not None:
            return self.engine
        if self.engine_config is None:
            raise EngineError("no_engine", "No Blender engine is configured. See docs/ENGINE_SETUP.md.")
        eng = EngineSession(self.engine_config, self.revision_of, allow_debug=self.allow_debug,
                            log_sink=lambda role, lvl, line: self.log(f"engine:{role}", lvl, line),
                            status_sink=lambda role, st, info: self._status(f"engine_{st}", {"role": role, **info}))
        try:
            eng.start(timeout=timeout)
        except Exception as e:
            eng.stop()
            self.engine_error = str(e)
            raise
        self.engine = eng
        self.engine_error = None
        return eng

    def engine_snapshot(self) -> dict:
        return engine_scene(self.doc, self.project_root)

    def _submit_geometry(self, objects, frame, on_done):
        if self.engine is None:
            return None
        return self.engine.evaluate_meshes(self.engine_snapshot(), objects, frame, self.doc.project_id,
                                           self.doc.revision, on_done)

    def preview_engine(self) -> str:
        choice = self.doc.render["preview_engine"]
        if choice != "auto":
            return choice
        if self.engine and self.engine.engine_probe.get("eevee", {}).get("available"):
            return "eevee"
        return "cycles"

    def request_preview(self, frame: int | None = None, on_done: Callable | None = None, max_size: int = 960):
        eng = self.ensure_engine()
        r = self.doc.render
        out_dir = (self.project_root / "cache" / "previews") if self.project_root else Path(tempfile.gettempdir()) / "aureom-previews"
        out_dir.mkdir(parents=True, exist_ok=True)
        frame = self.current_frame if frame is None else frame
        out = out_dir / f"preview-{self.doc.project_id[3:]}-r{self.doc.revision}-f{frame}.png"

        def done(h):
            if h.state == COMPLETED:
                self.last_preview = {**h.result, "revision": h.request.scene_revision}
            if on_done:
                on_done(h)
        return eng.render_preview(self.engine_snapshot(), frame, str(out), self.preview_engine(), r["preview_samples"],
                                  r["preview_percentage"], max_size, self.doc.project_id, self.doc.revision, done)

    def preview_blocking(self, frame: int | None = None, timeout: float = 600.0, max_size: int = 960) -> dict:
        ev = threading.Event()
        box = {}

        def done(h):
            box["h"] = h
            ev.set()
        if self.request_preview(frame, done, max_size) is None:
            raise EngineError("busy", "a preview is already rendering")
        if not ev.wait(timeout):
            raise EngineError("timeout", "preview timed out")
        h = box["h"]
        if h.state != COMPLETED:
            err = h.error or {}
            raise EngineError(err.get("code", h.state), err.get("message", f"preview {h.state}"))
        return h.result

    def apply_modifier(self, oid: str, mid: str) -> dict:
        """Evaluate in the engine, then bake into the document as one undoable
        step. On any engine failure the document is left unchanged."""
        res = self.evaluate_modifier_application(oid, mid)
        self.commit_modifier_application(oid, mid, res)
        return res

    def commit_modifier_application(self, oid: str, mid: str, res: dict) -> None:
        if res.get("revision") is not None and res["revision"] != self.doc.revision:
            raise SceneError("the scene changed while the modifier was being evaluated; apply it again")
        self.editor.apply_modifier(oid, mid, res["blob"])

    def evaluate_modifier_application(self, oid: str, mid: str) -> dict:
        """Engine phase of Apply (thread-safe: reads a snapshot, never mutates)."""
        o = self.doc.obj(oid)
        if o.locked:
            raise SceneError(f"'{o.name}' is locked")
        mods = o.mesh.modifiers if o.mesh else []
        if not mods or mods[0].id != mid:
            raise SceneError("only the first modifier in the stack can be applied; move it to the top first")
        eng = self.ensure_engine()
        rev = self.doc.revision
        res = eng.scene.call("apply_modifier", {"scene": self.engine_snapshot(), "object_id": oid, "modifier_id": mid},
                             self.doc.project_id, rev, timeout=300, staleness="scene")
        res["revision"] = rev
        return res

    def import_texture(self, path: Path, kind: str = "image", licence: str = "") -> str:
        a = asset_mod.import_asset_file(Path(path), kind, self.project_root, licence=licence)
        return self.editor.add_asset(a)

    def import_model(self, path: Path, max_vertices: int = 2_000_000) -> ImportReport:
        prepared = self.prepare_import(path, max_vertices)
        return self.commit_import(prepared) if prepared[0].ok else prepared[0]

    def prepare_import(self, path: Path, max_vertices: int = 2_000_000):
        """Validation, copy and engine conversion (thread-safe; no document
        changes). Returns (report, engine data, temporary texture dir)."""
        path = Path(path)
        try:
            check = asset_mod.check_model_file(path)
        except asset_mod.AssetError as e:
            return ImportReport(False, str(path), path.suffix.lower().lstrip("."), error=str(e),
                                diagnostics=[{"severity": "error", "code": "rejected", "message": str(e)}]), None, None
        if not check.ok:
            msg = "; ".join(d["message"] for d in check.diagnostics if d["severity"] == "error")
            return ImportReport(False, str(path), check.format, diagnostics=check.diagnostics, error=msg), None, None
        dest_root = (self.project_root / "assets" / "models") if self.project_root else Path(tempfile.mkdtemp(prefix="aureom-import-"))
        copied = asset_mod.copy_model_into(check, dest_root)
        tex_dir = Path(tempfile.mkdtemp(prefix="aureom-tex-"))
        eng = self.ensure_engine()
        try:
            data = eng.scene.call("inspect_import", {"path": str(copied), "format": check.format,
                                                     "max_vertices": max_vertices, "texture_dir": str(tex_dir)},
                                  self.doc.project_id, self.doc.revision, timeout=600, staleness="project")
        except EngineError as e:
            shutil.rmtree(copied.parent, ignore_errors=True)     # failed import leaves nothing behind
            shutil.rmtree(tex_dir, ignore_errors=True)
            return ImportReport(False, str(path), check.format, diagnostics=check.diagnostics + [
                {"severity": "error", "code": e.code, "message": e.message}], error=e.message), None, None
        report = ImportReport(True, str(path), check.format, diagnostics=check.diagnostics + data["diagnostics"],
                              units=data["units"], counts=data["counts"])
        return report, data, tex_dir

    def commit_import(self, prepared) -> ImportReport:
        """Create materials and objects from prepared import data as one
        undoable step (GUI thread)."""
        from ..core.primitives import blob_to_mesh
        report, data, tex_dir = prepared
        path = Path(report.path)
        self.history.begin_gesture(f"Import {path.name}")
        try:
            mat_ids = []
            for m in data["materials"]:
                vals = {k: v for k, v in m["values"].items() if k in ("base_color", "metallic", "roughness", "transmission",
                                                                        "ior", "alpha", "emission_color", "emission_strength")}
                for slot, t in m.get("textures", {}).items():
                    tp = Path(t["path"])
                    if tp.is_file():
                        try:
                            vals[slot] = self.import_texture(tp, "image")
                        except asset_mod.AssetError as e:
                            report.diagnostics.append({"severity": "warning", "code": "texture_skipped", "message": str(e)})
                    else:
                        report.diagnostics.append({"severity": "warning", "code": "texture_missing",
                                                   "message": f"material '{m['name']}': texture {tp.name} not found"})
                mat_ids.append(self.editor.create_material(m["name"], **vals))
            coll = self.editor.add_collection(path.stem)
            for mesh in data["meshes"]:
                slots = [mat_ids[i] if i is not None else None for i in mesh["material_slots"]]
                oid = self.editor.add_mesh(mesh["name"], blob_to_mesh(mesh["blob"]), location=mesh["location"],
                                           rotation=mesh["rotation"], scale=mesh["scale"], collection_id=coll,
                                           material_slots=slots, shading="smooth",
                                           metadata={"imported_from": path.name})
                report.object_ids.append(oid)
            report.material_ids = mat_ids
        except Exception:
            self.history.cancel_gesture()
            raise
        self.history.end_gesture()
        shutil.rmtree(tex_dir, ignore_errors=True)
        return report

    def export(self, path: Path, fmt: str, object_ids: list | None = None, bake_animation: bool = True) -> dict:
        eng = self.ensure_engine()
        return eng.scene.call("export_scene", {"scene": self.engine_snapshot(), "path": str(path), "format": fmt,
                                               "object_ids": object_ids, "bake_animation": bake_animation},
                              self.doc.project_id, self.doc.revision, timeout=600, staleness="project")

    def save_native_snapshot(self) -> dict:
        if self.project_root is None:
            raise ProjectError("save the project before writing an engine snapshot")
        eng = self.ensure_engine()
        target = self.project_root / "engine" / "snapshot.blend"
        res = eng.scene.call("save_native", {"scene": self.engine_snapshot(), "path": str(target)},
                             self.doc.project_id, self.doc.revision, timeout=600, staleness="project")
        return res

    # ------------------------------------------------------------ rendering
    def render_still(self, frame: int | None = None, start: bool = True) -> RenderJob:
        job = self.render.create_job(self.doc, self.project_root, "still", current_frame=frame or self.current_frame)
        if start:
            self.render.start(job)
        return job

    def render_animation(self, frames: list[int] | None = None, start: bool = True) -> RenderJob:
        job = self.render.create_job(self.doc, self.project_root, "animation", frames=frames)
        if start:
            self.render.start(job)
        return job

    def assemble_video(self, job: RenderJob, out_path: Path | None = None, background_srgb: tuple | None = None,
                       on_progress=None) -> VideoResult:
        if job.format != "PNG":
            raise ProjectError("video assembly needs a PNG sequence (OpenEXR frames are scene-linear data)")
        if job.state != "completed":
            raise ProjectError(f"render job is {job.state}; only completed, validated sequences can be assembled")
        bg = background_srgb
        if bg is None and job.transparent and self.doc.render["video_background"] is not None:
            bg = tuple(self.doc.render["video_background"])
        out = Path(out_path) if out_path else Path(job.output_dir) / "video.mp4"
        return assemble_mp4(Path(job.output_dir), job.file_stem, job.digits, job.frames[0], job.frames[-1],
                            job.fps_num, job.fps_den, out, background=bg, crf=self.doc.render["video_crf"],
                            on_progress=on_progress)

    # ------------------------------------------------------------ queries
    def asset_report(self) -> list[dict]:
        return asset_mod.check_assets(self.doc, self.project_root)

    def missing_assets(self) -> list[dict]:
        return [r for r in self.asset_report() if r["status"] != "ok"]

    def missing_asset_ids(self) -> set:
        """Cached per document revision (the viewport asks on every paint)."""
        key = (self.doc.project_id, self.doc.revision, str(self.project_root))
        if getattr(self, "_missing_key", None) != key:
            self._missing_key = key
            self._missing_ids = {r["asset_id"] for r in self.missing_assets()} if self.doc.assets else set()
        return self._missing_ids
