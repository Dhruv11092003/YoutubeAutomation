"""Runs INSIDE Blender:  blender -b --factory-startup -noaudio -P blender_scene_builder.py -- plan.json

Builds (or loads) a stylised low-poly environment and renders one PNG sequence per shot.

* If plan["template"] points to a .blend, it is opened and its objects named "Hero_*",
  "Target" and "Camera" are animated; nothing else is touched (reusable art-directed templates).
* Otherwise a procedural low-poly scene is built: faceted terrain, low-poly trees and rocks,
  a gradient sky, sun + rim lights, floating motes, and one hero prop per beat.

Camera moves per shot: dolly_in, orbit, crane_up, whip_pan, push_low, static. The final shot
re-uses the first shot's starting pose so the Short loops seamlessly.

Shots marked "still" (parallax_25d / ai_video_hook in visual_router.py) render ONE keyframe
(key.png) at still_scale/still_samples instead of an animation; the 2.5D move is added later.
plan["prop_meshes"] maps a hero name to an .obj/.glb (e.g. from TripoSR) that replaces the
procedural hero.
"""
import json
import math
import os
import random
import sys

import bpy  # type: ignore

PALETTES = {
    "cool_dusk": {"sky_top": "#14213D", "sky_mid": "#3D5A80", "sky_horizon": "#F4A261", "ground": "#2B3A55",
                  "ground2": "#3E5C76", "tree": "#2D6A4F", "trunk": "#5C4033", "rock": "#6C757D",
                  "accent": "#4CC9F0", "accent2": "#F72585", "sun": "#FFD6A5", "rim": "#7FDBFF", "text": "#FFFFFF"},
    "warm_sunset": {"sky_top": "#FF7E5F", "sky_mid": "#FDB777", "sky_horizon": "#FFE5B4", "ground": "#C97B4A",
                    "ground2": "#E09F3E", "tree": "#6A994E", "trunk": "#7F5539", "rock": "#B08968",
                    "accent": "#FFD166", "accent2": "#EF476F", "sun": "#FFE8C2", "rim": "#FFB4A2", "text": "#FFFFFF"},
}
MOOD_LIGHT = {  # sun strength, rim strength, accent emission
    "calm": (3.0, 300, 2.0), "tense": (2.0, 700, 3.0), "wonder": (3.5, 500, 6.0),
    "warm": (4.0, 350, 3.0), "dramatic": (1.6, 900, 4.0),
}
HERO_POS = (0.0, 0.0, 1.6)


def hexrgb(h, alpha=1.0):
    h = h.lstrip("#")
    srgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in srgb]
    return (*lin, alpha)


def set_input(node, names, value):
    for n in names if isinstance(names, (list, tuple)) else [names]:
        if n in node.inputs:
            node.inputs[n].default_value = value
            return


def material(name, color, rough=0.85, emission=None, strength=0.0, transmission=0.0, metallic=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    set_input(bsdf, "Base Color", hexrgb(color))
    set_input(bsdf, "Roughness", rough)
    set_input(bsdf, "Metallic", metallic)
    if transmission:
        set_input(bsdf, ["Transmission Weight", "Transmission"], transmission)
        set_input(bsdf, "IOR", 1.31)
    if emission:
        set_input(bsdf, ["Emission Color", "Emission"], hexrgb(emission))
        set_input(bsdf, "Emission Strength", strength)
    return mat


def assign(obj, mat):
    obj.data.materials.clear()
    obj.data.materials.append(mat)


def flat(obj):
    for poly in getattr(obj.data, "polygons", []):
        poly.use_smooth = False


def active():
    return bpy.context.view_layer.objects.active


def join(objs, name):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.join()
    o = active()
    o.name = name
    return o


# ------------------------------------------------------------------ environment

def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete()
    for block in (bpy.data.meshes, bpy.data.materials, bpy.data.lights, bpy.data.cameras, bpy.data.curves):
        for item in list(block):
            if item.users == 0:
                block.remove(item)


def build_sky(pal):
    world = bpy.data.worlds.new("Sky")
    bpy.context.scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    coord = nt.nodes.new("ShaderNodeTexCoord")
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    rng = nt.nodes.new("ShaderNodeMapRange")
    rng.inputs["From Min"].default_value = -0.15
    rng.inputs["From Max"].default_value = 0.85
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    els = ramp.color_ramp.elements
    els[0].position, els[0].color = 0.0, hexrgb(pal["sky_horizon"])
    els[1].position, els[1].color = 1.0, hexrgb(pal["sky_top"])
    mid = els.new(0.35)
    mid.color = hexrgb(pal["sky_mid"])
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Strength"].default_value = 1.0
    out = nt.nodes.new("ShaderNodeOutputWorld")
    nt.links.new(coord.outputs["Generated"], sep.inputs[0])
    nt.links.new(sep.outputs["Z"], rng.inputs["Value"])
    nt.links.new(rng.outputs["Result"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bg.inputs["Color"])
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def build_terrain(pal, rnd):
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=48, y_subdivisions=48, size=80, location=(0, 0, 0))
    ground = active()
    ground.name = "Terrain"
    for v in ground.data.vertices:
        d = math.hypot(v.co.x, v.co.y)
        hill = 0.0 if d < 7 else min(6.0, (d - 7) * 0.18) * (0.6 + 0.4 * math.sin(v.co.x * 0.21) * math.cos(v.co.y * 0.17))
        v.co.z = hill + rnd.uniform(-0.18, 0.18)
    flat(ground)
    assign(ground, material("Ground", pal["ground"], 0.95))
    # a raised plinth for the hero so every camera angle reads clearly
    bpy.ops.mesh.primitive_cylinder_add(vertices=7, radius=2.2, depth=0.5, location=(0, 0, 0.2))
    plinth = active()
    plinth.name = "Plinth"
    flat(plinth)
    assign(plinth, material("Plinth", pal["ground2"], 0.8))


def build_tree(pal, loc, scale, rnd, mats):
    bpy.ops.mesh.primitive_cylinder_add(vertices=6, radius=0.18 * scale, depth=1.2 * scale,
                                        location=(loc[0], loc[1], loc[2] + 0.6 * scale))
    trunk = active()
    assign(trunk, mats["trunk"])
    parts = [trunk]
    for k in range(3):
        bpy.ops.mesh.primitive_cone_add(vertices=7, radius1=(1.1 - 0.25 * k) * scale, depth=1.4 * scale,
                                        location=(loc[0], loc[1], loc[2] + (1.4 + 0.7 * k) * scale))
        cone = active()
        cone.rotation_euler.z = rnd.uniform(0, 6.28)
        assign(cone, mats["tree"])
        parts.append(cone)
    obj = join(parts, "Tree")
    flat(obj)
    return obj


def build_rock(pal, loc, scale, rnd, mats):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=scale, location=loc)
    rock = active()
    rock.scale = (rnd.uniform(0.8, 1.4), rnd.uniform(0.8, 1.3), rnd.uniform(0.5, 0.9))
    rock.rotation_euler = (rnd.uniform(0, 1), rnd.uniform(0, 1), rnd.uniform(0, 6.28))
    flat(rock)
    assign(rock, mats["rock"])
    return rock


def scatter(pal, rnd, density=1.0):
    mats = {"tree": material("Tree", pal["tree"], 0.9), "trunk": material("Trunk", pal["trunk"], 0.9),
            "rock": material("Rock", pal["rock"], 0.95)}
    for _ in range(int(46 * density)):
        a, d = rnd.uniform(0, 6.28), rnd.uniform(9, 34)
        x, y = math.cos(a) * d, math.sin(a) * d
        z = min(6.0, (d - 7) * 0.18) * 0.6
        if rnd.random() < 0.7:
            build_tree(pal, (x, y, z - 0.1), rnd.uniform(0.8, 1.8), rnd, mats)
        else:
            build_rock(pal, (x, y, z), rnd.uniform(0.4, 1.2), rnd, mats)


def build_lights(pal):
    bpy.ops.object.light_add(type="SUN", location=(8, -6, 12))
    sun = active()
    sun.name = "Sun"
    sun.data.color = hexrgb(pal["sun"])[:3]
    sun.data.angle = math.radians(6)
    sun.rotation_euler = (math.radians(52), math.radians(8), math.radians(38))
    bpy.ops.object.light_add(type="AREA", location=(-3, 6, 5))
    rim = active()
    rim.name = "Rim"
    rim.data.size = 6
    rim.data.color = hexrgb(pal["rim"])[:3]
    c = rim.constraints.new("TRACK_TO")
    c.target = bpy.data.objects["Target"]
    return sun, rim


def build_motes(pal, rnd, count=18):
    mat = material("Mote", pal["accent"], 0.4, pal["accent"], 4.0)
    for i in range(count):
        a, d = rnd.uniform(0, 6.28), rnd.uniform(2.5, 7)
        base = (math.cos(a) * d, math.sin(a) * d, rnd.uniform(1.0, 4.5))
        bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=rnd.uniform(0.04, 0.09), location=base)
        m = active()
        m.name = f"Mote_{i}"
        assign(m, mat)
        for axis, amp, spd in ((2, 0.35, rnd.uniform(0.3, 0.7)), (0, 0.25, rnd.uniform(0.2, 0.5))):
            fc = m.driver_add("location", axis)
            fc.driver.expression = f"{base[axis]:.3f} + {amp}*sin(frame*{spd / 30:.4f} + {i})"


# ------------------------------------------------------------------ heroes

def _prim(kind, **kw):
    getattr(bpy.ops.mesh, f"primitive_{kind}_add")(**kw)
    return active()


def build_hero(kind, pal, label=None):
    x, y, z = HERO_POS
    acc, acc2 = pal["accent"], pal["accent2"]
    parts = []
    if kind == "orb":
        o = _prim("uv_sphere", segments=24, ring_count=12, radius=1.0, location=(x, y, z))
        assign(o, material("Orb", acc, 0.2, acc, 2.5))
        parts = [o]
    elif kind in ("crystal", "ice"):
        o = _prim("ico_sphere" if kind == "crystal" else "cube", **({"subdivisions": 1, "radius": 1.0} if kind == "crystal"
                                                                     else {"size": 1.7}), location=(x, y, z))
        if kind == "crystal":
            o.scale = (0.8, 0.8, 1.5)
        else:
            bev = o.modifiers.new("Bevel", "BEVEL")
            bev.width, bev.segments = 0.12, 2
        assign(o, material("Crystal", "#BDE0FE", 0.05, acc, 0.6, transmission=0.9))
        parts = [o]
    elif kind in ("planet", "moon"):
        o = _prim("uv_sphere", segments=20, ring_count=10, radius=1.1, location=(x, y, z))
        assign(o, material("Planet", acc if kind == "planet" else "#CED4DA", 0.8))
        parts = [o]
        if kind == "planet":
            r = _prim("torus", major_radius=1.7, minor_radius=0.07, major_segments=40, minor_segments=6,
                      location=(x, y, z), rotation=(math.radians(70), 0, 0))
            assign(r, material("Ring", acc2, 0.4, acc2, 1.5))
            parts.append(r)
        else:
            for k in range(6):
                a = k * 1.1
                c = _prim("uv_sphere", segments=10, ring_count=6, radius=0.22,
                          location=(x + math.cos(a) * 0.95, y - 0.45, z + math.sin(a) * 0.8))
                assign(c, material(f"Crater{k}", "#ADB5BD", 0.9))
                parts.append(c)
    elif kind == "droplet":
        s = _prim("uv_sphere", segments=20, ring_count=10, radius=0.9, location=(x, y, z - 0.2))
        c = _prim("cone", vertices=20, radius1=0.78, depth=1.2, location=(x, y, z + 0.75))
        parts = [s, c]
        for p in parts:
            assign(p, material("Water", "#90E0EF", 0.05, "#90E0EF", 0.4, transmission=0.85))
    elif kind == "gear":
        g = _prim("cylinder", vertices=24, radius=1.0, depth=0.4, location=(x, y, z), rotation=(math.radians(90), 0, 0))
        parts = [g]
        for k in range(10):
            a = 2 * math.pi * k / 10
            t = _prim("cube", size=0.3, location=(x + math.cos(a) * 1.1, y, z + math.sin(a) * 1.1))
            t.rotation_euler = (0, -a, 0)
            parts.append(t)
        for p in parts:
            assign(p, material("Steel", "#ADB5BD", 0.3, metallic=0.9))
    elif kind == "bulb":
        b = _prim("uv_sphere", segments=24, ring_count=12, radius=0.9, location=(x, y, z + 0.3))
        assign(b, material("Glass", "#FFF3B0", 0.1, "#FFD166", 8.0))
        base = _prim("cylinder", vertices=12, radius=0.4, depth=0.6, location=(x, y, z - 0.7))
        assign(base, material("Base", "#6C757D", 0.4, metallic=0.8))
        parts = [b, base]
    elif kind == "tree":
        mats = {"tree": material("HeroTree", pal["tree"], 0.85, acc, 0.3), "trunk": material("HeroTrunk", pal["trunk"])}
        parts = [build_tree(pal, (x, y, 0.4), 1.4, random.Random(4), mats)]
    elif kind == "rocket":
        body = _prim("cylinder", vertices=16, radius=0.4, depth=1.8, location=(x, y, z))
        nose = _prim("cone", vertices=16, radius1=0.4, depth=0.7, location=(x, y, z + 1.25))
        parts = [body, nose]
        assign(body, material("Hull", "#F8F9FA", 0.3))
        assign(nose, material("Nose", acc2, 0.4))
        for k in range(3):
            a = 2 * math.pi * k / 3
            f = _prim("cube", size=0.5, location=(x + math.cos(a) * 0.45, y + math.sin(a) * 0.45, z - 0.7))
            f.scale = (0.2, 0.9, 1.0)
            f.rotation_euler.z = a
            assign(f, material(f"Fin{k}", acc2, 0.4))
            parts.append(f)
        flame = _prim("cone", vertices=10, radius1=0.3, depth=0.8, location=(x, y, z - 1.3), rotation=(math.pi, 0, 0))
        assign(flame, material("Flame", "#FF9F1C", 0.5, "#FF9F1C", 12.0))
        parts.append(flame)
    elif kind == "cube":
        o = _prim("cube", size=1.6, location=(x, y, z))
        bev = o.modifiers.new("Bevel", "BEVEL")
        bev.width, bev.segments = 0.15, 3
        assign(o, material("Cube", acc, 0.35, acc, 0.4))
        parts = [o]
    elif kind in ("cloud", "brain"):
        col = "#F8F9FA" if kind == "cloud" else "#FFAFCC"
        mat = material(kind.title(), col, 0.9, col if kind == "brain" else None, 0.3)
        r = random.Random(9)
        for k in range(9 if kind == "cloud" else 12):
            s = _prim("ico_sphere", subdivisions=2, radius=r.uniform(0.45, 0.75),
                      location=(x + r.uniform(-1.1, 1.1), y + r.uniform(-0.4, 0.4), z + r.uniform(-0.35, 0.45)))
            assign(s, mat)
            parts.append(s)
    elif kind == "wave":
        o = _prim("grid", x_subdivisions=40, y_subdivisions=20, size=3.5, location=(x, y, z - 0.6))
        w = o.modifiers.new("Wave", "WAVE")
        w.height, w.width, w.speed = 0.35, 1.2, 0.12
        assign(o, material("Sea", "#48CAE4", 0.15, "#48CAE4", 0.3, transmission=0.4))
        parts = [o]
    elif kind == "heart":
        a = _prim("uv_sphere", segments=20, ring_count=10, radius=0.6, location=(x - 0.42, y, z + 0.35))
        b = _prim("uv_sphere", segments=20, ring_count=10, radius=0.6, location=(x + 0.42, y, z + 0.35))
        c = _prim("cone", vertices=20, radius1=0.95, depth=1.3, location=(x, y, z - 0.45), rotation=(math.pi, 0, 0))
        parts = [a, b, c]
        for p in parts:
            assign(p, material("Heart", "#EF233C", 0.4, "#EF233C", 0.6))
    elif kind == "magnet":
        mat_r, mat_s = material("MagRed", "#E63946", 0.4), material("MagSteel", "#DEE2E6", 0.3, metallic=0.8)
        for side in (-1, 1):
            leg = _prim("cylinder", vertices=12, radius=0.3, depth=1.4, location=(x + side * 0.6, y, z + 0.2))
            tip = _prim("cylinder", vertices=12, radius=0.31, depth=0.4, location=(x + side * 0.6, y, z - 0.6))
            assign(leg, mat_r)
            assign(tip, mat_s)
            parts += [leg, tip]
        arc = _prim("torus", major_radius=0.6, minor_radius=0.3, major_segments=24, minor_segments=10,
                    location=(x, y, z + 0.9), rotation=(math.radians(90), 0, 0))
        assign(arc, mat_r)
        parts.append(arc)
    elif kind == "flame":
        for k, (r, d, col) in enumerate(((0.8, 2.0, "#FF6B35"), (0.55, 1.5, "#FFB703"), (0.3, 1.0, "#FFF3B0"))):
            c = _prim("cone", vertices=10, radius1=r, depth=d, location=(x, y, z - 0.2 + 0.1 * k))
            assign(c, material(f"Flame{k}", col, 0.6, col, 6.0 + 3 * k))
            parts.append(c)
    elif kind == "leaf":
        o = _prim("uv_sphere", segments=16, ring_count=8, radius=1.0, location=(x, y, z))
        o.scale = (1.4, 0.15, 0.7)
        o.rotation_euler = (0.3, 0, 0.5)
        assign(o, material("Leaf", "#52B788", 0.6, "#95D5B2", 0.2))
        parts = [o]
        for k in range(4):
            d = _prim("uv_sphere", segments=10, ring_count=6, radius=0.12,
                      location=(x - 0.6 + 0.4 * k, y - 0.2, z + 0.25 + 0.05 * k))
            assign(d, material(f"Dew{k}", "#CAF0F8", 0.05, "#CAF0F8", 0.5, transmission=0.9))
            parts.append(d)
    elif kind == "bee":
        body = _prim("uv_sphere", segments=20, ring_count=10, radius=0.7, location=(x, y, z))
        body.scale = (1.4, 1.0, 1.0)
        assign(body, material("BeeBody", "#FFC300", 0.6))
        parts = [body]
        for k in (-0.35, 0.25):
            s = _prim("torus", major_radius=0.62, minor_radius=0.1, location=(x + k, y, z), rotation=(0, math.radians(90), 0))
            assign(s, material("Stripe", "#1B1B1B", 0.7))
            parts.append(s)
        for side in (-1, 1):
            w = _prim("uv_sphere", segments=12, ring_count=6, radius=0.6, location=(x, y + side * 0.3, z + 0.75))
            w.scale = (0.9, 0.15, 0.5)
            assign(w, material("Wing", "#E0FBFC", 0.1, "#E0FBFC", 0.3, transmission=0.8))
            parts.append(w)
    elif kind == "house":
        b = _prim("cube", size=1.6, location=(x, y, z - 0.2))
        roof = _prim("cone", vertices=4, radius1=1.4, depth=1.0, location=(x, y, z + 1.1), rotation=(0, 0, math.pi / 4))
        win = _prim("cube", size=0.4, location=(x, y - 0.81, z))
        assign(b, material("Wall", "#FFE8D6", 0.8))
        assign(roof, material("Roof", acc2, 0.7))
        assign(win, material("Window", "#FFD166", 0.3, "#FFD166", 6.0))
        parts = [b, roof, win]
    else:
        return build_hero("orb", pal, label)
    obj = parts[0] if len(parts) == 1 else join(parts, f"Hero_{kind}")
    obj.name = f"Hero_{kind}"
    flat(obj)
    return obj


def import_prop(path, name):
    """Import an .obj/.glb mesh (TripoSR output) as a hero, scaled to the procedural heroes' size."""
    before = set(bpy.data.objects)
    try:
        if path.lower().endswith(".obj"):
            bpy.ops.wm.obj_import(filepath=path)
        else:
            bpy.ops.import_scene.gltf(filepath=path)
    except Exception as exc:  # a bad mesh must not stop the render
        print(f"[blender] prop import failed for {path}: {exc}", flush=True)
        return None
    new = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    if not new:
        return None
    obj = join(new, name) if len(new) > 1 else new[0]
    obj.name = name
    size = max(obj.dimensions) or 1.0
    s = 2.2 / size
    obj.scale = (s, s, s)
    obj.location = HERO_POS
    return obj


def add_label(text, pal, cam):
    bpy.ops.object.text_add(location=(HERO_POS[0], HERO_POS[1], HERO_POS[2] + 2.1))
    t = active()
    t.data.body = text
    t.data.align_x, t.data.align_y = "CENTER", "CENTER"
    t.data.extrude = 0.06
    t.data.size = 0.62
    t.data.bevel_depth = 0.01
    t.data.materials.append(material("Label", pal["text"], 0.3, pal["text"], 2.5))
    c = t.constraints.new("TRACK_TO")
    c.target = cam
    c.track_axis, c.up_axis = "TRACK_Z", "UP_Y"
    return t


# ------------------------------------------------------------------ animation

def key_visibility(obj, visible_ranges, total):
    """Boolean keys (constant interpolation): visible only inside the given frame ranges."""
    def visible(f):
        return any(a <= f <= b for a, b in visible_ranges)
    frames = sorted({0, *[a for a, _ in visible_ranges], *[b + 1 for _, b in visible_ranges]})
    for f in frames:
        obj.hide_render = obj.hide_viewport = not visible(f)
        obj.keyframe_insert("hide_render", frame=f)
        obj.keyframe_insert("hide_viewport", frame=f)


def animate_hero(obj, ranges, total, fps):
    base_z = obj.location.z
    obj.rotation_euler.z = 0
    obj.keyframe_insert("rotation_euler", index=2, frame=0)
    obj.rotation_euler.z = math.radians(25) * total / fps
    obj.keyframe_insert("rotation_euler", index=2, frame=total)
    if obj.animation_data and obj.animation_data.action:
        for fc in obj.animation_data.action.fcurves:
            if fc.data_path == "rotation_euler":
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
    fc = obj.driver_add("location", 2)
    fc.driver.expression = f"{base_z:.3f} + 0.12*sin(frame*{2.0 / fps:.4f})"
    for a, _ in ranges:  # a small pop every time the hero appears
        obj.scale = (0.8, 0.8, 0.8)
        obj.keyframe_insert("scale", frame=a)
        obj.scale = (1.0, 1.0, 1.0)
        obj.keyframe_insert("scale", frame=a + max(2, int(0.3 * fps)))


def cam_pose(move, t, angle0, rnd_offset=0.0):
    """Camera position at shot progress t in [0, 1] (target is the hero)."""
    ease = t * t * (3 - 2 * t)
    a, dist, h = angle0, 8.0, 2.4
    if move == "dolly_in":
        dist = 10.0 - 3.6 * ease
    elif move == "orbit":
        a = angle0 + math.radians(55) * ease
        dist = 7.5
    elif move == "crane_up":
        h = 0.7 + 4.2 * ease
        dist = 8.5 - 1.0 * ease
    elif move == "whip_pan":
        whip = min(1.0, t / 0.22)
        whip = whip * whip * (3 - 2 * whip)
        a = angle0 + math.radians(100) * whip + math.radians(10) * ease
        dist = 7.0
    elif move == "push_low":
        h = 0.65 + 0.4 * ease
        dist = 9.0 - 4.0 * ease
        a = angle0 + math.radians(12) * ease
    else:  # static with a gentle drift
        a = angle0 + math.radians(6) * ease
        dist = 8.0 - 0.4 * ease
    a += rnd_offset
    return (math.sin(a) * -dist, -math.cos(a) * dist, h + HERO_POS[2] * 0.4)


def animate_camera(cam, shots, fps):
    for shot in shots:
        a, b = shot["frame_start"], shot["frame_end"]
        n = max(2, min(8, (b - a) // 6))
        for k in range(n + 1):
            t = k / n
            cam.location = cam_pose(shot["camera"], t, math.radians(shot["angle0"]))
            cam.keyframe_insert("location", frame=int(round(a + t * (b - a))))
    anim = cam.animation_data
    if anim and anim.action:
        for fc in anim.action.fcurves:
            for kp in fc.keyframe_points:
                kp.interpolation = "BEZIER"
                kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"


def key_lights(sun, rim, shots, heroes_emit):
    for shot in shots:
        s, r, _ = MOOD_LIGHT.get(shot.get("mood", "calm"), MOOD_LIGHT["calm"])
        sun.data.energy = s
        rim.data.energy = r
        sun.data.keyframe_insert("energy", frame=shot["frame_start"])
        rim.data.keyframe_insert("energy", frame=shot["frame_start"])


# ------------------------------------------------------------------ render setup

def setup_render(plan):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.fps = int(plan["fps"])
    scene.render.resolution_x = int(plan["width"])
    scene.render.resolution_y = int(plan["height"])
    scene.render.resolution_percentage = int(round(100 * float(plan.get("render_scale", 0.6))))
    scene.render.use_persistent_data = True
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.compression = 15
    scene.frame_step = int(plan.get("frame_step", 1))
    cyc = scene.cycles
    cyc.samples = int(plan.get("samples", 16))
    cyc.use_adaptive_sampling = True
    cyc.adaptive_threshold = 0.05
    cyc.max_bounces, cyc.diffuse_bounces, cyc.glossy_bounces = 4, 2, 2
    cyc.transmission_bounces, cyc.volume_bounces = 4, 0
    cyc.caustics_reflective = cyc.caustics_refractive = False
    cyc.use_denoising = bool(plan.get("denoise", True))
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass
    device = "CPU"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            if hasattr(prefs, "refresh_devices"):
                prefs.refresh_devices()
            else:
                prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type == kind]
        except (TypeError, AttributeError):
            gpus = []
        if gpus:
            for d in prefs.devices:
                d.use = d.type == kind
            device = kind
            break
    cyc.device = "GPU" if device != "CPU" else "CPU"
    if cyc.use_denoising:
        try:
            cyc.denoiser = "OPTIX" if device == "OPTIX" else "OPENIMAGEDENOISE"
        except TypeError:
            pass
    print(f"[blender] render device: {device}", flush=True)
    return device


def main():
    plan_path = sys.argv[sys.argv.index("--") + 1]
    with open(plan_path, encoding="utf-8") as fh:
        plan = json.load(fh)
    pal = PALETTES.get(plan.get("palette"), PALETTES["cool_dusk"])
    rnd = random.Random(plan.get("seed", 42))
    fps = int(plan["fps"])
    shots = plan["shots"]
    total = shots[-1]["frame_end"]
    template = plan.get("template") or ""
    if template and os.path.exists(template):
        bpy.ops.wm.open_mainfile(filepath=template)
        cam = bpy.data.objects.get("Camera")
        target = bpy.data.objects.get("Target")
        sun = bpy.data.objects.get("Sun")
        rim = bpy.data.objects.get("Rim")
    else:
        clear_scene()
        bpy.ops.object.empty_add(location=HERO_POS)
        target = active()
        target.name = "Target"
        build_sky(pal)
        build_terrain(pal, rnd)
        scatter(pal, rnd)
        sun, rim = build_lights(pal)
        build_motes(pal, rnd)
        bpy.ops.object.camera_add()
        cam = active()
        cam.name = "Camera"
        cam.data.lens = 26
        bpy.context.scene.camera = cam
    bpy.context.scene.camera = cam
    tc = cam.constraints.new("TRACK_TO")
    tc.target = target
    tc.track_axis, tc.up_axis = "TRACK_NEGATIVE_Z", "UP_Y"

    heroes = {}
    props = plan.get("prop_meshes") or {}
    for shot in shots:
        kind = shot["hero"]
        if kind not in heroes:
            existing = bpy.data.objects.get(f"Hero_{kind}")
            if not existing and props.get(kind) and os.path.exists(props[kind]):
                existing = import_prop(props[kind], f"Hero_{kind}")
            heroes[kind] = {"obj": existing or build_hero(kind, pal), "ranges": []}
        ranges = heroes[kind]["ranges"]
        if ranges and ranges[-1][1] + 1 >= shot["frame_start"]:   # back-to-back sub-shots: one appearance
            ranges[-1] = (ranges[-1][0], shot["frame_end"])
        else:
            ranges.append((shot["frame_start"], shot["frame_end"]))
    for kind, h in heroes.items():
        key_visibility(h["obj"], h["ranges"], total)
        animate_hero(h["obj"], h["ranges"], total, fps)
    for i, shot in enumerate(shots):
        if shot.get("label"):
            lab = add_label(shot["label"], pal, cam)
            key_visibility(lab, [(shot["frame_start"], shot["frame_end"])], total)
    animate_camera(cam, shots, fps)
    if sun and rim:
        key_lights(sun, rim, shots, heroes)
    setup_render(plan)

    scene = bpy.context.scene
    only = plan.get("only_shots")
    for i, shot in enumerate(shots):
        if only is not None and i not in only:
            continue
        out = os.path.join(plan["out_dir"], f"shot_{i:02d}")
        os.makedirs(out, exist_ok=True)
        if shot.get("still"):
            a, b = shot["frame_start"], shot["frame_end"]
            scene.frame_set(int(round(a + float(shot.get("still_t", 0.3)) * (b - a))))
            pct, samples = scene.render.resolution_percentage, scene.cycles.samples
            scene.render.resolution_percentage = int(round(100 * float(plan.get("still_scale", 0.85))))
            scene.cycles.samples = int(plan.get("still_samples", 48))
            scene.render.filepath = os.path.join(out, "key.png")
            bpy.ops.render.render(write_still=True)
            scene.render.resolution_percentage, scene.cycles.samples = pct, samples
        else:
            scene.frame_start, scene.frame_end = shot["frame_start"], shot["frame_end"]
            scene.render.filepath = os.path.join(out, "f_")
            bpy.ops.render.render(animation=True)
        with open(os.path.join(out, "done"), "w") as fh:
            fh.write("ok")
        print(f"[blender] shot {i + 1}/{len(shots)} done", flush=True)


if __name__ == "__main__":
    main()
