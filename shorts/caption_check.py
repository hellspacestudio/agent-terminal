"""Measure where every caption of a Short lands, against the YouTube Shorts and Instagram Reels safe zones.

    blender -b --factory-startup --python-exit-code 1 -P shorts/caption_check.py -- videos/short02 [v1|v2 ...]

Renders each caption alone on black (no 3D scene, so it takes seconds) at its first frame (the pop)
and at its fourth (at rest), finds the box its letters cover, and counts the captions that reach into
a zone the app covers. Writes <folder>/caption_check.json. Zone sizes: ffmpeg-skill's _platforms.py.
"""
import bpy, json, os, sys, tempfile
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import captions  # noqa: E402

args = sys.argv[sys.argv.index("--") + 1:]
FOLDER = os.path.abspath(args[0])
STYLES = [a for a in args[1:] if a in ("v1", "v2")] or ["v1", "v2"]
T = json.load(open(os.path.join(FOLDER, "timing.json"), encoding="utf-8"))
ZONES = {"shorts": {"top": 0.15, "bottom": 0.22, "left": 0.05, "right": 0.15},
         "reels": {"top": 0.13, "bottom": 0.22, "left": 0.06, "right": 0.17}}
W, H = captions.W, captions.H
tmp = tempfile.mkdtemp()
report = {}
for style in STYLES:
    sc = bpy.data.scenes.new("Check-" + style)
    sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = W, H, 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.use_sequencer = True
    se = sc.sequence_editor_create()
    out = se.strips if hasattr(se, "strips") else se.sequences
    made = captions.add_captions(out, T, style=style)
    sc.frame_start, sc.frame_end = 1, max(c["end"] for _, c in made) + 1
    rows, bad = [], {z: 0 for z in ZONES}
    for i, (tx, c) in enumerate(made):
        for label, f in (("pop", c["start"]), ("rest", min(c["start"] + 4, c["end"] - 1))):
            sc.frame_start = sc.frame_end = f
            sc.render.filepath = os.path.join(tmp, f"{style}_{i}_{label}_")
            bpy.ops.render.render(animation=True, scene=sc.name)
            path = sc.render.frame_path(frame=f)
            img = bpy.data.images.load(path)
            px = np.empty(W * H * 4, dtype=np.float32)
            img.pixels.foreach_get(px)
            bpy.data.images.remove(img)
            lum = px.reshape(H, W, 4)[::-1, :, :3].max(axis=2)       # row 0 = top of the frame
            ys, xs = np.nonzero(lum > 0.35)                          # the letters (outline and shadow are black)
            if not len(xs):
                continue
            box = {"left": xs.min() / W, "right": 1 - (xs.max() + 1) / W, "top": ys.min() / H,
                   "bottom": 1 - (ys.max() + 1) / H}
            hits = [z for z, zone in ZONES.items() if any(box[e] < zone[e] for e in zone)]
            if label == "rest":
                for z in hits:
                    bad[z] += 1
            rows.append({"text": c["text"], "frame": f, "when": label, "size": tx.font_size,
                         "box": {k: round(float(v), 3) for k, v in box.items()}, "outside": hits})
    n = len(made)
    report[style] = {"captions": n, "outside_at_rest": bad,
                     "outside_during_pop": {z: sum(1 for r in rows if r["when"] == "pop" and z in r["outside"]) for z in ZONES},
                     "rows": rows}
    print(f"CAPTIONS {style}: {n} captions; at rest outside the Shorts zone: {bad['shorts']}, "
          f"outside the Reels zone: {bad['reels']}; during the pop-in: "
          f"{report[style]['outside_during_pop']['shorts']} / {report[style]['outside_during_pop']['reels']}", flush=True)
json.dump(report, open(os.path.join(FOLDER, "caption_check.json"), "w"), indent=1)
