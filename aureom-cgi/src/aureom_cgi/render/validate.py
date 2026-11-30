"""Render output validation.

A frame is only counted as rendered when its final file exists, is non-empty,
parses as the expected format, has the expected dimensions, and (when a
transparent background was requested) carries an alpha channel. Leftover
``.partial`` files are reported separately — they are never treated as output.
"""
from __future__ import annotations

from pathlib import Path

from ..core.imageio import ImageError, inspect_image

EXT = {"PNG": "png", "OPEN_EXR": "exr", "JPEG": "jpg"}


def frame_path(output_dir: Path, stem: str, digits: int, frame: int, fmt: str) -> Path:
    return Path(output_dir) / f"{stem}{frame:0{digits}d}.{EXT[fmt]}"


def validate_frame(path: Path, width: int, height: int, fmt: str, expect_alpha: bool) -> tuple[bool, str, dict]:
    path = Path(path)
    if not path.is_file():
        return False, "missing", {}
    if path.stat().st_size == 0:
        return False, "empty file", {}
    try:
        info = inspect_image(path)
    except (ImageError, OSError) as e:
        return False, f"unreadable: {e}", {}
    if info["format"] != fmt:
        return False, f"format is {info['format']}, expected {fmt}", info
    if (info["width"], info["height"]) != (width, height):
        return False, f"size is {info['width']}×{info['height']}, expected {width}×{height}", info
    if expect_alpha and not info.get("has_alpha"):
        return False, "no alpha channel although a transparent background was requested", info
    return True, "ok", info


def validate_sequence(output_dir: Path, stem: str, digits: int, frames: list[int], fmt: str, width: int, height: int,
                      expect_alpha: bool) -> dict:
    valid, missing, invalid = [], [], []
    for f in frames:
        p = frame_path(output_dir, stem, digits, f, fmt)
        ok, reason, _ = validate_frame(p, width, height, fmt, expect_alpha)
        if ok:
            valid.append(f)
        elif reason == "missing":
            missing.append(f)
        else:
            invalid.append({"frame": f, "reason": reason, "path": str(p)})
    partial = sorted(str(p) for p in Path(output_dir).glob("*.partial")) if Path(output_dir).is_dir() else []
    return {"valid": valid, "missing": missing, "invalid": invalid, "partial_files": partial,
            "complete": not missing and not invalid and len(valid) == len(frames)}


def summarize_ranges(frames: list[int]) -> str:
    if not frames:
        return "none"
    frames = sorted(frames)
    out, start, prev = [], frames[0], frames[0]
    for f in frames[1:] + [None]:
        if f is not None and f == prev + 1:
            prev = f
            continue
        out.append(f"{start}" if start == prev else f"{start}–{prev}")
        if f is not None:
            start = prev = f
    return ", ".join(out)
