"""The editable scene document — the single authoritative source of truth.

Engine state (Blender) and viewport caches are *derived* from this document
and synchronised explicitly by revision (see ``engine/sync.py``). The document
changes only through patches applied by the command history
(``core/commands.py``); every applied patch set increments ``revision``.

Entity kinds held in id-keyed tables:
  objects, collections, materials, assets, tracks, viewpoints, generators, meshes
Singleton settings: scene, world, timeline, render
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field, asdict
from typing import Any, Callable, Iterable

from . import math3d
from .animation import ANIMATABLE, evaluate_tracks, AnimationError, validate_key
from .ids import is_valid_id, new_id
from .params import Param, ParamError, validate_params
from .primitives import PRIMITIVES, GeometryError, validate_params as validate_primitive

SCENE_SCHEMA = "aureom.scene/2"

OBJECT_TYPES = ("mesh", "light", "camera", "empty")
LIGHT_KINDS = ("point", "spot", "area", "sun")
SHADING_MODES = ("flat", "smooth", "auto")

MODIFIER_SPECS: dict[str, dict[str, Param]] = {
    "bevel": {
        "width": Param("float", 0.02, 0.0, 10.0, label="Width", unit="m"),
        "segments": Param("int", 3, 1, 32, label="Segments"),
        "limit_method": Param("enum", "angle", choices=("none", "angle"), label="Limit"),
        "angle_deg": Param("float", 30.0, 0.0, 180.0, label="Angle", unit="°"),
        "affect": Param("enum", "edges", choices=("edges", "vertices"), label="Affect"),
        "harden_normals": Param("bool", False, label="Harden normals"),
    },
    "subdivision": {
        "levels": Param("int", 1, 0, 4, label="Viewport levels"),
        "render_levels": Param("int", 2, 0, 6, label="Render levels"),
        "algorithm": Param("enum", "catmull_clark", choices=("catmull_clark", "simple"), label="Algorithm"),
    },
    "solidify": {
        "thickness": Param("float", 0.01, -10.0, 10.0, label="Thickness", unit="m"),
        "offset": Param("float", -1.0, -1.0, 1.0, label="Offset"),
        "even_thickness": Param("bool", False, label="Even thickness"),
        "fill_rim": Param("bool", True, label="Fill rim"),
    },
    "boolean": {
        "operation": Param("enum", "difference", choices=("difference", "union", "intersect"), label="Operation"),
        "operand_id": Param("optional_ref", None, label="Operand object"),
        "solver": Param("enum", "exact", choices=("exact", "fast"), label="Solver"),
        "hide_operand": Param("bool", True, label="Hide operand in render"),
    },
}
MODIFIER_TYPES = tuple(MODIFIER_SPECS)

LIGHT_SPEC: dict[str, Param] = {
    "kind": Param("enum", "point", choices=LIGHT_KINDS),
    "color": Param("color", [1.0, 1.0, 1.0], label="Colour (linear)"),
    # Blender's own light units: radiant power in watts for point/spot/area,
    # irradiance in W/m² for sun. No photometric (lumen) conversion is applied.
    "power": Param("float", 100.0, 0.0, 1e7, label="Power", unit="W (Blender)"),
    "strength": Param("float", 3.0, 0.0, 1e4, label="Strength", unit="W/m² (Blender)"),
    "radius": Param("float", 0.1, 0.0, 100.0, label="Radius", unit="m"),
    "spot_size_deg": Param("float", 45.0, 1.0, 180.0, label="Cone angle", unit="°"),
    "spot_blend": Param("float", 0.15, 0.0, 1.0, label="Cone blend"),
    "area_shape": Param("enum", "rectangle", choices=("square", "rectangle", "disk", "ellipse"), label="Shape"),
    "size_x": Param("float", 1.0, 0.001, 1000.0, label="Size X", unit="m"),
    "size_y": Param("float", 1.0, 0.001, 1000.0, label="Size Y", unit="m"),
    "sun_angle_deg": Param("float", 0.526, 0.0, 180.0, label="Angular diameter", unit="°"),
    "cast_shadows": Param("bool", True, label="Cast shadows"),
}

CAMERA_SPEC: dict[str, Param] = {
    "projection": Param("enum", "perspective", choices=("perspective", "orthographic")),
    "focal_length_mm": Param("float", 50.0, 1.0, 5000.0, label="Focal length", unit="mm"),
    "sensor_width_mm": Param("float", 36.0, 1.0, 200.0, label="Sensor width", unit="mm"),
    "sensor_height_mm": Param("float", 24.0, 1.0, 200.0, label="Sensor height", unit="mm"),
    "sensor_fit": Param("enum", "auto", choices=("auto", "horizontal", "vertical")),
    "ortho_scale": Param("float", 6.0, 0.001, 1e5, label="Orthographic scale", unit="m"),
    "clip_start": Param("float", 0.1, 1e-5, 1e6, label="Clip start", unit="m"),
    "clip_end": Param("float", 1000.0, 1e-4, 1e7, label="Clip end", unit="m"),
    "shift_x": Param("float", 0.0, -10.0, 10.0),
    "shift_y": Param("float", 0.0, -10.0, 10.0),
    "dof": Param("dict", None, nullable=True),
    "guides": Param("dict", None, nullable=True),
}
DOF_SPEC = {
    "enabled": Param("bool", False),
    "focus_object_id": Param("optional_ref", None),
    "focus_distance": Param("float", 2.0, 0.0, 1e6, unit="m"),
    "fstop": Param("float", 2.8, 0.1, 128.0),
}
GUIDES_SPEC = {
    "thirds": Param("bool", True), "title_safe": Param("bool", False),
    "action_safe": Param("bool", False), "center": Param("bool", False),
}


class SceneError(ValueError):
    """Invalid document operation (reported to the user, never silent)."""


# ====================================================================== entities
@dataclass
class Transform:
    location: list = field(default_factory=lambda: [0.0, 0.0, 0.0])
    rotation: list = field(default_factory=lambda: [0.0, 0.0, 0.0])  # Euler XYZ, degrees
    scale: list = field(default_factory=lambda: [1.0, 1.0, 1.0])

    def matrix(self):
        return math3d.compose(self.location, self.rotation, self.scale)

    @classmethod
    def from_dict(cls, d: dict | None) -> "Transform":
        d = d or {}
        spec = {"location": Param("vec3", [0, 0, 0]), "rotation": Param("vec3", [0, 0, 0]), "scale": Param("vec3", [1, 1, 1])}
        v = validate_params(spec, d, context="transform")
        if any(abs(s) < 1e-9 for s in v["scale"]):
            raise SceneError("scale components must not be zero")
        return cls(**v)

    @classmethod
    def from_matrix(cls, m) -> "Transform":
        loc, rot, sc = math3d.decompose(m)
        return cls([round(x, 9) for x in loc], [round(x, 9) for x in rot], [round(x, 9) for x in sc])


@dataclass
class Modifier:
    id: str
    type: str
    name: str = ""
    enabled: bool = True
    show_in_viewport: bool = True
    params: dict = field(default_factory=dict)

    @classmethod
    def create(cls, mtype: str, **params) -> "Modifier":
        if mtype not in MODIFIER_SPECS:
            raise SceneError(f"unknown modifier type {mtype!r}")
        return cls(id=new_id("modifier"), type=mtype, name=mtype.title(),
                   params=validate_params(MODIFIER_SPECS[mtype], params, context=mtype))

    @classmethod
    def from_dict(cls, d: dict) -> "Modifier":
        mtype = d.get("type")
        if mtype not in MODIFIER_SPECS:
            raise SceneError(f"unknown modifier type {mtype!r}")
        return cls(id=d["id"], type=mtype, name=d.get("name", mtype.title()), enabled=bool(d.get("enabled", True)),
                   show_in_viewport=bool(d.get("show_in_viewport", True)),
                   params=validate_params(MODIFIER_SPECS[mtype], d.get("params"), context=mtype))


@dataclass
class MeshData:
    source: dict = field(default_factory=lambda: {"kind": "primitive", "primitive": "cube", "params": {}})
    modifiers: list = field(default_factory=list)
    shading: str = "flat"
    auto_smooth_angle_deg: float = 30.0
    material_slots: list = field(default_factory=lambda: [None])

    @classmethod
    def from_dict(cls, d: dict) -> "MeshData":
        src = dict(d.get("source") or {})
        kind = src.get("kind")
        if kind == "primitive":
            if src.get("primitive") not in PRIMITIVES:
                raise SceneError(f"unknown primitive {src.get('primitive')!r}")
            try:
                src["params"] = validate_primitive(src["primitive"], src.get("params"))
            except GeometryError as e:
                raise SceneError(str(e)) from e
        elif kind == "mesh":
            if not is_valid_id(src.get("mesh_id"), "mesh"):
                raise SceneError("mesh source needs a valid mesh_id")
        else:
            raise SceneError(f"unknown mesh source kind {kind!r}")
        shading = d.get("shading", "flat")
        if shading not in SHADING_MODES:
            raise SceneError(f"unknown shading mode {shading!r}")
        slots = list(d.get("material_slots") or [None])
        return cls(source=src, modifiers=[Modifier.from_dict(m) for m in d.get("modifiers", [])], shading=shading,
                   auto_smooth_angle_deg=float(d.get("auto_smooth_angle_deg", 30.0)), material_slots=slots)


@dataclass
class SceneObject:
    id: str
    name: str
    type: str
    parent_id: str | None = None
    collection_ids: list = field(default_factory=list)
    visible: bool = True
    render_visible: bool = True
    locked: bool = False
    transform: Transform = field(default_factory=Transform)
    mesh: MeshData | None = None
    light: dict | None = None
    camera: dict | None = None
    empty_size: float = 0.5
    metadata: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, d: dict) -> "SceneObject":
        otype = d.get("type")
        if otype not in OBJECT_TYPES:
            raise SceneError(f"unknown object type {otype!r}")
        if not is_valid_id(d.get("id"), "object"):
            raise SceneError(f"invalid object id {d.get('id')!r}")
        obj = cls(id=d["id"], name=str(d.get("name") or "Object"), type=otype, parent_id=d.get("parent_id"),
                  collection_ids=list(d.get("collection_ids") or []), visible=bool(d.get("visible", True)),
                  render_visible=bool(d.get("render_visible", True)), locked=bool(d.get("locked", False)),
                  transform=Transform.from_dict(d.get("transform")), empty_size=float(d.get("empty_size", 0.5)),
                  metadata=dict(d.get("metadata") or {}))
        if otype == "mesh":
            obj.mesh = MeshData.from_dict(d.get("mesh") or {})
        elif otype == "light":
            obj.light = validate_params(LIGHT_SPEC, d.get("light"), context="light")
        elif otype == "camera":
            cam = validate_params(CAMERA_SPEC, d.get("camera"), context="camera")
            cam["dof"] = validate_params(DOF_SPEC, cam.get("dof"), context="camera.dof")
            cam["guides"] = validate_params(GUIDES_SPEC, cam.get("guides"), context="camera.guides")
            if cam["clip_end"] <= cam["clip_start"]:
                raise SceneError("camera clip end must be greater than clip start")
            obj.camera = cam
        return obj


@dataclass
class Collection:
    id: str
    name: str
    visible: bool = True
    render_visible: bool = True

    @classmethod
    def from_dict(cls, d):
        if not is_valid_id(d.get("id"), "collection"):
            raise SceneError(f"invalid collection id {d.get('id')!r}")
        return cls(d["id"], str(d.get("name") or "Collection"), bool(d.get("visible", True)), bool(d.get("render_visible", True)))


MATERIAL_SPEC: dict[str, Param] = {
    "base_color": Param("color", [0.8, 0.8, 0.8], label="Base colour (linear)"),
    "base_color_texture": Param("optional_ref", None),
    "metallic": Param("float", 0.0, 0.0, 1.0, label="Metallic"),
    "metallic_texture": Param("optional_ref", None),
    "roughness": Param("float", 0.5, 0.0, 1.0, label="Roughness"),
    "roughness_texture": Param("optional_ref", None),
    "transmission": Param("float", 0.0, 0.0, 1.0, label="Transmission"),
    "ior": Param("float", 1.45, 1.0, 4.0, label="IOR"),
    "emission_color": Param("color", [1.0, 1.0, 1.0], label="Emission colour (linear)"),
    "emission_strength": Param("float", 0.0, 0.0, 1e5, label="Emission strength"),
    "emission_texture": Param("optional_ref", None),
    "normal_texture": Param("optional_ref", None),
    "normal_strength": Param("float", 1.0, 0.0, 10.0, label="Normal strength"),
    "alpha": Param("float", 1.0, 0.0, 1.0, label="Alpha"),
    "coat": Param("float", 0.0, 0.0, 1.0, label="Clear coat"),
    "uv_scale": Param("vec2", [1.0, 1.0], label="UV scale"),
    "uv_offset": Param("vec2", [0.0, 0.0], label="UV offset"),
    "uv_rotation_deg": Param("float", 0.0, -360.0, 360.0, label="UV rotation", unit="°"),
    "preset": Param("str", None, nullable=True),
}
# Texture slots and their colour role. Colour textures are decoded as sRGB;
# data textures are read raw ("Non-Color") — see docs/COLOUR.md.
TEXTURE_SLOTS = {
    "base_color_texture": "color",
    "emission_texture": "color",
    "metallic_texture": "data",
    "roughness_texture": "data",
    "normal_texture": "data",
}


@dataclass
class Material:
    id: str
    name: str
    values: dict = field(default_factory=lambda: validate_params(MATERIAL_SPEC, {}))

    def __getitem__(self, k):
        return self.values[k]

    @classmethod
    def from_dict(cls, d):
        if not is_valid_id(d.get("id"), "material"):
            raise SceneError(f"invalid material id {d.get('id')!r}")
        vals = {k: v for k, v in d.items() if k not in ("id", "name")}
        return cls(d["id"], str(d.get("name") or "Material"), validate_params(MATERIAL_SPEC, vals, context="material"))

    def to_dict(self):
        return {"id": self.id, "name": self.name, **copy.deepcopy(self.values)}


ASSET_KINDS = ("image", "environment", "model", "heightmap")


@dataclass
class Asset:
    id: str
    name: str
    kind: str
    path: str                       # project-relative (posix) when copied into the project, else absolute
    original_path: str = ""
    sha256: str = ""
    size_bytes: int = 0
    info: dict = field(default_factory=dict)   # width, height, channels, format
    licence: str = ""                           # licence note supplied by the user (environment images)

    @classmethod
    def from_dict(cls, d):
        if not is_valid_id(d.get("id"), "asset"):
            raise SceneError(f"invalid asset id {d.get('id')!r}")
        if d.get("kind") not in ASSET_KINDS:
            raise SceneError(f"unknown asset kind {d.get('kind')!r}")
        return cls(d["id"], str(d.get("name") or "Asset"), d["kind"], str(d.get("path") or ""), str(d.get("original_path") or ""),
                   str(d.get("sha256") or ""), int(d.get("size_bytes") or 0), dict(d.get("info") or {}), str(d.get("licence") or ""))


@dataclass
class Track:
    id: str
    target_id: str
    property: str
    keys: list = field(default_factory=list)
    enabled: bool = True

    @classmethod
    def from_dict(cls, d):
        if not is_valid_id(d.get("id"), "track"):
            raise SceneError(f"invalid track id {d.get('id')!r}")
        prop = d.get("property")
        if prop not in ANIMATABLE:
            raise SceneError(f"property {prop!r} is not animatable")
        kind = ANIMATABLE[prop][1]
        try:
            keys = sorted((validate_key(k, "float" if kind == "float" else "vec3") for k in d.get("keys", [])), key=lambda k: k["frame"])
        except AnimationError as e:
            raise SceneError(str(e)) from e
        frames = [k["frame"] for k in keys]
        if len(frames) != len(set(frames)):
            raise SceneError("track has two keyframes on the same frame")
        return cls(d["id"], d["target_id"], prop, keys, bool(d.get("enabled", True)))


@dataclass
class Viewpoint:
    id: str
    name: str
    camera_id: str
    transform: Transform = field(default_factory=Transform)
    focal_length_mm: float = 50.0

    @classmethod
    def from_dict(cls, d):
        return cls(d["id"], str(d.get("name") or "Viewpoint"), d["camera_id"], Transform.from_dict(d.get("transform")),
                   float(d.get("focal_length_mm", 50.0)))


@dataclass
class Generator:
    id: str
    tool: str
    name: str
    params: dict = field(default_factory=dict)
    seed: int = 0
    object_ids: list = field(default_factory=list)

    @classmethod
    def from_dict(cls, d):
        return cls(d["id"], d["tool"], str(d.get("name") or d["tool"]), dict(d.get("params") or {}), int(d.get("seed", 0)),
                   list(d.get("object_ids") or []))


WORLD_SPEC = {
    "mode": Param("enum", "color", choices=("color", "environment")),
    "color": Param("color", [0.05, 0.05, 0.055], label="Background (linear)"),
    "strength": Param("float", 1.0, 0.0, 1e4, label="Strength"),
    "environment_asset_id": Param("optional_ref", None),
    "rotation_deg": Param("float", 0.0, -360.0, 360.0, label="Rotation", unit="°"),
    "visible_to_camera": Param("bool", True, label="Visible to camera"),
}
TIMELINE_SPEC = {
    "frame_start": Param("int", 1, 0, 1_000_000),
    "frame_end": Param("int", 96, 0, 1_000_000),
    "fps_num": Param("int", 24, 1, 1_000_000),
    "fps_den": Param("int", 1, 1, 1_000_000),
    "loop": Param("bool", True),
}
RENDER_SPEC = {
    "resolution_x": Param("int", 1920, 16, 16384, label="Width", unit="px"),
    "resolution_y": Param("int", 1080, 16, 16384, label="Height", unit="px"),
    "percentage": Param("int", 100, 1, 400, label="Scale", unit="%"),
    "final_engine": Param("enum", "cycles", choices=("cycles", "eevee")),
    "final_samples": Param("int", 128, 1, 65536, label="Final samples"),
    "preview_engine": Param("enum", "auto", choices=("auto", "cycles", "eevee", "workbench")),
    "preview_samples": Param("int", 16, 1, 4096, label="Preview samples"),
    "preview_percentage": Param("int", 50, 5, 100, label="Preview scale", unit="%"),
    "denoise": Param("bool", True, label="Denoise (OpenImageDenoise)"),
    "transparent_background": Param("bool", False, label="Transparent background"),
    "output_dir": Param("str", "renders", label="Output directory"),
    "still_format": Param("enum", "PNG", choices=("PNG", "OPEN_EXR")),
    "sequence_format": Param("enum", "PNG", choices=("PNG", "OPEN_EXR")),
    "png_color_depth": Param("enum", "8", choices=("8", "16")),
    "exr_codec": Param("enum", "ZIP", choices=("ZIP", "PIZ", "DWAA", "NONE")),
    "exr_color_depth": Param("enum", "16", choices=("16", "32")),
    "view_transform": Param("enum", "AgX", choices=("AgX", "Standard", "Filmic", "Khronos PBR Neutral")),
    "look": Param("str", "None"),
    "exposure": Param("float", 0.0, -32.0, 32.0, unit="stops"),
    "gamma": Param("float", 1.0, 0.001, 5.0),
    "video_crf": Param("int", 18, 0, 51, label="Video quality (CRF)"),
    "video_background": Param("color", None, nullable=True, label="Video background (sRGB display)"),
    "seed": Param("int", 0, 0, 2**31 - 1),
    "threads": Param("int", 0, 0, 1024, label="Threads (0 = auto)"),
}
SCENE_SETTINGS_SPEC = {
    "active_camera_id": Param("optional_ref", None),
}
SETTINGS_SPECS = {"scene": SCENE_SETTINGS_SPEC, "world": WORLD_SPEC, "timeline": TIMELINE_SPEC, "render": RENDER_SPEC}

ENTITY_CLASSES = {
    "objects": SceneObject, "collections": Collection, "materials": Material, "assets": Asset,
    "tracks": Track, "viewpoints": Viewpoint, "generators": Generator,
}
TABLES = ("objects", "collections", "materials", "assets", "tracks", "viewpoints", "generators", "meshes")


def entity_to_dict(entity) -> dict:
    if isinstance(entity, Material):
        return entity.to_dict()
    if isinstance(entity, dict):
        return copy.deepcopy(entity)
    d = asdict(entity)
    return d


def entity_from_dict(table: str, d: dict):
    if table == "meshes":
        return copy.deepcopy(d)
    return ENTITY_CLASSES[table].from_dict(copy.deepcopy(d))


@dataclass
class Patch:
    table: str          # one of TABLES or "settings"
    id: str             # entity id, or settings section name
    before: dict | None
    after: dict | None

    def inverse(self) -> "Patch":
        return Patch(self.table, self.id, self.after, self.before)

    def byte_size(self) -> int:
        return len(json.dumps([self.before, self.after], separators=(",", ":")))


@dataclass
class ChangeSet:
    revision: int
    label: str
    changed: set = field(default_factory=set)   # {(table, id)}

    def touches(self, table: str) -> bool:
        return any(t == table for t, _ in self.changed)


@dataclass
class Issue:
    severity: str      # error | warning
    code: str
    message: str
    entity_id: str | None = None


# ====================================================================== document
class Document:
    def __init__(self, project_id: str | None = None, name: str = "Untitled"):
        self.project_id = project_id or new_id("project")
        self.name = name
        self.revision = 0
        self.objects: dict[str, SceneObject] = {}
        self.collections: dict[str, Collection] = {}
        self.materials: dict[str, Material] = {}
        self.assets: dict[str, Asset] = {}
        self.tracks: dict[str, Track] = {}
        self.viewpoints: dict[str, Viewpoint] = {}
        self.generators: dict[str, Generator] = {}
        self.meshes: dict[str, dict] = {}
        self.settings: dict[str, dict] = {k: validate_params(spec, {}) for k, spec in SETTINGS_SPECS.items()}
        self.entity_revisions: dict[tuple[str, str], int] = {}
        self._listeners: list[Callable[[ChangeSet], None]] = []

    # ------------------------------------------------------------ listeners
    def subscribe(self, fn: Callable[[ChangeSet], None]) -> None:
        self._listeners.append(fn)

    def unsubscribe(self, fn) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    # ------------------------------------------------------------ access
    def table(self, name: str) -> dict:
        if name not in TABLES:
            raise KeyError(name)
        return getattr(self, name)

    def get_dict(self, table: str, eid: str) -> dict | None:
        if table == "settings":
            return copy.deepcopy(self.settings[eid])
        ent = self.table(table).get(eid)
        return None if ent is None else entity_to_dict(ent)

    def obj(self, oid: str) -> SceneObject:
        try:
            return self.objects[oid]
        except KeyError:
            raise SceneError(f"object {oid} does not exist") from None

    @property
    def timeline(self) -> dict:
        return self.settings["timeline"]

    @property
    def render(self) -> dict:
        return self.settings["render"]

    @property
    def world(self) -> dict:
        return self.settings["world"]

    @property
    def active_camera_id(self) -> str | None:
        return self.settings["scene"]["active_camera_id"]

    # ------------------------------------------------------------ patches
    def apply_patches(self, patches: Iterable[Patch], label: str = "") -> ChangeSet:
        """Apply patches atomically: all entity dicts are validated first; if any
        fails nothing is changed and SceneError is raised."""
        patches = list(patches)
        staged = []
        for p in patches:
            if p.table == "settings":
                if p.id not in SETTINGS_SPECS:
                    raise SceneError(f"unknown settings section {p.id!r}")
                staged.append((p, None if p.after is None else validate_params(SETTINGS_SPECS[p.id], p.after, context=p.id)))
            else:
                if p.table not in TABLES:
                    raise SceneError(f"unknown table {p.table!r}")
                try:
                    staged.append((p, None if p.after is None else entity_from_dict(p.table, p.after)))
                except (ParamError, KeyError, TypeError) as e:
                    raise SceneError(f"invalid {p.table} entry {p.id}: {e}") from e
        self.revision += 1
        cs = ChangeSet(self.revision, label)
        for p, ent in staged:
            if p.table == "settings":
                if ent is None:
                    raise SceneError("settings sections cannot be deleted")
                self.settings[p.id] = ent
            else:
                tbl = self.table(p.table)
                if ent is None:
                    tbl.pop(p.id, None)
                else:
                    tbl[p.id] = ent
            self.entity_revisions[(p.table, p.id)] = self.revision
            cs.changed.add((p.table, p.id))
        for fn in list(self._listeners):
            fn(cs)
        return cs

    # ------------------------------------------------------------ hierarchy
    def children(self, oid: str | None) -> list[SceneObject]:
        return [o for o in self.objects.values() if o.parent_id == oid]

    def descendants(self, oid: str) -> list[str]:
        out, stack = [], [oid]
        while stack:
            cur = stack.pop()
            for c in self.children(cur):
                out.append(c.id)
                stack.append(c.id)
        return out

    def ancestors(self, oid: str) -> list[str]:
        out, seen = [], set()
        cur = self.objects.get(oid)
        while cur is not None and cur.parent_id:
            if cur.parent_id in seen:
                raise SceneError("parenting cycle detected")
            seen.add(cur.parent_id)
            out.append(cur.parent_id)
            cur = self.objects.get(cur.parent_id)
        return out

    def would_create_cycle(self, child_id: str, parent_id: str | None) -> bool:
        if parent_id is None:
            return False
        if parent_id == child_id:
            return True
        return parent_id in self.descendants(child_id)

    # ------------------------------------------------------------ transforms
    def local_matrix(self, oid: str, overrides: dict | None = None):
        o = self.obj(oid)
        loc, rot, sc = o.transform.location, o.transform.rotation, o.transform.scale
        if overrides:
            loc = overrides.get((oid, "transform.location"), loc)
            rot = overrides.get((oid, "transform.rotation"), rot)
            sc = overrides.get((oid, "transform.scale"), sc)
        return math3d.compose(loc, rot, sc)

    def world_matrix(self, oid: str, overrides: dict | None = None):
        chain = [oid] + self.ancestors(oid)
        m = math3d.identity()
        for cid in reversed(chain):
            m = math3d.mat_mul(m, self.local_matrix(cid, overrides))
        return m

    def animated_values(self, frame: float) -> dict:
        return evaluate_tracks((entity_to_dict(t) for t in self.tracks.values()), frame)

    def tracks_for(self, target_id: str) -> list[Track]:
        return [t for t in self.tracks.values() if t.target_id == target_id]

    def find_track(self, target_id: str, prop: str) -> Track | None:
        for t in self.tracks.values():
            if t.target_id == target_id and t.property == prop:
                return t
        return None

    # ------------------------------------------------------------ naming
    def unique_name(self, base: str, table: str = "objects") -> str:
        names = {getattr(e, "name", None) for e in self.table(table).values()}
        if base not in names:
            return base
        stem = base
        if len(base) > 4 and base[-4] == "." and base[-3:].isdigit():
            stem = base[:-4]
        i = 1
        while f"{stem}.{i:03d}" in names:
            i += 1
        return f"{stem}.{i:03d}"

    # ------------------------------------------------------------ serialisation
    def to_dict(self) -> dict:
        return {
            "schema": SCENE_SCHEMA,
            "project_id": self.project_id,
            "name": self.name,
            "revision": self.revision,
            **{t: {eid: entity_to_dict(e) for eid, e in sorted(self.table(t).items())} for t in TABLES},
            "settings": copy.deepcopy(self.settings),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Document":
        if data.get("schema") != SCENE_SCHEMA:
            raise SceneError(f"unsupported scene schema {data.get('schema')!r}")
        doc = cls(project_id=data["project_id"], name=data.get("name", "Untitled"))
        for t in TABLES:
            tbl = doc.table(t)
            for eid, d in (data.get(t) or {}).items():
                ent = entity_from_dict(t, d)
                if t != "meshes" and getattr(ent, "id", eid) != eid:
                    raise SceneError(f"{t} key {eid} does not match entity id")
                tbl[eid] = ent
        for k, spec in SETTINGS_SPECS.items():
            doc.settings[k] = validate_params(spec, (data.get("settings") or {}).get(k), context=k)
        doc.revision = int(data.get("revision", 0))
        return doc

    def snapshot(self) -> dict:
        """Immutable deep copy for engine jobs."""
        return self.to_dict()

    # ------------------------------------------------------------ integrity
    def validate(self) -> list[Issue]:
        issues: list[Issue] = []
        for o in self.objects.values():
            if o.parent_id is not None and o.parent_id not in self.objects:
                issues.append(Issue("error", "dangling_parent", f"{o.name}: parent {o.parent_id} does not exist", o.id))
            for cid in o.collection_ids:
                if cid not in self.collections:
                    issues.append(Issue("error", "dangling_collection", f"{o.name}: collection {cid} does not exist", o.id))
            if o.mesh:
                for slot in o.mesh.material_slots:
                    if slot is not None and slot not in self.materials:
                        issues.append(Issue("error", "dangling_material", f"{o.name}: material {slot} does not exist", o.id))
                if o.mesh.source["kind"] == "mesh" and o.mesh.source["mesh_id"] not in self.meshes:
                    issues.append(Issue("error", "missing_mesh_data", f"{o.name}: mesh data {o.mesh.source['mesh_id']} missing", o.id))
                for m in o.mesh.modifiers:
                    if m.type == "boolean":
                        op = m.params.get("operand_id")
                        if op is None:
                            issues.append(Issue("warning", "boolean_no_operand", f"{o.name}: boolean '{m.name}' has no operand object", o.id))
                        elif op == o.id:
                            issues.append(Issue("error", "boolean_self", f"{o.name}: boolean cannot use the object itself", o.id))
                        elif op not in self.objects or self.objects[op].type != "mesh":
                            issues.append(Issue("error", "boolean_bad_operand", f"{o.name}: boolean operand is not a mesh object", o.id))
            if o.camera and o.camera["dof"]["focus_object_id"] and o.camera["dof"]["focus_object_id"] not in self.objects:
                issues.append(Issue("warning", "dangling_focus", f"{o.name}: depth-of-field focus object missing", o.id))
        try:
            for o in self.objects.values():
                self.ancestors(o.id)
        except SceneError:
            issues.append(Issue("error", "parent_cycle", "parenting cycle detected"))
        for t in self.tracks.values():
            kind = ANIMATABLE[t.property][0]
            if kind == "world":
                if t.target_id != "world":
                    issues.append(Issue("error", "bad_track_target", f"world track targets {t.target_id}", t.id))
            elif kind == "material":
                if t.target_id not in self.materials:
                    issues.append(Issue("error", "bad_track_target", f"track {t.property} targets a missing material", t.id))
            else:
                o = self.objects.get(t.target_id)
                if o is None:
                    issues.append(Issue("error", "bad_track_target", f"track {t.property} targets a missing object", t.id))
                elif kind in ("light", "camera") and o.type != kind:
                    issues.append(Issue("error", "bad_track_target", f"track {t.property} targets a {o.type}", t.id))
        for m in self.materials.values():
            for slot in TEXTURE_SLOTS:
                aid = m.values.get(slot)
                if aid and aid not in self.assets:
                    issues.append(Issue("error", "dangling_asset", f"material {m.name}: {slot} references a missing asset entry", m.id))
        cam = self.active_camera_id
        if cam is not None and (cam not in self.objects or self.objects[cam].type != "camera"):
            issues.append(Issue("error", "bad_active_camera", "active camera is not a camera object"))
        w = self.world
        if w["mode"] == "environment" and (not w["environment_asset_id"] or w["environment_asset_id"] not in self.assets):
            issues.append(Issue("warning", "no_environment", "world uses an environment image but none is assigned"))
        tl = self.timeline
        if tl["frame_end"] < tl["frame_start"]:
            issues.append(Issue("error", "bad_frame_range", "timeline end is before start"))
        for vp in self.viewpoints.values():
            if vp.camera_id not in self.objects:
                issues.append(Issue("warning", "dangling_viewpoint", f"viewpoint {vp.name} refers to a deleted camera", vp.id))
        return issues
