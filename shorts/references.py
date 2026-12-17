"""Watch the reference videos: put what each one says into its Obsidian note.

    python shorts/references.py [--vault "C:\\Hellspace\\Viral Research"] [--limit 40]

For every note in <vault>/Videos that links a YouTube video and has no "## Transcript" section yet,
the free youtube-transcript-api (vendor/transcripts) fetches the video's captions and they are
added to the note, with a timestamp every few lines. Notes stay otherwise unchanged.

When the video has no captions, Agent Reach (agent-reach.exe, installed with uv)
is asked once for the same video's subtitles as a second source. Each video is fetched by one
source at most once per run, and the note records which source gave the words. No vidIQ.

When neither source has words, the video's audio is downloaded with yt-dlp and transcribed on this
PC with faster-whisper (GPU, int8_float16, model "small"; REF_WHISPER_MODEL=medium for more
accuracy). Videos longer than --whisper-max-minutes (30) are skipped; --no-whisper turns it off.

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


WHISPER_MODEL = os.environ.get("REF_WHISPER_MODEL", "small")   # small or medium both fit the 3060 Ti's 8 GB
_whisper = None


def _cuda_dlls() -> None:
    """faster-whisper's GPU path needs cuBLAS and cuDNN; pip ships them as nvidia-* wheels whose
    DLL folders Windows does not search on its own."""
    try:
        import nvidia
    except ImportError:
        return
    for base in getattr(nvidia, "__path__", []):
        for sub in ("cublas", "cudnn", "cuda_runtime"):
            d = Path(base) / sub / "bin"
            if d.is_dir():
                os.add_dll_directory(str(d))
                os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")


def _load_whisper():
    global _whisper
    if _whisper is None:
        from faster_whisper import WhisperModel
        _cuda_dlls()
        try:
            _whisper = (WhisperModel(WHISPER_MODEL, device="cuda", compute_type="int8_float16"), "GPU")
        except Exception:                                  # no CUDA libraries: slower, still free
            _whisper = (WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8"), "CPU")
    return _whisper


def _audio16k(path: Path):
    """Decode to 16 kHz mono float32 ourselves: faster-whisper 1.2's own decoder passes an argument
    (metadata_errors) that PyAV 17 removed, so handing it a file fails with a TypeError."""
    import av
    import numpy as np
    out = []
    with av.open(str(path)) as box:
        rs = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in box.decode(audio=0):
            out += [f.to_ndarray().reshape(-1) for f in rs.resample(frame)]
        out += [f.to_ndarray().reshape(-1) for f in rs.resample(None)]
    return (np.concatenate(out).astype(np.float32) / 32768.0) if out else np.zeros(0, np.float32)


def whisper_transcript(vid: str, max_minutes: float) -> tuple[str | None, str]:
    """Last, local source for a video with no captions: yt-dlp downloads the audio, faster-whisper
    transcribes it on this PC. (markdown or None, why not). Free; nothing leaves the PC but the download."""
    try:
        import yt_dlp
        from faster_whisper import WhisperModel  # noqa: F401  (fail early with a clear reason)
    except ImportError as exc:
        return None, f"whisper fallback not installed ({exc.name})"
    import tempfile
    url = f"https://www.youtube.com/watch?v={vid}"
    with tempfile.TemporaryDirectory(prefix="refaudio-") as tmp:
        opts = {"quiet": True, "no_warnings": True, "noprogress": True, "format": "bestaudio/best", "noplaylist": True,
                "outtmpl": str(Path(tmp) / "%(id)s.%(ext)s"),
                "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {int(max_minutes * 60)}")}
        with yt_dlp.YoutubeDL(opts) as y:
            info = y.extract_info(url, download=True)
        files = list(Path(tmp).glob(f"{vid}.*"))
        if not files:
            return None, f"longer than {max_minutes:.0f} min, not transcribed (raise --whisper-max-minutes)"
        model, where = _load_whisper()
        segments, lang = model.transcribe(_audio16k(files[0]), vad_filter=True, beam_size=5)
        segments = list(segments)
        body = as_markdown(segments)
    if sum(len(s.text.split()) for s in segments) < 8:        # music or silence: whisper invents "you", "thanks"
        return None, "whisper heard no speech"
    return f"Transcribed {datetime.now():%Y-%m-%d} on this PC by faster-whisper ({WHISPER_MODEL}, {where}, " \
           f"language {lang.language}); the video has no captions.\n\n{body}", ""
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
    ap.add_argument("--whisper-max-minutes", type=float, default=30,
                    help="captionless videos up to this long are transcribed locally with faster-whisper")
    ap.add_argument("--no-whisper", action="store_true", help="skip the local faster-whisper fallback")
    a = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):              # an emoji in a note's title used to crash the run on a
        try:                                             # cp1252 console before the note was saved
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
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

    have = fetched = missing = skipped = by_reach = by_whisper = 0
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
        if not body and not stop and not a.no_whisper:   # still nothing: transcribe the audio here, for free
            try:
                words, why = auditor.call("public", whisper_transcript, vid, a.whisper_max_minutes,
                                          what=f"audio for whisper {vid}")
                if words:
                    body = words
                    by_whisper += 1
                else:
                    first_fail += f"; whisper: {why[:80]}"
            except (auditor.Blocked, auditor.Paused) as exc:
                stop = f"Auditor stopped this run: {exc}"
            except Exception as exc:
                first_fail += f"; whisper: {type(exc).__name__}: {str(exc)[:80]}"
        if stop:
            print(stop)
            continue
        if body:
            fetched += 1
            print(f"watched   {note.stem[:70]}" + (" (Agent Reach)" if "Agent Reach" in body[:60] else "")
                  + (" (faster-whisper)" if body.startswith("Transcribed") else ""))
        else:
            body = f"Not available ({first_fail}), checked {date.today()}."
            missing += 1
            print(f"no words  {note.stem[:70]}: {first_fail}")
        note.write_text(without_transcript(text).rstrip() + f"\n\n{HEADING}\n\n{body}\n", encoding="utf-8")

    print(f"references: {fetched} watched now ({by_reach} by Agent Reach, {by_whisper} by faster-whisper), {have} already watched, "
          f"{missing} without captions, {skipped} not on YouTube" + (f". {stop}" if stop else "")
)
    return 0


if __name__ == "__main__":
    sys.exit(main())
