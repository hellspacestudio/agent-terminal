"""Stage 1 of 3 (Producer): build the set, cameras, caption timing and sound for a Short. No character motion.

    blender -b --python-exit-code 1 -P shorts/build_scene.py -- <video folder> [--preview]

Reads <folder>/story.json (lines with text, shot, with, mood; see shots.py) and the narration
(<folder>/voice/lineN.mp3 from ElevenLabs, else <folder>/lineN.wav). Measures each line, cuts one
shot per line, lays narration, sound effects, ambience and music from shorts/sfx/, times word-by-word
captions, and saves scene.blend plus timing.json for the Animator and render.py.
Characters are built in their rest pose (facing -Y) as <name>.<part> meshes; animate.py rigs them.
"""
import bpy, json, math, os, random, sys
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shots as S  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FOLDER = os.path.abspath(args[0])
PREVIEW = "--preview" in args
FPS = 24
SFX = os.path.join(HERE, "sfx")
FONT = r"C:\Windows\Fonts\ariblk.ttf"
random.seed(11)

story = json.load(open(os.path.join(FOLDER, "story.json"), encoding="utf-8-sig"))
problems = S.validate(story)
if problems:
    raise SystemExit("story.json does not fit the shot library: " + "; ".join(problems))
LINES = story["lines"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.fps = FPS
prefs = bpy.context.preferences.edit


def interp(kind):
    prefs.keyframe_new_interpolation_type = kind


# ---------------------------------------------------------------- materials
def principled(name, color, rough=0.85, emit=0.0, emit_color=None, metal=0.0):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = rough
    p.inputs["Metallic"].default_value = metal
    p.inputs["Emission Color"].default_value = (*(emit_color or color), 1)
    p.inputs["Emission Strength"].default_value = emit
    return m


def stone(name, axes, base=(0.16, 0.14, 0.12), scale=0.9):
    """Brick-and-mortar stone from world position, so big boxes look like laid blocks."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    N, L = nt.nodes, nt.links
    p = N["Principled BSDF"]
    p.inputs["Roughness"].default_value = 0.92
    geo = N.new("ShaderNodeNewGeometry")
    sep = N.new("ShaderNodeSeparateXYZ")
    comb = N.new("ShaderNodeCombineXYZ")
    L.new(geo.outputs["Position"], sep.inputs[0])
    L.new(sep.outputs[axes[0]], comb.inputs[0])
    L.new(sep.outputs[axes[1]], comb.inputs[1])
    brick = N.new("ShaderNodeTexBrick")
    brick.inputs["Scale"].default_value = scale
    brick.inputs["Mortar Size"].default_value = 0.035
    brick.inputs["Color1"].default_value = (*base, 1)
    brick.inputs["Color2"].default_value = (base[0] * 0.7, base[1] * 0.7, base[2] * 0.72, 1)
    brick.inputs["Mortar"].default_value = (0.03, 0.028, 0.025, 1)
    L.new(comb.outputs[0], brick.inputs["Vector"])
    noise = N.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 3.0
    L.new(geo.outputs["Position"], noise.inputs["Vector"])
    mix = N.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 0.55
    L.new(brick.outputs["Color"], mix.inputs[6])
    L.new(noise.outputs["Color"], mix.inputs[7])
    L.new(mix.outputs[2], p.inputs["Base Color"])
    bump = N.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.6
    L.new(brick.outputs["Fac"], bump.inputs["Height"])
    L.new(bump.outputs["Normal"], p.inputs["Normal"])
    return m


FLOOR = stone("floor", ("X", "Y"), (0.13, 0.12, 0.11), 0.7)
WALL_X = stone("wallx", ("X", "Z"))           # walls along x (normal ±y)
WALL_Y = stone("wally", ("Y", "Z"))           # walls along y (normal ±x)
WOOD = principled("wood", (0.16, 0.08, 0.03))
FLAME = principled("flame", (1.0, 0.5, 0.1), emit=30, emit_color=(1.0, 0.45, 0.08))
CRYSTAL = principled("crystal", (0.2, 0.8, 1.0), rough=0.1, emit=12, emit_color=(0.25, 0.85, 1.0))
GATE_MET = principled("gate", (0.12, 0.1, 0.09), rough=0.45, metal=0.8)
CRACK = principled("crack", (1.0, 0.2, 0.05), emit=18, emit_color=(1.0, 0.18, 0.04))
BANNER = principled("banner", (0.45, 0.05, 0.06), rough=0.95)
EYE = principled("eyes", (1.0, 0.05, 0.02), emit=0.0, emit_color=(1.0, 0.04, 0.02))


def box(name, center, size, material, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center, rotation=rot)
    o = bpy.context.object
    o.name, o.scale = name, size
    o.data.materials.append(material)
    return o


lamp_keys = {}                                  # ('corridor', x) / ('stair', k) -> light


def torch(key, loc, facing):
    box("torch", loc, (0.12, 0.12, 0.55), WOOD)
    box("flame", (loc[0], loc[1], loc[2] + 0.38), (0.2, 0.2, 0.24), FLAME)
    bpy.ops.object.light_add(type="POINT", location=(loc[0] + facing[0] * 0.6, loc[1] + facing[1] * 0.6, loc[2] + 0.45))
    li = bpy.context.object
    li.data.color, li.data.energy, li.data.shadow_soft_size = (1, 0.55, 0.22), 320, 0.25
    lamp_keys[key] = li


# ---------------------------------------------------------------- corridor
c = S.CORRIDOR
L_ = c["x1"] - c["x0"]
box("corr.floor", ((c["x0"] + c["x1"]) / 2, 0, -0.25), (L_ + 2, 2 * c["half"] + 2, 0.5), FLOOR)
box("corr.ceil", ((c["x0"] + c["x1"]) / 2, 0, c["h"] + 0.25), (L_ + 2, 2 * c["half"] + 2, 0.5), FLOOR)
for side in (-1, 1):
    box("corr.wall", ((c["x0"] + c["x1"]) / 2, side * (c["half"] + 0.25), c["h"] / 2), (L_ + 2, 0.5, c["h"]), WALL_X)
box("corr.end", (c["x0"] - 0.75, 0, c["h"] / 2), (0.5, 2 * c["half"], c["h"]), WALL_Y)
box("corr.far", (c["x1"] + 0.75, 0, c["h"] / 2), (0.5, 2 * c["half"], c["h"]), WALL_Y)
for x in range(2, 30, 6):                       # pillars and ribs give depth
    for side in (-1, 1):
        box("pillar", (x, side * (c["half"] - 0.2), c["h"] / 2), (0.6, 0.5, c["h"]), WALL_X)
    box("rib", (x, 0, c["h"] - 0.2), (0.6, 2 * c["half"], 0.4), WALL_X)
for _ in range(26):                             # rubble
    x, y = random.uniform(1, 29), random.choice((-1, 1)) * random.uniform(1.6, 2.2)
    s = random.uniform(0.12, 0.35)
    box("rubble", (x, y, s / 2), (s, s * 1.2, s), FLOOR, rot=(0, 0, random.uniform(0, 3)))
for x in S.CORRIDOR_TORCH_X:
    side = -1 if (x // 6) % 2 else 1
    torch(("corridor", x), (x + 1.0, side * (c["half"] - 0.05), 2.4), (0, -side))

# ---------------------------------------------------------------- safe-zone chamber
C, H, HH = S.CHAMBER, S.CHAMBER_HALF, S.CHAMBER_H
box("ch.floor", (C.x, C.y, -0.25), (2 * H + 1, 2 * H + 1, 0.5), FLOOR)
box("ch.ceil", (C.x, C.y, HH + 0.25), (2 * H + 1, 2 * H + 1, 0.5), FLOOR)
for s in (-1, 1):
    box("ch.wall", (C.x, C.y + s * (H + 0.25), HH / 2), (2 * H + 1, 0.5, HH), WALL_X)
    box("ch.wall", (C.x + s * (H + 0.25), C.y, HH / 2), (0.5, 2 * H + 1, HH), WALL_Y)
    for t in (-0.5, 0.5):
        box("banner", (C.x + t * H, C.y + s * (H - 0.05), HH * 0.6), (1.4, 0.05, 3.2), BANNER)
box("pedestal", (C.x, C.y, 0.5), (1.4, 1.4, 1.0), WALL_X)
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=0.75, location=(C.x, C.y, 2.4))
cr = bpy.context.object
cr.name, cr.scale = "crystal", (0.8, 0.8, 1.6)
cr.data.materials.append(CRYSTAL)
bpy.ops.object.light_add(type="POINT", location=(C.x, C.y, 2.6))
bpy.context.object.data.color, bpy.context.object.data.energy = (0.3, 0.85, 1.0), 2600
for a in range(0, 360, 90):
    p = C + Vector((math.cos(math.radians(a)) * (H - 1.0), math.sin(math.radians(a)) * (H - 1.0), 0))
    bpy.ops.object.light_add(type="POINT", location=(p.x, p.y, 3.2))
    bpy.context.object.data.color, bpy.context.object.data.energy = (1, 0.55, 0.22), 500

# ---------------------------------------------------------------- boss gate hall
G, GH, GHH = S.GATE, S.GATE_HALF, S.GATE_H
box("gt.floor", (G.x, G.y, -0.25), (2 * GH + 1, 2 * GH + 1, 0.5), FLOOR)
for s in (-1, 1):
    box("gt.wall", (G.x + s * (GH + 0.25), G.y, GHH / 2), (0.5, 2 * GH + 1, GHH), WALL_Y)
    box("gt.pillar", (G.x + s * 4.2, G.y + GH - 0.8, GHH / 2), (1.2, 1.2, GHH), WALL_X)
box("gt.back", (G.x, G.y + GH + 0.25, GHH / 2), (2 * GH + 1, 0.5, GHH), WALL_X)
box("gt.front", (G.x, G.y - GH - 0.25, GHH / 2), (2 * GH + 1, 0.5, GHH), WALL_X)
for s in (-1, 1):
    box("gate.door", (G.x + s * 1.55, G.y + GH - 0.3, 4.0), (3.0, 0.4, 8.0), GATE_MET)
box("gate.crack", (G.x, G.y + GH - 0.52, 4.0), (0.08, 0.05, 7.6), CRACK)
for z in (2.0, 4.0, 6.0):
    box("gate.band", (G.x, G.y + GH - 0.55, z), (6.2, 0.1, 0.25), GATE_MET)
bpy.ops.object.light_add(type="AREA", location=(G.x, G.y + GH - 1.2, 4.0), rotation=(math.radians(90), 0, 0))
gl = bpy.context.object
gl.data.size, gl.data.color, gl.data.energy = 3.0, (1.0, 0.25, 0.06), 1500
for s in (-1, 1):
    torch(("gate", s), (G.x + s * 5.5, G.y + GH - 0.05, 3.0), (0, -1))

# ---------------------------------------------------------------- spiral stairs
for k in range(0, 40):
    p, a = S.stair(k)
    box("step", (p.x, p.y, p.z - 0.12), (1.7, 0.85, 0.25), WALL_X, rot=(0, 0, a))
bpy.ops.mesh.primitive_cylinder_add(radius=0.7, depth=18, location=(S.SC.x, S.SC.y, S.TOP - 9.6))
bpy.context.object.data.materials.append(WALL_Y)
bpy.ops.mesh.primitive_cylinder_add(radius=3.6, depth=18, location=(S.SC.x, S.SC.y, S.TOP - 8), vertices=32, end_fill_type="NOTHING")
bpy.context.object.data.materials.append(WALL_X)
for k in S.STAIR_TORCH_K:
    p, a = S.stair(k)
    w = Vector((math.cos(a), math.sin(a), 0)) * 3.4
    torch(("stair", k), (S.SC.x + w.x, S.SC.y + w.y, p.z + 1.6), (-math.cos(a), -math.sin(a)))
pb, ab = S.stair(38)
for off in (-0.28, 0.28):
    d = Vector((-math.sin(ab), math.cos(ab), 0))
    box("eye", (pb.x + d.x * off, pb.y + d.y * off, pb.z + 0.9), (0.2, 0.08, 0.09), EYE, rot=(0, 0, ab + math.pi / 2))

# ---------------------------------------------------------------- characters (rest pose, facing -Y)
LOOKS = {
    "hero": ((0.08, 0.5, 0.55), (0.12, 0.13, 0.22), (0.95, 0.76, 0.5), (0.25, 0.14, 0.06)),
    "brother": ((0.75, 0.15, 0.1), (0.22, 0.2, 0.15), (0.92, 0.72, 0.46), (0.08, 0.06, 0.05)),
    "v1": ((0.55, 0.45, 0.15), (0.3, 0.22, 0.12), (0.8, 0.6, 0.4), (0.5, 0.5, 0.5)),
    "v2": ((0.25, 0.3, 0.6), (0.15, 0.15, 0.18), (0.6, 0.42, 0.28), (0.1, 0.08, 0.06)),
    "v3": ((0.35, 0.5, 0.25), (0.25, 0.18, 0.1), (0.95, 0.8, 0.6), (0.7, 0.45, 0.15)),
    "v4": ((0.5, 0.2, 0.45), (0.12, 0.12, 0.12), (0.75, 0.55, 0.35), (0.2, 0.12, 0.05)),
    "shade": ((0.01, 0.01, 0.012), (0.01, 0.01, 0.012), (0.01, 0.01, 0.012), None),
}
PARTS = {   # name: (center, size) in the rest pose; joints are worked out from these by the Animator
    "legL": ((-0.2, 0, 0.4), (0.38, 0.4, 0.8)), "legR": ((0.2, 0, 0.4), (0.38, 0.4, 0.8)),
    "torso": ((0, 0, 1.2), (0.8, 0.42, 0.8)),
    "armL": ((-0.58, 0, 1.2), (0.34, 0.36, 0.78)), "armR": ((0.58, 0, 1.2), (0.34, 0.36, 0.78)),
    "head": ((0, 0, 1.92), (0.64, 0.62, 0.62)),
}
for ch, (shirt, pants, skin, hair) in LOOKS.items():
    ms = {"shirt": principled(ch + ".shirt", shirt), "pants": principled(ch + ".pants", pants),
          "skin": principled(ch + ".skin", skin, rough=0.6)}
    for part, (cen, size) in PARTS.items():
        mtl = ms["pants"] if part.startswith("leg") else ms["skin"] if part == "head" else ms["shirt"]
        o = box(f"{ch}.{part}", cen, size, mtl)
        if part in ("head", "torso"):
            bev = o.modifiers.new("round", "BEVEL")
            bev.width, bev.segments = 0.05, 3
    if hair:
        box(f"{ch}.hair", (0, 0.03, 2.25), (0.68, 0.66, 0.14), principled(ch + ".hair", hair, rough=0.8))
        box(f"{ch}.hairback", (0, 0.31, 2.02), (0.68, 0.06, 0.4), bpy.data.materials[ch + ".hair"])
    for o in [o for o in bpy.data.objects if o.name.startswith(ch + ".")]:
        o.location += S.FAR                      # parked off set until the Animator places them

# ---------------------------------------------------------------- timing from the narration
se = scene.sequence_editor_create()
strips = se.strips if hasattr(se, "strips") else se.sequences


def audio_file(i):
    for p in (os.path.join(FOLDER, "voice", f"line{i}.mp3"), os.path.join(FOLDER, "voice", f"line{i}.wav"),
              os.path.join(FOLDER, f"line{i}.wav")):
        if os.path.exists(p):
            return p
    raise SystemExit(f"no narration for line {i}: record it first (voice/line{i}.mp3 or line{i}.wav)")


timing, t = [], 1
for i, ln in enumerate(LINES):
    audio = t + (4 if i == 0 else 3)
    st = strips.new_sound(f"line{i + 1}", audio_file(i + 1), 1, audio)
    dur = st.frame_final_duration
    end = max(audio + dur + (36 if i == len(LINES) - 1 else 5), t + 36)
    timing.append({"i": i, "shot": ln.get("shot", "hall"), "with": ln.get("with", []),
                   "mood": ln.get("mood", {}), "text": ln["text"], "caption": ln.get("caption", ""),
                   "start": t, "audio": audio, "speech_end": audio + dur, "end": end})
    t = end
scene.frame_start, scene.frame_end = 1, timing[-1]["end"] - 1


def sfx(name, frame, channel, volume=1.0, until=None):
    """Lay a sound from shorts/sfx; with until, repeat it to fill [frame, until)."""
    path = next((os.path.join(SFX, name + ext) for ext in (".wav", ".mp3") if os.path.exists(os.path.join(SFX, name + ext))), None)
    if not path:
        return
    f = frame
    while True:
        s = strips.new_sound(f"{name}@{f}", path, channel, f)
        s.volume = volume
        if until is None:
            return
        if f + s.frame_final_duration >= until:
            s.frame_final_end = until
            return
        f += s.frame_final_duration


sfx("ambience_dungeon", 1, 5, 0.45, scene.frame_end)
sfx("music_drone", 1, 6, 0.3, scene.frame_end)
for sh in timing:
    kind, a, b = sh["shot"], sh["start"], sh["end"]
    if sh["i"]:
        sfx("whoosh", max(1, a - 6), 7, 0.35)
    if kind in ("walk", "stairs_down", "square", "gate"):
        sfx("footsteps_walk", a, 8, 0.55, b)
    elif kind == "stairs_run":
        sfx("footsteps_run", a, 8, 0.7, b)
    if kind in ("hall", "walk", "talk", "closeup"):
        sfx("torch_crackle", a, 9, 0.35, b)
    if kind == "dark":
        sfx("heartbeat", a, 9, 0.8, b)
    if kind == "square":
        sfx("crowd_murmur", a, 9, 0.4, b)
    if kind == "gate":
        sfx("gate_rumble", a, 9, 0.7)
    if kind == "eyes":
        sfx("stinger", a + int((b - a) * 0.25), 9, 0.9)

# ---------------------------------------------------------------- cameras, captions, lights
cams = []


def caption_chunks(text, n=3):
    words = text.split()
    return [" ".join(words[k:k + n]) for k in range(0, len(words), n)]


lamp_frames = {}
for sh in timing:
    i, kind, w = sh["i"], sh["shot"], sh["with"]
    data = bpy.data.cameras.new(f"cam{i + 1}")
    cam = bpy.data.objects.new(f"cam{i + 1}", data)
    scene.collection.objects.link(cam)
    m = scene.timeline_markers.new(f"shot{i + 1}", frame=sh["start"])
    m.camera = cam
    cams.append(cam)
    data.dof.use_dof = True
    data.dof.aperture_fstop = 2.0 if kind in ("closeup", "talk") else 4.0
    data.clip_start = 0.05
    for f in range(sh["start"], sh["end"] + 1, 2):
        u = (f - sh["start"]) / max(1, sh["end"] - sh["start"])
        loc, target, lens, shake = S.camera(kind, u, w)
        rot = (target - loc).to_track_quat("-Z", "Y").to_euler()
        if shake:
            rot.x += math.sin(f * 1.7) * shake + random.uniform(-shake, shake) * 0.5
            rot.z += math.cos(f * 1.3) * shake
        cam.location, cam.rotation_euler, data.lens = loc, rot, lens
        bl = S.blocking(kind, u, w)
        focus = S.head(bl["hero"][0]) if "hero" in bl else target
        data.dof.focus_distance = max(0.3, (focus - loc).length)
        cam.keyframe_insert("location", frame=f)
        cam.keyframe_insert("rotation_euler", frame=f)
        data.keyframe_insert("lens", frame=f)
        data.dof.keyframe_insert("focus_distance", frame=f)
        lamp_frames[f] = S.lights(kind, u)
    # captions: a few words at a time over the spoken part of the line; render.py draws them in 2D
    chunks = caption_chunks(sh["text"])
    weights = [len(cw) + 2 for cw in chunks]
    span, at = sh["speech_end"] - sh["audio"], sh["audio"]
    key = sh["caption"].upper()
    sh["captions"] = []
    for cw, wgt in zip(chunks, weights):
        n = max(6, round(span * wgt / sum(weights)))
        hl = bool(key) and any(word.strip(".,!?") in key for word in cw.upper().split() if len(word) > 3)
        sh["captions"].append({"text": cw.upper(), "start": at, "end": min(at + n, sh["end"]), "highlight": hl})
        at += n
    sh["camera"] = cam.name
scene.camera = cams[0]

# torch flicker with the shot's overrides, and the eyes' glow
for f in range(scene.frame_start, scene.frame_end + 2, 2):
    over = lamp_frames.get(f, lamp_frames.get(f - 1, {}))
    for key, li in lamp_keys.items():
        li.data.energy = 320 * over.get(key, 1.0) * random.uniform(0.78, 1.12)
        li.data.keyframe_insert("energy", frame=f)
eye_bsdf = EYE.node_tree.nodes["Principled BSDF"].inputs["Emission Strength"]
for sh in timing:
    for f in range(sh["start"], sh["end"], 2):
        eye_bsdf.default_value = S.eye_glow(sh["shot"], (f - sh["start"]) / max(1, sh["end"] - sh["start"]))
        eye_bsdf.keyframe_insert("default_value", frame=f)

# ---------------------------------------------------------------- world, fog, look
world = bpy.data.worlds.new("dungeon")
world.use_nodes = True
wn = world.node_tree
wn.nodes["Background"].inputs["Color"].default_value = (0.006, 0.007, 0.012, 1)
wn.nodes["Background"].inputs["Strength"].default_value = 1.0
fog = wn.nodes.new("ShaderNodeVolumePrincipled")
fog.inputs["Density"].default_value = 0.035
fog.inputs["Anisotropy"].default_value = 0.35
wn.links.new(fog.outputs[0], wn.nodes["World Output"].inputs["Volume"])
scene.world = world

scene.render.engine = "BLENDER_EEVEE"
ev = scene.eevee
for attr, val in (("taa_render_samples", 8 if PREVIEW else 32), ("use_raytracing", True),
                  ("volumetric_tile_size", "8"), ("volumetric_end", 80.0), ("volumetric_samples", 48),
                  ("use_shadows", True), ("shadow_ray_count", 2), ("use_volumetric_shadows", True)):
    try:
        setattr(ev, attr, val)
    except (AttributeError, TypeError) as exc:
        print(f"note: eevee.{attr} not set ({exc})")
scene.view_settings.view_transform = "AgX"
try:
    scene.view_settings.look = "AgX - Medium High Contrast"
except TypeError:
    pass

# bloom through the compositor (the 5.x compositor is a node group on the scene)
try:
    tree = bpy.data.node_groups.new("finish", "CompositorNodeTree")
    tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    rl = tree.nodes.new("CompositorNodeRLayers")
    glare = tree.nodes.new("CompositorNodeGlare")
    try:
        glare.inputs["Type"].default_value = "Bloom"
    except (KeyError, TypeError):
        glare.glare_type = "BLOOM"
    for name, val in (("Strength", 0.55), ("Size", 0.6), ("Threshold", 0.9)):
        try:
            glare.inputs[name].default_value = val
        except (KeyError, TypeError):
            pass
    out = tree.nodes.new("NodeGroupOutput")
    tree.links.new(rl.outputs["Image"], glare.inputs["Image"])
    tree.links.new(glare.outputs["Image"], out.inputs["Image"])
    scene.compositing_node_group = tree
    scene.render.use_compositing = True
    print("bloom: on")
except Exception as exc:                          # the look still works without it
    print(f"bloom: off ({type(exc).__name__}: {exc})")

r = scene.render
r.resolution_x, r.resolution_y, r.resolution_percentage = 1080, 1920, 50 if PREVIEW else 100
try:
    r.image_settings.media_type = "VIDEO"
except (AttributeError, TypeError):
    pass
r.image_settings.file_format = "FFMPEG"
r.ffmpeg.format, r.ffmpeg.codec = "MPEG4", "H264"
r.ffmpeg.constant_rate_factor = "HIGH"
r.ffmpeg.audio_codec, r.ffmpeg.audio_bitrate = "AAC", 192
r.filepath = os.path.join(FOLDER, "preview.mp4" if PREVIEW else "short.mp4")

json.dump({"fps": FPS, "frame_end": scene.frame_end, "shots": timing},
          open(os.path.join(FOLDER, "timing.json"), "w", encoding="utf-8"), indent=1)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(FOLDER, "scene.blend"))
print(f"SET BUILT {len(timing)} shots, {scene.frame_end} frames ({scene.frame_end / FPS:.1f}s)")
