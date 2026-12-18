"""Outlier scout: finds Roblox videos in your niche that beat their OWN channel's usual views.

One run (nothing here schedules itself):

    1. search    - each query in [scout] through Agent Reach (`youtube search`)
    2. skip      - any video whose ID already has a note in <vault>/<folder>/Outliers (the vault is
                   the source of truth), or that was checked below the ratio in the last `recheck_days`
    3. compare   - reads the channel's recent uploads (its public RSS feed: the last 15 uploads with
                   their views) and computes the median views, leaving the video itself out.
                   ratio = views / median. Kept when ratio >= min_ratio, or when the video is at most
                   `young_days` old and ratio >= young_min_ratio (the "young" rule, recorded on the note)
    4. read      - Agent Reach `youtube read` (date, likes, description) and `youtube subtitle`
    5. write     - one raw-data note per kept video in Outliers/, and a run section in Log/Scout <date>.md

Every YouTube and Agent Reach request goes through the Auditor's public lane (auditor.call), like the
watchdog's. A paused or blocked lane stops the run's network work at once; the run still writes what
it already has and logs the rest. The scout writes only inside Outliers/ and Log/.

    python -m agentwhip.scout --config agents.watchdog.toml [--check] [--limit N]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from pathlib import Path

from . import auditor
from .watchdog import AGENT_REACH, _fetch, slug

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "runtime" / "scout_state.json"

DEFAULTS = {
    "queries": ["roblox dungeon story"], "search_limit": 8, "min_ratio": 3.0, "channel_sample": 15,
    "min_channel_sample": 5, "max_new_per_run": 10, "young_days": 7, "young_min_ratio": 1.5,
    "max_channels_per_run": 10, "max_requests": 30, "recheck_days": 7, "subtitles": True,
    "subtitle_lang": "en", "max_subtitles_per_run": 3, "subtitle_seconds": 30,
    "hypothesis": True, "model": "claude-opus-5-5", "folder": "Outliers",
}
REQUIRED = ["video_id", "url", "title", "channel", "channel_url", "subscribers", "views", "likes", "comments_count",
            "published", "age_days", "views_per_day", "channel_median_views", "channel_sample_size", "outlier_ratio",
            "thumbnail_url", "query", "found", "source", "transcript", "tags"]
TAGS = ["viral-research", "viral-research/outlier"]
NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "m": "http://search.yahoo.com/mrss/"}
ID_RE = re.compile(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})")


# ------------------------------------------------------------------ config and vault paths
def load(config_path: str) -> dict:
    data = tomllib.loads(Path(config_path).read_text(encoding="utf-8"))
    w = data.get("watchdog") or {}
    if not w.get("vault"):
        raise SystemExit(f"{config_path}: [watchdog] vault is required (the scout writes into that vault)")
    cfg = {**DEFAULTS, **(data.get("scout") or {})}
    unknown = set(data.get("scout") or {}) - set(DEFAULTS)
    if unknown:
        raise SystemExit(f"{config_path}: unknown setting(s) in [scout]: {', '.join(sorted(unknown))}")
    root = Path(w["vault"]).resolve() / w.get("folder", "Viral Research")
    if os.name == "nt":
        root = Path("\\\\?\\" + str(root))            # long titles past Windows' 260-character limit
    cfg.update(root=root, niche=w.get("niche", ""), outliers=root / cfg["folder"], log_dir=root / "Log")
    return cfg


def frontmatter(text: str) -> dict:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out = {}
    for line in (m.group(1).splitlines() if m else []):
        k, sep, v = line.partition(":")
        if sep:
            v = v.strip()
            if v.startswith('"'):
                try:
                    v = json.loads(v)
                except ValueError:
                    pass
            out[k.strip()] = v
    return out


def vault_notes(cfg: dict) -> list[tuple[Path, dict, str]]:
    out = []
    for p in sorted(cfg["outliers"].glob("*.md")):
        text = p.read_text(encoding="utf-8")
        out.append((p, frontmatter(text), text))
    return out


def load_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"checked": {}}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


# ------------------------------------------------------------------ requests (all through the Auditor)
class Net:
    """Counts requests, keeps to the run's budget, and stops all network work once the lane is paused."""

    def __init__(self, cfg: dict, say):
        self.cfg, self.say, self.used, self.stopped = cfg, say, 0, ""

    def _call(self, fn, *args, what: str):
        if self.stopped:
            raise auditor.Paused(self.stopped)
        if self.used >= self.cfg["max_requests"]:
            raise auditor.Paused(f"this run's budget of {self.cfg['max_requests']} requests is used")

        def counted(*a):
            self.used += 1                                  # one per attempt, retries included
            return fn(*a)
        try:
            return auditor.call("public", counted, *args, what=what, say=self.say)
        except (auditor.Paused, auditor.Blocked) as exc:
            self.stopped = f"{type(exc).__name__}: {exc}"
            raise

    @staticmethod
    def _reach(args: list[str]) -> dict:
        exe = os.environ.get("AGENT_REACH_EXE") or str(AGENT_REACH)
        if not Path(exe).exists():
            raise RuntimeError(f"Agent Reach is not installed ({exe})")
        r = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180)
        try:
            data = json.loads(r.stdout or "{}")
        except ValueError:
            raise RuntimeError(f"Agent Reach gave no JSON (exit {r.returncode}): {(r.stderr or r.stdout)[:200]}")
        if not data.get("ok"):
            err = data.get("error") or {}
            # one RuntimeError: the Auditor classifies RATE_LIMITED / 429 as a block (counted once)
            raise RuntimeError(f"Agent Reach {err.get('code', 'ERROR')}: {err.get('message', '')} | {err.get('hint', '')}"[:600])
        return data

    def reach(self, args: list[str]) -> dict:
        return self._call(self._reach, args, what=f"scout Agent Reach {' '.join(args[:2])}")

    def get(self, url: str, what: str) -> bytes:
        return self._call(_fetch, url, what=what)


# ------------------------------------------------------------------ reading
def video_id(item: dict) -> str:
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", str(raw.get("id", ""))):
        return raw["id"]
    m = ID_RE.search(item.get("url") or "")
    return m.group(1) if m else ""


def parse_rss(xml: bytes) -> dict:
    root = ET.fromstring(xml)
    uploads = []
    for e in root.findall("a:entry", NS):
        stats = e.find("m:group/m:community/m:statistics", NS)
        thumb = e.find("m:group/m:thumbnail", NS)
        uploads.append({"id": e.findtext("yt:videoId", "", NS), "title": e.findtext("a:title", "", NS),
                        "published": e.findtext("a:published", "", NS),
                        "views": int(stats.get("views")) if stats is not None and stats.get("views", "").isdigit() else None,
                        "thumbnail": thumb.get("url") if thumb is not None else ""})
    return {"name": root.findtext("a:author/a:name", "", NS) or root.findtext("a:title", "", NS),
            "url": root.findtext("a:author/a:uri", "", NS), "uploads": uploads}


def age_days(published: str, now: datetime) -> float | None:
    try:
        t = datetime.fromisoformat(published.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return round(max((now - t).total_seconds() / 86400, 0.01), 2)


def stamp(seconds: float) -> str:
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


def opening(data: dict, seconds: int) -> tuple[str, str]:
    """The first `seconds` of subtitles, with timestamps when Agent Reach gives them. Returns (text, how)."""
    item = (data.get("items") or [{}])[0]
    raw = item.get("raw") if isinstance(item.get("raw"), dict) else {}
    for key in ("segments", "events", "cues", "subtitles"):            # timed segments, when present
        segs = raw.get(key) or item.get(key)
        if isinstance(segs, list) and segs and isinstance(segs[0], dict):
            lines = []
            for s in segs:
                start = s.get("start", s.get("start_time", s["tStartMs"] / 1000 if "tStartMs" in s else None))
                if start is None:
                    continue
                if float(start) > seconds:
                    break
                lines.append(f"[{stamp(float(start))}] {str(s.get('text', '')).strip()}")
            if lines:
                return "\n".join(lines), f"timed segments from Agent Reach ({key})"
    text = item.get("text") or ""
    cues = re.findall(r"(\d{1,2}:)?(\d{1,2}):(\d{2})[.,]\d{3} --> .*?\n(.+?)(?:\n\n|\Z)", text, re.S)
    if cues:                                                             # WebVTT / SRT
        lines = []
        for h, mnt, sec, body in cues:
            t = int(h[:-1] or 0) * 3600 + int(mnt) * 60 + int(sec)
            if t > seconds:
                break
            lines.append(f"[{stamp(t)}] {' '.join(body.split())}")
        return "\n".join(lines), "WebVTT cues from Agent Reach"
    marks = list(re.finditer(r"\[(\d{1,2}):(\d{2})(?::(\d{2}))?\]", text))
    if marks:                                                            # "[mm:ss] text" lines
        cut = next((m.start() for m in marks
                    if (int(m.group(1)) * 60 + int(m.group(2)) if not m.group(3) else
                        int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))) > seconds), len(text))
        return text[:cut].strip(), "timestamped text from Agent Reach"
    words = text.split()
    return " ".join(words[:80]), ("Agent Reach returned the subtitle text without timestamps, so this is its first "
                                  f"80 words, not a measured {seconds} s")


# ------------------------------------------------------------------ hypothesis (claude CLI, optional)
def claude_status() -> tuple[bool, str]:
    exe = shutil.which("claude")
    if not exe:
        return False, "the claude CLI is not installed on this PC"
    try:
        r = subprocess.run([exe, "auth", "status"], capture_output=True, text=True, timeout=60)
        if json.loads(r.stdout or "{}").get("loggedIn"):
            return True, ""
        return False, "the claude CLI on this PC is not signed in (`claude auth status`: loggedIn false; run `claude auth login`)"
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return False, f"could not ask the claude CLI whether it is signed in ({type(exc).__name__}: {exc})"


def hypothesis(v: dict, cfg: dict, thumb: Path | None) -> str:
    prompt = (f"You study why YouTube videos in the niche '{cfg['niche']}' beat their channel's usual views.\n"
              f"Title: {v['title']}\nChannel: {v['channel']}\nViews: {v['views']} ({v['outlier_ratio']}x the channel's "
              f"median of {v['channel_median_views']})\nDescription (start): {v['description'][:600]}\n"
              f"Opening subtitles: {v['opening'][:600] or 'none'}\n"
              + (f"The thumbnail image is at {thumb}; read it.\n" if thumb else "No thumbnail image is available.\n")
              + "Write 1 to 3 short lines: a hypothesis about the hook, the title pattern and the thumbnail. "
                "No preamble, no headings, plain text only.")
    args = [shutil.which("claude") or "claude", "-p", prompt, "--model", cfg["model"]]
    if thumb:
        args += ["--allowedTools", "Read", "--add-dir", str(thumb.parent)]
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}
    r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300, env=env)
    out = (r.stdout or "").strip()
    if r.returncode or not out:
        raise RuntimeError(f"claude exited {r.returncode}: {(r.stderr or out)[:200]}")
    return "\n".join(out.splitlines()[:3])


# ------------------------------------------------------------------ notes
def safe_title(title: str) -> str:
    t = re.sub(r'[\\/:*?"<>|#^\[\]]', "", title)
    t = re.sub(r"\s+", " ", t).strip().rstrip(".")
    return t[:80].strip() or "Untitled"


def yaml_value(v) -> str:
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, (int, float)):
        return f"{v:g}" if isinstance(v, float) else str(v)
    if isinstance(v, list):
        return "[" + ", ".join(v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def write_note(v: dict, cfg: dict) -> Path:
    path = cfg["outliers"] / f"{safe_title(v['title'])} ({v['video_id']}).md"
    mine = ""
    if path.exists():                                     # keep the owner's own notes on a rewrite
        m = re.search(r"\n## My notes\n(.*)\Z", path.read_text(encoding="utf-8"), re.S)
        mine = m.group(1).strip() if m else ""
    fm = {k: v.get(k) for k in REQUIRED}
    fm["tags"] = TAGS + ([f"niche/{slug(cfg['niche'])}"] if cfg["niche"] else [])
    fm["transcript"] = bool(v.get("opening"))
    fm["source"] = "agent-reach"
    if v.get("rule"):
        fm["rule"] = v["rule"]
    lines = ["---", *[f"{k}: {yaml_value(val)}".rstrip() for k, val in fm.items()], "---", "",
             f"# {v['title']}", "", f"![thumbnail]({v['thumbnail_url']})" if v.get("thumbnail_url") else "", ""]
    if v.get("missing"):
        lines += ["## Blank fields", "", *[f"- **{k}**: {why}" for k, why in v["missing"].items()], ""]
    lines += ["## How it was measured", "",
              f"- Views {v['views']:,} / median {v['channel_median_views']:,} of the channel's other "
              f"{v['channel_sample_size']} recent uploads (its RSS feed) = **{v['outlier_ratio']}x**"
              + (f" (kept by the young rule: {v['rule_why']})" if v.get("rule") else ""),
              f"- Search query: {v['query']}", f"- Sources: {v['sources']}", "",
              "## Raw data", "", "### Title", "", v["title"], "", "### Description", "",
              *(["```text", v["description"], "```"] if v.get("description") else ["(empty)"]), "",
              f"### Opening subtitles (first {cfg['subtitle_seconds']} s)", ""]
    lines += (["```text", v["opening"], "```", f"_{v['opening_how']}_"] if v.get("opening")
              else [f"Not captured: {v.get('opening_why', 'unknown')}"]) + [""]
    lines += ["### Top comments", "", f"Not captured: {v['comments_why']}", "",
              "## Why it worked (hypothesis)", "",
              "> [!note] Hypothesis, not data", "> " + v["hypothesis"].replace("\n", "\n> "), "",
              "## My notes", "", mine, ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip("\n") + "\n", encoding="utf-8")
    return path


# ------------------------------------------------------------------ the run
def run(cfg: dict, limit: int | None) -> int:
    t0, now = time.time(), datetime.now(timezone.utc)
    today = date.today().isoformat()
    out: list[str] = []

    def say(msg: str) -> None:
        print(msg, flush=True)

    net = Net(cfg, lambda m: say(f"  {m}"))
    max_new = limit if limit is not None else cfg["max_new_per_run"]
    known = {fm.get("video_id", ""): p.stem for p, fm, _ in vault_notes(cfg)}
    state = load_state()
    skipped: list[str] = []
    rule_line = (f"kept when views / channel median >= {cfg['min_ratio']}; young rule: a video at most "
                 f"{cfg['young_days']} days old is kept at >= {cfg['young_min_ratio']}")
    say(f"Scout run {time.strftime('%Y-%m-%d %H:%M:%S')}: {len(cfg['queries'])} queries, {len(known)} notes already in Outliers/")
    say(f"Rule: {rule_line}")

    # 1. search
    hits: dict[str, dict] = {}
    searched = []
    for q in cfg["queries"]:
        try:
            data = net.reach(["youtube", "search", q, "--limit", str(cfg["search_limit"])])
        except (auditor.Paused, auditor.Blocked) as exc:
            rest = cfg["queries"][cfg["queries"].index(q):]
            searched += [f"{r} - not searched: {exc}" for r in rest]
            say(f"STOP search '{q}': {exc}")
            break
        except Exception as exc:
            searched.append(f"{q} - failed: {exc}")
            say(f"search '{q}' failed: {exc}")
            continue
        items = data.get("items") or []
        searched.append(f"{q} - {len(items)} hits")
        say(f"search '{q}': {len(items)} hits")
        for it in items:
            vid = video_id(it)
            raw = it.get("raw") if isinstance(it.get("raw"), dict) else {}
            if not vid:
                skipped.append(f"(no video ID) {it.get('title', '')} - not a video link: {it.get('url', '')}")
                continue
            if vid in hits:
                continue                                      # the same video from two queries: kept once
            hits[vid] = {"video_id": vid, "title": it.get("title") or "", "channel": it.get("author") or "",
                         "channel_id": raw.get("channel_id") or "", "views": raw.get("view_count"), "query": q}

    # 2. skip what is known
    candidates = []
    for vid, h in hits.items():
        c = state["checked"].get(vid)
        if vid in known:
            skipped.append(f"{vid} \"{h['title']}\" - duplicate ID: already saved as [[{known[vid]}]]")
        elif c and (now - datetime.fromisoformat(c["date"]).replace(tzinfo=timezone.utc)).days < cfg["recheck_days"]:
            skipped.append(f"{vid} \"{h['title']}\" - checked {c['date']}: {c['why']} (rechecked after {cfg['recheck_days']} days)")
        elif not h["channel_id"]:
            skipped.append(f"{vid} \"{h['title']}\" - fetch failed: the search result has no channel ID")
        elif not isinstance(h["views"], int):
            skipped.append(f"{vid} \"{h['title']}\" - fetch failed: the search result has no view count")
        else:
            candidates.append(h)
    candidates.sort(key=lambda h: h["views"], reverse=True)

    # 3. compare with the channel's own recent uploads
    channels: dict[str, dict | str] = {}
    keep = []
    for h in candidates:
        cid = h["channel_id"]
        if cid not in channels:
            if net.stopped:
                skipped.append(f"{h['video_id']} \"{h['title']}\" - not checked: {net.stopped}")
                continue
            if len(channels) >= cfg["max_channels_per_run"]:
                skipped.append(f"{h['video_id']} \"{h['title']}\" - not checked: {cfg['max_channels_per_run']} channel "
                               f"lookups per run reached (next run)")
                continue
            try:
                channels[cid] = parse_rss(net.get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}",
                                                  what=f"scout channel feed {cid}"))
            except (auditor.Paused, auditor.Blocked) as exc:
                channels[cid] = f"{exc}"
                say(f"STOP channel feed {cid}: {exc}")
            except Exception as exc:
                channels[cid] = f"{type(exc).__name__}: {exc}"
        ch = channels[cid]
        if isinstance(ch, str):
            skipped.append(f"{h['video_id']} \"{h['title']}\" - fetch failed (channel feed): {ch[:300]}")
            continue
        others = [u["views"] for u in ch["uploads"][:cfg["channel_sample"]] if u["id"] != h["video_id"] and u["views"] is not None]
        if len(others) < cfg["min_channel_sample"]:
            why = f"channel feed has only {len(others)} other uploads with views (needs {cfg['min_channel_sample']})"
            skipped.append(f"{h['video_id']} \"{h['title']}\" - {why}")
            state["checked"][h["video_id"]] = {"date": today, "why": why}
            continue
        median = statistics.median(others)
        mine = next((u for u in ch["uploads"] if u["id"] == h["video_id"]), None)
        ratio = round(h["views"] / median, 2) if median else float("inf")
        age = age_days(mine["published"], now) if mine else None
        h.update(channel=h["channel"] or ch["name"], channel_url=ch["url"] or f"https://www.youtube.com/channel/{cid}",
                 median=int(median), sample=len(others), ratio=ratio, age=age, feed=mine)
        if ratio >= cfg["min_ratio"]:
            keep.append(h)
            say(f"KEEP {h['video_id']} {ratio}x  {h['title'][:70]}")
        elif age is not None and age <= cfg["young_days"] and ratio >= cfg["young_min_ratio"]:
            h["rule"] = "young"
            h["rule_why"] = f"{age} days old (<= {cfg['young_days']}), {ratio}x (>= {cfg['young_min_ratio']})"
            keep.append(h)
            say(f"KEEP (young rule) {h['video_id']} {ratio}x at {age} days  {h['title'][:60]}")
        else:
            why = f"below ratio: {ratio}x (views {h['views']:,} / median {int(median):,} of {len(others)} uploads)"
            skipped.append(f"{h['video_id']} \"{h['title']}\" - {why}")
            state["checked"][h["video_id"]] = {"date": today, "why": why}
            say(f"below  {h['video_id']} {ratio}x  {h['title'][:70]}")
    keep.sort(key=lambda h: h["ratio"], reverse=True)
    for h in keep[max_new:]:
        skipped.append(f"{h['video_id']} \"{h['title']}\" - above ratio ({h['ratio']}x) but over max_new_per_run={max_new}; next run")
    keep = keep[:max_new]

    # 4. read each kept video, then its opening subtitles
    ready = []
    for h in keep:
        try:
            d = net.reach(["youtube", "read", h["video_id"]])
            item = (d.get("items") or [{}])[0]
            h["read"] = item
            ready.append(h)
        except (auditor.Paused, auditor.Blocked) as exc:
            skipped.append(f"{h['video_id']} \"{h['title']}\" - not read ({h['ratio']}x): {exc}")
            say(f"STOP read {h['video_id']}: {exc}")
        except Exception as exc:
            skipped.append(f"{h['video_id']} \"{h['title']}\" - fetch failed (read): {exc}")
    subs_left = cfg["max_subtitles_per_run"] if cfg["subtitles"] else 0
    for h in ready:
        if not cfg["subtitles"]:
            h["opening_why"] = "subtitles are turned off in [scout] (subtitles = false)"
            continue
        if subs_left <= 0:
            h["opening_why"] = f"this run's limit of {cfg['max_subtitles_per_run']} subtitle requests was reached"
            continue
        if net.stopped:
            h["opening_why"] = f"not requested: {net.stopped}"
            continue
        subs_left -= 1
        try:
            d = net.reach(["youtube", "subtitle", h["video_id"], "--lang", cfg["subtitle_lang"]])
            (Path(tempfile.gettempdir()) / f"scout_subtitle_{h['video_id']}.json").write_text(
                json.dumps(d, ensure_ascii=False), encoding="utf-8")    # kept for checking the parser
            h["opening"], h["opening_how"] = opening(d, cfg["subtitle_seconds"])
            if not h["opening"]:
                h["opening_why"] = "Agent Reach returned no subtitle text"
        except (auditor.Paused, auditor.Blocked) as exc:
            h["opening_why"] = f"blocked: {exc}"
            say(f"STOP subtitle {h['video_id']}: {exc}")
        except Exception as exc:
            h["opening_why"] = f"fetch failed: {exc}"

    # 5. hypothesis and notes (no network except the thumbnail for Claude)
    can_claude, claude_why = claude_status() if cfg["hypothesis"] else (False, "hypothesis = false in [scout]")
    saved = []
    for h in ready:
        item, raw = h["read"], h["read"].get("raw") if isinstance(h["read"].get("raw"), dict) else {}
        views = raw.get("view_count") if isinstance(raw.get("view_count"), int) else h["views"]
        ratio = round(views / h["median"], 2)
        published = (h["feed"] or {}).get("published") or item.get("published_at") or ""
        age = age_days(published, now) if published else None
        thumb_url = (h["feed"] or {}).get("thumbnail") or f"https://i.ytimg.com/vi/{h['video_id']}/hqdefault.jpg"
        v = {"video_id": h["video_id"], "url": f"https://www.youtube.com/watch?v={h['video_id']}",
             "title": item.get("title") or h["title"], "channel": item.get("author") or h["channel"],
             "channel_url": h["channel_url"], "subscribers": None, "views": views,
             "likes": raw.get("like_count") if isinstance(raw.get("like_count"), int) else None,
             "comments_count": None, "published": published[:10], "age_days": age,
             "views_per_day": round(views / age) if age else None, "channel_median_views": h["median"],
             "channel_sample_size": h["sample"], "outlier_ratio": ratio, "thumbnail_url": thumb_url,
             "query": h["query"], "found": today, "description": item.get("text") or "",
             "opening": h.get("opening", ""), "opening_how": h.get("opening_how", ""),
             "opening_why": h.get("opening_why", ""), "rule": h.get("rule"), "rule_why": h.get("rule_why", ""),
             "comments_why": "Agent Reach's YouTube channel has no comments action (its actions are read, search, "
                             "subtitle, transcribe)",
             "sources": "Agent Reach youtube search (views, channel ID), youtube read (title, channel, date, likes, "
                        "description)" + (", youtube subtitle" if h.get("opening") else "")
                        + "; channel's public RSS feed (recent uploads' views"
                        + (", this video's publish time and thumbnail)" if h["feed"] else ")")}
        v["missing"] = {"subscribers": "Agent Reach's youtube search and read return no subscriber count",
                        "comments_count": "Agent Reach's youtube search and read return no comment count"}
        if v["likes"] is None:
            v["missing"]["likes"] = "Agent Reach's youtube read returned no like count for this video"
        if not published:
            v["missing"].update(published="neither youtube read nor the channel feed gave a date",
                                age_days="no publish date", views_per_day="no publish date")
        if not h["feed"]:
            v["missing"]["thumbnail_url"] = ("not blank: the video is not in the channel's last 15 uploads, so the "
                                             "address is YouTube's standard thumbnail address for this ID")
        if ratio < cfg["min_ratio"] and not v["rule"]:
            skipped.append(f"{h['video_id']} \"{v['title']}\" - below ratio after the fresh read: {ratio}x")
            continue
        if can_claude:
            thumb = None
            try:
                tmp = Path(tempfile.mkdtemp(prefix="scout_thumb_"))
                thumb = tmp / f"{h['video_id']}.jpg"
                thumb.write_bytes(net.get(thumb_url, what=f"scout thumbnail {h['video_id']}"))
            except Exception as exc:
                thumb = None
                say(f"thumbnail {h['video_id']} not fetched: {exc}")
            try:
                v["hypothesis"] = hypothesis(v, cfg, thumb)
            except Exception as exc:
                v["hypothesis"] = f"not written: {exc}"
        else:
            v["hypothesis"] = f"not written: {claude_why}"
        path = write_note(v, cfg)
        saved.append((path.stem, v))
        state["checked"].pop(h["video_id"], None)
        say(f"SAVED {path.name}")
    save_state(state)

    # 6. run log
    took = time.time() - t0
    lines = [f"## Run {time.strftime('%H:%M:%S', time.localtime(t0))} - {time.strftime('%H:%M:%S')}", "",
             f"- Started {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(t0))}, ended "
             f"{time.strftime('%Y-%m-%d %H:%M:%S')} ({took / 60:.1f} min)",
             f"- Rule: {rule_line}", f"- Public-lane requests used: {net.used} (budget {cfg['max_requests']})",
             f"- Hits found: {len(hits)} unique videos; channels compared: "
             f"{len([c for c in channels.values() if not isinstance(c, str)])}",
             f"- Saved: {len(saved)}" + (f"; stopped early: {net.stopped}" if net.stopped else ""), "",
             "### Queries searched", "", *([f"- {s}" for s in searched] or ["- none"]), "",
             "### Saved", "", *([f"- [[{stem}]] - {v['outlier_ratio']}x, {v['views']:,} views"
                                 + (" (young rule)" if v.get("rule") else "") for stem, v in saved] or ["- none"]), "",
             "### Skipped", "", *([f"- {s}" for s in skipped] or ["- none"]), ""]
    log = cfg["log_dir"] / f"Scout {today}.md"
    log.parent.mkdir(parents=True, exist_ok=True)
    if not log.exists():
        log.write_text(f"---\ntitle: \"Scout {today}\"\ntags: [viral-research, viral-research/log]\n---\n\n"
                       f"# Scout {today}\n\nOne section per run of `python -m agentwhip.scout`.\n", encoding="utf-8")
    with log.open("a", encoding="utf-8") as f:
        f.write("\n" + "\n".join(lines))
    say(f"Done in {took / 60:.1f} min: {len(hits)} hits, {len(saved)} saved, {len(skipped)} skipped, "
        f"{net.used} public-lane requests. Log: {log.name}")
    for s in skipped:
        say(f"  skipped: {s}")
    return 0


# ------------------------------------------------------------------ --check
def check(cfg: dict) -> int:
    notes = vault_notes(cfg)
    rows, ok_all, seen = [], True, {}
    for p, fm, text in notes:
        vid = fm.get("video_id", "")
        problems = [f"missing {k}" for k in REQUIRED if k not in fm]
        if vid in seen:
            problems.append(f"duplicate video_id (also {seen[vid]})")
        seen[vid] = p.name
        try:
            ratio = float(fm.get("outlier_ratio", ""))
        except ValueError:
            ratio = None
        if ratio is None:
            problems.append("outlier_ratio is not a number")
        elif ratio < cfg["min_ratio"] and fm.get("rule") != "young":
            problems.append(f"outlier_ratio {ratio} < {cfg['min_ratio']} and no young rule")
        if fm.get("rule") == "young":
            try:
                if float(fm.get("age_days", "")) > cfg["young_days"]:
                    problems.append(f"young rule but age_days {fm['age_days']} > {cfg['young_days']}")
            except ValueError:
                problems.append("young rule but no age_days")
        if "\n## Why it worked (hypothesis)\n" not in text or "Hypothesis, not data" not in text:
            problems.append("hypothesis section missing or not labelled")
        if "\n## Raw data\n" not in text:
            problems.append("no Raw data section")
        ok_all &= not problems
        rows.append((vid or "?", ratio, "PASS" if not problems else "FAIL", "; ".join(problems) or "-", p.name))
    print(f"Outliers notes: {len(notes)} in {cfg['outliers']}")
    print(f"{'video_id':<13}{'ratio':>8}  {'result':<6} problems / note")
    for vid, ratio, res, prob, name in rows:
        print(f"{vid:<13}{ratio if ratio is not None else '-':>8}  {res:<6} {prob} | {name}")
    if not notes:
        print("FAIL: no notes to check")
        ok_all = False
    print("CHECK", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m agentwhip.scout", description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True)
    ap.add_argument("--check", action="store_true", help="check the Outliers notes and exit 0 (pass) or 1 (fail)")
    ap.add_argument("--limit", type=int, help="save at most N new notes this run (overrides max_new_per_run)")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    cfg = load(a.config)
    return check(cfg) if a.check else run(cfg, a.limit)


if __name__ == "__main__":
    sys.exit(main())
