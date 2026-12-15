"""Ranker: which posted videos are winning.

Revenue mode (once `revenue_min_videos` videos have revenue): score = revenue share + revenue per 1,000 views.
Before that, views mode: score = views, watch time and full-watch rate, each compared within its platform.
Videos under `min_views` are left out: too few views to tell anything.
"""
from __future__ import annotations

import math


def _scale(values: list[float | None]) -> list[float]:
    """0..1 within the list; missing values get the middle."""
    real = [v for v in values if v is not None]
    if not real:
        return [0.5] * len(values)
    lo, hi = min(real), max(real)
    return [0.5 if v is None else (1.0 if hi == lo else (v - lo) / (hi - lo)) for v in values]


def rank(rows: list[dict], cfg: dict) -> tuple[str, list[dict]]:
    min_views = cfg.get("min_views", 100)
    rows = [r for r in rows if (r.get("views") or 0) >= min_views]
    with_rev = [r for r in rows if (r.get("revenue") or 0) > 0]
    mode = "revenue" if len(with_rev) >= cfg.get("revenue_min_videos", 3) else "views"
    if mode == "revenue":
        rows = [r for r in rows if r["platform"] == "YouTube"]
        for r in rows:
            r["rpm"] = (r["revenue"] or 0) / r["views"] * 1000 if r.get("views") else None
        a, b = _scale([r.get("revenue") or 0 for r in rows]), _scale([r.get("rpm") for r in rows])
        for r, x, y in zip(rows, a, b):
            r["score"] = round(0.7 * x + 0.3 * y, 4)
    else:
        for plat in {r["platform"] for r in rows}:
            group = [r for r in rows if r["platform"] == plat]
            v = _scale([math.log10(r["views"]) for r in group])
            w = _scale([r.get("watch_seconds") for r in group])
            f = _scale([r.get("full_watch_rate") for r in group])
            for r, x, y, z in zip(group, v, w, f):
                r["score"] = round(0.5 * x + 0.3 * y + 0.2 * z, 4)
    rows.sort(key=lambda r: r["score"], reverse=True)
    top = max(1, round(len(rows) * cfg.get("top_fraction", 0.34))) if rows else 0
    for i, r in enumerate(rows):
        r["rank"], r["winner"] = i + 1, i < top
    return mode, rows
