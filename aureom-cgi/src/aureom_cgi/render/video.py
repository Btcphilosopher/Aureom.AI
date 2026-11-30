"""MP4 assembly with FFmpeg and verification with ffprobe.

* Input is a validated, contiguous PNG sequence (display-referred sRGB, i.e.
  Blender's view transform already applied). OpenEXR sequences are
  scene-linear and are not assembled directly.
* MP4/H.264 has no alpha: frames rendered with a transparent background are
  composited over an **explicit** background colour, which the caller must
  supply; otherwise assembly is refused.
* RGB → Y'CbCr uses the BT.709 matrix, limited range, 4:2:0; the stream is
  tagged BT.709 primaries/matrix with the sRGB transfer characteristic
  (``iec61966-2-1``) because the source frames are sRGB-encoded.
* Output is written to ``*.partial.mp4`` and renamed only after ffprobe
  confirms codec, dimensions, frame count and frame rate.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

from ..core.imageio import inspect_image
from .validate import frame_path, validate_sequence, summarize_ranges

ENCODER_PREFERENCE = ("libx264", "libopenh264", "h264_videotoolbox", "h264_mf", "h264_nvenc", "mpeg4")


class VideoError(Exception):
    def __init__(self, message: str, details=None):
        super().__init__(message)
        self.details = details


def find_ffmpeg() -> tuple[str, str] | None:
    ff = os.environ.get("AUREOM_FFMPEG") or shutil.which("ffmpeg")
    fp = os.environ.get("AUREOM_FFPROBE") or shutil.which("ffprobe")
    if not ff or not fp:
        return None
    return ff, fp


def ffmpeg_version(ffmpeg: str) -> str:
    out = subprocess.run([ffmpeg, "-hide_banner", "-version"], capture_output=True, text=True, timeout=30).stdout
    return out.splitlines()[0] if out else "unknown"


def list_encoders(ffmpeg: str) -> set[str]:
    out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30).stdout
    encs = set()
    for line in out.splitlines():
        m = re.match(r"^\s*V[\w.]{5}\s+(\S+)", line)
        if m:
            encs.add(m.group(1))
    return encs


def choose_encoder(encoders: set[str]) -> str:
    for e in ENCODER_PREFERENCE:
        if e in encoders:
            return e
    raise VideoError("no supported video encoder is available in this FFmpeg build "
                     f"(looked for {', '.join(ENCODER_PREFERENCE)})")


def encoder_args(encoder: str, crf: int) -> list[str]:
    if encoder == "libx264":
        return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-profile:v", "high"]
    if encoder == "libopenh264":
        return ["-c:v", "libopenh264", "-b:v", "8M"]
    if encoder == "mpeg4":
        return ["-c:v", "mpeg4", "-q:v", "2"]
    return ["-c:v", encoder, "-b:v", "12M"]


@dataclass
class VideoResult:
    path: Path
    encoder: str
    probe: dict
    command: list


def probe_video(ffprobe: str, path: Path) -> dict:
    cmd = [ffprobe, "-v", "error", "-count_frames", "-select_streams", "v:0", "-show_entries",
           "stream=codec_name,width,height,pix_fmt,r_frame_rate,avg_frame_rate,nb_read_frames,nb_frames,duration,"
           "color_space,color_primaries,color_transfer,color_range:format=duration,format_name",
           "-of", "json", str(path)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise VideoError(f"ffprobe could not read {path.name}: {r.stderr.strip()[:500]}")
    data = json.loads(r.stdout)
    if not data.get("streams"):
        raise VideoError(f"{path.name} contains no video stream")
    s = data["streams"][0]
    return {
        "codec": s.get("codec_name"), "width": int(s.get("width", 0)), "height": int(s.get("height", 0)),
        "pix_fmt": s.get("pix_fmt"), "frame_rate": s.get("r_frame_rate"), "avg_frame_rate": s.get("avg_frame_rate"),
        "frames": int(s.get("nb_read_frames") or s.get("nb_frames") or 0),
        "duration_s": float(s.get("duration") or data.get("format", {}).get("duration") or 0.0),
        "color_space": s.get("color_space"), "color_primaries": s.get("color_primaries"),
        "color_transfer": s.get("color_transfer"), "color_range": s.get("color_range"),
        "container": data.get("format", {}).get("format_name"),
    }


def assemble_mp4(frames_dir: Path, stem: str, digits: int, frame_start: int, frame_end: int, fps_num: int, fps_den: int,
                 out_path: Path, background: tuple | None = None, crf: int = 18, encoder: str | None = None,
                 on_progress: Callable[[float], None] | None = None, cancel: threading.Event | None = None) -> VideoResult:
    tools = find_ffmpeg()
    if tools is None:
        raise VideoError("FFmpeg/ffprobe not found. Install FFmpeg or set AUREOM_FFMPEG and AUREOM_FFPROBE.")
    ffmpeg, ffprobe = tools
    frames = list(range(frame_start, frame_end + 1))
    if not frames:
        raise VideoError("frame range is empty")
    first = frame_path(frames_dir, stem, digits, frame_start, "PNG")
    if not first.is_file():
        raise VideoError(f"first frame {first.name} is missing")
    info = inspect_image(first)
    w, h, alpha = info["width"], info["height"], bool(info.get("has_alpha"))
    check = validate_sequence(frames_dir, stem, digits, frames, "PNG", w, h, False)
    if not check["complete"]:
        raise VideoError(f"cannot assemble video: missing frames {summarize_ranges(check['missing'])}"
                         + (f"; invalid frames {[i['frame'] for i in check['invalid']]}" if check["invalid"] else ""),
                         check)
    if alpha and background is None:
        raise VideoError("these frames have a transparent background; MP4 cannot store alpha. Choose an explicit "
                         "background colour for the video.")
    enc = encoder or choose_encoder(list_encoders(ffmpeg))
    rate = f"{fps_num}/{fps_den}"
    pad_w, pad_h = w + (w % 2), h + (h % 2)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_name(out_path.stem + ".partial.mp4")
    pattern = str(Path(frames_dir) / f"{stem}%0{digits}d.png")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1",
           "-framerate", rate, "-start_number", str(frame_start), "-i", pattern]
    convert = f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p"
    padf = f"pad={pad_w}:{pad_h}:0:0:color=black" if (pad_w, pad_h) != (w, h) else None
    if alpha:
        r, g, b = (max(0, min(255, round(c * 255))) for c in background)
        cmd += ["-f", "lavfi", "-i", f"color=c=0x{r:02x}{g:02x}{b:02x}:s={w}x{h}:r={rate}"]
        chain = f"[1:v][0:v]overlay=shortest=1:format=auto" + (f",{padf}" if padf else "") + f",{convert}[v]"
        cmd += ["-filter_complex", chain, "-map", "[v]"]
    else:
        cmd += ["-vf", (f"{padf}," if padf else "") + convert]
    cmd += ["-frames:v", str(len(frames)), "-r", rate] + encoder_args(enc, crf) + [
        "-color_primaries", "bt709", "-color_trc", "iec61966-2-1", "-colorspace", "bt709", "-color_range", "tv",
        "-movflags", "+faststart", "-an", str(tmp)]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    total = len(frames)
    for line in proc.stdout:
        if cancel is not None and cancel.is_set():
            proc.kill()
            proc.wait()
            tmp.unlink(missing_ok=True)
            raise VideoError("video assembly cancelled")
        m = re.match(r"frame=(\d+)", line.strip())
        if m and on_progress:
            on_progress(min(1.0, int(m.group(1)) / total))
    err = proc.stderr.read()
    if proc.wait() != 0:
        tmp.unlink(missing_ok=True)
        raise VideoError(f"FFmpeg failed: {err.strip()[:1000]}", {"command": cmd})
    probe = probe_video(ffprobe, tmp)
    expected_rate = Fraction(fps_num, fps_den)
    problems = []
    if (probe["width"], probe["height"]) != (pad_w, pad_h):
        problems.append(f"size {probe['width']}×{probe['height']} ≠ {pad_w}×{pad_h}")
    if probe["frames"] != total:
        problems.append(f"{probe['frames']} frames ≠ {total}")
    try:
        if Fraction(probe["frame_rate"]) != expected_rate:
            problems.append(f"frame rate {probe['frame_rate']} ≠ {rate}")
    except (ValueError, ZeroDivisionError):
        problems.append(f"unreadable frame rate {probe['frame_rate']}")
    expected_duration = float(Fraction(total) / expected_rate)
    if abs(probe["duration_s"] - expected_duration) > max(0.05, 1.5 / float(expected_rate)):
        problems.append(f"duration {probe['duration_s']:.3f}s ≠ {expected_duration:.3f}s")
    if problems:
        bad = out_path.with_name(out_path.stem + ".invalid.mp4")
        os.replace(tmp, bad)
        raise VideoError("video verification failed: " + "; ".join(problems), probe)
    os.replace(tmp, out_path)
    probe["expected"] = {"width": pad_w, "height": pad_h, "frames": total, "frame_rate": rate,
                         "duration_s": round(expected_duration, 6)}
    probe["padded_to_even"] = (pad_w, pad_h) != (w, h)
    probe["alpha_composited_over"] = list(background) if alpha else None
    if on_progress:
        on_progress(1.0)
    return VideoResult(out_path, enc, probe, cmd)
