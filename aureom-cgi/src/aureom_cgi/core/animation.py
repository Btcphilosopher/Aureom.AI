"""Keyframe animation: data model helpers and the single evaluator.

Rules (documented in docs/ANIMATION.md):

* Keyframes sit on **integer frame indices**. Frame rates are **rational**
  (``fps_num / fps_den``, e.g. 24000/1001).
* Each track animates one property of one entity (``target_id`` +
  ``property``). Vector properties (location, rotation, scale, colours) are
  keyed as whole vectors.
* The interpolation stored on a key governs the segment **leaving** that key:
  ``constant`` (hold), ``linear``, ``ease_in``, ``ease_out``, ``ease_in_out``
  (cubic polynomials, C¹ at the ends of an ease).
* **Rotation** is interpolated **per Euler XYZ component, in degrees**. This
  keeps multi-revolution turntables (0° → 720°) exact; it is not a shortest-path
  quaternion slerp and can show gimbal effects for large combined rotations.
* Before the first key the first value holds; after the last key the last
  value holds.
* Evaluation is a pure function of (tracks, absolute frame). It never depends
  on the previously displayed frame, so scrubbing in any order is consistent,
  and the GUI viewport and the Blender worker use this same function.

Stdlib only (shared with the Blender worker).
"""
from __future__ import annotations

import bisect
import copy
from fractions import Fraction
from typing import Any, Iterable, Sequence

INTERPOLATIONS = ("constant", "linear", "ease_in", "ease_out", "ease_in_out")

# property path -> (entity kind, value kind)
ANIMATABLE: dict[str, tuple[str, str]] = {
    "transform.location": ("object", "vec3"),
    "transform.rotation": ("object", "vec3"),
    "transform.scale": ("object", "vec3"),
    "light.power": ("light", "float"),
    "light.color": ("light", "color"),
    "light.spot_size_deg": ("light", "float"),
    "camera.focal_length_mm": ("camera", "float"),
    "camera.dof.focus_distance": ("camera", "float"),
    "material.base_color": ("material", "color"),
    "material.emission_color": ("material", "color"),
    "material.emission_strength": ("material", "float"),
    "material.roughness": ("material", "float"),
    "material.metallic": ("material", "float"),
    "world.strength": ("world", "float"),
}


class AnimationError(ValueError):
    pass


def ease(t: float, mode: str) -> float:
    if mode == "linear":
        return t
    if mode == "ease_in":
        return t * t * t
    if mode == "ease_out":
        u = 1.0 - t
        return 1.0 - u * u * u
    if mode == "ease_in_out":
        return 4 * t * t * t if t < 0.5 else 1 - ((-2 * t + 2) ** 3) / 2
    if mode == "constant":
        return 0.0
    raise AnimationError(f"unknown interpolation {mode!r}")


def _lerp(a, b, s):
    if isinstance(a, (list, tuple)):
        return [x + (y - x) * s for x, y in zip(a, b)]
    return a + (b - a) * s


def validate_key(key: dict, value_kind: str) -> dict:
    frame = key.get("frame")
    if isinstance(frame, bool) or not isinstance(frame, int):
        raise AnimationError(f"keyframe frame must be an integer, got {frame!r}")
    interp = key.get("interpolation", "linear")
    if interp not in INTERPOLATIONS:
        raise AnimationError(f"unknown interpolation {interp!r}")
    value = key.get("value")
    if value_kind == "float":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise AnimationError("scalar keyframe value must be a number")
        value = float(value)
    else:
        if not isinstance(value, (list, tuple)) or len(value) != 3:
            raise AnimationError(f"{value_kind} keyframe value must be three numbers")
        value = [float(v) for v in value]
    return {"frame": frame, "value": value, "interpolation": interp}


def sorted_keys(keys: Iterable[dict]) -> list[dict]:
    return sorted(keys, key=lambda k: k["frame"])


def evaluate_keys(keys: Sequence[dict], frame: float) -> Any:
    """Value of a key list at an absolute frame. ``keys`` must be sorted by
    frame and contain no duplicate frames."""
    if not keys:
        raise AnimationError("track has no keyframes")
    if frame <= keys[0]["frame"]:
        return copy.copy(keys[0]["value"])
    if frame >= keys[-1]["frame"]:
        return copy.copy(keys[-1]["value"])
    frames = [k["frame"] for k in keys]
    i = bisect.bisect_right(frames, frame) - 1
    k0, k1 = keys[i], keys[i + 1]
    if k0["interpolation"] == "constant":
        return copy.copy(k0["value"])
    t = (frame - k0["frame"]) / float(k1["frame"] - k0["frame"])
    return _lerp(k0["value"], k1["value"], ease(t, k0["interpolation"]))


def evaluate_tracks(tracks: Iterable[dict], frame: float) -> dict[tuple[str, str], Any]:
    """{(target_id, property): value} for every enabled track with keys."""
    out = {}
    for tr in tracks:
        if not tr.get("enabled", True) or not tr.get("keys"):
            continue
        out[(tr["target_id"], tr["property"])] = evaluate_keys(sorted_keys(tr["keys"]), frame)
    return out


def _set_path(entity: dict, path: str, value):
    parts = path.split(".")
    node = entity
    for p in parts[:-1]:
        node = node[p]
    node[parts[-1]] = value


def apply_to_scene_dict(scene: dict, frame: float) -> dict:
    """Return a deep copy of a scene snapshot dict (document layout) with all
    animation evaluated at ``frame``. Used by the worker before rendering each
    frame and by the GUI viewport."""
    result = copy.deepcopy(scene)
    values = evaluate_tracks(result.get("tracks", {}).values(), frame)
    objects = result.get("objects", {})
    materials = result.get("materials", {})
    for (target, prop), value in values.items():
        kind = ANIMATABLE.get(prop, (None,))[0]
        if kind in ("object", "light", "camera") and target in objects:
            _set_path(objects[target], prop, value)
        elif kind == "material" and target in materials:
            _set_path(materials[target], prop.split(".", 1)[1], value)
        elif kind == "world" and "settings" in result:
            _set_path(result["settings"]["world"], prop.split(".", 1)[1], value)
    return result


# ------------------------------------------------------------ frame timing
def fps_fraction(fps_num: int, fps_den: int) -> Fraction:
    if fps_num <= 0 or fps_den <= 0:
        raise AnimationError("frame rate numerator and denominator must be positive")
    return Fraction(fps_num, fps_den)


def frame_to_seconds(frame: int, frame_start: int, fps_num: int, fps_den: int) -> Fraction:
    return Fraction(frame - frame_start) / fps_fraction(fps_num, fps_den)


def seconds_to_frame(seconds: float, frame_start: int, fps_num: int, fps_den: int) -> int:
    """Frame shown at wall-clock ``seconds`` after playback start (floor)."""
    return frame_start + int(Fraction(seconds).limit_denominator(1_000_000) * fps_fraction(fps_num, fps_den))


def playback_frame(elapsed_s: float, start: int, end: int, fps_num: int, fps_den: int, loop: bool) -> tuple[int, bool]:
    """Frame for a playback clock measured from ``start``; returns (frame,
    finished). Real-time playback drops frames when the viewport is slower
    than the target rate rather than slowing time down."""
    length = end - start + 1
    offset = seconds_to_frame(elapsed_s, 0, fps_num, fps_den)
    if offset < length:
        return start + offset, False
    if loop:
        return start + (offset % length), False
    return end, True


COMMON_RATES = {
    "23.976": (24000, 1001), "24": (24, 1), "25": (25, 1), "29.97": (30000, 1001),
    "30": (30, 1), "48": (48, 1), "50": (50, 1), "59.94": (60000, 1001), "60": (60, 1),
}
