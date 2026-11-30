import random
from fractions import Fraction

import pytest

from aureom_cgi.core import animation as A
from aureom_cgi.core import procedural
from aureom_cgi.core.scene import SceneError
from aureom_cgi.demo.assets import heightmap_png


def keys(*spec):
    return [{"frame": f, "value": v, "interpolation": i} for f, v, i in spec]


def test_hold_linear_and_extrapolation():
    k = keys((10, 0.0, "linear"), (20, 10.0, "constant"), (30, 50.0, "linear"))
    assert A.evaluate_keys(k, 0) == 0.0          # before first key: hold
    assert A.evaluate_keys(k, 15) == 5.0
    assert A.evaluate_keys(k, 25) == 10.0        # constant = hold until next key
    assert A.evaluate_keys(k, 30) == 50.0
    assert A.evaluate_keys(k, 99) == 50.0        # after last key: hold


@pytest.mark.parametrize("mode", ["ease_in", "ease_out", "ease_in_out"])
def test_easing_curves_are_monotonic_and_hit_endpoints(mode):
    vals = [A.ease(t / 100, mode) for t in range(101)]
    assert vals[0] == pytest.approx(0) and vals[-1] == pytest.approx(1)
    assert all(b >= a - 1e-12 for a, b in zip(vals, vals[1:]))
    if mode == "ease_in":
        assert vals[50] < 0.5
    if mode == "ease_out":
        assert vals[50] > 0.5
    if mode == "ease_in_out":
        assert vals[50] == pytest.approx(0.5)


def test_rotation_is_per_component_euler_degrees_allowing_multiple_turns():
    k = keys((1, [0.0, 0.0, 0.0], "linear"), (11, [0.0, 0.0, 720.0], "linear"))
    assert A.evaluate_keys(k, 6) == pytest.approx([0, 0, 360])


def test_absolute_evaluation_is_order_independent():
    tracks = [{"target_id": "x", "property": "transform.location", "enabled": True,
               "keys": keys((1, [0, 0, 0], "ease_in_out"), (50, [5, 1, 2], "linear"), (90, [0, 3, 0], "constant"))}]
    frames = list(range(0, 100))
    ref = {f: A.evaluate_tracks(tracks, f) for f in frames}
    rnd = frames[:]
    random.Random(4).shuffle(rnd)
    for f in rnd:
        assert A.evaluate_tracks(tracks, f) == ref[f]


def test_apply_to_scene_dict_does_not_mutate_input(doc_editor):
    doc, ed = doc_editor
    c = ed.add_primitive("cube")
    ed.insert_keyframe(c, "transform.location", 1, [0, 0, 0])
    ed.insert_keyframe(c, "transform.location", 11, [10, 0, 0])
    m = ed.create_material("M")
    ed.insert_keyframe(m, "material.emission_strength", 1, 0.0)
    ed.insert_keyframe(m, "material.emission_strength", 11, 10.0)
    ed.insert_keyframe("world", "world.strength", 1, 1.0)
    ed.insert_keyframe("world", "world.strength", 11, 3.0)
    snap = doc.to_dict()
    ev = A.apply_to_scene_dict(snap, 6)
    assert ev["objects"][c]["transform"]["location"] == pytest.approx([5, 0, 0])
    assert ev["materials"][m]["emission_strength"] == pytest.approx(5.0)
    assert ev["settings"]["world"]["strength"] == pytest.approx(2.0)
    assert snap["objects"][c]["transform"]["location"] == [0, 0, 0]


def test_rational_frame_rates_and_playback_clock():
    assert A.fps_fraction(24000, 1001) == Fraction(24000, 1001)
    assert A.frame_to_seconds(1 + 24000, 1, 24000, 1001) == Fraction(1001, 1)
    assert A.seconds_to_frame(1.0, 1, 24, 1) == 25
    assert A.playback_frame(0.0, 1, 48, 24, 1, loop=True) == (1, False)
    assert A.playback_frame(2.0, 1, 48, 24, 1, loop=True) == (1, False)          # wrapped exactly
    assert A.playback_frame(2.5, 1, 48, 24, 1, loop=False) == (48, True)
    # a slow viewport skips frames rather than slowing time: 1.0 s is always frame 25 at 24 fps
    assert A.playback_frame(1.0, 1, 100, 24, 1, loop=False)[0] == 25
    assert A.playback_frame(1.0, 1, 100, 30000, 1001, loop=False)[0] == 30


def test_procedural_tools_are_reproducible(doc_editor, tmp_path):
    doc, ed = doc_editor
    src = ed.add_primitive("cube", "Pillar")
    g1 = procedural.run_tool(ed, "circular_array", {"source_id": src, "count": 6, "radius": 2.0}, seed=1)
    first = {o: doc.get_dict("objects", o) for o in doc.generators[g1].object_ids}
    procedural.regenerate(ed, g1)
    assert {o: doc.get_dict("objects", o) for o in doc.generators[g1].object_ids} == first
    procedural.regenerate(ed, g1, {"count": 4})
    assert len(doc.generators[g1].object_ids) == 3
    ed.history.undo()
    assert len(doc.generators[g1].object_ids) == 5
    fa = procedural.run_tool(ed, "facade", {"bays": 4, "floors": 3}, seed=42)
    fb_doc_ids = sorted(doc.generators[fa].object_ids)
    lit_a = sorted(doc.objects[o].mesh.material_slots[0] for o in fb_doc_ids if doc.objects[o].mesh)
    procedural.regenerate(ed, fa)
    assert sorted(doc.generators[fa].object_ids) == fb_doc_ids
    assert sorted(doc.objects[o].mesh.material_slots[0] for o in fb_doc_ids if doc.objects[o].mesh) == lit_a
    procedural.regenerate(ed, fa, seed=43)
    assert doc.generators[fa].seed == 43


def test_procedural_failure_rolls_back(doc_editor):
    doc, ed = doc_editor
    n = len(doc.objects)
    with pytest.raises(SceneError):
        procedural.run_tool(ed, "linear_array", {"source_id": "ob_0000000000000000"})
    with pytest.raises(SceneError):
        procedural.run_tool(ed, "terrain", {"heightmap_path": "/nonexistent.png"})
    assert len(doc.objects) == n and not ed.history.in_gesture


def test_turntable_and_terrain(doc_editor, tmp_path):
    doc, ed = doc_editor
    c = ed.add_primitive("cube", location=[1, 0, 0])
    g = procedural.run_tool(ed, "turntable", {"target_id": c, "frame_start": 1, "frame_end": 48})
    pivot = doc.generators[g].object_ids[0]
    assert doc.objects[c].parent_id == pivot
    v = doc.animated_values(25)[(pivot, "transform.rotation")]
    assert v[2] == pytest.approx(180.0)
    hm = heightmap_png(tmp_path / "h.png", 32)
    t = procedural.run_tool(ed, "terrain", {"heightmap_path": str(hm), "size": 4.0, "height": 1.0, "resolution": 16})
    terrain = doc.objects[doc.generators[t].object_ids[0]]
    assert terrain.mesh.source["kind"] == "mesh"
    blob = doc.meshes[terrain.mesh.source["mesh_id"]]
    assert blob["vertex_count"] == 17 * 17
