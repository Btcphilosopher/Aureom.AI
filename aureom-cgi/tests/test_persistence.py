import json
import math
import os
import struct
from pathlib import Path

import pytest

from aureom_cgi.app.session import AppSession
from aureom_cgi.core.imageio import write_png
from aureom_cgi.core.primitives import generate
from aureom_cgi.project import assets as A
from aureom_cgi.project import recovery as R
from aureom_cgi.project.store import ProjectError, load_project, read_manifest, save_project


def sample_session(tmp_path):
    s = AppSession(engine_config=None, register_session=False)
    ed = s.editor
    c = ed.add_primitive("cube", "Box", location=[0, 0, 1])
    ed.add_modifier(c, "bevel", width=0.05)
    ed.add_mesh("Terrain", generate("torus"), material_slots=[ed.create_material("Ground")])
    cam = ed.add_camera()
    ed.save_viewpoint(cam, "A")
    ed.insert_keyframe(c, "transform.rotation", 1, [0, 0, 0])
    ed.insert_keyframe(c, "transform.rotation", 24, [0, 0, 360])
    tex = tmp_path / "tex.png"
    write_png(tex, 4, 4, [200] * 48, 3)
    s.editor.set_material(next(iter(s.doc.materials)), base_color_texture=s.import_texture(tex))
    return s


def test_save_reopen_consistency(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    assert not s.dirty
    res = load_project(p)
    assert res.document.to_dict() == s.doc.to_dict()
    assert not res.missing_assets and not res.warnings
    m = read_manifest(p)
    assert m["format_version"] == 2 and m["generation"] == 1 and len(m["checksums"]) == 4
    a = next(iter(s.doc.assets.values()))
    assert not Path(a.path).is_absolute() and (p / a.path).is_file()      # copied into the project on save


def test_atomic_save_crash_keeps_previous_generation(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    saved = load_project(p).document.to_dict()
    s.editor.add_primitive("sphere", "Unsaved")
    for step in ("geometry", "data"):
        with pytest.raises(ProjectError, match="simulated crash"):
            save_project(s.doc, p, fail_after=step)
        assert load_project(p).document.to_dict() == saved
    s.save(p)                                      # the next real save succeeds past the orphan generation
    assert "Unsaved" in {o.name for o in load_project(p).document.objects.values()}


def test_damaged_generation_falls_back_to_previous(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    s.editor.add_primitive("cone", "Second")
    s.save(p)
    m = read_manifest(p)
    (p / m["files"]["scene"]).write_text('{"truncated": ')
    res = load_project(p)
    assert res.recovered_generation == 1 and "Second" not in {o.name for o in res.document.objects.values()}
    assert any("recovered generation" in w for w in res.warnings)


def test_schema_violations_and_newer_formats_are_rejected(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    m = read_manifest(p)
    scene_file = p / m["files"]["scene"]
    data = json.loads(scene_file.read_text())
    oid = next(iter(data["objects"]))
    data["objects"][oid]["transform"]["location"] = [0, 0]
    raw = json.dumps(data).encode()
    scene_file.write_bytes(raw)
    import hashlib
    m["checksums"][m["files"]["scene"]] = hashlib.sha256(raw).hexdigest()
    (p / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ProjectError, match="schema"):
        load_project(p)
    m["format_version"] = 99
    (p / "manifest.json").write_text(json.dumps(m))
    with pytest.raises(ProjectError, match="newer"):
        load_project(p)
    with pytest.raises(ProjectError):
        load_project(tmp_path / "nothing.aureomcgi")


def test_project_data_is_json_only(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    for f in p.rglob("*.json"):
        json.loads(f.read_text())                  # every data file is plain JSON
    assert not list(p.rglob("*.pkl")) and not list(p.rglob("*.pickle")) and not list(p.rglob("*.py"))


def test_migration_from_format_1(tmp_path):
    p = tmp_path / "Old.aureomcgi"
    p.mkdir()
    v1 = {"format": "aureom.cgi.project", "format_version": 1, "project_id": "pr_00000000000000aa", "name": "Old",
          "scene": {"objects": {"ob_00000000000000a1": {
              "id": "ob_00000000000000a1", "name": "Cube", "type": "mesh",
              "transform": {"location": [1, 2, 3], "rotation_euler": [0, 0, math.pi / 2], "scale": [1, 1, 1]},
              "mesh": {"source": {"kind": "primitive", "primitive": "cube", "params": {}}, "modifiers": [],
                       "shading": "flat", "material_slots": [None]}}},
              "materials": {}, "collections": {}, "active_camera": None},
          "animation": {"fps": 29.97, "frame_start": 1, "frame_end": 30, "tracks": {"tr_00000000000000b1": {
              "id": "tr_00000000000000b1", "target_id": "ob_00000000000000a1", "property": "transform.rotation_euler",
              "keys": [{"frame": 1, "value": [0, 0, 0], "interpolation": "linear"},
                       {"frame": 30, "value": [0, 0, math.pi], "interpolation": "linear"}]}}}}
    (p / "project.json").write_text(json.dumps(v1))
    res = load_project(p)
    d = res.document
    assert res.migrated_from == 1
    assert d.objects["ob_00000000000000a1"].transform.rotation == pytest.approx([0, 0, 90])
    assert (d.timeline["fps_num"], d.timeline["fps_den"]) == (30000, 1001)
    assert d.tracks["tr_00000000000000b1"].property == "transform.rotation"
    assert d.tracks["tr_00000000000000b1"].keys[-1]["value"] == pytest.approx([0, 0, 180])
    save_project(d, p)
    assert read_manifest(p)["format_version"] == 2 and load_project(p).migrated_from is None


# ------------------------------------------------------------ assets
def test_missing_detection_and_relink(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    a = next(iter(s.doc.assets.values()))
    (p / a.path).rename(tmp_path / "moved.png")
    report = s.missing_assets()
    assert len(report) == 1 and report[0]["status"] == "missing" and report[0]["used_by"]
    assert load_project(p).missing_assets[0]["asset_id"] == a.id
    cand = A.relink_candidate(a, tmp_path)
    assert cand == tmp_path / "tex.png"            # found by name, confirmed by identical SHA-256
    fields = A.prepare_relink(a, tmp_path / "moved.png", p)
    s.editor.relink_asset(a.id, fields["path"], fields["sha256"], fields["size_bytes"], fields["info"])
    assert not s.missing_assets()


def test_asset_import_validation_and_dedupe(tmp_path):
    root = tmp_path / "P.aureomcgi"
    root.mkdir()
    png = tmp_path / "a.png"
    write_png(png, 8, 4, [10] * 96, 3)
    a1 = A.import_asset_file(png, "image", root)
    a2 = A.import_asset_file(png, "image", root)
    assert a1.path == a2.path and a1.info["width"] == 8 and a1.info["height"] == 4
    (tmp_path / "fake.png").write_bytes(b"not an image at all")
    with pytest.raises(A.AssetError):
        A.import_asset_file(tmp_path / "fake.png", "image", root)
    (tmp_path / "x.tga").write_bytes(b"\x00" * 10)
    with pytest.raises(A.AssetError, match="PNG or JPEG"):
        A.import_asset_file(tmp_path / "x.tga", "image", root)


def _glb(json_obj, total_len=None):
    js = json.dumps(json_obj).encode()
    js += b" " * (-len(js) % 4)
    body = struct.pack("<II", len(js), 0x4E4F534A) + js
    return b"glTF" + struct.pack("<II", 2, total_len or 12 + len(body)) + body


def test_model_file_checks(tmp_path):
    ok = tmp_path / "ok.glb"
    ok.write_bytes(_glb({"asset": {"version": "2.0"}}))
    assert A.check_model_file(ok).ok
    trunc = tmp_path / "t.glb"
    trunc.write_bytes(_glb({"asset": {"version": "2.0"}}, total_len=9999))
    assert not A.check_model_file(trunc).ok
    for uri, code in (("../secret.bin", "unsafe_reference"), ("/etc/passwd", "unsafe_reference"),
                      ("https://example.com/x.bin", "unsafe_reference"), ("missing.bin", "missing_companion")):
        g = tmp_path / "m.gltf"
        g.write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": uri, "byteLength": 4}]}))
        c = A.check_model_file(g)
        assert not c.ok and c.diagnostics[0]["code"] == code
    obj = tmp_path / "b.obj"
    obj.write_bytes(b"\x00\x01binary")
    assert not A.check_model_file(obj).ok
    big = tmp_path / "big.glb"
    big.write_bytes(_glb({"asset": {"version": "2.0"}}))
    assert not A.check_model_file(big, max_bytes=8).ok
    with pytest.raises(A.AssetError):
        A.check_model_file(tmp_path / "x.fbx")


# ------------------------------------------------------------ autosave / recovery
def test_autosave_and_crash_recovery(tmp_path):
    s = sample_session(tmp_path)
    p = tmp_path / "P.aureomcgi"
    s.save(p)
    crashed = AppSession(engine_config=None)          # registers a session record
    crashed.open_project(p)
    crashed.editor.add_primitive("torus", "After save")
    crashed.autosave_tick(force=True)
    rec = json.loads(crashed.record.path.read_text())
    rec["pid"] = 2 ** 22 + 12345                      # a process id that is not running: simulated crash
    crashed.record.path.write_text(json.dumps(rec))
    fresh = AppSession(engine_config=None)
    cands = R.find_recoverable(fresh.record.session_id)
    assert len(cands) == 1 and cands[0].project_path == p
    res = fresh.recover(cands[0])
    assert "After save" in {o.name for o in fresh.doc.objects.values()}
    assert fresh.dirty and fresh.path == p
    assert not R.find_recoverable(fresh.record.session_id)       # handled
    fresh.close()


def test_clean_exit_and_up_to_date_autosave_are_not_offered(tmp_path):
    s = AppSession(engine_config=None)
    s.editor.add_primitive("cube")
    s.autosave_tick(force=True)
    s.close()                                          # clean exit removes the session record
    other = AppSession(engine_config=None)
    assert not R.find_recoverable(other.record.session_id)
    other.close()


def test_autosave_due_logic():
    from aureom_cgi.core.scene import Document
    a = R.Autosaver(interval_s=60)
    d = Document()
    assert not a.due(d, dirty=True, now=a.last_time + 10)
    d.revision = 5
    assert a.due(d, dirty=True, now=a.last_time + 61)
    assert not a.due(d, dirty=False, now=a.last_time + 61)
