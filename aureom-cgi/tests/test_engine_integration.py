"""Integration tests against a real Blender engine (set AUREOM_ENGINE).

  AUREOM_ENGINE=/path/to/blender pytest -m engine
  AUREOM_ENGINE=/path/to/bpy-venv/bin/python AUREOM_ENGINE_KIND=bpy pytest -m engine
"""
import math
import time
from pathlib import Path

import pytest

from aureom_cgi.app.session import AppSession
from aureom_cgi.core import math3d
from aureom_cgi.core.imageio import inspect_image, write_png
from aureom_cgi.engine.client import EngineClient
from aureom_cgi.engine.snapshot import engine_scene

pytestmark = pytest.mark.engine


@pytest.fixture
def session(engine_cfg, tmp_path):
    s = AppSession(engine_cfg, register_session=False)
    s.ensure_engine()
    yield s
    s.close()


@pytest.fixture
def debug_client(engine_cfg):
    c = EngineClient(engine_cfg, role="test", allow_debug=True)
    c.start()
    yield c
    c.stop()


def small_scene(s):
    ed = s.editor
    c = ed.add_primitive("cube", "Box", location=[0, 0, 0.5])
    cam = ed.add_camera(location=[3, -3, 2])
    ed.look_at(cam, c)
    ed.add_light("area", location=[2, -2, 3], power=300)
    ed.set_render(resolution_x=96, resolution_y=64, final_samples=4, preview_samples=2, denoise=False)
    return c, cam


def test_engine_identity_and_safety(session):
    info = session.engine.info
    assert tuple(info["blender_version"]) >= (4, 2, 0)
    caps = info["capabilities"]
    assert "cycles" in caps["render_engines_selectable"]
    assert caps["autoexec_scripts"] is False


def test_document_conventions_match_blender(session, debug_client):
    """Transform composition, parenting, Euler order, animation and camera
    data computed by the application equal Blender's evaluation."""
    ed, doc = session.editor, session.doc
    a = ed.add_empty("A", location=[1, 2, 3])
    ed.set_transform(a, rotation=[30, -45, 60], scale=[1.5, 1.5, 1.5])
    b = ed.add_primitive("cone", "B", location=[0.5, -1, 2], parent_id=a)
    ed.set_transform(b, rotation=[-10, 80, 170], scale=[1, 2, 0.5])
    cam = ed.add_camera(location=[4, -5, 3])
    ed.look_at(cam, b)
    ed.insert_keyframe(a, "transform.rotation", 1, [0, 0, 0])
    ed.insert_keyframe(a, "transform.rotation", 11, [0, 0, 400], "ease_in_out")
    ed.insert_keyframe(cam, "camera.focal_length_mm", 1, 35.0)
    ed.insert_keyframe(cam, "camera.focal_length_mm", 11, 85.0)
    ed.set_timeline(fps_num=30000, fps_den=1001)
    for frame in (1, 4, 11):
        res = debug_client.call("debug_matrices", {"scene": engine_scene(doc, None), "frame": frame},
                                doc.project_id, doc.revision)
        over = doc.animated_values(frame)
        for oid in (a, b, cam):
            assert math3d.mat_close(res["objects"][oid]["matrix_world"], doc.world_matrix(oid, over), 1e-5), (oid, frame)
        assert res["objects"][cam]["lens"] == pytest.approx(over[(cam, "camera.focal_length_mm")], rel=1e-6)
        assert res["scene_camera"] == cam
        assert res["fps"] == [30000, 1001.0]


def test_modifier_evaluation_and_invalid_geometry_report(session):
    ed, doc = session.editor, session.doc
    c = ed.add_primitive("cube")
    cut = ed.add_primitive("cube", params={"size": 0.4}, location=[0, 0, 0.5])
    ed.add_modifier(c, "bevel", width=0.05, segments=2)
    bid = ed.add_modifier(c, "boolean", operand_id=cut)
    snap = engine_scene(doc, None)
    r = session.engine.scene.call("evaluate_meshes", {"scene": snap, "objects": [{"id": c, "fingerprint": "f"}]},
                                  doc.project_id, doc.revision)
    m = r["meshes"][0]
    assert m["vertex_count"] > 24 and m["fingerprint"] == "f" and not r["diagnostics"]
    ed.set_modifier(c, bid, operation="intersect")
    ed.set_transform(cut, location=[5, 0, 0])
    r = session.engine.scene.call("evaluate_meshes", {"scene": engine_scene(doc, None),
                                                      "objects": [{"id": c, "fingerprint": "g"}]},
                                  doc.project_id, doc.revision)
    msgs = [d for d in r["diagnostics"] if d["entity_id"] == c]
    assert any(d["code"] == "invalid_geometry" and "Boolean" in d["message"] for d in msgs)
    assert any(d["code"] == "boolean_no_effect" for d in r["diagnostics"])


def test_apply_modifier_failure_preserves_document(session):
    ed, doc = session.editor, session.doc
    c = ed.add_primitive("cube")
    cut = ed.add_primitive("sphere", location=[9, 0, 0])
    mid = ed.add_modifier(c, "boolean", operation="intersect", operand_id=cut)
    before = doc.to_dict()
    from aureom_cgi.engine.client import EngineError
    with pytest.raises(EngineError, match="empty mesh"):
        session.apply_modifier(c, mid)
    after = doc.to_dict()
    assert before == after
    ok = ed.add_primitive("cylinder")
    bev = ed.add_modifier(ok, "bevel", width=0.02)
    res = session.apply_modifier(ok, bev)
    assert doc.objects[ok].mesh.source["kind"] == "mesh" and not doc.objects[ok].mesh.modifiers
    assert res["vertex_count"] > 64
    ed.history.undo()
    assert doc.objects[ok].mesh.source["kind"] == "primitive"


def test_preview_and_stale_rejection(session):
    c, cam = small_scene(session)
    done = []
    session.request_preview(1, done.append, max_size=96)
    session.editor.set_transform(c, location=[0, 0, 0.6])        # changes the scene while rendering
    t0 = time.time()
    while not done and time.time() - t0 < 120:
        time.sleep(0.05)
    assert done[0].state == "stale"
    r = session.preview_blocking(1, max_size=96)
    assert Path(r["path"]).is_file() and inspect_image(r["path"])["format"] == "PNG"


def test_still_formats_alpha_and_validation(session, tmp_path):
    c, cam = small_scene(session)
    session.editor.set_render(transparent_background=True, still_format="PNG", png_color_depth="16")
    job = session.render_still(1)
    session.render.wait(job, 600)
    info = inspect_image(job.frame_file(1))
    assert job.state == "completed" and info["has_alpha"] and info["bit_depth"] == 16
    session.editor.set_render(still_format="OPEN_EXR", exr_color_depth="32")
    job = session.render_still(1)
    session.render.wait(job, 600)
    info = inspect_image(job.frame_file(1))
    assert job.state == "completed" and info["format"] == "OPEN_EXR" and info["has_alpha"]
    assert (info["width"], info["height"]) == (96, 64)


def test_missing_texture_renders_checker_and_is_reported(session, tmp_path):
    c, cam = small_scene(session)
    tex = tmp_path / "t.png"
    write_png(tex, 4, 4, [255] * 48, 3)
    aid = session.import_texture(tex)
    m = session.editor.create_material("Tex", base_color_texture=aid)
    session.editor.assign_material([c], m)
    tex.unlink()
    r = session.preview_blocking(1, max_size=96)
    assert any(d["code"] == "missing_texture" for d in r["diagnostics"])


def test_real_render_cancellation_kills_worker_and_cleans_up(session):
    c, cam = small_scene(session)
    session.editor.set_render(resolution_x=640, resolution_y=360, final_samples=4096, denoise=False)
    session.editor.set_timeline(frame_end=5)
    job = session.render_animation()
    time.sleep(3.0)
    pid = job.worker_pid
    session.render.cancel(job, grace_s=1.0)
    assert session.render.wait(job, 60)
    assert job.state == "cancelled" and not list(Path(job.output_dir).glob("*.partial"))
    import os
    with pytest.raises(OSError):
        os.kill(pid, 0)                                   # the render process is gone


def test_worker_crash_and_restart_with_real_engine(debug_client):
    pid = debug_client.pid
    h = debug_client.submit("debug_crash", {"mode": "abort"}, "pr_0000000000000001", 0, staleness="none")
    assert h.wait(60) and h.state == "lost"
    assert debug_client.wait_ready(120) and debug_client.pid != pid
    assert debug_client.call("hello", {}, "pr_0000000000000001", 0)["blender_version"]


def test_import_export_roundtrip_and_rejections(session, tmp_path):
    c, cam = small_scene(session)
    m = session.editor.create_material("Red", base_color=[0.8, 0.05, 0.05], roughness=0.3)
    session.editor.assign_material([c], m)
    glb = tmp_path / "x.glb"
    ex = session.export(glb, "glb", [c])
    assert glb.is_file() and ex["objects"] == 1 and ex["notes"]
    obj = tmp_path / "x.obj"
    session.export(obj, "obj", [c])
    assert obj.is_file()
    other = AppSession(session.engine_config, register_session=False)
    other.ensure_engine()
    try:
        rep = other.import_model(glb)
        assert rep.ok and len(rep.object_ids) == 1
        mat = other.doc.materials[rep.material_ids[0]]
        assert mat.values["base_color"] == pytest.approx([0.8, 0.05, 0.05], abs=0.01)
        rep = other.import_model(obj)
        assert rep.ok and rep.units["declared"].startswith("none declared")
        bad = tmp_path / "bad.obj"
        bad.write_text("this is not an obj file\n")
        rev = other.doc.revision
        rep = other.import_model(bad)
        assert not rep.ok and other.doc.revision == rev
    finally:
        other.close()
