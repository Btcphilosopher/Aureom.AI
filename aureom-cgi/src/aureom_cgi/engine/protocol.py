"""AUREOM engine worker protocol, version 1 (``aureom.engine/1``).

Transport: newline-delimited JSON. Application → worker messages are written
to the worker's stdin. Worker → application messages are written to the
worker's (private, duplicated) stdout and every protocol line is prefixed with
:data:`MARKER`, so stray engine log output can never be mistaken for a
message. Lines without the marker are engine log text.

Message kinds
-------------
Application → worker:
  ``request``   {request_id, project_id, scene_revision, operation, params}
  ``cancel``    {request_id}
  ``shutdown``  {}
Worker → application:
  ``event``     {event: "ready"|"log"|"bye", data}
  ``ack``       request accepted and validated; work is starting
  ``progress``  {request_id, fraction 0..1, message}
  ``result``    completed successfully: {request_id, project_id, scene_revision, operation, data}
  ``failure``   {request_id, project_id, scene_revision, operation, error: {code, message, details}}

Every reply echoes ``request_id``, ``project_id`` and ``scene_revision`` so the
application can reject results that belong to an older scene revision or a
different project (see ``engine/client.py``).

Stdlib only (shared with the Blender worker, which runs Python 3.11).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..core.params import Param, ParamError, validate_params

PROTOCOL = "aureom.engine/1"
MARKER = "@@AUREOM1@@ "
MAX_LINE_BYTES = 512 * 1024 * 1024

REQUEST, CANCEL, SHUTDOWN = "request", "cancel", "shutdown"
ACK, PROGRESS, RESULT, FAILURE, EVENT = "ack", "progress", "result", "failure", "event"
APP_TO_WORKER = (REQUEST, CANCEL, SHUTDOWN)
WORKER_TO_APP = (ACK, PROGRESS, RESULT, FAILURE, EVENT)

# Error codes
E_INVALID = "invalid_request"
E_UNKNOWN_OP = "unknown_operation"
E_ENGINE = "engine_error"
E_GEOMETRY = "invalid_geometry"
E_MISSING_ASSET = "missing_asset"
E_CANCELLED = "cancelled"
E_WORKER_EXITED = "worker_exited"
E_TIMEOUT = "timeout"
E_IMPORT = "import_failed"
E_EXPORT = "export_failed"
E_UNSUPPORTED = "unsupported"
E_OUTPUT = "output_invalid"

ENGINES = ("cycles", "eevee", "workbench")
IMAGE_FORMATS = ("PNG", "OPEN_EXR", "JPEG")

# operation -> parameter specification (validated on both sides)
OPERATIONS: dict[str, dict[str, Param]] = {
    "hello": {},
    "evaluate_meshes": {
        "scene": Param("dict", required=True),
        "objects": Param("list", required=True),            # [{"id": ..., "fingerprint": ...}]
        "frame": Param("int", 1, 0, 10_000_000),
    },
    "render_preview": {
        "scene": Param("dict", required=True),
        "frame": Param("int", 1, 0, 10_000_000),
        "output_path": Param("str", required=True),
        "engine": Param("enum", "cycles", choices=ENGINES),
        "samples": Param("int", 16, 1, 4096),
        "percentage": Param("int", 50, 1, 100),
        "max_size": Param("int", 0, 0, 16384),
    },
    "render_frames": {
        "scene_path": Param("str", required=True),           # immutable snapshot file
        "frames": Param("list", required=True),
        "output_dir": Param("str", required=True),
        "file_stem": Param("str", "frame_"),
        "digits": Param("int", 4, 1, 8),
        "format": Param("enum", "PNG", choices=IMAGE_FORMATS),
        "engine": Param("enum", "cycles", choices=ENGINES),
        "samples": Param("int", 128, 1, 65536),
        "skip_existing": Param("bool", True),
    },
    "apply_modifier": {
        "scene": Param("dict", required=True),
        "object_id": Param("str", required=True),
        "modifier_id": Param("str", required=True),
    },
    "inspect_import": {
        "path": Param("str", required=True),
        "format": Param("enum", choices=("gltf", "glb", "obj"), required=True),
        "max_vertices": Param("int", 2_000_000, 1, 50_000_000),
        "texture_dir": Param("str", required=True),
    },
    "export_scene": {
        "scene": Param("dict", required=True),
        "path": Param("str", required=True),
        "format": Param("enum", choices=("glb", "gltf", "obj"), required=True),
        "object_ids": Param("list", None, nullable=True),
        "bake_animation": Param("bool", True),
    },
    "save_native": {
        "scene": Param("dict", required=True),
        "path": Param("str", required=True),
    },
    "probe_render": {
        "engine": Param("enum", choices=ENGINES, required=True),
        "output_path": Param("str", required=True),
    },
    # Test-only operations; the worker refuses them unless started with --allow-debug-ops.
    "debug_sleep": {"seconds": Param("float", 1.0, 0.0, 600.0)},
    "debug_crash": {"mode": Param("enum", "abort", choices=("abort", "exit"))},
    "debug_matrices": {"scene": Param("dict", required=True), "frame": Param("int", 1, 0, 10_000_000)},
}
DEBUG_OPERATIONS = ("debug_sleep", "debug_crash", "debug_matrices")


class ProtocolError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Request:
    request_id: str
    project_id: str
    scene_revision: int
    operation: str
    params: dict = field(default_factory=dict)

    def to_wire(self) -> dict:
        return {"protocol": PROTOCOL, "kind": REQUEST, "request_id": self.request_id, "project_id": self.project_id,
                "scene_revision": self.scene_revision, "operation": self.operation, "params": self.params}


def validate_operation_params(operation: str, params: dict | None) -> dict:
    if operation not in OPERATIONS:
        raise ProtocolError(E_UNKNOWN_OP, f"unknown operation {operation!r}")
    try:
        return validate_params(OPERATIONS[operation], params, context=operation)
    except ParamError as e:
        raise ProtocolError(E_INVALID, str(e)) from e


def make_request(request_id: str, project_id: str, scene_revision: int, operation: str, params: dict | None) -> Request:
    if not isinstance(request_id, str) or not request_id:
        raise ProtocolError(E_INVALID, "request_id is required")
    if not isinstance(project_id, str) or not project_id:
        raise ProtocolError(E_INVALID, "project_id is required")
    if isinstance(scene_revision, bool) or not isinstance(scene_revision, int) or scene_revision < 0:
        raise ProtocolError(E_INVALID, "scene_revision must be a non-negative integer")
    return Request(request_id, project_id, scene_revision, operation, validate_operation_params(operation, params))


def parse_request(msg: dict) -> Request:
    """Validate an incoming request envelope (worker side)."""
    if msg.get("protocol") != PROTOCOL:
        raise ProtocolError(E_INVALID, f"protocol mismatch: expected {PROTOCOL}, got {msg.get('protocol')!r}")
    return make_request(msg.get("request_id"), msg.get("project_id"), msg.get("scene_revision"),
                        msg.get("operation"), msg.get("params"))


def reply(kind: str, req: Request | dict, **payload) -> dict:
    if isinstance(req, Request):
        base = {"request_id": req.request_id, "project_id": req.project_id, "scene_revision": req.scene_revision,
                "operation": req.operation}
    else:
        base = {k: req.get(k) for k in ("request_id", "project_id", "scene_revision", "operation")}
    return {"protocol": PROTOCOL, "kind": kind, **base, **payload}


def failure(req, code: str, message: str, details: Any = None) -> dict:
    return reply(FAILURE, req, error={"code": code, "message": message, "details": details})


def event(name: str, data: Any = None) -> dict:
    return {"protocol": PROTOCOL, "kind": EVENT, "event": name, "data": data}


def encode(msg: dict, marker: bool) -> bytes:
    text = json.dumps(msg, separators=(",", ":"), allow_nan=False)
    return ((MARKER if marker else "") + text + "\n").encode("utf-8")


def decode_worker_line(line: bytes | str) -> dict | None:
    """Return a protocol message for a marked line, None for engine log text.
    Raises ProtocolError for a marked line that is not valid protocol JSON."""
    if isinstance(line, bytes):
        line = line.decode("utf-8", errors="replace")
    line = line.rstrip("\r\n")
    idx = line.find(MARKER)
    if idx < 0:
        return None
    try:
        msg = json.loads(line[idx + len(MARKER):])
    except json.JSONDecodeError as e:
        raise ProtocolError(E_INVALID, f"malformed protocol line: {e}") from e
    if not isinstance(msg, dict) or msg.get("protocol") != PROTOCOL or msg.get("kind") not in WORKER_TO_APP:
        raise ProtocolError(E_INVALID, "protocol line has wrong version or kind")
    return msg
