"""Runs INSIDE Blender:  blender -b --factory-startup -noaudio -P object_scene_builder.py -- spec.json

Real-object explainer scenes for the Study channel (the science of real objects). The object is built from a
parametric part list with real dimensions in metres (from the topic's model in config/objects_curriculum.yaml),
never from an AI-generated mesh, so its proportions are right. A timeline of events, each at the second its word
is spoken, animates it:

    show / hide       parts pop in (scale 0 -> 1) or out
    explode / gather  parts slide out along their own explode vector, and back
    ghost / solid     a part turns see-through (cut-away view) or solid again
    spin              a part turns about an axis at deg/s (fans, turntables, rotors)
    move              a part slides to a new position
    tint              a part's colour fades to another (heating, cooling, stress)
    pulse             a part glows briefly (draws the eye to it as it is named)
    wave              a travelling or standing sine wave between two points appears / disappears
    label             a text label with a leader line pointing at a part   } drawn afterwards as crisp 2D overlays
    callout           a large number or short phrase near a part ("2.45 GHz") } (object_overlay.py) from anchors.json
    camera            the camera eases to frame a set of parts (or the whole object) from an angle

Spec (JSON): {width, height, fps, seconds, engine, samples, out_dir, frame_start?, frame_end?,
              palette: {...}, parts: [...], events: [...]}
Part: {id, kind: box|hollow_box|cylinder|tube|sphere|cone|torus|mesh_plate|helix|path|arc_wall|slab_text,
       size: [x, y, z] (box) or radius/depth/..., pos: [x, y, z], rot: [deg x, y, z], color, metal, rough,
       alpha, glow, explode: [dx, dy, dz], hidden: bool}
The camera framing works from bounding boxes and the frame's aspect, so the same spec renders a 16:9 long-form
shot and a 9:16 Short (re-framed, never cropped).
"""
import json
import math
import sys

import bpy  # type: ignore
from mathutils import Vector  # type: ignore

PALETTE = {"bg_top": "#0B1220", "bg_bottom": "#1B2A41", "floor": "#121A27", "label": "#FFFFFF",
           "leader": "#9FB3C8", "callout": "#FFD166", "wave": "#4CC9F0", "glow": "#FF9F1C"}


# ------------------------------------------------------------------ helpers
def rgb(h, a=1.0):
    h = h.lstrip("#")
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return tuple(x ** 2.2 for x in c) + (a,)   # sRGB -> linear


def ease(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def material(name, color, metal=0.0, rough=0.5, alpha=1.0, glow=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = rgb(color)
    b.inputs["Metallic"].default_value = metal
    b.inputs["Roughness"].default_value = rough
    b.inputs["Alpha"].default_value = alpha
    if "Emission Color" in b.inputs:
        b.inputs["Emission Color"].default_value = rgb(color)
        b.inputs["Emission Strength"].default_value = glow
    m.diffuse_color = rgb(color, alpha)          # Workbench uses this
    m.blend_method = "BLEND" if alpha < 1 else "OPAQUE"
    return m


def bsdf(obj):
    return obj.active_material.node_tree.nodes["Principled BSDF"]


def new_obj(op, **kw):
    op(**kw)
    return bpy.context.object


def build_part(p):
    k, pos = p["kind"], Vector(p.get("pos", (0, 0, 0)))
    if k == "box":
        o = new_obj(bpy.ops.mesh.primitive_cube_add, size=1, location=pos)
        o.scale = Vector(p["size"])
        bevel(o, p.get("bevel", 0.004))
    elif k == "hollow_box":           # open on one side (+y: the front, unless "open" says otherwise)
        o = new_obj(bpy.ops.mesh.primitive_cube_add, size=1, location=pos)
        o.scale = Vector(p["size"])
        # bake only the size: the part keeps its position as its origin, so explode/gather/spin move it from there
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="DESELECT")
        bpy.ops.object.mode_set(mode="OBJECT")
        axis = {"+y": (1, 1), "-y": (1, -1), "+z": (2, 1), "+x": (0, 1)}[p.get("open", "-y")]
        for f in o.data.polygons:
            f.select = abs(f.normal[axis[0]] - axis[1]) < 1e-3
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.delete(type="FACE")
        bpy.ops.object.mode_set(mode="OBJECT")
        sol = o.modifiers.new("wall", "SOLIDIFY")
        sol.thickness = p.get("wall", 0.006)
    elif k == "cylinder":
        o = new_obj(bpy.ops.mesh.primitive_cylinder_add, radius=p["radius"], depth=p["depth"], location=pos,
                    vertices=p.get("vertices", 64))
        bevel(o, p.get("bevel", 0.002))
    elif k == "tube":
        o = new_obj(bpy.ops.mesh.primitive_cylinder_add, radius=p["radius"], depth=p["depth"], location=pos,
                    vertices=64)
        # remove only the two end caps (selecting cap faces in vertex mode would take every side face with them)
        import bmesh  # type: ignore
        bm = bmesh.new()
        bm.from_mesh(o.data)
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if abs(abs(f.normal.z) - 1) < 1e-3], context="FACES_ONLY")
        bm.to_mesh(o.data)
        bm.free()
        o.modifiers.new("wall", "SOLIDIFY").thickness = p.get("wall", 0.004)
    elif k == "sphere":
        o = new_obj(bpy.ops.mesh.primitive_uv_sphere_add, radius=p["radius"], location=pos, segments=48, ring_count=24)
        bpy.ops.object.shade_smooth()
    elif k == "cone":
        o = new_obj(bpy.ops.mesh.primitive_cone_add, radius1=p["radius"], radius2=p.get("radius2", 0),
                    depth=p["depth"], location=pos, vertices=64)
    elif k == "torus":
        o = new_obj(bpy.ops.mesh.primitive_torus_add, major_radius=p["radius"], minor_radius=p["minor"], location=pos,
                    major_segments=64, minor_segments=16)
        bpy.ops.object.shade_smooth()
    elif k == "mesh_plate":          # a perforated sheet (e.g. a microwave door screen): a wire grid
        o = new_obj(bpy.ops.mesh.primitive_grid_add, x_subdivisions=p.get("cells", 40), y_subdivisions=p.get("cells", 40),
                    size=1, location=pos)
        o.scale = (p["size"][0], p["size"][1], 1)
        w = o.modifiers.new("wire", "WIREFRAME")
        w.thickness = p.get("wire", 0.0015)
    elif k == "helix":               # a coil / spring / winding
        curve = bpy.data.curves.new(p["id"], "CURVE")
        curve.dimensions = "3D"
        sp = curve.splines.new("POLY")
        turns, r, h, n = p.get("turns", 8), p["radius"], p["depth"], 24
        pts = [(r * math.cos(2 * math.pi * i / n), r * math.sin(2 * math.pi * i / n), h * i / (n * turns) - h / 2)
               for i in range(n * turns + 1)]
        sp.points.add(len(pts) - 1)
        for pt, (x, y, z) in zip(sp.points, pts):
            pt.co = (x, y, z, 1)
        curve.bevel_depth = p.get("wire", 0.002)
        o = bpy.data.objects.new(p["id"], curve)
        bpy.context.collection.objects.link(o)
        o.location = pos
    elif k == "arc_wall":            # a curved wall (dam, tank): pos = the arc's centre at the wall's base;
        # the arc is centred on +y, outer face at radius, inner face at radius - thickness
        r, t, h, n = p["radius"], p["thickness"], p["height"], int(p.get("segments", 32))
        span = math.radians(p.get("span_deg", 90))
        verts, faces = [], []
        for i in range(n + 1):
            a = -span / 2 + span * i / n
            for rr in (r, r - t):
                for z in (0.0, h):
                    verts.append((rr * math.sin(a), rr * math.cos(a), z))
        for i in range(n):
            o, q = 4 * i, 4 * (i + 1)          # per step: outer-bottom, outer-top, inner-bottom, inner-top
            faces += [(o, q, q + 1, o + 1), (o + 2, o + 3, q + 3, q + 2), (o + 1, q + 1, q + 3, o + 3), (o, o + 2, q + 2, q)]
        faces += [(0, 1, 3, 2), (4 * n, 4 * n + 2, 4 * n + 3, 4 * n + 1)]
        mesh = bpy.data.meshes.new(p["id"])
        mesh.from_pydata(verts, [], faces)
        mesh.update()
        o = bpy.data.objects.new(p["id"], mesh)
        bpy.context.collection.objects.link(o)
        o.location = pos
    elif k == "path":                # a cable, pipe or wire through points (relative to pos)
        curve = bpy.data.curves.new(p["id"], "CURVE")
        curve.dimensions = "3D"
        sp = curve.splines.new("POLY")
        sp.points.add(len(p["points"]) - 1)
        for pt, (x, y, z) in zip(sp.points, p["points"]):
            pt.co = (x, y, z, 1)
        curve.bevel_depth = p.get("wire", 0.002)
        curve.bevel_resolution = 3
        curve.use_fill_caps = True
        o = bpy.data.objects.new(p["id"], curve)
        bpy.context.collection.objects.link(o)
        o.location = pos
    elif k == "slab_text":           # flat raised text on a part (e.g. a dial number)
        o = new_obj(bpy.ops.object.text_add, location=pos)
        o.data.body = p["text"]
        o.data.size = p.get("text_size", 0.03)
        o.data.extrude = 0.001
    else:
        raise ValueError(f"unknown part kind {k!r}")
    o.name = p["id"]
    if p.get("rot"):
        o.rotation_euler = [math.radians(a) for a in p["rot"]]
    o.data.materials.clear() if hasattr(o.data, "materials") else None
    o.data.materials.append(material(p["id"] + "_m", p.get("color", "#B8C2CC"), p.get("metal", 0.0),
                                     p.get("rough", 0.5), p.get("alpha", 1.0), p.get("glow", 0.0)))
    arr = p.get("array")                 # repeated copies (cooling fins, buttons, bolts) that move with the part
    if arr and int(arr.get("count", 1)) > 1:
        bpy.context.view_layer.update()
        for k in range(1, int(arr["count"])):
            c = o.copy()                 # shares the mesh and the material, so a tint or a glow reaches every copy
            bpy.context.collection.objects.link(c)
            c.name = f"{p['id']}__{k}"
            c.location = o.location + Vector(arr["step"]) * k
            bpy.context.view_layer.update()
            mw = c.matrix_world.copy()
            c.parent = o
            c.matrix_world = mw
    return o


def bevel(o, width):
    if width > 0:
        b = o.modifiers.new("bevel", "BEVEL")
        b.width, b.segments = width, 2


def family(objs):
    """The objects with all their children (an assembly: a magnetron with its fins, magnets and antenna)."""
    out, todo = [], list(objs)
    while todo:
        o = todo.pop()
        if o not in out:
            out.append(o)
            todo.extend(o.children)
    return out


def bbox(objs):
    pts = [o.matrix_world @ Vector(c) for o in family(objs) for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    return lo, hi


# ------------------------------------------------------------------ scene
def build_world(spec, pal):
    sc = bpy.context.scene
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = rgb(pal["bg_top"])
    bg.inputs["Strength"].default_value = 0.6
    floor = new_obj(bpy.ops.mesh.primitive_plane_add, size=60, location=(0, 0, spec.get("floor_z", 0.0)))
    floor.name = "_floor"
    floor.data.materials.append(material("_floor_m", pal["floor"], 0.0, 0.5))
    # three area lights, placed and powered for the object's size (unit 0.3 m = a microwave; a fridge is 3x)
    k = max(0.5, float(spec.get("unit", 0.3)) / 0.3)
    for loc, energy, size, rot, colour in (((1.6, -2.0, 2.4), 600, 2.0, (50, 0, 38), None),
                                           ((-2.0, 2.2, 1.6), 350, 1.5, (-60, 0, 220), "#7FDBFF"),
                                           ((-2.0, -2.5, 0.8), 120, 3.0, (70, 0, -40), None),
                                           ((1.8, 2.6, 3.2), 110, 2.5, (-40, 0, 145), None)):   # a soft light on the back
        light = new_obj(bpy.ops.object.light_add, type="AREA", location=tuple(c * k for c in loc))
        light.data.energy, light.data.size = energy * k * k, size * k
        light.rotation_euler = tuple(math.radians(r) for r in rot)
        if colour:
            light.data.color = rgb(colour)[:3]


def setup_render(spec):
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y = spec["width"], spec["height"]
    sc.render.resolution_percentage = int(spec.get("scale", 100))
    sc.render.fps = spec["fps"]
    sc.frame_start = int(spec.get("frame_start", 1))
    sc.frame_end = int(spec.get("frame_end", round(spec["seconds"] * spec["fps"])))
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.filepath = spec["out_dir"].rstrip("/") + "/f_"
    sc.view_settings.view_transform = "AgX" if "AgX" in [i.identifier for i in sc.view_settings.bl_rna.properties[
        "view_transform"].enum_items] else "Filmic"
    sc.view_settings.look = "None"
    eng = spec.get("engine", "CYCLES")
    sc.render.engine = eng
    if eng == "CYCLES":
        sc.cycles.device = "GPU" if spec.get("gpu") else "CPU"
        sc.cycles.samples = int(spec.get("samples", 24))
        sc.cycles.use_denoising = True
        # Clean product-render look at the lowest cost: few bounces, no caustics, adaptive sampling + OIDN.
        sc.cycles.max_bounces, sc.cycles.diffuse_bounces, sc.cycles.glossy_bounces = 4, 2, 2
        sc.cycles.transmission_bounces, sc.cycles.transparent_max_bounces = 4, 6
        sc.cycles.caustics_reflective = sc.cycles.caustics_refractive = False
        sc.cycles.adaptive_threshold = float(spec.get("noise_threshold", 0.04))
        sc.cycles.denoising_prefilter = "FAST"
        sc.cycles.use_adaptive_sampling = True
        sc.render.use_persistent_data = True
    elif eng == "BLENDER_WORKBENCH":
        sh = sc.display.shading
        sh.light, sh.color_type = "STUDIO", "MATERIAL"
        sh.show_cavity, sh.show_shadows = True, True
        sc.display.render_aa = spec.get("aa", "8")


# ------------------------------------------------------------------ animation
class Timeline:
    def __init__(self, spec, objs):
        self.fps = spec["fps"]
        self.objs = objs
        self.parts = {p["id"]: p for p in spec["parts"]}

    def f(self, t):
        return max(1, round(t * self.fps) + 1)

    def key_scale(self, o, t, value):
        o.scale = value
        o.keyframe_insert("scale", frame=self.f(t))

    def show(self, e, on=True):
        for pid in e["ids"]:
            o, base = self.objs[pid], Vector(self.base_scale[pid])
            d = e.get("dur", 0.35)
            self.key_scale(o, e["t"], base if not on else base * 0.001)
            self.key_scale(o, e["t"] + d, base * 0.001 if not on else base)

    def explode(self, e, out=True):
        d = e.get("dur", 1.2)
        for pid in e["ids"]:
            o, p = self.objs[pid], self.parts[pid]
            base = Vector(p.get("pos", (0, 0, 0)))
            off = Vector(p.get("explode", (0, 0, 0))) * e.get("amount", 1.0)
            a, b = (base, base + off) if out else (base + off, base)
            o.location = a
            o.keyframe_insert("location", frame=self.f(e["t"]))
            o.location = b
            o.keyframe_insert("location", frame=self.f(e["t"] + d))

    def shift(self, e):
        """A mechanism step: a part slides by an offset and/or turns by an angle from wherever it is now,
        eased in and out (a key going in, a pin lifting, a plug turning a quarter)."""
        o = self.objs[e["id"]]
        t0, t1 = self.f(e["t"]), self.f(e["t"] + e.get("dur", 1.0))
        if e.get("by"):
            o.keyframe_insert("location", frame=t0)
            o.location = o.location + Vector(e["by"])
            o.keyframe_insert("location", frame=t1)
        if e.get("turn"):
            ax = "xyz".index(e["turn"][0])
            o.keyframe_insert("rotation_euler", index=ax, frame=t0)
            o.rotation_euler[ax] += math.radians(float(e["turn"][1]))
            o.keyframe_insert("rotation_euler", index=ax, frame=t1)

    def move(self, e):
        o = self.objs[e["id"]]
        o.keyframe_insert("location", frame=self.f(e["t"]))
        o.location = Vector(e["to"])
        o.keyframe_insert("location", frame=self.f(e["t"] + e.get("dur", 1.0)))

    def members(self, ids):
        """Objects an appearance change applies to: each part with its sub-parts (materials not shared twice)."""
        seen, out = set(), []
        for o in family([self.objs[i] for i in ids]):
            m = o.active_material
            if m is not None and m.name not in seen:
                seen.add(m.name)
                out.append(o)
        return out

    def alpha(self, e, value):
        for o in self.members(e["ids"]):
            m = o.active_material
            m.blend_method = "BLEND"
            node = bsdf(o).inputs["Alpha"]
            node.keyframe_insert("default_value", frame=self.f(e["t"]))
            node.default_value = value
            node.keyframe_insert("default_value", frame=self.f(e["t"] + e.get("dur", 0.8)))
            m.diffuse_color[3] = value

    def spin(self, e):
        o = self.objs[e["id"]]
        ax = "xyz".index(e.get("axis", "z"))
        start = o.rotation_euler[ax]
        o.keyframe_insert("rotation_euler", index=ax, frame=self.f(e["t"]))
        o.rotation_euler[ax] = start + math.radians(e["deg_per_s"] * e["dur"])
        o.keyframe_insert("rotation_euler", index=ax, frame=self.f(e["t"] + e["dur"]))
        for fc in o.animation_data.action.fcurves:
            if fc.data_path == "rotation_euler" and fc.array_index == ax:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"

    def tint(self, e):
        for o in self.members(e["ids"]):
            node = bsdf(o).inputs["Base Color"]
            node.keyframe_insert("default_value", frame=self.f(e["t"]))
            node.default_value = rgb(e["color"])
            node.keyframe_insert("default_value", frame=self.f(e["t"] + e.get("dur", 1.5)))

    def pulse(self, e):
        for o in self.members(e["ids"]):
            node = bsdf(o).inputs.get("Emission Strength")
            if node is None:
                continue
            node.keyframe_insert("default_value", frame=self.f(e["t"]))
            node.default_value = e.get("strength", 3.0)
            node.keyframe_insert("default_value", frame=self.f(e["t"] + 0.25))
            node.default_value = 0.0
            node.keyframe_insert("default_value", frame=self.f(e["t"] + e.get("dur", 1.0)))


WAVES = []


def add_wave(tl, e, pal):
    """A sine ribbon from a to b; standing=True oscillates in place, otherwise it travels a -> b."""
    a, b = Vector(e["from"]), Vector(e["to"])
    n = 160
    mesh = bpy.data.meshes.new("_wave")
    verts = [(0, 0, 0)] * (2 * n)
    faces = [(i, i + 1, n + i + 1, n + i) for i in range(n - 1)]
    mesh.from_pydata(verts, [], faces)
    o = bpy.data.objects.new(f"_wave_{e['t']}", mesh)
    bpy.context.collection.objects.link(o)
    o.data.materials.append(material(o.name + "_m", e.get("color", pal["wave"]), 0, 0.4, 1.0, 12.0))
    WAVES.append({"obj": o, "a": a, "b": b, "n": n, "amp": e.get("amp", 0.02), "length": e.get("wavelength", 0.12),
                  "width": e.get("width", 0.009), "speed": e.get("speed", 0.25), "standing": e.get("standing", False),
                  "t0": e["t"], "t1": e["t"] + e.get("dur", 4.0), "up": Vector(e.get("up", (0, 0, 1))),
                  "fps": tl.fps})


def update_waves(scene, *_):
    t = (scene.frame_current - 1) / scene.render.fps
    for w in WAVES:
        on = w["t0"] <= t <= w["t1"]
        fade = ease((t - w["t0"]) / 0.4) * ease((w["t1"] - t) / 0.4) if on else 0.0
        axis = w["b"] - w["a"]
        side = axis.cross(w["up"]).normalized() * w["width"]
        verts = []
        for i in range(w["n"]):
            u = i / (w["n"] - 1)
            x = u * axis.length
            k = 2 * math.pi / w["length"]
            if w["standing"]:
                y = math.sin(k * x) * math.cos(2 * math.pi * t * 1.2)
            else:
                y = math.sin(k * x - 2 * math.pi * t * w["speed"] / w["length"] * w["length"] * 4)
                y *= ease(min(1.0, (t - w["t0"]) * w["speed"] * 4 / max(u, 1e-3) if u else 1.0))
            p = w["a"] + axis * u + w["up"] * (y * w["amp"] * fade)
            verts.append(p)
        co = [p - side for p in verts] + [p + side for p in verts]
        for v, c in zip(w["obj"].data.vertices, co):
            v.co = c
        w["obj"].data.update()
        w["obj"].hide_render = fade <= 0.001


def frame_camera(cam, target_objs, aspect, angle, height, lens, margin, min_radius=0.0):
    """Camera position that fits the parts' box in the frame: their width against the horizontal field of view and
    their height (as seen from this elevation) against the vertical one, so a long low object (a pedal-to-wheel
    brake) fills the frame as well as a cube does. min_radius stops a tiny part from filling the whole frame."""
    lo, hi = bbox(target_objs)
    centre = (lo + hi) / 2
    ext = hi - lo
    half_xy = max(math.hypot(ext.x, ext.y) / 2, min_radius, 1e-3)
    half_z = max(ext.z / 2, min_radius * 0.5, 1e-3)
    a, h = math.radians(angle), math.radians(height)
    fov_h = 2 * math.atan(36 / 2 / lens)             # sensor width 36 mm (sensor_fit HORIZONTAL)
    fov_v = 2 * math.atan(math.tan(fov_h / 2) / aspect)
    seen_h = half_z * math.cos(h) + half_xy * math.sin(h)
    dist = max(half_xy * margin / math.tan(fov_h / 2), seen_h * margin / math.tan(fov_v / 2))
    dist += half_xy * 0.35                           # the near side is closer than the centre
    pos = centre + Vector((math.sin(a) * math.cos(h), -math.cos(a) * math.cos(h), math.sin(h))) * dist
    return pos, centre


def export_anchors(spec, objs, cam, tl):
    """anchors.json: per frame, where each labelled part's centre is on screen (x, y in 0-1 from top-left) and how
    big it looks (r: half its projected size, in frame heights), so 2D labels can point at it."""
    from bpy_extras.object_utils import world_to_camera_view  # type: ignore
    sc = bpy.context.scene
    ids = sorted({e["id"] for e in spec["events"] if e["type"] in ("label", "callout") and e.get("id")})
    out = {"fps": spec["fps"], "width": spec["width"], "height": spec["height"], "frame_start": sc.frame_start,
           "parts": {i: [] for i in ids}}
    if not ids:
        return
    step = int(spec.get("anchor_step", 1))
    for f in range(sc.frame_start, sc.frame_end + 1, step):
        sc.frame_set(f)
        for i in ids:
            lo, hi = bbox([objs[i]])
            c = world_to_camera_view(sc, cam, (lo + hi) / 2)
            corners = [world_to_camera_view(sc, cam, Vector((x, y, z))) for x in (lo.x, hi.x) for y in (lo.y, hi.y)
                       for z in (lo.z, hi.z)]
            r = max(max(abs(k.x - c.x) * spec["width"] / spec["height"], abs(k.y - c.y)) for k in corners)
            out["parts"][i].append([round(c.x, 4), round(1 - c.y, 4), round(r, 4), int(c.z > 0)])
    out["step"] = step
    with open(spec["out_dir"].rstrip("/") + "/anchors.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    sc.frame_set(sc.frame_start)


def main():
    spec = json.loads(open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8").read())
    pal = {**PALETTE, **(spec.get("palette") or {})}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    setup_render(spec)
    build_world(spec, pal)
    objs = {p["id"]: build_part(p) for p in spec["parts"]}
    bpy.context.view_layer.update()                  # world matrices include each part's rotation before parenting
    for p in spec["parts"]:                          # e.g. a bowl that turns with the turntable
        if p.get("parent"):
            child, parent = objs[p["id"]], objs[p["parent"]]
            mw = child.matrix_world.copy()
            child.parent = parent
            child.matrix_parent_inverse = parent.matrix_world.inverted()
            child.matrix_world = mw
    bpy.context.view_layer.update()
    sc = bpy.context.scene
    aspect = spec["width"] / spec["height"]
    unit = float(spec.get("unit", 0.3))              # label sizes scale with the object (metres)

    cam_data = bpy.data.cameras.new("cam")
    cam_data.sensor_fit = "HORIZONTAL"
    cam_data.lens = spec.get("lens", 50 if aspect >= 1 else 28)
    cam_data.clip_start, cam_data.clip_end = 0.001, 500
    cam = bpy.data.objects.new("cam", cam_data)
    sc.collection.objects.link(cam)
    sc.camera = cam
    target = bpy.data.objects.new("cam_target", None)
    sc.collection.objects.link(target)
    tr = cam.constraints.new("TRACK_TO")
    tr.target, tr.track_axis, tr.up_axis = target, "TRACK_NEGATIVE_Z", "UP_Y"

    tl = Timeline(spec, objs)
    tl.base_scale = {pid: tuple(o.scale) for pid, o in objs.items()}
    for p in spec["parts"]:                          # hidden parts start invisible
        if p.get("hidden"):
            tl.key_scale(objs[p["id"]], 0, Vector(tl.base_scale[p["id"]]) * 0.001)

    cams = [e for e in spec["events"] if e["type"] == "camera"] or [{"t": 0, "type": "camera"}]
    for e in sorted(cams, key=lambda e: e["t"]):
        framed = {q["id"] for q in spec["parts"] if not q.get("no_frame")}     # e.g. water under a bridge
        tgt = [objs[i] for i in e.get("ids") or []] or [o for k, o in objs.items() if k in framed]
        pos, centre = frame_camera(cam, tgt, aspect, e.get("angle", 30), e.get("height", 22), cam_data.lens,
                                   e.get("margin", 1.6 if aspect >= 1 else 1.35), unit * 0.5)
        f0, f1 = tl.f(e["t"]), tl.f(e["t"] + e.get("dur", 1.6))
        if e["t"] > 0:
            cam.keyframe_insert("location", frame=f0)
            target.keyframe_insert("location", frame=f0)
        cam.location, target.location = pos, centre
        cam.keyframe_insert("location", frame=f1 if e["t"] > 0 else 1)
        target.keyframe_insert("location", frame=f1 if e["t"] > 0 else 1)
    # slow drift so no frame is ever a still picture
    drift = float(spec.get("drift_deg_per_s", 1.2))
    if drift:
        pivot = bpy.data.objects.new("cam_pivot", None)
        sc.collection.objects.link(pivot)
        cam.parent = pivot
        pivot.keyframe_insert("rotation_euler", index=2, frame=1)
        pivot.rotation_euler[2] = math.radians(drift * spec["seconds"])
        # keyed on the whole video's last frame (not this shard's), so every shard drifts at the same speed
        pivot.keyframe_insert("rotation_euler", index=2, frame=round(spec["seconds"] * spec["fps"]))
        for fc in pivot.animation_data.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"

    for e in sorted(spec["events"], key=lambda e: e["t"]):
        kind = e["type"]
        if kind == "show":
            tl.show(e, True)
        elif kind == "hide":
            tl.show(e, False)
        elif kind == "explode":
            tl.explode(e, True)
        elif kind == "gather":
            tl.explode(e, False)
        elif kind == "ghost":
            tl.alpha(e, e.get("alpha", 0.18))
        elif kind == "solid":
            tl.alpha(e, 1.0)
        elif kind == "spin":
            tl.spin(e)
        elif kind == "move":
            tl.move(e)
        elif kind == "shift":
            tl.shift(e)
        elif kind == "tint":
            tl.tint(e)
        elif kind == "pulse":
            tl.pulse(e)
        elif kind == "wave":
            add_wave(tl, e, pal)
        elif kind in ("label", "callout"):
            pass                                     # drawn by object_overlay.py from anchors.json
        elif kind != "camera":
            raise ValueError(f"unknown event {kind!r}")
    # every eased move: smooth in and out
    for ob in bpy.data.objects:
        ad = ob.animation_data
        if ad and ad.action:
            for fc in ad.action.fcurves:
                for kp in fc.keyframe_points:
                    if kp.interpolation != "LINEAR":
                        kp.interpolation = "BEZIER"
                        kp.easing = "AUTO"
    if WAVES:
        bpy.app.handlers.frame_change_pre.append(update_waves)
    export_anchors(spec, objs, cam, tl)
    if spec.get("still_at") is not None:             # one test frame
        sc.frame_set(tl.f(spec["still_at"]))
        sc.render.filepath = spec["out_dir"].rstrip("/") + f"/still_{spec['still_at']}.png"
        bpy.ops.render.render(write_still=True)
    else:
        bpy.ops.render.render(animation=True)


if __name__ == "__main__":
    main()
