"""Models over the API: versions, changes, import, export, review."""

from __future__ import annotations

import io
import json
import zipfile

import pytest

ADD = {"op": "add", "kind": "bus", "values": {"name": "New", "v_nom_kv": 33}}


def change(p, model_id, base, *operations):
    return p.post(f"/models/{model_id}/operations", json={"base_version": base, "operations": list(operations)})


def test_versions_are_kept(admin, model_id):
    assert change(admin, model_id, 1, ADD).json()["version"]["number"] == 2
    late = change(admin, model_id, 1, ADD)
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "conflict")
    assert admin.post(f"/models/{model_id}/undo").status_code == 200
    listed = admin.get(f"/models/{model_id}/versions").json()
    assert [v["number"] for v in listed] == [3, 2, 1]
    assert listed[0]["digest"] == listed[2]["digest"] != listed[1]["digest"]
    old = admin.get(f"/models/{model_id}?version=2").json()
    assert any(c["name"] == "New" for c in old["version"]["document"]["components"].values())
    assert admin.get(f"/models/{model_id}/compare?old=1&new=2").json()[0]["kind"] == "bus"
    assert admin.post(f"/models/{model_id}/restore", json={"version": 2}).json()["version"]["number"] == 4


def test_a_refused_change_changes_nothing(admin, model_id):
    before = admin.get(f"/models/{model_id}").json()["version"]
    r = change(admin, model_id, 1, ADD, {"op": "update", "id": "nowhere", "values": {"name": "x"}})
    assert r.status_code == 422 and "nowhere" in r.json()["detail"]["message"]
    assert admin.get(f"/models/{model_id}").json()["version"] == before


@pytest.mark.parametrize("key", ["british_region", "network_132kv", "microgrid", "feeder_11kv", "empty"])
def test_templates(admin, key):
    keys = [x["key"] for x in admin.get("/catalogue").json()["templates"]]
    if key == "empty":
        assert len(keys) >= 4
        assert admin.post("/models", json={"template": "nonsense"}).status_code == 404
        return
    if key not in keys:
        pytest.skip(f"{key} is not a template")
    r = admin.post("/models", json={"template": key})
    assert r.status_code == 201 and r.json()["model"]["synthetic"]
    assert not [f for f in r.json()["validation"] if f["level"] == "error"]


def test_interchange(admin, model_id):
    made = {f: admin.get(f"/models/{model_id}/export?format={f}") for f in ("json", "matpower", "csv", "pandapower", "geojson")}
    assert all(r.status_code == 200 for r in made.values())
    again = admin.post("/models/import", files={"file": ("copy.json", made["json"].content)}, data={"name": "Copy"}).json()
    first = admin.get(f"/models/{model_id}").json()
    assert again["version"]["document"]["components"] == first["version"]["document"]["components"]
    case = admin.post("/models/import", files={"file": ("case.m", made["matpower"].content)})
    assert case.status_code == 201, case.text
    with zipfile.ZipFile(io.BytesIO(made["csv"].content)) as z:
        assert any(n.startswith("bus") for n in z.namelist())
    assert json.loads(made["geojson"].content)["type"] == "FeatureCollection"
    assert admin.post("/models/import", files={"file": ("x.bin", b"\xff\xfe\x00")}).status_code == 422
    assert admin.post("/models/import", files={"file": ("x.txt", b"hello")}).status_code == 422


def test_assets_follow_the_model(admin, model_id):
    before = admin.get(f"/models/{model_id}/assets").json()
    change(admin, model_id, 1, ADD)
    after = admin.get(f"/models/{model_id}/assets?search=New").json()
    assert len(after) == 1 and after[0]["kind"] == "bus"
    assert len(admin.get(f"/models/{model_id}/assets").json()) == len(before) + 1


def test_maturity(admin, join, model_id):
    """A passing simulation earns `simulated`. Everything above that is a person's decision, one level after another."""
    maturity = lambda: admin.get(f"/models/{model_id}").json()["version"]["maturity"]  # noqa: E731
    assert maturity() in ("conceptual", "preliminary")
    review = lambda p, level, **k: p.post(f"/models/{model_id}/reviews", json={"version": 1, "level": level, "decision": "approved", "comment": "Checked against the drawings", **k})  # noqa: E731
    assert review(admin, "validated").status_code == 422
    run = admin.post("/runs", json={"study": "grid.power_flow", "model_id": model_id}).json()["id"]
    assert admin.get(f"/runs/{run}").json()["verdict"] == "pass"
    assert maturity() == "simulated"
    reviewer = join("reviewer")
    assert review(reviewer, "certified").status_code == 422, "levels cannot be skipped"
    assert review(reviewer, "validated").status_code == 201
    assert maturity() == "validated"
    assert review(admin, "independently_reviewed").status_code == 403, "the author is not independent"
    change(admin, model_id, 1, ADD)
    assert maturity() != "validated", "a change starts again"


def test_maintenance(admin, model_id):
    asset = admin.get(f"/models/{model_id}/assets").json()[0]["component_id"]
    r = admin.post(f"/models/{model_id}/maintenance", json={"component_id": asset, "kind": "inspection", "description": "Yearly"})
    assert r.status_code == 201, r.text
    assert admin.patch(f"/models/{model_id}/maintenance/{r.json()['id']}", json={"state": "done"}).json()["state"] == "done"
    assert admin.post(f"/models/{model_id}/maintenance", json={"component_id": "nowhere", "kind": "inspection", "description": "x"}).status_code == 404


def test_drafts_are_complete_and_say_what_is_assumed(admin, model_id):
    """Every kind of component can be drafted from its connections alone, and the draft can be added as it is."""
    doc = admin.get(f"/models/{model_id}").json()["version"]["document"]["components"].values()
    first = {k: [c["id"] for c in doc if c["kind"] == k] for k in ("bus", "line", "hydrogen_node")}
    volts = {c["id"]: c["v_nom_kv"] for c in doc if c["kind"] == "bus"}
    a = next(b for b in volts if list(volts.values()).count(volts[b]) > 1)
    same, other = next(b for b in volts if b != a and volts[b] == volts[a]), next(b for b in volts if volts[b] != volts[a])
    nodes = first["hydrogen_node"] or [admin.post(f"/models/{model_id}/draft", json={"kind": "hydrogen_node"}).json()["id"]]
    ends = {
        "substation": {}, "bus": {}, "hydrogen_node": {}, "line": {"bus_from": a, "bus_to": same}, "transformer": {"bus_hv": a, "bus_lv": other}, "hvdc_link": {"bus_from": a}, "switch": {"bus": a, "line": first["line"][0]},
        "hydrogen_store": {"node": nodes[0]}, "hydrogen_pipeline": {"node_from": nodes[0], "node_to": nodes[-1]},
    }  # fmt: skip
    for kind in admin.get("/catalogue").json()["components"]:
        got = admin.post(f"/models/{model_id}/draft", json={"kind": kind, "values": ends.get(kind, {"bus": a})})
        assert got.status_code == 200, (kind, got.json())
        assert got.json()["kind"] == kind and got.json()["name"]
    wind = admin.post(f"/models/{model_id}/draft", json={"kind": "wind_farm", "values": {"bus": a, "p_max_mw": 80}}).json()
    assert wind["p_max_mw"] == 80 and "p_max_mw" not in wind["assumed"] and "turbines" in wind["assumed"]
    assert admin.post(f"/models/{model_id}/draft", json={"kind": "line", "values": {"bus_from": a, "bus_to": other}}).status_code == 422
    assert admin.post(f"/models/{model_id}/draft", json={"kind": "load"}).status_code == 422


def test_imports_what_other_programs_write(admin):
    """Files in the wild fix voltages through their limits, give lines a ratio of one, and call 9900 MVA no limit."""
    case = """function mpc = small
mpc.baseMVA = 100;
mpc.bus = [
1 3 0 0 0 0 1 1 0 132 1 1.02 1.02;
2 1 50 10 0 0 1 1 0 132 1 1.1 0.9;
3 1 30 5 0 0 1 1 0 33 1 1.1 0.9;
];
mpc.gen = [
1 80 0 100 -100 1.02 100 1 200 0;
];
mpc.branch = [
1 2 0.01 0.05 0.02 100 0 0 1 0 1 -360 360;
2 3 0.005 0.1 -0.01 9900 0 0 1 0 1 -360 360;
];
"""
    made = admin.post("/models/import", files={"file": ("small.m", case.encode())})
    assert made.status_code == 201, made.text
    parts = made.json()["version"]["document"]["components"]
    assert parts["bus-1"]["v_min_pu"] == 0.9 and "v_min_pu" in parts["bus-1"]["assumed"]
    assert parts["line-1"]["kind"] == "line" and parts["trafo-2"]["vk_percent"] == pytest.approx(12, rel=0.01) and "sn_mva" in parts["trafo-2"]["assumed"]
    assert sum(c["q_mvar"] for c in parts.values() if c["kind"] == "shunt") == pytest.approx(-1)
    broken = admin.post("/models/import", files={"file": ("broken.m", case.replace("1 2 0.01 0.05 0.02 100", "1 2 0.01").encode())})
    assert broken.status_code == 422 and "Row 1 of mpc.branch is incomplete" in broken.text
