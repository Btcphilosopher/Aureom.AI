"""Original example material presets and the three-point lighting preset.

Material presets are *artistic starting points*. Their values are plausible
for the named surface type but are not measured data and make no claim of
physical accuracy. Colours are scene-linear Rec.709 (Blender's working space).
"""
from __future__ import annotations

from . import math3d

MATERIAL_PRESETS: dict[str, dict] = {
    "painted_metal": {
        "label": "Painted metal",
        "note": "Dielectric paint over metal: metallic 0, satin roughness, light clear coat. Approximate.",
        "values": {"base_color": [0.035, 0.045, 0.070], "metallic": 0.0, "roughness": 0.32, "coat": 0.6, "ior": 1.5},
    },
    "brushed_metal": {
        "label": "Brushed metal",
        "note": "Aluminium-like conductor. Brushing is approximated with isotropic roughness; "
                "anisotropic direction is not modelled.",
        "values": {"base_color": [0.91, 0.92, 0.92], "metallic": 1.0, "roughness": 0.30},
    },
    "glass": {
        "label": "Glass",
        "note": "Clear dielectric with full transmission, IOR 1.5. Thin-walled behaviour depends on geometry.",
        "values": {"base_color": [1.0, 1.0, 1.0], "metallic": 0.0, "roughness": 0.02, "transmission": 1.0, "ior": 1.5},
    },
    "rubber": {
        "label": "Rubber",
        "note": "Dark, rough dielectric. Approximate.",
        "values": {"base_color": [0.018, 0.018, 0.020], "metallic": 0.0, "roughness": 0.85, "ior": 1.52},
    },
    "ceramic": {
        "label": "Ceramic",
        "note": "Glazed ceramic look: bright diffuse base with a glossy clear coat. Approximate.",
        "values": {"base_color": [0.80, 0.78, 0.72], "metallic": 0.0, "roughness": 0.25, "coat": 1.0, "ior": 1.5},
    },
    "timber": {
        "label": "Timber",
        "note": "Oiled timber tone. Assign a colour texture for grain; the preset alone is a flat colour.",
        "values": {"base_color": [0.28, 0.14, 0.06], "metallic": 0.0, "roughness": 0.55},
    },
    "emissive": {
        "label": "Emissive",
        "note": "Light-emitting surface; strength is Blender emission strength (unitless multiplier).",
        "values": {"base_color": [0.02, 0.02, 0.02], "emission_color": [0.15, 0.35, 1.0], "emission_strength": 8.0, "roughness": 0.4},
    },
    "studio_floor": {
        "label": "Studio floor",
        "note": "Matte light-grey studio paint. Approximate.",
        "values": {"base_color": [0.32, 0.32, 0.33], "metallic": 0.0, "roughness": 0.7},
    },
}


def material_preset(name: str) -> dict:
    try:
        p = MATERIAL_PRESETS[name]
    except KeyError:
        raise KeyError(f"unknown material preset {name!r}; available: {', '.join(MATERIAL_PRESETS)}") from None
    return {"preset": name, **{k: (list(v) if isinstance(v, list) else v) for k, v in p["values"].items()}}


def three_point_lights(center, size: float):
    """Key, fill and rim lights aimed at ``center`` for a subject of
    characteristic ``size`` (metres). Returns a list of
    (name, light_values, location, rotation_deg).

    Powers are Blender watts scaled with the square of distance so the subject
    illumination stays similar for different subject sizes; the key:fill ratio
    is about 3:1. The values are a starting point, not a photometric design.
    """
    d = max(0.8, size * 3.0)
    scale = d * d
    rigs = [
        ("Key Light", {"kind": "area", "power": 55.0 * scale, "size_x": d * 0.6, "size_y": d * 0.6,
                       "area_shape": "rectangle", "color": [1.0, 0.95, 0.88]}, (40.0, 35.0, d)),
        ("Fill Light", {"kind": "area", "power": 18.0 * scale, "size_x": d * 0.9, "size_y": d * 0.9,
                        "area_shape": "rectangle", "color": [0.88, 0.93, 1.0]}, (-55.0, 15.0, d * 1.1)),
        ("Rim Light", {"kind": "spot", "power": 90.0 * scale, "spot_size_deg": 40.0, "spot_blend": 0.4,
                       "radius": d * 0.05, "color": [1.0, 0.86, 0.72]}, (165.0, 40.0, d * 1.2)),
    ]
    out = []
    for name, values, (yaw, pitch, dist) in rigs:
        loc = math3d.orbit_position(center, dist, yaw, pitch)
        rot = math3d.look_at_rotation(loc, center)
        out.append((name, values, [round(c, 6) for c in loc], [round(r, 6) for r in rot]))
    return out
