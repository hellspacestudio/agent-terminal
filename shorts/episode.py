"""Write one miniseries episode from its series bible and queue its render (run by the Writer agent).

    python shorts/episode.py <series id> <episode number>     (the review page's Miniseries section queues this)

  1. Claude reads the series bible (series/<id>/bible.md), the episodes written so far (for continuity),
     the characters in characters/characters.json, the owner's style notes and the shot library, and
     writes episode N as a Short in the pipeline's story format. Hook and title are scored; a weak or
     broken answer gets one rewrite told exactly what was wrong.
  2. It goes to videos/<id>-eNN/story.json with review.json "pending", so the review page shows it.
  3. Its render is queued for the Producer (shorts/pipeline.py), which records the narration and
     renders it in Blender like every other Short. This job does not wait for the render.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "shorts"))
from agentwhip import characters as chars, series   # noqa: E402
from agentwhip.review import add_message, load_review, save_review   # noqa: E402
import redo                                          # noqa: E402


def say(msg: str) -> None:
    print(f"[Writer] {msg}", flush=True)


def earlier(s: dict, n: int) -> str:
    out = []
    for ep in s["episodes"]:
        if ep["n"] >= n:
            continue
        try:
            st = json.loads((ROOT / ep["folder"] / "story.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        out.append(f"Episode {ep['n']}: {st.get('title', '')}\n" + "\n".join(f"  {ln['text']}" for ln in st.get("lines", [])))
    return "\n".join(out) or "(this is the first episode)"


def cast() -> str:
    rows = [f"- {c['name']}: {c['role']}" + ("" if c.get("model") else " (no 3D model yet)") for c in chars.load()]
    return "\n".join(rows) or "(none added yet)"


def _swarm_brief() -> str:
    """What the revenue swarm learned from the owner's posted videos (shared by every writing agent)."""
    try:
        from agentwhip.swarm import knowledge
        return knowledge.brief()
    except Exception as exc:   # noqa: BLE001  a missing knowledge base must not stop the writer
        return f"(not available: {exc})"


def build_prompt(s: dict, n: int) -> str:
    vault = redo.VAULT
    styles = "\n\n".join(f"### {p.stem}\n{redo.read(p, 2000)}" for p in sorted((vault / "Styles").glob("*.md")))
    total = len(s["episodes"])
    shots = "\n".join("  shot " + x for x in redo.SHOTS)
    return f"""You are the Writer agent of a small YouTube Shorts / TikTok studio. Write EPISODE {n} of {total} of the miniseries "{s['title']}".
Each episode is one vertical Short. Follow the series bible exactly: its premise, characters, world, rules, tone and any episode plan it has.
If the bible lists episode {n}, write that one. Otherwise continue the story from the episodes before it, so the whole run builds to an ending by episode {total}.

THE SERIES BIBLE:
{series.bible_text(s['id'])[:24000]}

EPISODES ALREADY WRITTEN (stay consistent; never repeat them):
{earlier(s, n)}

THE OWNER'S CHARACTERS (3D models in the project; use their roles when the bible has them):
{cast()}

THE OWNER'S STYLE NOTES:
{styles or '(none)'}

WHAT EARNS ON THE OWNER'S OWN CHANNEL (the revenue swarm's shared knowledge; double down on it):
{_swarm_brief()}

WHAT THE VIDEO PIPELINE CAN SHOW
The renderer has a fixed set of shots. Tell the episode with these, picking the one that shows each line best (shots can repeat):
{shots}
"hero" is the narrator on screen; "brother" is his companion. Map the bible's main character and companion onto them.

RULES
- 8 to 12 narration lines, first person, by the bible's main character. 60-90 seconds read aloud: 8-22 words a line.
- Line 1 is the hook: it makes a new viewer stay, even one who missed the earlier episodes. End on a cliffhanger (or the finale's payoff in the last episode).
- Each line has "mood" for "hero" and (if on screen) "brother": neutral, happy, sad, scared, shocked, angry or determined. "with": ["brother"] puts the brother in hall, walk, square, stairs_down, dark or gate shots.
- Each caption: the 1-3 key words of the line in CAPITALS.
- Title: at most 50 characters, starting "Part {n}:" or ending "(Part {n})". No emoji, hashtags or game brand names.
Reply with ONE JSON object and nothing else:
{{"title": "...", "lines": [{{"text": "...", "shot": "hall", "with": ["brother"], "mood": {{"hero": "scared", "brother": "neutral"}}, "caption": "..."}}], "summary": "two sentences: what happens in this episode"}}"""


def write(s: dict, n: int) -> tuple[dict, int, int]:
    prompt = build_prompt(s, n)
    best, bad, story = None, [], None
    for attempt in (1, 2):
        story = None
        try:
            story = redo.parse(redo.ask_claude(prompt))
            bad = redo.problems(story)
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
            if hook >= 50 and title >= 70:
                return story, hook, title
            bad = ([f"the hook scored {hook}/100 (needs 50+): add a number, 'you', and an open consequence"] if hook < 50 else []) + \
                  ([f"the title scored {title}/100 (needs 70+): shorter and more specific"] if title < 70 else [])
        else:
            say(f"attempt {attempt} was not usable: {'; '.join(bad)}")
        prompt += "\n\nYOUR LAST ANSWER WAS NOT GOOD ENOUGH:\n- " + "\n- ".join(bad) + \
                  ("\nIt was:\n" + json.dumps(story, ensure_ascii=False) if story else "") + "\nFix exactly these problems."
    if best:
        return best
    raise RuntimeError("Claude's episode did not follow the rules twice: " + "; ".join(bad))


def main() -> int:
    if len(sys.argv) != 3 or not sys.argv[2].isdigit():
        print(__doc__)
        return 2
    sid, n = sys.argv[1], int(sys.argv[2])
    s = series.get(sid)
    ep = next((e for e in (s or {}).get("episodes", []) if e["n"] == n), None)
    if not s or not ep:
        print(f"no such series or episode: {sid} {n}")
        return 2
    try:
        series.update_episode(sid, n, status="writing", detail="writing it from the bible")
        story, hook, title = write(s, n)
        folder = ROOT / ep["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        summary = str(story.pop("summary", "")).strip()
        (folder / "story.json").write_text(json.dumps(story, indent=1, ensure_ascii=False), encoding="utf-8")
        review = load_review(folder)
        review.update(status="pending", series=sid, episode=n)
        save_review(folder, review)
        add_message(folder, "agent", f"Episode {n} of \"{s['title']}\": \"{story['title']}\". {summary} "
                                     f"Hook {hook}/100, title {title}/100. Rendering it now; watch it here when it's done.")
        job = series._send(f"{s['title'][:30]} e{n:02d}: render", "video", [sys.executable, "shorts/pipeline.py", ep["folder"]])
        series.update_episode(sid, n, status="render_queued", title=story["title"], render_job=job,
                              detail=f"written (hook {hook}, title {title}); waiting for the Producer")
        say(f"episode {n} written: '{story['title']}'; render queued as job {job}")
        return 0
    except Exception as exc:   # noqa: BLE001  the reason goes to the page
        series.update_episode(sid, n, status="failed", detail=f"writing failed: {type(exc).__name__}: {exc}".replace("then press No again", "then press Retry")[:400])
        say(f"failed: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
