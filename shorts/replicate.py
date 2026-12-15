"""Research a linked account or video and write the owner's own version of it (run by the Writer agent).

    python shorts/replicate.py <link id>        (the review page's Links section queues this)

  1. Research: reads the link through Agent Reach (YouTube through the Auditor, so it is paced and
     stops on a block instead of pushing on). For a YouTube channel it also reads its newest uploads
     and the captions of its two most-watched ones. A platform that needs sign-in stops here with
     status "needs_signin"; TikTok and other sites Agent Reach has no reader for are read as a web page.
  2. Write: Claude studies everything about it (hook, beats, pacing, length, packaging, why it works)
     and writes a NEW original Short that follows the same beats in the owner's style: the vault's
     style notes, "What performs best", the shot library and the owner's own notes on the link.
     Hook and title are scored; a weak or broken answer gets one rewrite told exactly what was wrong.
  3. Save: the research and the new script go into the link's vault note; the script is also saved as
     runtime/links/<id>/story.json, in the same format the video pipeline renders.
Nothing is rendered or posted here.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "shorts"))
from agentwhip import auditor, links, watchdog as wd   # noqa: E402
import redo                                             # noqa: E402  (the Writer's Claude call, checks and scores)

LOGIN_CODES = ("NEED_LOGIN", "NOT_ADDED", "NEEDS_LOGIN", "NEEDS_SETUP")


def say(msg: str) -> None:
    print(f"[Writer] {msg}", flush=True)


class NeedsSignIn(RuntimeError):
    pass


def reach(args: list[str], timeout: float = 180) -> list[dict]:
    try:
        return wd._reach_paced(args, timeout)
    except RuntimeError as exc:
        if any(c in str(exc) for c in LOGIN_CODES):
            raise NeedsSignIn(str(exc)) from None
        raise


def item_text(items: list[dict], limit: int = 6000) -> str:
    out = []
    for it in items:
        if isinstance(it, str):
            out.append(it)
            continue
        head = " | ".join(str(it[k]) for k in ("title", "author", "published_at", "url") if it.get(k))
        raw = it.get("raw") or {}
        stats = ", ".join(f"{k} {raw[k]}" for k in ("view_count", "like_count", "comment_count", "duration", "follower_count")
                          if isinstance(raw, dict) and raw.get(k) not in (None, ""))
        out.append("\n".join(x for x in (head, stats, str(it.get("text") or "")) if x))
    return "\n\n".join(out)[:limit]


# ---------------------------------------------------------------- 1. research
def youtube_channel(url: str) -> list[str]:
    page = wd._get(url).decode("utf-8", "replace")
    m = re.search(r'"(?:externalId|channelId)":"(UC[\w-]{22})"', page) or re.search(r"channel_id=(UC[\w-]{22})", page)
    if not m:
        raise RuntimeError("could not find the channel id on its YouTube page")
    title = re.search(r'<meta property="og:title" content="([^"]*)"', page)
    about = re.search(r'<meta property="og:description" content="([^"]*)"', page)
    videos = wd.read_rss({"url": f"https://www.youtube.com/feeds/videos.xml?channel_id={m.group(1)}", "name": url})
    parts = [f"CHANNEL: {title.group(1) if title else url}\nABOUT: {about.group(1) if about else ''}",
             "NEWEST UPLOADS (title | date | views):\n" + "\n".join(
                 f"- {v['title']} | {v['date'][:10]} | {v.get('views') or '?'}" for v in videos[:15])]
    for v in sorted(videos, key=lambda v: v.get("views") or 0, reverse=True)[:2]:
        parts.append(f"CAPTIONS OF ITS TOP VIDEO '{v['title']}':\n" + youtube_captions(v["url"]))
    return parts


def youtube_captions(url: str) -> str:
    try:
        return item_text(reach(["youtube", "subtitle", url, "--lang", "en"]), 5000) or "(no captions)"
    except (NeedsSignIn, RuntimeError, auditor.Paused, auditor.Blocked) as exc:
        return f"(captions not available: {exc})"


def research(item: dict) -> str:
    p, kind, url = item["platform"], item["kind"], item["url"]
    handle = item["label"].lstrip("@")
    parts: list[str] = []
    if p == "youtube":
        if kind == "account":
            parts += youtube_channel(url)
        else:
            parts.append("VIDEO DETAILS:\n" + item_text(reach(["youtube", "read", url])))
            parts.append("CAPTIONS (what is said):\n" + youtube_captions(url))
    elif p == "twitter":
        if kind == "account":
            parts.append("PROFILE:\n" + item_text(reach(["twitter", "profile", handle])))
            parts.append("RECENT POSTS:\n" + item_text(reach(["twitter", "tweets", handle, "--limit", "15"])))
        else:
            parts.append("POST AND REPLIES:\n" + item_text(reach(["twitter", "thread", url])))
    elif p == "instagram" and kind == "account":
        parts.append("PROFILE:\n" + item_text(reach(["instagram", "profile", handle])))
        parts.append("RECENT POSTS:\n" + item_text(reach(["instagram", "posts", handle, "--limit", "12"])))
    elif p == "facebook" and kind == "account":
        parts.append("PROFILE:\n" + item_text(reach(["facebook", "profile", handle])))
    elif p == "reddit" and kind == "video":
        parts.append("POST AND TOP COMMENTS:\n" + item_text(reach(["reddit", "read", url])))
    elif p == "reddit" and item["key"].startswith("reddit:account:r/"):
        parts.append("NEWEST POSTS IN THE COMMUNITY:\n" + item_text(reach(["reddit", "subreddit", handle, "--limit", "15"])))
    elif p in ("bilibili", "xiaohongshu"):
        parts.append("DETAILS:\n" + item_text(reach([p, "read", url])))
    if not parts:   # TikTok, Instagram reels, Threads and any other site: read the page itself
        parts.append(f"THE PAGE (read as text; Agent Reach has no {item['platform_name']} reader for this):\n"
                     + item_text(reach(["web", "read", url]), 8000))
    text = "\n\n".join(parts).strip()
    if len(re.sub(r"\W", "", text)) < 80:
        raise RuntimeError("Agent Reach returned almost nothing for this link")
    return text


# ---------------------------------------------------------------- 2. write
def _swarm_brief() -> str:
    """What the revenue swarm learned from the owner's posted videos (shared by every writing agent)."""
    try:
        from agentwhip.swarm import knowledge
        return knowledge.brief()
    except Exception as exc:   # noqa: BLE001  a missing knowledge base must not stop the writer
        return f"(not available: {exc})"


def build_prompt(item: dict, found: str, owner_notes: str) -> str:
    vault = links.VAULT
    styles = "\n\n".join(f"### {p.stem}\n{redo.read(p, 2500)}" for p in sorted((vault / "Styles").glob("*.md")))
    what = ("an ACCOUNT: study its format as a whole (what every video has in common) and write one new Short in that format"
            if item["kind"] == "account" else "ONE VIDEO/POST: study it beat by beat and write a new Short that follows the same beats")
    shots = "\n".join("  shot " + s for s in redo.SHOTS)
    return f"""You are the Writer agent of a small YouTube Shorts / TikTok studio making blocky low-poly dungeon horror Shorts with "dungeon rule" stories.
The owner wants you to replicate {item['platform_name']} {item['url']}. It is {what}.
"Replicate" means: take EVERYTHING that makes it work (hook, story beats, pacing, length, twist, ending, title and packaging, the feeling it leaves) and rebuild it in the OWNER'S style with the owner's world, characters and shots.

WHAT AGENT REACH FOUND ABOUT IT:
{found[:14000]}

THE OWNER'S OWN NOTES ON THIS LINK (follow them):
{owner_notes or '(none)'}

WHAT PERFORMS BEST ON THE OWNER'S CHANNEL:
{redo.read(vault / 'Performance' / 'What performs best.md', 4000)}

WHAT EARNS ON THE OWNER'S OWN CHANNEL (the revenue swarm's shared knowledge; double down on it):
{_swarm_brief()}

THE OWNER'S STYLE NOTES:
{styles or '(none yet)'}

RULES
- Your script is ORIGINAL: same structure and beats, new story, new wording. Never copy its title, lines, names or exact jokes.
- 8 to 12 narration lines, first person, by a named narrator. 60-90 seconds read aloud: 8-22 words a line.
- Each line picks ONE shot from this list (shots can repeat):
{shots}
- Each line has "mood" for "hero" and (if on screen) "brother": neutral, happy, sad, scared, shocked, angry or determined. "with": ["brother"] puts the brother in hall, walk, square, stairs_down, dark or gate shots.
- Line 1 is the hook: a rule, a number and "you". Each caption: the 1-3 key words of the line in CAPITALS.
- Title: at most 50 characters, with a number or a "Never ..." rule. No emoji, hashtags or game brand names.
- If the research is thin, say so in "research" instead of inventing facts about the original.
Reply with ONE JSON object and nothing else:
{{"research": {{"summary": "what it is, in 2-3 sentences", "hook": "how it opens and why that grabs", "structure": ["beat 1", "beat 2", "..."], "pacing_and_length": "...", "packaging": "title, thumbnail, captions", "audience_and_topic": "...", "why_it_works": "...", "take_and_avoid": "what to copy in spirit, what not to"}},
 "title": "...", "lines": [{{"text": "...", "shot": "hall", "with": ["brother"], "mood": {{"hero": "scared", "brother": "neutral"}}, "caption": "..."}}],
 "how_it_maps": "one or two sentences: which of its beats each part of your version follows"}}"""


def write(item: dict, found: str, owner_notes: str) -> tuple[dict, int, int]:
    prompt = build_prompt(item, found, owner_notes)
    best, bad, story = None, [], None
    for attempt in (1, 2):
        story = None
        try:
            story = redo.parse(redo.ask_claude(prompt))
            bad = redo.problems(story) + ([] if isinstance(story.get("research"), dict) else ['"research" is missing'])
        except ValueError as exc:
            bad = [f"the reply was not usable JSON ({exc})"]
        if not bad:
            for ln in story["lines"]:
                ln["caption"] = str(ln.get("caption", "")).upper()
            hook = redo.score("yt-script/hookscore.py", "--hook", story["lines"][0]["text"], r"VERDICT\s+(\d+)")
            title = redo.score("yt-package/title.py", "--title", story["title"], r"score\s+(\d+)/100")
            say(f"attempt {attempt}: '{story['title']}' hook {hook}, title {title}")
            if best is None or hook > best[1]:
                best = (story, hook, title)
            if hook >= 50 and title >= 80:
                return story, hook, title
            bad = ([f"the hook scored {hook}/100 (needs 50+): add a number, 'you', and an open consequence"] if hook < 50 else []) + \
                  ([f"the title scored {title}/100 (needs 80+): shorter, with a number"] if title < 80 else [])
        else:
            say(f"attempt {attempt} was not usable: {'; '.join(bad)}")
        prompt += "\n\nYOUR LAST ANSWER WAS NOT GOOD ENOUGH:\n- " + "\n- ".join(bad) + \
                  ("\nIt was:\n" + json.dumps(story, ensure_ascii=False) if story else "") + "\nFix exactly these problems."
    if best:
        return best
    raise RuntimeError("Claude's answer did not follow the rules twice: " + "; ".join(bad))


# ---------------------------------------------------------------- 3. save
def research_md(r: dict, found: str) -> str:
    def para(k, title):
        v = r.get(k)
        return f"**{title}:** {v}\n" if v else ""
    beats = "".join(f"{i}. {b}\n" for i, b in enumerate(r.get("structure") or [], 1))
    return (f"_Written by the Writer agent. Sources: Agent Reach ({len(found)} characters read)._\n\n"
            + para("summary", "What it is") + "\n" + para("hook", "Hook") + "\n"
            + (f"**Beats:**\n{beats}\n" if beats else "")
            + para("pacing_and_length", "Pacing and length") + "\n" + para("packaging", "Packaging") + "\n"
            + para("audience_and_topic", "Audience and topic") + "\n" + para("why_it_works", "Why it works") + "\n"
            + para("take_and_avoid", "Take and avoid"))


def version_md(story: dict, hook: int, title: int, path: Path) -> str:
    lines = "\n".join(f"{i}. {ln['text']}  \n   _shot: {ln.get('shot')}, caption: {ln.get('caption', '')}_"
                      for i, ln in enumerate(story["lines"], 1))
    return (f"### {story['title']}\n_Hook score {hook}/100, title score {title}/100. Script file: `{path}`_\n\n"
            f"{story.get('how_it_maps', '')}\n\n{lines}\n")


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    item = links.get(sys.argv[1])
    if not item:
        print(f"no such link: {sys.argv[1]}")
        return 2
    note = Path(item["note"])
    try:
        links.set_status(item["id"], "researching", "reading it through Agent Reach")
        say(f"researching {item['url']}")
        found = research(item)
        links.set_status(item["id"], "writing", "studying it and writing your version")
        story, hook, title = write(item, found, links.note_section(note, "My notes"))
        out = ROOT / "runtime" / "links" / item["id"]
        out.mkdir(parents=True, exist_ok=True)
        (out / "research.txt").write_text(found, encoding="utf-8")
        (out / "story.json").write_text(json.dumps({k: story[k] for k in ("title", "lines")}, indent=1, ensure_ascii=False), encoding="utf-8")
        links.set_note_section(note, "Research", research_md(story["research"], found))
        links.set_note_section(note, "My version", version_md(story, hook, title, out / "story.json"))
        links.set_status(item["id"], "done", f"your version: '{story['title']}' (hook {hook}, title {title})")
        say("done")
        return 0
    except NeedsSignIn as exc:
        links.set_status(item["id"], "needs_signin", f"sign in to {item['platform_name']} on the Platforms section, then press Retry ({exc})"[:400])
        say(f"needs sign-in: {exc}")
        return 0
    except (auditor.Paused, auditor.Blocked) as exc:
        links.set_status(item["id"], "failed", f"YouTube is paused by the Auditor: press Retry later ({exc})"[:400])
        say(f"stopped by the Auditor: {exc}")
        return 1
    except Exception as exc:   # noqa: BLE001  the reason goes to the page; the job shows as failed
        links.set_status(item["id"], "failed", f"{type(exc).__name__}: {exc}".replace("then press No again", "then press Retry")[:400])
        say(f"failed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
