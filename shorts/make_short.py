"""Builds and renders a vertical horror Short in Blender, for free, from narration lines.

    blender -b -P shorts/make_short.py -- <folder with line1.wav.. and lines.json> [--preview]

Everything is made here from simple blocks: a torchlit corridor, a spiral staircase, two blocky
brothers and a pair of eyes. One shot per narration line; each shot lasts as long as its line.
Captions ride on each shot's camera, so they change with the cut. Output: short.mp4 (H.264 + AAC).
"""
import bpy, json, math, os, random, sys
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FOLDER = os.path.abspath(args[0])
PREVIEW = "--preview" in args
FPS = 24
random.seed(7)

lines = json.load(open(os.path.join(FOLDER, "lines.json"), encoding="utf-8-sig"))
CAPTIONS = [ln.get("caption") or ["10 SECONDS", "IT'S A TRAP", "IN HIS VOICE", "HE NEVER\nCAME UP", "IT'S CALLING"][i]
            for i, ln in enumerate(lines)]     # each story can bring its own captions in lines.json

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene

# ------------------------------------------------------------------ timing
shots, t = [], 1
for i, ln in enumerate(lines):
    lead = 10 if i == 0 else 4
    audio = t + lead
    end = audio + math.ceil(ln["seconds"] * FPS) + (40 if i == len(lines) - 1 else 8)
    shots.append({"start": t, "audio": audio, "end": end})
    t = end
scene.frame_start, scene.frame_end = 1, shots[-1]["end"] - 1


def in_shot(f):
    return next(i for i, s in enumerate(shots) if s["start"] <= f < s["end"])


# ------------------------------------------------------------------ helpers
def mat(name, color, emit=0.0, rough=0.9):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Emission Color"].default_value = (*color, 1)   # always: a material that only starts glowing later still needs its glow colour
    p.inputs["Emission Strength"].default_value = emit
    return m


def cube(name, loc, size, material, rot=(0, 0, 0), parent=None):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.name, o.scale = name, size
    o.data.materials.append(material)
    if parent:
        o.parent = parent
    return o


STONE = [mat(f"stone{i}", (c, c * 0.95, c * 0.9)) for i, c in enumerate((0.07, 0.1, 0.13))]
WOOD = mat("wood", (0.12, 0.06, 0.02))
FLAME = mat("flame", (1.0, 0.45, 0.08), emit=25)
SKIN = mat("skin", (0.85, 0.7, 0.35))
BLACK = mat("black", (0.0, 0.0, 0.0))
EYE = mat("eye", (1.0, 0.15, 0.05), emit=0)
WHITE = mat("caption", (1, 1, 1), emit=4)

torches = []


def torch(loc, facing):
    cube("torch", loc, (0.12, 0.12, 0.5), WOOD)
    cube("flame", (loc[0], loc[1], loc[2] + 0.35), (0.18, 0.18, 0.22), FLAME)
    bpy.ops.object.light_add(type="POINT", location=(loc[0] + facing[0] * 0.5, loc[1] + facing[1] * 0.5, loc[2] + 0.4))
    li = bpy.context.object
    li.data.color, li.data.energy, li.data.shadow_soft_size = (1, 0.55, 0.2), 260, 0.3
    torches.append(li)
    return li


# ------------------------------------------------------------------ corridor (x 0..24)
for x in range(0, 25):
    for y in range(-2, 3):
        cube("floor", (x, y, -0.5), (1, 1, 1), random.choice(STONE))
        cube("ceil", (x, y, 4.5), (1, 1, 1), random.choice(STONE))
    for z in range(0, 5):
        for side in (-3, 3):
            cube("wall", (x, side, z), (1, 1, 1), random.choice(STONE))
for z in range(0, 5):
    for y in range(-2, 3):
        cube("endwall", (-1, y, z), (1, 1, 1), random.choice(STONE))
CORRIDOR_TORCHES = []
for x in (3, 9, 15, 21):
    side = -2.45 if (x // 6) % 2 else 2.45
    CORRIDOR_TORCHES.append((x, torch((x, side, 2.2), (0, -math.copysign(1, side)))))

# ------------------------------------------------------------------ spiral stairs (centre 60,0)
SC, R, TOP, H, STEP = Vector((60, 0, 0)), 2.2, 10.0, 0.35, math.radians(22)


def stair(k):
    a = k * STEP
    return Vector((SC.x + R * math.cos(a), SC.y + R * math.sin(a), TOP - k * H)), a


for k in range(0, 40):
    p, a = stair(k)
    cube("step", (p.x, p.y, p.z - 0.12), (1.7, 0.8, 0.25), random.choice(STONE), rot=(0, 0, a))
bpy.ops.mesh.primitive_cylinder_add(radius=0.7, depth=18, location=(SC.x, SC.y, TOP - 9.6))
bpy.context.object.data.materials.append(STONE[1])
bpy.ops.mesh.primitive_cylinder_add(radius=3.6, depth=18, location=(SC.x, SC.y, TOP - 8), vertices=24, end_fill_type="NOTHING")
bpy.context.object.data.materials.append(STONE[0])
STAIR_TORCHES = []
for k in (2, 12, 22, 32):
    p, a = stair(k)
    w = Vector((math.cos(a), math.sin(a), 0)) * 3.4
    STAIR_TORCHES.append((k, torch((SC.x + w.x, SC.y + w.y, p.z + 1.6), (-math.cos(a), -math.sin(a)))))

# eyes at the bottom of the stairs, low in the dark
pb, ab = stair(38)
eyes = []
for off in (-0.25, 0.25):
    d = Vector((-math.sin(ab), math.cos(ab), 0))
    e = cube("eye", (pb.x + d.x * off, pb.y + d.y * off, pb.z + 0.9), (0.18, 0.1, 0.1), EYE, rot=(0, 0, ab + math.pi / 2))
    eyes.append(e)


# ------------------------------------------------------------------ blocky people
def person(name, shirt, pants):
    root = bpy.data.objects.new(name, None)
    scene.collection.objects.link(root)
    s, pnt = mat(name + "shirt", shirt), mat(name + "pants", pants)
    parts = {}
    parts["legL"] = cube("legL", (-0.15, 0, 0.3), (0.25, 0.28, 0.6), pnt, parent=root)
    parts["legR"] = cube("legR", (0.15, 0, 0.3), (0.25, 0.28, 0.6), pnt, parent=root)
    cube("torso", (0, 0, 0.95), (0.62, 0.35, 0.7), s, parent=root)
    parts["armL"] = cube("armL", (-0.43, 0, 0.95), (0.2, 0.25, 0.65), s, parent=root)
    parts["armR"] = cube("armR", (0.43, 0, 0.95), (0.2, 0.25, 0.65), s, parent=root)
    head = cube("head", (0, 0, 1.55), (0.5, 0.5, 0.5), SKIN, parent=root)
    cube("eyeL", (-0.22, -0.51, 0.12), (0.16, 0.04, 0.2), BLACK, parent=head)
    cube("eyeR", (0.22, -0.51, 0.12), (0.16, 0.04, 0.2), BLACK, parent=head)
    parts["head"] = head
    return root, parts


hero, hero_p = person("hero", (0.1, 0.45, 0.5), (0.15, 0.15, 0.25))
bro, bro_p = person("brother", (0.6, 0.1, 0.08), (0.2, 0.18, 0.12))
shade, _ = person("shade", (0, 0, 0), (0, 0, 0))
for o in shade.children_recursive:
    o.data.materials[0] = BLACK


def face(direction):
    return math.atan2(direction.y, direction.x) + math.pi / 2


def place(root, f, loc, rot_z):
    root.location, root.rotation_euler = loc, (0, 0, rot_z)
    root.keyframe_insert("location", frame=f)
    root.keyframe_insert("rotation_euler", frame=f)


def swing(parts, f, speed):
    a = math.sin(f * speed) * 0.6 if speed else 0
    for n, sgn in (("legL", 1), ("legR", -1), ("armL", -1), ("armR", 1)):
        parts[n].rotation_euler = (a * sgn, 0, 0)
        parts[n].keyframe_insert("rotation_euler", frame=f)


def stair_walk(k):
    p, a = stair(k)
    tangent = Vector((-math.sin(a), math.cos(a), 0))
    return Vector((p.x, p.y, p.z)), tangent


FAR = Vector((-200, 0, 0))

# ------------------------------------------------------------------ cameras and captions
cams, caption_objs = [], []
for i, cap in enumerate(CAPTIONS):
    data = bpy.data.cameras.new(f"cam{i + 1}")
    data.lens = 28
    cam = bpy.data.objects.new(f"cam{i + 1}", data)
    scene.collection.objects.link(cam)
    for txt, mtl, dz, dxy in ((cap, BLACK, -3.02, 0.018), (cap, WHITE, -3.0, 0.0)):
        bpy.ops.object.text_add(location=(0, 0, 0))
        t = bpy.context.object
        t.data.body, t.data.align_x, t.data.align_y, t.data.size = txt, "CENTER", "CENTER", 0.19
        t.data.extrude = 0.004
        t.data.materials.append(mtl)
        t.parent = cam
        t.data.size = 0.055
        t.location = (dxy * 0.3, -0.3 - dxy * 0.3, dz / 3.0)
        caption_objs.append((i, t))
    cams.append(cam)
    m = scene.timeline_markers.new(f"shot{i + 1}", frame=shots[i]["start"])
    m.camera = cam
scene.camera = cams[0]


def aim(cam, f, loc, target, shake=0.0):
    cam.location = loc
    rot = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    if shake:
        rot.x += random.uniform(-shake, shake)
        rot.z += random.uniform(-shake, shake)
    cam.rotation_euler = rot
    cam.keyframe_insert("location", frame=f)
    cam.keyframe_insert("rotation_euler", frame=f)


# ------------------------------------------------------------------ animate shot by shot
for f in range(scene.frame_start, scene.frame_end + 2):
    i = in_shot(min(f, scene.frame_end))
    s = shots[i]
    u = (f - s["start"]) / max(1, s["end"] - s["start"] - 1)       # 0..1 through the shot
    torch_scale = {tl: 1.0 for _, tl in CORRIDOR_TORCHES + STAIR_TORCHES}
    shade_visible = False
    eye_glow = 0.0
    if i == 0:      # corridor: hero listens, camera pushes in
        place(hero, f, Vector((6, 0, 0)), face(Vector((1, 0, 0))))
        hero_p["head"].rotation_euler = (0, 0, math.sin(u * 3) * 0.35)
        place(bro, f, FAR, 0)
        place(shade, f, FAR, 0)
        swing(hero_p, f, 0)
        aim(cams[0], f, (11.5 - 2.5 * u, 0.3, 1.8), (6, 0, 1.55))
    elif i == 1:    # down the stairs: brother leads, hero glances back
        kb, kh = 1 + 7 * u, 7 * u - 0.5
        pb_, tb = stair_walk(kb)
        ph, th = stair_walk(max(0, kh))
        place(bro, f, pb_, face(tb))
        place(hero, f, ph, face(th))
        hero_p["head"].rotation_euler = (0, 0, 2.6 if 0.35 < u < 0.7 else 0)
        swing(bro_p, f, 0.45)
        swing(hero_p, f, 0.45)
        place(shade, f, FAR, 0)
        cam2 = ph - th * 2.0 + Vector((0, 0, 2.4))
        aim(cams[1], f, tuple(cam2), (pb_.x, pb_.y, pb_.z + 1.0))
    elif i == 2:    # floor three: dark corridor, a shape at the far end, camera unsteady
        place(hero, f, Vector((17, 0, 0)), face(Vector((-1, 0, 0))))
        swing(hero_p, f, 0)
        place(bro, f, FAR, 0)
        place(shade, f, Vector((1.5, 0, 0)), face(Vector((1, 0, 0))))
        shade_visible = True
        for x, tl in CORRIDOR_TORCHES:
            torch_scale[tl] = 0.0 if x < 12 else 0.45
        aim(cams[2], f, (19.6, 0.9, 1.9), (2 + 4 * u, 0, 1.3), shake=0.006 + 0.01 * u)
    elif i == 3:    # running up the stairs, the bottom torches die
        kh = 17 - 14 * u
        ph, th = stair_walk(kh)
        place(hero, f, ph, face(-th))
        swing(hero_p, f, 0.9)
        place(bro, f, FAR, 0)
        place(shade, f, FAR, 0)
        for k, tl in STAIR_TORCHES:
            if k >= 22:
                torch_scale[tl] = max(0.0, 1 - u * 2.2)
        pc4, _ = stair(kh - 4.5)
        aim(cams[3], f, (pc4.x, pc4.y, pc4.z + 1.7), (ph.x, ph.y, ph.z + 1.1), shake=0.008)
    else:           # the bottom: eyes open, push in
        place(hero, f, FAR, 0)
        place(bro, f, FAR, 0)
        place(shade, f, FAR, 0)
        for k, tl in STAIR_TORCHES:
            torch_scale[tl] = 0.0 if k >= 22 else 0.3
        eye_glow = 0.0 if u < 0.3 else min(1.0, (u - 0.3) / 0.15) * 12
        pc, _ = stair(30 + 4 * u)
        aim(cams[4], f, (pc.x, pc.y, pc.z + 1.6), (pb.x, pb.y, pb.z + 0.9))
    # torch flicker
    if f % 2 == 0 or f == scene.frame_start:
        for tl, sc in torch_scale.items():
            tl.data.energy = 260 * sc * random.uniform(0.75, 1.15)
            tl.data.keyframe_insert("energy", frame=f)
    shade.hide_render = not shade_visible
    for o in shade.children_recursive:
        o.hide_render = not shade_visible
        o.keyframe_insert("hide_render", frame=f)
    shade.keyframe_insert("hide_render", frame=f)
    for ci, t_obj in caption_objs:
        t_obj.hide_render = ci != i
        t_obj.keyframe_insert("hide_render", frame=f)
    EYE.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].default_value = eye_glow
    EYE.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"].keyframe_insert("default_value", frame=f)

# constant interpolation so nothing slides across a cut
for a in bpy.data.actions:
    for fc in getattr(a, "fcurves", []):
        for kp in fc.keyframe_points:
            kp.interpolation = "CONSTANT" if fc.data_path in ("hide_render",) else kp.interpolation

# ------------------------------------------------------------------ sound
se = scene.sequence_editor_create()
strips = se.strips if hasattr(se, "strips") else se.sequences
for i, s in enumerate(shots):
    strips.new_sound(f"line{i + 1}", os.path.join(FOLDER, f"line{i + 1}.wav"), 1 + (i % 2), s["audio"])

# ------------------------------------------------------------------ world and render
world = bpy.data.worlds.new("dark")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.004, 0.005, 0.01, 1)
scene.world = world
scene.view_settings.view_transform = "Standard"     # AgX washes the red eyes out to white
for engine in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"):
    try:
        scene.render.engine = engine
        break
    except TypeError:
        pass
try:
    scene.eevee.taa_render_samples = 8 if PREVIEW else 16
except AttributeError:
    pass
r = scene.render
r.resolution_x, r.resolution_y, r.resolution_percentage = 720, 1280, 50 if PREVIEW else 100
r.fps = FPS
try:
    r.image_settings.media_type = "VIDEO"
except (AttributeError, TypeError):
    pass
r.image_settings.file_format = "FFMPEG"
r.ffmpeg.format, r.ffmpeg.codec = "MPEG4", "H264"
r.ffmpeg.constant_rate_factor = "HIGH"
r.ffmpeg.audio_codec, r.ffmpeg.audio_bitrate = "AAC", 192
r.filepath = os.path.join(FOLDER, "preview.mp4" if PREVIEW else "short.mp4")
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(FOLDER, "short.blend"))
print(f"SHOTS {[(s['start'], s['end']) for s in shots]} FRAMES {scene.frame_end}")
if "--stills" in args:          # one picture from the middle of each shot, to check the look
    r.image_settings.media_type = "IMAGE" if hasattr(r.image_settings, "media_type") else None
    r.image_settings.file_format = "PNG"
    r.resolution_percentage = 50
    for i, s in enumerate(shots):
        scene.frame_set((s["start"] + s["end"]) // 2 + (12 if i == 4 else 0))
        r.filepath = os.path.join(FOLDER, f"still{i + 1}.png")
        bpy.ops.render.render(write_still=True)
    sys.exit(0)
bpy.ops.render.render(animation=True)
print("RENDERED", r.filepath)
