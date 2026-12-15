"""The shot library shared by build_scene.py (the set) and animate.py (the Animator).

Each narration line in story.json picks a shot:
    {"text": "...", "shot": "talk", "with": ["brother"], "mood": {"hero": "scared", "brother": "happy"}}

A shot says where every character stands or walks (blocking) and where the camera goes, as a
function of u = 0..1 through the shot. Characters face -Y in their rest pose; yaw turns them.
Runs inside Blender (mathutils), with no bpy calls, so both stages agree on every position.
"""
import math

try:
    from mathutils import Vector
except ImportError:            # outside Blender (redo.py) only validate() and the name lists are used
    def Vector(v):
        return tuple(v)

FAR = Vector((-200.0, 0.0, 0.0))          # where characters wait when they are not in a shot

# ---------------------------------------------------------------- the set
CORRIDOR = {"x0": 0.0, "x1": 30.0, "half": 2.5, "h": 5.0}
CHAMBER = Vector((0.0, 40.0, 0.0))        # safe zone: crowd around a glowing crystal
CHAMBER_HALF, CHAMBER_H = 9.0, 9.0
GATE = Vector((40.0, 40.0, 0.0))          # boss gate hall; the gate is on the +y wall
GATE_HALF, GATE_H = 8.0, 10.0
SC, R, TOP, STEP_H, STEP = Vector((60.0, 0.0, 0.0)), 2.2, 10.0, 0.35, math.radians(22)
CORRIDOR_TORCH_X = (3, 9, 15, 21, 27)
STAIR_TORCH_K = (2, 12, 22, 32)

SHOTS = ("hall", "walk", "talk", "square", "stairs_down", "stairs_run", "dark", "gate", "closeup", "eyes")
MOODS = ("neutral", "happy", "sad", "scared", "shocked", "angry", "determined")
CHARACTERS = ("hero", "brother", "v1", "v2", "v3", "v4", "shade")
COMPANIONS = ("brother",)                 # characters a story may bring into a shot with "with"


def stair(k):
    a = k * STEP
    return Vector((SC.x + R * math.cos(a), SC.y + R * math.sin(a), TOP - k * STEP_H)), a


def stair_walk(k):
    p, a = stair(k)
    return p, Vector((-math.sin(a), math.cos(a), 0.0))


def yaw_to(direction):
    """Yaw that turns a character (rest pose faces -Y) to look along direction."""
    return math.atan2(direction.y, direction.x) + math.pi / 2


def ease(u):
    return u * u * (3 - 2 * u)


def lerp(a, b, u):
    return a + (b - a) * u


def head(loc):
    return loc + Vector((0, 0, 1.75))


# ---------------------------------------------------------------- blocking
def blocking(shot, u, with_=()):
    """{character: (location, yaw, speed)} for everyone on screen. speed: 0 still, ~1 walk, ~2 run."""
    b = {}
    bro = "brother" in with_
    e = ease(u)
    if shot == "hall":
        b["hero"] = (Vector((8.0, 0.0, 0.0)), yaw_to(Vector((1, 0, 0))), 0.0)
        if bro:
            b["brother"] = (Vector((6.2, 1.1, 0.0)), yaw_to(Vector((1, -0.3, 0))), 0.0)
    elif shot == "walk":
        x = lerp(22.0, 10.0, u)
        b["hero"] = (Vector((x, -0.5, 0.0)), yaw_to(Vector((-1, 0, 0))), 1.0)
        if bro:
            b["brother"] = (Vector((x + 0.6, 0.9, 0.0)), yaw_to(Vector((-1, 0, 0))), 1.0)
    elif shot == "talk":
        b["hero"] = (Vector((12.0, -0.8, 0.0)), yaw_to(Vector((0.15, 1, 0))), 0.0)
        b["brother"] = (Vector((12.3, 0.9, 0.0)), yaw_to(Vector((-0.15, -1, 0))), 0.0)
    elif shot == "square":
        for i, n in enumerate(("v1", "v2", "v3", "v4")):
            a = math.radians(40 + i * 75)
            p = CHAMBER + Vector((math.cos(a) * 3.2, math.sin(a) * 3.2, 0))
            b[n] = (p, yaw_to(CHAMBER - p), 0.0)
        b["hero"] = (CHAMBER + Vector((-1.5, -6.0 + 1.5 * e, 0)), yaw_to(Vector((0.2, 1, 0))), 0.6 if u < 0.6 else 0.0)
        if bro:
            b["brother"] = (CHAMBER + Vector((0.2, -6.4 + 1.5 * e, 0)), yaw_to(Vector((-0.1, 1, 0))), 0.6 if u < 0.6 else 0.0)
    elif shot == "stairs_down":
        kh = lerp(0.5, 8.0, u)
        ph, th = stair_walk(kh)
        b["hero"] = (ph, yaw_to(th), 1.0)
        if bro:
            pb, tb = stair_walk(kh - 1.7)
            b["brother"] = (pb, yaw_to(tb), 1.0)
    elif shot == "stairs_run":
        ph, th = stair_walk(lerp(17.0, 3.0, u))
        b["hero"] = (ph, yaw_to(-th), 2.0)
    elif shot == "dark":
        b["hero"] = (Vector((17.0, -0.9, 0.0)), yaw_to(Vector((-1, 0.1, 0))), 0.0)
        b["shade"] = (Vector((lerp(2.0, 6.5, u), 0.0, 0.0)), yaw_to(Vector((1, 0, 0))), 0.3)
        if bro:
            b["brother"] = (Vector((16.4, 1.2, 0.0)), yaw_to(Vector((-1, -0.2, 0))), 0.0)
    elif shot == "gate":
        p = GATE + Vector((0, lerp(-3.0, 1.0, e), 0))
        b["hero"] = (p + Vector((-0.8, 0, 0)), yaw_to(Vector((0, 1, 0))), 0.8 if u < 0.7 else 0.0)
        if bro:
            b["brother"] = (p + Vector((0.8, -0.3, 0)), yaw_to(Vector((0, 1, 0))), 0.8 if u < 0.7 else 0.0)
    elif shot == "closeup":
        b["hero"] = (Vector((10.0, 0.0, 0.0)), yaw_to(Vector((1, 0.1, 0))), 0.0)
    elif shot == "eyes":
        pass                                  # nobody: only the eyes in the dark
    return b


# ---------------------------------------------------------------- cameras
def camera(shot, u, with_=()):
    """(camera location, look-at target, lens mm, shake)."""
    e = ease(u)
    if shot == "hall":
        return Vector((lerp(13.5, 10.6, e), 0.5, 1.9)), Vector((8.0, 0.0, 1.6)), 32, 0.0
    if shot == "walk":
        x = lerp(22.0, 10.0, u)
        return Vector((x - 3.2, -0.2, 1.8)), Vector((x, 0.1, 1.45)), 30, 0.002
    if shot == "talk":      # over the brother's shoulder onto the hero's face, slow push in
        return Vector((lerp(15.0, 14.7, e), lerp(3.1, 2.8, e), 1.95)), Vector((12.2, -0.6, 1.75)), 40, 0.0
    if shot == "square":
        a = math.radians(lerp(250, 290, u))
        c = CHAMBER + Vector((math.cos(a) * lerp(8.0, 6.5, e), math.sin(a) * lerp(8.0, 6.5, e), lerp(5.5, 2.8, e)))
        return c, CHAMBER + Vector((0, -2.0, 1.8)), 24, 0.0
    if shot == "stairs_down":   # below the hero, looking up at his face as he comes down
        k = lerp(0.5, 8.0, u)
        pc, _ = stair(k + 3.2)
        ph, _ = stair(k)
        return pc + Vector((0, 0, 1.9)), ph + Vector((0, 0, 1.6)), 26, 0.003
    if shot == "stairs_run":
        k = lerp(17.0, 3.0, u)
        pc, _ = stair(k - 4.5)
        ph, _ = stair(k)
        return pc + Vector((0, 0, 1.6)), ph + Vector((0, 0, 1.3)), 26, 0.01
    if shot == "dark":
        return Vector((20.5, -1.6, 2.0)), Vector((lerp(3.0, 7.0, u), 0.0, 1.5)), 30, 0.004 + 0.008 * u
    if shot == "gate":
        p = GATE + Vector((0, lerp(-3.0, 1.0, e), 0))
        return p + Vector((0.4, -4.2, 0.6)), GATE + Vector((0, 8.0, 4.5)), 22, 0.0
    if shot == "closeup":
        return Vector((lerp(12.2, 11.7, e), 0.35, 1.78)), Vector((10.0, 0.0, 1.78)), 45, 0.0
    if shot == "eyes":
        pc, _ = stair(lerp(30.0, 34.0, u))
        pb, _ = stair(38)
        return pc + Vector((0, 0, 1.6)), pb + Vector((0, 0, 0.9)), 35, 0.0
    raise ValueError(f"unknown shot '{shot}': use one of {', '.join(SHOTS)}")


def lights(shot, u):
    """Torch brightness overrides: {('corridor', x) or ('stair', k): scale}. Missing = 1."""
    o = {}
    if shot == "dark":
        for x in CORRIDOR_TORCH_X:
            o[("corridor", x)] = 0.0 if x < 12 else 0.4
    elif shot == "stairs_run":
        for k in STAIR_TORCH_K:
            if k >= 22:
                o[("stair", k)] = max(0.0, 1 - u * 2.2)
    elif shot == "eyes":
        for k in STAIR_TORCH_K:
            o[("stair", k)] = 0.0 if k >= 22 else 0.25
    return o


def eye_glow(shot, u):
    return 0.0 if shot != "eyes" or u < 0.25 else min(1.0, (u - 0.25) / 0.15) * 10.0


def validate(story):
    """List of problems with a story for this library ([] = fine)."""
    bad = []
    lines = story.get("lines") or []
    if not 3 <= len(lines) <= 16:
        bad.append(f"{len(lines)} lines: use 3 to 16")
    for i, ln in enumerate(lines, 1):
        if not str(ln.get("text", "")).strip():
            bad.append(f"line {i}: no text")
        if ln.get("shot", "hall") not in SHOTS:
            bad.append(f"line {i}: shot '{ln.get('shot')}' is not one of {', '.join(SHOTS)}")
        for c in ln.get("with", []):
            if c not in COMPANIONS:
                bad.append(f"line {i}: 'with' can only name {', '.join(COMPANIONS)}")
        for c, m in (ln.get("mood") or {}).items():
            if m not in MOODS:
                bad.append(f"line {i}: mood '{m}' for {c} is not one of {', '.join(MOODS)}")
    return bad
