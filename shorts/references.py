"""Watch the reference videos: put what each one says into its Obsidian note.

    python shorts/references.py [--vault "C:\\Hellspace\\Viral Research"] [--limit 40]

For every note in <vault>/Videos that links a YouTube video and has no "## Transcript" section yet,
the free youtube-transcript-api (vendor/transcripts) fetches the video's captions and they are
added to the note, with a timestamp every few lines. Notes stay otherwise unchanged.

When the video has no captions, Agent Reach (agent-reach.exe, installed with uv)
is asked once for the same video's subtitles as a second source. Each video is fetched by one
source at most once per run, and the note records which source gave the words. No vidIQ.

Every request goes through the Auditor (agentwhip/auditor.py): paced under its hourly cap, and on
any block (429, 403, CAPTCHA, IpBlocked, RATE_LIMITED) the whole public lane pauses and this run
stops; a block is never routed around through the other source.

A video with no captions is marked "not available" with the date and is tried again only after
7 days, so a redo never repeats a fetch that cannot work. If YouTube starts refusing requests,
the run stops fetching at once (no hammering) and says so; the notes fetched so far are kept.
Prints one line per note and a summary. Exit 0 unless the vault is missing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor" / "transcripts"))   # downloaded package, read before first use
sys.path.insert(0, str(ROOT))
from agentwhip import auditor                               # paces every YouTube request (auditor.toml)

VAULT = Path(r"C:\Hellspace\Viral Research")
HEADING = "## Transcript"
RETRY_DAYS = 7
REACH = Path(os.environ.get("USERPROFILE", "")) / ".local" / "bin" / "agent-reach.exe"


def reach_subtitles(vid: str) -> tuple[str | None, str]:
    """Ask Agent Reach for a video's English subtitles: (markdown or None, why not)."""
    if not REACH.exists():
        return None, "agent-reach is not installed"
    try:
        r = subprocess.run([str(REACH), "youtube", "subtitle", f"https://www.youtube.com/watch?v={vid}", "--lang", "en"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        data = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return None, f"agent-reach failed ({type(exc).__name__})"
    if not data.get("ok"):
        err = data.get("error") or {}
        return None, f"{err.get('code', 'ERROR')}: {err.get('hint') or err.get('message', '')}"
    parts = []
    for item in data.get("items") or []:
        if isinstance(item, str):
            parts.append(item)
            continue
        for key in ("text", "content", "transcript", "subtitle", "subtitles", "body"):
            v = item.get(key) if isinstance(item, dict) else None
            if isinstance(v, str) and v.strip():
                parts.append(v)
                break
            if isinstance(v, list):
                parts += [x.get("text", "") if isinstance(x, dict) else str(x) for x in v]
                break
    text = re.sub(r"\s+", " ", " ".join(parts)).strip()
    if not text:
        return None, "agent-reach returned no words"
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return "\n".join(sentences), ""
ID = re.compile(r"(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)([A-Za-z0-9_-]{11})")


def video_id(text: str) -> str | None:
    m = re.search(r"^url:\s*(\S+)", text, re.M)
    m = ID.search(m.group(1) if m else text)
    return m.group(1) if m else None


def due(text: str) -> bool:
    """True when the note has no transcript yet, or its 'not available' mark is old enough to retry."""
    if HEADING not in text:
        return True
    m = re.search(r"Not available \(.*?\), checked (\d{4}-\d{2}-\d{2})", text)
    if not m:
        return False
    return (date.today() - date.fromisoformat(m.group(1))).days >= RETRY_DAYS


def without_transcript(text: str) -> str:
    i = text.find("\n" + HEADING)
    return text if i < 0 else text[:i].rstrip() + "\n"


def as_markdown(snippets) -> str:
    out, line, mark = [], [], -60.0
    for s in snippets:
        words = " ".join(s.text.split())
        if not words:
            continue
        if s.start - mark >= 15:                      # a timestamp every 15 seconds or so
            if line:
                out.append(" ".join(line))
            mark, line = s.start, [f"**{int(s.start // 60)}:{int(s.start % 60):02d}**"]
        line.append(words)
    if line:
        out.append(" ".join(line))
    return "\n\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vault", default=str(VAULT))
    ap.add_argument("--limit", type=int, default=40, help="fetch at most this many new transcripts per run")
    a = ap.parse_args()
    notes = Path(a.vault) / "Videos"
    if not notes.is_dir():
        print(f"no Videos folder in the vault: {notes}")
        return 2

    from youtube_transcript_api import YouTubeTranscriptApi
    api = YouTubeTranscriptApi()

    def reach_once(vid: str) -> tuple[str | None, str]:
        words, why = reach_subtitles(vid)
        if not words and auditor.classify(why) == "block":   # Agent Reach reports blocks in its JSON
            raise RuntimeError(why)
        return words, why

    have = fetched = missing = skipped = by_reach = 0
    stop = ""
    for note in sorted(notes.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True):
        text = note.read_text(encoding="utf-8")
        vid = video_id(text)
        if not vid:
            skipped += 1
            continue
        if not due(text):
            have += 1
            continue
        if stop or fetched + missing >= a.limit:
            continue
        body, first_fail = "", ""
        try:            # every request goes through the Auditor: paced, and paused for everyone on a block
            t = auditor.call("public", api.fetch, vid, languages=("en", "en-US", "en-GB"), what=f"captions {vid}")
            body = f"Fetched {datetime.now():%Y-%m-%d} from the video's {'auto-' if t.is_generated else ''}captions.\n\n{as_markdown(t)}"
        except (auditor.Blocked, auditor.Paused) as exc:
            stop = f"Auditor stopped this run: {exc}"
        except Exception as exc:                       # no captions, private, removed...
            first_fail = type(exc).__name__
        if not body and not stop:                      # no captions: Agent Reach is the second source (never a way round a block)
            try:
                words, why = auditor.call("public", reach_once, vid, what=f"Agent Reach subtitles {vid}")
                if words:
                    body = f"Fetched {datetime.now():%Y-%m-%d} by Agent Reach (subtitles).\n\n{words}"
                    by_reach += 1
                else:
                    first_fail += f"; Agent Reach: {why[:80]}"
            except (auditor.Blocked, auditor.Paused) as exc:
                stop = f"Auditor stopped this run: {exc}"
        if stop:
            print(stop)
            continue
        if body:
            fetched += 1
            print(f"watched   {note.stem[:70]}" + (" (Agent Reach)" if "Agent Reach" in body[:60] else ""))
        else:
            body = f"Not available ({first_fail}), checked {date.today()}."
            missing += 1
            print(f"no words  {note.stem[:70]}: {first_fail}")
        note.write_text(without_transcript(text).rstrip() + f"\n\n{HEADING}\n\n{body}\n", encoding="utf-8")

    print(f"references: {fetched} watched now ({by_reach} by Agent Reach), {have} already watched, "
          f"{missing} without captions, {skipped} not on YouTube" + (f". {stop}" if stop else "")
)
    return 0


if __name__ == "__main__":
    sys.exit(main())
