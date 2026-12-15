"""Stage 2 of 3 (the Animator agent): rig every character, animate it so it looks alive, and give it a
2D face that changes with what it is doing or feeling. Then check the result.

    blender -b <folder>/scene.blend --python-exit-code 1 -P shorts/animate.py -- <folder>

Per character: an armature (hips, spine, head, arms, legs) with the body parts bone-parented to it;
walk and run cycles worked out from how fast the blocking moves them; idle breathing, sway, weight
shift and look-arounds; heads that look at whoever matters in the shot; talk gestures and nods;
mood postures (scared hunch and tremble, sad slump, happy bounce, shocked recoil, angry lean,
determined chest-up). On each head: brows, eye whites, pupils, blinking lids, a half-lid, and six
mouths (flat, smile, frown, open, o, grit) switched to fit the mood, with lip flap while talking.

Liveliness check, written to animation_report.json: every character on screen must move in every
shot, blink in any shot over 3 seconds, and show the face its mood asks for. Exit 1 if not, so
the pipeline does not render a dead-looking video. Saves animated.blend.
"""
import bpy, json, math, os, random, sys, zlib
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shots as S  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FOLDER = os.path.abspath(args[0])
T = json.load(open(os.path.join(FOLDER, "timing.json"), encoding="utf-8"))
FPS, SHOTS_T = T["fps"], T["shots"]
scene = bpy.context.scene
bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
rng = random.Random(7)

CHARS = [c for c in S.CHARACTERS if bpy.data.objects.get(f"{c}.torso")]
DEFAULT_MOOD = {"v1": "happy", "v2": "neutral", "v3": "happy", "v4": "neutral", "shade": "angry"}

# what each expression looks like: brow tilt (+ = inner ends down), brow lift, mouth, half-lid, pupil size
FACES = {
    "neutral": (0.0, 0.0, "flat", False, 1.0),
    "happy": (-0.12, 0.02, "smile", False, 1.0),
    "sad": (-0.38, 0.01, "frown", True, 1.0),
    "scared": (-0.32, 0.05, "open", False, 0.65),
    "shocked": (0.0, 0.07, "o", False, 0.6),
    "angry": (0.42, -0.025, "grit", True, 1.0),
    "determined": (0.22, -0.012, "flat", True, 1.0),
}
# body posture per mood: spine lean, head pitch, arm raise, bounce, tremble
POSTURE = {
    "neutral": (0.0, 0.0, 0.0, 0.0, 0.0),
    "happy": (-0.03, -0.08, 0.08, 0.035, 0.0),
    "sad": (0.12, 0.22, 0.0, 0.0, 0.0),
    "scared": (0.18, 0.12, 0.25, 0.0, 0.018),
    "shocked": (-0.12, -0.18, 0.45, 0.0, 0.006),
    "angry": (0.12, 0.05, 0.15, 0.0, 0.004),
    "determined": (-0.06, -0.03, 0.05, 0.0, 0.0),
}


def mat(name, color, emit=0.0):
    m = bpy.data.materials.get(name)
    if m:
        return m
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    p = m.node_tree.nodes["Principled BSDF"]
    p.inputs["Base Color"].default_value = (*color, 1)
    p.inputs["Roughness"].default_value = 0.6
    if emit:
        p.inputs["Emission Color"].default_value = (*color, 1)
        p.inputs["Emission Strength"].default_value = emit
    return m


INK = mat("face.ink", (0.015, 0.012, 0.012))
EYEW = mat("face.white", (0.92, 0.92, 0.9))
MOUTH = mat("face.mouth", (0.22, 0.03, 0.04))
TEETH = mat("face.teeth", (0.95, 0.93, 0.88))
GLOW = mat("face.glow", (1.0, 0.08, 0.03), emit=12)


def box(name, center, size, material):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    o = bpy.context.object
    o.name, o.scale = name, size
    o.data.materials.append(material)
    return o


# ---------------------------------------------------------------- 2D faces
FY = -0.318                                   # just in front of the head's front face (head spans y ±0.31)


def build_face(ch):
    skin = bpy.data.objects[f"{ch}.head"].active_material
    f = {"mouths": {}}
    if ch == "shade":                         # no face: two burning slits
        for s in (-1, 1):
            box(f"{ch}.face.slit{s}", (s * 0.13, FY, 1.98), (0.16, 0.01, 0.045), GLOW)
        return f
    for s, side in ((-1, "L"), (1, "R")):
        box(f"{ch}.face.white{side}", (s * 0.14, FY, 1.97), (0.15, 0.008, 0.14), EYEW)
        f["pupil" + side] = box(f"{ch}.face.pupil{side}", (s * 0.14, FY - 0.004, 1.965), (0.07, 0.008, 0.085), INK)
        f["lid" + side] = box(f"{ch}.face.lid{side}", (s * 0.14, FY - 0.008, 1.97), (0.17, 0.008, 0.16), skin)
        f["half" + side] = box(f"{ch}.face.half{side}", (s * 0.14, FY - 0.007, 2.01), (0.17, 0.008, 0.07), skin)
        f["brow" + side] = box(f"{ch}.face.brow{side}", (s * 0.14, FY - 0.006, 2.09), (0.17, 0.008, 0.035), INK)
    z = 1.77
    shapes = {
        "flat": [((0, z), (0.18, 0.03), INK)],
        "smile": [((0, z - 0.012), (0.14, 0.03), INK), ((-0.085, z + 0.012), (0.04, 0.03), INK), ((0.085, z + 0.012), (0.04, 0.03), INK)],
        "frown": [((0, z + 0.012), (0.14, 0.03), INK), ((-0.085, z - 0.014), (0.04, 0.03), INK), ((0.085, z - 0.014), (0.04, 0.03), INK)],
        "open": [((0, z - 0.02), (0.16, 0.11), MOUTH), ((0, z + 0.025), (0.13, 0.025), TEETH)],
        "o": [((0, z - 0.01), (0.08, 0.09), MOUTH)],
        "grit": [((0, z), (0.2, 0.06), TEETH), ((0, z), (0.2, 0.012), INK)],
    }
    for name, parts in shapes.items():
        f["mouths"][name] = [box(f"{ch}.face.mouth.{name}{k}", (x, FY - 0.002 * k, zz), (w, 0.008, h), m)
                             for k, ((x, zz), (w, h), m) in enumerate(parts)]
    return f


# ---------------------------------------------------------------- rigs
BONES = {  # name: (head, tail, parent)
    "hips": ((0, 0, 0.8), (0, 0, 0.95), None),
    "spine": ((0, 0, 0.85), (0, 0, 1.6), "hips"),
    "head": ((0, 0, 1.6), (0, 0, 2.25), "spine"),
    "arm.L": ((-0.58, 0, 1.56), (-0.58, 0, 0.84), "spine"),
    "arm.R": ((0.58, 0, 1.56), (0.58, 0, 0.84), "spine"),
    "leg.L": ((-0.2, 0, 0.8), (-0.2, 0, 0.03), "hips"),
    "leg.R": ((0.2, 0, 0.8), (0.2, 0, 0.03), "hips"),
}
PART_BONE = {"torso": "spine", "head": "head", "hair": "head", "hairback": "head", "face": "head",
             "armL": "arm.L", "armR": "arm.R", "legL": "leg.L", "legR": "leg.R"}


def rig(ch):
    data = bpy.data.armatures.new(f"{ch}.rig")
    arm = bpy.data.objects.new(f"{ch}.rig", data)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    for name, (h, t, parent) in BONES.items():
        eb = data.edit_bones.new(name)
        eb.head, eb.tail, eb.roll = h, t, 0.0
        if parent:
            eb.parent = data.edit_bones[parent]
    bpy.ops.object.mode_set(mode="OBJECT")
    for pb in arm.pose.bones:
        pb.rotation_mode = "XYZ"
    for o in [o for o in bpy.data.objects if o.name.startswith(ch + ".") and o.type == "MESH"]:
        if not o.name.startswith(ch + ".face"):        # faces are built at the origin already
            o.location -= S.FAR                       # build_scene parked the body far away
        key = o.name.split(".")[1]
        bone = data.bones[PART_BONE.get(key, "spine")]
        o.parent, o.parent_type, o.parent_bone = arm, "BONE", bone.name
        o.matrix_parent_inverse = (arm.matrix_world @ bone.matrix_local @ Matrix.Translation((0, bone.length, 0))).inverted()
    if ch == "shade":
        arm.scale = (1.2, 1.2, 1.3)
    return arm


def probe(arm, bone, axis, point):
    """Where a rest-space point on this bone goes when the bone turns +0.3 rad about a local axis."""
    pb = arm.pose.bones[bone]
    local = pb.bone.matrix_local.inverted() @ Vector(point)
    pb.rotation_euler[axis] = 0.3
    bpy.context.view_layer.update()
    moved = pb.matrix @ local
    pb.rotation_euler[axis] = 0.0
    bpy.context.view_layer.update()
    return moved - Vector(point)


def calibrate(arm):
    """Signs so +1 always means: forward swing / lean forward / arm out / face turns toward +X."""
    c = {}
    for b in ("leg.L", "leg.R", "arm.L", "arm.R"):
        c[b + ".fwd"] = 1 if probe(arm, b, 0, BONES[b][1]).y < 0 else -1
    c["arm.L.out"] = 1 if probe(arm, "arm.L", 2, BONES["arm.L"][1]).x < 0 else -1
    c["arm.R.out"] = 1 if probe(arm, "arm.R", 2, BONES["arm.R"][1]).x > 0 else -1
    for b in ("spine", "head"):
        c[b + ".fwd"] = 1 if probe(arm, b, 0, BONES[b][1]).y < 0 else -1
    c["head.yaw"] = 1 if probe(arm, "head", 1, (0, -0.3, 1.95)).x > 0 else -1
    return c


# ---------------------------------------------------------------- motion helpers
def wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def noise(seed, t):
    """Smooth value noise in -1..1."""
    i, f = math.floor(t), t - math.floor(t)
    a = random.Random(seed * 9973 + i).uniform(-1, 1)
    b = random.Random(seed * 9973 + i + 1).uniform(-1, 1)
    return a + (b - a) * smooth(f)


def look_target(ch, kind, bl):
    if kind == "talk":
        other = "brother" if ch == "hero" else "hero"
        if other in bl:
            return S.head(bl[other][0])
    if kind == "square":
        return S.CHAMBER + Vector((0, 0, 2.4)) if ch.startswith("v") else S.CHAMBER + Vector((0, 0, 2.6))
    if kind == "gate":
        return S.GATE + Vector((0, 8.0, 4.0))
    if kind == "dark" and ch != "shade" and "shade" in bl:
        return S.head(bl["shade"][0])
    if kind == "dark" and ch == "shade" and "hero" in bl:
        return S.head(bl["hero"][0])
    if kind == "closeup":
        return None                                    # looks around, then at camera-left
    return None


# ---------------------------------------------------------------- build rigs and faces
rigs, faces, cal = {}, {}, {}
for ch in CHARS:
    faces[ch] = build_face(ch)
    rigs[ch] = rig(ch)
    cal[ch] = calibrate(rigs[ch])

report = {"shots": [], "problems": []}


def key_face(ch, f, mood, frame):
    fc = faces[ch]
    if "browL" not in fc:
        return
    tilt, lift, mouth, half, pup = FACES[mood]
    for side, s in (("L", 1), ("R", -1)):
        b = fc["brow" + side]
        b.rotation_euler.y = s * tilt
        b.location.z = 2.09 + lift
        b.keyframe_insert("rotation_euler", index=1, frame=frame)
        b.keyframe_insert("location", index=2, frame=frame)
        h = fc["half" + side]
        h.hide_render = not half
        h.keyframe_insert("hide_render", frame=frame)
        p = fc["pupil" + side]
        p.scale = (0.07 * pup, 0.008, 0.085 * pup)
        p.keyframe_insert("scale", frame=frame)
    set_mouth(ch, mouth, frame)


def set_mouth(ch, mouth, frame):
    for name, objs in faces[ch]["mouths"].items():
        for o in objs:
            o.hide_render = name != mouth
            o.keyframe_insert("hide_render", frame=frame)


def set_lids(ch, closed, frame):
    for side in ("L", "R"):
        lid = faces[ch].get("lid" + side)
        if lid:
            lid.hide_render = not closed
            lid.keyframe_insert("hide_render", frame=frame)


def park(ch, frame):
    a = rigs[ch]
    a.location = S.FAR
    a.keyframe_insert("location", frame=frame)


# start: everyone parked with eyes open
for ch in CHARS:
    park(ch, 0)
    if "lidL" in faces[ch]:
        set_lids(ch, False, 0)

for sh in SHOTS_T:
    kind, w, a, b = sh["shot"], sh["with"], sh["start"], sh["end"]
    mood_of = lambda ch: sh["mood"].get(ch, DEFAULT_MOOD.get(ch, "neutral"))  # noqa: E731
    on = set(S.blocking(kind, 0.5, w))
    speaking = sh.get("speaking", kind in ("talk", "closeup"))
    for ch in CHARS:
        if ch not in on:
            park(ch, a)
            park(ch, b - 1)
            continue
        arm, c, mood = rigs[ch], cal[ch], mood_of(ch)
        lean, hpitch, raise_, bounce, trem = POSTURE[mood]
        seed = zlib.crc32(f"{ch}{sh['i']}".encode()) % 10000
        key_face(ch, None, mood, a)
        key_face(ch, None, mood, b - 1)
        # blinks every 2-5 s (more when scared), never for the shade
        if "lidL" in faces[ch]:
            set_lids(ch, False, a)
            t = a + rng.randint(8, 30)
            while t < b - 4:
                set_lids(ch, True, t)
                set_lids(ch, False, t + 3)
                t += int(FPS * rng.uniform(1.2, 2.5) if mood == "scared" else FPS * rng.uniform(2.0, 4.5))
        # lip flap while the line is spoken (talk and close-up shots)
        if ch == "hero" and speaking and faces[ch]["mouths"]:
            base = FACES[mood][2]
            t, k = sh["audio"], 0
            while t < sh["speech_end"]:
                set_mouth(ch, ("open", "o", base)[k % 3] if rng.random() > 0.15 else base, t)
                t += rng.randint(3, 5)
                k += 1
            set_mouth(ch, base, max(t, sh["speech_end"]))
        # look-around saccades
        sacc, t = [], a
        while t < b:
            sacc.append((t, rng.uniform(-0.55, 0.55), rng.uniform(-0.1, 0.12)))
            t += int(FPS * rng.uniform(1.0, 2.6))
        prev, phase = None, 0.0
        for f in range(a, b):
            u = (f - a) / max(1, b - a)
            bl = S.blocking(kind, u, w)
            loc, yaw, _spd = bl[ch]
            v = 0.0 if prev is None else (loc - prev).length * FPS
            prev = loc.copy()
            run = v > 3.0
            stride = 1.9 if run else 1.25
            phase += v / FPS / stride * 2 * math.pi
            amp = min(1.0, v / (4.5 if run else 1.4))
            tt = f / FPS
            breath = math.sin(tt * 2 * math.pi / 3.4 + seed)
            sw = math.sin(phase)
            # root: position, facing, bob, weight shift
            bob = abs(math.sin(phase)) * (0.09 if run else 0.05) * amp
            hop = abs(math.sin(tt * 2 * math.pi * 1.6)) * bounce
            shift = noise(seed, tt * 0.35) * 0.04 * (1 - amp)
            off = Vector((math.cos(yaw), math.sin(yaw), 0)) * shift
            arm.location = loc + off + Vector((0, 0, bob + hop))
            arm.rotation_euler = (0, 0, yaw + noise(seed + 3, tt * 0.3) * 0.05 * (1 - amp))
            arm.keyframe_insert("location", frame=f)
            arm.keyframe_insert("rotation_euler", frame=f)
            P = arm.pose.bones
            tr = (noise(seed + 5, tt * 14) * trem) if trem else 0.0
            # legs and arms: walk/run cycle, idle hang
            P["leg.L"].rotation_euler.x = c["leg.L.fwd"] * sw * (0.75 if run else 0.5) * amp
            P["leg.R"].rotation_euler.x = -c["leg.R.fwd"] * sw * (0.75 if run else 0.5) * amp
            gest = 0.0
            if speaking and ch == "hero" and sh["audio"] <= f < sh["speech_end"]:
                gest = max(0.0, math.sin((f - sh["audio"]) / FPS * 2.2)) * 0.9
            idle_arm = 0.04 * breath
            P["arm.L"].rotation_euler.x = c["arm.L.fwd"] * (-sw * (0.8 if run else 0.45) * amp + idle_arm + (0.5 if mood == "scared" else 0))
            P["arm.R"].rotation_euler.x = c["arm.R.fwd"] * (sw * (0.8 if run else 0.45) * amp + idle_arm + gest + (0.5 if mood == "scared" else 0))
            P["arm.L"].rotation_euler.z = c["arm.L.out"] * (0.06 + raise_ + 0.03 * breath + tr)
            P["arm.R"].rotation_euler.z = c["arm.R.out"] * (0.06 + raise_ + 0.03 * breath - tr)
            if ch == "shade":
                reach = 0.6 + 0.25 * math.sin(tt * 1.3)
                P["arm.L"].rotation_euler.x = c["arm.L.fwd"] * reach
                P["arm.R"].rotation_euler.x = c["arm.R.fwd"] * (reach + 0.15 * math.sin(tt * 1.7))
            # spine: breathing, mood lean, run lean, twist with the stride
            P["spine"].rotation_euler.x = c["spine.fwd"] * (lean + 0.025 * breath + (0.22 if run else 0.06) * amp + tr)
            P["spine"].rotation_euler.y = 0.08 * sw * amp + noise(seed + 9, tt * 0.4) * 0.04
            P["hips"].rotation_euler.y = -0.05 * sw * amp
            P["hips"].rotation_euler.x = 0.0
            # head: look at the target or around, nod when listening, mood pitch
            tgt = look_target(ch, kind, bl)
            sy, sp = 0.0, 0.0
            for (t0, yy, pp) in sacc:
                if f >= t0:
                    k = smooth((f - t0) / 5)
                    sy, sp = sy + (yy - sy) * k, sp + (pp - sp) * k
            if tgt is not None:
                d = tgt - S.head(loc)
                want = wrap(S.yaw_to(d) - yaw)
                hy = max(-1.0, min(1.0, want)) + sy * 0.25
                hp = max(-0.25, min(0.25, -math.atan2(d.z, max(0.1, d.xy.length)) * 0.6))
            else:
                hy, hp = sy, sp
            nod = 0.0
            if kind == "talk" and ch == "brother":
                nod = max(0.0, math.sin(tt * 2 * math.pi / 2.2)) ** 6 * 0.18
            P["head"].rotation_euler.y = c["head.yaw"] * hy
            P["head"].rotation_euler.x = c["head.fwd"] * (hpitch + hp + nod - 0.02 * breath + tr * 1.5)
            for bn in ("hips", "spine", "head", "arm.L", "arm.R", "leg.L", "leg.R"):
                P[bn].keyframe_insert("rotation_euler", frame=f)
            # pupils follow the look
            for side, s in (("L", -1), ("R", 1)):
                p = faces[ch].get("pupil" + side)
                if p:
                    p.location.x = s * 0.14 + max(-0.035, min(0.035, -hy * 0.05)) * c["head.yaw"]
                    p.location.z = 1.965 + max(-0.02, min(0.02, -hp * 0.05))
                    p.keyframe_insert("location", index=0, frame=f)
                    p.keyframe_insert("location", index=2, frame=f)

# ---------------------------------------------------------------- liveliness check
bpy.context.view_layer.update()
for sh in SHOTS_T:
    kind, w, a, b = sh["shot"], sh["with"], sh["start"], sh["end"]
    on = [c for c in CHARS if c in S.blocking(kind, 0.5, w)]
    entry = {"line": sh["i"] + 1, "shot": kind, "seconds": round((b - a) / FPS, 1), "characters": {}}
    for ch in on:
        arm = rigs[ch]
        pts, blinks, closed_before = [], 0, False
        for f in range(a, b, 2):
            scene.frame_set(f)
            mw = arm.matrix_world
            pts.append([mw @ arm.pose.bones[bn].tail for bn in ("head", "arm.L", "arm.R")])
            lid = faces[ch].get("lidL")
            if lid:
                closed = not lid.hide_render
                blinks += closed and not closed_before
                closed_before = closed
        if ch == "shade":
            blinks = -1
        span = max(max((p[k] - pts[0][k]).length for p in pts) for k in range(3))
        mood = sh["mood"].get(ch, DEFAULT_MOOD.get(ch, "neutral"))
        scene.frame_set((a + b) // 2 if not sh.get("speaking", kind in ("talk", "closeup")) or ch != "hero" else b - 1)
        shown = next((n for n, objs in faces[ch]["mouths"].items() if not objs[0].hide_render), None)
        expected = FACES[mood][2] if faces[ch]["mouths"] else None
        e = {"mood": mood, "moves_m": round(span, 3), "blinks": blinks, "mouth": shown}
        if span < 0.015:
            report["problems"].append(f"line {sh['i'] + 1} ({kind}): {ch} is static (moves {span:.3f} m)")
        if blinks == 0 and (b - a) > 3 * FPS:
            report["problems"].append(f"line {sh['i'] + 1} ({kind}): {ch} never blinks in {(b - a) / FPS:.1f}s")
        if expected and shown != expected:
            report["problems"].append(f"line {sh['i'] + 1} ({kind}): {ch} should look {mood} ({expected} mouth) but shows {shown}")
        if mood not in FACES:
            report["problems"].append(f"line {sh['i'] + 1}: no face for mood '{mood}'")
        entry["characters"][ch] = e
    report["shots"].append(entry)

report["ok"] = not report["problems"]
json.dump(report, open(os.path.join(FOLDER, "animation_report.json"), "w", encoding="utf-8"), indent=1)
bpy.ops.wm.save_as_mainfile(filepath=os.path.join(FOLDER, "animated.blend"))
for p in report["problems"]:
    print("PROBLEM", p)
print(f"ANIMATED {len(CHARS)} characters, {len(SHOTS_T)} shots, {'all lively' if report['ok'] else str(len(report['problems'])) + ' problems'}")
if not report["ok"]:
    sys.exit(1)
