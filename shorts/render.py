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
import bpy, hashlib, json, os, re, shutil, subprocess, sys, time

args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
FOLDER = os.path.abspath(args[0])
STILLS = "--stills" in args
JOIN_ONLY = "--join-only" in args          # frames/ is complete: only join it with the sound
CAPTION_STYLE = "v1" if "--captions-v1" in args else "v2"
STAMP_VERSION = "captions-" + CAPTION_STYLE   # frames made with other captions are not reused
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

# captions (shorts/captions.py: "v2" keeps them inside the Shorts / Reels safe zone)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import captions  # noqa: E402
captions.add_captions(out, T, style=CAPTION_STYLE)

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
    # Pass 1: every frame is saved as a JPEG in frames/ (frames already there are skipped, so a
    # stopped render carries on). frames/.stamp says which story and caption style they were made
    # from; frames from anything else are moved to versions/ instead of being reused.
    # Pass 2: the frames and the sound are joined by ffmpeg (about a minute, with the sound set to
    # -14 LUFS), or by Blender if ffmpeg is missing. The result is written to short.new.mp4, checked,
    # and only then renamed to short.mp4; an older short.mp4 is kept in versions/. A run that is
    # stopped half way can no longer leave a broken short.mp4.
    frames = os.path.join(FOLDER, "frames")
    os.makedirs(frames, exist_ok=True)
    def stamp_for(version):
        h = hashlib.sha1(version.encode())
        for name in ("timing.json", "story.json"):
            p = os.path.join(FOLDER, name)
            if os.path.exists(p):
                h.update(open(p, "rb").read())
        return h.hexdigest()[:16]
    stamp = stamp_for(STAMP_VERSION)
    stamp_file = os.path.join(frames, ".stamp")
    jpgs = [n for n in os.listdir(frames) if n.endswith(".jpg")]
    if jpgs and not os.path.exists(stamp_file):   # frames from before stamps existed: the old captions
        open(stamp_file, "w").write(stamp_for("captions-v1"))
    if not JOIN_ONLY and jpgs and open(stamp_file).read().strip() != stamp:
        stale = os.path.join(FOLDER, "versions", "frames-stale-" + time.strftime("%Y%m%d-%H%M%S"))
        os.makedirs(os.path.dirname(stale), exist_ok=True)
        shutil.move(frames, stale)
        print(f"FRAMES from another story or caption style moved to {stale}", flush=True)
        os.makedirs(frames, exist_ok=True)
    if not os.path.exists(stamp_file):
        open(stamp_file, "w").write(stamp)
    for name in os.listdir(frames):
        if name.endswith(".jpg") and os.path.getsize(os.path.join(frames, name)) == 0:
            os.remove(os.path.join(frames, name))
    want = ed.frame_end - ed.frame_start + 1
    have = len([n for n in os.listdir(frames) if n.endswith(".jpg")])
    print(f"FRAMES {have} of {want} already rendered", flush=True)
    t0 = time.time()
    if not JOIN_ONLY:
        r.resolution_percentage = 100
        try:
            r.image_settings.media_type = "IMAGE"
        except (AttributeError, TypeError):
            pass
        r.image_settings.file_format, r.image_settings.quality = "JPEG", 95
        r.use_overwrite, r.use_placeholder = False, True
        r.filepath = os.path.join(frames, "f#####")
        bpy.ops.render.render(animation=True, scene=ed.name)
    print(f"TIME frames {time.time() - t0:.0f}s", flush=True)

    files = sorted(n for n in os.listdir(frames) if n.endswith(".jpg"))
    if len(files) != want:
        sys.exit(f"only {len(files)} of {want} frames were rendered")
    final = os.path.join(FOLDER, "short.mp4")
    tmp = os.path.join(FOLDER, "short.new.mp4")
    if os.path.exists(tmp):
        os.remove(tmp)
    fps = ed.render.fps / ed.render.fps_base
    t1 = time.time()

    def playable(path):
        """A finished MP4 has its index (the moov box); one cut off half way does not."""
        if not os.path.exists(path) or os.path.getsize(path) < 100000:
            return False
        with open(path, "rb") as fh:
            data = fh.read()
        return b"moov" in data and b"mdat" in data

    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    joined = False
    if ffmpeg:
        mix = os.path.join(FOLDER, "mix.wav")
        try:
            with bpy.context.temp_override(scene=ed):
                bpy.ops.sound.mixdown(filepath=mix, check_existing=False, container="WAV", codec="PCM",
                                      format="S16", mixrate=48000)
        except Exception as exc:   # noqa: BLE001
            print(f"note: Blender could not mix the sound down ({exc}); joining in Blender instead", flush=True)
            mix = None
        if mix and os.path.exists(mix):
            # two-pass loudness: measure, then set it to -14 LUFS, -1.5 dBTP (Shorts / Reels / TikTok)
            m = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-i", mix, "-af",
                                "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            js = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", m.stderr)
            af = "loudnorm=I=-14:TP=-1.5:LRA=11"
            if js:
                v = json.loads(js.group(0))
                print(f"LOUDNESS mix {v['input_i']} LUFS, true peak {v['input_tp']} dBTP", flush=True)
                af += (f":measured_I={v['input_i']}:measured_TP={v['input_tp']}:measured_LRA={v['input_lra']}"
                       f":measured_thresh={v['input_thresh']}:offset={v['target_offset']}:linear=true")
            first = int(files[0][1:6])
            cmd = [ffmpeg, "-hide_banner", "-y", "-framerate", f"{fps:g}", "-start_number", str(first),
                   "-i", os.path.join(frames, "f%05d.jpg"), "-i", mix, "-af", af + ",aresample=48000",
                   "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                   "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                   "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", tmp]
            print("$ " + " ".join(cmd), flush=True)
            joined = subprocess.run(cmd).returncode == 0 and playable(tmp)
            try:
                os.remove(mix)
            except OSError:
                pass
    if not joined:
        print("note: joining in Blender (slow: about 0.8 s a frame)", flush=True)
        for s in list(out):
            if s.type != "SOUND":
                out.remove(s)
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
        r.filepath = tmp
        bpy.ops.render.render(animation=True, scene=ed.name)
        joined = playable(tmp)
    print(f"TIME join {time.time() - t1:.0f}s", flush=True)
    if not joined:
        sys.exit("the joined video is not playable; short.mp4 was left as it was and frames/ is kept")
    if os.path.exists(final):
        keep = os.path.join(FOLDER, "versions", "short-before-" + time.strftime("%Y%m%d-%H%M%S") + ".mp4")
        os.makedirs(os.path.dirname(keep), exist_ok=True)
        os.replace(final, keep)
        print(f"KEPT the earlier short.mp4 as {keep}", flush=True)
    os.replace(tmp, final)
    for n in files:
        os.remove(os.path.join(frames, n))
    try:
        os.remove(stamp_file)
        os.rmdir(frames)
    except OSError:
        pass
    print(f"RENDERED {final}")
