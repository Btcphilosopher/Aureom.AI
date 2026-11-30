"""Arcadium Product Film — an original, fictional games-console enclosure.

Built exclusively through the public Editor/AppSession API (the same calls
the desktop interface makes), in the order of the demonstration steps.
Dimensions are in metres; the console is 360 × 250 × 72 mm including feet.
"""
from __future__ import annotations

from ..core import procedural

BODY = (0.360, 0.250, 0.062)
FOOT_H = 0.010
BODY_Z = FOOT_H + BODY[2] / 2          # body centre height
TOP_Z = FOOT_H + BODY[2]               # top surface height
FRONT_Y = -BODY[1] / 2


def box(s, name, dims, location, parent=None, **kw):
    return s.editor.add_primitive("cube", name, params={"size_x": dims[0], "size_y": dims[1], "size_z": dims[2]},
                                  location=list(location), parent_id=parent, **kw)


def step_primitives(s) -> dict:
    ed = s.editor
    ids = {}
    ids["collection"] = ed.add_collection("Arcadium Console")
    ids["studio"] = ed.add_collection("Studio")
    ids["root"] = ed.add_empty("Arcadium Console", location=[0, 0, 0], size=0.12, collection_id=ids["collection"])
    ids["body"] = box(s, "Body", BODY, (0, 0, BODY_Z), collection_id=ids["collection"], shading="smooth")
    ids["vent_cutter"] = box(s, "Vent Cutter", (0.200, 0.042, 0.030), (0, 0.078, TOP_Z), collection_id=ids["collection"])
    ids["fin"] = box(s, "Vent Fin", (0.004, 0.036, 0.011), (-0.088, 0.078, TOP_Z - 0.0145 + 0.0055),
                     collection_id=ids["collection"])
    ids["glass"] = s.editor.add_primitive("plane", "Glass Panel", params={"size": 1.0},
                                          location=[0, -0.035, TOP_Z + 0.0045], scale=[0.30, 0.10, 1.0],
                                          collection_id=ids["collection"])
    ids["light_bar"] = box(s, "Light Bar", (0.24, 0.006, 0.0004), (0, -0.055, TOP_Z + 0.0003),
                           collection_id=ids["collection"])
    ids["strip"] = box(s, "Front Light Strip", (0.150, 0.003, 0.004), (0.075, FRONT_Y - 0.0012, BODY_Z),
                       collection_id=ids["collection"])
    ids["logo"] = box(s, "Logo Decal", (0.100, 0.001, 0.020), (-0.105, FRONT_Y - 0.0006, BODY_Z),
                      collection_id=ids["collection"])
    ids["power"] = ed.add_primitive("torus", "Power Ring", params={"major_radius": 0.010, "minor_radius": 0.0022,
                                                                   "major_segments": 32, "minor_segments": 10},
                                    location=[0.150, -0.080, TOP_Z + 0.001], collection_id=ids["collection"],
                                    shading="smooth")
    ids["foot"] = ed.add_primitive("cylinder", "Foot FL", params={"radius": 0.018, "depth": FOOT_H, "vertices": 32},
                                   location=[-0.140, -0.090, FOOT_H / 2], collection_id=ids["collection"])
    ids["floor"] = ed.add_primitive("plane", "Studio Floor", params={"size": 20.0}, collection_id=ids["studio"])
    # transform demonstration: rotate the power ring flat-on, nudge the logo
    ed.set_transform(ids["power"], rotation=[0.0, 0.0, 15.0])
    ed.translate([ids["logo"]], [0.0, 0.0, 0.002], space="world")
    return ids


def step_modifiers(s, ids) -> dict:
    """Bevel, boolean, solidify, subdivision; apply; duplicate; array; parent."""
    ed = s.editor
    out = {}
    out["bevel"] = ed.add_modifier(ids["body"], "bevel", width=0.010, segments=4, limit_method="angle",
                                   angle_deg=30.0, harden_normals=True)
    out["boolean"] = ed.add_modifier(ids["body"], "boolean", operation="difference", operand_id=ids["vent_cutter"],
                                     solver="exact", hide_operand=True)
    out["solidify"] = ed.add_modifier(ids["glass"], "solidify", thickness=0.004, offset=-1.0, even_thickness=True)
    out["glass_bevel"] = ed.add_modifier(ids["glass"], "bevel", width=0.0012, segments=2)
    out["subdiv"] = ed.add_modifier(ids["power"], "subdivision", levels=1, render_levels=2)
    out["foot_bevel"] = ed.add_modifier(ids["foot"], "bevel", width=0.003, segments=3)
    ed.set_shading([ids["foot"]], "auto", 35.0)
    ed.add_modifier(ids["strip"], "bevel", width=0.0008, segments=2)
    return out


def step_apply_and_duplicate(s, ids) -> dict:
    """Apply the foot bevel (engine-evaluated, baked into mesh data), then
    duplicate the foot to the other three corners and array the vent fins."""
    ed = s.editor
    foot = s.doc.objects[ids["foot"]]
    res = s.apply_modifier(ids["foot"], foot.mesh.modifiers[0].id)
    feet = [ids["foot"]]
    for name, (x, y) in (("Foot FR", (0.140, -0.090)), ("Foot BL", (-0.140, 0.090)), ("Foot BR", (0.140, 0.090))):
        new = ed.duplicate_objects([ids["foot"]])[ids["foot"]]
        ed.rename("objects", new, name)
        ed.set_transform(new, location=[x, y, FOOT_H / 2])
        feet.append(new)
    gen = procedural.run_tool(ed, "linear_array", {"source_id": ids["fin"], "count": 12, "offset": [0.016, 0.0, 0.0]},
                              seed=0, name="Vent Fins")
    fins = [ids["fin"]] + s.doc.generators[gen].object_ids
    children = [ids[k] for k in ("body", "vent_cutter", "glass", "light_bar", "strip", "logo", "power")] + feet + fins
    ed.set_parent(children, ids["root"], keep_transform=True)
    return {"applied_vertices": res["vertex_count"], "applied_faces": res["face_count"], "feet": feet, "fins": fins,
            "array_generator": gen}


def step_materials(s, ids, extra, logo_path, roughness_path) -> dict:
    ed = s.editor
    m = {}
    m["paint"] = ed.create_material("Arcadium Midnight Paint", preset="painted_metal",
                                    base_color=[0.018, 0.024, 0.045], roughness=0.33, coat=0.6)
    m["glass"] = ed.create_material("Smoked Glass", preset="glass", base_color=[0.80, 0.84, 0.90], roughness=0.03)
    m["rubber"] = ed.create_material("Foot Rubber", preset="rubber")
    m["fins"] = ed.create_material("Brushed Graphite", preset="brushed_metal", base_color=[0.22, 0.23, 0.25],
                                   roughness=0.35)
    m["strip"] = ed.create_material("Cobalt Glow", preset="emissive", emission_color=[0.10, 0.30, 1.0],
                                    emission_strength=6.0)
    m["bar"] = ed.create_material("Under-glass Glow", preset="emissive", emission_color=[0.12, 0.35, 1.0],
                                  emission_strength=3.0)
    m["power"] = ed.create_material("Copper Power Glow", preset="emissive", base_color=[0.4, 0.15, 0.05],
                                    emission_color=[1.0, 0.45, 0.16], emission_strength=10.0)
    m["logo"] = ed.create_material("Logo Decal", base_color=[1.0, 1.0, 1.0], roughness=0.35, coat=0.6)
    m["floor"] = ed.create_material("Studio Floor", preset="studio_floor", base_color=[0.045, 0.045, 0.05],
                                    roughness=0.5)
    logo_asset = s.import_texture(logo_path, "image", licence="CC0-1.0, generated by the AUREOM demo")
    rough_asset = s.import_texture(roughness_path, "image", licence="CC0-1.0, generated by the AUREOM demo")
    ed.set_material(m["logo"], base_color_texture=logo_asset)
    ed.set_material(m["fins"], roughness_texture=rough_asset)
    assign = {"paint": [ids["body"]], "glass": [ids["glass"]], "rubber": extra["feet"], "fins": extra["fins"],
              "strip": [ids["strip"]], "bar": [ids["light_bar"]], "power": [ids["power"]], "logo": [ids["logo"]],
              "floor": [ids["floor"]]}
    for key, objs in assign.items():
        ed.assign_material(objs, m[key])
    m["logo_asset"] = logo_asset
    m["roughness_asset"] = rough_asset
    return m


def step_lighting(s, ids, env_path) -> dict:
    ed = s.editor
    env = s.import_texture(env_path, "environment", licence="CC0-1.0, generated by the AUREOM demo")
    ed.set_world(mode="environment", environment_asset_id=env, strength=0.30, rotation_deg=20.0, visible_to_camera=True)
    lights = ed.add_three_point_lighting(center=(0.0, 0.0, 0.04), size=0.45, collection_id=ids["studio"])
    # the preset is a starting point: tone the key and fill down for a darker, moodier product look
    for oid, factor in zip(lights, (0.55, 0.5, 0.8)):
        ed.set_light(oid, power=round(s.doc.objects[oid].light["power"] * factor, 2))
    return {"environment": env, "lights": lights}


def step_camera(s, ids) -> dict:
    from ..core import math3d
    ed = s.editor
    target = (0.0, 0.0, 0.036)
    eye = math3d.orbit_position(target, 0.95, 32.0, 17.0)
    cam = ed.add_camera("Hero Camera", location=list(eye), make_active=True, focal_length_mm=50.0,
                        collection_id=ids["studio"])
    ed.look_at(cam, point=target)
    ed.set_camera(cam, dof={"enabled": True, "focus_object_id": ids["root"], "fstop": 5.6},
                  guides={"thirds": True, "title_safe": True})
    vp1 = ed.save_viewpoint(cam, "Hero 3/4")
    low = math3d.orbit_position(target, 0.8, 0.0, 6.0)
    ed.set_transform(cam, location=list(low))
    ed.look_at(cam, point=target)
    vp2 = ed.save_viewpoint(cam, "Front low")
    ed.apply_viewpoint(vp1)
    return {"camera": cam, "viewpoints": [vp1, vp2]}


def step_animation(s, ids, mats, cam) -> dict:
    ed = s.editor
    ed.set_timeline(frame_start=1, frame_end=48, fps_num=24, fps_den=1, loop=True)
    gen = procedural.run_tool(ed, "turntable", {"target_id": ids["root"], "frame_start": 1, "frame_end": 48,
                                                "revolutions": 1.0, "easing": "linear"}, name="Turntable")
    pivot = s.doc.generators[gen].object_ids[0]
    ed.insert_keyframe(mats["strip"], "material.emission_strength", 1, 4.0, "ease_in_out")
    ed.insert_keyframe(mats["strip"], "material.emission_strength", 24, 14.0, "ease_in_out")
    ed.insert_keyframe(mats["strip"], "material.emission_strength", 48, 4.0, "ease_in_out")
    ed.insert_keyframe(cam, "camera.focal_length_mm", 1, 50.0, "ease_in_out")
    ed.insert_keyframe(cam, "camera.focal_length_mm", 48, 56.0, "ease_in_out")
    return {"turntable_generator": gen, "pivot": pivot}


def render_settings(s, still=(1280, 720, 96), anim=(960, 540, 32)):
    s.editor.set_render(resolution_x=still[0], resolution_y=still[1], final_samples=still[2], denoise=True,
                        view_transform="AgX", look="None", exposure=0.0, preview_samples=12, preview_percentage=50,
                        still_format="PNG", sequence_format="PNG", png_color_depth="8")
