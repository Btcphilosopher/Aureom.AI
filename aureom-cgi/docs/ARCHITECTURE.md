# Architecture

AUREOM CGI is a PySide6 desktop application that edits an authoritative scene
document and delegates geometry evaluation, rendering, import and export to
**Blender running as separate processes**. Nothing from Blender is imported
into the application's Python interpreter.

```
┌──────────────────────── application process (Python ≥ 3.11, PySide6) ───────────────────────┐
│  ui/            main window, workspaces, panels, dialogs                                       │
│  ui/viewport/   ViewportBase (navigation, picking, gizmo, modal G/R/S)                          │
│                 ├─ GLViewport      OpenGL 3.3 core, interactive                                  │
│                 └─ SoftwareViewport QPainter fallback                                           │
│  app/session    AppSession: document + history + editor + engine + sync + render manager        │
│  core/          Document, entities, Editor (commands), History (undo), animation, procedural    │
│  engine/        protocol (typed messages), client (process supervision, staleness), session,    │
│                 sync (fingerprinted geometry cache), snapshot (immutable engine snapshots)      │
│  project/       .aureomcgi store (atomic generations), assets, migrations, autosave/recovery    │
│  render/        render jobs, output validation, FFmpeg video assembly                           │
└──────────┬───────────────────────────────┬──────────────────────────────┬────────────────────┘
           │ stdin/stdout JSON lines        │                              │
   ┌───────▼────────┐             ┌─────────▼────────┐          ┌──────────▼───────────┐
   │ scene worker   │             │ preview worker   │          │ render job worker ×N │   Blender processes
   │ (geometry,     │             │ (fast previews,  │          │ (one per job, from an │   (blender --background
   │  import/export)│             │  latest wins)    │          │  immutable snapshot)  │    or isolated bpy venv)
   └────────────────┘             └──────────────────┘          └──────────────────────┘
```

## Separation of concerns

| Concern | Module |
|---|---|
| Project management | `app/session.py` (new/open/save/recover), `project/store.py` |
| Scene graph | `core/scene.py` (`Document`, `SceneObject`, `Collection`, hierarchy queries, validation) |
| Geometry | `core/primitives.py` (generators shared with the worker), `engine/sync.py` (derived display meshes) |
| Materials | `core/scene.py` (`Material`, `TEXTURE_SLOTS`), `core/presets.py` |
| Lighting | `core/scene.py` (`LIGHT_SPEC`), `core/presets.three_point_lights` |
| Cameras | `core/scene.py` (`CAMERA_SPEC`), `Editor.look_at/align_camera_to_view/save_viewpoint` |
| Animation | `core/animation.py` (single evaluator, shared with the worker) |
| Viewport | `ui/viewport/*` (replaceable adapters) |
| Engine communication | `engine/protocol.py`, `engine/client.py`, `engine/session.py` |
| Rendering jobs | `render/jobs.py`, `render/validate.py` |
| Asset management | `project/assets.py` |
| Import and export | `AppSession.prepare_import/commit_import/export`, worker `inspect_import/export_scene` |
| Persistence | `project/store.py`, `project/migrations.py`, `project/recovery.py` |
| Undo and redo | `core/history.py` (+ every `Editor` method is one command) |

The shared modules `core/ids.py`, `core/math3d.py`, `core/params.py`,
`core/primitives.py`, `core/animation.py` and `engine/protocol.py` are
stdlib-only and Python-3.11-compatible because the Blender worker imports them
too. This is what makes the viewport, the renderer and the document agree:
there is one primitive generator, one transform convention and one animation
evaluator.

## Authoritative document, derived engine state

* The `Document` is the only source of truth. It changes **only** through
  `History.execute(patches)`; every application of patches increments
  `Document.revision` (undo and redo increment it too — revisions never go
  backwards).
* Blender scenes are rebuilt from immutable snapshots (`engine/snapshot.py`)
  for each request; Blender is never edited incrementally and never written
  back into the document. Engine-produced data enters the document only
  through explicit commands (e.g. *Apply modifier*, *Import*), and only if the
  engine operation succeeded.
* Viewport geometry is derived state with explicit synchronisation
  (`engine/sync.py`): objects without modifiers are tessellated locally from
  the shared generators; objects with modifiers are evaluated by the engine and
  cached by a **geometry fingerprint** (source + modifier stack + boolean
  operands' fingerprints and relative transforms at the current frame).
  A result is applied only if the object's fingerprint is unchanged when it
  arrives; otherwise it is rejected and counted.

### Stale-result rejection

Every engine request carries `project_id` and `scene_revision`; every reply
echoes them. `EngineClient` asks the owner whether that state is still
current:

| Staleness policy | Used for | Rejected when |
|---|---|---|
| `scene` | previews, Apply modifier | the document revision changed |
| `project` | imports, exports, geometry batches | a different project is open |
| custom | geometry (per object) | the object's fingerprint changed |
| `none` | final render jobs | never — a job renders its own immutable snapshot and is labelled with its revision |

Rejected results end in state `stale` and are never delivered as successes.

## Coordinate conventions

Identical to Blender, so no conversion is ever applied between document and engine:

* **Right-handed, +Z up.** The front view looks along +Y; models face −Y.
* **Units: metres** (1 unit = 1 m). Light power and strength are Blender's own units (below).
* **Matrices:** 4×4, row-major `M[row][col]`, column vectors (`p' = M·p`), translation in column 3.
* **Transform order:** scale, then rotate, then translate: `M = T · R · S`.
* **Rotation representation:** Euler **XYZ in degrees** (Blender's `XYZ` mode): rotate about X, then Y,
  then Z, all about the parent's (extrinsic) axes, i.e. `R = Rz · Ry · Rx`.
* **Parenting:** `world = parent_world · local`; the local transform is always relative to the parent
  (Blender's `matrix_parent_inverse` is set to identity). "Keep transform" re-parenting recomputes the
  local transform and refuses when the parent's non-uniform scale would introduce shear.
* **Cameras** look along local −Z with +Y up; **spot, area and sun lights** emit along local −Z.
* **Primitives** are 1 m: cube edge 1 m (per-axis `size_x/y/z` available), sphere/cylinder/cone diameter 1 m,
  centred on the origin.

These conventions are verified against Blender's own evaluation in
`tests/test_engine_integration.py::test_document_conventions_match_blender`
(parent chains, arbitrary Euler rotations, animated values, focal length and
rational frame rates, compared with Blender's `matrix_world`).

## Display navigation vs scene cameras

The viewport's navigation camera (`ViewCamera`: orbit target, distance, yaw,
pitch, perspective/orthographic) is UI state: it is never part of the
document and never undoable. Scene cameras are document entities. *Look
through* shows the active scene camera's framing (passepartout, output
resolution, thirds / title-safe / action-safe / centre guides); navigating
leaves camera view without touching the camera. *Align to view* is an explicit,
undoable command that copies the navigation view into a scene camera. Renders
always use the explicitly selected render camera (`settings.scene.active_camera_id`);
rendering without one is refused.

## Animation

* Integer frame indices; rational frame rates (`fps_num/fps_den`, e.g. 24000/1001).
* One track per property per entity; vector properties are keyed as vectors.
* Interpolation stored on a key governs the segment leaving it: `constant`
  (hold), `linear`, `ease_in`, `ease_out`, `ease_in_out` (cubic).
* **Rotation is interpolated per Euler component in degrees** — multi-turn
  rotations (0° → 720°) are exact; this is not quaternion slerp and can show
  gimbal effects for large combined rotations.
* Animatable: location, rotation, scale; light power, colour and cone angle;
  camera focal length and focus distance; material base colour, emission colour,
  emission strength, roughness and metallic; world strength.
* Evaluation is a pure function of (tracks, absolute frame); scrubbing in any
  order gives identical results. The worker calls the same function before
  rendering each frame (`SceneBuilder.apply_animation`), so viewport and render
  agree. Animation is not converted into Blender F-curves except when exporting
  (glTF) or writing the optional `.blend` snapshot, where it is baked per frame.
* Playback timing is separate from drawing speed: the frame shown is derived
  from the wall clock (`animation.playback_frame`), so a slow viewport skips
  frames instead of slowing time; the timeline reports the target rate, the
  measured drawing rate and the number of skipped frames.
* Editing an animated property in a panel keys it at the current frame.

## Colour management

* Working space: **scene-linear Rec.709** (Blender's default). All colours in
  the document (material, light, world) are scene-linear; colour buttons show
  the sRGB display encoding and convert on input.
* Texture colour spaces are decided by the slot, not guessed: base-colour and
  emission maps are **colour data (sRGB)**; roughness, metallic and normal maps
  are **data (Non-Color)**. Float images (HDR/EXR) stay linear.
* Renders use Blender's `sRGB` display with a chosen view transform (AgX by
  default; Standard, Filmic and Khronos PBR Neutral are available), look,
  exposure and gamma.
* **PNG/JPEG/MP4 are display-referred** (view transform applied).
  **OpenEXR is scene-linear** Rec.709 data with no view transform.
* MP4 assembly converts the sRGB PNG frames to Y'CbCr with the BT.709 matrix,
  limited range, 4:2:0, and tags BT.709 primaries/matrix with the sRGB transfer
  characteristic (`iec61966-2-1`). Transparent frames are composited over an
  explicit background colour (required) in display space.
* The interactive viewport uses an approximate studio shading (three fixed
  lights, Blinn–Phong with roughness-mapped exponent) with linear→sRGB output.
  It is a modelling aid, not a preview of the renderer; the *Rendered preview*
  tab shows real engine output.

## Lights and units

Blender's own conventions are used and labelled as such; no lumen or lux
conversion is applied: point, spot and area lights have **power in watts
(Blender's radiometric convention)**; sun lights have **strength in W/m²
(irradiance)**. The three-point preset scales power with the square of the
subject size (key:fill ≈ 3:1) and is a starting point, not a photometric design.

## Undo and redo

Every `Editor` method is one undoable command made of entity-level patches
(before/after). Continuous gestures (gizmo drags, modal G/R/S, procedural runs,
imports, keyframe paste) are grouped with `begin_gesture/end_gesture`; Esc calls
`cancel_gesture`, restoring the pre-gesture state. Consecutive edits of the
same field within one second merge (`merge_key`).

**Bounds:** at most **256 commands** and **64 MiB** of serialised patch data;
the oldest commands are dropped first. A single larger command is still applied
and kept as the only undoable step. Undo/redo cannot desynchronise the engine
because the engine holds no edited state; undo simply produces a new revision,
and cached evaluated geometry is reused when the fingerprint matches.

Engine-backed edits are two-phase (evaluate in the engine, then commit): if
the engine fails, the document is untouched (tested by
`test_apply_modifier_failure_preserves_document`).

## Rendering modes

| Mode | Engine | Where | Notes |
|---|---|---|---|
| Fast preview | Cycles at low samples + OpenImageDenoise at a reduced size (default), EEVEE when a probe succeeded, or Workbench | persistent *preview* worker | latest request wins; stale previews are rejected; labelled with engine, samples, frame and revision |
| Final | Cycles (default) or EEVEE | one new worker process per job | immutable snapshot; per-frame atomic writes; validation; cancel/resume |

EEVEE availability is probed in a **disposable** worker because, without a
GPU/EGL, Blender aborts the whole process (observed: exit 134).
