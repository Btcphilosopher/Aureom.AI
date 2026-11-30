import json
import os
import shutil
import time
from pathlib import Path

import pytest

from aureom_cgi.core.editor import Editor
from aureom_cgi.core.imageio import write_png
from aureom_cgi.core.scene import Document
from aureom_cgi.render.jobs import RenderJob, RenderManager
from aureom_cgi.render.validate import summarize_ranges, validate_frame, validate_sequence
from aureom_cgi.render.video import VideoError, assemble_mp4, find_ffmpeg

from conftest import fake_command

needs_ffmpeg = pytest.mark.skipif(find_ffmpeg() is None, reason="FFmpeg not installed")


def frames(d: Path, n: int, w=64, h=36, alpha=False, start=1, skip=()):
    d.mkdir(parents=True, exist_ok=True)
    ch = 4 if alpha else 3
    for f in range(start, start + n):
        if f in skip:
            continue
        px = []
        for y in range(h):
            for x in range(w):
                px += [(x * 4 + f * 9) % 256, (y * 7) % 256, 120] + ([255 if x > w // 3 else 0] if alpha else [])
        write_png(d / f"frame_{f:04d}.png", w, h, px, ch)


# ------------------------------------------------------------ validation
def test_frame_validation_checks_existence_size_format_and_alpha(tmp_path):
    frames(tmp_path, 1)
    p = tmp_path / "frame_0001.png"
    assert validate_frame(p, 64, 36, "PNG", False)[0]
    assert validate_frame(p, 64, 40, "PNG", False)[1].startswith("size is 64×36")
    assert "alpha" in validate_frame(p, 64, 36, "PNG", True)[1]
    assert validate_frame(p, 64, 36, "OPEN_EXR", False)[1].startswith("format is PNG")
    assert validate_frame(tmp_path / "frame_0002.png", 64, 36, "PNG", False)[1] == "missing"
    (tmp_path / "frame_0003.png").write_bytes(b"")
    assert validate_frame(tmp_path / "frame_0003.png", 64, 36, "PNG", False)[1] == "empty file"
    (tmp_path / "frame_0004.png").write_bytes(b"\x89PNG\r\n\x1a\ngarbage")
    assert not validate_frame(tmp_path / "frame_0004.png", 64, 36, "PNG", False)[0]


def test_sequence_validation_identifies_missing_frames_and_partials(tmp_path):
    frames(tmp_path, 10, skip=(4, 5, 9))
    (tmp_path / "frame_0004.png.partial").write_bytes(b"x")
    v = validate_sequence(tmp_path, "frame_", 4, list(range(1, 11)), "PNG", 64, 36, False)
    assert v["missing"] == [4, 5, 9] and not v["complete"] and v["partial_files"]
    assert summarize_ranges(v["missing"]) == "4–5, 9"


# ------------------------------------------------------------ video
@needs_ffmpeg
def test_mp4_assembly_is_verified_with_ffprobe(tmp_path):
    frames(tmp_path, 24)
    r = assemble_mp4(tmp_path, "frame_", 4, 1, 24, 24000, 1001, tmp_path / "v.mp4")
    p = r.probe
    assert (p["width"], p["height"], p["frames"], p["frame_rate"]) == (64, 36, 24, "24000/1001")
    assert p["duration_s"] == pytest.approx(24 * 1001 / 24000, abs=0.05)
    assert p["pix_fmt"] == "yuv420p" and p["color_primaries"] == "bt709" and p["color_transfer"] == "iec61966-2-1"
    assert not list(tmp_path.glob("*.partial.mp4"))


@needs_ffmpeg
def test_alpha_requires_explicit_background_and_odd_sizes_are_padded(tmp_path):
    frames(tmp_path, 6, w=33, h=21, alpha=True)
    with pytest.raises(VideoError, match="explicit background"):
        assemble_mp4(tmp_path, "frame_", 4, 1, 6, 24, 1, tmp_path / "v.mp4")
    r = assemble_mp4(tmp_path, "frame_", 4, 1, 6, 24, 1, tmp_path / "v.mp4", background=(0.1, 0.1, 0.1))
    assert (r.probe["width"], r.probe["height"]) == (34, 22) and r.probe["padded_to_even"]
    assert r.probe["alpha_composited_over"] == [0.1, 0.1, 0.1]


@needs_ffmpeg
def test_assembly_refuses_incomplete_sequences(tmp_path):
    frames(tmp_path, 10, skip=(7,))
    with pytest.raises(VideoError, match="missing frames 7"):
        assemble_mp4(tmp_path, "frame_", 4, 1, 10, 24, 1, tmp_path / "v.mp4")
    assert not (tmp_path / "v.mp4").exists()


# ------------------------------------------------------------ render jobs (fake worker)
def job_doc(n_frames=8, transparent=False):
    doc = Document(name="Jobs")
    ed = Editor(doc)
    ed.add_primitive("cube")
    ed.add_camera()
    ed.set_timeline(frame_start=1, frame_end=n_frames)
    ed.set_render(resolution_x=40, resolution_y=20, transparent_background=transparent)
    return doc


def tweak_snapshot(job: RenderJob, **extra):
    p = Path(job.snapshot_path)
    os.chmod(p, 0o644)
    d = json.loads(p.read_text())
    d.update(extra)
    p.write_text(json.dumps(d))
    os.chmod(p, 0o444)


def manager():
    return RenderManager(lambda: None, command_override=lambda job: fake_command())


def test_job_completes_only_after_validation(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(), tmp_path, "animation")
    assert Path(job.snapshot_path).stat().st_mode & 0o222 == 0         # immutable snapshot
    rm.start(job)
    assert rm.wait(job, 30)
    assert job.state == "completed" and job.completed_frames == list(range(1, 9))
    assert RenderJob.load(job.manifest_path).state == "completed"


def test_success_without_output_is_a_failure(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(), tmp_path, "animation")
    tweak_snapshot(job, _skip_frames=[3, 6])        # renderer claims success but never writes these
    rm.start(job)
    rm.wait(job, 30)
    assert job.state == "failed" and job.validation["missing"] == [3, 6]
    assert "validation failed" in job.message


def test_transparent_jobs_require_alpha_in_output(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(transparent=True), tmp_path, "still")
    rm.start(job)
    rm.wait(job, 30)
    assert job.state == "completed" and job.transparent


def test_cancel_cleans_up_and_resume_renders_only_missing(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(20), tmp_path, "animation")
    tweak_snapshot(job, _frame_delay=0.15)
    rm.start(job)
    while len(job.completed_frames) < 3:
        time.sleep(0.02)
    rm.cancel(job)
    assert rm.wait(job, 30)
    assert job.state == "cancelled" and 3 <= len(job.completed_frames) < 20
    assert not list(Path(job.output_dir).glob("*.partial"))
    kept = {f: job.frame_file(f).stat().st_mtime_ns for f in job.completed_frames}
    tweak_snapshot(job, _frame_delay=0.0)
    rm.resume(job)
    rm.wait(job, 30)
    assert job.state == "completed" and job.runs == 2
    assert all(job.frame_file(f).stat().st_mtime_ns == t for f, t in kept.items())     # not re-rendered


def test_cancel_terminates_a_worker_that_cannot_stop_cooperatively(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(3), tmp_path, "animation")
    tweak_snapshot(job, _frame_delay=60)            # stuck inside one frame
    rm.start(job)
    time.sleep(0.5)
    t0 = time.time()
    rm.cancel(job, grace_s=0.5)
    assert rm.wait(job, 30) and time.time() - t0 < 10
    assert job.state == "cancelled" and job.completed_frames == []


def test_interrupted_jobs_are_found_and_resumable(tmp_path):
    rm = manager()
    job = rm.create_job(job_doc(6), tmp_path, "animation")
    frames(Path(job.output_dir), 2, w=40, h=20)
    (Path(job.output_dir) / "frame_0003.png.partial").write_bytes(b"half")
    job.state = "running"                            # the application died while rendering
    job.save()
    rm2 = manager()
    found = rm2.scan(tmp_path / "renders")
    j = found[0]
    assert j.state == "interrupted" and j.completed_frames == [1, 2] and j.missing_frames == [3, 4, 5, 6]
    assert not list(Path(j.output_dir).glob("*.partial"))
    rm2.resume(j)
    rm2.wait(j, 30)
    assert j.state == "completed"


def test_job_requires_a_camera(tmp_path):
    doc = Document()
    Editor(doc).add_primitive("cube")
    with pytest.raises(ValueError, match="camera"):
        manager().create_job(doc, tmp_path, "still")
