import json

import pytest

from aureom_cgi.core import math3d
from aureom_cgi.core.editor import Editor
from aureom_cgi.core.history import History
from aureom_cgi.core.ids import IdFactory, is_valid_id
from aureom_cgi.core.scene import Document, SceneError


def build(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube", "Box", location=[1, 0, 0])
    s = ed.add_primitive("sphere", "Ball", location=[0, 2, 0])
    mat = ed.create_material("Paint", preset="painted_metal")
    ed.assign_material([c], mat)
    ed.add_modifier(c, "bevel", width=0.05)
    cam = ed.add_camera()
    ed.insert_keyframe(c, "transform.location", 1)
    ed.insert_keyframe(c, "transform.location", 10, [3, 0, 0])
    return doc, ed, c, s, mat, cam


# ------------------------------------------------------------ serialisation / ids
def test_serialisation_roundtrip_is_exact(doc_editor):
    doc, ed, *_ = build(doc_editor)
    d = doc.to_dict()
    again = Document.from_dict(json.loads(json.dumps(d)))
    assert again.to_dict() == d


def test_ids_are_stable_and_independent_of_names(doc_editor):
    doc, ed, c, *_ = build(doc_editor)
    assert is_valid_id(c, "object")
    ed.rename("objects", c, "Renamed Box")
    assert c in doc.objects and doc.objects[c].name == "Renamed Box"
    mapping = ed.duplicate_objects([c])
    assert mapping[c] != c and is_valid_id(mapping[c], "object")
    assert doc.objects[mapping[c]].name == "Renamed Box.001"
    dup_mods = doc.objects[mapping[c]].mesh.modifiers
    assert dup_mods[0].id != doc.objects[c].mesh.modifiers[0].id
    assert len(doc.tracks_for(mapping[c])) == 1               # animation duplicated with new ids


def test_seeded_ids_are_reproducible():
    a, b = IdFactory("seed"), IdFactory("seed")
    assert [a.new("object") for _ in range(3)] == [b.new("object") for _ in range(3)]


def test_invalid_patch_is_atomic(doc_editor):
    doc, ed, c, *_ = build(doc_editor)
    rev = doc.revision
    with pytest.raises(SceneError):
        ed.set_transform(c, scale=[1, 0, 1])
    with pytest.raises(SceneError):
        ed.add_modifier(c, "bevel", width=-1)
    assert doc.revision == rev


# ------------------------------------------------------------ parenting
def test_parenting_keeps_world_transform_and_prevents_cycles(doc_editor):
    doc, ed, c, s, *_ = build(doc_editor)
    ed.set_transform(s, rotation=[0, 0, 45], scale=[2, 2, 2])
    before = doc.world_matrix(c)
    ed.set_parent([c], s, keep_transform=True)
    assert math3d.mat_close(doc.world_matrix(c), before, 1e-9)
    with pytest.raises(SceneError, match="cycle"):
        ed.set_parent([s], c)
    with pytest.raises(SceneError, match="cycle"):
        ed.set_parent([c], c)
    ed.set_parent([c], None, keep_transform=True)
    assert math3d.mat_close(doc.world_matrix(c), before, 1e-9)


def test_parenting_under_non_uniform_scale_reports_shear(doc_editor):
    doc, ed, c, s, *_ = build(doc_editor)
    ed.set_transform(s, scale=[1, 3, 1])
    ed.set_transform(c, rotation=[0, 0, 30])
    with pytest.raises(SceneError, match="shear"):
        ed.set_parent([c], s, keep_transform=True)
    ed.set_parent([c], s, keep_transform=False)          # explicit choice is allowed
    assert doc.objects[c].parent_id == s


def test_world_matrix_composes_parent_chain(doc_editor):
    doc, ed = doc_editor
    a = ed.add_empty("A", location=[1, 0, 0])
    b = ed.add_empty("B", location=[0, 1, 0], parent_id=a)
    ed.set_transform(a, rotation=[0, 0, 90])
    w = doc.world_matrix(b)
    assert (w[0][3], w[1][3], w[2][3]) == pytest.approx((0, 0, 0), abs=1e-12)


def test_delete_reparents_children_and_cleans_references(doc_editor):
    doc, ed, c, s, mat, cam = build(doc_editor)
    child = ed.add_primitive("cone", "Child", location=[0, 0, 3])
    ed.set_parent([child], c)
    ed.add_modifier(s, "boolean", operand_id=c)
    w = doc.world_matrix(child)
    ed.delete_objects([c])
    assert doc.objects[child].parent_id is None
    assert math3d.mat_close(doc.world_matrix(child), w, 1e-9)
    assert doc.objects[s].mesh.modifiers[0].params["operand_id"] is None
    assert not doc.tracks_for(c)
    ed.delete_objects([cam])
    assert doc.active_camera_id is None
    ed.history.undo()
    assert doc.active_camera_id == cam


def test_locked_objects_reject_edits(doc_editor):
    doc, ed, c, *_ = build(doc_editor)
    ed.set_flag([c], "locked", True)
    for fn in (lambda: ed.set_transform(c, location=[0, 0, 1]), lambda: ed.delete_objects([c]),
               lambda: ed.add_modifier(c, "solidify")):
        with pytest.raises(SceneError, match="locked"):
            fn()


def test_collections_membership(doc_editor):
    doc, ed, c, s, *_ = build(doc_editor)
    col = ed.add_collection("Props")
    ed.set_collection_membership([c, s], col, "move")
    assert doc.objects[c].collection_ids == [col]
    col2 = ed.add_collection("Hero")
    ed.set_collection_membership([c], col2, "link")
    assert doc.objects[c].collection_ids == [col, col2]
    ed.delete_collection(col)
    assert doc.objects[c].collection_ids == [col2] and doc.objects[s].collection_ids == []


# ------------------------------------------------------------ undo / redo
def test_undo_redo_every_command_kind(doc_editor):
    doc, ed = doc_editor
    snapshots = [doc.to_dict()]

    def record():
        d = doc.to_dict()
        d.pop("revision")
        snapshots.append(d)
    c = ed.add_primitive("cube"); record()
    ed.set_transform(c, location=[1, 2, 3]); record()
    p = ed.add_empty("P"); record()
    ed.set_parent([c], p); record()
    m = ed.create_material("M"); record()
    ed.assign_material([c], m); record()
    ed.set_material(m, roughness=0.9); record()
    md = ed.add_modifier(c, "bevel"); record()
    ed.set_modifier(c, md, width=0.1); record()
    ed.insert_keyframe(c, "transform.location", 5); record()
    cam = ed.add_camera(); record()
    ed.set_camera(cam, focal_length_mm=85); record()
    ed.delete_objects([p]); record()
    n = len(snapshots) - 1
    for i in range(n, 0, -1):
        ed.history.undo()
        d = doc.to_dict()
        d.pop("revision")
        expect = dict(snapshots[i - 1])
        expect.pop("revision", None)
        assert d == expect, f"undo step {i}"
    for i in range(1, n + 1):
        ed.history.redo()
        d = doc.to_dict()
        d.pop("revision")
        assert d == snapshots[i], f"redo step {i}"


def test_revision_never_decreases_on_undo(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube")
    r1 = doc.revision
    ed.history.undo()
    assert doc.revision > r1 and c not in doc.objects


def test_gesture_groups_into_one_entry_and_cancel_restores(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube")
    n = len(ed.history.undo_stack)
    ed.history.begin_gesture("Drag")
    for x in range(10):
        ed.set_transform(c, location=[x * 0.1, 0, 0])
    ed.history.end_gesture()
    assert len(ed.history.undo_stack) == n + 1
    assert doc.objects[c].transform.location == [0.9, 0, 0]
    ed.history.undo()
    assert doc.objects[c].transform.location == [0, 0, 0]
    ed.history.begin_gesture("Drag")
    ed.set_transform(c, location=[5, 5, 5])
    ed.history.cancel_gesture()
    assert doc.objects[c].transform.location == [0, 0, 0] and len(ed.history.undo_stack) == n


def test_merge_key_merges_consecutive_edits(doc_editor):
    doc, ed = doc_editor
    t = [0.0]
    ed.history.clock = lambda: t[0]
    c = ed.add_primitive("cube")
    n = len(ed.history.undo_stack)
    for v in range(5):
        t[0] += 0.2
        ed.set_transform(c, location=[v, 0, 0], merge_key="x")
    assert len(ed.history.undo_stack) == n + 1
    t[0] += 5
    ed.set_transform(c, location=[9, 0, 0], merge_key="x")
    assert len(ed.history.undo_stack) == n + 2


def test_history_bounds():
    doc = Document()
    ed = Editor(doc, History(doc, max_entries=5))
    for _ in range(12):
        ed.add_primitive("cube")
    assert len(ed.history.undo_stack) == 5 and ed.history.trimmed == 7
    doc2 = Document()
    ed2 = Editor(doc2, History(doc2, max_bytes=4000))
    for _ in range(20):
        ed2.add_primitive("sphere")
    assert ed2.history.total_bytes() <= 4000 or len(ed2.history.undo_stack) == 1


def test_dirty_tracking(doc_editor):
    doc, ed = doc_editor
    ed.history.mark_saved()
    assert not ed.history.is_dirty
    c = ed.add_primitive("cube")
    assert ed.history.is_dirty
    ed.history.undo()
    assert not ed.history.is_dirty


# ------------------------------------------------------------ editing operations
def test_modifier_stack_order_and_apply_prerequisites(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube")
    a = ed.add_modifier(c, "bevel")
    b = ed.add_modifier(c, "subdivision")
    ed.move_modifier(c, b, 0)
    assert [m.type for m in doc.objects[c].mesh.modifiers] == ["subdivision", "bevel"]
    with pytest.raises(SceneError, match="first modifier"):
        ed.apply_modifier(c, a, {"vertex_count": 8, "face_count": 6})
    with pytest.raises(SceneError, match="no geometry"):
        ed.apply_modifier(c, b, {"vertex_count": 0, "face_count": 0})
    ed.remove_modifier(c, b)
    assert len(doc.objects[c].mesh.modifiers) == 1


def test_boolean_prerequisites(doc_editor):
    doc, ed = doc_editor
    a = ed.add_primitive("cube")
    b = ed.add_primitive("sphere")
    L = ed.add_light("point")
    with pytest.raises(SceneError):
        ed.add_modifier(a, "boolean", operand_id=a)
    with pytest.raises(SceneError):
        ed.add_modifier(a, "boolean", operand_id=L)
    ed.add_modifier(a, "boolean", operand_id=b)
    assert doc.objects[b].render_visible is False          # operand hidden in render
    with pytest.raises(SceneError, match="cycle"):
        ed.add_modifier(b, "boolean", operand_id=a)


def test_transform_space_pivot_and_snap(doc_editor):
    doc, ed = doc_editor
    a = ed.add_primitive("cube", location=[1, 0, 0])
    b = ed.add_primitive("cube", location=[3, 0, 0])
    ed.set_transform(a, rotation=[0, 0, 90])
    ed.translate([a], [1, 0, 0], space="local")
    assert doc.objects[a].transform.location == pytest.approx([1, 1, 0])
    ed.translate([b], [0.123, 0, 0], space="world", snap=0.1)
    assert doc.objects[b].transform.location == pytest.approx([3.1, 0, 0])
    ed.scale([a, b], 2.0, pivot="median")
    assert ed.world_location(a)[0] < 1.0 and ed.world_location(b)[0] > 3.1
    before = ed.world_location(b)
    ed.rotate([b], [0, 0, 180], pivot="world_origin")
    assert ed.world_location(b) == pytest.approx((-before[0], -before[1], before[2]), abs=1e-9)
    assert doc.objects[b].transform.rotation[2] == pytest.approx(180.0) or \
        doc.objects[b].transform.rotation[2] == pytest.approx(-180.0)


def test_camera_tools(doc_editor):
    doc, ed = doc_editor
    t = ed.add_primitive("cube", location=[0, 0, 1])
    cam = ed.add_camera(location=[5, 0, 1])
    ed.look_at(cam, t)
    R = math3d.euler_xyz_to_mat3(doc.objects[cam].transform.rotation)
    assert [-R[i][2] for i in range(3)] == pytest.approx([-1, 0, 0], abs=1e-9)
    vp = ed.save_viewpoint(cam, "Side")
    ed.align_camera_to_view(cam, [0, -3, 2], [70, 0, 0], 35.0)
    assert doc.objects[cam].camera["focal_length_mm"] == 35.0
    ed.apply_viewpoint(vp)
    assert doc.objects[cam].transform.location == pytest.approx([5, 0, 1])
    ed.reset_camera(cam)
    assert doc.objects[cam].camera["focal_length_mm"] == 50.0
    with pytest.raises(SceneError):
        ed.set_camera(cam, clip_start=10, clip_end=1)


def test_three_point_lighting_creates_aimed_lights(doc_editor):
    doc, ed = doc_editor
    ids = ed.add_three_point_lighting(center=(0, 0, 0.5), size=1.0)
    assert [doc.objects[i].light["kind"] for i in ids] == ["area", "area", "spot"]
    for i in ids:
        o = doc.objects[i]
        R = math3d.euler_xyz_to_mat3(o.transform.rotation)
        to_c = math3d.normalize(math3d.sub((0, 0, 0.5), o.transform.location))
        assert [-R[k][2] for k in range(3)] == pytest.approx(to_c, abs=1e-6)
    key, fill = doc.objects[ids[0]].light["power"], doc.objects[ids[1]].light["power"]
    assert 2.5 < key / fill < 3.5


def test_keyframe_edit_operations(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube")
    t = ed.insert_keyframe(c, "transform.location", 1, [0, 0, 0])
    ed.insert_keyframe(c, "transform.location", 10, [1, 0, 0])
    ed.insert_keyframe(c, "transform.location", 20, [2, 0, 0], "constant")
    ed.move_keyframes([(t, 10)], 5)
    assert [k["frame"] for k in doc.tracks[t].keys] == [1, 15, 20]
    ed.move_keyframes([(t, 15)], 5)                              # replaces the key at 20
    assert [k["frame"] for k in doc.tracks[t].keys] == [1, 20]
    ed.set_key_interpolation([(t, 1)], "ease_in_out")
    assert doc.tracks[t].keys[0]["interpolation"] == "ease_in_out"
    assert ed.copy_keyframes([(t, 1), (t, 20)]) == 2
    other = ed.add_primitive("sphere")
    ed.paste_keyframes(50, target_id=other)
    assert [k["frame"] for k in doc.find_track(other, "transform.location").keys] == [50, 69]
    ed.delete_keyframes([(t, 1), (t, 20)])
    assert t not in doc.tracks
    with pytest.raises(SceneError):
        ed.insert_keyframe(c, "transform.location", 1.5)
    with pytest.raises(SceneError):
        ed.insert_keyframe(c, "light.power", 1)
