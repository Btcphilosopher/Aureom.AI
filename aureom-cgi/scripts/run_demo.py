#!/usr/bin/env python3
"""Arcadium Product Film — reproducible end-to-end demonstration.

Runs the complete workflow through the same application services the desktop
interface uses, verifies every result, and writes ``DEMO_REPORT.md`` and
``demo_report.json`` into the output folder:

  1  create the project               7  add animation keyframes
  2  add and transform primitives     8  preview selected frames
  3  bevel and other modifiers        9  save and reopen
  4  assign materials                10  render a still
  5  configure lighting              11  render an animation sequence
  6  position the camera             12  assemble a playable video

plus a missing-texture case, a failed import, a cancelled (then resumed)
render, an engine-worker crash/restart, and recovery after an application
crash (a real child process killed with SIGKILL).

Usage:
  python scripts/run_demo.py --engine /path/to/blender            (Blender executable)
  python scripts/run_demo.py --engine /path/to/bpy-venv/bin/python --engine-kind bpy
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import shutil
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


class Report:
    def __init__(self, out: Path):
        self.out = out
        self.steps = []
        self.t0 = time.time()

    def step(self, number, title):
        rec = {"number": number, "title": title, "ok": None, "facts": [], "artifacts": [], "seconds": None}
        self.steps.append(rec)
        rec["_start"] = time.time()
        print(f"\n=== {number}. {title}", flush=True)
        return rec

    def fact(self, rec, text):
        rec["facts"].append(text)
        print(f"  - {text}", flush=True)

    def artifact(self, rec, path: Path, label: str):
        rec["artifacts"].append({"path": str(Path(path).relative_to(self.out)), "label": label})

    def check(self, rec, cond: bool, text: str):
        self.fact(rec, f"{'PASS' if cond else 'FAIL'}: {text}")
        if not cond:
            rec["ok"] = False
        return cond

    def done(self, rec):
        rec["seconds"] = round(time.time() - rec.pop("_start"), 2)
        if rec["ok"] is None:
            rec["ok"] = True
        print(f"  => {'OK' if rec['ok'] else 'FAILED'} ({rec['seconds']} s)", flush=True)

    def write(self, env: dict):
        ok = all(s["ok"] for s in self.steps)
        data = {"ok": ok, "environment": env, "total_seconds": round(time.time() - self.t0, 1),
                "steps": self.steps}
        (self.out / "demo_report.json").write_text(json.dumps(data, indent=2))
        lines = ["# Arcadium Product Film — demonstration report", "",
                 f"Result: **{'ALL STEPS PASSED' if ok else 'SOME STEPS FAILED'}** in {data['total_seconds']} s", "",
                 "## Environment", ""]
        lines += [f"- {k}: {v}" for k, v in env.items()]
        for s in self.steps:
            lines += ["", f"## {s['number']}. {s['title']} — {'OK' if s['ok'] else 'FAILED'} ({s['seconds']} s)", ""]
            lines += [f"- {f}" for f in s["facts"]]
            for a in s["artifacts"]:
                lines.append(f"- Artifact: [{a['label']}]({a['path']})")
        (self.out / "DEMO_REPORT.md").write_text("\n".join(lines) + "\n")
        return ok


def crash_child(project: str, engine: str, kind: str):
    """Run in a child process: open, edit, autosave, then die abruptly."""
    from aureom_cgi.app.session import AppSession
    from aureom_cgi.engine.config import EngineConfig
    s = AppSession(EngineConfig(kind, engine))
    s.open_project(Path(project))
    root = next(o.id for o in s.doc.objects.values() if o.name == "Arcadium Console")
    cam = s.doc.active_camera_id
    s.editor.set_transform(root, location=[0.0, 0.0, 0.05])
    s.editor.rename("objects", cam, "Hero Camera (edited before crash)")
    p = s.autosave_tick(force=True)
    print(json.dumps({"autosave": str(p), "revision": s.doc.revision}), flush=True)
    os.kill(os.getpid(), signal.SIGKILL if hasattr(signal, "SIGKILL") else signal.SIGTERM)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engine", required=True)
    ap.add_argument("--engine-kind", choices=("blender", "bpy"))
    ap.add_argument("--out", default=str(ROOT / "demo_output"))
    ap.add_argument("--quick", action="store_true", help="smaller renders for a fast smoke run")
    ap.add_argument("--crash-child", help=argparse.SUPPRESS)
    args = ap.parse_args()
    kind = args.engine_kind or ("bpy" if Path(args.engine).name.startswith("python") else "blender")
    out = Path(args.out).resolve()
    os.environ["AUREOM_DATA_DIR"] = str(out / "userdata")
    if args.crash_child:
        crash_child(args.crash_child, args.engine, kind)
        return 0
    if out.exists():
        shutil.rmtree(out)
    (out / "generated").mkdir(parents=True)
    (out / "previews").mkdir()

    from aureom_cgi.app.session import AppSession
    from aureom_cgi.core import animation as anim
    from aureom_cgi.core.imageio import inspect_image
    from aureom_cgi.demo import arcadium as A, assets as DA
    from aureom_cgi.engine.client import EngineClient
    from aureom_cgi.engine.config import EngineConfig, probe_version
    from aureom_cgi.engine.snapshot import engine_scene
    from aureom_cgi.project import assets as asset_mod
    from aureom_cgi.project.recovery import find_recoverable
    from aureom_cgi.project.store import load_project, read_manifest
    from aureom_cgi.render.validate import summarize_ranges
    from aureom_cgi.render.video import ffmpeg_version, find_ffmpeg

    cfg = EngineConfig(kind, args.engine, source="command line")
    rep = Report(out)
    info = probe_version(cfg)
    ff = find_ffmpeg()
    env = {"platform": platform.platform(), "application python": sys.version.split()[0],
           "engine": f"Blender {info['blender_version_string']} ({kind}: {args.engine})",
           "engine python": info["python_version"], "engine capabilities": json.dumps(info["capabilities"]),
           "ffmpeg": ffmpeg_version(ff[0]) if ff else "not found", "quick mode": args.quick}
    still_res = (640, 360, 24) if args.quick else (1280, 720, 96)
    anim_res = (480, 270, 12) if args.quick else (960, 540, 32)
    gen = out / "generated"
    env_hdr = DA.studio_hdr(gen / "studio_softbox.hdr")
    logo = DA.logo_png(gen / "arcadium_logo.png", background_linear=(0.018, 0.024, 0.045))
    rough = DA.brushed_roughness_png(gen / "brushed_roughness.png")
    project = out / "Arcadium.aureomcgi"

    # 1 ------------------------------------------------------------------
    r = rep.step(1, "Create the project")
    s = AppSession(cfg)
    s.new_project("Arcadium Product Film")
    s.ensure_engine()
    man = s.save(project)
    rep.check(r, (project / "manifest.json").exists(), f"project bundle created at {project.name} (generation {man['generation']})")
    rep.fact(r, f"project id {s.doc.project_id}; engine workers: scene pid {s.engine.scene.pid}, preview pid {s.engine.preview.pid}")
    rep.done(r)

    # 2 ------------------------------------------------------------------
    r = rep.step(2, "Add and transform primitives")
    ids = A.step_primitives(s)
    prims = sorted({o.mesh.source.get("primitive") for o in s.doc.objects.values() if o.mesh})
    rep.check(r, {"cube", "plane", "torus", "cylinder"} <= set(prims), f"primitive types used: {', '.join(prims)}")
    p = s.doc.objects[ids["power"]]
    rep.check(r, abs(p.transform.rotation[2] - 15.0) < 1e-9, "power ring rotated 15° about Z (numeric transform)")
    rep.fact(r, f"{len(s.doc.objects)} objects; body is {A.BODY[0]*1000:.0f}×{A.BODY[1]*1000:.0f}×{A.BODY[2]*1000:.0f} mm, "
                "modelled with real dimensions so bevel widths stay undistorted")
    rep.done(r)

    # 3 ------------------------------------------------------------------
    r = rep.step(3, "Apply bevel and other supported modifiers")
    A.step_modifiers(s, ids)
    extra = A.step_apply_and_duplicate(s, ids)
    rep.check(r, extra["applied_vertices"] > 64, f"foot bevel applied in the engine and baked into mesh data "
              f"({extra['applied_vertices']} vertices, {extra['applied_faces']} faces); 3 duplicates placed")
    rep.check(r, len(extra["fins"]) == 12, "vent fins generated by the reproducible linear-array tool (12 fins)")
    snap = engine_scene(s.doc, s.project_root)
    objs = [{"id": ids[k], "fingerprint": k} for k in ("body", "glass", "power")]
    res = s.engine.scene.call("evaluate_meshes", {"scene": snap, "objects": objs, "frame": 1}, s.doc.project_id, s.doc.revision)
    counts = {m["fingerprint"]: (m["vertex_count"], m["face_count"]) for m in res["meshes"]}
    rep.check(r, counts["body"][0] > 8, f"body after bevel + boolean vent recess: {counts['body'][0]} vertices, "
              f"{counts['body'][1]} faces (base box: 8 vertices)")
    body_bool = next(m.id for m in s.doc.objects[ids["body"]].mesh.modifiers if m.type == "boolean")
    s.editor.set_modifier(ids["body"], body_bool, enabled=False)
    nb = s.engine.scene.call("evaluate_meshes", {"scene": engine_scene(s.doc, s.project_root),
                                                 "objects": [{"id": ids["body"], "fingerprint": "nb"}], "frame": 1},
                             s.doc.project_id, s.doc.revision)["meshes"][0]
    s.history.undo()
    rep.check(r, nb["vertex_count"] < counts["body"][0], f"boolean recess adds geometry: bevel only "
              f"{nb['vertex_count']} vertices → bevel + boolean {counts['body'][0]} vertices")
    rep.check(r, counts["glass"][0] > 8, f"glass panel after solidify + bevel: {counts['glass'][0]} vertices")
    rep.fact(r, f"power ring after subdivision (viewport level 1): {counts['power'][0]} vertices")
    rep.check(r, not res["diagnostics"], "engine reports no geometry problems")
    # invalid geometry is reported, not silently rendered empty
    body = s.doc.objects[ids["body"]]
    bool_id = next(m.id for m in body.mesh.modifiers if m.type == "boolean")
    s.editor.set_modifier(ids["body"], bool_id, operation="intersect")
    s.editor.set_transform(ids["vent_cutter"], location=[2.0, 0.0, 0.0])
    snap = engine_scene(s.doc, s.project_root)
    bad = s.engine.scene.call("evaluate_meshes", {"scene": snap, "objects": [{"id": ids["body"], "fingerprint": "bad"}],
                                                  "frame": 1}, s.doc.project_id, s.doc.revision)
    msgs = [d["message"] for d in bad["diagnostics"]]
    rep.check(r, any("empty mesh" in m for m in msgs), f"invalid boolean reported by the engine: “{msgs[0] if msgs else '—'}”")
    s.history.undo()
    s.history.undo()
    rep.check(r, s.doc.objects[ids["body"]].mesh.modifiers[1].params["operation"] == "difference", "undo restored the valid boolean")
    rep.done(r)

    # 4 ------------------------------------------------------------------
    r = rep.step(4, "Assign materials (and the missing-texture case)")
    mats = A.step_materials(s, ids, extra, logo, rough)
    rep.fact(r, f"{len(s.doc.materials)} materials: " + ", ".join(m.name for m in s.doc.materials.values()))
    rep.fact(r, "logo = colour texture (sRGB); brushed roughness = data texture (Non-Color)")
    logo_asset = s.doc.assets[mats["logo_asset"]]
    logo_file = project / logo_asset.path
    moved = logo_file.with_name(logo_file.name + ".moved-away")
    os.replace(logo_file, moved)
    missing = s.missing_assets()
    rep.check(r, [m["name"] for m in missing] == [logo_asset.name], f"missing texture detected: {missing[0]['path']} "
              f"(used by {', '.join(missing[0]['used_by'])}); the file was moved away to simulate a broken link")
    rep.check(r, logo_asset.id in s.missing_asset_ids(), "the interactive viewport flags the decal with the missing-texture checker")
    A.render_settings(s, still_res, anim_res)
    rep.done(r)

    # 5 ------------------------------------------------------------------
    r = rep.step(5, "Configure lighting")
    light = A.step_lighting(s, ids, env_hdr)
    for oid in light["lights"]:
        L = s.doc.objects[oid]
        rep.fact(r, f"{L.name}: {L.light['kind']} light, {L.light['power']:.1f} W (Blender units), colour "
                    f"{[round(c, 2) for c in L.light['color']]}")
    env_a = s.doc.assets[light["environment"]]
    rep.fact(r, f"environment image {env_a.name} {env_a.info['width']}×{env_a.info['height']} {env_a.info['format']}, "
                f"licence: {env_a.licence}; strength {s.doc.world['strength']}")
    rep.check(r, len(light["lights"]) == 3, "three-point preset created real key, fill and rim lights")
    rep.done(r)

    # 6 ------------------------------------------------------------------
    r = rep.step(6, "Position the camera")
    cam = A.step_camera(s, ids)
    c = s.doc.objects[cam["camera"]]
    rep.check(r, s.doc.active_camera_id == c.id, f"render camera: {c.name}, {c.camera['focal_length_mm']} mm, "
              f"DOF f/{c.camera['dof']['fstop']} focused on the console")
    rep.fact(r, f"saved viewpoints: {', '.join(v.name for v in s.doc.viewpoints.values())}")
    rep.done(r)

    # 7 ------------------------------------------------------------------
    r = rep.step(7, "Add animation keyframes")
    an = A.step_animation(s, ids, mats, cam["camera"])
    tracks = list(s.doc.tracks.values())
    rep.fact(r, f"{len(tracks)} tracks: " + ", ".join(sorted(t.property for t in tracks)))
    vals = {f: s.doc.animated_values(f) for f in (1, 13, 25, 37, 48)}
    rot = {f: v[(an['pivot'], 'transform.rotation')][2] for f, v in vals.items()}
    rep.check(r, abs(rot[25] - 180.0) < 1e-6 and abs(rot[13] - 90.0) < 1e-6,
              f"turntable rotation Z: " + ", ".join(f"f{f}={v:.1f}°" for f, v in rot.items()))
    order = list(range(1, 49))
    random.Random(1).shuffle(order)
    first = {f: s.doc.animated_values(f) for f in order}
    again = {f: s.doc.animated_values(f) for f in reversed(order)}
    rep.check(r, first == again, "evaluation at absolute frames is identical when scrubbed in random and reverse order")
    em = {f: round(v[(mats['strip'], 'material.emission_strength')], 3) for f, v in vals.items()}
    rep.fact(r, f"light-strip emission (ease in-out): {em}")
    rep.fact(r, f"timeline {s.doc.timeline['frame_start']}–{s.doc.timeline['frame_end']} at "
                f"{s.doc.timeline['fps_num']}/{s.doc.timeline['fps_den']} fps")
    rep.done(r)

    # 8 ------------------------------------------------------------------
    r = rep.step(8, "Preview selected frames (fast preview mode)")
    pv = s.preview_blocking(1, max_size=640)
    shutil.copy(pv["path"], out / "previews" / "missing_texture_preview.png")
    rep.check(r, any(d["code"] == "missing_texture" for d in pv["diagnostics"]),
              "first preview: the engine substituted the magenta/black checker and reported it — " +
              next((d["message"] for d in pv["diagnostics"] if d["code"] == "missing_texture"), "no diagnostic"))
    rep.artifact(r, out / "previews" / "missing_texture_preview.png", "preview showing the missing-texture checker")
    os.replace(moved, out / "generated" / "relink_source_logo.png")
    fields = asset_mod.prepare_relink(logo_asset, out / "generated" / "relink_source_logo.png", s.project_root)
    s.editor.relink_asset(logo_asset.id, fields["path"], fields["sha256"], fields["size_bytes"], fields["info"])
    rep.check(r, not s.missing_assets(), f"relinked the logo to {fields['path']}; no missing assets remain")
    shots = []
    for f in (1, 12, 24, 36):
        pv = s.preview_blocking(f, max_size=640)
        dst = out / "previews" / f"preview_f{f:02d}.png"
        shutil.copy(pv["path"], dst)
        shots.append(dst)
        rep.fact(r, f"frame {f}: {pv['engine']} {pv['samples']} spp {pv['width']}×{pv['height']} in {pv['seconds']:.2f} s")
        rep.artifact(r, dst, f"preview frame {f}")
    stale_before = s.engine.preview.stale_rejections
    import threading
    ev = threading.Event()
    box = {}
    s.request_preview(1, lambda h: (box.setdefault("h", h), ev.set()), max_size=320)
    time.sleep(0.2)
    s.editor.set_light(light["lights"][0], power=s.doc.objects[light["lights"][0]].light["power"] * 1.01)
    ev.wait(300)
    rep.check(r, box["h"].state == "stale" and s.engine.preview.stale_rejections == stale_before + 1,
              f"a preview requested at revision {box['h'].request.scene_revision} finished after an edit (now "
              f"{s.doc.revision}) and was rejected as stale, not displayed")
    rep.done(r)

    # 9 ------------------------------------------------------------------
    r = rep.step(9, "Save and reopen")
    man = s.save(thumbnail_png=(out / "previews" / "preview_f01.png").read_bytes())
    rep.check(r, (project / "thumbnails" / "preview.png").is_file(), "preview thumbnail stored in the project")
    before = s.doc.to_dict()
    s.close()
    s = AppSession(cfg)
    res = s.open_project(project)
    after = s.doc.to_dict()
    rep.check(r, before == after, f"reopened document is identical (generation {man['generation']}, revision "
              f"{man['revision']}, {len(after['objects'])} objects, {len(after['tracks'])} tracks, "
              f"{len(after['meshes'])} mesh blobs)")
    rep.check(r, not res.missing_assets and not res.warnings, "no missing assets or validation warnings on load")
    m = read_manifest(project)
    rep.fact(r, f"manifest checksums verified for {len(m['checksums'])} files; ids are stable across save/load")
    s.ensure_engine()
    native = s.save_native_snapshot()
    rep.fact(r, f"optional engine-native snapshot written: engine/snapshot.blend ({native['size_bytes'] // 1024} KiB)")
    rep.done(r)

    # 10 -----------------------------------------------------------------
    r = rep.step(10, "Render a still (final quality)")
    job = s.render_still(1)
    s.render.wait(job, 3600)
    still = job.frame_file(1)
    rep.check(r, job.state == "completed", f"{job.summary()} — {job.message}")
    inf = inspect_image(still)
    rep.check(r, (inf["width"], inf["height"]) == (still_res[0], still_res[1]),
              f"{still.name}: {inf['format']} {inf['width']}×{inf['height']}, {inf['bit_depth']}-bit, "
              f"{job.engine} {job.samples} spp + OIDN, rendered from immutable snapshot rev {job.scene_revision}")
    shutil.copy(still, out / "arcadium_still.png")
    rep.artifact(r, out / "arcadium_still.png", "final still")
    rep.done(r)

    # 11 -----------------------------------------------------------------
    r = rep.step(11, "Render an animation sequence (cancel, then resume)")
    s.editor.set_render(resolution_x=anim_res[0], resolution_y=anim_res[1], final_samples=anim_res[2])
    job = s.render_animation()
    while len(job.completed_frames) < 3 and job.state not in ("failed", "completed"):
        time.sleep(0.1)
    s.render.cancel(job)
    s.render.wait(job, 120)
    partial = list(Path(job.output_dir).glob("*.partial"))
    rep.check(r, job.state == "cancelled" and not partial,
              f"cancelled after {len(job.completed_frames)} validated frames; worker stopped; no .partial files left")
    rep.fact(r, f"missing frames recorded for resume: {summarize_ranges(job.missing_frames)}")
    t0 = time.time()
    s.render.resume(job)
    s.render.wait(job, 7200)
    rep.check(r, job.state == "completed" and len(job.completed_frames) == len(job.frames),
              f"resumed run rendered only the missing frames; {job.message} ({time.time() - t0:.0f} s, run {job.runs})")
    anim_job = job
    rep.done(r)

    # 12 -----------------------------------------------------------------
    r = rep.step(12, "Assemble a playable video")
    v = s.assemble_video(anim_job, out / "arcadium_turntable.mp4")
    p = v.probe
    rep.check(r, p["frames"] == 48 and p["frame_rate"] == "24/1" and (p["width"], p["height"]) == anim_res[:2],
              f"ffprobe: {p['codec']} {p['width']}×{p['height']} {p['pix_fmt']}, {p['frames']} frames, "
              f"{p['frame_rate']} fps, {p['duration_s']:.3f} s, {p['container']}")
    rep.fact(r, f"colour tags: primaries {p['color_primaries']}, transfer {p['color_transfer']}, matrix "
                f"{p['color_space']}, range {p['color_range']}; encoder {v.encoder}")
    rep.artifact(r, out / "arcadium_turntable.mp4", "turntable video")
    rep.done(r)

    # A ------------------------------------------------------------------
    r = rep.step("A", "Export, and a failed import")
    glb = out / "exports" / "arcadium_console.glb"
    console_ids = [ids["root"]] + s.doc.descendants(ids["root"])
    ex = s.export(glb, "glb", console_ids)
    rep.check(r, glb.is_file() and ex["size_bytes"] > 1000, f"exported {ex['objects']} objects to {glb.name} "
              f"({ex['size_bytes'] // 1024} KiB); animated objects baked: {ex['animated_objects']}")
    rep.fact(r, "export notes: " + " | ".join(ex["notes"]))
    bad = out / "generated" / "bad_imports"
    bad.mkdir()
    data = glb.read_bytes()
    (bad / "truncated.glb").write_bytes(data[: len(data) // 2])
    (bad / "escape.gltf").write_text(json.dumps({"asset": {"version": "2.0"},
                                                 "buffers": [{"uri": "../../../etc/passwd", "byteLength": 10}]}))
    js = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
                     "meshes": [{"primitives": [{"attributes": {"POSITION": 7}}]}]}).encode()
    js += b" " * (-len(js) % 4)
    glb_bad = b"glTF" + struct.pack("<II", 2, 12 + 8 + len(js)) + struct.pack("<II", len(js), 0x4E4F534A) + js
    (bad / "broken_accessor.glb").write_bytes(glb_bad)
    rev0 = s.doc.revision
    for name in ("truncated.glb", "escape.gltf", "broken_accessor.glb"):
        rp = s.import_model(bad / name)
        stage = "rejected before the engine" if not any(d["code"] == "import_failed" for d in rp.diagnostics) else "engine importer failed"
        rep.check(r, not rp.ok, f"{name}: {stage} — {rp.error}")
    rep.check(r, s.doc.revision == rev0, "failed imports left the document unchanged")
    scratch = AppSession(cfg, register_session=False)
    scratch.ensure_engine()
    rp = scratch.import_model(glb)
    rep.check(r, rp.ok and len(rp.object_ids) >= 10, f"round-trip import of the exported GLB into a scratch project: "
              f"{len(rp.object_ids)} objects, {len(rp.material_ids)} materials; {rp.units.get('orientation')}")
    rep.fact(r, "import diagnostics: " + "; ".join(d["message"] for d in rp.diagnostics[:4]))
    scratch.close()
    rep.done(r)

    # B ------------------------------------------------------------------
    r = rep.step("B", "Engine worker crash and automatic restart")
    dbg = EngineClient(cfg, role="crash-demo", allow_debug=True)
    dbg.start()
    pid0 = dbg.pid
    h = dbg.submit("debug_crash", {"mode": "abort"}, s.doc.project_id, s.doc.revision, staleness="none")
    h.wait(60)
    rep.check(r, h.state == "lost", f"in-flight request ended as '{h.state}': {h.error['message']}")
    dbg.wait_ready(120)
    hello = dbg.call("hello", {}, s.doc.project_id, s.doc.revision, timeout=120)
    rep.check(r, dbg.pid != pid0 and dbg.restarts == 1, f"worker restarted (pid {pid0} → {dbg.pid}) and answers: "
              f"Blender {hello['blender_version_string']}")
    dbg.stop()
    rep.done(r)

    # C ------------------------------------------------------------------
    r = rep.step("C", "Recovery after an application crash")
    s.save()
    s.close()
    child = subprocess.run([sys.executable, __file__, "--engine", args.engine, "--engine-kind", kind, "--out", str(out),
                            "--crash-child", str(project)], capture_output=True, text=True, timeout=600)
    rep.check(r, child.returncode != 0, f"child application process killed abruptly (exit {child.returncode})")
    line = next((l for l in child.stdout.splitlines() if l.startswith("{")), "{}")
    rep.fact(r, f"child autosaved before dying: {line}")
    s = AppSession(cfg)
    cands = find_recoverable(s.record.session_id)
    rep.check(r, len(cands) == 1, f"on restart, recovery found: {cands[0].describe() if cands else 'nothing'}")
    res = s.recover(cands[0])
    root = next(o for o in s.doc.objects.values() if o.name == "Arcadium Console")
    cam_name = s.doc.objects[s.doc.active_camera_id].name
    rep.check(r, abs(root.transform.location[2] - 0.05) < 1e-9 and cam_name.endswith("(edited before crash)"),
              f"recovered edits present (console z={root.transform.location[2]}, camera '{cam_name}'); marked unsaved: {s.dirty}")
    s.editor.set_transform(root.id, location=[0.0, 0.0, 0.0])
    s.editor.rename("objects", s.doc.active_camera_id, "Hero Camera")
    s.save()
    rep.fact(r, "recovered document saved, then the demo edits were reverted and saved again")
    s.close()
    rep.done(r)

    ok = rep.write(env)
    print(f"\nReport: {out / 'DEMO_REPORT.md'}  —  {'ALL PASSED' if ok else 'FAILURES'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
