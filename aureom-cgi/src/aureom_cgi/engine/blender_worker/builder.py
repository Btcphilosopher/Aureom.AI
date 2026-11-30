# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a Blender scene from an AUREOM document snapshot.

The snapshot is authoritative; the Blender scene is disposable derived state
rebuilt per request. Blender datablocks are named by AUREOM's stable entity
ids (display names are stored as the custom property ``aureom_name``).
"""
from __future__ import annotations

import math
import os

import bpy

from ...core import animation, primitives
from . import compat

MISSING_IMAGE_NAME = "AUREOM_MISSING_TEXTURE"
COLOR_SLOTS = {"base_color_texture": "color", "emission_texture": "color", "metallic_texture": "data",
               "roughness_texture": "data", "normal_texture": "data"}


class Diagnostics(list):
    def add(self, severity: str, code: str, message: str, entity_id: str | None = None):
        item = {"severity": severity, "code": code, "message": message, "entity_id": entity_id}
        if item not in self:
            self.append(item)


class Built:
    def __init__(self):
        self.objects: dict[str, object] = {}
        self.materials: dict[str, object] = {}
        self.mat_sockets: dict[str, dict] = {}
        self.world_strength = None
        self.diagnostics = Diagnostics()


class SceneBuilder:
    def __init__(self):
        self._images: dict[tuple, str] = {}

    # ------------------------------------------------------------ reset
    def clear(self):
        for ob in list(bpy.data.objects):
            bpy.data.objects.remove(ob, do_unlink=True)
        for coll in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.worlds,
                     bpy.data.actions):
            for item in list(coll):
                coll.remove(item)
        for c in list(bpy.data.collections):
            bpy.data.collections.remove(c)
        keep = set(self._images.values()) | {MISSING_IMAGE_NAME}
        for img in list(bpy.data.images):
            if img.name not in keep:
                bpy.data.images.remove(img)

    # ------------------------------------------------------------ images
    def missing_image(self):
        img = bpy.data.images.get(MISSING_IMAGE_NAME)
        if img is None:
            n = 64
            img = bpy.data.images.new(MISSING_IMAGE_NAME, n, n, alpha=False)
            px = []
            for y in range(n):
                for x in range(n):
                    on = ((x // 8) + (y // 8)) % 2 == 0
                    px += [1.0, 0.0, 1.0, 1.0] if on else [0.0, 0.0, 0.0, 1.0]
            img.pixels.foreach_set(px)
            img.use_fake_user = True
        return img

    def load_image(self, path: str, role: str):
        """role: color (sRGB for 8-bit; float images stay linear), data (Non-Color)."""
        st = os.stat(path)
        key = (os.path.abspath(path), st.st_mtime_ns, st.st_size, role)
        name = self._images.get(key)
        if name and bpy.data.images.get(name):
            return bpy.data.images[name]
        img = bpy.data.images.load(path, check_existing=False)
        if role == "data":
            compat.set_colorspace(img, "Non-Color")
        elif not img.is_float:
            compat.set_colorspace(img, "sRGB")
        img.name = f"AUREOM_{len(self._images):04d}_{os.path.basename(path)}"[:63]
        self._images[key] = img.name
        return img

    def resolve_asset(self, assets: dict, aid: str | None, purpose: str, entity_id: str, diag: Diagnostics):
        if not aid:
            return None
        a = assets.get(aid)
        if a is None:
            diag.add("error", "missing_asset", f"{purpose}: asset record {aid} is missing from the project", entity_id)
            return None
        path = a.get("abs_path")
        if not path or not os.path.isfile(path):
            diag.add("error", "missing_texture",
                     f"{purpose}: texture '{a.get('name')}' not found at {path or a.get('path')} — rendering the "
                     "magenta/black missing-texture checker", entity_id)
            return None
        return path

    # ------------------------------------------------------------ build
    def build(self, scene: dict, frame: int | None = None) -> Built:
        if frame is not None:
            scene = animation.apply_to_scene_dict(scene, frame)
        sc = bpy.context.scene
        self.clear()
        b = Built()
        diag = b.diagnostics
        assets = scene.get("assets", {})
        settings = scene["settings"]

        colls = {}
        for cid, c in scene.get("collections", {}).items():
            bc = bpy.data.collections.new(cid)
            bc["aureom_name"] = c["name"]
            bc.hide_render = not c.get("render_visible", True)
            sc.collection.children.link(bc)
            colls[cid] = bc

        for mid, m in scene.get("materials", {}).items():
            mat, sockets = self.build_material(m, assets, diag)
            b.materials[mid] = mat
            b.mat_sockets[mid] = sockets

        for oid, o in scene.get("objects", {}).items():
            data = None
            t = o["type"]
            if t == "mesh":
                data = self.build_mesh(o, scene.get("meshes", {}), diag)
                for slot in o["mesh"]["material_slots"] or [None]:
                    data.materials.append(b.materials.get(slot) if slot else None)
            elif t == "light":
                data = self.build_light(o)
            elif t == "camera":
                data = self.build_camera(o)
            bo = bpy.data.objects.new(oid, data)
            bo["aureom_name"] = o["name"]
            if t == "empty":
                bo.empty_display_type = "PLAIN_AXES"
                bo.empty_display_size = float(o.get("empty_size", 0.5))
            targets = [colls[c] for c in o.get("collection_ids", []) if c in colls] or [sc.collection]
            for c in targets:
                c.objects.link(bo)
            bo.hide_render = not o.get("render_visible", True)
            self.set_transform(bo, o["transform"])
            b.objects[oid] = bo

        for oid, o in scene.get("objects", {}).items():
            pid = o.get("parent_id")
            if pid and pid in b.objects:
                b.objects[oid].parent = b.objects[pid]
                b.objects[oid].matrix_parent_inverse.identity()

        for oid, o in scene.get("objects", {}).items():
            if o["type"] == "mesh":
                for md in o["mesh"]["modifiers"]:
                    self.add_modifier(b.objects[oid], md, b.objects, scene["objects"], diag)
                if o.get("render_visible") is False:
                    b.objects[oid].display_type = "WIRE"

        for oid, o in scene.get("objects", {}).items():
            if o["type"] == "camera":
                dof = o["camera"]["dof"]
                foc = dof.get("focus_object_id")
                if foc and foc in b.objects:
                    b.objects[oid].data.dof.focus_object = b.objects[foc]

        self.build_world(settings["world"], assets, diag, b)
        cam = settings["scene"].get("active_camera_id")
        if cam and cam in b.objects and scene["objects"][cam]["type"] == "camera":
            sc.camera = b.objects[cam]
        else:
            sc.camera = None
        tl = settings["timeline"]
        sc.frame_start, sc.frame_end = tl["frame_start"], tl["frame_end"]
        sc.render.fps, sc.render.fps_base = tl["fps_num"], float(tl["fps_den"])
        if frame is not None:
            sc.frame_set(int(frame))
        return b

    def set_transform(self, bo, t: dict):
        bo.rotation_mode = "XYZ"
        bo.location = t["location"]
        bo.rotation_euler = [math.radians(v) for v in t["rotation"]]
        bo.scale = t["scale"]

    # ------------------------------------------------------------ meshes
    def build_mesh(self, o: dict, meshes: dict, diag: Diagnostics):
        src = o["mesh"]["source"]
        if src["kind"] == "primitive":
            arr = primitives.generate(src["primitive"], src.get("params"))
        else:
            blob = meshes.get(src["mesh_id"])
            if blob is None:
                diag.add("error", "missing_mesh_data", f"{o['name']}: mesh data {src['mesh_id']} is missing", o["id"])
                arr = primitives.MeshArrays()
            else:
                arr = primitives.blob_to_mesh(blob)
        me = bpy.data.meshes.new(o["id"])
        me.from_pydata([tuple(v) for v in arr.vertices], [], [tuple(f) for f in arr.faces])
        if arr.uvs:
            uv = me.uv_layers.new(name="UVMap")
            uv.data.foreach_set("uv", [c for f in arr.uvs for p in f for c in p])
        if arr.material_indices:
            me.polygons.foreach_set("material_index", list(arr.material_indices))
        if me.validate(clean_customdata=False):
            diag.add("warning", "mesh_corrected", f"{o['name']}: invalid mesh elements were corrected", o["id"])
        compat.shade(me, o["mesh"].get("shading", "flat"), o["mesh"].get("auto_smooth_angle_deg", 30.0))
        me.update()
        return me

    def add_modifier(self, bo, md: dict, objects: dict, scene_objects: dict, diag: Diagnostics):
        t, p = md["type"], md["params"]
        if t == "bevel":
            m = bo.modifiers.new(md["id"], "BEVEL")
            m.width = p["width"]
            m.segments = p["segments"]
            m.limit_method = "ANGLE" if p["limit_method"] == "angle" else "NONE"
            m.angle_limit = math.radians(p["angle_deg"])
            m.affect = "VERTICES" if p["affect"] == "vertices" else "EDGES"
            m.harden_normals = p["harden_normals"]
        elif t == "subdivision":
            m = bo.modifiers.new(md["id"], "SUBSURF")
            m.levels = p["levels"]
            m.render_levels = p["render_levels"]
            m.subdivision_type = "SIMPLE" if p["algorithm"] == "simple" else "CATMULL_CLARK"
        elif t == "solidify":
            m = bo.modifiers.new(md["id"], "SOLIDIFY")
            m.thickness = p["thickness"]
            m.offset = p["offset"]
            m.use_even_offset = p["even_thickness"]
            m.use_rim = p["fill_rim"]
        elif t == "boolean":
            m = bo.modifiers.new(md["id"], "BOOLEAN")
            m.operation = p["operation"].upper()
            m.solver = compat.boolean_solver(p["solver"], m)
            op = p.get("operand_id")
            if not op or op not in objects or scene_objects.get(op, {}).get("type") != "mesh":
                diag.add("warning", "boolean_no_operand", f"{bo['aureom_name']}: boolean '{md['name']}' has no valid "
                         "operand and is disabled", bo.name)
                m.show_viewport = m.show_render = False
                return
            m.object = objects[op]
        else:
            diag.add("error", "unknown_modifier", f"{bo['aureom_name']}: unsupported modifier {t}", bo.name)
            return
        m.name = (md.get("name") or t)[:63]      # modifiers do not support ID properties
        m.show_viewport = bool(md.get("enabled", True) and md.get("show_in_viewport", True))
        m.show_render = bool(md.get("enabled", True))

    # ------------------------------------------------------------ lights / cameras
    def build_light(self, o: dict):
        L = o["light"]
        kind = {"point": "POINT", "spot": "SPOT", "area": "AREA", "sun": "SUN"}[L["kind"]]
        ld = bpy.data.lights.new(o["id"], kind)
        self.apply_light(ld, L)
        return ld

    def apply_light(self, ld, L: dict):
        ld.color = L["color"]
        # Blender's units: watts for point/spot/area, W/m² irradiance for sun.
        ld.energy = L["strength"] if L["kind"] == "sun" else L["power"]
        ld.use_shadow = bool(L["cast_shadows"])
        if L["kind"] in ("point", "spot"):
            ld.shadow_soft_size = L["radius"]
        if L["kind"] == "spot":
            ld.spot_size = math.radians(L["spot_size_deg"])
            ld.spot_blend = L["spot_blend"]
        if L["kind"] == "area":
            ld.shape = L["area_shape"].upper()
            ld.size = L["size_x"]
            ld.size_y = L["size_y"]
        if L["kind"] == "sun":
            ld.angle = math.radians(L["sun_angle_deg"])

    def build_camera(self, o: dict):
        cd = bpy.data.cameras.new(o["id"])
        C = o["camera"]
        cd.type = "ORTHO" if C["projection"] == "orthographic" else "PERSP"
        cd.lens = C["focal_length_mm"]
        cd.sensor_width = C["sensor_width_mm"]
        cd.sensor_height = C["sensor_height_mm"]
        cd.sensor_fit = C["sensor_fit"].upper()
        cd.ortho_scale = C["ortho_scale"]
        cd.clip_start = C["clip_start"]
        cd.clip_end = C["clip_end"]
        cd.shift_x = C["shift_x"]
        cd.shift_y = C["shift_y"]
        dof = C["dof"]
        cd.dof.use_dof = bool(dof["enabled"])
        cd.dof.focus_distance = dof["focus_distance"]
        cd.dof.aperture_fstop = dof["fstop"]
        return cd

    # ------------------------------------------------------------ materials
    def build_material(self, m: dict, assets: dict, diag: Diagnostics):
        mat = bpy.data.materials.new(m["id"])
        mat["aureom_name"] = m["name"]
        nt = compat.ensure_material_nodes(mat)
        nodes, links = nt.nodes, nt.links
        bsdf = compat.principled(nt)
        out = compat.output_node(nt)
        if not out.inputs["Surface"].is_linked:
            links.new(bsdf.outputs[0], out.inputs["Surface"])
        sockets = {}

        def setv(names, value, key=None):
            s = compat.socket(bsdf, *names)
            if s is not None:
                s.default_value = value
                if key:
                    sockets[key] = s
            return s

        setv(("Base Color",), (*m["base_color"], 1.0), "base_color")
        setv(("Metallic",), m["metallic"], "metallic")
        setv(("Roughness",), m["roughness"], "roughness")
        setv(("IOR",), m["ior"])
        setv(("Alpha",), m["alpha"])
        setv(("Transmission Weight", "Transmission"), m["transmission"])
        setv(("Coat Weight", "Clearcoat"), m["coat"])
        setv(("Emission Color", "Emission"), (*m["emission_color"], 1.0), "emission_color")
        setv(("Emission Strength",), m["emission_strength"], "emission_strength")
        if m["alpha"] < 1.0:
            compat.set_alpha_blend(mat)

        mapping = None

        def tex_node(slot, role):
            nonlocal mapping
            path = self.resolve_asset(assets, m.get(slot), f"material '{m['name']}' {slot.replace('_texture', '')}",
                                      m["id"], diag)
            img = self.load_image(path, role) if path else (self.missing_image() if m.get(slot) else None)
            if img is None:
                return None
            if mapping is None:
                tc = nodes.new("ShaderNodeTexCoord")
                mapping = nodes.new("ShaderNodeMapping")
                mapping.inputs["Location"].default_value = (m["uv_offset"][0], m["uv_offset"][1], 0.0)
                mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(m["uv_rotation_deg"]))
                mapping.inputs["Scale"].default_value = (m["uv_scale"][0], m["uv_scale"][1], 1.0)
                links.new(tc.outputs["UV"], mapping.inputs["Vector"])
            tn = nodes.new("ShaderNodeTexImage")
            tn.image = img
            tn.label = slot
            links.new(mapping.outputs["Vector"], tn.inputs["Vector"])
            return tn

        def tinted(tn, target_names, tint, key):
            mul = nodes.new("ShaderNodeVectorMath")
            mul.operation = "MULTIPLY"
            links.new(tn.outputs["Color"], mul.inputs[0])
            mul.inputs[1].default_value = tuple(tint)
            s = compat.socket(bsdf, *target_names)
            links.new(mul.outputs["Vector"], s)
            sockets[key] = mul.inputs[1]
            sockets[key + "_vector"] = True

        tn = tex_node("base_color_texture", "color")
        if tn:
            tinted(tn, ("Base Color",), m["base_color"], "base_color")
        tn = tex_node("emission_texture", "color")
        if tn:
            tinted(tn, ("Emission Color", "Emission"), m["emission_color"], "emission_color")
        for slot, inp in (("roughness_texture", "Roughness"), ("metallic_texture", "Metallic")):
            tn = tex_node(slot, "data")
            if tn:
                sep = nodes.new("ShaderNodeSeparateColor")
                links.new(tn.outputs["Color"], sep.inputs[0])
                links.new(sep.outputs[0], compat.socket(bsdf, inp))
        tn = tex_node("normal_texture", "data")
        if tn:
            nm = nodes.new("ShaderNodeNormalMap")
            nm.inputs["Strength"].default_value = m["normal_strength"]
            links.new(tn.outputs["Color"], nm.inputs["Color"])
            links.new(nm.outputs["Normal"], compat.socket(bsdf, "Normal"))
        return mat, sockets

    # ------------------------------------------------------------ world
    def build_world(self, w: dict, assets: dict, diag: Diagnostics, b: Built):
        sc = bpy.context.scene
        world = bpy.data.worlds.new("aureom_world")
        sc.world = world
        nt = compat.ensure_world_nodes(world)
        bg = next((n for n in nt.nodes if n.type == "BACKGROUND"), None) or nt.nodes.new("ShaderNodeBackground")
        out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None) or nt.nodes.new("ShaderNodeOutputWorld")
        if not out.inputs["Surface"].is_linked:
            nt.links.new(bg.outputs[0], out.inputs["Surface"])
        bg.inputs["Color"].default_value = (*w["color"], 1.0)
        bg.inputs["Strength"].default_value = w["strength"]
        b.world_strength = bg.inputs["Strength"]
        if w["mode"] == "environment":
            path = self.resolve_asset(assets, w.get("environment_asset_id"), "world environment", "world", diag)
            if path is None and not w.get("environment_asset_id"):
                diag.add("warning", "no_environment", "world is set to an environment image but none is assigned; "
                         "using the background colour", "world")
            if path:
                env = nt.nodes.new("ShaderNodeTexEnvironment")
                env.image = self.load_image(path, "color")
                tc = nt.nodes.new("ShaderNodeTexCoord")
                mp = nt.nodes.new("ShaderNodeMapping")
                mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(w["rotation_deg"]))
                nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
                nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
                nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        if hasattr(world, "cycles_visibility"):
            world.cycles_visibility.camera = bool(w.get("visible_to_camera", True))

    # ------------------------------------------------------------ per-frame animation
    def apply_animation(self, b: Built, scene: dict, frame: int):
        """Set only animated properties for ``frame`` (values from the shared
        evaluator) without rebuilding the scene."""
        values = animation.evaluate_tracks(scene.get("tracks", {}).values(), frame)
        objects = scene.get("objects", {})
        for (target, prop), v in values.items():
            if prop.startswith("transform.") and target in b.objects:
                bo = b.objects[target]
                if prop == "transform.location":
                    bo.location = v
                elif prop == "transform.rotation":
                    bo.rotation_euler = [math.radians(a) for a in v]
                else:
                    bo.scale = v
            elif prop.startswith("light.") and target in b.objects:
                L = dict(objects[target]["light"])
                L[prop.split(".", 1)[1]] = v
                self.apply_light(b.objects[target].data, L)
            elif prop.startswith("camera.") and target in b.objects:
                cd = b.objects[target].data
                if prop == "camera.focal_length_mm":
                    cd.lens = v
                elif prop == "camera.dof.focus_distance":
                    cd.dof.focus_distance = v
            elif prop.startswith("material.") and target in b.mat_sockets:
                key = prop.split(".", 1)[1]
                s = b.mat_sockets[target].get(key)
                if s is not None:
                    if isinstance(v, list):
                        s.default_value = tuple(v) if b.mat_sockets[target].get(key + "_vector") else (*v, 1.0)
                    else:
                        s.default_value = v
            elif prop == "world.strength" and b.world_strength is not None:
                b.world_strength.default_value = v
        bpy.context.scene.frame_set(int(frame))
        bpy.context.view_layer.update()

    # ------------------------------------------------------------ render settings
    def apply_render_settings(self, render: dict, engine: str, samples: int, diag: Diagnostics,
                              fmt: str = "PNG", percentage: int | None = None, max_size: int = 0):
        sc = bpy.context.scene
        r = sc.render
        r.resolution_x, r.resolution_y = render["resolution_x"], render["resolution_y"]
        pct = render["percentage"] if percentage is None else percentage
        if max_size:
            longest = max(r.resolution_x, r.resolution_y) * pct / 100.0
            if longest > max_size:
                pct = max(1, int(pct * max_size / longest))
        r.resolution_percentage = pct
        r.engine = compat.engine_id(engine)
        r.film_transparent = bool(render["transparent_background"])
        if engine == "cycles":
            sc.cycles.samples = samples
            sc.cycles.use_denoising = bool(render["denoise"])
            if render["denoise"]:
                try:
                    sc.cycles.denoiser = "OPENIMAGEDENOISE"
                except Exception:
                    diag.add("warning", "no_denoiser", "OpenImageDenoise is not available in this Blender build; "
                             "rendering without denoising")
                    sc.cycles.use_denoising = False
            sc.cycles.seed = render["seed"]
            sc.cycles.device = "CPU" if os.environ.get("AUREOM_CYCLES_DEVICE", "CPU") == "CPU" else "GPU"
        elif engine == "eevee":
            sc.eevee.taa_render_samples = samples
        if render["threads"]:
            r.threads_mode = "FIXED"
            r.threads = render["threads"]
        else:
            r.threads_mode = "AUTO"
        sc.display_settings.display_device = "sRGB"
        try:
            sc.view_settings.view_transform = render["view_transform"]
        except TypeError:
            diag.add("warning", "view_transform_unavailable",
                     f"view transform {render['view_transform']} is not available; using Standard")
            sc.view_settings.view_transform = "Standard"
        try:
            sc.view_settings.look = render.get("look") or "None"
        except TypeError:
            diag.add("warning", "look_unavailable", f"look {render.get('look')} is not available; using None")
            sc.view_settings.look = "None"
        sc.view_settings.exposure = render["exposure"]
        sc.view_settings.gamma = render["gamma"]
        im = r.image_settings
        im.file_format = fmt
        if fmt == "PNG":
            im.color_mode = "RGBA" if render["transparent_background"] else "RGB"
            im.color_depth = render["png_color_depth"]
            im.compression = 15
        elif fmt == "OPEN_EXR":
            im.color_mode = "RGBA" if render["transparent_background"] else "RGB"
            im.color_depth = render["exr_color_depth"]
            im.exr_codec = render["exr_codec"]
        elif fmt == "JPEG":
            im.color_mode = "RGB"
            im.quality = 90
        r.use_file_extension = False
        r.use_overwrite = True
