# Engine worker protocol — `aureom.engine/1`

Defined in `src/aureom_cgi/engine/protocol.py` (stdlib-only, shared by the
application and the worker). The worker implementation is
`src/aureom_cgi/engine/blender_worker/` (GPL-3.0-or-later).

## Process launch

| Engine kind | Command |
|---|---|
| Blender executable | `blender --background --factory-startup --disable-autoexec --python-exit-code 3 --python worker_main.py -- --src <src> --role <role> [--allow-debug-ops]` |
| bpy interpreter | `<venv>/bin/python -I worker_main.py --src <src> --role <role> [--allow-debug-ops]` |

The application strips `PYTHONPATH`, `PYTHONHOME` and `PYTHONSTARTUP` from the
worker environment. At start-up the worker loads factory settings and forces
`use_scripts_auto_execute = False`.

## Transport and framing

* Newline-delimited UTF-8 JSON.
* Application → worker: the worker's **stdin**, one message per line.
* Worker → application: a **private duplicate of the original stdout**, claimed
  before `bpy` is imported; file descriptor 1 is then redirected to stderr so
  Blender's own console output (render progress, warnings) can never interleave
  with messages. Every protocol line is additionally prefixed with the marker
  `@@AUREOM1@@ `; unmarked lines on either stream are engine log text and are
  shown in *Jobs & Output*.
* When stdin closes (the application exited), the worker finishes or cancels the
  current operation at its next check and exits.

## Messages

Application → worker:

```json
{"protocol":"aureom.engine/1","kind":"request","request_id":"rq_…","project_id":"pr_…",
 "scene_revision":42,"operation":"render_preview","params":{…}}
{"protocol":"aureom.engine/1","kind":"cancel","request_id":"rq_…"}
{"protocol":"aureom.engine/1","kind":"shutdown"}
```

Worker → application (every reply echoes `request_id`, `project_id`,
`scene_revision`, `operation`):

| kind | Meaning |
|---|---|
| `event` | `ready` (after start-up, with pid/role/Blender version), `log`, `bye` |
| `ack` | the request envelope and parameters were validated and work is starting (`worker_pid`) |
| `progress` | `fraction` 0..1, `message`, optional `data` (e.g. `{frame, path}` per rendered frame) |
| `result` | completed successfully: `data` |
| `failure` | `error: {code, message, details}` |

A request is therefore **submitted** (sent) → **acknowledged** (`ack`) →
**completed** (`result`) or **failed/cancelled** (`failure`). The client adds
two terminal states of its own: **stale** (a result for an outdated revision or
another project, rejected — see ARCHITECTURE.md) and **lost** (the worker
exited while the request was pending).

## Parameter validation

Each operation has a typed parameter specification (`OPERATIONS`). The client
validates before sending (`make_request`) and the worker validates again on
receipt (`parse_request`); unknown operations, unknown fields, wrong types and
out-of-range values fail with `invalid_request` / `unknown_operation`.

## Operations

| Operation | Parameters | Result |
|---|---|---|
| `hello` | — | Blender/Python version, build, platform, pid, capabilities (selectable engines, OIDN, view transforms, formats, importers/exporters, autoexec state) |
| `evaluate_meshes` | `scene`, `objects: [{id, fingerprint}]`, `frame` | per object: echoed fingerprint, vertex/face/triangle counts, local bounds, base64 float32 triangle-corner positions and normals, int32 material index per triangle; `diagnostics` |
| `render_preview` | `scene`, `frame`, `output_path`, `engine`, `samples`, `percentage`, `max_size` | `path`, size, engine, samples, seconds, diagnostics |
| `render_frames` | `scene_path` (immutable snapshot), `frames`, `output_dir`, `file_stem`, `digits`, `format` (PNG/OPEN_EXR/JPEG), `engine`, `samples`, `skip_existing` | progress per frame `{frame, path, seconds}`; result `frames`, diagnostics. Each frame is written to `*.partial` then renamed. |
| `apply_modifier` | `scene`, `object_id`, `modifier_id` (must be first in the stack) | `blob` (aureom.mesh/1), counts; fails with `invalid_geometry` if empty |
| `inspect_import` | `path`, `format` (gltf/glb/obj), `max_vertices`, `texture_dir` | meshes (blob + world transform + material slots), materials (PBR values + extracted textures), units/orientation, counts, diagnostics |
| `export_scene` | `scene`, `path`, `format` (glb/gltf/obj), `object_ids`, `bake_animation` | path, size, object count, animated objects, `notes` (what is not preserved) |
| `save_native` | `scene`, `path` | `.blend` snapshot path and size |
| `probe_render` | `engine`, `output_path` | seconds (run only in a disposable worker) |
| `debug_sleep`, `debug_crash`, `debug_matrices` | test-only | refused with `unsupported` unless the worker was started with `--allow-debug-ops` |

## Error codes

`invalid_request`, `unknown_operation`, `engine_error` (unexpected exception;
traceback in `details`), `invalid_geometry`, `missing_asset`, `cancelled`,
`worker_exited`, `timeout`, `import_failed`, `export_failed`, `unsupported`,
`output_invalid`.

## Diagnostics

Results that build a scene include `diagnostics: [{severity, code, message,
entity_id}]`, e.g. `missing_texture` (the magenta/black checker was
substituted), `invalid_geometry` (a modifier produced an empty mesh — the
responsible modifier is named), `boolean_no_effect`, `boolean_no_operand`,
`no_environment`, `view_transform_unavailable`, `no_denoiser`.

## Cancellation, crashes and restarts

* `cancel` is cooperative: the worker checks between frames / mesh batches.
  Render jobs additionally enforce cancellation: if the worker does not stop
  within a grace period (it may be inside a long frame), the process is
  terminated, then killed; `*.partial` files are removed and validated frames
  are kept for resuming.
* If a worker exits unexpectedly, every pending request ends as `lost` with
  `worker_exited` (exit code and the last stderr lines in `details`). Persistent
  workers restart automatically, at most 3 times per 60 s; then the client
  reports `gave_up`. Exit notifications are bound to the specific process, so
  a replaced worker's exit never affects its successor.
* `call(..., timeout=)` cancels on timeout and restarts the worker if it does
  not honour the cancel.
