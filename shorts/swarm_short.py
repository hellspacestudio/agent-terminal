"""Write a new Short built on the owner's winners, then queue its render (run by the Writer, started by the swarm).

    python shorts/swarm_short.py videos/sw-YYMMDD-N

Claude reads the swarm's brief (what earns, what stopped working), the winners' full scripts and the
owner's style notes, and writes a NEW original Short that does what the winners do. Hook and title are
scored like every other script. It goes to the review page as "pending"; the Producer renders it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "shorts"))
from agentwhip import series            # noqa: E402  (its job sender)
from agentwhip.review import add_message, load_review, save_review   # noqa: E402
from agentwhip.swarm import knowledge   # noqa: E402
import redo                             # noqa: E402


def winners_scripts() -> str:
    out = []
    for w in knowledge.load().get("winners", []):
        if not w.get("folder"):
            continue
        try:
            st = json.loads((ROOT / "videos" / w["folder"] / "story.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        out.append(f"### {st.get('title', '')} ({w.get('views')} views)\n" + "\n".join(f"  {ln['text']}" for ln in st.get("lines", [])))
    return "\n\n".join(out) or "(the winners' scripts are not in this project)"


def build_prompt() -> str:
    vault = redo.VAULT
    styles = "\n\n".join(f"### {p.stem}\n{redo.read(p, 2000)}" for p in sorted((vault / "Styles").glob("*.md")))
    shots = "\n".join("  shot " + x for x in redo.SHOTS)
    return f"""You are the Writer agent of a small YouTube Shorts / TikTok studio making blocky low-poly dungeon horror Shorts with "dungeon rule" stories.
Write ONE NEW Short that earns like the owner's best videos. Double down on what works; drop what stopped working.

WHAT THE SWARM LEARNED FROM THE OWNER'S OWN POSTED VIDEOS:
{knowledge.brief()}

THE WINNERS' FULL SCRIPTS (learn the shape; never reuse their stories, rules or wording):
{winners_scripts()}

THE OWNER'S STYLE NOTES:
{styles or '(none)'}

RULES
- An ORIGINAL story: new rule, new twist. 8 to 12 narration lines, first person, by a named narrator; 8-22 words a line.
- Each line picks ONE shot from this list:
{shots}
- Each line has "mood" for "hero" and (if on screen) "brother": neutral, happy, sad, scared, shocked, angry or determined. "with": ["brother"] puts the brother in hall, walk, square, stairs_down, dark or gate shots.
- Each caption: the 1-3 key words of the line in CAPITALS. Title: at most 50 characters. No emoji, hashtags or game brand names.
Reply with ONE JSON object and nothing else:
{{"title": "...", "lines": [{{"text": "...", "shot": "hall", "with": ["brother"], "mood": {{"hero": "scared", "brother": "neutral"}}, "caption": "..."}}], "why": "one or two sentences: which winning patterns this uses"}}"""


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    folder = (ROOT / sys.argv[1]).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    rel = folder.relative_to(ROOT).as_posix()
    try:
        prompt, story, bad = build_prompt(), None, []
        for attempt in (1, 2):
            try:
                story = redo.parse(redo.ask_claude(prompt))
                bad = redo.problems(story)
            except ValueError as exc:
                bad = [f"the reply was not usable JSON ({exc})"]
            if not bad:
                break
            print(f"[Writer] attempt {attempt} not usable: {'; '.join(bad)}", flush=True)
            prompt += "\n\nYOUR LAST ANSWER WAS NOT GOOD ENOUGH:\n- " + "\n- ".join(bad) + "\nFix exactly these problems."
        if bad:
            raise RuntimeError("the script did not follow the rules twice: " + "; ".join(bad))
        for ln in story["lines"]:
            ln["caption"] = str(ln.get("caption", "")).upper()
        hook = redo.score("yt-script/hookscore.py", "--hook", story["lines"][0]["text"], r"VERDICT\s+(\d+)")
        title = redo.score("yt-package/title.py", "--title", story["title"], r"score\s+(\d+)/100")
        why = str(story.pop("why", "")).strip()
        (folder / "story.json").write_text(json.dumps(story, indent=1, ensure_ascii=False), encoding="utf-8")
        review = load_review(folder)
        review.update(status="pending", source="swarm")
        save_review(folder, review)
        add_message(folder, "agent", f"New Short from the revenue swarm: \"{story['title']}\". {why} Hook {hook}/100, "
                                     f"title {title}/100. Rendering it now; Yes to post it, No for a new version.")
        series._send(f"{folder.name}: render", "video", [sys.executable, "shorts/pipeline.py", rel])
        print(f"[Writer] '{story['title']}' written; render queued", flush=True)
        return 0
    except Exception as exc:   # noqa: BLE001  nothing was written: take the empty folder off the review page
        if not (folder / "story.json").exists():
            for f in folder.glob("*"):
                f.unlink()
            folder.rmdir()
        print(f"[Writer] the swarm's new Short failed: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
