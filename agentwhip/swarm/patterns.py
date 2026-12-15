"""Analyst: what the winners share that the other videos don't.

Yes/no features: a pattern when winners show it clearly more often than the rest.
Number features (length, hook words, publish hour): a pattern when the winners' middle value differs.
Each finding has its evidence, so the Keeper can weigh it. Nothing is guessed: no data, no findings.
"""
from __future__ import annotations

from statistics import median

LABELS = {
    "title_has_number": "the title has a number", "title_never_rule": "the title is a \"Never ...\" rule",
    "title_question": "the title is a question", "hook_rule_opening": "the hook opens with a rule (\"In this dungeon...\", \"If you...\")",
    "hook_has_number": "the hook has a number", "hook_says_you": "the hook says \"you\"",
    "brother_on_screen": "the brother is on screen", "ends_on_eyes": "it ends on the red eyes",
    "title_words": "title length (words)", "hook_words": "hook length (words)", "lines": "narration lines",
    "script_words": "script length (words)", "publish_hour": "publish hour (channel time)",
}


def label(key: str) -> str:
    return LABELS.get(key) or (f"it uses the '{key[5:]}' shot" if key.startswith("shot_") else key.replace("_", " "))


def find(rows: list[dict], min_top: int = 2) -> list[dict]:
    win = [r for r in rows if r.get("winner")]
    rest = [r for r in rows if not r.get("winner")]
    if len(win) < min_top or not rest:
        return []
    keys = {k for r in rows for k in r["features"]}
    out = []
    for k in sorted(keys):
        wv = [r["features"][k] for r in win if k in r["features"]]
        rv = [r["features"][k] for r in rest if k in r["features"]]
        if len(wv) < min_top or not rv:
            continue
        if isinstance(wv[0], bool):
            ws, rs = sum(wv) / len(wv), sum(rv) / len(rv)
            if abs(ws - rs) < 0.25:
                continue
            good = ws > rs
            out.append({"id": k, "kind": "do" if good else "avoid", "strength": round(abs(ws - rs), 3),
                        "text": f"{'Do' if good else 'Avoid'}: {label(k)} (winners {ws:.0%}, others {rs:.0%}, {len(wv) + len(rv)} videos)"})
        elif isinstance(wv[0], (int, float)):
            wm, rm = median(wv), median(rv)
            spread = max(abs(rm), 1)
            if abs(wm - rm) / spread < 0.15:
                continue
            out.append({"id": k, "kind": "aim", "strength": round(min(1.0, abs(wm - rm) / spread), 3), "target": wm,
                        "text": f"Aim for {label(k)} around {wm:g} (winners' middle value; others {rm:g}, {len(wv) + len(rv)} videos)"})
        elif isinstance(wv[0], str):
            top = max(set(wv), key=wv.count)
            ws, rs = wv.count(top) / len(wv), rv.count(top) / len(rv)
            if ws - rs < 0.25:
                continue
            out.append({"id": f"{k}={top}", "kind": "do", "strength": round(ws - rs, 3),
                        "text": f"Do: {label(k)} = {top} (winners {ws:.0%}, others {rs:.0%}, {len(wv) + len(rv)} videos)"})
    return out
