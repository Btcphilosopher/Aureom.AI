# SPDX-License-Identifier: GPL-3.0-or-later
"""Version shims across supported Blender releases (4.2 LTS … 5.x).

Verified against Blender 4.5.17 LTS and 5.2.5 LTS (see docs/ENGINE_SETUP.md).
"""
from __future__ import annotations

import warnings

import bpy

VERSION = tuple(bpy.app.version)


def _enum_ids(rna_owner, prop: str) -> list[str]:
    try:
        return [e.identifier for e in rna_owner.bl_rna.properties[prop].enum_items]
    except Exception:
        return []


def engine_id(name: str) -> str:
    """Map an AUREOM engine name to this Blender's render-engine identifier."""
    if name == "cycles":
        return "CYCLES"
    if name == "workbench":
        return "BLENDER_WORKBENCH"
    if name == "eevee":
        # 4.2–4.5: BLENDER_EEVEE_NEXT; 5.0+: BLENDER_EEVEE
        return "BLENDER_EEVEE_NEXT" if VERSION < (5, 0, 0) else "BLENDER_EEVEE"
    raise ValueError(f"unknown engine {name}")


def boolean_solver(name: str, modifier) -> str:
    ids = _enum_ids(modifier, "solver")
    if name == "exact":
        return "EXACT"
    for candidate in ("FLOAT", "FAST"):          # 5.x renamed FAST → FLOAT
        if candidate in ids:
            return candidate
    return "EXACT"


def ensure_material_nodes(mat):
    if mat.node_tree is None or not getattr(mat, "use_nodes", True):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            mat.use_nodes = True
    return mat.node_tree


def ensure_world_nodes(world):
    if world.node_tree is None or not getattr(world, "use_nodes", True):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            world.use_nodes = True
    return world.node_tree


def socket(node, *names):
    for n in names:
        s = node.inputs.get(n)
        if s is not None:
            return s
    return None


def principled(nt):
    for n in nt.nodes:
        if n.type == "BSDF_PRINCIPLED":
            return n
    return nt.nodes.new("ShaderNodeBsdfPrincipled")


def output_node(nt):
    for n in nt.nodes:
        if n.type == "OUTPUT_MATERIAL":
            return n
    return nt.nodes.new("ShaderNodeOutputMaterial")


def set_colorspace(image, name: str) -> bool:
    """Set an image colour space, accepting OCIO-config naming differences."""
    aliases = {
        "sRGB": ("sRGB", "sRGB EOTF", "Utility - sRGB - Texture"),
        "Non-Color": ("Non-Color", "Raw", "Utility - Raw", "Generic Data"),
        "Linear": ("Linear Rec.709", "Linear", "Linear CIE-XYZ D65"),
    }
    for candidate in aliases.get(name, (name,)):
        try:
            image.colorspace_settings.name = candidate
            return True
        except TypeError:
            continue
    return False


def shade(mesh, mode: str, angle_deg: float):
    import math
    if mode == "flat":
        if hasattr(mesh, "shade_flat"):
            mesh.shade_flat()
        else:
            for p in mesh.polygons:
                p.use_smooth = False
        return
    if hasattr(mesh, "shade_smooth"):
        mesh.shade_smooth()
    else:
        for p in mesh.polygons:
            p.use_smooth = True
    if mode == "auto":
        if hasattr(mesh, "set_sharp_from_angle"):      # 4.1+
            mesh.set_sharp_from_angle(angle=math.radians(angle_deg))
        elif hasattr(mesh, "use_auto_smooth"):          # ≤ 4.0
            mesh.use_auto_smooth = True
            mesh.auto_smooth_angle = math.radians(angle_deg)


def corner_normals(mesh):
    import numpy as np
    n = len(mesh.loops)
    out = np.empty(n * 3, dtype=np.float32)
    if hasattr(mesh, "corner_normals"):                 # 4.1+
        mesh.corner_normals.foreach_get("vector", out)
    else:
        mesh.calc_normals_split()
        mesh.loops.foreach_get("normal", out)
    return out


def set_alpha_blend(mat):
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"
    elif hasattr(mat, "blend_method"):
        mat.blend_method = "BLEND"


def capabilities() -> dict:
    sc = bpy.context.scene
    engines = []
    for name in ("cycles", "eevee", "workbench"):
        try:
            prev = sc.render.engine
            sc.render.engine = engine_id(name)
            sc.render.engine = prev
            engines.append(name)
        except TypeError:
            pass
    denoise = False
    try:
        sc.render.engine = "CYCLES"
        sc.cycles.denoiser = "OPENIMAGEDENOISE"
        denoise = True
    except Exception:
        pass
    views = []
    for v in ("AgX", "Standard", "Filmic", "Khronos PBR Neutral"):
        try:
            sc.view_settings.view_transform = v
            views.append(v)
        except TypeError:
            pass
    sc.view_settings.view_transform = views[0] if views else sc.view_settings.view_transform
    return {
        "render_engines_selectable": engines,
        "denoise_oidn": denoise,
        "view_transforms": views,
        "image_formats": [f for f in ("PNG", "OPEN_EXR", "JPEG") if f in _enum_ids(sc.render.image_settings, "file_format")],
        "import": {"gltf": hasattr(bpy.ops.import_scene, "gltf"), "obj": hasattr(bpy.ops.wm, "obj_import")},
        "export": {"gltf": hasattr(bpy.ops.export_scene, "gltf"), "obj": hasattr(bpy.ops.wm, "obj_export")},
        "autoexec_scripts": bool(bpy.context.preferences.filepaths.use_scripts_auto_execute),
    }
