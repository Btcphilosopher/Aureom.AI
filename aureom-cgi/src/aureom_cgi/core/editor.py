"""High-level, undoable editing operations on the scene document.

Every method validates its prerequisites, builds entity patches and executes
them through :class:`History`, so each call is exactly one undoable step
(or part of an open gesture). Invalid requests raise :class:`SceneError` with
a user-facing message and leave the document unchanged.
"""
from __future__ import annotations

import copy
import math
from typing import Callable, Iterable, Sequence

from . import math3d
from .animation import ANIMATABLE, INTERPOLATIONS, validate_key
from .history import History
from .ids import IdFactory, content_id, is_valid_id
from .params import ParamError, validate_params
from .presets import material_preset, three_point_lights
from .primitives import MeshArrays, PRIMITIVES, mesh_to_blob, validate_params as validate_primitive, GeometryError
from .scene import (CAMERA_SPEC, DOF_SPEC, GUIDES_SPEC, LIGHT_KINDS, LIGHT_SPEC, MATERIAL_SPEC, MODIFIER_SPECS,
                    SETTINGS_SPECS, SHADING_MODES, TEXTURE_SLOTS, Asset, Document, Patch, SceneError, Transform,
                    entity_to_dict)

PIVOTS = ("median", "individual", "active", "world_origin")
SPACES = ("world", "local")


def _snap(v: float, step: float | None) -> float:
    if not step:
        return v
    return round(round(v / step) * step, 9)


class Editor:
    def __init__(self, doc: Document, history: History | None = None, ids: IdFactory | None = None):
        self.doc = doc
        self.history = history or History(doc)
        self.ids = ids or IdFactory()
        self.key_clipboard: list[dict] = []

    # ================================================================ helpers
    def _exec(self, label: str, patches: list[Patch], merge_key: str | None = None):
        return self.history.execute(label, patches, merge_key)

    def _mutated(self, table: str, eid: str, fn: Callable[[dict], None]) -> Patch:
        before = self.doc.get_dict(table, eid)
        if before is None:
            raise SceneError(f"{table[:-1] if table != 'settings' else 'settings'} {eid} does not exist")
        after = copy.deepcopy(before)
        fn(after)
        return Patch(table, eid, before, after)

    def _require_unlocked(self, oids: Iterable[str]):
        for oid in oids:
            o = self.doc.obj(oid)
            if o.locked:
                raise SceneError(f"'{o.name}' is locked; unlock it to edit")

    def _new_object_dict(self, otype: str, name: str, location=None, rotation=None, scale=None,
                         collection_id: str | None = None, parent_id: str | None = None) -> dict:
        oid = self.ids.new("object")
        if collection_id is not None and collection_id not in self.doc.collections:
            raise SceneError(f"collection {collection_id} does not exist")
        if parent_id is not None and parent_id not in self.doc.objects:
            raise SceneError(f"parent {parent_id} does not exist")
        return {
            "id": oid, "name": self.doc.unique_name(name), "type": otype, "parent_id": parent_id,
            "collection_ids": [collection_id] if collection_id else [], "visible": True, "render_visible": True,
            "locked": False,
            "transform": {"location": list(location or [0, 0, 0]), "rotation": list(rotation or [0, 0, 0]),
                          "scale": list(scale or [1, 1, 1])},
            "mesh": None, "light": None, "camera": None, "empty_size": 0.5, "metadata": {},
        }

    # ================================================================ creation
    def add_primitive(self, primitive: str, name: str | None = None, params: dict | None = None, location=None,
                      rotation=None, scale=None, collection_id=None, parent_id=None, material_id=None,
                      shading: str = "flat") -> str:
        if primitive not in PRIMITIVES:
            raise SceneError(f"unknown primitive {primitive!r}")
        try:
            p = validate_primitive(primitive, params)
        except GeometryError as e:
            raise SceneError(str(e)) from e
        if material_id is not None and material_id not in self.doc.materials:
            raise SceneError(f"material {material_id} does not exist")
        d = self._new_object_dict("mesh", name or primitive.title(), location, rotation, scale, collection_id, parent_id)
        d["mesh"] = {"source": {"kind": "primitive", "primitive": primitive, "params": p}, "modifiers": [],
                     "shading": shading, "auto_smooth_angle_deg": 30.0, "material_slots": [material_id]}
        self._exec(f"Add {d['name']}", [Patch("objects", d["id"], None, d)])
        return d["id"]

    def add_mesh(self, name: str, mesh: MeshArrays, location=None, rotation=None, scale=None, collection_id=None,
                 material_slots: list | None = None, shading: str = "flat", metadata: dict | None = None,
                 label: str | None = None) -> str:
        if mesh.vertex_count == 0 or mesh.face_count == 0:
            raise SceneError(f"'{name}' has no geometry (0 vertices or 0 faces)")
        blob = mesh_to_blob(mesh)
        patches, mesh_id = self._mesh_blob_patch(blob)
        d = self._new_object_dict("mesh", name, location, rotation, scale, collection_id)
        d["mesh"] = {"source": {"kind": "mesh", "mesh_id": mesh_id}, "modifiers": [], "shading": shading,
                     "auto_smooth_angle_deg": 30.0, "material_slots": list(material_slots or [None])}
        d["metadata"] = dict(metadata or {})
        patches.append(Patch("objects", d["id"], None, d))
        self._exec(label or f"Add {d['name']}", patches)
        return d["id"]

    def _mesh_blob_patch(self, blob: dict) -> tuple[list[Patch], str]:
        import json
        mesh_id = content_id("mesh", json.dumps(blob, sort_keys=True).encode())
        if mesh_id in self.doc.meshes:
            return [], mesh_id
        return [Patch("meshes", mesh_id, None, blob)], mesh_id

    def add_light(self, kind: str = "point", name: str | None = None, location=None, rotation=None,
                  collection_id=None, **values) -> str:
        if kind not in LIGHT_KINDS:
            raise SceneError(f"unknown light kind {kind!r}")
        try:
            light = validate_params(LIGHT_SPEC, {"kind": kind, **values}, context="light")
        except ParamError as e:
            raise SceneError(str(e)) from e
        d = self._new_object_dict("light", name or f"{kind.title()} Light", location or [0, 0, 3], rotation,
                                  None, collection_id)
        d["light"] = light
        self._exec(f"Add {d['name']}", [Patch("objects", d["id"], None, d)])
        return d["id"]

    def add_camera(self, name: str = "Camera", location=None, rotation=None, make_active: bool = True,
                   collection_id=None, **values) -> str:
        try:
            cam = validate_params(CAMERA_SPEC, values, context="camera")
            cam["dof"] = validate_params(DOF_SPEC, cam.get("dof"), context="camera.dof")
            cam["guides"] = validate_params(GUIDES_SPEC, cam.get("guides"), context="camera.guides")
        except ParamError as e:
            raise SceneError(str(e)) from e
        loc = list(location or [0.0, -6.0, 2.0])
        rot = list(rotation or math3d.look_at_rotation(loc, (0, 0, 0)))
        d = self._new_object_dict("camera", name, loc, rot, None, collection_id)
        d["camera"] = cam
        patches = [Patch("objects", d["id"], None, d)]
        if make_active:
            patches.append(self._mutated("settings", "scene", lambda s: s.__setitem__("active_camera_id", d["id"])))
        self._exec(f"Add {d['name']}", patches)
        return d["id"]

    def add_empty(self, name: str = "Empty", location=None, rotation=None, size: float = 0.5, collection_id=None,
                  parent_id=None) -> str:
        d = self._new_object_dict("empty", name, location, rotation, None, collection_id, parent_id)
        d["empty_size"] = float(size)
        self._exec(f"Add {d['name']}", [Patch("objects", d["id"], None, d)])
        return d["id"]

    # ================================================================ delete / duplicate
    def delete_objects(self, oids: Sequence[str]) -> None:
        oids = [o for o in dict.fromkeys(oids)]
        if not oids:
            return
        self._require_unlocked(oids)
        doomed = set(oids)
        patches: list[Patch] = []
        touched: dict[str, dict] = {}

        def edit(oid):
            if oid not in touched:
                touched[oid] = self.doc.get_dict("objects", oid)
            return touched[oid]

        world = {oid: self.doc.world_matrix(oid) for oid in self.doc.objects}
        for o in self.doc.objects.values():
            if o.id in doomed:
                continue
            if o.parent_id in doomed:
                # Re-parent to the nearest surviving ancestor, keeping the world transform.
                new_parent = o.parent_id
                while new_parent in doomed:
                    new_parent = self.doc.objects[new_parent].parent_id
                d = edit(o.id)
                d["parent_id"] = new_parent
                local = world[o.id] if new_parent is None else math3d.mat_mul(math3d.inverse(world[new_parent]), world[o.id])
                t = Transform.from_matrix(local)
                d["transform"] = {"location": t.location, "rotation": t.rotation, "scale": t.scale}
            if o.mesh:
                for m in o.mesh.modifiers:
                    if m.type == "boolean" and m.params.get("operand_id") in doomed:
                        d = edit(o.id)
                        for md in d["mesh"]["modifiers"]:
                            if md["id"] == m.id:
                                md["params"]["operand_id"] = None
            if o.camera and o.camera["dof"]["focus_object_id"] in doomed:
                edit(o.id)["camera"]["dof"]["focus_object_id"] = None
        for oid, after in touched.items():
            patches.append(Patch("objects", oid, self.doc.get_dict("objects", oid), after))
        for oid in oids:
            patches.append(Patch("objects", oid, self.doc.get_dict("objects", oid), None))
        for t in self.doc.tracks.values():
            if t.target_id in doomed:
                patches.append(Patch("tracks", t.id, entity_to_dict(t), None))
        for vp in self.doc.viewpoints.values():
            if vp.camera_id in doomed:
                patches.append(Patch("viewpoints", vp.id, entity_to_dict(vp), None))
        for g in self.doc.generators.values():
            if doomed & set(g.object_ids):
                patches.append(self._mutated("generators", g.id, lambda gd: gd.__setitem__(
                    "object_ids", [x for x in gd["object_ids"] if x not in doomed])))
        if self.doc.active_camera_id in doomed:
            patches.append(self._mutated("settings", "scene", lambda s: s.__setitem__("active_camera_id", None)))
        names = ", ".join(self.doc.objects[o].name for o in oids[:3]) + ("…" if len(oids) > 3 else "")
        self._exec(f"Delete {names}", patches)

    def duplicate_objects(self, oids: Sequence[str], offset=(0.0, 0.0, 0.0)) -> dict[str, str]:
        """Duplicate objects (sharing materials). Returns {old_id: new_id}."""
        oids = list(dict.fromkeys(oids))
        if not oids:
            return {}
        mapping = {oid: self.ids.new("object") for oid in oids}
        patches = []
        for oid in oids:
            d = self.doc.get_dict("objects", oid)
            d["id"] = mapping[oid]
            d["name"] = self.doc.unique_name(d["name"])
            # unique_name only sees existing objects; guard duplicates within this batch
            while any(p.after and p.after.get("name") == d["name"] for p in patches):
                d["name"] = self.doc.unique_name(d["name"] + ".001")
            d["locked"] = False
            if d["parent_id"] in mapping:
                d["parent_id"] = mapping[d["parent_id"]]
            else:
                d["transform"]["location"] = [a + b for a, b in zip(d["transform"]["location"], offset)]
            if d["mesh"]:
                for md in d["mesh"]["modifiers"]:
                    md["id"] = self.ids.new("modifier")
                    if md["type"] == "boolean" and md["params"].get("operand_id") in mapping:
                        md["params"]["operand_id"] = mapping[md["params"]["operand_id"]]
            d["metadata"].pop("generator_id", None)
            patches.append(Patch("objects", d["id"], None, d))
        for t in list(self.doc.tracks.values()):
            if t.target_id in mapping:
                td = entity_to_dict(t)
                td["id"] = self.ids.new("track")
                td["target_id"] = mapping[t.target_id]
                patches.append(Patch("tracks", td["id"], None, td))
        self._exec("Duplicate", patches)
        return mapping

    # ================================================================ naming / flags
    def rename(self, table: str, eid: str, name: str) -> None:
        name = (name or "").strip()
        if not name:
            raise SceneError("name cannot be empty")
        if len(name) > 120:
            raise SceneError("name is too long (120 characters maximum)")
        self._exec(f"Rename to {name}", [self._mutated(table, eid, lambda d: d.__setitem__("name", name))])

    def set_flag(self, oids: Sequence[str], flag: str, value: bool) -> None:
        if flag not in ("visible", "render_visible", "locked"):
            raise SceneError(f"unknown flag {flag}")
        patches = [self._mutated("objects", oid, lambda d: d.__setitem__(flag, bool(value))) for oid in oids]
        self._exec(f"Set {flag.replace('_', ' ')}", patches)

    # ================================================================ transforms
    def set_transform(self, oid: str, location=None, rotation=None, scale=None, merge_key: str | None = None) -> None:
        self._require_unlocked([oid])
        if scale is not None and any(abs(s) < 1e-9 for s in scale):
            raise SceneError("scale components must not be zero")

        def fn(d):
            t = d["transform"]
            if location is not None:
                t["location"] = [float(v) for v in location]
            if rotation is not None:
                t["rotation"] = [float(v) for v in rotation]
            if scale is not None:
                t["scale"] = [float(v) for v in scale]
        self._exec(f"Transform {self.doc.obj(oid).name}", [self._mutated("objects", oid, fn)], merge_key)

    def world_location(self, oid: str) -> tuple:
        m = self.doc.world_matrix(oid)
        return (m[0][3], m[1][3], m[2][3])

    def _parent_world(self, oid: str):
        o = self.doc.obj(oid)
        return math3d.identity() if o.parent_id is None else self.doc.world_matrix(o.parent_id)

    def set_world_location(self, oid: str, location, merge_key=None) -> None:
        inv = math3d.inverse(self._parent_world(oid))
        self.set_transform(oid, location=list(math3d.transform_point(inv, location)), merge_key=merge_key)

    def set_world_matrix_patch(self, oid: str, world) -> Patch:
        pw = self._parent_world(oid)
        local = math3d.mat_mul(math3d.inverse(pw), world)
        t = Transform.from_matrix(local)
        return self._mutated("objects", oid, lambda d: d.__setitem__(
            "transform", {"location": t.location, "rotation": t.rotation, "scale": t.scale}))

    def translate(self, oids: Sequence[str], delta, space: str = "world", snap: float | None = None,
                  merge_key: str | None = None) -> None:
        if space not in SPACES:
            raise SceneError(f"unknown space {space}")
        self._require_unlocked(oids)
        patches = []
        for oid in self._roots(oids):
            o = self.doc.obj(oid)
            if space == "local":
                r = math3d.euler_xyz_to_mat3(o.transform.rotation)
                d_local = [sum(r[i][k] * delta[k] for k in range(3)) for i in range(3)]
                new_loc = [a + b for a, b in zip(o.transform.location, d_local)]
            else:
                inv = math3d.inverse(self._parent_world(oid))
                d_parent = math3d.transform_direction(inv, delta)
                new_loc = [a + b for a, b in zip(o.transform.location, d_parent)]
            if snap:
                new_loc = [_snap(v, snap) for v in new_loc]
            patches.append(self._mutated("objects", oid, lambda d, nl=new_loc: d["transform"].__setitem__("location", nl)))
        self._exec("Move", patches, merge_key)

    def _roots(self, oids: Sequence[str]) -> list[str]:
        """Selected objects whose ancestors are not also selected (so a parent
        and child moved together do not move the child twice)."""
        sel = set(oids)
        return [o for o in oids if not (set(self.doc.ancestors(o)) & sel)]

    def _pivot_point(self, oids: Sequence[str], pivot: str, active_id: str | None):
        if pivot == "world_origin":
            return (0.0, 0.0, 0.0)
        if pivot == "active" and active_id:
            return self.world_location(active_id)
        pts = [self.world_location(o) for o in oids]
        return tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))

    def rotate(self, oids: Sequence[str], euler_delta_deg, pivot: str = "median", active_id: str | None = None,
               merge_key: str | None = None) -> None:
        """Rotate by a world-space Euler XYZ delta about the chosen pivot."""
        if pivot not in PIVOTS:
            raise SceneError(f"unknown pivot {pivot}")
        self._require_unlocked(oids)
        roots = self._roots(oids)
        if not roots:
            return
        r = math3d.euler_xyz_to_mat3(euler_delta_deg)
        rot4 = math3d.identity()
        for i in range(3):
            for j in range(3):
                rot4[i][j] = r[i][j]
        patches = []
        center = self._pivot_point(roots, pivot, active_id)
        for oid in roots:
            w = self.doc.world_matrix(oid)
            c = self.world_location(oid) if pivot == "individual" else center
            m = math3d.mat_mul(math3d.translation(c), math3d.mat_mul(rot4, math3d.mat_mul(math3d.translation([-v for v in c]), w)))
            patches.append(self.set_world_matrix_patch(oid, m))
        self._exec("Rotate", patches, merge_key)

    def scale(self, oids: Sequence[str], factor, pivot: str = "median", active_id: str | None = None,
              merge_key: str | None = None) -> None:
        if pivot not in PIVOTS:
            raise SceneError(f"unknown pivot {pivot}")
        if isinstance(factor, (int, float)):
            factor = (factor, factor, factor)
        if any(abs(f) < 1e-9 for f in factor):
            raise SceneError("scale factor must not be zero")
        self._require_unlocked(oids)
        roots = self._roots(oids)
        if not roots:
            return
        center = self._pivot_point(roots, pivot, active_id)
        patches = []
        for oid in roots:
            o = self.doc.obj(oid)
            c = self.world_location(oid) if pivot == "individual" else center
            wl = self.world_location(oid)
            new_world_loc = [c[i] + (wl[i] - c[i]) * factor[i] for i in range(3)]
            inv = math3d.inverse(self._parent_world(oid))
            new_loc = list(math3d.transform_point(inv, new_world_loc))
            new_scale = [s * f for s, f in zip(o.transform.scale, factor)]
            patches.append(self._mutated("objects", oid, lambda d, nl=new_loc, ns=new_scale: d["transform"].update(location=nl, scale=ns)))
        self._exec("Scale", patches, merge_key)

    def reset_transform(self, oids: Sequence[str], location=True, rotation=True, scale=True) -> None:
        self._require_unlocked(oids)

        def fn(d):
            if location:
                d["transform"]["location"] = [0.0, 0.0, 0.0]
            if rotation:
                d["transform"]["rotation"] = [0.0, 0.0, 0.0]
            if scale:
                d["transform"]["scale"] = [1.0, 1.0, 1.0]
        self._exec("Reset transform", [self._mutated("objects", oid, fn) for oid in oids])

    # ================================================================ parenting
    def set_parent(self, child_ids: Sequence[str], parent_id: str | None, keep_transform: bool = True) -> None:
        if parent_id is not None and parent_id not in self.doc.objects:
            raise SceneError(f"parent {parent_id} does not exist")
        patches = []
        for cid in child_ids:
            if self.doc.would_create_cycle(cid, parent_id):
                raise SceneError(f"cannot parent '{self.doc.obj(cid).name}' to "
                                 f"'{self.doc.obj(parent_id).name}': it would create a cycle")
            o = self.doc.obj(cid)
            if o.parent_id == parent_id:
                continue
            if keep_transform:
                world = self.doc.world_matrix(cid)
                pw = math3d.identity() if parent_id is None else self.doc.world_matrix(parent_id)
                local = math3d.mat_mul(math3d.inverse(pw), world)
                if math3d.shear_error(local) > 1e-5:
                    raise SceneError(f"cannot keep the world transform of '{o.name}': the parent's non-uniform "
                                     "scale would shear it. Apply uniform scale to the parent first or parent without "
                                     "keeping the transform.")
                t = Transform.from_matrix(local)
                newt = {"location": t.location, "rotation": t.rotation, "scale": t.scale}
            else:
                newt = None

            def fn(d, nt=newt):
                d["parent_id"] = parent_id
                if nt is not None:
                    d["transform"] = nt
            patches.append(self._mutated("objects", cid, fn))
        label = "Clear parent" if parent_id is None else f"Parent to {self.doc.obj(parent_id).name}"
        self._exec(label, patches)

    # ================================================================ collections
    def add_collection(self, name: str = "Collection") -> str:
        cid = self.ids.new("collection")
        d = {"id": cid, "name": self.doc.unique_name(name, "collections"), "visible": True, "render_visible": True}
        self._exec(f"Add collection {d['name']}", [Patch("collections", cid, None, d)])
        return cid

    def delete_collection(self, cid: str) -> None:
        if cid not in self.doc.collections:
            raise SceneError(f"collection {cid} does not exist")
        patches = [self._mutated("objects", o.id, lambda d: d.__setitem__("collection_ids", [c for c in d["collection_ids"] if c != cid]))
                   for o in self.doc.objects.values() if cid in o.collection_ids]
        patches.append(Patch("collections", cid, self.doc.get_dict("collections", cid), None))
        self._exec("Delete collection", patches)

    def set_collection_membership(self, oids: Sequence[str], cid: str, mode: str = "move") -> None:
        """mode: move (only this collection), link (add), unlink (remove)."""
        if cid not in self.doc.collections:
            raise SceneError(f"collection {cid} does not exist")

        def fn(d):
            cur = d["collection_ids"]
            if mode == "move":
                d["collection_ids"] = [cid]
            elif mode == "link":
                if cid not in cur:
                    cur.append(cid)
            elif mode == "unlink":
                d["collection_ids"] = [c for c in cur if c != cid]
            else:
                raise SceneError(f"unknown membership mode {mode}")
        self._exec(f"{mode.title()} to collection", [self._mutated("objects", oid, fn) for oid in oids])

    def set_collection_flag(self, cid: str, flag: str, value: bool) -> None:
        if flag not in ("visible", "render_visible"):
            raise SceneError(f"unknown collection flag {flag}")
        self._exec("Collection visibility", [self._mutated("collections", cid, lambda d: d.__setitem__(flag, bool(value)))])

    # ================================================================ geometry / modifiers
    def _mesh_obj(self, oid):
        o = self.doc.obj(oid)
        if o.type != "mesh":
            raise SceneError(f"'{o.name}' is not a mesh object")
        return o

    def set_primitive_params(self, oid: str, merge_key=None, **params) -> None:
        o = self._mesh_obj(oid)
        self._require_unlocked([oid])
        src = o.mesh.source
        if src["kind"] != "primitive":
            raise SceneError(f"'{o.name}' is not a parametric primitive")
        try:
            newp = validate_primitive(src["primitive"], {**src["params"], **params})
        except GeometryError as e:
            raise SceneError(str(e)) from e
        self._exec("Edit primitive", [self._mutated("objects", oid, lambda d: d["mesh"]["source"].__setitem__("params", newp))], merge_key)

    def set_shading(self, oids: Sequence[str], mode: str, angle_deg: float | None = None) -> None:
        if mode not in SHADING_MODES:
            raise SceneError(f"unknown shading mode {mode}")
        patches = []
        for oid in oids:
            self._mesh_obj(oid)

            def fn(d):
                d["mesh"]["shading"] = mode
                if angle_deg is not None:
                    d["mesh"]["auto_smooth_angle_deg"] = float(angle_deg)
            patches.append(self._mutated("objects", oid, fn))
        self._exec(f"Shade {mode}", patches)

    def _boolean_dependencies(self, oid: str, seen=None) -> set:
        seen = set() if seen is None else seen
        o = self.doc.objects.get(oid)
        if not o or not o.mesh:
            return seen
        for m in o.mesh.modifiers:
            op = m.params.get("operand_id") if m.type == "boolean" else None
            if op and op not in seen:
                seen.add(op)
                self._boolean_dependencies(op, seen)
        return seen

    def _check_boolean_operand(self, oid: str, operand: str | None):
        if operand is None:
            return
        if operand == oid:
            raise SceneError("a boolean modifier cannot use its own object as the operand")
        op = self.doc.objects.get(operand)
        if op is None or op.type != "mesh":
            raise SceneError("the boolean operand must be an existing mesh object")
        if oid in self._boolean_dependencies(operand):
            raise SceneError("this boolean would create a dependency cycle")

    def add_modifier(self, oid: str, mtype: str, index: int | None = None, **params) -> str:
        o = self._mesh_obj(oid)
        self._require_unlocked([oid])
        if mtype not in MODIFIER_SPECS:
            raise SceneError(f"unknown modifier {mtype!r}")
        try:
            p = validate_params(MODIFIER_SPECS[mtype], params, context=mtype)
        except ParamError as e:
            raise SceneError(str(e)) from e
        if mtype == "boolean":
            self._check_boolean_operand(oid, p["operand_id"])
        mid = self.ids.new("modifier")
        names = {m.name for m in o.mesh.modifiers}
        name = mtype.title()
        i = 1
        while name in names:
            i += 1
            name = f"{mtype.title()} {i}"
        md = {"id": mid, "type": mtype, "name": name, "enabled": True, "show_in_viewport": True, "params": p}
        patches = [self._mutated("objects", oid, lambda d: d["mesh"]["modifiers"].insert(
            len(d["mesh"]["modifiers"]) if index is None else index, md))]
        if mtype == "boolean" and p["operand_id"] and p["hide_operand"]:
            patches.append(self._mutated("objects", p["operand_id"], lambda d: d.__setitem__("render_visible", False)))
        self._exec(f"Add {name} modifier", patches)
        return mid

    def _modifier_index(self, oid: str, mid: str) -> int:
        for i, m in enumerate(self._mesh_obj(oid).mesh.modifiers):
            if m.id == mid:
                return i
        raise SceneError(f"modifier {mid} not found on '{self.doc.obj(oid).name}'")

    def set_modifier(self, oid: str, mid: str, merge_key=None, enabled: bool | None = None,
                     show_in_viewport: bool | None = None, name: str | None = None, **params) -> None:
        self._require_unlocked([oid])
        i = self._modifier_index(oid, mid)
        m = self.doc.obj(oid).mesh.modifiers[i]
        try:
            newp = validate_params(MODIFIER_SPECS[m.type], {**m.params, **params}, context=m.type)
        except ParamError as e:
            raise SceneError(str(e)) from e
        if m.type == "boolean":
            self._check_boolean_operand(oid, newp["operand_id"])

        def fn(d):
            md = d["mesh"]["modifiers"][i]
            md["params"] = newp
            if enabled is not None:
                md["enabled"] = bool(enabled)
            if show_in_viewport is not None:
                md["show_in_viewport"] = bool(show_in_viewport)
            if name:
                md["name"] = name
        self._exec(f"Edit {m.name}", [self._mutated("objects", oid, fn)], merge_key)

    def move_modifier(self, oid: str, mid: str, new_index: int) -> None:
        i = self._modifier_index(oid, mid)
        n = len(self.doc.obj(oid).mesh.modifiers)
        if not 0 <= new_index < n:
            raise SceneError(f"modifier index {new_index} out of range")

        def fn(d):
            mods = d["mesh"]["modifiers"]
            mods.insert(new_index, mods.pop(i))
        self._exec("Reorder modifiers", [self._mutated("objects", oid, fn)])

    def remove_modifier(self, oid: str, mid: str) -> None:
        self._require_unlocked([oid])
        i = self._modifier_index(oid, mid)
        self._exec("Remove modifier", [self._mutated("objects", oid, lambda d: d["mesh"]["modifiers"].pop(i))])

    def apply_modifier(self, oid: str, mid: str, evaluated_blob: dict) -> None:
        """Bake the first modifier into mesh data. ``evaluated_blob`` is the
        engine's evaluation of base geometry + that modifier; obtaining it is
        the caller's job (``EngineSession.apply_modifier``). Nothing changes if
        the prerequisites fail."""
        self._require_unlocked([oid])
        i = self._modifier_index(oid, mid)
        if i != 0:
            raise SceneError("only the first modifier in the stack can be applied; move it to the top first")
        if not evaluated_blob or evaluated_blob.get("vertex_count", 0) == 0 or evaluated_blob.get("face_count", 0) == 0:
            raise SceneError("applying this modifier would leave no geometry; nothing was changed")
        patches, mesh_id = self._mesh_blob_patch(evaluated_blob)

        def fn(d):
            d["mesh"]["source"] = {"kind": "mesh", "mesh_id": mesh_id}
            d["mesh"]["modifiers"].pop(0)
        patches.append(self._mutated("objects", oid, fn))
        self._exec("Apply modifier", patches)

    # ================================================================ materials
    def create_material(self, name: str = "Material", preset: str | None = None, **values) -> str:
        base = material_preset(preset) if preset else {}
        try:
            vals = validate_params(MATERIAL_SPEC, {**base, **values}, context="material")
        except ParamError as e:
            raise SceneError(str(e)) from e
        mid = self.ids.new("material")
        existing = self.doc.materials.get(mid)   # deterministic ids (procedural regeneration)
        d = {"id": mid, "name": existing.name if existing else self.doc.unique_name(name, "materials"), **vals}
        self._exec(f"New material {d['name']}", [Patch("materials", mid, self.doc.get_dict("materials", mid), d)])
        return mid

    def set_material(self, mid: str, merge_key: str | None = None, **values) -> None:
        if mid not in self.doc.materials:
            raise SceneError(f"material {mid} does not exist")
        for slot in TEXTURE_SLOTS:
            if values.get(slot) and values[slot] not in self.doc.assets:
                raise SceneError(f"texture asset {values[slot]} is not in the project")
        try:
            vals = validate_params(MATERIAL_SPEC, {**self.doc.materials[mid].values, **values}, context="material")
        except ParamError as e:
            raise SceneError(str(e)) from e
        self._exec("Edit material", [self._mutated("materials", mid, lambda d: d.update(vals))], merge_key)

    def assign_material(self, oids: Sequence[str], mid: str | None, slot: int = 0) -> None:
        if mid is not None and mid not in self.doc.materials:
            raise SceneError(f"material {mid} does not exist")
        patches = []
        for oid in oids:
            self._mesh_obj(oid)

            def fn(d):
                slots = d["mesh"]["material_slots"]
                while len(slots) <= slot:
                    slots.append(None)
                slots[slot] = mid
            patches.append(self._mutated("objects", oid, fn))
        name = self.doc.materials[mid].name if mid else "none"
        self._exec(f"Assign material {name}", patches)

    def delete_material(self, mid: str) -> None:
        if mid not in self.doc.materials:
            raise SceneError(f"material {mid} does not exist")
        patches = []
        for o in self.doc.objects.values():
            if o.mesh and mid in o.mesh.material_slots:
                patches.append(self._mutated("objects", o.id, lambda d: d["mesh"].__setitem__(
                    "material_slots", [None if s == mid else s for s in d["mesh"]["material_slots"]])))
        for t in self.doc.tracks.values():
            if t.target_id == mid:
                patches.append(Patch("tracks", t.id, entity_to_dict(t), None))
        patches.append(Patch("materials", mid, self.doc.get_dict("materials", mid), None))
        self._exec("Delete material", patches)

    # ================================================================ assets
    def add_asset(self, asset: Asset) -> str:
        if not is_valid_id(asset.id, "asset"):
            asset.id = self.ids.new("asset")
        self._exec(f"Add asset {asset.name}", [Patch("assets", asset.id, None, entity_to_dict(asset))])
        return asset.id

    def relink_asset(self, aid: str, path: str, sha256: str, size_bytes: int, info: dict) -> None:
        def fn(d):
            d.update(path=path, sha256=sha256, size_bytes=size_bytes, info=info)
        self._exec("Relink asset", [self._mutated("assets", aid, fn)])

    def remove_asset(self, aid: str) -> None:
        patches = []
        for m in self.doc.materials.values():
            slots = [s for s in TEXTURE_SLOTS if m.values.get(s) == aid]
            if slots:
                patches.append(self._mutated("materials", m.id, lambda d, ss=slots: [d.__setitem__(s, None) for s in ss]))
        if self.doc.world["environment_asset_id"] == aid:
            patches.append(self._mutated("settings", "world", lambda w: w.update(environment_asset_id=None, mode="color")))
        patches.append(Patch("assets", aid, self.doc.get_dict("assets", aid), None))
        self._exec("Remove asset", patches)

    # ================================================================ lights / world
    def set_light(self, oid: str, merge_key=None, **values) -> None:
        o = self.doc.obj(oid)
        if o.type != "light":
            raise SceneError(f"'{o.name}' is not a light")
        try:
            vals = validate_params(LIGHT_SPEC, {**o.light, **values}, context="light")
        except ParamError as e:
            raise SceneError(str(e)) from e
        self._exec("Edit light", [self._mutated("objects", oid, lambda d: d.__setitem__("light", vals))], merge_key)

    def add_three_point_lighting(self, target_id: str | None = None, center=None, size: float | None = None,
                                 collection_id: str | None = None) -> list[str]:
        if target_id is not None:
            center = self.world_location(target_id)
        center = tuple(center or (0.0, 0.0, 0.0))
        size = float(size or 1.0)
        patches, ids = [], []
        for name, values, loc, rot in three_point_lights(center, size):
            d = self._new_object_dict("light", name, loc, rot, None, collection_id)
            d["name"] = self.doc.unique_name(name)
            d["light"] = validate_params(LIGHT_SPEC, values, context="light")
            patches.append(Patch("objects", d["id"], None, d))
            ids.append(d["id"])
        self._exec("Three-point lighting", patches)
        return ids

    def set_world(self, merge_key=None, **values) -> None:
        if values.get("environment_asset_id") and values["environment_asset_id"] not in self.doc.assets:
            raise SceneError("environment image is not in the project")
        try:
            vals = validate_params(SETTINGS_SPECS["world"], {**self.doc.world, **values}, context="world")
        except ParamError as e:
            raise SceneError(str(e)) from e
        self._exec("Edit world", [self._mutated("settings", "world", lambda d: d.update(vals))], merge_key)

    # ================================================================ cameras
    def _camera(self, oid):
        o = self.doc.obj(oid)
        if o.type != "camera":
            raise SceneError(f"'{o.name}' is not a camera")
        return o

    def set_camera(self, oid: str, merge_key=None, **values) -> None:
        o = self._camera(oid)
        dof = values.pop("dof", None)
        guides = values.pop("guides", None)
        try:
            cam = validate_params(CAMERA_SPEC, {**o.camera, **values}, context="camera")
            cam["dof"] = validate_params(DOF_SPEC, {**o.camera["dof"], **(dof or {})}, context="camera.dof")
            cam["guides"] = validate_params(GUIDES_SPEC, {**o.camera["guides"], **(guides or {})}, context="camera.guides")
        except ParamError as e:
            raise SceneError(str(e)) from e
        if cam["clip_end"] <= cam["clip_start"]:
            raise SceneError("clip end must be greater than clip start")
        if cam["dof"]["focus_object_id"] and cam["dof"]["focus_object_id"] not in self.doc.objects:
            raise SceneError("focus object does not exist")
        self._exec("Edit camera", [self._mutated("objects", oid, lambda d: d.__setitem__("camera", cam))], merge_key)

    def set_active_camera(self, oid: str | None) -> None:
        if oid is not None:
            self._camera(oid)
        self._exec("Set active camera", [self._mutated("settings", "scene", lambda s: s.__setitem__("active_camera_id", oid))])

    def look_at(self, oid: str, target_id: str | None = None, point=None) -> None:
        """Rotate a camera or light so its −Z axis points at the target."""
        self._require_unlocked([oid])
        if target_id is not None:
            if target_id == oid:
                raise SceneError("an object cannot look at itself")
            point = self.world_location(target_id)
        if point is None:
            raise SceneError("look-at needs a target object or point")
        eye = self.world_location(oid)
        if math3d.length(math3d.sub(point, eye)) < 1e-6:
            raise SceneError("the target is at the same position as the camera")
        world_rot = math3d.look_at_rotation(eye, point)
        o = self.doc.obj(oid)
        world = math3d.compose(eye, world_rot, o.transform.scale)
        pw = self._parent_world(oid)
        if o.parent_id is not None:
            # keep own scale, express rotation relative to the parent
            local = math3d.mat_mul(math3d.inverse(pw), world)
            t = Transform.from_matrix(local)
            rot = t.rotation
        else:
            rot = [round(v, 9) for v in world_rot]
        self._exec("Look at", [self._mutated("objects", oid, lambda d: d["transform"].__setitem__("rotation", list(rot)))])

    def align_camera_to_view(self, cam_id: str, view_location, view_rotation, focal_length_mm: float | None = None) -> None:
        self._camera(cam_id)
        self._require_unlocked([cam_id])
        world = math3d.compose(view_location, view_rotation, (1, 1, 1))
        patches = [self.set_world_matrix_patch(cam_id, world)]
        if focal_length_mm is not None:
            fl = float(focal_length_mm)
            patches[0].after["camera"]["focal_length_mm"] = fl
        self._exec("Align camera to view", patches)

    def reset_camera(self, cam_id: str) -> None:
        self._camera(cam_id)
        loc = [0.0, -6.0, 2.0]
        rot = list(math3d.look_at_rotation(loc, (0, 0, 0)))
        defaults = validate_params(CAMERA_SPEC, {})
        defaults["dof"] = validate_params(DOF_SPEC, {})
        defaults["guides"] = validate_params(GUIDES_SPEC, {})

        def fn(d):
            d["transform"] = {"location": loc, "rotation": rot, "scale": [1.0, 1.0, 1.0]}
            d["camera"] = defaults
        self._exec("Reset camera", [self._mutated("objects", cam_id, fn)])

    def save_viewpoint(self, cam_id: str, name: str | None = None) -> str:
        o = self._camera(cam_id)
        vid = self.ids.new("viewpoint")
        d = {"id": vid, "name": name or f"{o.name} view {len(self.doc.viewpoints) + 1}", "camera_id": cam_id,
             "transform": entity_to_dict(o.transform), "focal_length_mm": o.camera["focal_length_mm"]}
        self._exec("Save viewpoint", [Patch("viewpoints", vid, None, d)])
        return vid

    def apply_viewpoint(self, vid: str) -> None:
        vp = self.doc.viewpoints.get(vid)
        if vp is None:
            raise SceneError("viewpoint does not exist")
        self._camera(vp.camera_id)
        self._require_unlocked([vp.camera_id])

        def fn(d):
            d["transform"] = entity_to_dict(vp.transform)
            d["camera"]["focal_length_mm"] = vp.focal_length_mm
        self._exec(f"Apply viewpoint {vp.name}", [self._mutated("objects", vp.camera_id, fn)])

    def delete_viewpoint(self, vid: str) -> None:
        self._exec("Delete viewpoint", [Patch("viewpoints", vid, self.doc.get_dict("viewpoints", vid), None)])

    # ================================================================ animation
    def current_value(self, target_id: str, prop: str):
        if prop not in ANIMATABLE:
            raise SceneError(f"{prop} is not animatable")
        kind = ANIMATABLE[prop][0]
        if kind == "world":
            return copy.deepcopy(self.doc.world[prop.split(".", 1)[1]])
        if kind == "material":
            return copy.deepcopy(self.doc.materials[target_id].values[prop.split(".", 1)[1]])
        node = self.doc.get_dict("objects", target_id)
        if node is None:
            raise SceneError(f"object {target_id} does not exist")
        if kind in ("light", "camera") and node["type"] != kind:
            raise SceneError(f"{prop} needs a {kind}")
        for part in prop.split("."):
            node = node[part]
        return copy.deepcopy(node)

    def insert_keyframe(self, target_id: str, prop: str, frame: int, value=None, interpolation: str = "linear") -> str:
        if isinstance(frame, bool) or not isinstance(frame, int):
            raise SceneError("keyframes must be on integer frames")
        if interpolation not in INTERPOLATIONS:
            raise SceneError(f"unknown interpolation {interpolation}")
        if prop not in ANIMATABLE:
            raise SceneError(f"{prop} is not animatable")
        if value is None:
            value = self.current_value(target_id, prop)
        vkind = "float" if ANIMATABLE[prop][1] == "float" else "vec3"
        key = validate_key({"frame": frame, "value": value, "interpolation": interpolation}, vkind)
        tr = self.doc.find_track(target_id, prop)
        if tr is None:
            tid = self.ids.new("track")
            d = {"id": tid, "target_id": target_id, "property": prop, "keys": [key], "enabled": True}
            patch = Patch("tracks", tid, None, d)
        else:
            tid = tr.id

            def fn(d):
                d["keys"] = sorted([k for k in d["keys"] if k["frame"] != frame] + [key], key=lambda k: k["frame"])
            patch = self._mutated("tracks", tid, fn)
        self._exec(f"Insert keyframe {prop} @ {frame}", [patch])
        return tid

    def insert_transform_keys(self, oid: str, frame: int, channels=("location", "rotation", "scale"),
                              interpolation: str = "linear") -> list[str]:
        self.history.begin_gesture(f"Insert transform keys @ {frame}")
        try:
            return [self.insert_keyframe(oid, f"transform.{c}", frame, interpolation=interpolation) for c in channels]
        finally:
            self.history.end_gesture()

    def delete_keyframes(self, selection: Iterable[tuple[str, int]]) -> None:
        """selection: (track_id, frame) pairs. Tracks left empty are removed."""
        by_track: dict[str, set] = {}
        for tid, f in selection:
            by_track.setdefault(tid, set()).add(f)
        patches = []
        for tid, frames in by_track.items():
            t = self.doc.tracks.get(tid)
            if t is None:
                continue
            remaining = [k for k in entity_to_dict(t)["keys"] if k["frame"] not in frames]
            if remaining:
                patches.append(self._mutated("tracks", tid, lambda d, r=remaining: d.__setitem__("keys", r)))
            else:
                patches.append(Patch("tracks", tid, entity_to_dict(t), None))
        self._exec("Delete keyframes", patches)

    def move_keyframes(self, selection: Iterable[tuple[str, int]], delta: int) -> None:
        """Shift selected keys by ``delta`` frames; a moved key replaces any
        unselected key already on its destination frame."""
        if isinstance(delta, bool) or not isinstance(delta, int):
            raise SceneError("keyframes move by whole frames")
        if delta == 0:
            return
        by_track: dict[str, set] = {}
        for tid, f in selection:
            by_track.setdefault(tid, set()).add(f)
        patches = []
        for tid, frames in by_track.items():
            t = self.doc.tracks.get(tid)
            if t is None:
                continue
            keys = entity_to_dict(t)["keys"]
            moved = [{**k, "frame": k["frame"] + delta} for k in keys if k["frame"] in frames]
            if any(k["frame"] < 0 for k in moved):
                raise SceneError("keyframes cannot move before frame 0")
            dest = {k["frame"] for k in moved}
            kept = [k for k in keys if k["frame"] not in frames and k["frame"] not in dest]
            patches.append(self._mutated("tracks", tid, lambda d, ks=sorted(kept + moved, key=lambda k: k["frame"]): d.__setitem__("keys", ks)))
        self._exec(f"Move keyframes {delta:+d}", patches)

    def set_key_interpolation(self, selection: Iterable[tuple[str, int]], interpolation: str) -> None:
        if interpolation not in INTERPOLATIONS:
            raise SceneError(f"unknown interpolation {interpolation}")
        by_track: dict[str, set] = {}
        for tid, f in selection:
            by_track.setdefault(tid, set()).add(f)
        patches = []
        for tid, frames in by_track.items():
            def fn(d, fr=frames):
                for k in d["keys"]:
                    if k["frame"] in fr:
                        k["interpolation"] = interpolation
            patches.append(self._mutated("tracks", tid, fn))
        self._exec(f"Interpolation {interpolation}", patches)

    def copy_keyframes(self, selection: Iterable[tuple[str, int]]) -> int:
        items = []
        for tid, f in selection:
            t = self.doc.tracks.get(tid)
            if t is None:
                continue
            for k in t.keys:
                if k["frame"] == f:
                    items.append({"target_id": t.target_id, "property": t.property, **copy.deepcopy(k)})
        if items:
            first = min(i["frame"] for i in items)
            for i in items:
                i["offset"] = i["frame"] - first
        self.key_clipboard = items
        return len(items)

    def paste_keyframes(self, frame: int, target_id: str | None = None) -> int:
        """Paste copied keys starting at ``frame``. With ``target_id`` all keys
        go to that entity (properties must be valid for it)."""
        if not self.key_clipboard:
            return 0
        self.history.begin_gesture(f"Paste keyframes @ {frame}")
        try:
            for item in self.key_clipboard:
                self.insert_keyframe(target_id or item["target_id"], item["property"], frame + item["offset"],
                                     value=item["value"], interpolation=item["interpolation"])
        finally:
            self.history.end_gesture()
        return len(self.key_clipboard)

    def set_timeline(self, **values) -> None:
        try:
            vals = validate_params(SETTINGS_SPECS["timeline"], {**self.doc.timeline, **values}, context="timeline")
        except ParamError as e:
            raise SceneError(str(e)) from e
        if vals["frame_end"] < vals["frame_start"]:
            raise SceneError("end frame must not be before the start frame")
        self._exec("Edit timeline", [self._mutated("settings", "timeline", lambda d: d.update(vals))])

    # ================================================================ render settings
    def set_render(self, merge_key=None, **values) -> None:
        try:
            vals = validate_params(SETTINGS_SPECS["render"], {**self.doc.render, **values}, context="render")
        except ParamError as e:
            raise SceneError(str(e)) from e
        self._exec("Edit render settings", [self._mutated("settings", "render", lambda d: d.update(vals))], merge_key)

    # ================================================================ batch patches
    def execute_patches(self, label: str, patches: list[Patch]):
        """Used by procedural generators and importers to apply prepared
        patch sets as one undoable step."""
        return self._exec(label, patches)
