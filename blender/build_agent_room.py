"""Agent Room: a top-down room of placeholder agents with whip + burn animations.

Run in Blender (tested on 5.3): Scripting tab > Open > this file > Run Script.
It builds everything in a NEW scene called "AgentRoom" (other scenes are left
alone; re-running replaces only that scene) and can export a .glb for the web.

Every agent is a rigged robot (root, body, head, two-bone arms) standing at its
desk, facing its computer.

Timeline in Blender (press Space), shown on the first agent, Scout:
    frames   1- 25   typing loop
    frames  30- 66   whip crack + pain reaction
    frames  70-136   panic, fire consumes the agent, ash is left
    frames 142-160   a fresh replacement pops in
"""
import math
import random
from math import cos, pi, radians, sin

import bmesh
import bpy
from mathutils import Matrix, Vector

SCENE_NAME = "AgentRoom"
FPS = 24
T0, W0, B0, S0 = 1, 30, 70, 142  # first frame of typing / whip / burn / respawn
STAND_Y = 0.72                   # agents stand this far toward the desk from the pad centre
AGENTS = [                       # name, role, accent colour, (x, y)
    ("Scout", "researcher", "#2ec4b6", (-3.7, 1.6)),
    ("Forge", "coder", "#ff9f1c", (0.0, 1.6)),
    ("Sloth", "tester", "#f4d35e", (3.7, 1.6)),
    ("Drift", "writer", "#ef6f8f", (-3.7, -2.7)),
    ("Mute", "reviewer", "#9b7ede", (0.0, -2.7)),
    ("Spare", "analyst", "#7bd389", (3.7, -2.7)),
]


# ----------------------------------------------------------------- helpers
def hexc(h):
    """'#rrggbb' (sRGB) -> linear RGB tuple, which is what Blender expects."""
    h = h.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def material(name, color, rough=0.6, metal=0.0, emit=0.0):
    m = bpy.data.materials.new("AR_" + name)
    try:
        m.use_nodes = True
    except Exception:
        pass
    rgb = hexc(color)
    bsdf = next(n for n in m.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    bsdf.inputs["Base Color"].default_value = (*rgb, 1)
    bsdf.inputs["Roughness"].default_value = rough
    bsdf.inputs["Metallic"].default_value = metal
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*rgb, 1)
        bsdf.inputs["Emission Strength"].default_value = emit
    m.diffuse_color = (*rgb, 1)
    return m


class Builder:
    """Collects primitives into one mesh; each primitive gets a material slot index."""

    def __init__(self):
        self.bm = bmesh.new()
        self.bone = None      # set this before adding parts to skin them to a bone
        self.bones = []       # bone names, in vertex-group order
        self.weights = self.bm.verts.layers.deform.verify()

    def _tag(self, made, mat, smooth):
        """`made` is what the bmesh operator returned: use its own vertex list,
        because new vertices are not guaranteed to be appended in index order."""
        verts = made["verts"]
        for f in {f for v in verts for f in v.link_faces}:
            f.material_index = mat
            f.smooth = smooth
        if self.bone:
            if self.bone not in self.bones:
                self.bones.append(self.bone)
            group = self.bones.index(self.bone)
            for v in verts:
                v[self.weights][group] = 1.0

    def box(self, size, loc, mat=0, rot=None):
        m = Matrix.Translation(loc) @ (rot or Matrix()) @ Matrix.Diagonal((*size, 1))
        self._tag(bmesh.ops.create_cube(self.bm, size=1.0, matrix=m), mat, False)

    def sphere(self, radii, loc, mat=0, rot=None):
        m = Matrix.Translation(loc) @ (rot or Matrix()) @ Matrix.Diagonal((*radii, 1))
        self._tag(bmesh.ops.create_uvsphere(self.bm, u_segments=20, v_segments=12, radius=1.0, matrix=m), mat, True)

    def cyl(self, r1, r2, depth, loc, mat=0, rot=None, segs=24):
        m = Matrix.Translation(loc) @ (rot or Matrix())
        self._tag(bmesh.ops.create_cone(self.bm, cap_ends=True, cap_tris=False, segments=segs,
                                        radius1=r1, radius2=r2, depth=depth, matrix=m), mat, True)

    def finish(self, name, mats, coll, loc=(0, 0, 0)):
        me = bpy.data.meshes.new(name)
        obj = bpy.data.objects.new(name, me)
        # Rigid skinning: every part follows exactly one bone (they are robots).
        # The groups must exist, in this order, before the weights are written.
        for bone in self.bones:
            obj.vertex_groups.new(name=bone)
        self.bm.to_mesh(me)
        self.bm.free()
        for m in mats:
            me.materials.append(m)
        try:
            me.set_sharp_from_angle(angle=radians(40))
        except Exception:
            pass
        obj.location = loc
        coll.objects.link(obj)
        return obj


def rot(axis, deg):
    return Matrix.Rotation(radians(deg), 4, axis)


def ease(f, keys):
    """Smooth interpolation through (frame, value) pairs."""
    if f <= keys[0][0]:
        return keys[0][1]
    for (f0, v0), (f1, v1) in zip(keys, keys[1:]):
        if f <= f1:
            t = (f - f0) / (f1 - f0)
            t = t * t * (3 - 2 * t)
            return v0 + (v1 - v0) * t
    return keys[-1][1]


def key(obj, frame, scale=None, rot_euler=None, loc=None):
    if scale is not None:
        obj.scale = scale if isinstance(scale, (tuple, list)) else (scale,) * 3
        obj.keyframe_insert("scale", frame=frame)
    if rot_euler is not None:
        obj.rotation_euler = rot_euler
        obj.keyframe_insert("rotation_euler", frame=frame)
    if loc is not None:
        obj.location = loc
        obj.keyframe_insert("location", frame=frame)


def push_to_nla(obj, track_name, extrapolation="HOLD"):
    """Move the object's current action onto a named NLA track.
    The glTF exporter turns every track NAME into one animation clip, so objects
    that share a track name (e.g. all flames) end up in the same clip."""
    ad = obj.animation_data
    act = ad.action
    act.name = f"AR_{track_name}_{obj.name}"
    track = ad.nla_tracks.new()
    track.name = track_name
    strip = track.strips.new(track_name, int(act.frame_range[0]), act)
    strip.extrapolation = extrapolation
    ad.action = None


# ------------------------------------------------------------------- scene
def fresh_scene():
    old = bpy.data.scenes.get(SCENE_NAME)
    if old:
        for o in list(old.objects):
            bpy.data.objects.remove(o, do_unlink=True)
        for c in list(old.collection.children):
            bpy.data.collections.remove(c)
        bpy.data.scenes.remove(old)
    for block in (bpy.data.meshes, bpy.data.armatures, bpy.data.curves, bpy.data.lights, bpy.data.cameras):
        for d in list(block):
            if d.users == 0:
                block.remove(d)
    for block in (bpy.data.materials, bpy.data.actions, bpy.data.worlds):
        for d in list(block):
            if d.name.startswith("AR_"):
                block.remove(d)
    scene = bpy.data.scenes.new(SCENE_NAME)
    scene.render.fps = FPS
    scene.frame_start, scene.frame_end = 1, 165
    scene.render.resolution_x, scene.render.resolution_y = 1600, 1100
    for w in bpy.context.window_manager.windows:
        w.scene = scene
    return scene


def collection(scene, name):
    c = bpy.data.collections.new(name)
    scene.collection.children.link(c)
    return c


def flame(b, loc, size, mat):
    """A little two-part flame: wide base, thin tip. Emissive, so it reads from above."""
    x, y, z = loc
    b.cyl(size, size * 0.45, size * 1.1, (x, y, z + size * 0.55), mat, segs=8)
    b.cyl(size * 0.45, 0.0, size * 1.3, (x, y, z + size * 1.75), mat, segs=8)


def skull(b, loc, bone, dark, turn=0.0):
    x, y, z = loc
    r = rot("Z", turn)
    b.sphere((0.1, 0.12, 0.1), (x, y, z + 0.1), bone, r)
    for sx in (-0.04, 0.04):                                   # eye sockets, on top so the camera sees them
        o = r @ Vector((sx, 0.05, 0))
        b.sphere((0.026, 0.03, 0.02), (x + o.x, y + o.y, z + 0.19), dark)
    o = r @ Vector((0, 0.11, 0))
    b.box((0.1, 0.07, 0.07), (x + o.x, y + o.y, z + 0.05), bone, r)   # jaw


def build_room(scene, M):
    """A dark-fantasy dungeon chamber: flagstone floor, stone-block walls, braziers,
    wall torches, bones and a blood-red runner. Everything stays low so nothing
    hides the agents from the camera above."""
    coll = collection(scene, "Room")
    random.seed(7)

    # Flagstone floor: uneven slabs in three greys over dark mortar, a few mossy
    b = Builder()
    b.box((12.0, 8.5, 0.02), (0, 0, -0.05), 3)
    y = -4.25
    while y < 4.25 - 1e-6:
        row = random.choice((0.75, 0.85, 1.0))
        row = min(row, 4.25 - y)
        x = -6.0 - random.uniform(0, 0.8)
        while x < 6.0:
            length = random.uniform(0.7, 1.5)
            x0, x1 = max(x, -6.0), min(x + length, 6.0)
            if x1 - x0 > 0.12 and row > 0.12:
                mat = 4 if random.random() < 0.07 else random.randrange(3)
                b.box((x1 - x0 - 0.05, row - 0.05, 0.04 + random.uniform(0, 0.012)),
                      ((x0 + x1) / 2, y + row / 2, -0.02), mat)
            x += length
        y += row
    b.finish("Floor", [M["stone_a"], M["stone_b"], M["stone_c"], M["dark"], M["moss"]], coll)

    # Walls of stone blocks in two tones and two heights, so the top edge looks hewn
    b = Builder()
    def course(horizontal, fixed, start, end):
        p, k = start, 0
        while p < end - 1e-6:
            length = min(random.uniform(0.5, 0.85), end - p)
            h = 1.3 + (0.12 if k % 2 else 0.0) + random.uniform(0, 0.04)
            mid = p + length / 2
            size = (length - 0.03, 0.3, h) if horizontal else (0.3, length - 0.03, h)
            loc = (mid, fixed, h / 2) if horizontal else (fixed, mid, h / 2)
            b.box(size, loc, k % 2)
            p, k = p + length, k + 1
    course(True, 4.4, -6.25, 6.25)
    course(True, -4.4, -6.25, 6.25)
    course(False, 6.15, -4.25, 4.25)
    course(False, -6.15, -4.25, 4.25)
    for px in (-1.85, 1.85):                                    # buttresses that carry the wall torches
        for py in (4.12, -4.12):
            b.box((0.55, 0.3, 1.55), (px, py, 0.775), 2)
    b.finish("Walls", [M["wall"], M["wall_b"], M["stone_b"]], coll)

    # Wall torches: iron bracket and flame on each buttress
    b = Builder()
    for px in (-1.85, 1.85):
        for py, out in ((3.9, -1), (-3.9, 1)):
            b.box((0.06, 0.2, 0.05), (px, py - out * 0.05, 1.25), 0)
            b.cyl(0.07, 0.045, 0.16, (px, py, 1.33), 0, segs=10)
            flame(b, (px, py, 1.4), 0.075, 1)
    b.finish("WallTorches", [M["metal"], M["flame"]], coll)

    # Tattered blood-red runner down the aisle
    b = Builder()
    b.box((9.9, 1.15, 0.012), (0, -0.2, 0.006), 0)
    b.box((9.6, 0.85, 0.02), (0, -0.2, 0.01), 1)
    for i in range(-4, 5):
        b.box((0.3, 0.3, 0.024), (i * 1.05, -0.2, 0.012), 2 if i % 2 else 0, rot("Z", 45))
    for sx in (-1, 1):                                          # frayed ends
        for k in range(7):
            b.box((random.uniform(0.12, 0.3), 0.1, 0.012), (sx * 5.02, -0.68 + k * 0.16, 0.006), 1)
    b.finish("Rug", [M["rug_edge"], M["rug"], M["rug_gold"]], coll)

    # Braziers in the corners: iron tripod, bowl of coals, flame
    for i, (px, py) in enumerate([(-5.45, 3.7), (5.45, 3.7), (-5.45, -3.75), (5.45, -3.75)]):
        b = Builder()
        for k in range(3):
            a = k * 2.094 + 0.5
            b.cyl(0.02, 0.02, 0.75, (cos(a) * 0.14, sin(a) * 0.14, 0.34), 0,
                  rot("Z", math.degrees(a)) @ rot("Y", 20), segs=8)
        b.cyl(0.2, 0.34, 0.2, (0, 0, 0.72), 0, segs=12)
        b.cyl(0.34, 0.36, 0.03, (0, 0, 0.83), 0, segs=12)
        b.sphere((0.29, 0.29, 0.07), (0, 0, 0.84), 1)
        flame(b, (0, 0, 0.86), 0.15, 2)
        flame(b, (0.09, -0.06, 0.86), 0.08, 3)
        b.finish(f"Brazier_{i + 1}", [M["metal"], M["ember"], M["fire_orange"], M["flame"]], coll, (px, py, 0))

    # Old bookcase of tomes on the left wall, with a skull and a candle on top
    b = Builder()
    b.box((0.45, 1.7, 0.85), (0, 0, 0.425), 0)
    b.box((0.5, 1.76, 0.04), (0, 0, 0.87), 0)
    for k, w in enumerate([0.2, 0.26, 0.18, 0.24]):
        b.box((0.3, w, 0.06 + 0.02 * (k % 3)), (0.0, -0.66 + k * 0.3, 0.92), 1 + k % 3, rot("Z", (k * 37) % 25 - 12))
    skull(b, (0.0, 0.62, 0.89), 4, 5, 200)
    b.cyl(0.035, 0.04, 0.16, (0.08, 0.3, 0.97), 4, segs=10)
    flame(b, (0.08, 0.3, 1.05), 0.03, 6)
    b.finish("Bookshelf", [M["wood_dark"], M["rug"], M["tome_green"], M["tome_purple"], M["white"], M["dark"], M["flame"]],
             coll, (-5.72, -0.2, 0))

    # Standing iron torch on the right wall
    b = Builder()
    b.cyl(0.22, 0.18, 0.05, (0, 0, 0.025), 0, segs=12)
    b.cyl(0.025, 0.025, 1.35, (0, 0, 0.7), 0, segs=8)
    b.cyl(0.1, 0.2, 0.2, (0, 0, 1.45), 0, segs=12)
    b.sphere((0.17, 0.17, 0.05), (0, 0, 1.55), 1)
    flame(b, (0, 0, 1.56), 0.12, 2)
    b.finish("StandingTorch", [M["metal"], M["ember"], M["flame"]], coll, (5.6, -0.2, 0))

    # Bone piles by the side walls
    for i, (px, py, turn) in enumerate([(5.5, 2.1, 30), (-5.45, 2.3, 140), (5.45, -2.4, 250)]):
        b = Builder()
        for k in range(5):
            a = k * 1.3 + i
            b.cyl(0.025, 0.025, random.uniform(0.3, 0.5), (cos(a) * 0.14, sin(a) * 0.12, 0.03 + 0.02 * k), 0,
                  rot("Z", math.degrees(a) + 40) @ rot("Y", 90), segs=8)
        skull(b, (0.02, 0.0, 0.08), 0, 1, turn)
        if i == 0:
            skull(b, (-0.22, 0.16, 0.0), 0, 1, turn + 90)
        b.finish(f"Bones_{i + 1}", [M["white"], M["dark"]], coll, (px, py, 0))


def build_station(scene, coll, M, name, accent, glow, pos):
    b = Builder()
    b.box((2.24, 2.24, 0.03), (0, 0, 0.015), 1)            # accent border
    b.box((2.1, 2.1, 0.04), (0, 0, 0.03), 0)               # dark pad: agents stand out on it
    b.box((1.7, 0.62, 0.05), (0, 1.45, 0.72), 2)           # desk
    for sx in (-0.78, 0.78):
        for sy in (1.2, 1.7):
            b.box((0.06, 0.06, 0.7), (sx, sy, 0.35), 4)
    b.box((0.86, 0.44, 0.04), (0, 1.56, 0.9), 4, rot("X", 32))    # console, tilted up at the camera
    b.box((0.78, 0.36, 0.045), (0, 1.56, 0.905), 3, rot("X", 32))
    b.box((0.62, 0.18, 0.02), (0, 1.27, 0.755), 4)         # keyboard, under the agent's hands
    for kx in range(-4, 5):                                # key rows, so it reads as a keyboard
        for ky in (-0.045, 0.0, 0.045):
            b.box((0.05, 0.032, 0.008), (kx * 0.064, 1.27 + ky, 0.769), 5)
    b.cyl(0.04, 0.03, 0.02, (0.62, 1.3, 0.755), 7, segs=12)  # goblet: foot, stem, cup
    b.cyl(0.012, 0.012, 0.07, (0.62, 1.3, 0.8), 7, segs=8)
    b.cyl(0.03, 0.05, 0.08, (0.62, 1.3, 0.87), 7, segs=12)
    b.box((0.22, 0.3, 0.006), (-0.5, 1.36, 0.75), 5, rot("Z", 17))  # parchment
    b.cyl(0.03, 0.035, 0.13, (-0.72, 1.62, 0.81), 5, segs=10)       # candle
    flame(b, (-0.72, 1.62, 0.875), 0.028, 6)
    b.finish(f"Station_{name}", [M["pad"], accent, M["wood_dark"], glow, M["metal"], M["white"], M["flame"], M["gold"]],
             coll, (pos[0], pos[1], 0))

    # Name written on the pad (text converted to a mesh so it exports)
    cu = bpy.data.curves.new(f"LabelCurve_{name}", "FONT")
    cu.body, cu.size, cu.align_x = name.upper(), 0.27, "CENTER"
    tmp = bpy.data.objects.new("tmp_label", cu)
    coll.objects.link(tmp)
    vl = scene.view_layers[0]
    vl.update()
    me = bpy.data.meshes.new_from_object(tmp.evaluated_get(vl.depsgraph))
    bpy.data.objects.remove(tmp)
    bpy.data.curves.remove(cu)
    me.name = f"Label_{name}"
    me.materials.clear()
    me.materials.append(M["label"])
    label = bpy.data.objects.new(f"Label_{name}", me)
    label.location = (pos[0], pos[1] - 0.93, 0.053)
    coll.objects.link(label)


def build_agent(coll, M, name, role, hexcol, accent, glow, pos, prefix="Agent_", officer=False):
    """A small rigged robot facing +Y (its desk). The visor is tilted upward so the
    face still reads from above. Built in a rest pose with the arms straight out
    in front, which keeps every arm bone's axes simple: X = raise/lower, Z = in/out.

    Bones (suffixed with the agent's name so every bone name in the file is unique):
        Root > Body > Head
                    > UpperL > ForeL      (left arm, at -X)
                    > UpperR > ForeR
    """
    n = lambda bone: f"{bone}_{name}"
    sh_z, sh_x = 0.74, 0.31                                         # shoulder height / half-width

    arm = bpy.data.armatures.new(f"AgentRig_{name}")
    rig = bpy.data.objects.new(f"{prefix}{name}", arm)
    rig.location = (pos[0], pos[1] + STAND_Y, 0.05)
    rig["role"] = role            # custom properties travel to the web page as "extras"
    rig["accent"] = hexcol
    coll.objects.link(rig)
    vl = bpy.data.scenes[SCENE_NAME].view_layers[0]
    vl.objects.active = rig
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], view_layer=vl,
                                   active_object=rig, object=rig, selected_objects=[rig]):
        bpy.ops.object.mode_set(mode="EDIT")

        def bone(short, head, tail, parent=None):
            eb = arm.edit_bones.new(n(short))
            eb.head, eb.tail, eb.roll = head, tail, 0
            eb.parent = parent
            return eb

        root = bone("Root", (0, 0, 0), (0, 0, 0.12))
        body = bone("Body", (0, 0, 0.12), (0, 0, 0.85), root)
        bone("Head", (0, 0, 0.87), (0, 0, 1.3), body)
        for side, sx in (("L", -1), ("R", 1)):
            upper = bone("Upper" + side, (sx * sh_x, 0, sh_z), (sx * sh_x, 0.22, sh_z), body)
            bone("Fore" + side, (sx * sh_x, 0.22, sh_z), (sx * sh_x, 0.46, sh_z), upper)
        bpy.ops.object.mode_set(mode="OBJECT")
    for pb in rig.pose.bones:
        pb.rotation_mode = "XYZ"

    b = Builder()
    b.bone = n("Root")
    b.cyl(0.27, 0.23, 0.12, (0, 0, 0.06), 4)                       # base
    b.bone = n("Body")
    b.sphere((0.33, 0.30, 0.40), (0, 0, 0.50), 0)                  # body
    b.cyl(0.12, 0.12, 0.08, (0, 0, 0.87), 4)                       # neck
    b.sphere((0.06, 0.03, 0.06), (0, 0.285, 0.6), 5)               # chest light
    along_y = rot("X", 90)
    for side, sx in (("L", -1), ("R", 1)):
        b.bone = n("Upper" + side)
        b.sphere((0.08, 0.08, 0.08), (sx * sh_x, 0, sh_z), 0)                    # shoulder
        b.cyl(0.05, 0.05, 0.22, (sx * sh_x, 0.11, sh_z), 4, along_y, segs=12)    # upper arm
        b.bone = n("Fore" + side)
        b.sphere((0.058, 0.058, 0.058), (sx * sh_x, 0.22, sh_z), 4)              # elbow
        b.cyl(0.045, 0.045, 0.2, (sx * sh_x, 0.33, sh_z), 4, along_y, segs=12)   # forearm
        b.sphere((0.085, 0.095, 0.075), (sx * sh_x, 0.46, sh_z), 1)              # hand
    b.bone = n("Head")
    head = Vector((0, 0, 1.06))
    b.sphere((0.27, 0.27, 0.25), head, 1)
    d = Vector((0, 0.6, 0.8))                                       # face direction: forward and UP
    face = rot("X", 53.13)
    b.sphere((0.19, 0.06, 0.125), head + d * 0.215, 2, face)       # visor
    for sx in (-1, 1):
        b.sphere((0.036, 0.03, 0.045), head + d * 0.262 + Vector((sx * 0.075, 0, 0)), 3, face)  # eyes
    b.cyl(0.012, 0.012, 0.2, (0, -0.06, 1.4), 4)                   # antenna
    b.sphere((0.05, 0.05, 0.05), (0, -0.06, 1.52), 5)
    if officer:                                                     # cap + shoulder boards: reads as "in charge" from above
        b.cyl(0.2, 0.25, 0.12, (0, -0.03, 1.31), 4)               # cap, set back so the visor stays visible
        b.cyl(0.215, 0.225, 0.035, (0, -0.03, 1.27), 5)           # gold band
        b.sphere((0.05, 0.02, 0.05), (0, 0.19, 1.31), 5)          # badge
        for sx in (-1, 1):
            b.bone = n("Upper" + ("L" if sx < 0 else "R"))
            b.box((0.15, 0.11, 0.03), (sx * sh_x, 0, sh_z + 0.09), 5)
    mesh = b.finish(f"AgentMesh_{name}", [accent, M["white"], M["visor"], M["eye"], M["metal"], glow], coll)
    mesh.parent = rig
    mesh.modifiers.new("Armature", "ARMATURE").object = rig
    set_pose(rig, name, {})       # stand in the typing pose
    return rig


def build_lights_camera(scene, M):
    coll = collection(scene, "Lights_Camera")
    world = bpy.data.worlds.new("AR_World")
    try:
        world.use_nodes = True
    except Exception:
        pass
    bg = next(n for n in world.node_tree.nodes if n.type == "BACKGROUND")
    bg.inputs["Color"].default_value = (*hexc("#141a33"), 1)
    bg.inputs["Strength"].default_value = 0.6
    scene.world = world

    def light(name, kind, energy, color, loc, rot_deg=(0, 0, 0), **props):
        ld = bpy.data.lights.new(name, kind)
        ld.energy, ld.color = energy, hexc(color)
        for k, v in props.items():
            setattr(ld, k, v)
        o = bpy.data.objects.new(name, ld)
        o.location = loc
        o.rotation_euler = [radians(a) for a in rot_deg]
        coll.objects.link(o)

    # Cold moonlight from above keeps every agent readable; the warmth comes from the fires
    light("Key_Moon", "SUN", 1.1, "#9db4ff", (0, 0, 9), (28, 14, 20), angle=radians(12))
    light("Fill_Area", "AREA", 420, "#aab8e8", (0, 0, 7.5), size=11)
    for i, (px, py) in enumerate([(-5.45, 3.7), (5.45, 3.7), (-5.45, -3.75), (5.45, -3.75)]):
        light(f"Brazier_Glow_{i + 1}", "POINT", 320, "#ff8a3c", (px * 0.95, py * 0.95, 1.5), shadow_soft_size=0.3)
    for i, (px, py) in enumerate([(-1.85, 3.7), (1.85, 3.7), (-1.85, -3.7), (1.85, -3.7)]):
        light(f"Torch_Glow_{i + 1}", "POINT", 90, "#ff9a4a", (px, py, 1.7), shadow_soft_size=0.2)
    light("Lamp_Glow", "POINT", 200, "#ff8a3c", (5.3, -0.2, 1.9), shadow_soft_size=0.3)

    cam = bpy.data.cameras.new("TopCam")
    cam.lens = 35
    co = bpy.data.objects.new("TopCam", cam)
    co.location = (0, 0, 13.2)     # looks straight down (-Z) by default
    coll.objects.link(co)
    scene.camera = co


# ---------------------------------------------------------------------- FX
def build_whip(scene, M, at):
    """A skinned whip with a 9-bone chain. It sweeps in the horizontal plane so
    the motion reads from a top-down camera."""
    coll = collection(scene, "FX_Whip")
    root = bpy.data.objects.new("WhipFX", None)
    root.empty_display_size = 0.2
    root.location = at
    coll.objects.link(root)

    handle_len, seg, n = 0.35, 0.17, 8
    length = handle_len + n * seg
    joints = [0.0, handle_len] + [handle_len + seg * i for i in range(1, n + 1)]

    arm = bpy.data.armatures.new("WhipRig")
    rig = bpy.data.objects.new("WhipRig", arm)
    coll.objects.link(rig)
    rig.parent = root
    hx, hy = 1.75, -0.75                                   # handle floats beside the agent
    rig.location = (hx, hy, 0.95)
    rig.rotation_euler = (radians(-9), 0, math.atan2(-hy, -hx) - pi / 2)  # aim +Y at the agent

    vl = scene.view_layers[0]
    vl.objects.active = rig
    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0], view_layer=vl,
                                   active_object=rig, object=rig, selected_objects=[rig]):
        bpy.ops.object.mode_set(mode="EDIT")
        prev = None
        for i in range(n + 1):
            eb = arm.edit_bones.new(f"W{i}")
            eb.head, eb.tail, eb.roll = (0, joints[i], 0), (0, joints[i + 1], 0), 0
            if prev:
                eb.parent, eb.use_connect = prev, True
            prev = eb
        bpy.ops.object.mode_set(mode="OBJECT")

    # Tapered tube along +Y, 4 rings per bone
    bm = bmesh.new()
    rings, sides = [], 8
    ys = sorted({round(joints[i] + (joints[i + 1] - joints[i]) * k / 4, 5) for i in range(n + 1) for k in range(5)})
    for y in ys:
        if y < 0.03:
            r = 0.075                                       # pommel
        elif y <= handle_len:
            r = 0.055
        else:                                               # chunky on purpose: seen from 13 m up
            r = 0.042 - 0.028 * (y - handle_len) / (length - handle_len)
        rings.append([bm.verts.new((cos(a) * r, y, sin(a) * r))
                      for a in (2 * pi * s / sides for s in range(sides))])
    for ra, rb, y in zip(rings, rings[1:], ys):
        for s in range(sides):
            f = bm.faces.new((ra[s], ra[(s + 1) % sides], rb[(s + 1) % sides], rb[s]))
            f.smooth, f.material_index = True, 0 if y < handle_len else 1
    bm.faces.new(rings[0])
    bm.faces.new(list(reversed(rings[-1])))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new("WhipMesh")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(M["whip_handle"])
    me.materials.append(M["whip_lash"])
    whip = bpy.data.objects.new("WhipMesh", me)
    coll.objects.link(whip)
    whip.parent = rig
    whip.modifiers.new("Armature", "ARMATURE").object = rig
    groups = [whip.vertex_groups.new(name=f"W{i}") for i in range(n + 1)]
    for v in me.vertices:
        y = v.co.y
        j = max(i for i in range(n + 1) if joints[i] <= y + 1e-5)
        if j > 0 and abs(y - joints[j]) < 1e-4:            # ring on a joint: share it
            groups[j].add([v.index], 0.5, "REPLACE")
            groups[j - 1].add([v.index], 0.5, "REPLACE")
        else:
            groups[min(j, n)].add([v.index], 1.0, "REPLACE")

    # --- the crack: wind up, snap forward with a wave running down the lash, recoil
    for pb in rig.pose.bones:
        pb.rotation_mode = "XYZ"
    for f in range(0, 24):
        frame = W0 + f
        rig.scale = (ease(f, [(0, 0.001), (2, 1), (20, 1), (23, 0.001)]),) * 3
        rig.keyframe_insert("scale", frame=frame)
        for i, pb in enumerate(rig.pose.bones):
            if i == 0:
                ang = ease(f, [(0, 25), (6, 80), (9.5, -12), (12, 0), (20, 18)])
            else:
                t = 7.6 + 0.28 * i                          # each segment snaps a little later
                ang = ease(f, [(0, 12), (5, 30), (t - 2.2, 30), (t, -20), (t + 1.6, 5), (t + 3.2, 0), (22, 7)])
            pb.rotation_euler = (0, 0, radians(ang))
            pb.keyframe_insert("rotation_euler", frame=frame)
    push_to_nla(rig, "WhipCrack")

    # Impact flash: a flat star above the agent, easy to see from the top
    bm = bmesh.new()
    c = bm.verts.new((0, 0, 0))
    pts = [bm.verts.new((cos(a) * r, sin(a) * r, 0))
           for k in range(16) for a, r in [(2 * pi * k / 16, 0.42 if k % 2 == 0 else 0.13)]]
    for k in range(16):
        bm.faces.new((c, pts[k], pts[(k + 1) % 16]))
    me = bpy.data.meshes.new("CrackFlash")
    bm.to_mesh(me)
    bm.free()
    me.materials.append(M["flash"])
    flash = bpy.data.objects.new("CrackFlash", me)
    coll.objects.link(flash)
    flash.parent = root
    flash.location = (0.22, -0.1, 1.62)
    for f, s, rz in [(0, 0.001, 0), (9.5, 0.001, 0), (11, 1.35, 0.5), (12.5, 0.9, 0.9), (14.5, 0.001, 1.3), (23, 0.001, 1.3)]:
        key(flash, W0 + f, scale=s, rot_euler=(0, 0, rz))
    push_to_nla(flash, "WhipCrack")
    return root


def flame_mesh(name, radius, height, mat):
    """Teardrop: fat near the bottom, pointed at the top."""
    bm = bmesh.new()
    sides, levels = 12, 10
    bottom = bm.verts.new((0, 0, 0))
    top = bm.verts.new((0, 0, height))
    rings = []
    for k in range(1, levels):
        t = k / levels
        r = radius * 2.6 * math.sqrt(t) * (1 - t)
        rings.append([bm.verts.new((cos(a) * r, sin(a) * r, height * t))
                      for a in (2 * pi * s / sides for s in range(sides))])
    for s in range(sides):
        bm.faces.new((bottom, rings[0][(s + 1) % sides], rings[0][s]))
        bm.faces.new((top, rings[-1][s], rings[-1][(s + 1) % sides]))
        for ra, rb in zip(rings, rings[1:]):
            bm.faces.new((ra[s], ra[(s + 1) % sides], rb[(s + 1) % sides], rb[s]))
    for f in bm.faces:
        f.smooth = True
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.materials.append(mat)
    return me


def build_fire(scene, M, at):
    """Flames, embers and an ash pile, all keyframed (no particle sim) so the
    effect survives export to glTF."""
    coll = collection(scene, "FX_Fire")
    root = bpy.data.objects.new("FireFX", None)
    root.empty_display_size = 0.2
    root.location = at
    coll.objects.link(root)
    random.seed(11)

    # A tall yellow core pokes out of a wider orange flame: from above you see
    # a hot centre with an orange ring, plus smaller tongues around it.
    flames = [("Flame_Outer", 0.50, 1.25, "fire_orange", 0, 0), ("Flame_Core", 0.29, 1.8, "fire_yellow", 0, 0)]
    for k in range(5):
        a = 2 * pi * k / 5 + 0.4
        flames.append((f"Flame_Side{k + 1}", 0.22, 0.85 + 0.1 * (k % 2), "fire_red" if k % 2 else "fire_orange",
                       cos(a) * 0.4, sin(a) * 0.4))
    for k in range(3):
        a = 2 * pi * k / 3 + 1.3
        flames.append((f"Flame_Lick{k + 1}", 0.13, 0.6, "fire_yellow", cos(a) * 0.62, sin(a) * 0.62))
    for i, (name, r, h, mat, fx, fy) in enumerate(flames):
        o = bpy.data.objects.new(name, flame_mesh(name, r, h, M[mat]))
        coll.objects.link(o)
        o.parent = root
        o.location = (fx, fy, 0.02)
        p1, p2, delay = random.uniform(0, 6), random.uniform(0, 6), (0 if i < 2 else random.uniform(2, 9))
        for f in range(0, 67, 2):
            env = ease(f, [(delay, 0.001), (delay + 9, 1), (50, 1), (64, 0.001)])
            wide = env * (1 + 0.13 * sin(f * 1.3 + p1))
            tall = env * (1 + 0.24 * sin(f * 1.7 + p2))
            key(o, B0 + f, scale=(wide, wide, tall), rot_euler=(0, 0, 0.5 * sin(f * 0.45 + p1)))
        push_to_nla(o, "FireBurn")

    # Embers drift up and out
    for k in range(12):
        bm = bmesh.new()
        bmesh.ops.create_icosphere(bm, subdivisions=1, radius=0.04)
        me = bpy.data.meshes.new(f"Ember{k + 1}")
        bm.to_mesh(me)
        bm.free()
        me.materials.append(M["fire_yellow"])
        o = bpy.data.objects.new(f"Ember{k + 1}", me)
        coll.objects.link(o)
        o.parent = root
        a, start, life = random.uniform(0, 2 * pi), random.uniform(6, 44), random.uniform(16, 24)
        r0, r1 = random.uniform(0.1, 0.35), random.uniform(0.7, 1.3)
        key(o, B0, scale=0.001, loc=(cos(a) * r0, sin(a) * r0, 0.5))
        key(o, B0 + start, scale=0.001, loc=(cos(a) * r0, sin(a) * r0, 0.5))
        key(o, B0 + start + 3, scale=1.0)
        key(o, B0 + start + life, scale=0.001, loc=(cos(a + 0.8) * r1, sin(a + 0.8) * r1, random.uniform(1.8, 2.6)))
        key(o, B0 + 66, scale=0.001)
        push_to_nla(o, "FireBurn")

    # Ash pile that is left behind
    b = Builder()
    for k in range(6):
        a = k * 2.399
        r = 0.0 if k == 0 else 0.2
        b.sphere((0.2 - 0.015 * k, 0.17, 0.07 + 0.01 * (k % 3)), (cos(a) * r, sin(a) * r, 0.03), k % 2, rot("Z", k * 50))
    ash = b.finish("AshPile", [M["ash"], M["ash_dark"]], coll)
    ash.parent = root
    for f, s in [(0, 0.001), (26, 0.001), (54, 1.0), (66, 1.0)]:
        key(ash, B0 + f, scale=s)
    push_to_nla(ash, "FireBurn")
    return root


BONES = ("Root", "Body", "Head", "UpperL", "ForeL", "UpperR", "ForeR")


def arms(upper_x, upper_in, fore_x, fore_in):
    """Mirrored pose for both arms. x: raise (+) / lower (-). in: swing inward (+) / outward (-)."""
    return {"UpperL": (upper_x, 0, -upper_in), "UpperR": (upper_x, 0, upper_in),
            "ForeL": (fore_x, 0, -fore_in), "ForeR": (fore_x, 0, fore_in)}


# The typing pose every clip starts from and returns to, in degrees per bone.
# Body and Head point up, so for them X leans back (+) / forward (-), Y twists, Z tips sideways.
BASE = {"Body": (-6, 0, 0), "Head": (-8, 0, 0), **arms(-5, 14, 20, 8)}


def set_pose(rig, name, pose, frame=None, root_scale=(1, 1, 1), root_loc=(0, 0, 0)):
    """Pose every bone (anything not named falls back to the typing pose) and,
    if a frame is given, keyframe it. The Root bone carries hop/squash/shrink;
    its local axes are X = sideways, Y = up, Z = toward the agent's back."""
    for short in BONES:
        pb = rig.pose.bones[f"{short}_{name}"]
        pb.rotation_euler = [radians(a) for a in pose.get(short, BASE.get(short, (0, 0, 0)))]
        if short == "Root":
            pb.scale, pb.location = root_scale, root_loc
        if frame is not None:
            pb.keyframe_insert("rotation_euler", frame=frame)
            if short == "Root":
                pb.keyframe_insert("scale", frame=frame)
                pb.keyframe_insert("location", frame=frame)


def build_commander(coll, M, worker_at):
    """The shift commander: a bigger robot with a cap, standing where the whip's
    handle floats beside the first worker, so its swing lines up with the lash.
    The web page moves it around the room; these two clips are all it needs."""
    name = "Commander"
    accent = material("Accent_Commander", "#8f1d2c", 0.45)
    glow = material("Glow_Commander", "#ffcc4d", 0.4, emit=3.0)
    pos = (worker_at[0] + 1.918, worker_at[1] - 1.246 - STAND_Y)   # right hand ends up on the whip handle
    rig = build_agent(coll, M, name, "shift commander", "#8f1d2c", accent, glow, pos, prefix="", officer=True)
    rig.scale = (1.25, 1.25, 1.25)
    rig.rotation_euler = (0, 0, radians(66.8))                     # facing the worker

    stand = {"Body": (2, 0, 0), "Head": (-5, 0, 0), **arms(-55, -20, 75, 70)}   # hands on hips
    # Idle: a 2-second loop, looking left and right along the row of desks
    for f in range(0, 49):
        t = 2 * pi * f / 48
        set_pose(rig, name, {**stand, "Head": (-5, 38 * sin(t), 0), "Body": (2 + sin(2 * t), 9 * sin(t), 0)}, T0 + f)
    push_to_nla(rig, "CommanderIdle")
    # Whip: wind the right arm up and back, bring it down on frame 10 (when the lash lands), recover
    swing = [
        (0, {}),
        (6, {"Body": (10, -20, 0), "Head": (0, 10, 0), "UpperR": (125, 0, -25), "ForeR": (50, 0, 0)}),
        (10, {"Body": (-16, 18, 0), "Head": (-12, -8, 0), "UpperR": (-15, 0, 25), "ForeR": (5, 0, 0)}),
        (14, {"Body": (-10, 10, 0), "Head": (-8, -4, 0), "UpperR": (-5, 0, 15), "ForeR": (15, 0, 0)}),
        (23, {}),
    ]
    for f, pose in swing:
        set_pose(rig, name, {**stand, **pose}, W0 + f)
    push_to_nla(rig, "CommanderWhip", "NOTHING")
    set_pose(rig, name, stand)
    return rig


def animate_agent(rig, name):
    """Four clips on the first agent's rig. They only move bones, never the rig
    object itself, so the web page can replay them on any agent's rig."""
    # --- Typing: a 1-second loop. Forearms tap in turn, head follows the screen.
    for f in range(0, 25):
        t = 2 * pi * f / 24                                  # frame 24 equals frame 0: seamless loop
        tap_l, tap_r = sin(3 * t), sin(3 * t + pi)
        set_pose(rig, name, {
            "Body": (-6 + 1.2 * sin(2 * t), 0, 0),
            "Head": (-8 + 2 * sin(2 * t + 1), 5 * sin(t), 0),
            "UpperL": (-5 + 3 * tap_l, 0, -14 - 3 * sin(t)), "ForeL": (20 + 10 * tap_l, 0, -8),
            "UpperR": (-5 + 3 * tap_r, 0, 14 - 3 * sin(t)), "ForeR": (20 + 10 * tap_r, 0, 8),
        }, T0 + f)
    push_to_nla(rig, "AgentType")

    # --- Hit: the lash lands on frame 10. Jolt and arch with arms flung up,
    # then double over and shudder, then slowly straighten back to typing.
    hit = [
        (0, {}, (1, 1, 1), (0, 0, 0)),
        (9, {}, (1, 1, 1), (0, 0, 0)),
        (11, {"Body": (24, 0, -10), "Head": (38, 0, 0), **arms(80, -45, 35, -10)}, (1.14, 0.82, 1.14), (0, 0.1, -0.07)),
        (13, {"Body": (14, 0, 8), "Head": (30, -12, 0), **arms(95, -35, 20, 0)}, (0.92, 1.12, 0.92), (0, 0.17, -0.1)),
        (16, {"Body": (-24, 0, -7), "Head": (-30, 12, 0), **arms(-35, 28, 65, 30)}, (1.05, 0.93, 1.05), (0, 0, -0.03)),
        (18, {"Body": (-21, 0, 7), "Head": (-28, -11, 0), **arms(-33, 28, 62, 30)}, (1, 1, 1), (0.02, 0, -0.02)),
        (20, {"Body": (-24, 0, -6), "Head": (-31, 9, 0), **arms(-35, 28, 65, 30)}, (1, 1, 1), (-0.02, 0, -0.02)),
        (22, {"Body": (-21, 0, 5), "Head": (-28, -7, 0), **arms(-33, 26, 62, 28)}, (1, 1, 1), (0.015, 0, -0.01)),
        (24, {"Body": (-22, 0, -3), "Head": (-29, 4, 0), **arms(-34, 26, 63, 28)}, (1, 1, 1), (-0.01, 0, -0.01)),
        (30, {"Body": (-13, 0, 0), "Head": (-18, 0, 0), **arms(-18, 20, 42, 18)}, (1, 1, 1), (0, 0, 0)),
        (36, {}, (1, 1, 1), (0, 0, 0)),
    ]
    for f, pose, s, loc in hit:
        set_pose(rig, name, pose, W0 + f, s, loc)
    push_to_nla(rig, "AgentHit", "NOTHING")

    # --- Burn: panic (arms flail overhead, head shakes), then slump and shrink into the ash
    for f in range(0, 22, 3):
        s = 1 if (f // 3) % 2 else -1
        pose = {} if f == 0 else {
            "Body": (8, 14 * s, 6 * s), "Head": (15, -28 * s, 0),
            "UpperL": (110 + 25 * s, 0, 30), "UpperR": (110 - 25 * s, 0, -30),
            "ForeL": (25 - 20 * s, 0, 0), "ForeR": (25 + 20 * s, 0, 0)}
        set_pose(rig, name, pose, B0 + f, (1, 1, 1), (0, 0.07 if s > 0 and f else 0, 0))
    slump = {"Body": (-18, 0, 0), "Head": (-25, 0, 0), **arms(45, -10, 40, 10)}
    set_pose(rig, name, slump, B0 + 32, (0.86, 0.68, 0.86))
    set_pose(rig, name, slump, B0 + 49, (0.3, 0.08, 0.3))
    set_pose(rig, name, slump, B0 + 56, (0.001, 0.001, 0.001))
    set_pose(rig, name, slump, B0 + 66, (0.001, 0.001, 0.001))
    push_to_nla(rig, "AgentBurn", "HOLD_FORWARD")

    # --- Spawn: the replacement spins up out of the floor, arms raised, then settles to type
    up = arms(95, -20, 10, 0)
    for f, twist, s, pose in [(0, -150, (0.001, 0.001, 0.001), up), (8, -30, (1.1, 1.2, 1.1), up),
                              (12, 6, (0.96, 0.93, 0.96), arms(40, 0, 20, 4)), (18, 0, (1, 1, 1), {})]:
        set_pose(rig, name, {"Root": (0, twist, 0), **pose}, S0 + f, s)
    push_to_nla(rig, "AgentSpawn", "HOLD_FORWARD")
    set_pose(rig, name, {})


# ------------------------------------------------------------------ export
def export_glb(path):
    """Write the whole AgentRoom scene, with one glTF animation per NLA track name."""
    scene = bpy.data.scenes[SCENE_NAME]
    win = bpy.context.window_manager.windows[0]
    win.scene = scene
    scene.frame_set(1)
    with bpy.context.temp_override(window=win, scene=scene, view_layer=scene.view_layers[0]):
        bpy.ops.export_scene.gltf(
            filepath=path, export_format="GLB", use_active_scene=True,
            export_animations=True, export_animation_mode="NLA_TRACKS",
            export_anim_slide_to_zero=True,   # every clip starts at 0 s
            export_skins=True, export_cameras=True, export_lights=False,
            export_extras=True, export_yup=True, export_apply=True,
        )
    return path


def build():
    scene = fresh_scene()
    M = {
        # Dungeon palette: cold grey stone, near-black iron, blood red, and warm firelight
        "stone_a": material("StoneA", "#5d6069", 0.9), "stone_b": material("StoneB", "#4d5059", 0.92),
        "stone_c": material("StoneC", "#6a6d75", 0.88), "moss": material("Moss", "#3f5a3c", 0.95),
        "wall": material("Wall", "#3b3d46", 0.95), "wall_b": material("WallB", "#464852", 0.95),
        "wood_dark": material("WoodDark", "#3a271c", 0.6), "dark": material("Dark", "#101116", 0.9),
        "rug": material("Rug", "#641424", 0.95), "rug_edge": material("RugEdge", "#2c0a12", 0.95),
        "rug_gold": material("RugGold", "#a8842c", 0.7, 0.4), "gold": material("Gold", "#c9a03a", 0.35, 0.9),
        "tome_green": material("TomeGreen", "#274a37", 0.8), "tome_purple": material("TomePurple", "#43305e", 0.8),
        "metal": material("Metal", "#26282f", 0.45, 0.85),
        "flame": material("Flame", "#ffb347", 0.5, emit=4.0), "ember": material("Ember", "#e8431a", 0.8, emit=1.4),
        "pad": material("Pad", "#1a1b21", 0.8), "white": material("White", "#d8cdb4", 0.6),   # bone / parchment
        "visor": material("Visor", "#11141c", 0.15, 0.3), "eye": material("Eye", "#bff6ff", 0.3, emit=6.0),
        "label": material("Label", "#d8cdb4", 0.5, emit=0.9),
        "whip_handle": material("WhipHandle", "#4a2418", 0.5), "whip_lash": material("WhipLash", "#8a5a34", 0.6),
        "flash": material("Flash", "#fff3b0", 0.5, emit=12.0),
        "fire_orange": material("FireOrange", "#ff6a10", 0.5, emit=2.6),
        "fire_red": material("FireRed", "#e02a12", 0.5, emit=2.2),
        "fire_yellow": material("FireYellow", "#ffcf3a", 0.5, emit=3.4),
        "ash": material("Ash", "#4a4744", 1.0), "ash_dark": material("AshDark", "#2a2826", 1.0),
    }
    build_room(scene, M)
    stations = collection(scene, "Stations")
    agents_coll = collection(scene, "Agents")
    agents = []
    for name, role, hexcol, pos in AGENTS:
        accent = material(f"Accent_{name}", hexcol, 0.45)
        glow = material(f"Glow_{name}", hexcol, 0.4, emit=3.0)
        build_station(scene, stations, M, name, accent, glow, pos)
        agents.append(build_agent(agents_coll, M, name, role, hexcol, accent, glow, pos))
    build_lights_camera(scene, M)

    first = agents[0]
    at = tuple(first.location)
    build_whip(scene, M, at)
    build_fire(scene, M, at)
    animate_agent(first, AGENTS[0][0])
    build_commander(agents_coll, M, at)
    scene.frame_set(1)
    return scene


if __name__ == "__main__":
    build()
