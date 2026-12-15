"""Links: accounts and videos the owner wants the agents to study and replicate.

The review page's Links section adds them. For every link this module
  - checks it (a real http(s) link, the right type, not already added),
  - writes a note into the Obsidian vault: <vault>/Viral Research/Links/Accounts|Videos/<name>.md
    with frontmatter (url, type, platform, date_added, status) and a "My notes" section for the owner,
  - keeps it in runtime/links.json (the agents' queue) and
  - sends a job to the Writer agent: shorts/replicate.py <id>, which researches the link and writes
    the owner's own version. Its status moves queued -> researching -> writing -> done
    (or needs_signin / failed, with the reason; Retry sends it again).

    python -m agentwhip.links list
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parents[1]
STORE = Path(os.environ.get("AGENTWHIP_LINKS_STORE") or ROOT / "runtime" / "links.json")
VAULT = Path(os.environ.get("AGENTWHIP_LINKS_VAULT") or r"C:\Hellspace\Viral Research")
FOLDERS = {"account": "Accounts", "video": "Videos"}
STATUSES = {"queued": "Queued", "researching": "Researching", "writing": "Writing your version",
            "done": "Done", "needs_signin": "Needs sign-in", "failed": "Failed"}
_lock = threading.Lock()

# host -> (platform key, name shown)
HOSTS = {
    "youtube.com": ("youtube", "YouTube"), "youtu.be": ("youtube", "YouTube"),
    "tiktok.com": ("tiktok", "TikTok"),
    "instagram.com": ("instagram", "Instagram"),
    "x.com": ("twitter", "Twitter/X"), "twitter.com": ("twitter", "Twitter/X"),
    "reddit.com": ("reddit", "Reddit"), "redd.it": ("reddit", "Reddit"),
    "facebook.com": ("facebook", "Facebook"), "fb.watch": ("facebook", "Facebook"),
    "bilibili.com": ("bilibili", "Bilibili"), "b23.tv": ("bilibili", "Bilibili"),
    "xiaohongshu.com": ("xiaohongshu", "Xiaohongshu"), "xhslink.com": ("xiaohongshu", "Xiaohongshu"),
    "threads.net": ("threads", "Threads"), "threads.com": ("threads", "Threads"),
    "twitch.tv": ("twitch", "Twitch"), "kick.com": ("kick", "Kick"), "bsky.app": ("bluesky", "Bluesky"),
    "pinterest.com": ("pinterest", "Pinterest"), "snapchat.com": ("snapchat", "Snapchat"),
    "linkedin.com": ("linkedin", "LinkedIn"), "vimeo.com": ("vimeo", "Vimeo"), "rumble.com": ("rumble", "Rumble"),
}
TRACKING = re.compile(r"^(utm_.*|si|feature|igsh|igshid|ref|ref_src|s|t|pp|fbclid|gclid|is_from_webapp|sender_device|_r)$")
IG_RESERVED = {"explore", "accounts", "direct", "stories", "about", "developer", "legal"}


class LinkError(ValueError):
    pass


# ---------------------------------------------------------------- reading a link
def _host(netloc: str) -> str:
    h = netloc.lower().split("@")[-1].split(":")[0]
    for p in ("www.", "m.", "mobile.", "old.", "new.", "vm.", "vt.", "web."):
        if h.startswith(p):
            h = h[len(p):]
    return h


def _platform(host: str) -> tuple[str, str]:
    for h, p in HOSTS.items():
        if host == h or host.endswith("." + h):
            return p
    return "web", host


def inspect(raw: str) -> dict:
    """What a link is: platform, kind ('account' / 'video' / None if it can't tell), a clean url and a key
    that is the same for two spellings of one link. Raises LinkError for anything that is not a link."""
    s = raw.strip().strip("<>\"'()[],")
    if not s:
        raise LinkError("empty")
    if len(s) > 2000:
        raise LinkError("too long to be a link")
    if not re.match(r"^https?://", s, re.I):
        if re.match(r"^[\w-]+(\.[\w-]+)+(/|$)", s):
            s = "https://" + s
        else:
            raise LinkError("not a link (it should start with https://)")
    u = urlsplit(s)
    host = _host(u.netloc)
    if not host or "." not in host or " " in s:
        raise LinkError("not a link (no website in it)")
    key, name = _platform(host)
    parts = [p for p in u.path.split("/") if p]
    q = {k: v for k, v in parse_qs(u.query).items() if not TRACKING.match(k)}
    kind, ident, handle = None, "/".join(parts), ""

    if key == "youtube":
        if host == "youtu.be" and parts:
            kind, ident = "video", parts[0]
        elif "v" in q and parts[:1] == ["watch"]:
            kind, ident = "video", q["v"][0]
        elif parts[:1] in (["shorts"], ["live"], ["embed"]) and len(parts) > 1:
            kind, ident = "video", parts[1]
        elif parts and parts[0].startswith("@"):
            kind, ident, handle = "account", parts[0].lower(), parts[0]
        elif parts[:1] in (["channel"], ["c"], ["user"]) and len(parts) > 1:
            kind, ident, handle = "account", f"{parts[0]}/{parts[1]}", parts[1]
        else:
            raise LinkError("not a YouTube channel or video link")
        clean = (f"https://www.youtube.com/watch?v={ident}" if kind == "video"
                 else f"https://www.youtube.com/{ident if ident.startswith('@') else ident}")
        if not re.fullmatch(r"[\w@./-]{2,100}", ident):
            raise LinkError("this YouTube link looks broken")
        return _done(raw, key, name, kind, f"{key}:{kind}:{ident.lower() if kind == 'account' else ident}", clean, handle or ident)

    if key == "tiktok":
        if len(parts) >= 3 and parts[1] in ("video", "photo"):
            kind, ident, handle = "video", parts[2], parts[0]
        elif parts and parts[0].startswith("@"):
            kind, ident, handle = "account", parts[0].lower(), parts[0]
    elif key == "instagram":
        if parts[:1] in (["reel"], ["reels"], ["p"], ["tv"]) and len(parts) > 1:
            kind, ident = "video", parts[1]
        elif len(parts) >= 3 and parts[1] in ("reel", "p"):
            kind, ident, handle = "video", parts[2], parts[0]
        elif len(parts) == 1 and parts[0] not in IG_RESERVED:
            kind, ident, handle = "account", parts[0].lower(), parts[0]
    elif key == "twitter":
        if len(parts) >= 3 and parts[1] == "status":
            kind, ident, handle = "video", parts[2], parts[0]
        elif len(parts) == 1 and parts[0] not in ("home", "explore", "search", "i"):
            kind, ident, handle = "account", parts[0].lower(), parts[0]
    elif key == "reddit":
        if "comments" in parts or host == "redd.it":
            kind = "video"
            ident = parts[parts.index("comments") + 1] if "comments" in parts and len(parts) > parts.index("comments") + 1 else ident
        elif parts[:1] in (["user"], ["u"], ["r"]) and len(parts) > 1:
            kind, ident, handle = "account", f"{parts[0]}/{parts[1].lower()}", parts[1]
    elif key == "facebook":
        if host == "fb.watch" or "videos" in parts or parts[:1] in (["watch"], ["reel"], ["share"]):
            kind = "video"
            ident = (q.get("v") or [ident])[0]
        elif parts:
            kind, ident, handle = "account", parts[0].lower(), parts[0]
    elif key == "twitch":
        if parts[:1] == ["videos"] or "clip" in parts:
            kind = "video"
        elif len(parts) == 1:
            kind, handle = "account", parts[0]

    query = urlencode({k: v[0] for k, v in sorted(q.items())})
    clean = urlunsplit(("https", host if key == "web" else (urlsplit(s).netloc.lower().split(":")[0]),
                        u.path.rstrip("/") or "/", query, ""))
    return _done(raw, key, name, kind, f"{key}:{kind or '?'}:{ident.lower() or host}", clean, handle or ident)


def _done(raw, key, name, kind, dedup, clean, label) -> dict:
    return {"platform": key, "platform_name": name, "kind": kind, "key": dedup, "url": clean,
            "label": (label or clean)[:80], "raw": raw.strip()}


def split_links(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,]+", text or "") if t.strip()]


# ---------------------------------------------------------------- the queue
def load() -> list[dict]:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def _save(items: list[dict]) -> None:
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    for _ in range(20):
        try:
            tmp.replace(STORE)
            return
        except PermissionError:          # Windows: someone is reading it this instant
            time.sleep(0.05)
    tmp.replace(STORE)


class _FileLock:
    """Between processes too: the review page and the Writer's job both change the queue."""
    def __init__(self):
        self.path = STORE.with_suffix(".lock")

    def __enter__(self):
        STORE.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(200):
            try:
                self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > 30:   # left behind by a crash
                        self.path.unlink()
                except OSError:
                    pass
                time.sleep(0.05)
        raise RuntimeError("the links queue is busy; try again")

    def __exit__(self, *exc):
        os.close(self.fd)
        self.path.unlink(missing_ok=True)


def get(link_id: str) -> dict | None:
    return next((x for x in load() if x["id"] == link_id), None)


def add(kind: str, text: str, send=None) -> dict:
    """Add every link in text as kind ('account' or 'video'). Returns {"added": [...], "errors": [...]}."""
    if kind not in FOLDERS:
        raise LinkError("choose Account or Video")
    tokens = split_links(text)
    if not tokens:
        raise LinkError("paste at least one link")
    if len(tokens) > 100:
        raise LinkError("at most 100 links at once")
    added, errors = [], []
    with _lock, _FileLock():
        items = load()
        known, batch = {x["key"] for x in items}, set()
        for tok in tokens:
            try:
                info = inspect(tok)
            except LinkError as exc:
                errors.append({"link": tok, "error": str(exc)})
                continue
            if info["kind"] and info["kind"] != kind:
                other = "Video" if info["kind"] == "video" else "Account"
                errors.append({"link": tok, "error": f"this is {'a video/post' if info['kind'] == 'video' else 'an account'} link: switch to {other}"})
                continue
            if info["key"] in known:
                errors.append({"link": tok, "error": "already added"})
                continue
            if info["key"] in batch:
                errors.append({"link": tok, "error": "listed twice in what you pasted"})
                continue
            item = {"id": time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2), "kind": kind,
                    "platform": info["platform"], "platform_name": info["platform_name"], "url": info["url"],
                    "key": info["key"], "label": info["label"], "added": time.strftime("%Y-%m-%d %H:%M"),
                    "status": "queued", "detail": "waiting for the Writer agent", "updated": time.strftime("%Y-%m-%d %H:%M")}
            item["note"] = str(_write_note(item))
            items.append(item)
            batch.add(info["key"])
            added.append(item)
        _save(items)
    for item in added:
        (send or send_job)(item)
    return {"added": added, "errors": errors}


def set_status(link_id: str, status: str, detail: str = "") -> dict | None:
    if status not in STATUSES:
        raise ValueError(f"unknown status {status}")
    with _lock, _FileLock():
        items = load()
        item = next((x for x in items if x["id"] == link_id), None)
        if not item:
            return None
        item.update(status=status, detail=detail, updated=time.strftime("%Y-%m-%d %H:%M"))
        _save(items)
    _note_status(Path(item["note"]), status)
    return item


def retry(link_id: str, send=None) -> dict:
    item = get(link_id)
    if not item:
        raise LinkError("no such link")
    if item["status"] not in ("failed", "needs_signin", "done"):
        raise LinkError("it is still being worked on")
    item = set_status(link_id, "queued", "sent to the Writer agent again")
    (send or send_job)(item)
    return item


def remove(link_id: str) -> None:
    """Take it off the queue. The vault note stays (it may hold the owner's notes)."""
    with _lock, _FileLock():
        items = load()
        item = next((x for x in items if x["id"] == link_id), None)
        if not item:
            raise LinkError("no such link")
        if item["status"] in ("researching", "writing"):
            raise LinkError("the Writer is working on it right now; wait until it finishes")
        _save([x for x in items if x["id"] != link_id])


def listing() -> list[dict]:
    out = []
    for x in reversed(load()):
        x = dict(x)
        x["status_label"] = STATUSES.get(x["status"], x["status"])
        x["obsidian"] = "obsidian://open?path=" + _quote(x.get("note", ""))
        out.append(x)
    return out


def _quote(s: str) -> str:
    from urllib.parse import quote
    return quote(s, safe="")


def send_job(item: dict) -> None:
    """Queue shorts/replicate.py for the Writer agent through the dashboard's job inbox."""
    inbox = ROOT / "inbox"
    inbox.mkdir(exist_ok=True)
    job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    job = {"title": f"replicate {item['platform_name']} {item['kind']}: {item['label']}"[:80], "role": "writer",
           "cwd": str(ROOT), "command": [sys.executable, "-u", "shorts/replicate.py", item["id"]]}
    tmp = inbox / f"{job_id}.tmp"
    tmp.write_text(json.dumps(job), encoding="utf-8")
    tmp.replace(inbox / f"{job_id}.json")


# ---------------------------------------------------------------- the vault note
def _note_name(item: dict) -> str:
    base = f"{item['platform_name']} - {item['label']}"
    base = re.sub(r'[\\/:*?"<>|#^\[\]]+', " ", base).replace("/", " ")
    return re.sub(r"\s+", " ", base).strip()[:90] or item["id"]


def _write_note(item: dict) -> Path:
    folder = VAULT / "Links" / FOLDERS[item["kind"]]
    folder.mkdir(parents=True, exist_ok=True)
    name, n = _note_name(item), 1
    path = folder / f"{name}.md"
    while path.exists():
        n += 1
        path = folder / f"{name} ({n}).md"
    what = "account" if item["kind"] == "account" else "video"
    path.write_text(f"""---
url: "{item['url']}"
type: {item['kind']}
platform: {item['platform_name']}
date_added: {item['added'][:10]}
status: {item['status']}
link_id: {item['id']}
tags: [link, {item['kind']}]
---
# {item['platform_name']} {what}: {item['label']}

[Open the {what}]({item['url']})

## My notes
<!-- Write anything here: what you like about it, what to copy or avoid. The Writer agent reads this. -->


## Research
_Waiting for the Writer agent._

## My version
_Waiting for the Writer agent._
""", encoding="utf-8")
    return path


def _note_status(path: Path, status: str) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    text = re.sub(r"^status:.*$", f"status: {status}", text, count=1, flags=re.M)
    path.write_text(text, encoding="utf-8")


def note_section(path: Path, heading: str) -> str:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    m = re.search(rf"^## {re.escape(heading)}\n(.*?)(?=^## |\Z)", text, re.M | re.S)
    body = m.group(1) if m else ""
    return re.sub(r"<!--.*?-->", "", body, flags=re.S).strip()


def set_note_section(path: Path, heading: str, body: str) -> None:
    text = path.read_text(encoding="utf-8")
    pat = re.compile(rf"(^## {re.escape(heading)}\n)(.*?)(?=^## |\Z)", re.M | re.S)
    if pat.search(text):
        text = pat.sub(lambda m: m.group(1) + body.strip() + "\n\n", text, count=1)
    else:
        text = text.rstrip() + f"\n\n## {heading}\n{body.strip()}\n"
    path.write_text(text, encoding="utf-8")


if __name__ == "__main__":
    for x in listing():
        print(f"{x['status_label']:<22} {x['kind']:<8} {x['platform_name']:<12} {x['url']}")
