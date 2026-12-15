"""Watch the reference videos: put what each one says into its Obsidian note.

    python shorts/references.py [--vault "C:\\Hellspace\\Viral Research"] [--limit 40]

For every note in <vault>/Videos that links a YouTube video and has no "## Transcript" section yet,
the free youtube-transcript-api (vendor/transcripts) fetches the video's captions and they are
added to the note, with a timestamp every few lines. Notes stay otherwise unchanged.

A video with no captions is marked "not available" with the date and is tried again only after
7 days, so a redo never repeats a fetch that cannot work. If YouTube starts refusing requests,
the run stops fetching at once (no hammering) and says so; the notes fetched so far are kept.
Prints one line per note and a summary. Exit 0 unless the vault is missing.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vendor" / "transcripts"))   # downloaded package, read before first use

VAULT = Path(r"C:\Hellspace\Viral Research")
HEADING = "## Transcript"
RETRY_DAYS = 7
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
    from youtube_transcript_api import _errors as E
    api = YouTubeTranscriptApi()
    blocked = tuple(getattr(E, n) for n in ("RequestBlocked", "IpBlocked") if hasattr(E, n))

    have = fetched = missing = skipped = 0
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
        try:
            t = api.fetch(vid, languages=("en", "en-US", "en-GB"))
            body = f"Fetched {datetime.now():%Y-%m-%d} from the video's {'auto-' if t.is_generated else ''}captions.\n\n{as_markdown(t)}"
            fetched += 1
            print(f"watched   {note.stem[:70]}")
        except blocked as exc:
            stop = f"YouTube is refusing requests from this PC for now ({type(exc).__name__}); stopped fetching, try again later"
            print(stop)
            continue
        except Exception as exc:                       # no captions, private, removed...
            body = f"Not available ({type(exc).__name__}), checked {date.today()}."
            missing += 1
            print(f"no words  {note.stem[:70]}: {type(exc).__name__}")
        note.write_text(without_transcript(text).rstrip() + f"\n\n{HEADING}\n\n{body}\n", encoding="utf-8")
        time.sleep(1.0)                                # be gentle: one video a second

    print(f"references: {fetched} watched now, {have} already watched, {missing} without captions, "
          f"{skipped} not on YouTube" + (f". {stop}" if stop else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
