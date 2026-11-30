# SPDX-License-Identifier: GPL-3.0-or-later
"""Operation handlers executed inside the Blender worker."""
from __future__ import annotations

import json
import math
import os
import platform
import shutil
import sys
import time

import bpy

from ...core import animation
from ..protocol import (E_CANCELLED, E_EXPORT, E_GEOMETRY, E_IMPORT, E_INVALID, E_OUTPUT, E_UNSUPPORTED)
from . import compat, meshio
from .builder import Built, Diagnostics, SceneBuilder


class WorkerError(Exception):
    def __init__(self, code: str, message: str, details=None):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


class Cancelled(Exception):
    pass


BUILDER = SceneBuilder()


# ---------------------------------------------------------------- helpers
def _geometry_diagnostics(b: Built, scene: dict, diag: Diagnostics, only: set | None = None):
    """Report modifier stacks that produce empty geometry and booleans that
    cannot have any effect, naming the responsible modifier."""
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    for oid, o in scene["objects"].items():
        if o["type"] != "mesh" or (only is not None and oid not in only):
            continue
        bo = b.objects.get(oid)
        if bo is None:
            continue
        base_v = len(bo.data.vertices)
        if base_v == 0:
            diag.add("error", E_GEOMETRY, f"{o['name']}: base mesh has no vertices", oid)
            continue
        mods = [m for m in bo.modifiers if m.show_viewport]
        if not mods:
            continue
        ev = bo.evaluated_get(dg)
        me = ev.to_mesh()
        n = len(me.vertices)
        ev.to_mesh_clear()
        if n == 0:
            culprit = None
            states = [m.show_viewport for m in bo.modifiers]
            for k in range(1, len(bo.modifiers) + 1):
                for i, m in enumerate(bo.modifiers):
                    m.show_viewport = states[i] and i < k
                dg.update()
                e2 = bo.evaluated_get(dg)
                m2 = e2.to_mesh()
                empty = len(m2.vertices) == 0
                e2.to_mesh_clear()
                if empty:
                    culprit = bo.modifiers[k - 1]
                    break
            for i, m in enumerate(bo.modifiers):
                m.show_viewport = states[i]
            dg.update()
            name = culprit.name if culprit else "modifier stack"
            hint = ""
            if culprit is not None and culprit.type == "BOOLEAN":
                hint = f" ({culprit.operation.lower()} with the operand removed all geometry)"
            diag.add("error", E_GEOMETRY, f"{o['name']}: '{name}' produced an empty mesh{hint}. The render will "
                     "show nothing for this object; adjust or disable the modifier.", oid)
        for md in o["mesh"]["modifiers"]:
            if md["type"] == "boolean" and md.get("enabled", True):
                op = md["params"].get("operand_id")
                if op and op in b.objects:
                    if not meshio.aabb_overlap(meshio.world_bounds(bo), meshio.world_bounds(b.objects[op])):
                        diag.add("warning", "boolean_no_effect", f"{o['name']}: boolean '{md['name']}' operand does "
                                 "not overlap the object, so it has no effect", oid)
    return dg


def _render_to(path: str):
    """Render the current frame to ``path`` atomically (``.partial`` then rename)."""
    tmp = path + ".partial"
    if os.path.exists(tmp):
        os.remove(tmp)
    bpy.context.scene.render.filepath = tmp
    bpy.ops.render.render(write_still=True)
    if not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
        raise WorkerError(E_OUTPUT, f"Blender did not write the expected output file {tmp}")
    os.replace(tmp, path)


def _operator_error(e: Exception) -> str:
    """Most informative line of a Blender operator failure (the exception
    line of an add-on traceback, not the trailing 'Location:' line)."""
    import re
    lines = [l.strip() for l in str(e).strip().splitlines() if l.strip()]
    for l in reversed(lines):
        if re.match(r"^[A-Za-z_][\w.]*(Error|Exception|Warning)\b:?", l) and not l.startswith("Error: Python"):
            return l[:300]
    for l in lines:
        if not l.startswith(("Location:", "Traceback", "File ", "^")):
            return l[:300]
    return (lines[-1] if lines else str(e))[:300]


def _ext(fmt: str) -> str:
    return {"PNG": "png", "OPEN_EXR": "exr", "JPEG": "jpg"}[fmt]


def _check_engine(engine: str):
    try:
        prev = bpy.context.scene.render.engine
        bpy.context.scene.render.engine = compat.engine_id(engine)
        bpy.context.scene.render.engine = prev
    except TypeError:
        raise WorkerError(E_UNSUPPORTED, f"render engine '{engine}' is not available in this Blender build")


# ---------------------------------------------------------------- operations
def op_hello(ctx, p):
    return {
        "blender_version": list(bpy.app.version),
        "blender_version_string": bpy.app.version_string,
        "python_version": sys.version.split()[0],
        "build_hash": bpy.app.build_hash.decode() if isinstance(bpy.app.build_hash, bytes) else str(bpy.app.build_hash),
        "platform": platform.platform(),
        "background": bool(bpy.app.background),
        "pid": os.getpid(),
        "capabilities": compat.capabilities(),
    }


def op_evaluate_meshes(ctx, p):
    scene = p["scene"]
    b = BUILDER.build(scene, frame=p["frame"])
    ids = {item["id"]: item.get("fingerprint") for item in p["objects"]}
    dg = _geometry_diagnostics(b, scene, b.diagnostics, only=set(ids))
    out = []
    for i, (oid, fp) in enumerate(ids.items()):
        ctx.check_cancel()
        bo = b.objects.get(oid)
        if bo is None or bo.type != "MESH":
            out.append({"id": oid, "fingerprint": fp, "error": "not a mesh object in this snapshot"})
            continue
        data = meshio.triangles(bo, dg)
        data.update({"id": oid, "fingerprint": fp})
        out.append(data)
        ctx.progress((i + 1) / max(1, len(ids)), f"evaluated {scene['objects'][oid]['name']}")
    return {"meshes": out, "diagnostics": list(b.diagnostics)}


def op_render_preview(ctx, p):
    scene = p["scene"]
    _check_engine(p["engine"])
    t0 = time.time()
    b = BUILDER.build(scene, frame=p["frame"])
    _geometry_diagnostics(b, scene, b.diagnostics)
    if bpy.context.scene.camera is None:
        raise WorkerError(E_INVALID, "no active scene camera: add a camera and set it active before previewing")
    BUILDER.apply_render_settings(scene["settings"]["render"], p["engine"], p["samples"], b.diagnostics, "PNG",
                                  percentage=p["percentage"], max_size=p["max_size"])
    os.makedirs(os.path.dirname(p["output_path"]) or ".", exist_ok=True)
    ctx.progress(0.1, "rendering preview")
    _render_to(p["output_path"])
    r = bpy.context.scene.render
    return {"path": p["output_path"], "frame": p["frame"], "engine": p["engine"], "samples": p["samples"],
            "width": int(r.resolution_x * r.resolution_percentage / 100),
            "height": int(r.resolution_y * r.resolution_percentage / 100),
            "seconds": round(time.time() - t0, 3), "diagnostics": list(b.diagnostics)}


def op_render_frames(ctx, p):
    with open(p["scene_path"], "r", encoding="utf-8") as f:
        scene = json.load(f)
    frames = p["frames"]
    if not frames or any(isinstance(fr, bool) or not isinstance(fr, int) for fr in frames):
        raise WorkerError(E_INVALID, "frames must be a non-empty list of integers")
    _check_engine(p["engine"])
    os.makedirs(p["output_dir"], exist_ok=True)
    b = BUILDER.build(scene, frame=frames[0])
    _geometry_diagnostics(b, scene, b.diagnostics)
    if bpy.context.scene.camera is None:
        raise WorkerError(E_INVALID, "no active scene camera: set the render camera before rendering")
    BUILDER.apply_render_settings(scene["settings"]["render"], p["engine"], p["samples"], b.diagnostics, p["format"])
    done = []
    for i, fr in enumerate(frames):
        ctx.check_cancel()
        path = os.path.join(p["output_dir"], f"{p['file_stem']}{fr:0{p['digits']}d}.{_ext(p['format'])}")
        if p["skip_existing"] and os.path.isfile(path) and os.path.getsize(path) > 0:
            done.append({"frame": fr, "path": path, "skipped": True})
            ctx.progress((i + 1) / len(frames), f"frame {fr} already rendered", {"frame": fr, "path": path, "skipped": True})
            continue
        t0 = time.time()
        BUILDER.apply_animation(b, scene, fr)
        _render_to(path)
        done.append({"frame": fr, "path": path, "seconds": round(time.time() - t0, 3)})
        ctx.progress((i + 1) / len(frames), f"rendered frame {fr}", {"frame": fr, "path": path,
                                                                     "seconds": round(time.time() - t0, 3)})
    return {"frames": done, "diagnostics": list(b.diagnostics)}


def op_apply_modifier(ctx, p):
    scene = p["scene"]
    oid, mid = p["object_id"], p["modifier_id"]
    o = scene["objects"].get(oid)
    if o is None or o["type"] != "mesh":
        raise WorkerError(E_INVALID, "object is not a mesh in this snapshot")
    mods = o["mesh"]["modifiers"]
    if not mods or mods[0]["id"] != mid:
        raise WorkerError(E_INVALID, "only the first modifier in the stack can be applied")
    b = BUILDER.build(scene)
    bo = b.objects[oid]
    for i, m in enumerate(bo.modifiers):
        m.show_viewport = i == 0
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    blob = meshio.polygon_blob(bo, dg)
    if blob["vertex_count"] == 0 or blob["face_count"] == 0:
        raise WorkerError(E_GEOMETRY, f"applying '{mods[0]['name']}' produces an empty mesh; the object was left unchanged")
    return {"blob": blob, "vertex_count": blob["vertex_count"], "face_count": blob["face_count"]}


def _principled_values(mat, texture_dir: str, diag: Diagnostics, used_names: set):
    """Translate an imported material into AUREOM PBR values (best effort)."""
    vals, textures, unsupported = {}, {}, set()
    nt = mat.node_tree if mat.use_nodes else None
    if nt is None:
        vals["base_color"] = list(mat.diffuse_color[:3])
        return vals, textures
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    known = {"BSDF_PRINCIPLED", "OUTPUT_MATERIAL", "TEX_IMAGE", "NORMAL_MAP", "SEPARATE_COLOR", "SEPRGB",
             "TEX_COORD", "MAPPING", "UVMAP", "MIX", "MIX_RGB", "VECT_MATH", "MATH", "SEPARATE_XYZ"}
    for n in nt.nodes:
        if n.type not in known:
            unsupported.add(n.type)
    if bsdf is None:
        diag.add("warning", "material_approximated", f"material '{mat.name}' has no Principled BSDF; using its "
                 "viewport colour only")
        vals["base_color"] = list(mat.diffuse_color[:3])
        return vals, textures

    def image_from(sock, depth=0):
        if not sock.is_linked or depth > 4:
            return None
        node = sock.links[0].from_node
        if node.type == "TEX_IMAGE" and node.image is not None:
            return node.image
        for inp in node.inputs:
            if inp.is_linked:
                img = image_from(inp, depth + 1)
                if img is not None:
                    return img
        return None

    def export_image(img):
        base = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in os.path.splitext(img.name)[0])[:60] or "texture"
        if img.packed_file is not None:
            ext = {"PNG": ".png", "JPEG": ".jpg"}.get(img.file_format, ".png")
            name = base + ext
            k = 1
            while name in used_names:
                k += 1
                name = f"{base}_{k}{ext}"
            used_names.add(name)
            dest = os.path.join(texture_dir, name)
            with open(dest, "wb") as fh:
                fh.write(img.packed_file.data)
            return {"path": dest, "embedded": True}
        src = bpy.path.abspath(img.filepath_raw or img.filepath)
        return {"path": src, "embedded": False, "exists": os.path.isfile(src)}

    for key, names in (("base_color", ("Base Color",)), ("metallic", ("Metallic",)), ("roughness", ("Roughness",)),
                       ("transmission", ("Transmission Weight", "Transmission")), ("ior", ("IOR",)),
                       ("alpha", ("Alpha",)), ("emission_color", ("Emission Color", "Emission")),
                       ("emission_strength", ("Emission Strength",))):
        s = compat.socket(bsdf, *names)
        if s is None:
            continue
        v = s.default_value
        vals[key] = list(v)[:3] if hasattr(v, "__len__") else float(v)
        img = image_from(s)
        if img is not None:
            slot = {"base_color": "base_color_texture", "metallic": "metallic_texture", "roughness": "roughness_texture",
                    "emission_color": "emission_texture"}.get(key)
            if slot:
                textures[slot] = export_image(img)
            else:
                diag.add("warning", "texture_dropped", f"material '{mat.name}': texture on {key} is not supported and was dropped")
    ns = compat.socket(bsdf, "Normal")
    if ns is not None:
        img = image_from(ns)
        if img is not None:
            textures["normal_texture"] = export_image(img)
    if unsupported:
        diag.add("warning", "material_approximated", f"material '{mat.name}' uses node types {sorted(unsupported)} "
                 "that AUREOM materials do not represent; the result is an approximation")
    for k in ("base_color", "emission_color"):
        if k in vals:
            vals[k] = [max(0.0, float(c)) for c in vals[k]]
    for k in ("metallic", "roughness", "transmission", "alpha"):
        if k in vals:
            vals[k] = min(1.0, max(0.0, vals[k]))
    if "ior" in vals:
        vals["ior"] = min(4.0, max(1.0, vals["ior"]))
    return vals, textures


def op_inspect_import(ctx, p):
    path, fmt = p["path"], p["format"]
    if not os.path.isfile(path):
        raise WorkerError(E_IMPORT, f"file not found: {path}")
    BUILDER.clear()
    os.makedirs(p["texture_dir"], exist_ok=True)
    diag = Diagnostics()
    before = set(bpy.data.objects)
    before_actions = set(bpy.data.actions)
    try:
        if fmt in ("gltf", "glb"):
            kwargs = {"filepath": path, "import_pack_images": True, "merge_vertices": False}
            props = bpy.ops.import_scene.gltf.get_rna_type().properties.keys()
            if "import_scene_extras" in props:
                kwargs["import_scene_extras"] = False      # do not import arbitrary custom data
            res = bpy.ops.import_scene.gltf(**kwargs)
        else:
            res = bpy.ops.wm.obj_import(filepath=path, forward_axis="NEGATIVE_Z", up_axis="Y")
    except RuntimeError as e:
        raise WorkerError(E_IMPORT, f"the {fmt.upper()} importer rejected the file: {_operator_error(e)}",
                          {"importer_message": str(e)[-4000:]})
    if "FINISHED" not in res:
        raise WorkerError(E_IMPORT, f"the {fmt.upper()} importer did not finish ({sorted(res)})")
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    other = {}
    for o in new:
        if o.type != "MESH":
            other[o.type] = other.get(o.type, 0) + 1
    if not meshes:
        raise WorkerError(E_IMPORT, "the file contains no mesh geometry", {"object_types": other})
    total_v = sum(len(o.data.vertices) for o in meshes)
    if total_v > p["max_vertices"]:
        raise WorkerError(E_IMPORT, f"the file has {total_v:,} vertices, above the import limit of "
                          f"{p['max_vertices']:,}", {"vertices": total_v})
    for t, n in sorted(other.items()):
        if t == "EMPTY":
            diag.add("info", "hierarchy_flattened", f"{n} empty/group node(s): hierarchy was flattened into world transforms")
        elif t in ("CAMERA", "LIGHT"):
            diag.add("warning", "ignored_objects", f"{n} {t.lower()} object(s) in the file were not imported")
        elif t == "ARMATURE":
            diag.add("warning", "ignored_rig", f"{n} armature(s): skinning/rigs are not supported; meshes are in bind pose")
        else:
            diag.add("warning", "ignored_objects", f"{n} {t.lower()} object(s) are not supported and were skipped")
    actions = [a for a in bpy.data.actions if a not in before_actions]
    if actions:
        diag.add("warning", "animation_ignored", f"{len(actions)} animation(s) in the file were not imported; "
                 "animate in AUREOM's timeline instead")
    if any(o.data.shape_keys for o in meshes):
        diag.add("warning", "morph_ignored", "morph targets / shape keys are not supported; the basis shape is used")
    dg = bpy.context.evaluated_depsgraph_get()
    used_names: set = set()
    mat_out, mat_index = [], {}
    out = []
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    for o in meshes:
        # strip modifiers that importers may add (e.g. glTF weighted normals) so data is raw
        blob = meshio.polygon_blob(o, dg)
        loc, quat, sc = o.matrix_world.decompose()
        eul = quat.to_euler("XYZ")
        wb = meshio.world_bounds(o)
        for i in range(3):
            lo[i] = min(lo[i], wb[0][i])
            hi[i] = max(hi[i], wb[1][i])
        slots = []
        for ms in o.material_slots:
            m = ms.material
            if m is None:
                slots.append(None)
                continue
            if m.name not in mat_index:
                vals, tex = _principled_values(m, p["texture_dir"], diag, used_names)
                mat_index[m.name] = len(mat_out)
                mat_out.append({"name": m.name, "values": vals, "textures": tex})
            slots.append(mat_index[m.name])
        out.append({"name": o.name, "blob": blob, "location": list(loc), "rotation": [math.degrees(a) for a in eul],
                    "scale": list(sc), "material_slots": slots or [None], "vertex_count": blob["vertex_count"],
                    "face_count": blob["face_count"]})
    size = [hi[i] - lo[i] for i in range(3)]
    units = {"declared": "metres (glTF 2.0 specification)" if fmt != "obj" else "none declared by OBJ; assumed metres",
             "orientation": "glTF +Y up converted to +Z up" if fmt != "obj" else "OBJ read as +Y up, −Z forward; converted to +Z up",
             "bounds_min": lo, "bounds_max": hi, "size": size}
    biggest = max(size)
    if biggest > 100:
        diag.add("warning", "scale_suspect", f"model is {biggest:.1f} m across — it may be authored in centimetres "
                 "or millimetres (try scale 0.01 or 0.001)")
    elif 0 < biggest < 0.01:
        diag.add("warning", "scale_suspect", f"model is only {biggest * 1000:.2f} mm across — it may need scaling up")
    return {"meshes": out, "materials": mat_out, "diagnostics": list(diag), "units": units,
            "counts": {"meshes": len(meshes), "vertices": total_v, "materials": len(mat_out), "other": other}}


def _bake_animation(b: Built, scene: dict):
    tracks = scene.get("tracks", {})
    if not tracks:
        return 0
    tl = scene["settings"]["timeline"]
    targets = {t["target_id"] for t in tracks.values() if t["property"].startswith("transform.")}
    for fr in range(tl["frame_start"], tl["frame_end"] + 1):
        BUILDER.apply_animation(b, scene, fr)
        for oid in targets:
            bo = b.objects.get(oid)
            if bo is None:
                continue
            for path in ("location", "rotation_euler", "scale"):
                bo.keyframe_insert(data_path=path, frame=fr)
    for oid in targets:
        bo = b.objects.get(oid)
        if bo is not None and bo.animation_data and bo.animation_data.action:
            act = bo.animation_data.action
            fcurves = getattr(act, "fcurves", None)
            if fcurves is None:
                continue
            for fc in fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
    BUILDER.apply_animation(b, scene, tl["frame_start"])
    return len(targets)


EXPORT_NOTES = {
    "glb": ["Materials export as glTF PBR metallic-roughness; transmission and emission strength use the "
            "KHR_materials_transmission / KHR_materials_emissive_strength extensions where the reader supports them.",
            "Modifiers are applied (baked) into the exported meshes; modifier parameters are not preserved.",
            "Transform animation is baked to per-frame linear samples; material and light animation is not exported.",
            "Lights use glTF KHR_lights_punctual; area lights are not part of that extension and are approximated or skipped.",
            "Appearance will not be identical in other renderers."],
    "obj": ["OBJ stores geometry and basic MTL materials only; lights, cameras and animation are not exported.",
            "PBR values are written through the MTL PBR extension; many readers ignore it.",
            "Modifiers are applied (baked); the file is written +Y up, −Z forward.",
            "Appearance will not be identical in other applications."],
}
EXPORT_NOTES["gltf"] = EXPORT_NOTES["glb"]


def op_export_scene(ctx, p):
    scene = p["scene"]
    tl = scene["settings"]["timeline"]
    b = BUILDER.build(scene, frame=tl["frame_start"])
    baked = _bake_animation(b, scene) if p["bake_animation"] and p["format"] != "obj" else 0
    subset = set(p["object_ids"]) if p["object_ids"] else None
    for oid, bo in b.objects.items():
        o = scene["objects"][oid]
        bo.select_set((subset is None or oid in subset) and o.get("render_visible", True))
    if not any(bo.select_get() for bo in b.objects.values()):
        raise WorkerError(E_EXPORT, "nothing to export: the selection contains no render-visible objects")
    path = p["path"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    try:
        if p["format"] in ("glb", "gltf"):
            bpy.ops.export_scene.gltf(filepath=path, export_format="GLB" if p["format"] == "glb" else "GLTF_SEPARATE",
                                      use_selection=True, export_apply=True, export_cameras=True, export_lights=True,
                                      export_animations=bool(baked), export_yup=True)
        else:
            bpy.ops.wm.obj_export(filepath=path, export_selected_objects=True, apply_modifiers=True, export_materials=True,
                                  export_pbr_extensions=True, forward_axis="NEGATIVE_Z", up_axis="Y", path_mode="COPY")
    except RuntimeError as e:
        raise WorkerError(E_EXPORT, f"exporter failed: {str(e).strip()[:500]}")
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        raise WorkerError(E_EXPORT, "exporter reported success but wrote no file")
    return {"path": path, "size_bytes": os.path.getsize(path), "objects": sum(1 for bo in b.objects.values() if bo.select_get()),
            "animated_objects": baked, "notes": EXPORT_NOTES[p["format"]], "diagnostics": list(b.diagnostics)}


def op_save_native(ctx, p):
    scene = p["scene"]
    tl = scene["settings"]["timeline"]
    b = BUILDER.build(scene, frame=tl["frame_start"])
    _bake_animation(b, scene)
    BUILDER.apply_render_settings(scene["settings"]["render"], scene["settings"]["render"]["final_engine"],
                                  scene["settings"]["render"]["final_samples"], b.diagnostics,
                                  scene["settings"]["render"]["still_format"])
    path = p["path"]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".partial.blend"
    bpy.ops.wm.save_as_mainfile(filepath=tmp, copy=True, compress=True)
    os.replace(tmp, path)
    return {"path": path, "size_bytes": os.path.getsize(path), "diagnostics": list(b.diagnostics)}


def op_probe_render(ctx, p):
    _check_engine(p["engine"])
    scene = {"objects": {}, "materials": {}, "collections": {}, "assets": {}, "tracks": {}, "meshes": {},
             "settings": {"world": {"mode": "color", "color": [0.1, 0.1, 0.1], "strength": 1.0, "environment_asset_id": None,
                                    "rotation_deg": 0.0, "visible_to_camera": True},
                          "scene": {"active_camera_id": None},
                          "timeline": {"frame_start": 1, "frame_end": 1, "fps_num": 24, "fps_den": 1, "loop": False}}}
    BUILDER.build(scene)
    sc = bpy.context.scene
    me = bpy.data.meshes.new("probe")
    me.from_pydata([(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)])
    ob = bpy.data.objects.new("probe", me)
    sc.collection.objects.link(ob)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.location = (0, 0, 5)
    sc.collection.objects.link(cam)
    sc.camera = cam
    render = {"resolution_x": 32, "resolution_y": 32, "percentage": 100, "transparent_background": False,
              "denoise": False, "seed": 0, "threads": 0, "view_transform": "Standard", "look": "None", "exposure": 0.0,
              "gamma": 1.0, "png_color_depth": "8", "exr_codec": "ZIP", "exr_color_depth": "16"}
    diag = Diagnostics()
    BUILDER.apply_render_settings(render, p["engine"], 4, diag, "PNG")
    t0 = time.time()
    _render_to(p["output_path"])
    return {"engine": p["engine"], "seconds": round(time.time() - t0, 3)}


def op_debug_sleep(ctx, p):
    end = time.time() + p["seconds"]
    while time.time() < end:
        ctx.check_cancel()
        time.sleep(0.05)
    return {"slept": p["seconds"]}


def op_debug_matrices(ctx, p):
    """World matrices and camera/light data as Blender evaluates them (used by
    tests to prove the document's conventions match the engine's)."""
    b = BUILDER.build(p["scene"], frame=p["frame"])
    bpy.context.view_layer.update()
    out = {}
    for oid, bo in b.objects.items():
        out[oid] = {"matrix_world": [list(row) for row in bo.matrix_world],
                    "lens": bo.data.lens if bo.type == "CAMERA" else None,
                    "energy": bo.data.energy if bo.type == "LIGHT" else None}
    cam = bpy.context.scene.camera
    return {"objects": out, "scene_camera": cam.name if cam else None,
            "fps": [bpy.context.scene.render.fps, bpy.context.scene.render.fps_base]}


def op_debug_crash(ctx, p):
    sys.stderr.flush()
    if p["mode"] == "abort":
        os.abort()
    os._exit(7)


HANDLERS = {
    "hello": op_hello,
    "evaluate_meshes": op_evaluate_meshes,
    "render_preview": op_render_preview,
    "render_frames": op_render_frames,
    "apply_modifier": op_apply_modifier,
    "inspect_import": op_inspect_import,
    "export_scene": op_export_scene,
    "save_native": op_save_native,
    "probe_render": op_probe_render,
    "debug_sleep": op_debug_sleep,
    "debug_crash": op_debug_crash,
    "debug_matrices": op_debug_matrices,
}
