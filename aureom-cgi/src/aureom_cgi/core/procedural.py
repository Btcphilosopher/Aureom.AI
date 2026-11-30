"""Parameterised, reproducible procedural scene-building tools.

Each run is recorded as a ``Generator`` entity holding the tool name, its
validated parameters and the random seed. Identifiers of generated entities are
derived from the generator id, so regenerating with the same parameters and
seed reproduces exactly the same objects (same ids, same transforms). A run
or a regeneration is a single undoable step.

These tools build ordinary document entities through the Editor; there is no
script-execution facility.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from . import math3d
from .editor import Editor
from .ids import IdFactory
from .imageio import read_png, ImageError
from .params import Param, ParamError, validate_params
from .primitives import grid
from .scene import Patch, SceneError, entity_to_dict

TOOLS: dict[str, dict[str, Param]] = {
    "linear_array": {
        "source_id": Param("ref", required=True, label="Source object"),
        "count": Param("int", 5, 2, 500, label="Count"),
        "offset": Param("vec3", [1.2, 0.0, 0.0], label="Offset", unit="m"),
    },
    "circular_array": {
        "source_id": Param("ref", required=True, label="Source object"),
        "count": Param("int", 8, 2, 500, label="Count"),
        "radius": Param("float", 2.0, 0.0, 1e4, label="Radius", unit="m"),
        "center": Param("vec3", [0.0, 0.0, 0.0], label="Centre", unit="m"),
        "rotate_copies": Param("bool", True, label="Rotate copies to face outward"),
    },
    "facade": {
        "bays": Param("int", 6, 1, 64, label="Bays"),
        "floors": Param("int", 5, 1, 64, label="Floors"),
        "bay_width": Param("float", 1.6, 0.3, 20.0, unit="m"),
        "floor_height": Param("float", 1.2, 0.3, 20.0, unit="m"),
        "depth": Param("float", 0.6, 0.05, 50.0, unit="m"),
        "window_ratio": Param("float", 0.6, 0.1, 0.95, label="Window size ratio"),
        "lit_fraction": Param("float", 0.35, 0.0, 1.0, label="Lit window fraction"),
        "origin": Param("vec3", [0.0, 0.0, 0.0], unit="m"),
    },
    "turntable": {
        "target_id": Param("ref", required=True, label="Object to spin"),
        "frame_start": Param("int", 1, 0, 1_000_000),
        "frame_end": Param("int", 96, 1, 1_000_000),
        "revolutions": Param("float", 1.0, -100.0, 100.0),
        "easing": Param("enum", "linear", choices=("linear", "ease_in_out")),
    },
    "terrain": {
        "heightmap_path": Param("str", required=True, label="Height map (PNG)"),
        "size": Param("float", 10.0, 0.1, 1e5, unit="m"),
        "height": Param("float", 1.5, 0.0, 1e4, unit="m"),
        "resolution": Param("int", 64, 2, 512, label="Grid divisions"),
    },
}


def run_tool(editor: Editor, tool: str, params: dict, seed: int = 0, name: str | None = None) -> str:
    """Create a generator record and its generated entities. Returns the generator id."""
    gen_id = editor.ids.new("generator")
    return _generate(editor, gen_id, tool, params, seed, name or tool.replace("_", " ").title(), existing=None)


def regenerate(editor: Editor, gen_id: str, params: dict | None = None, seed: int | None = None) -> str:
    g = editor.doc.generators.get(gen_id)
    if g is None:
        raise SceneError("generator does not exist")
    return _generate(editor, gen_id, g.tool, {**g.params, **(params or {})}, g.seed if seed is None else seed, g.name,
                     existing=g)


def _generate(editor: Editor, gen_id, tool, params, seed, name, existing):
    if tool not in TOOLS:
        raise SceneError(f"unknown procedural tool {tool!r}")
    try:
        p = validate_params(TOOLS[tool], params, context=tool)
    except ParamError as e:
        raise SceneError(str(e)) from e
    hist = editor.history
    hist.begin_gesture(f"{'Regenerate' if existing else 'Generate'} {name}")
    saved_ids = editor.ids
    try:
        if existing is not None and existing.object_ids:
            live = [o for o in existing.object_ids if o in editor.doc.objects]
            # unlock generated objects so they can be replaced
            if live:
                editor.delete_objects(live)
        editor.ids = IdFactory(seed=f"{gen_id}:{seed}")
        rng = random.Random(seed)
        created = _TOOL_FUNCS[tool](editor, p, rng)
        editor.ids = saved_ids
        for oid in created:
            if oid in editor.doc.objects:
                editor.history.execute("tag", [editor._mutated("objects", oid, lambda d: d["metadata"].__setitem__("generator_id", gen_id))])
        rec = {"id": gen_id, "tool": tool, "name": name, "params": p, "seed": int(seed), "object_ids": created}
        before = editor.doc.get_dict("generators", gen_id)
        editor.history.execute("record", [Patch("generators", gen_id, before, rec)])
    except Exception:
        editor.ids = saved_ids
        hist.cancel_gesture()   # roll back everything this run changed
        raise
    hist.end_gesture()
    return gen_id


def _source_dict(editor: Editor, sid: str) -> dict:
    d = editor.doc.get_dict("objects", sid)
    if d is None:
        raise SceneError("source object does not exist")
    if d["type"] == "camera":
        raise SceneError("cameras cannot be arrayed")
    return d


def _clone(editor: Editor, src: dict, index: int, location, rotation=None) -> str:
    d = {**src, "id": editor.ids.new("object"), "name": editor.doc.unique_name(f"{src['name']} {index:02d}"),
         "locked": False, "metadata": {}}
    d["transform"] = {"location": [float(v) for v in location],
                      "rotation": list(rotation if rotation is not None else src["transform"]["rotation"]),
                      "scale": list(src["transform"]["scale"])}
    if d.get("mesh"):
        d["mesh"] = {**d["mesh"], "modifiers": [{**m, "id": editor.ids.new("modifier")} for m in d["mesh"]["modifiers"]]}
    editor.history.execute("clone", [Patch("objects", d["id"], None, d)])
    return d["id"]


def _linear_array(editor, p, rng):
    src = _source_dict(editor, p["source_id"])
    base = src["transform"]["location"]
    return [_clone(editor, src, i, [base[k] + p["offset"][k] * i for k in range(3)]) for i in range(1, p["count"])]


def _circular_array(editor, p, rng):
    src = _source_dict(editor, p["source_id"])
    out = []
    for i in range(1, p["count"]):
        ang = 2 * math.pi * i / p["count"]
        c = p["center"]
        rel = [src["transform"]["location"][k] - c[k] for k in range(3)]
        r0 = math.hypot(rel[0], rel[1])
        a0 = math.atan2(rel[1], rel[0]) if r0 > 1e-9 else 0.0
        radius = p["radius"] if p["radius"] > 0 else r0
        loc = [c[0] + radius * math.cos(a0 + ang), c[1] + radius * math.sin(a0 + ang), src["transform"]["location"][2]]
        rot = list(src["transform"]["rotation"])
        if p["rotate_copies"]:
            rot[2] = rot[2] + math.degrees(ang)
        out.append(_clone(editor, src, i, loc, rot))
    return out


def _facade(editor, p, rng):
    ox, oy, oz = p["origin"]
    w = p["bays"] * p["bay_width"]
    h = p["floors"] * p["floor_height"]
    wall = editor.create_material("Facade Wall", preset="ceramic", base_color=[0.42, 0.40, 0.37], roughness=0.8, coat=0.0)
    lit = editor.create_material("Window Lit", preset="glass", transmission=0.0, base_color=[0.1, 0.1, 0.1],
                                 emission_color=[1.0, 0.72, 0.42], emission_strength=4.0)
    dark = editor.create_material("Window Dark", preset="glass", transmission=0.0, base_color=[0.02, 0.025, 0.03], roughness=0.05)
    root = editor.add_empty("Facade", location=[ox, oy, oz])
    created = [root]
    body = editor.add_primitive("cube", "Facade Body", location=[0, 0, h / 2], scale=[w, p["depth"], h],
                                material_id=wall, parent_id=root)
    created.append(body)
    win_w = p["bay_width"] * p["window_ratio"]
    win_h = p["floor_height"] * p["window_ratio"]
    for f in range(p["floors"]):
        for b in range(p["bays"]):
            x = -w / 2 + p["bay_width"] * (b + 0.5)
            z = p["floor_height"] * (f + 0.5)
            mat = lit if rng.random() < p["lit_fraction"] else dark
            created.append(editor.add_primitive("cube", f"Window F{f + 1}B{b + 1}", location=[x, -p["depth"] / 2 - 0.01, z],
                                                scale=[win_w, 0.04, win_h], material_id=mat, parent_id=root))
    return created


def _turntable(editor, p, rng):
    tid = p["target_id"]
    if tid not in editor.doc.objects:
        raise SceneError("turntable target does not exist")
    if p["frame_end"] <= p["frame_start"]:
        raise SceneError("turntable end frame must be after the start frame")
    loc = editor.world_location(tid)
    pivot = editor.add_empty("Turntable Pivot", location=[loc[0], loc[1], 0.0], size=0.3)
    editor.set_parent([tid], pivot, keep_transform=True)
    interp = p["easing"]
    editor.insert_keyframe(pivot, "transform.rotation", p["frame_start"], [0.0, 0.0, 0.0], interp)
    # The end key holds one frame past the last frame of the loop so that the
    # last and first rendered frames are not identical (seamless loop).
    span = p["frame_end"] - p["frame_start"] + 1
    editor.insert_keyframe(pivot, "transform.rotation", p["frame_start"] + span, [0.0, 0.0, 360.0 * p["revolutions"]], interp)
    return [pivot]


def _terrain(editor, p, rng):
    path = Path(p["heightmap_path"])
    if not path.is_file():
        raise SceneError(f"height map not found: {path}")
    try:
        img = read_png(path)
    except ImageError as e:
        raise SceneError(f"height map unreadable: {e}") from e
    res = p["resolution"]
    w, h, ch = img["width"], img["height"], img["channels"]
    maxv = 65535.0 if img["bit_depth"] == 16 else 255.0
    px = img["pixels"]
    heights = []
    for j in range(res + 1):
        for i in range(res + 1):
            x = min(w - 1, int(round(i / res * (w - 1))))
            y = min(h - 1, int(round((1 - j / res) * (h - 1))))
            heights.append(px[(y * w + x) * ch] / maxv * p["height"])
    mesh = grid(p["size"], p["size"], res, res, heights)
    mat = editor.create_material("Terrain", base_color=[0.16, 0.20, 0.12], roughness=0.9)
    oid = editor.add_mesh("Terrain", mesh, material_slots=[mat], shading="smooth")
    return [oid]


_TOOL_FUNCS = {"linear_array": _linear_array, "circular_array": _circular_array, "facade": _facade,
               "turntable": _turntable, "terrain": _terrain}
