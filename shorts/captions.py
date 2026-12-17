"""Word-by-word captions for the Edit scene, kept inside the phone apps' safe zone.

Used by render.py (the real render) and caption_check.py (the measurement). Two styles:
  "v1": the original layout (centred at 30% from the bottom, 104 px, wraps at the full frame width).
  "v2": the safe-zone layout: the text block sits above the bottom 22% (YouTube Shorts and Instagram
        Reels put the title, description and caption there), wraps inside a 700 px column so it stays
        clear of the right-hand buttons (15-17%) and left edge (5-6%), and a caption whose longest word
        would not fit is set smaller. Zone sizes are from ffmpeg-skill's scripts/_platforms.py.
"""
import os

FONT = r"C:\Windows\Fonts\ariblk.ttf"
W, H = 1080, 1920
SAFE = {"top": 0.15, "bottom": 0.22, "left": 0.06, "right": 0.17}   # strictest of shorts and reels
COLUMN = 700          # px: centred column; 540 +/- 350 stays inside 65..896 (left 6%, right 17%)
CHAR_EM = 0.76        # Arial Black capital width / font size, measured on rendered frames
POP = 1.12            # the pop-in starts this much bigger


def _size(text: str, base: int = 104) -> int:
    longest = max((len(w) for w in text.split()), default=1)
    fit = int(COLUMN / POP / (CHAR_EM * longest))
    return max(56, min(base, fit))


def add_captions(out, T, style="v2", font=None):
    if font is None:
        import bpy
        font = bpy.data.fonts.load(FONT) if os.path.exists(FONT) else None
    made, k = [], 0
    for sh in T["shots"]:
        for c in sh.get("captions", []):
            if c["end"] <= c["start"]:
                continue
            tx = out.new_effect(f"cap{k}", "TEXT", 3 + k % 2, frame_start=c["start"], length=c["end"] - c["start"])
            k += 1
            tx.text = c["text"]
            if font:
                tx.font = font
            tx.color = (1.0, 0.84, 0.1, 1) if c["highlight"] else (1, 1, 1, 1)
            tx.use_outline, tx.outline_color, tx.outline_width = True, (0, 0, 0, 1), 0.16
            tx.use_shadow, tx.shadow_color, tx.shadow_offset, tx.shadow_blur = True, (0, 0, 0, 0.8), 0.06, 0.4
            tx.alignment_x, tx.anchor_x = "CENTER", "CENTER"
            if style == "v1":
                tx.font_size, pop = 104, 1.25
                tx.anchor_y, tx.location = "CENTER", (0.5, 0.3)
            else:
                tx.font_size, pop = _size(c["text"]), POP
                tx.wrap_width = COLUMN / POP / W
                tx.anchor_y, tx.location = "BOTTOM", (0.5, SAFE["bottom"] + 0.04)
                try:                                   # scale the pop around the caption, not the frame centre
                    tx.transform.origin = (0.5, SAFE["bottom"] + 0.08)
                except (AttributeError, TypeError, ValueError):
                    pass
            try:                                       # pop in: bigger -> 100% over 3 frames
                for f, sc in ((c["start"], pop), (c["start"] + 3, 1.0)):
                    tx.transform.scale_x = tx.transform.scale_y = sc
                    tx.transform.keyframe_insert("scale_x", frame=f)
                    tx.transform.keyframe_insert("scale_y", frame=f)
            except (AttributeError, RuntimeError, TypeError) as exc:
                print(f"note: no caption pop ({exc})")
            made.append((tx, c))
    return made
