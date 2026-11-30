# Project format — `.aureomcgi` (format version 2)

A project is a folder whose name ends in `.aureomcgi`. All project data is
JSON validated against JSON Schemas in `src/aureom_cgi/project/schemas/`.
Nothing is unpickled or executed when a project is loaded.

```
Arcadium.aureomcgi/
├── manifest.json                  commit point (see below)
├── data/
│   ├── gen-000006/                previous complete generation
│   └── gen-000007/                current generation
│       ├── scene.json             objects, collections, materials, viewpoints, generators, scene & world settings
│       ├── animation.json         timeline (frame range, rational fps, loop) and tracks
│       ├── render.json            render configuration
│       └── assets.json            asset references
├── geometry/me_<hash>.json        content-addressed mesh data (applied modifiers, imports, terrain)
├── assets/
│   ├── textures/  environments/  models/  heightmaps/
├── thumbnails/preview.png         viewport thumbnail written on save
├── engine/snapshot.blend          optional engine-native snapshot (derived, regenerated on demand)
├── renders/<stamp>-<kind>-<id>/   render outputs: job.json, snapshot.json (read-only), frames, video.mp4
├── autosave/autosave.aureomcgi/   autosave bundle (same structure) + autosave_info.json
└── cache/                         disposable (preview images)
```

## manifest.json

| Field | Meaning |
|---|---|
| `format`, `format_version` | `"aureom.cgi.project"`, `2` |
| `app` | application name and version that wrote it |
| `project_id` | stable project identifier (`pr_` + 16 hex) |
| `name`, `created_utc`, `modified_utc`, `revision` | metadata; revision of the saved document |
| `generation`, `data_dir` | the current generation and its folder |
| `files` | paths of the four documents |
| `checksums` | SHA-256 of each document file |
| `geometry` | mesh-data ids referenced by the document |
| `thumbnail`, `engine_snapshot` | optional extras |

## Atomic saves

1. Content-addressed geometry files are written first (temporary file → fsync → rename).
2. A new `data/gen-NNNNNN/` is written (each file temporary → fsync → rename; directory fsynced).
3. `manifest.json` is replaced in one `os.replace` — **the commit point**.
4. The three most recent generations are kept.

A crash at any point leaves either the previous or the new manifest, each
pointing at a complete generation (tested with simulated crashes after steps
1 and 2). On load, checksums are verified; a damaged current generation falls
back to the newest intact one and the user is told.

## Identifiers

Every entity has a stable identifier independent of its display name:
`ob_` objects, `co_` collections, `ma_` materials, `as_` assets, `tr_` tracks,
`md_` modifiers, `vp_` viewpoints, `pg_` procedural generators, `me_` mesh data
(content-addressed). Renaming never changes an id; duplicating always allocates
new ids; save/load preserves them exactly. Blender datablocks are named by these
ids, with the display name stored as a custom property.

## scene.json (schema `aureom.scene/2`)

```json
{"schema":"aureom.scene/2","project_id":"pr_…","name":"Arcadium Product Film","revision":114,
 "objects":{"ob_…":{"id":"ob_…","name":"Body","type":"mesh","parent_id":"ob_…","collection_ids":["co_…"],
   "visible":true,"render_visible":true,"locked":false,
   "transform":{"location":[0,0,0.041],"rotation":[0,0,0],"scale":[1,1,1]},
   "mesh":{"source":{"kind":"primitive","primitive":"cube","params":{"size":1,"size_x":0.36,"size_y":0.25,"size_z":0.062}},
           "modifiers":[{"id":"md_…","type":"bevel","name":"Bevel","enabled":true,"show_in_viewport":true,
                         "params":{"width":0.01,"segments":4,"limit_method":"angle","angle_deg":30,"affect":"edges","harden_normals":true}}],
           "shading":"smooth","auto_smooth_angle_deg":30,"material_slots":["ma_…"]},
   "light":null,"camera":null,"empty_size":0.5,"metadata":{}}},
 "collections":{…},"materials":{…},"viewpoints":{…},"generators":{…},
 "settings":{"scene":{"active_camera_id":"ob_…"},"world":{"mode":"environment","color":[…],"strength":0.3,…}}}
```

* Object `type`: `mesh` | `light` | `camera` | `empty`. Mesh `source.kind`:
  `primitive` (parameters) or `mesh` (reference to `geometry/me_….json`).
* Modifier types and parameters: `bevel`, `subdivision`, `solidify`, `boolean`
  (operand referenced by object id). Order is the evaluation order.
* Materials hold PBR values (scene-linear colours) and texture slots that
  reference asset ids; the slot decides the colour space (see ARCHITECTURE.md).
* Generators store the procedural tool, its validated parameters, the random
  seed and the ids of the objects it created.

## animation.json (schema `aureom.animation/1`)

```json
{"schema":"aureom.animation/1",
 "timeline":{"frame_start":1,"frame_end":48,"fps_num":24,"fps_den":1,"loop":true},
 "tracks":{"tr_…":{"id":"tr_…","target_id":"ob_…","property":"transform.rotation","enabled":true,
   "keys":[{"frame":1,"value":[0,0,0],"interpolation":"linear"},{"frame":49,"value":[0,0,360],"interpolation":"linear"}]}}}
```

## render.json (schema `aureom.render/1`)

Resolution and scale, final engine and samples, preview engine/samples/scale,
denoising, transparent background, still and sequence formats (PNG/OpenEXR),
PNG bit depth, EXR codec and depth, view transform/look/exposure/gamma, output
folder (inside the project), video quality and the explicit video background.

## assets.json (schema `aureom.assets/1`)

Per asset: `kind` (`image`, `environment`, `model`, `heightmap`), project-relative
`path` (absolute only while a project is unsaved), `original_path`, `sha256`,
`size_bytes`, header `info` (format, width, height, channels, alpha) and a
user-supplied `licence` note. Missing files are detected on load and before
rendering, shown as **MISSING** in the interface and rendered as a magenta/black
checker; *Relink* validates the replacement and copies it into the project.

## Mesh data (schema `aureom.mesh/1`)

`vertex_count`, `face_count`, and base64 little-endian arrays: `positions`
(float32 xyz), `face_sizes` and `indices` (int32), optional `uvs` (float32 per
face corner) and `material_indices` (int32 per face).

## Render job manifest (`renders/*/job.json`, schema `aureom.renderjob/1`)

Job id, kind, frames, output naming, format, engine, samples, resolution,
transparency, frame rate, snapshot path, state (`queued`, `starting`,
`running`, `cancelling`, `completed`, `failed`, `cancelled`, `interrupted`),
validated frames, validation result, diagnostics, timestamps and run count.
Jobs found active when a project is opened are marked `interrupted`, partial
files are removed, existing frames are re-validated, and *Resume* renders only
the missing frames.

## Migrations

`project/migrations.py` converts format 1 (the milestone-1 single-file
`project.json`: radians, integer fps, `active_camera`, inline meshes) to format
2 in memory; saving writes format 2. Projects from a newer format are refused
with a clear message.

## Autosave and recovery

See `project/recovery.py`: autosave every 60 s when there are unsaved changes,
written with the same atomic bundle writer; a session registry detects unclean
exits; recovery is offered only when the autosave is newer than the last save;
recovered documents are marked unsaved.
