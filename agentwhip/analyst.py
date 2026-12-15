"""Video analyst: goes through every video the watchdog reads and files what it learns.

For each video it writes one note in  <vault folder>/Videos  and, across all of
them, one summary in  <vault folder>/Performance/What performs best.md.

It reports only what it can retrieve. Per video that is:

    views, likes          from the channel feed (or the YouTube API with a key)
    comments              only with a YouTube API key
    retention, shares     never: platforms show these to the video's owner only
    what the video does   from its title and description text. The agent does
                          not see the picture or hear the sound.

Everything derived is labelled as such: views per day, like rate, and how a
video did against its own channel's typical video. Patterns in the summary are
correlations across the videos read, not proof of cause.
"""
from __future__ import annotations

import json
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path

NA = "not available"
WHY_NA = {
    "likes": "this source does not publish likes",
    "comments": "needs a YouTube API key (set YOUTUBE_API_KEY and use a youtube_search or youtube_videos source)",
    "retention": "only the video's owner can see retention, in their own analytics",
    "shares": "only the video's owner can see shares, in their own analytics",
    "views": "this source does not publish views (a single-video link needs a YouTube API key)",
}
EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")


def _words(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", text)


def measure(item: dict, now: datetime) -> dict:
    """The numbers for one video: retrieved ones as they are, derived ones computed, missing ones None."""
    m = {"views": item.get("views"), "likes": item.get("likes"), "comments": item.get("comments"),
         "age_days": None, "views_per_day": None, "like_rate": None, "comment_rate": None}
    try:
        published = datetime.fromisoformat(item["date"].replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        m["age_days"] = max((now - published).total_seconds() / 86400, 0.05)
    except (ValueError, KeyError, AttributeError):
        pass
    if m["views"] and m["age_days"]:
        m["views_per_day"] = m["views"] / m["age_days"]
    if m["views"] and m["likes"] is not None:
        m["like_rate"] = 100 * m["likes"] / m["views"]
    if m["views"] and m["comments"] is not None:
        m["comment_rate"] = 100 * m["comments"] / m["views"]
    return m


def observe(item: dict) -> dict:
    """What can be read off the title and description, with no judgement."""
    title, script = item["title"], re.sub(r"#\w+", "", item.get("text") or "").strip()
    first = re.split(r"(?<=[.!?])\s+", script, maxsplit=1)[0][:220] if script else ""
    opener = " ".join(w.lower() for w in _words(title)[:3])
    return {
        "opener": opener, "hook": first, "script_words": len(_words(script)),
        "title_words": len(_words(title)), "emoji": bool(EMOJI.search(item.get("raw", title))),
        "ellipsis": "..." in title or "…" in title,
        "numbered": bool(re.search(r"\b(part|ep\.?|episode)\s*\d+|\b\d+\s*$", title, re.I)),
        "narrator": bool(re.search(r"\bmy name is\b|\bi'?m \d+\b", script, re.I)),
        "rule": bool(re.search(r"\b(nobody|no one|never|everyone|every|always|must|not allowed)\b", title + " " + first, re.I)),
        "hashtags": re.findall(r"#\w+", item.get("raw", "") + " " + (item.get("text") or "")),
    }


FEATURES = {  # key -> (how the summary words it)
    "emoji": "an emoji in the title", "ellipsis": 'a title that trails off with "..."',
    "numbered": "a numbered title (part, episode or sequel)", "narrator": "a first-person narrator who introduces themself",
    "rule": "a rule stated in the title or first line (nobody, never, every...)",
}

CONTENT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["videos"],
    "properties": {"videos": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["number", "hook_type", "structure", "payoff", "elements"],
        "properties": {"number": {"type": "integer"}, "hook_type": {"type": "string"},
                       "structure": {"type": "array", "items": {"type": "string"}},
                       "payoff": {"type": "string"}, "elements": {"type": "array", "items": {"type": "string"}}}}}},
}
CONTENT_SYSTEM = """\
You analyse short-form videos for a creator, from each video's title and description text only. \
You cannot see or hear the video, so describe only what the text supports and say "not stated in \
the text" where it gives nothing. For each numbered video give: hook_type (how the opening line \
earns attention, in a few words), structure (the story beats in order, one short phrase each), \
payoff (how it ends or what it leaves open), and elements (concrete, reusable techniques present \
in the text, such as a stated rule, a child narrator, a countdown or a cliffhanger). Do not guess \
at visuals, music, pacing or performance numbers."""


def read_content(items: list[dict], model: str) -> dict:
    """Optional: Claude reads every title and description and names the hook, beats, payoff and techniques."""
    import anthropic
    listing = "\n\n".join(f"<video number=\"{i}\">\nTitle: {it['title']}\nDescription: {(it.get('text') or 'none')[:1200]}\n</video>"
                          for i, it in enumerate(items))
    out = {}
    with anthropic.Anthropic().messages.stream(
        model=model, max_tokens=32000, system=CONTENT_SYSTEM, messages=[{"role": "user", "content": listing}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": CONTENT_SCHEMA}},
    ) as stream:
        response = stream.get_final_message()
    if response.stop_reason != "end_turn":
        raise RuntimeError(f"content analysis stopped early ({response.stop_reason})")
    for v in json.loads(next(b.text for b in response.content if b.type == "text"))["videos"]:
        if 0 <= v["number"] < len(items):
            out[items[v["number"]]["url"]] = v
    return out


def _n(value, digits=0, suffix=""):
    return NA if value is None else f"{value:,.{digits}f}{suffix}"


def _safe(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "", title).strip().rstrip(".")[:90] or "Untitled video"


def run(root: Path, items: list[dict], niche: str, styles: dict[str, str], content: dict, today: str, now: datetime) -> dict:
    """Write one note per video and the cross-video summary. Returns counts for the log."""
    rows = [{"item": it, "m": measure(it, now), "o": observe(it), "c": content.get(it["url"])} for it in items]
    by_source: dict[str, list] = {}
    for r in rows:
        by_source.setdefault(r["item"]["source"], []).append(r)
    typical = {s: statistics.median([r["m"]["views"] for r in rs if r["m"]["views"]] or [0]) for s, rs in by_source.items()}
    for r in rows:
        base = typical[r["item"]["source"]]
        r["vs"] = r["m"]["views"] / base if r["m"]["views"] and base else None

    folder = root / "Videos"
    folder.mkdir(parents=True, exist_ok=True)
    names, created, updated = {}, 0, 0
    for r in rows:
        it, m, o, c = r["item"], r["m"], r["o"], r["c"]
        vid = re.sub(r"[^A-Za-z0-9_-]", "", it["url"].rstrip("/").split("/")[-1].split("=")[-1])[-11:]
        name = f"{_safe(it['title'])} ({vid})"            # the id keeps two videos with one title apart
        names[it["url"]] = name
        path = folder / f"{name}.md"
        mine = ""
        if path.exists():                                 # keep whatever the user wrote under "My notes"
            old = path.read_text(encoding="utf-8")
            hit = re.search(r"## My notes\n(.*?)\n## Related", old, re.S)
            mine = hit.group(1).strip("\n") if hit else ""
            updated += 1
        else:
            created += 1
        style = styles.get(it["source"])
        platform = next((p for h, p in (("youtu", "youtube"), ("tiktok", "tiktok"), ("instagram", "instagram")) if h in it["url"]), "other")
        drivers = []
        if r["vs"] is not None:
            drivers.append(f"It has {r['vs']:.1f}x the views of a typical recent video from {it['source']} "
                           f"(typical: {typical[it['source']]:,.0f}).")
        drivers += [f"It has {FEATURES[k]}." for k in FEATURES if o[k]]
        if c:
            drivers += [f"Technique in the text: {e}" for e in c["elements"]]
        body = [
            "---", f'title: "{_safe(it["title"])}"', "type: video",
            f"tags: [viral-research, viral-research/video, platform/{platform}]",
            f'channel: "{it["source"]}"', f"url: {it['url']}", f"published: {(it.get('date') or NA)[:10]}",
            f"measured: {today}", f"views: {m['views'] if m['views'] is not None else ''}",
            f"likes: {m['likes'] if m['likes'] is not None else ''}",
            f"comments: {m['comments'] if m['comments'] is not None else ''}",
            f"like_rate: {round(m['like_rate'], 2) if m['like_rate'] is not None else ''}",
            f"views_per_day: {round(m['views_per_day']) if m['views_per_day'] is not None else ''}",
            f"vs_channel: {round(r['vs'], 2) if r['vs'] is not None else ''}", "---", "",
            f"# {_safe(it['title'])}", "", f"[Watch it]({it['url']}) - {it['source']}", "",
            "## Numbers", "", f"Measured {today}. Retrieved figures are as published; the rest are worked out from them.", "",
            "| Metric | Value | Where it comes from |", "|---|---|---|",
            f"| Views | {_n(m['views'])} | {'retrieved' if m['views'] is not None else WHY_NA['views']} |",
            f"| Likes | {_n(m['likes'])} | {'retrieved' if m['likes'] is not None else WHY_NA['likes']} |",
            f"| Comments | {_n(m['comments'])} | {'retrieved' if m['comments'] is not None else WHY_NA['comments']} |",
            f"| Retention | {NA} | {WHY_NA['retention']} |",
            f"| Shares | {NA} | {WHY_NA['shares']} |",
            f"| Views per day | {_n(m['views_per_day'])} | worked out: views / days since publishing ({_n(m['age_days'], 1)} days) |",
            f"| Like rate | {_n(m['like_rate'], 2, '%')} | worked out: likes / views |",
            f"| Against its channel | {_n(r['vs'], 1, 'x')} | worked out: views / the channel's median recent views |", "",
            "## What it does", "", f"- Opening line: {o['hook'] or 'no description text to read'}",
            *([f"- Hook: {c['hook_type']}", f"- Ending: {c['payoff']}"] if c else []), "",
            "## Structure", "",
            *([f"{i + 1}. {beat}" for i, beat in enumerate(c["structure"])] if c else
              ["- Story beats: not analysed (needs Claude; the simple analyser reads only the surface)"]),
            f"- Title: {o['title_words']} words, opens with \"{o['opener']}\"",
            f"- Description text: {o['script_words']} words",
            f"- Hashtags: {' '.join(dict.fromkeys(o['hashtags'])) or 'none'}", "",
            "## What seems to drive it", "", "Observations, not proof.", "", *[f"- {d}" for d in drivers or ["Nothing stands out in what could be read."]], "",
            "## My notes", "", mine, "", "## Related", "",
            *([f"- [[{style}]]"] if style else []), "- [[What performs best]]", ""]
        try:                       # keep the transcript shorts/references.py added (it is last in the note)
            old = path.read_text(encoding="utf-8")
            if "\n## Transcript" in old:
                body.append(old[old.index("\n## Transcript") + 1:].rstrip("\n") + "\n")
        except OSError:
            pass
        path.write_text("\n".join(body), encoding="utf-8")

    # ---- the cross-video summary
    link = lambda r: f"[[{names[r['item']['url']]}\\|{_safe(r['item']['title'])[:60]}]]"
    table = lambda rs, cols: ["| Video | Channel | " + " | ".join(c[0] for c in cols) + " |", "|---|---|" + "---|" * len(cols),
                              *[f"| {link(r)} | {r['item']['source']} | " + " | ".join(c[1](r) for c in cols) + " |" for r in rs]]
    have = lambda key, src="m": [r for r in rows if (r[src][key] if src == "m" else r[key]) is not None]
    top = lambda rs, f: sorted(rs, key=f, reverse=True)[:10]
    out = ["---", 'title: "What performs best"', "type: performance-summary", "tags: [viral-research, viral-research/performance]",
           f"updated: {today}", f"videos: {len(rows)}", "---", "", "# What performs best", "",
           f"From {len(rows)} videos across {len(by_source)} sources, measured {today}. Niche: {niche or 'not stated'}.", "",
           "> [!note] How to read this", "> Views, likes and comments are the published figures. Retention and shares are not public, so they are not here.",
           "> Patterns compare each video with its own channel's typical video, so a big channel does not drown out a small one.",
           "> They are correlations in this set of videos, not proof of cause.", "",
           "## Most views", "", *table(top(have("views"), lambda r: r["m"]["views"]),
                                        [("Views", lambda r: _n(r["m"]["views"])), ("Views/day", lambda r: _n(r["m"]["views_per_day"])), ("vs channel", lambda r: _n(r["vs"], 1, "x"))]), "",
           "## Fastest growing", "", "Views per day since publishing.", "",
           *table(top(have("views_per_day"), lambda r: r["m"]["views_per_day"]),
                  [("Views/day", lambda r: _n(r["m"]["views_per_day"])), ("Age (days)", lambda r: _n(r["m"]["age_days"], 1))]), ""]
    liked = [r for r in have("like_rate") if r["m"]["views"] >= 10000]
    out += ["## Most liked for their size", "", "Like rate among videos with at least 10,000 views.", "",
            *(table(top(liked, lambda r: r["m"]["like_rate"]), [("Like rate", lambda r: _n(r["m"]["like_rate"], 2, "%")), ("Likes", lambda r: _n(r["m"]["likes"]))])
              if liked else [f"Likes: {NA} for these sources."]), ""]
    talked = have("comment_rate")
    out += ["## Most commented", "",
            *(table(top(talked, lambda r: r["m"]["comment_rate"]), [("Comments", lambda r: _n(r["m"]["comments"])), ("Per 100 views", lambda r: _n(r["m"]["comment_rate"], 2))])
              if talked else [f"Comments: {NA}. {WHY_NA['comments'][0].upper() + WHY_NA['comments'][1:]}."]), "",
            "## Retention and shares", "", f"{NA.capitalize()}: {WHY_NA['retention']}. For your own channel, export them from YouTube Studio and add them to that video's note.", "",
            "## By source", "", "| Source | Videos | Median views | Median like rate |", "|---|---|---|---|"]
    for s, rs in by_source.items():
        rates = [r["m"]["like_rate"] for r in rs if r["m"]["like_rate"] is not None]
        out.append(f"| {('[[' + styles[s] + chr(92) + '|' + s + ']]') if s in styles else s} | {len(rs)} | {_n(typical[s] or None)} | {_n(statistics.median(rates) if rates else None, 2, '%')} |")
    scored = [r for r in rows if r["vs"] is not None]
    out += ["", "## Patterns", "", "How videos with a trait did against their own channel's typical video (1.0x = typical). Needs at least 3 videos with and 3 without.", "",
            "| Trait | Videos with it | Median with | Median without |", "|---|---|---|---|"]
    found = []
    def compare(label, test):
        yes, no = [r["vs"] for r in scored if test(r)], [r["vs"] for r in scored if not test(r)]
        if len(yes) >= 3 and len(no) >= 3:
            a, b = statistics.median(yes), statistics.median(no)
            out.append(f"| {label} | {len(yes)} | {a:.1f}x | {b:.1f}x |")
            found.append((a / b if b else 0, label, a, b, len(yes)))
    for key, label in FEATURES.items():
        compare(label.capitalize(), lambda r, k=key: r["o"][k])
    compare("A short title (5 words or fewer)", lambda r: r["o"]["title_words"] <= 5)
    compare("A longer description (60 words or more)", lambda r: r["o"]["script_words"] >= 60)
    openers = {}
    for r in scored:
        openers.setdefault(r["o"]["opener"], []).append(r)
    for opener, rs in openers.items():
        if len(rs) >= 3 and opener:
            compare(f'Title opens with "{opener}"', lambda r, o=opener: r["o"]["opener"] == o)
    if not found:
        out.append("| Not enough videos with view counts yet | | | |")
    out += ["", "## Takeaways", ""]
    best = sorted((f for f in found if f[0] >= 1.25), reverse=True)[:3]
    worst = sorted(f for f in found if 0 < f[0] <= 0.8)[:2]
    out += [f"- Videos with **{l.lower()}** did better: {a:.1f}x typical against {b:.1f}x without ({n} videos)." for _, l, a, b, n in best]
    out += [f"- Videos with **{l.lower()}** did worse: {a:.1f}x typical against {b:.1f}x without ({n} videos)." for _, l, a, b, n in worst]
    if not best and not worst:
        out.append("- No trait separates the stronger videos from the weaker ones in this set yet.")
    out.append("")
    (root / "Performance").mkdir(parents=True, exist_ok=True)
    (root / "Performance" / "What performs best.md").write_text("\n".join(out), encoding="utf-8")
    return {"videos": len(rows), "created": created, "updated": updated, "patterns": len(found)}
