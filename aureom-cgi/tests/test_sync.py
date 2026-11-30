"""Explicit viewport-geometry synchronisation and stale-result rejection."""
import base64
import struct
from types import SimpleNamespace

from aureom_cgi.core.editor import Editor
from aureom_cgi.core.scene import Document
from aureom_cgi.engine.sync import GeometrySync, geometry_fingerprint


def setup():
    doc = Document()
    ed = Editor(doc)
    body = ed.add_primitive("cube")
    cutter = ed.add_primitive("cylinder", location=[0, 0, 0.5])
    plain = ed.add_primitive("sphere", location=[3, 0, 0])
    ed.add_modifier(body, "bevel", width=0.05)
    ed.add_modifier(body, "boolean", operand_id=cutter)
    return doc, ed, body, cutter, plain


def test_fingerprint_ignores_independent_transforms_but_tracks_dependencies():
    doc, ed, body, cutter, plain = setup()
    fp = geometry_fingerprint(doc, body)
    ed.translate([body, cutter], [5, 0, 0])            # moving both keeps the relative transform
    assert geometry_fingerprint(doc, body) == fp
    ed.set_transform(cutter, location=[5, 0, 0.7])     # moving only the operand changes the result
    assert geometry_fingerprint(doc, body) != fp
    fp2 = geometry_fingerprint(doc, body)
    ed.set_primitive_params(cutter, radius=0.3)        # the operand's own geometry matters too
    assert geometry_fingerprint(doc, body) != fp2
    m = doc.objects[body].mesh.modifiers[0]
    ed.set_modifier(body, m.id, width=0.07)
    assert geometry_fingerprint(doc, body) != fp2


def fake_item(oid, fp):
    pos = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    return {"id": oid, "fingerprint": fp, "vertex_count": 3, "face_count": 1, "bounds": None,
            "positions": base64.b64encode(pos).decode(), "normals": base64.b64encode(pos).decode(),
            "material_indices": base64.b64encode(struct.pack("<i", 0)).decode()}


def test_results_apply_only_when_the_fingerprint_still_matches():
    doc, ed, body, cutter, plain = setup()
    sent = []
    sync = GeometrySync(lambda: doc, lambda objs, frame, done: sent.append((objs, done)) or "h", lambda: {})
    mesh, status = sync.mesh_for(body)
    assert status == "evaluating" and mesh.source == "local"             # base-mesh proxy meanwhile
    assert sync.mesh_for(plain)[1] == "exact"                             # no modifiers: tessellated locally
    sync.request(1)
    objs, done = sent[0]
    assert [o["id"] for o in objs] == [body]
    assert sync.request(1) is None                                        # already in flight: not re-requested
    ed.set_transform(cutter, location=[0, 0, 0.9])                        # edit while the engine works
    done(SimpleNamespace(state="completed", result={"meshes": [fake_item(body, objs[0]["fingerprint"])],
                                                     "diagnostics": []}, error=None))
    assert sync.rejected == 1 and sync.applied == 0
    assert sync.mesh_for(body)[1] == "evaluating"                         # stale result was not applied
    sync.request(1)
    objs2, done2 = sent[1]
    done2(SimpleNamespace(state="completed", result={"meshes": [fake_item(body, objs2[0]["fingerprint"])],
                                                      "diagnostics": []}, error=None))
    mesh, status = sync.mesh_for(body)
    assert status == "evaluated" and mesh.source == "engine" and sync.applied == 1


def test_undo_reuses_cached_geometry():
    doc, ed, body, cutter, plain = setup()
    sent = []
    sync = GeometrySync(lambda: doc, lambda objs, frame, done: sent.append((objs, done)) or "h", lambda: {})
    sync.request(1)
    objs, done = sent[0]
    done(SimpleNamespace(state="completed", result={"meshes": [fake_item(body, objs[0]["fingerprint"])],
                                                     "diagnostics": []}, error=None))
    ed.set_modifier(body, doc.objects[body].mesh.modifiers[0].id, width=0.2)
    assert sync.mesh_for(body)[1] == "evaluating"
    ed.history.undo()                                                     # back to a known fingerprint
    assert sync.mesh_for(body)[1] == "evaluated"


def test_engine_failure_is_reported_per_object():
    doc, ed, body, cutter, plain = setup()
    sent = []
    sync = GeometrySync(lambda: doc, lambda objs, frame, done: sent.append((objs, done)) or "h", lambda: {})
    sync.request(1)
    sent[0][1](SimpleNamespace(state="lost", result=None, error={"message": "engine worker exited"}))
    assert sync.mesh_for(body)[1] == "error" and "exited" in sync.errors[body]
