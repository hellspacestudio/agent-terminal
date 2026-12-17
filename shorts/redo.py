"""The full revision loop for a Short the owner did not approve (run by the Writer agent).

    python shorts/redo.py videos/short02 [--no-render]

Started by the review page when the owner presses No. It never patches the old video: it makes
a new version from the start of the pipeline, and every stage runs as an agentwhip job.

  1. Keep the old version: its files move to <folder>/versions/vN/ (nothing is deleted).
  2. Watch the references again: the Runner runs shorts/references.py, which puts what each
     reference video in the Obsidian vault says into its note.
  3. Learn and rewrite: Claude reads the vault's style notes, "What performs best", the
     reference transcripts, every earlier version of this Short and all of the owner's feedback,
     and writes a new story that answers the feedback. The hook and title are scored; a weak or
     broken result gets one rewrite that is told exactly what was wrong (no blind retries).
  4. Make it: the Producer runs shorts/pipeline.py, which records new narration and renders the
     video in Blender.
  5. Back to the owner: review.json goes to "pending" with a message saying what changed, so the
     review page asks for Yes or No again. Pressing No again starts this loop again.

If a stage fails, the old version is put back, review.json says which stage failed and why, and
pressing No again tries once more. --no-render stops after step 3 (for testing).
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agentwhip.review import add_message, load_review, save_review   # noqa: E402

PY = sys.executable
STORY_WORDS = 180          # the narration voice reads about 150 words a minute: about 70 s
STORY_CHECK = ROOT / ".claude" / "skills" / "in-this-town-story" / "check.mjs"
VAULT = Path(r"C:\Hellspace\Viral Research")
CLAUDE = [Path.home() / ".local" / "bin" / "claude.exe"]
VERSION_FILES = ["story.json", "lines.json", "short.mp4", "frames", "short.blend", "scene.blend", "animated.blend",
                 "timing.json", "animation_report.json", "voice",
                 *[f"line{i}.wav" for i in range(1, 17)], *[f"still{i}.png" for i in range(1, 17)]]
SHOTS = [   # the shot library in shorts/shots.py
    "hall: the hero (and his brother if 'with') standing in a torchlit stone corridor",
    "walk: walking down the corridor toward the camera",
    "talk: the hero and his brother face each other and talk (brother always in it)",
    "square: the safe-zone chamber, villagers around a glowing crystal; the hero walks in",
    "stairs_down: going down a spiral stone staircase",
    "stairs_run: the hero alone running UP the staircase while the torches behind go out",
    "dark: the torches go out at the far end of the corridor and a black shade comes closer",
    "gate: the huge boss gate with a burning crack, the hero walks up to it",
    "closeup: close-up of the hero's face (best for a reaction or a confession)",
    "eyes: nobody, total darkness, two red eyes appear (the payoff)",
]
RULES = """RULES
- Write an ORIGINAL story. Learn structure, pacing and hooks from the references; never copy their stories, rules, titles or wording.
- Follow the "In this town / In this world" form (.claude/skills/in-this-town-story, measured on 30 transcripts):
  - The very first sentence is the rule, alone, 8 to 12 words, and starts "In this world," (the world is the dungeon: say so in the rule). It costs something with a number or a clock in it, and its exact wording leaves one honest gap the hero uses at the end.
  - A kid who lives there tells it as "I": the rule in the present tense, the story in the past tense. Words a ten-year-old says.
  - Short sentences of about 7 words, one picture each (never over 16 words).
  - Plant two to six small details before the trouble and pay every one off.
  - The trouble starts at about a third of the words with a line like "Until one night," or "Then one Tuesday,".
  - The idea comes at about two thirds with a sentence starting "That's when I realized".
  - The twist uses the rule's own wording against it. At the peak, count out loud and say sound words ("Click.").
  - End on the new normal: a sentence starting "Now", then a last sentence of about 8 words that says the rule again with one thing changed.
  - Never: a stranger with the answer, a dream, a power nobody mentioned, a moral, an ask to follow, a part two.
- About {words} words in all (the narration voice reads about 150 words a minute, so this is about 70 seconds).
- 8 to 14 narration lines; each line holds one to five of those short sentences and is shown with ONE shot from this list (shots can repeat; pick what shows the line best):
{shots}
- Each line has "mood": how each character on screen feels, one of neutral, happy, sad, scared, shocked, angry, determined, for "hero" and (if on screen) "brother".
- "with": ["brother"] puts the brother in hall, walk, square, stairs_down, dark or gate shots.
- Each caption: the 1-3 most important words of the line in CAPITALS (they get highlighted).
- Title: at most 50 characters, with a number or a "Never ..." rule. No emoji, no hashtags, no game brand names.
- Answer every piece of the owner's feedback. Make it meaningfully different from every earlier version: they were not approved.
Reply with ONE JSON object and nothing else:
{{"title": "...", "lines": [{{"text": "...", "shot": "hall", "with": ["brother"], "mood": {{"hero": "scared", "brother": "neutral"}}, "caption": "..."}}, ...], "what_changed": "one or two sentences for the owner: what is different and why"}}"""


def say(msg: str) -> None:
    print(f"[Writer] {msg}", flush=True)


def agent_job(title: str, role: str, cmd: list[str]) -> None:
    """Run one stage as its own agentwhip job (shows on the dashboard) and wait for it."""
    r = subprocess.run([PY, "-m", "agentwhip.send", "--title", title, "--role", role, "--", *cmd], cwd=ROOT)
    if r.returncode != 0:
        raise RuntimeError(f"{title}: the {role} job failed (exit {r.returncode}); its log is in outbox/")


# ---------------------------------------------------------------- versions
def archive(folder: Path, version: int) -> Path:
    dest = folder / "versions" / f"v{version}"
    dest.mkdir(parents=True, exist_ok=True)
    for name in VERSION_FILES:
        if (folder / name).exists():
            shutil.move(str(folder / name), str(dest / name))
    return dest


def restore(folder: Path, kept: Path) -> None:
    """Put the old version back; whatever the failed attempt made goes to versions/failed-<time>."""
    failed = folder / "versions" / f"failed-{time.strftime('%Y%m%d-%H%M%S')}"
    for name in VERSION_FILES:
        if (folder / name).exists():
            failed.mkdir(parents=True, exist_ok=True)
            shutil.move(str(folder / name), str(failed / name))
        if (kept / name).exists():
            shutil.move(str(kept / name), str(folder / name))
    try:
        kept.rmdir()
    except OSError:
        pass


# ---------------------------------------------------------------- what the Writer reads
def read(path: Path, limit: int = 6000) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")[:limit]
    except OSError:
        return ""


def references(vault: Path, count: int = 25, each: int = 1500) -> str:
    out = []
    notes = sorted((vault / "Videos").glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    for note in notes:
        text = read(note, 200_000)
        i = text.find("\n## Transcript")
        if i < 0 or "Not available (" in text[i:i + 200]:
            continue
        channel = re.search(r'^channel:\s*"?([^"\n]+)', text, re.M)
        body = text[i + len("\n## Transcript"):].strip()
        body = re.sub(r"^Fetched .*?\n\n", "", body)
        out.append(f"### {note.stem} ({channel.group(1) if channel else 'unknown channel'})\n{body[:each]}")
        if len(out) >= count:
            break
    return "\n\n".join(out) or "(no reference transcripts yet)"


def earlier_versions(folder: Path, current: dict) -> str:
    out = []
    for v in sorted((folder / "versions").glob("v*"), key=lambda p: int(p.name[1:]) if p.name[1:].isdigit() else 0):
        try:
            s = json.loads((v / "story.json").read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        out.append(f"{v.name}: {s.get('title', '')}\n" + "\n".join(f"  {ln['text']}" for ln in s.get("lines", [])))
    return "\n".join(out) or json.dumps(current)


def feedback(review: dict) -> str:
    lines = [f"- [{m.get('time', '')}] {m['text']}" for m in review.get("messages", []) if m.get("from") == "you"]
    return "\n".join(lines) or "- (no comments typed; the owner only pressed No, so the whole video did not work for them)"


def _swarm_brief() -> str:
    """What the revenue swarm learned from the owner's posted videos (shared by every writing agent)."""
    try:
        from agentwhip.swarm import knowledge
        return knowledge.brief()
    except Exception as exc:   # noqa: BLE001  a missing knowledge base must not stop the writer
        return f"(not available: {exc})"


def build_prompt(folder: Path, vault: Path, review: dict, story: dict) -> str:
    styles = "\n\n".join(f"### {p.stem}\n{read(p, 2500)}" for p in sorted((vault / "Styles").glob("*.md")))
    return f"""You are the Writer agent of a small YouTube Shorts / TikTok studio making blocky low-poly dungeon horror Shorts with "dungeon rule" stories. The owner did NOT approve the last version of this Short. Write a new version.

THE OWNER'S FEEDBACK ON THIS SHORT (most important):
{feedback(review)}

EVERY EARLIER VERSION (all not approved; do not repeat them):
{earlier_versions(folder, story)}

WHAT PERFORMS BEST (from the owner's research vault):
{read(vault / 'Performance' / 'What performs best.md', 5000)}

WHAT EARNS ON THE OWNER'S OWN CHANNEL (the revenue swarm's shared knowledge; double down on it):
{_swarm_brief()}

STYLE NOTES FROM THE VAULT:
{styles}

WHAT THE REFERENCE VIDEOS SAY (transcripts; study their hooks, rules, pacing and endings):
{references(vault)}

{RULES.format(words=STORY_WORDS, shots=chr(10).join('  shot ' + s for s in SHOTS))}"""


# ---------------------------------------------------------------- writing and checking
def ask_claude(prompt: str) -> str:
    exe = next((str(c) for c in CLAUDE if c.exists()), "claude")
    r = subprocess.run([exe, "-p", "--output-format", "text", "--tools", "", "--no-session-persistence",
                        "--strict-mcp-config"],
                       input=prompt, capture_output=True, text=True, encoding="utf-8", timeout=900)
    if r.returncode != 0:
        why = (r.stderr or r.stdout).strip()
        if "login" in why.lower() or "logged in" in why.lower():
            raise RuntimeError("the claude command on this PC is not signed in. Open PowerShell, run "
                               f"\"{exe}\", type /login and sign in once; then press No again")
        raise RuntimeError(f"Claude could not write the story (exit {r.returncode}): {why[:300]}")
    return r.stdout


def parse(reply: str) -> dict:
    a, b = reply.find("{"), reply.rfind("}")
    if a < 0 or b < a:
        raise ValueError("the reply had no JSON object")
    return json.loads(reply[a:b + 1])


def problems(story: dict) -> list[str]:
    sys.path.insert(0, str(ROOT / "shorts"))
    import shots   # the shot library (plain Python, mathutils only needed for positions)
    bad = []
    title, lines = str(story.get("title", "")), story.get("lines")
    if not title or len(title) > 50:
        bad.append(f"the title must be 1-50 characters (it was {len(title)})")
    if not isinstance(lines, list) or not 8 <= len(lines) <= 14:
        return bad + ["there must be 8 to 14 lines"]
    bad += shots.validate(story)
    for i, ln in enumerate(lines, 1):
        words = len(str(ln.get("text", "")).split())
        if not 4 <= words <= 45:
            bad.append(f"line {i} has {words} words (allowed 4-45)")
    return bad


def story_check(story: dict) -> tuple[list[str], list[str]]:
    """The in-this-town-story checker (FAILs, WARNs). Its length model reads 264 words a minute; our
    voice reads about 150, so the length it aims at is given in words: STORY_WORDS."""
    if not STORY_CHECK.exists():
        return [], [f"story checker not installed ({STORY_CHECK})"]
    text = "\n".join(str(ln.get("text", "")) for ln in story.get("lines", []))
    js = ("import {checkScript} from " + json.dumps(STORY_CHECK.resolve().as_uri()) + "; import {readFileSync} from 'fs';"
          f"console.log(JSON.stringify(checkScript(readFileSync(0, 'utf8'), {{seconds: {STORY_WORDS * 60 / 264:.0f}}})));")
    try:
        r = subprocess.run(["node", "--input-type=module", "-e", js], input=text, capture_output=True, text=True,
                           encoding="utf-8", timeout=60)
        rep = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return [], [f"story checker did not run ({exc})"]
    fails = [f"{x['check']}: {x['detail']}" for x in rep["results"] if x["level"] == "FAIL"]
    warns = [f"{x['check']}: {x['detail']}" for x in rep["results"] if x["level"] == "WARN"]
    return fails, warns


def score(script: str, flag: str, text: str, pattern: str) -> int:
    r = subprocess.run([PY, str(ROOT / ".claude" / "skills" / script), flag, text],
                       capture_output=True, text=True, encoding="utf-8")
    m = re.search(pattern, r.stdout)
    return int(m.group(1)) if m else 0


def write_story(folder: Path, vault: Path, review: dict, old: dict) -> tuple[dict, int, int]:
    prompt = build_prompt(folder, vault, review, old)
    best = None
    for attempt in (1, 2):
        story = None
        try:
            story = parse(ask_claude(prompt))
            bad = problems(story)
        except ValueError as exc:
            bad = [f"the reply was not usable JSON ({exc})"]
        hook = title = 0
        fails = warns = []
        if not bad:
            fails, warns = story_check(story)
            bad = fails
        if not bad:
            for ln in story["lines"]:
                ln["caption"] = str(ln.get("caption", "")).upper()
            hook = score("yt-script/hookscore.py", "--hook", story["lines"][0]["text"], r"VERDICT\s+(\d+)")
            title = score("yt-package/title.py", "--title", story["title"], r"score\s+(\d+)/100")
            say(f"attempt {attempt}: '{story['title']}' story check 0 FAIL, {len(warns)} WARN; hook {hook}, title {title}")
            rank = (-len(warns), hook)
            if best is None or rank > best[3]:
                best = (story, hook, title, rank)
            if hook >= 50 and title >= 80 and len(warns) <= 2:
                return story, hook, title
            bad = ([f"the hook scored {hook}/100 (needs 50+): add a number, 'you', and an open consequence"] if hook < 50 else []) + \
                  ([f"the title scored {title}/100 (needs 80+): shorter, with a number"] if title < 80 else []) + \
                  [f"story checker WARN, {w}" for w in warns]
        else:
            say(f"attempt {attempt} was not usable: {'; '.join(bad)}")
        # a changed second try: tell Claude exactly what was wrong instead of asking the same thing again
        prompt += "\n\nYOUR LAST ANSWER WAS NOT GOOD ENOUGH:\n- " + "\n- ".join(bad) + \
                  ("\nIt was:\n" + json.dumps(story, ensure_ascii=False) if story else "") + "\nFix exactly these problems."
    if best:
        return best[:3]
    raise RuntimeError("Claude's story did not follow the rules twice: " + "; ".join(bad))


# ---------------------------------------------------------------- the loop
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder")
    ap.add_argument("--vault", default=str(VAULT))
    ap.add_argument("--no-render", action="store_true", help="stop after writing the new story (testing)")
    a = ap.parse_args()
    folder, vault = (ROOT / a.folder).resolve() if not Path(a.folder).is_absolute() else Path(a.folder), Path(a.vault)
    if not folder.is_dir():
        print(f"no such video folder: {folder}")
        return 2
    subprocess.run([sys.executable, "-I", str(Path(__file__).resolve().parents[1] / "agentwhip" / "credits.py"), "use", folder.name])  # paid tools now count for this video
    rel = folder.relative_to(ROOT).as_posix() if folder.is_relative_to(ROOT) else str(folder)

    review = load_review(folder)
    version = int(review.get("version", 1))
    old = {}
    try:
        old = json.loads((folder / "story.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        pass
    review["status"] = "redoing"
    save_review(folder, review)

    kept = archive(folder, version)
    say(f"kept version {version} in {kept.relative_to(folder).as_posix()}; starting version {version + 1} from the beginning")
    stage = "watching the reference videos"
    try:
        agent_job(f"{folder.name}: watch references", "commands", [PY, "shorts/references.py", "--vault", str(vault)])
        stage = "writing the new story"
        story, hook, title = write_story(folder, vault, review, old)
        what = str(story.pop("what_changed", "")).strip()
        (folder / "story.json").write_text(json.dumps(story, indent=1, ensure_ascii=False), encoding="utf-8")
        say(f"new story: {story['title']}")
        if a.no_render:
            review = load_review(folder)
            review.update(status="pending", version=version + 1)
            save_review(folder, review)
            add_message(folder, "agent", f"Version {version + 1} written (not rendered: test run). {what}")
            return 0
        stage = "recording the narration and rendering the video"
        agent_job(f"{folder.name}: render v{version + 1}", "video", [PY, "shorts/pipeline.py", rel])
        if not (folder / "short.mp4").exists():
            raise RuntimeError("the render finished but made no short.mp4")
    except Exception as exc:
        restore(folder, kept)
        review = load_review(folder)
        review["status"] = "rejected"
        save_review(folder, review)
        add_message(folder, "agent", f"The new version failed while {stage}: {exc}. Version {version} is back. "
                                     "Press No again to try again, or type what to change first.")
        say(f"FAILED while {stage}: {exc}")
        return 1

    review = load_review(folder)
    review.update(status="pending", version=version + 1)
    save_review(folder, review)
    add_message(folder, "agent",
                f"Version {version + 1}: \"{story['title']}\". Made from the start again after re-watching the references. "
                f"{what} Hook {hook}/100, title {title}/100. Yes to schedule it, No for another new version.")
    say(f"version {version + 1} is ready for review")
    return 0


if __name__ == "__main__":
    sys.exit(main())
