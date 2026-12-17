"""Stage 3 of 3 (Producer): cut and render the animated scene.

    blender -b <folder>/animated.blend --python-exit-code 1 -P shorts/render.py -- <folder> [--stills]

Builds an "Edit" scene in the video editor: one strip per shot, each locked to that shot's camera,
the narration, sound effects and music moved over from the 3D scene, and the word-by-word captions
as sharp 2D text (outline, shadow, a small pop when each chunk appears, key words in yellow). 3D
captions would be blurred by the depth of field.

--stills renders one PNG per shot (middle of the shot, half size, no captions) as stillN.png for a quick check.
Without it, renders every frame to frames/ (a stopped render carries on from there when run again),
then joins them with the sound into short.mp4.
"""
import bpy, json, os, sys

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FOLDER = os.path.abspath(args[0])
STILLS = "--stills" in args
FONT = r"C:\Windows\Fonts\ariblk.ttf"
T = json.load(open(os.path.join(FOLDER, "timing.json"), encoding="utf-8"))
main = bpy.context.scene


def strips_of(scene):
    se = scene.sequence_editor or scene.sequence_editor_create()
    return se.strips if hasattr(se, "strips") else se.sequences


ed = bpy.data.scenes.new("Edit")
ed.render.fps = main.render.fps
ed.frame_start, ed.frame_end = main.frame_start, main.frame_end
ed.render.resolution_x, ed.render.resolution_y = 1080, 1920
ed.view_settings.view_transform = main.view_settings.view_transform
try:
    ed.view_settings.look = main.view_settings.look
except TypeError:
    pass
out = strips_of(ed)

# sound: move every sound strip from the 3D scene to the edit (so it is not doubled)
src = strips_of(main)
for s in list(src):
    if s.type == "SOUND":
        n = out.new_sound(s.name, bpy.path.abspath(s.sound.filepath), s.channel + 3, int(s.frame_start))
        n.frame_final_end, n.volume = s.frame_final_end, s.volume
        src.remove(s)

# picture: one scene strip per shot, locked to its camera
for sh in T["shots"]:
    st = out.new_scene(f"shot{sh['i'] + 1}", main, 1 + sh["i"] % 2, 1)
    st.scene_input = "CAMERA"
    st.scene_camera = bpy.data.objects[sh["camera"]]
    st.frame_final_start, st.frame_final_end = sh["start"], sh["end"]

# captions
font = bpy.data.fonts.load(FONT) if os.path.exists(FONT) else None
k = 0
for sh in T["shots"]:
    for c in sh.get("captions", []):
        if c["end"] <= c["start"]:
            continue
        tx = out.new_effect(f"cap{k}", "TEXT", 3 + k % 2, frame_start=c["start"], length=c["end"] - c["start"])
        k += 1
        tx.text = c["text"]
        if font:
            tx.font = font
        tx.font_size = 104
        tx.color = (1.0, 0.84, 0.1, 1) if c["highlight"] else (1, 1, 1, 1)
        tx.use_outline, tx.outline_color, tx.outline_width = True, (0, 0, 0, 1), 0.16
        tx.use_shadow, tx.shadow_color, tx.shadow_offset, tx.shadow_blur = True, (0, 0, 0, 0.8), 0.06, 0.4
        tx.alignment_x, tx.anchor_x, tx.anchor_y = "CENTER", "CENTER", "CENTER"
        tx.location = (0.5, 0.3)
        try:                                       # pop in: 125% -> 100% over 3 frames
            for f, sc in ((c["start"], 1.25), (c["start"] + 3, 1.0)):
                tx.transform.scale_x = tx.transform.scale_y = sc
                tx.transform.keyframe_insert("scale_x", frame=f)
                tx.transform.keyframe_insert("scale_y", frame=f)
        except (AttributeError, RuntimeError, TypeError) as exc:
            print(f"note: no caption pop ({exc})")

r = ed.render
if STILLS:
    r.resolution_percentage = 50
    main.eevee.taa_render_samples = 16
    try:
        r.image_settings.media_type = "IMAGE"
    except (AttributeError, TypeError):
        pass
    r.image_settings.file_format = "PNG"
    # A still render of the edit shows the 3D scene at its own saved frame, so stills render the
    # 3D scene directly with each shot's camera (no captions; the MP4 has them).
    m = main.render
    m.resolution_x, m.resolution_y, m.resolution_percentage = 1080, 1920, 50
    try:
        m.image_settings.media_type = "IMAGE"
    except (AttributeError, TypeError):
        pass
    m.image_settings.file_format = "PNG"
    for sh in T["shots"]:
        f = (sh["start"] + sh["end"]) // 2
        main.frame_set(f)
        main.camera = bpy.data.objects[sh["camera"]]
        m.filepath = os.path.join(FOLDER, f"still{sh['i'] + 1}.png")
        bpy.ops.render.render(write_still=True, scene=main.name)
        print(f"Append frame {sh['end']}", flush=True)            # progress for the pipeline
    print(f"STILLS {len(T['shots'])}")
else:
    # Two passes, so a stopped render can carry on: 1) every frame is saved as a JPEG in frames/
    # (frames already there are skipped; a half-written one from a stopped run is removed first),
    # 2) the frames and the sound are joined into short.mp4, then frames/ is deleted.
    frames = os.path.join(FOLDER, "frames")
    os.makedirs(frames, exist_ok=True)
    for name in os.listdir(frames):
        if os.path.getsize(os.path.join(frames, name)) == 0:
            os.remove(os.path.join(frames, name))
    have = len(os.listdir(frames))
    print(f"FRAMES {have} of {ed.frame_end - ed.frame_start + 1} already rendered", flush=True)
    r.resolution_percentage = 100
    try:
        r.image_settings.media_type = "IMAGE"
    except (AttributeError, TypeError):
        pass
    r.image_settings.file_format, r.image_settings.quality = "JPEG", 95
    r.use_overwrite, r.use_placeholder = False, True
    r.filepath = os.path.join(frames, "f#####")
    bpy.ops.render.render(animation=True, scene=ed.name)

    # pass 2: swap the picture and caption strips for the rendered frames, keep the sound
    for s in list(out):
        if s.type != "SOUND":
            out.remove(s)
    files = sorted(n for n in os.listdir(frames) if n.endswith(".jpg"))
    want = ed.frame_end - ed.frame_start + 1
    if len(files) != want:
        sys.exit(f"only {len(files)} of {want} frames were rendered")
    im = out.new_image("frames", os.path.join(frames, files[0]), 1, ed.frame_start)
    for n in files[1:]:
        im.elements.append(n)
    try:
        r.image_settings.media_type = "VIDEO"
    except (AttributeError, TypeError):
        pass
    r.image_settings.file_format = "FFMPEG"
    r.ffmpeg.format, r.ffmpeg.codec = "MPEG4", "H264"
    r.ffmpeg.constant_rate_factor = "HIGH"
    r.ffmpeg.audio_codec, r.ffmpeg.audio_bitrate, r.ffmpeg.audio_channels = "AAC", 192, "STEREO"
    r.use_overwrite, r.use_placeholder = True, False
    r.filepath = os.path.join(FOLDER, "short.mp4")
    bpy.ops.render.render(animation=True, scene=ed.name)
    if os.path.getsize(r.filepath) > 100000:
        for n in files:
            os.remove(os.path.join(frames, n))
        os.rmdir(frames)
    print(f"RENDERED {r.filepath}")
