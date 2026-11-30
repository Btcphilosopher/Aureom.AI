"""Long-lived engine workers for an open project.

Two persistent workers keep interactive work responsive:

``scene``    geometry evaluation, modifier application, import, export,
             native snapshots — short operations.
``preview``  fast preview renders. Only the newest preview matters: while one
             renders, further requests are coalesced; a preview whose scene
             revision is outdated when it finishes is rejected as stale.

Final renders never use these workers; each render job gets its own process
(``render/jobs.py``).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

from . import protocol as P
from .client import EngineClient, EngineError, RequestHandle
from .config import EngineConfig


class EngineSession:
    def __init__(self, config: EngineConfig, revision_provider: Callable[[str], int | None],
                 log_sink: Callable[[str, str, str], None] | None = None,
                 status_sink: Callable[[str, str, dict], None] | None = None, allow_debug: bool = False):
        self.config = config
        self.log_sink = log_sink or (lambda role, level, line: None)
        self.status_sink = status_sink or (lambda role, status, info: None)
        self.scene = EngineClient(config, role="scene", revision_provider=revision_provider, allow_debug=allow_debug,
                                  log_sink=lambda l, s: self.log_sink("scene", l, s),
                                  status_sink=lambda st, info: self.status_sink("scene", st, info))
        self.preview = EngineClient(config, role="preview", revision_provider=revision_provider, allow_debug=allow_debug,
                                    log_sink=lambda l, s: self.log_sink("preview", l, s),
                                    status_sink=lambda st, info: self.status_sink("preview", st, info))
        self.info: dict | None = None
        self._preview_lock = threading.Lock()
        self._preview_inflight: RequestHandle | None = None
        self._preview_queued: tuple | None = None
        self.engine_probe: dict[str, dict] = {}

    def start(self, timeout: float = 180.0) -> dict:
        self.scene.start(wait_ready=True, timeout=timeout)
        self.preview.start(wait_ready=False)
        self.info = self.scene.call("hello", {}, "pr_0000000000000000", 0, timeout=60)
        return self.info

    def stop(self):
        self.scene.stop()
        self.preview.stop()

    @property
    def capabilities(self) -> dict:
        return (self.info or {}).get("capabilities", {})

    # ------------------------------------------------------------ geometry
    def evaluate_meshes(self, scene: dict, objects: list, frame: int, project_id: str, revision: int, on_done):
        return self.scene.submit("evaluate_meshes", {"scene": scene, "objects": objects, "frame": frame},
                                 project_id, revision, staleness="project", on_done=on_done)

    # ------------------------------------------------------------ previews
    def render_preview(self, scene: dict, frame: int, output_path: str, engine: str, samples: int, percentage: int,
                       max_size: int, project_id: str, revision: int, on_done) -> RequestHandle | None:
        """Submit a preview, or queue it behind the one in flight (latest wins)."""
        params = {"scene": scene, "frame": frame, "output_path": output_path, "engine": engine, "samples": samples,
                  "percentage": percentage, "max_size": max_size}
        with self._preview_lock:
            if self._preview_inflight is not None and not self._preview_inflight.done:
                self._preview_queued = (params, project_id, revision, on_done)
                return None
            return self._submit_preview(params, project_id, revision, on_done)

    def _submit_preview(self, params, project_id, revision, on_done):
        def done(h):
            on_done(h)
            with self._preview_lock:
                queued, self._preview_queued = self._preview_queued, None
                self._preview_inflight = None
                if queued is not None:
                    self._preview_inflight = self._submit_preview(*queued)
        h = self.preview.submit("render_preview", params, project_id, revision, staleness="scene", on_done=done)
        self._preview_inflight = h
        return h

    # ------------------------------------------------------------ probing
    def probe_engine(self, engine: str, timeout: float = 240.0) -> dict:
        """Check whether a render engine works *in a disposable process*:
        some engines abort the whole process when no GPU/EGL is present."""
        if engine in self.engine_probe:
            return self.engine_probe[engine]
        out = Path(tempfile.mkdtemp(prefix="aureom-probe-")) / f"{engine}.png"
        client = EngineClient(self.config, role=f"probe-{engine}", auto_restart=False)
        try:
            client.start(wait_ready=True, timeout=timeout)
            r = client.call("probe_render", {"engine": engine, "output_path": str(out)}, "pr_0000000000000000", 0,
                            timeout=timeout)
            res = {"available": True, "seconds": r["seconds"]}
        except EngineError as e:
            res = {"available": False, "reason": f"{e.code}: {e.message}"}
        finally:
            client.stop()
        if client.last_exit and client.last_exit.get("code") not in (0, None) and not client.last_exit.get("intentional"):
            res = {"available": False, "reason": f"worker exited with code {client.last_exit['code']}"}
        self.engine_probe[engine] = res
        return res
