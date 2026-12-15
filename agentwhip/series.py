"""Miniseries: series bibles the owner drops on the review page, and the episodes made from them.

    series/<id>/bible.<ext>     the file as dropped (kept as it was)
    series/<id>/bible.md        its text, which every stage reads
    series/<id>/series.json     title, file, episodes and each episode's job

Accepted: .md, .txt, .docx, .json (and .pdf only if the pypdf package is installed). A file is a
series bible when it has real text (at least ~80 words) and talks about at least one of: premise or
logline, characters, world or setting, tone, episodes or season. Anything else is refused with the reason.

"Make episodes" queues shorts/episode.py for the Writer agent, one job per episode, in order. Each
job writes the episode from the bible into videos/<id>-eNN/ (where the review page shows it) and
queues its render for the Producer. Progress is read from those files and the job outbox.

    python -m agentwhip.series        (prints the list)
"""
from __future__ import annotations

import io
import json
import os
import re
import secrets
import sys
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = Path(os.environ.get("AGENTWHIP_SERIES_DIR") or ROOT / "series")
VIDEOS = ROOT / "videos"
FORMATS = (".md", ".markdown", ".txt", ".docx", ".json", ".pdf")
MAX_BYTES = 5 * 1024 * 1024
SIGNS = ("premise", "logline", "character", "cast", "protagonist", "villain", "world", "setting", "tone",
         "episode", "season", "series", "arc", "synopsis", "story", "plot", "theme")
_lock = threading.Lock()


class BibleError(ValueError):
    pass


# ---------------------------------------------------------------- reading a bible
def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16"):
        try:
            text = data.decode(enc)
            if enc == "utf-16" and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return text
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _docx(data: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError):
        raise BibleError("this .docx file is damaged or is not really a Word document")
    out = []
    for para in re.findall(r"<w:p[ >].*?</w:p>", xml, re.S):
        style = re.search(r'<w:pStyle w:val="([^"]+)"', para)
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", para))
        text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'")
        if style and re.match(r"(Heading|Title)", style.group(1)) and text.strip():
            level = re.search(r"\d", style.group(1))
            text = "#" * (int(level.group()) if level else 1) + " " + text
        out.append(text)
    return "\n".join(out)


def _pdf(data: bytes) -> str:
    try:
        import pypdf
    except ImportError:
        raise BibleError("PDF can't be read on this PC: save the bible as .docx, .md or .txt and drop that instead")
    try:
        return "\n".join((pg.extract_text() or "") for pg in pypdf.PdfReader(io.BytesIO(data)).pages)
    except Exception as exc:   # noqa: BLE001
        raise BibleError(f"this PDF could not be read ({type(exc).__name__})")


def _json(data: bytes) -> tuple[str, str]:
    try:
        obj = json.loads(_decode(data))
    except ValueError as exc:
        raise BibleError(f"this .json file is not valid JSON ({exc})")
    if not isinstance(obj, dict):
        raise BibleError("a .json bible must be an object with fields like title, premise, characters, episodes")
    title = str(obj.get("title") or obj.get("name") or obj.get("series") or "")

    def md(v, depth=2):
        if isinstance(v, dict):
            return "\n".join(f"{'#' * depth} {k}\n{md(x, depth + 1)}" for k, x in v.items())
        if isinstance(v, list):
            return "\n".join(f"- {md(x, depth + 1) if isinstance(x, (dict, list)) else x}" for x in v)
        return str(v)
    return md(obj), title


def read_bible(filename: str, data: bytes) -> tuple[str, str]:
    """(text as Markdown, series title). Raises BibleError saying why the file can't be used."""
    ext = Path(filename).suffix.lower()
    if ext not in FORMATS:
        raise BibleError(f"{ext or 'files without an extension'} can't be read: use .md, .txt, .docx or .json")
    if not data:
        raise BibleError("the file is empty")
    if len(data) > MAX_BYTES:
        raise BibleError("the file is larger than 5 MB; a series bible should be text")
    title = ""
    if ext == ".docx":
        text = _docx(data)
    elif ext == ".pdf":
        text = _pdf(data)
    elif ext == ".json":
        text, title = _json(data)
    else:
        if b"\x00" in data[:4096] and not data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            raise BibleError("this is not a text file (it has binary data in it)")
        text = _decode(data)
    text = re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()
    words = len(re.findall(r"\w+", text))
    if words < 80:
        raise BibleError(f"there is too little text to make a series from ({words} words; a bible needs at least 80)")
    low = text.lower()
    found = [s for s in SIGNS if s in low]
    if not found:
        raise BibleError("this doesn't look like a series bible: it never mentions a premise, characters, world, tone or episodes")
    if not title:
        m = re.search(r"^\s*#\s+(.+)$", text, re.M) or re.search(r"^\s*(?:series\s+)?title\s*[:\-]\s*(.+)$", text, re.M | re.I)
        title = m.group(1).strip() if m else ""
    title = re.sub(r"[*_`#]", "", title).strip()[:80] or Path(filename).stem.replace("_", " ").replace("-", " ").strip()
    return text, title


# ---------------------------------------------------------------- the store
def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:28] or "series"


def _load(sid: str) -> dict | None:
    try:
        return json.loads((DIR / sid / "series.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _save(s: dict) -> None:
    f = DIR / s["id"] / "series.json"
    tmp = f.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(s, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def get(sid: str) -> dict | None:
    return _load(sid) if re.fullmatch(r"[a-z0-9-]{1,40}", sid or "") else None


def bible_text(sid: str) -> str:
    return (DIR / sid / "bible.md").read_text(encoding="utf-8")


def add(filename: str, data: bytes) -> dict:
    """Load one dropped file. Returns the new series; raises BibleError if it can't be used."""
    filename = Path((filename or "").replace("\\", "/")).name or "bible.txt"
    text, title = read_bible(filename, data)
    with _lock:
        DIR.mkdir(parents=True, exist_ok=True)
        for f in DIR.glob("*/bible.md"):
            if f.read_text(encoding="utf-8") == text:
                raise BibleError(f"this bible is already loaded (as '{(_load(f.parent.name) or {}).get('title', f.parent.name)}')")
        sid, n = _slug(title), 1
        while (DIR / sid).exists():
            n += 1
            sid = f"{_slug(title)}-{n}"
        (DIR / sid).mkdir()
        (DIR / sid / f"bible{Path(filename).suffix.lower()}").write_bytes(data)
        (DIR / sid / "bible.md").write_text(text, encoding="utf-8")
        s = {"id": sid, "title": title, "file": filename, "loaded": time.strftime("%Y-%m-%d %H:%M"),
             "words": len(re.findall(r"\w+", text)), "preview": text[:400], "episodes": []}
        _save(s)
    return s


def make_episodes(sid: str, count: int, send=None) -> dict:
    """Queue `count` more episodes for the Writer agent (one job each, in order)."""
    if not isinstance(count, int) or not 1 <= count <= 12:
        raise BibleError("make between 1 and 12 episodes at a time")
    with _lock:
        s = get(sid)
        if not s:
            raise BibleError("no such series")
        start = len(s["episodes"]) + 1
        new = []
        for n in range(start, start + count):
            ep = {"n": n, "folder": f"videos/{sid[:30]}-e{n:02d}", "status": "queued", "detail": "waiting for the Writer agent",
                  "title": "", "render_job": "", "queued": time.strftime("%Y-%m-%d %H:%M")}
            s["episodes"].append(ep)
            new.append(ep)
        _save(s)
    for ep in new:
        (send or _send)(f"{s['title'][:40]}: write episode {ep['n']}", "writer",
                        [sys.executable, "-u", "shorts/episode.py", sid, str(ep["n"])])
    return s


def update_episode(sid: str, n: int, **fields) -> None:
    with _lock:
        s = get(sid)
        if not s:
            return
        for ep in s["episodes"]:
            if ep["n"] == n:
                ep.update(fields, updated=time.strftime("%Y-%m-%d %H:%M"))
        _save(s)


def retry_episode(sid: str, n: int, send=None) -> None:
    s = get(sid)
    ep = next((e for e in (s or {}).get("episodes", []) if e["n"] == n), None)
    if not ep:
        raise BibleError("no such episode")
    if _render_state(ep)[0] != "failed":
        raise BibleError("only a failed episode can be tried again")
    update_episode(sid, n, status="queued", detail="sent to the Writer agent again", render_job="")
    (send or _send)(f"{s['title'][:40]}: write episode {n}", "writer", [sys.executable, "-u", "shorts/episode.py", sid, str(n)])


def remove(sid: str) -> None:
    """Forget the series (its folder moves to series/.removed). Episodes already made stay in videos/."""
    with _lock:
        s = get(sid)
        if not s:
            raise BibleError("no such series")
        if any(ep["status"] in ("writing", "rendering") for ep in s["episodes"]):
            raise BibleError("an episode is being made right now; wait until it finishes")
        dest = DIR / ".removed" / f"{sid}-{time.strftime('%Y%m%d-%H%M%S')}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        (DIR / sid).rename(dest)


def _send(title: str, role: str, command: list[str]) -> str:
    inbox = ROOT / "inbox"
    inbox.mkdir(exist_ok=True)
    job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    tmp = inbox / f"{job_id}.tmp"
    tmp.write_text(json.dumps({"title": title[:80], "role": role, "cwd": str(ROOT), "command": command}), encoding="utf-8")
    tmp.replace(inbox / f"{job_id}.json")
    return job_id


# ---------------------------------------------------------------- progress, for the page
def _render_state(ep: dict) -> tuple[str, str, float | None]:
    folder = ROOT / ep["folder"]
    if (folder / "short.mp4").exists() and ep["status"] in ("rendering", "render_queued", "ready"):
        return "ready", "rendered: watch it and say Yes or No below", 1.0
    job = ep.get("render_job")
    if ep["status"] not in ("rendering", "render_queued") or not job:
        return ep["status"], ep.get("detail", ""), None
    out = ROOT / "outbox"
    res = out / f"{job}.json"
    if res.exists():
        try:
            r = json.loads(res.read_text(encoding="utf-8"))
        except ValueError:
            r = {}
        if not r.get("ok"):
            return "failed", f"the render failed: {r.get('why', '')} (its log: outbox/{job}.log)", None
        return "failed", "the render finished but made no video", None
    log = out / f"{job}.log"
    if not log.exists():
        return "render_queued", "waiting for the Producer (renders run one at a time)", None
    prog = None
    try:
        with open(log, "rb") as f:
            f.seek(max(0, log.stat().st_size - 20000))
            for m in re.finditer(rb"@@progress ([0-9.]+)", f.read()):
                prog = float(m.group(1))
    except OSError:
        pass
    return "rendering", "the Producer is recording and rendering it", prog


LABELS = {"queued": "Queued", "writing": "Writing", "render_queued": "Waiting to render", "rendering": "Rendering",
          "ready": "Ready for review", "failed": "Failed"}


def listing() -> list[dict]:
    out = []
    if not DIR.exists():
        return out
    for f in sorted(DIR.glob("*/series.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        s = _load(f.parent.name)
        if not s:
            continue
        for ep in s["episodes"]:
            ep["status"], ep["detail"], ep["progress"] = _render_state(ep)
            ep["label"] = LABELS.get(ep["status"], ep["status"])
            ep["video"] = Path(ep["folder"]).name
        out.append(s)
    return out


if __name__ == "__main__":
    for s in listing():
        print(f"{s['title']}  ({s['file']}, {s['words']} words)")
        for ep in s["episodes"]:
            print(f"   e{ep['n']:02d} {ep['label']:<18} {ep.get('title', '')}  {ep['detail']}")
