"""Collector: the owner's posted videos with their numbers, joined to the Short each one came from.

runtime/performance.json (written by `python -m agentwhip.swarm save`, from Metricool):
    {"updated": "...", "from": "YYYY-MM-DD", "to": "YYYY-MM-DD", "currency": "USD",
     "youtube": [{"video_id", "title", "url", "published", "views", "watch_minutes", "avg_view_duration", "revenue",
                  "likes", "comments", "shares"}],
     "tiktok":  [{"url", "description", "published", "views", "reach", "full_watch_rate", "avg_time_watched",
                  "likes", "comments", "shares", "duration"}]}
Only real numbers go in; a missing value stays missing.
"""
from __future__ import annotations

import json
import os
import re
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = Path(os.environ.get("AGENTWHIP_SWARM_RUNTIME") or ROOT / "runtime")
PERF = RUNTIME / "performance.json"
VIDEOS = Path(os.environ.get("AGENTWHIP_SWARM_VIDEOS") or ROOT / "videos")


def settings() -> dict:
    try:
        return tomllib.loads((ROOT / "swarm.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def save(data: dict) -> None:
    """Store fresh numbers; also refresh runtime/revenue.json for the review page's revenue lines."""
    for k in ("youtube", "tiktok"):
        if not isinstance(data.get(k, []), list):
            raise ValueError(f"'{k}' must be a list")
    data.setdefault("youtube", [])
    data.setdefault("tiktok", [])
    data.setdefault("updated", time.strftime("%Y-%m-%d %H:%M"))
    RUNTIME.mkdir(parents=True, exist_ok=True)
    tmp = PERF.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PERF)
    from .. import revenue
    revenue.save({"source": "Metricool (YouTube estimated revenue)", "currency": data.get("currency", "USD"),
                  "from": data.get("from", ""), "to": data.get("to", ""), "updated": data["updated"],
                  "videos": [{"youtube_id": v.get("video_id"), "title": v.get("title", ""), "url": v.get("url", ""),
                              "revenue": v.get("revenue"), "views": v.get("views")} for v in data["youtube"]]})


def load() -> dict:
    try:
        return json.loads(PERF.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _shorts() -> dict[str, dict]:
    """Every Short in videos/ by its normalised title: its script and review state."""
    out = {}
    for f in VIDEOS.glob("*/story.json"):
        try:
            story = json.loads(f.read_text(encoding="utf-8-sig"))
            review = json.loads((f.parent / "review.json").read_text(encoding="utf-8")) if (f.parent / "review.json").exists() else {}
        except (OSError, ValueError):
            continue
        if isinstance(story, dict) and story.get("title"):
            out[norm(story["title"])] = {"folder": f.parent.name, "story": story, "review": review}
    return out


def _match(text: str, shorts: dict, yid: str = "") -> dict | None:
    if yid:
        hit = next((s for s in shorts.values() if s["review"].get("youtube_id") == yid), None)
        if hit:
            return hit
    n = norm(text)
    if not n:
        return None
    return shorts.get(n) or next((s for k, s in shorts.items() if len(k) > 8 and (k in n or n in k)), None)


def features(title: str, story: dict | None, published: str) -> dict:
    """What a video is like, as simple named features the Analyst can compare."""
    f: dict = {}
    t = title or ""
    f["title_has_number"] = bool(re.search(r"\d", t))
    f["title_never_rule"] = t.lower().startswith("never") or " never " in f" {t.lower()} "
    f["title_question"] = t.strip().endswith("?")
    f["title_words"] = len(t.split())
    m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2})", published or "")
    if m:
        f["publish_hour"] = int(m.group(2))
        f["publish_weekday"] = time.strftime("%A", time.strptime(m.group(1), "%Y-%m-%d"))
    if story and isinstance(story.get("lines"), list) and story["lines"]:
        lines = story["lines"]
        hook = str(lines[0].get("text", "")) if isinstance(lines[0], dict) else str(lines[0])
        hl = hook.lower()
        f["hook_rule_opening"] = hl.startswith(("in this dungeon", "if you", "never", "rule"))
        f["hook_has_number"] = bool(re.search(r"\d|\b(one|two|three|four|five|six|seven|eight|nine|ten)\b", hl))
        f["hook_says_you"] = bool(re.search(r"\byou\b", hl))
        f["hook_words"] = len(hook.split())
        f["lines"] = len(lines)
        f["script_words"] = sum(len(str(ln.get("text", "") if isinstance(ln, dict) else ln).split()) for ln in lines)
        shots = [ln.get("shot") for ln in lines if isinstance(ln, dict) and ln.get("shot")]
        for s in set(shots):
            f[f"shot_{s}"] = True
        f["brother_on_screen"] = any(isinstance(ln, dict) and ln.get("with") for ln in lines)
        f["ends_on_eyes"] = bool(shots) and shots[-1] == "eyes"
    return f


def collect() -> list[dict]:
    """One row per posted video with real numbers, joined to its Short where it can be found."""
    data, shorts, rows = load(), _shorts(), []
    for v in data.get("youtube", []):
        s = _match(v.get("title", ""), shorts, v.get("video_id", ""))
        rows.append({"platform": "YouTube", "title": v.get("title", ""), "url": v.get("url", ""),
                     "published": v.get("published", ""), "views": v.get("views"), "revenue": v.get("revenue"),
                     "watch_seconds": (v.get("avg_view_duration") or None), "full_watch_rate": None,
                     "folder": s and s["folder"], "story": s and s["story"],
                     "features": features(v.get("title", ""), s and s["story"], v.get("published", ""))})
    for v in data.get("tiktok", []):
        caption = v.get("description", "")
        s = _match(caption.split("#")[0], shorts)
        title = (s and s["story"].get("title")) or caption.split("#")[0].strip()[:80]
        rows.append({"platform": "TikTok", "title": title, "url": v.get("url", ""), "published": v.get("published", ""),
                     "views": v.get("views"), "revenue": None, "watch_seconds": v.get("avg_time_watched"),
                     "full_watch_rate": v.get("full_watch_rate"), "folder": s and s["folder"], "story": s and s["story"],
                     "features": features(title, s and s["story"], v.get("published", ""))})
    return rows
