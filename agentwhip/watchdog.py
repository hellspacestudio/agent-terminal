"""Watchdog: watches your niche, keeps notes in Obsidian, and grows the team when needed.

Every `interval_minutes` it:

    1. reads the sources  - RSS/Atom feeds and YouTube search (official API)
    2. analyses the batch - Claude, or a simple no-AI analyser, turns videos into
                            findings: formats, topics and breakout videos
    3. writes the vault   - one Markdown note per finding; a finding that matches
                            an existing note updates it instead of duplicating it
    4. checks the team    - if enough findings call for a capability that no
                            agent covers, it creates (or proposes) one agent

The spawn rule, in one sentence: a capability gets an agent when at least
`min_evidence` different findings called for it within `window_days` and no
current agent covers it. Capabilities are the ones listed in the config, so the
watchdog can never invent a kind of agent you did not describe.

Safeguards: a total cap, a cap on watchdog-made agents, a cooldown between
spawns, one agent per capability, and a written reason for every decision in
the vault's "Agents/Spawn log" note and in runtime/watchdog_state.json.
"""
from __future__ import annotations

import json
import os
import queue
import re
import statistics
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import auditor
from .config import AgentSpec, TaskSpec, WatchdogConfig
from .manager import Manager

STOP = set("""a about after all also and are back been before being but can could did does every from get
going have here how into its just like make more most much never not now off one only our out over part
short shorts some than that the their them then there these they this what when where which while who why
will with would you your video videos viral official new""".split())
TYPE_FOLDER = {"format": "Formats", "topic": "Topics", "breakout": "Breakouts"}
PLATFORMS = {"youtube": "youtube", "youtu.be": "youtube", "tiktok": "tiktok", "instagram": "instagram", "reddit": "reddit"}


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if len(w) > 3 and w not in STOP]


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


# ---------------------------------------------------------------- sources

_NET_OK: dict[str, float] = {}


def wait_for_network(host: str, limit: float = 90.0, step: float = 3.0) -> bool:
    """Right after the PC wakes from sleep the network adapter needs a few seconds before DNS works,
    and the scheduled scan used to fire in that gap (getaddrinfo failed). Wait until the host resolves,
    up to `limit` seconds. A success is remembered for 5 minutes so normal scans pay nothing."""
    import socket
    if not host or time.time() - _NET_OK.get(host, 0) < 300:
        return True
    end = time.time() + limit
    while True:
        try:
            socket.getaddrinfo(host, 443)
            _NET_OK[host] = time.time()
            return True
        except OSError:
            if time.time() >= end:
                return False
            time.sleep(step)


def served_certificate(host: str) -> str:
    """Diagnosis only, after a verified request failed: which certificate did that host actually serve,
    and from which IP? Nothing from this connection is used except the certificate's names."""
    import socket
    import ssl
    try:
        ip = socket.getaddrinfo(host, 443)[0][4][0]
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        with ctx.wrap_socket(socket.create_connection((ip, 443), timeout=10), server_hostname=host) as s:
            der = s.getpeercert(True)
        try:
            from cryptography import x509
            c = x509.load_der_x509_certificate(der)
            return f"{ip} served subject '{c.subject.rfc4514_string()}' issuer '{c.issuer.rfc4514_string()}'"
        except ImportError:
            return f"{ip} served a {len(der)}-byte certificate"
    except Exception as exc:                                   # diagnosis must never hide the real error
        return f"could not read the served certificate ({type(exc).__name__}: {exc})"


def _fetch(url: str, headers: dict | None = None) -> bytes:
    host = urllib.parse.urlsplit(url).hostname or ""
    wait_for_network(host)
    req = urllib.request.Request(url, headers={"User-Agent": "agentwhip-watchdog", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read()
    except urllib.error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" in str(exc):           # verification stays on; just record who answered
            raise urllib.error.URLError(f"{exc.reason} [{served_certificate(host)}]") from exc
        raise


def _get(url: str, headers: dict | None = None) -> bytes:
    """Every YouTube request goes through the Auditor's gate (paced; paused on a block)."""
    host = urllib.parse.urlsplit(url).netloc.lower()
    if "googleapis.com" in host:                                      # official Data API: counted in quota units
        units = 100 if "/search" in url else 1
        return auditor.call("official", _fetch, url, headers, what=f"watchdog API {url.split('?')[0].rsplit('/', 1)[-1]}",
                            units=units, say=None)
    if host.endswith(("youtube.com", "youtu.be")):
        return auditor.call("public", _fetch, url, headers, what=f"watchdog {url.split('?')[0][:60]}", say=None)
    return _fetch(url, headers)


def read_rss(src: dict) -> list[dict]:
    """Any RSS or Atom feed. A YouTube channel's feed is
    https://www.youtube.com/feeds/videos.xml?channel_id=<id> and needs no key."""
    root = ET.fromstring(_get(src["url"]))
    strip = lambda tag: tag.rsplit("}", 1)[-1]
    out = []
    for node in root.iter():
        if strip(node.tag) not in ("entry", "item"):
            continue
        item = {"title": "", "url": "", "date": "", "views": None, "text": "", "source": src.get("name", src["url"])}
        for child in node.iter():
            tag = strip(child.tag)
            if tag == "title" and not item["title"]:
                item["title"] = (child.text or "").strip()
            elif tag == "link" and not item["url"]:
                item["url"] = child.get("href") or (child.text or "").strip()
            elif tag in ("published", "pubDate", "updated") and not item["date"]:
                item["date"] = (child.text or "").strip()[:25]
            elif tag == "statistics" and child.get("views"):
                item["views"] = int(child.get("views"))
            elif tag == "starRating" and child.get("count"):
                item["likes"] = int(child.get("count"))
            elif tag == "description" and not item["text"]:
                item["text"] = re.sub(r"<[^>]+>", " ", child.text or "")[:1500]
        if item["title"] and item["url"]:
            out.append(item)
    return out


def read_youtube_search(src: dict) -> list[dict]:
    """YouTube Data API v3 search, most-viewed recent videos for a query.
    Needs an API key in the environment variable named by `api_key_env`."""
    key = os.environ.get(src.get("api_key_env", "YOUTUBE_API_KEY"), "")
    if not key:
        raise RuntimeError(f"no YouTube API key: set {src.get('api_key_env', 'YOUTUBE_API_KEY')}")
    api, head = "https://www.googleapis.com/youtube/v3/", {"X-goog-api-key": key}
    since = (datetime.now(timezone.utc) - timedelta(days=src.get("days", 7))).strftime("%Y-%m-%dT%H:%M:%SZ")
    q = urllib.parse.urlencode({"part": "snippet", "q": src["query"], "type": "video", "order": "viewCount",
                                "publishedAfter": since, "videoDuration": "short", "maxResults": src.get("max", 25)})
    found = json.loads(_get(api + "search?" + q, head)).get("items", [])
    ids = [f["id"]["videoId"] for f in found if f.get("id", {}).get("videoId")]
    stats = {}
    if ids:
        q = urllib.parse.urlencode({"part": "statistics", "id": ",".join(ids)})
        stats = {v["id"]: v["statistics"] for v in json.loads(_get(api + "videos?" + q, head)).get("items", [])}
    num = lambda vid, key: int(stats[vid][key]) if vid in stats and key in stats[vid] else None
    return [{"title": f["snippet"]["title"], "url": f"https://www.youtube.com/watch?v={f['id']['videoId']}",
             "date": f["snippet"]["publishedAt"], "views": num(f["id"]["videoId"], "viewCount"),
             "likes": num(f["id"]["videoId"], "likeCount"), "comments": num(f["id"]["videoId"], "commentCount"),
             "text": f["snippet"].get("description", "")[:1500], "source": src.get("name", f"YouTube: {src['query']}")}
            for f in found if f.get("id", {}).get("videoId")]


def read_youtube_videos(src: dict) -> list[dict]:
    """Single videos by link or id. With a YouTube API key: full numbers. Without: title and channel only."""
    ids = [re.sub(r"[?&].*$", "", v.rstrip("/").split("/")[-1].split("v=")[-1]) for v in src["videos"]]
    key = os.environ.get(src.get("api_key_env", "YOUTUBE_API_KEY"), "")
    out = []
    if key:
        q = urllib.parse.urlencode({"part": "snippet,statistics", "id": ",".join(ids)})
        for v in json.loads(_get("https://www.googleapis.com/youtube/v3/videos?" + q, {"X-goog-api-key": key})).get("items", []):
            st = v["statistics"]
            n = lambda k: int(st[k]) if k in st else None
            out.append({"title": v["snippet"]["title"], "url": f"https://www.youtube.com/watch?v={v['id']}",
                        "date": v["snippet"]["publishedAt"], "views": n("viewCount"), "likes": n("likeCount"),
                        "comments": n("commentCount"), "text": v["snippet"].get("description", "")[:1500],
                        "source": v["snippet"].get("channelTitle") or src.get("name", "YouTube")})
        return out
    for vid in ids:
        url = f"https://www.youtube.com/watch?v={vid}"
        meta = json.loads(_get("https://www.youtube.com/oembed?" + urllib.parse.urlencode({"url": url, "format": "json"})))
        out.append({"title": meta["title"], "url": url, "date": "", "views": None, "text": "", "source": meta.get("author_name", "YouTube")})
    return out


AGENT_REACH = Path(os.environ.get("USERPROFILE", "")) / ".local" / "bin" / "agent-reach.exe"


def _reach(args: list[str], timeout: float) -> list[dict]:
    """Run the Agent Reach CLI and return its items, or raise with its own error and hint."""
    import subprocess
    exe = os.environ.get("AGENT_REACH_EXE") or str(AGENT_REACH)
    if not Path(exe).exists():
        raise RuntimeError(f"Agent Reach is not installed ({exe})")
    r = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    try:
        data = json.loads(r.stdout or "{}")
    except ValueError:
        raise RuntimeError(f"Agent Reach gave no JSON (exit {r.returncode}): {(r.stderr or r.stdout)[:200]}")
    if not data.get("ok"):
        err = data.get("error") or {}
        raise RuntimeError(f"Agent Reach {err.get('code', 'ERROR')}: {err.get('hint') or err.get('message', '')}")
    return data.get("items") or []


def _reach_paced(args: list[str], timeout: float) -> list[dict]:
    if args[0] != "youtube":          # other platforms: one search per source per scan, not YouTube's lane
        return _reach(args, timeout)
    return auditor.call("public", _reach, args, timeout, what=f"Agent Reach {' '.join(args[:2])}", say=None)


def read_agent_reach(src: dict) -> list[dict]:
    """Agent Reach (agent-reach.exe, no account or key for YouTube): `query` searches the
    platform, `videos` reads single links with their view and like counts. `channel` is the
    Agent Reach channel, default "youtube"."""
    channel, timeout = src.get("channel", "youtube"), float(src.get("timeout", 120))
    found = []
    try:
        if src.get("query"):
            found += _reach_paced([channel, "search", src["query"], "--limit", str(src.get("max", 15))], timeout)
        for target in src.get("videos", []):
            found += _reach_paced([channel, "read", target], timeout)
    except (auditor.Blocked, auditor.Paused):
        # The only fallback: the official API, when you have a key. Never another unofficial reader.
        if channel == "youtube" and src.get("query") and os.environ.get(src.get("api_key_env", "YOUTUBE_API_KEY")):
            return read_youtube_search({**src, "name": src.get("name") or "official API (Agent Reach paused)"})
        raise
    out = []
    for it in found:
        raw = it.get("raw") if isinstance(it.get("raw"), dict) else {}
        url = it.get("url") or ""
        if channel == "youtube" and raw.get("id"):                 # same form as the RSS links, so duplicates merge
            url = f"https://www.youtube.com/watch?v={raw['id']}"
        if not it.get("title") or not url:
            continue
        num = lambda k: int(raw[k]) if isinstance(raw.get(k), (int, float)) else None
        out.append({"title": it["title"], "url": url, "date": it.get("published_at") or "", "views": num("view_count"),
                    "likes": num("like_count"), "text": (it.get("text") or "")[:1500],
                    "source": src.get("name") or it.get("author") or f"Agent Reach: {channel}"})
    return out


READERS = {"rss": read_rss, "youtube_search": read_youtube_search, "youtube_videos": read_youtube_videos,
           "agent_reach": read_agent_reach}

FAKE_BATCHES = [  # invented sample data: three scans' worth
    [("On this island, nobody is allowed to whistle", 4_100_000, "youtube"),
     ("On this island, the tide takes one house a year", 2_900_000, "youtube"),
     ("On this island, every door is painted blue", 860_000, "youtube"),
     ("The lighthouse keeper who never slept", 310_000, "youtube"),
     ("Dungeon run gone wrong part 3", 95_000, "youtube")],
    [("On this island, you never count the boats", 5_600_000, "youtube"),
     ("Why dungeon stories are blowing up on tiktok", 1_200_000, "tiktok"),
     ("Dungeon floor 12 boss reveal", 700_000, "tiktok"),
     ("Dungeon lore in 30 seconds", 450_000, "tiktok"),
     ("Dungeon loot tier list", 88_000, "youtube")],
    [("On this island, the bell rings for someone", 3_300_000, "tiktok"),
     ("Dungeon speedrun fails compilation", 990_000, "tiktok"),
     ("Dungeon boss theme remix", 610_000, "instagram"),
     ("On this island, nobody is allowed to whistle part 2", 7_800_000, "youtube")],
]


# ---------------------------------------------------------------- analysis

def needed(text: str, capabilities: list[dict]) -> list[str]:
    low = text.lower()
    return [c["name"] for c in capabilities if any(k.lower() in low for k in c["keywords"])]


def analyse_simple(items: list[dict], capabilities: list[dict], skip: set = frozenset()) -> list[dict]:
    """No-AI analyser: repeated title openers are formats, repeated words are
    topics, and videos far above the batch's median views are breakouts."""
    findings = []

    def finding(kind, title, summary, why, use, evidence, keys):
        blob = " ".join(e.get("raw", e["title"]) + " " + e["url"] + " " + e.get("text", "") for e in evidence)
        findings.append({"type": kind, "title": title, "summary": summary, "why": why, "use": use,
                         "evidence": evidence, "keywords": sorted(set(keys)), "capabilities": needed(blob, capabilities)})

    openers = Counter()
    for it in items:
        first = re.findall(r"[a-z0-9']+", it["title"].lower())[:3]
        if len(first) == 3:
            openers[" ".join(first)] += 1
    used = set()
    for opener, n in openers.items():
        if n >= 3:
            ev = [it for it in items if it["title"].lower().startswith(opener)]
            used.update(id(e) for e in ev)
            finding("format", f'"{opener.capitalize()}..." titles',
                    f'{n} videos in this scan open their title with "{opener.capitalize()}...".',
                    "A fixed opener makes a series recognisable in the feed and sets up a rule the viewer wants explained.",
                    f'Write your own rule for the same opener pattern, in your theme, and state it in the first two seconds.',
                    ev, words(opener) + words(" ".join(e["title"] for e in ev))[:6])
    counts = Counter(w for it in items for w in set(words(it["title"])))
    for word, n in counts.most_common(8):
        ev = [it for it in items if word in words(it["title"])]
        if n >= 3 and word not in skip and not all(id(e) in used for e in ev):
            finding("topic", f"{word.capitalize()} videos", f'{n} videos in this scan are about "{word}".',
                    "Several creators getting views on the same subject at once usually means audience demand, not luck.",
                    f'Plan a video on "{word}" while it is active; check the evidence for the angle that got the most views.',
                    ev, [word] + words(" ".join(e["title"] for e in ev))[:6])
    views = [it["views"] for it in items if it.get("views")]
    if len(views) >= 4:
        median = statistics.median(views)
        for it in items:
            if it.get("views") and it["views"] >= 3 * median:
                finding("breakout", it["title"], f"{it['views']:,} views, against a median of {median:,.0f} in this scan.",
                        "It beat similar videos by a wide margin, so its hook, title or timing is worth studying.",
                        "Watch it and note the first two seconds, the title pattern and the ending.", [it], words(it["title"]))
    return findings


FINDINGS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["findings"],
    "properties": {"findings": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["type", "title", "summary", "why", "use", "evidence", "keywords", "capabilities"],
        "properties": {
            "type": {"type": "string", "enum": list(TYPE_FOLDER)},
            "title": {"type": "string", "description": "Short stable name for the pattern, reusable across scans"},
            "summary": {"type": "string"}, "why": {"type": "string"}, "use": {"type": "string"},
            "evidence": {"type": "array", "items": {"type": "integer"}, "description": "Numbers of the supporting videos"},
            "keywords": {"type": "array", "items": {"type": "string"}},
            "capabilities": {"type": "array", "items": {"type": "string"}},
        }}}},
}

ANALYST_SYSTEM = """\
You are a trend analyst for a short-form video creator. You are given a numbered list of recent \
videos from the creator's niche, with view counts where known. Find what is worth knowing before \
making the next video and report it as findings.

A "format" is a repeatable structure or title pattern several videos share. A "topic" is a subject \
several videos cover. A "breakout" is one video far outperforming the rest. Report only patterns \
the list actually supports and cite the videos by number; a scan with nothing notable gets an \
empty list. Give each finding a short, stable title so the same pattern gets the same name next \
week. "why" explains why it holds attention; "use" tells the creator how to apply it in their own \
original video, never how to copy one.

Under "capabilities", list which of the team capabilities below the creator would need in order to \
act on the finding, using only the given names. Leave it empty when none applies.

The creator's niche: {niche}
Team capabilities: {capabilities}"""


def analyse_claude(items: list[dict], cfg: WatchdogConfig) -> list[dict]:
    import anthropic
    listing = "\n".join(f"{i}. {it['title']} | {it.get('views') or 'views unknown'} | {it['source']} | {it['url']}"
                        for i, it in enumerate(items))
    caps = "; ".join(f"{c['name']} ({c['purpose']})" for c in cfg.capabilities) or "none defined"
    response = anthropic.Anthropic().messages.create(
        model=cfg.model, max_tokens=16000,
        system=ANALYST_SYSTEM.format(niche=cfg.niche or "not stated", capabilities=caps),
        messages=[{"role": "user", "content": f"<videos>\n{listing}\n</videos>"}],
        output_config={"effort": "medium", "format": {"type": "json_schema", "schema": FINDINGS_SCHEMA}},
    )
    if response.stop_reason != "end_turn":
        raise RuntimeError(f"analysis stopped early ({response.stop_reason})")
    names = {c["name"] for c in cfg.capabilities}
    out = []
    for f in json.loads(next(b.text for b in response.content if b.type == "text"))["findings"]:
        f["evidence"] = [items[i] for i in f["evidence"] if 0 <= i < len(items)]
        f["capabilities"] = [c for c in f["capabilities"] if c in names]   # the model cannot invent a capability
        if f["evidence"]:
            out.append(f)
    return out


# ---------------------------------------------------------------- the vault

class Vault:
    """Owns one folder of an Obsidian vault. Never touches notes outside it."""

    def __init__(self, vault: Path, folder: str, niche: str):
        self.root = Path(vault).resolve() / folder
        if os.name == "nt" and not str(self.root).startswith("\\\\"):
            self.root = Path("\\\\?\\" + str(self.root))   # lets long note titles past Windows' 260-character limit
        self.folder, self.niche = folder, niche
        self.root.mkdir(parents=True, exist_ok=True)

    def notes(self) -> list[dict]:
        out = []
        for kind, sub in TYPE_FOLDER.items():
            for path in sorted((self.root / sub).glob("*.md")):
                text = path.read_text(encoding="utf-8")
                prop = lambda k, d="": (re.search(rf"^{k}: (.*)$", text, re.M) or [0, d])[1].strip().strip('"')
                out.append({"path": path, "title": prop("title", path.stem), "type": kind, "text": text,
                            "updated": prop("updated"), "seen": int(prop("seen", "1") or 1),
                            "keys": set(prop("keywords").strip("[]").replace(",", " ").split())})
        return out

    @staticmethod
    def _evidence_line(e: dict) -> str:
        views = f" - {e['views']:,} views" if e.get("views") else ""
        when = f" - {e['date'][:10]}" if e.get("date") else ""
        title = e["title"].replace("[", "(").replace("]", ")")
        return f"- [{title}]({e['url']}){views}{when} - via {e['source']}"

    def _match(self, finding: dict, notes: list[dict]):
        """An existing note about the same thing: same type and mostly the same title words."""
        mine = set(words(finding["title"])) or {slug(finding["title"])}
        best, score = None, 0.0
        for n in notes:
            if n["type"] != finding["type"]:
                continue
            theirs = set(words(n["title"])) or {slug(n["title"])}
            s = len(mine & theirs) / len(mine | theirs)
            if s > score:
                best, score = n, s
        return best if score >= 0.6 else None

    def save(self, finding: dict, today: str) -> tuple[str, str]:
        """Create the note, or fold the finding into the note that already covers it."""
        notes = self.notes()
        existing = self._match(finding, notes)
        new_lines = [self._evidence_line(e) for e in finding["evidence"]]
        if existing:
            text = existing["text"]
            fresh = [l for l, e in zip(new_lines, finding["evidence"]) if e["url"] not in text]
            if not fresh:
                return existing["title"], "unchanged"
            text = text.replace("\n## How to use it", "\n" + "\n".join(fresh) + "\n\n## How to use it", 1) \
                if "\n\n## How to use it" in text else text + "\n" + "\n".join(fresh) + "\n"
            text = re.sub(r"\n\n\n+## How to use it", "\n\n## How to use it", text)
            text = re.sub(r"^updated: .*$", f"updated: {today}", text, count=1, flags=re.M)
            text = re.sub(r"^seen: .*$", f"seen: {existing['seen'] + 1}", text, count=1, flags=re.M)
            caps = sorted(set(re.findall(r"[\w-]+", (re.search(r"^capabilities: \[(.*)\]$", text, re.M) or [0, ""])[1]))
                          | set(finding["capabilities"]))
            text = re.sub(r"^capabilities: .*$", f"capabilities: [{', '.join(caps)}]", text, count=1, flags=re.M)
            existing["path"].write_text(text, encoding="utf-8")
            return existing["title"], "updated"

        title = re.sub(r'[\\/:*?"<>|#^\[\]]', "", finding["title"]).strip()[:90] or "Untitled finding"
        platforms = sorted({p for e in finding["evidence"] for host, p in PLATFORMS.items() if host in e["url"]})
        tags = ["viral-research", f"viral-research/{finding['type']}"]
        tags += [f"niche/{slug(self.niche)}"] if self.niche else []
        tags += [f"platform/{p}" for p in platforms]
        keys = sorted({slug(k) for k in finding["keywords"] if slug(k)})[:10]
        related = [n["title"] for n in notes if len(n["keys"] & set(keys)) >= 2][:6]
        body = "\n".join([
            "---", f'title: "{title}"', f"type: {finding['type']}", f"tags: [{', '.join(tags)}]",
            f"keywords: [{', '.join(keys)}]", f"capabilities: [{', '.join(sorted(finding['capabilities']))}]",
            f"created: {today}", f"updated: {today}", "seen: 1", "---", "",
            f"# {title}", "", finding["summary"], "", "## Why it works", "", finding["why"], "",
            "## Evidence", "", *new_lines, "", "## How to use it", "", finding["use"], "",
            "## Related", "", *[f"- [[{r}]]" for r in related], ""])
        path = self.root / TYPE_FOLDER[finding["type"]] / f"{title}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        for n in notes:                                   # link back from the related notes
            if n["title"] in related and f"[[{title}]]" not in n["text"]:
                n["path"].write_text(n["text"].rstrip("\n") + f"\n- [[{title}]]\n", encoding="utf-8")
        return title, "created"

    def write_index(self, today: str) -> None:
        notes = self.notes()
        out = ["---", 'title: "Viral research index"', "tags: [viral-research]", f"updated: {today}", "---", "",
               "# Viral research index", "", f"{len(notes)} notes. Most recently updated first.", ""]
        for kind, sub in TYPE_FOLDER.items():
            out += [f"## {sub}", ""]
            mine = sorted((n for n in notes if n["type"] == kind), key=lambda n: (n["updated"], n["seen"]), reverse=True)
            out += [f"- [[{n['title']}]] - updated {n['updated']}, seen in {n['seen']} scan(s)" for n in mine] or ["- none yet"]
            out.append("")
        for sub in ("Performance", "Styles"):             # the analyst's summary, and your own reference notes
            names = sorted(p.stem for p in (self.root / sub).glob("*.md"))
            if names:
                out += [f"## {sub}", "", *[f"- [[{n}]]" for n in names], ""]
        videos = len(list((self.root / "Videos").glob("*.md")))
        if videos:
            out += ["## Videos", "", f"{videos} video notes in the Videos folder; [[What performs best]] ranks them.", ""]
        (self.root / "Index.md").write_text("\n".join(out), encoding="utf-8")

    def append(self, relative: str, heading: str, lines: list[str]) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(f"---\ntitle: \"{heading}\"\ntags: [viral-research]\n---\n\n# {heading}\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write("\n" + "\n".join(lines) + "\n")


# ---------------------------------------------------------------- the watchdog

class Watchdog:
    def __init__(self, manager: Manager, cfg: WatchdogConfig):
        self.m, self.cfg = manager, cfg
        vault = Path(cfg.vault) if cfg.vault else manager.runtime_dir / "demo-vault"
        if not cfg.fake and not vault.is_dir():
            manager.log("ERROR", None, f"Watchdog off: vault folder not found: {vault}")
            return
        self.vault = Vault(vault, cfg.folder, cfg.niche)
        self.state_path = manager.runtime_dir / ("watchdog_demo_state.json" if cfg.fake else "watchdog_state.json")
        self.state = {"evidence": {}, "spawned": [], "proposed": [], "last_spawn": None, "seen_urls": [], "recent": []}
        if self.state_path.exists() and not cfg.fake:
            self.state.update(json.loads(self.state_path.read_text(encoding="utf-8")))
        self.clock = (lambda: manager.clock()) if cfg.fake else time.time  # wall time, so the cooldown survives restarts
        self._scans = 0
        self._next_scan = 0.0
        self._busy = False
        self._inbox: queue.Queue = queue.Queue()
        self.use_claude = cfg.analyser == "claude" or (cfg.analyser == "auto" and not cfg.fake and self._signed_in())
        for rec in self.state["spawned"]:                 # bring back the agents made in earlier runs
            self._create(next((c for c in cfg.capabilities if c["name"] == rec["capability"]), None), rec["reason"], restore=rec)
        manager.on_tick.append(self.tick)
        manager.log("INFO", None, f"Watchdog on: scanning every {cfg.interval_minutes:g} min, "
                                  f"{'Claude' if self.use_claude else 'simple'} analyser, notes in vault folder '{cfg.folder}'")

    @staticmethod
    def _signed_in() -> bool:
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return True
        return (Path.home() / ".config" / "anthropic").is_dir()

    # ------------------------------------------------------- scanning
    def _scan(self) -> dict:
        """Read every source and analyse the batch. Runs off the main thread: no vault or team changes here."""
        items, problems = [], []
        if self.cfg.fake:
            batch = FAKE_BATCHES[self._scans % len(FAKE_BATCHES)]
            items = [{"title": t, "views": v, "date": date.today().isoformat(), "text": "", "source": "sample data",
                      "url": f"https://www.{p}.com/sample/{slug(t)}"} for t, v, p in batch]
        resting = self.__dict__.setdefault("_resting", {})   # source -> (until, why): no point asking again yet
        for src in self.cfg.sources if not self.cfg.fake else []:
            name = src.get('name') or src.get('url') or src.get('query')
            until, why = resting.get(name, (0.0, ""))
            if time.time() < until:
                continue
            try:
                items += READERS[src["type"]](src)
                resting.pop(name, None)
            except Exception as e:                        # one broken feed must not stop the others
                msg = str(e)
                # A sign-in only the owner can give, or a block on this network, will not clear in an
                # hour: say it once, then leave the source alone for a while instead of failing every scan.
                rest = 24 * 3600 if "NEED_LOGIN" in msg else 6 * 3600 if "UPSTREAM_BROKEN" in msg else 0
                if rest:
                    resting[name] = (time.time() + rest, msg)
                    msg += f" (not asked again for {rest // 3600} h)"
                problems.append(f"{name}: {msg}")
        seen, unique = set(), []
        for it in items:
            if it["url"] not in seen:
                seen.add(it["url"])
                if "raw" not in it:                       # hashtags are noise in a title: keep them aside
                    it["raw"] = it["title"]
                    it["title"] = re.sub(r"\s+", " ", re.sub(r"#\w+", "", it["title"])).strip() or it["title"]
                unique.append(it)
        # Analyse this scan together with recent ones, so a pattern that builds up slowly is still seen
        pool = unique + [it for it in self.state["recent"] if it["url"] not in seen]
        pool = pool[:200]
        skip = set(words(self.cfg.niche))                 # the niche itself is not a finding
        try:
            findings = analyse_claude(pool, self.cfg) if self.use_claude and pool else analyse_simple(pool, self.cfg.capabilities, skip)
        except Exception as e:
            problems.append(f"Claude analysis failed, used the simple analyser: {e}")
            findings = analyse_simple(pool, self.cfg.capabilities, skip)
        content = {}
        if self.cfg.video_notes and self.use_claude and pool:
            try:
                from . import analyst
                content = analyst.read_content(pool, self.cfg.model)
            except Exception as e:
                problems.append(f"Claude could not read the video texts, notes show the surface only: {e}")
        return {"items": unique, "pool": pool, "findings": findings, "problems": problems, "content": content}

    def tick(self, now: float) -> None:
        t = self.clock()
        if not self._busy and t >= self._next_scan:
            self._next_scan = t + self.cfg.interval_minutes * 60
            self._busy = True
            self._scans += 1
            if self.cfg.fake:
                self._scans -= 1; result = self._scan(); self._scans += 1
                self._inbox.put(result)
            else:
                threading.Thread(target=lambda: self._inbox.put(self._scan()), daemon=True).start()
        while not self._inbox.empty():
            self._handle(self._inbox.get(), t)
            self._busy = False

    def _handle(self, result: dict, t: float) -> None:
        today, stamp = date.today().isoformat(), datetime.now().strftime("%H:%M")
        for p in result["problems"]:
            self.m.log("ERROR", None, f"Watchdog: {p}")
        counts = Counter()
        for f in result["findings"]:
            title, what = self.vault.save(f, today)
            counts[what] += 1
            if what != "unchanged":
                for cap in f["capabilities"]:
                    ledger = self.state["evidence"].setdefault(cap, [])
                    if not any(e["note"] == title and e["date"] == today for e in ledger):
                        ledger.append({"date": today, "note": title, "day": t / 86400})
        self.vault.write_index(today)
        known = set(self.state["seen_urls"])
        fresh = [it for it in result["items"] if it["url"] not in known]
        self.state["seen_urls"] = (self.state["seen_urls"] + [it["url"] for it in fresh])[-5000:]
        self.state["recent"] = result["pool"]
        report = ""
        if self.cfg.video_notes and result["pool"]:       # the video analyst: one note per video, one summary
            from . import analyst
            done = analyst.run(self.vault.root, result["pool"], self.cfg.niche, self.cfg.styles, result.get("content", {}),
                               today, datetime.now(timezone.utc))
            report = f"; analyst: {done['videos']} videos ({done['created']} new notes), {done['patterns']} patterns compared"
        decisions = self._review_team(t, today)
        self.vault.append(f"Log/{today}.md", f"Watchdog log {today}", [
            f"## Scan at {stamp}", "",
            f"- Read {len(result['items'])} videos ({len(fresh)} new) from {len(self.cfg.sources) or 1} source(s)",
            f"- Notes: {counts['created']} created, {counts['updated']} updated, {counts['unchanged']} unchanged",
            *[f"- Problem: {p}" for p in result["problems"]], *[f"- Team: {d}" for d in decisions]])
        self._save_state()
        self.m.log("INFO", None, f"Watchdog scan: {len(result['items'])} videos, {counts['created']} new notes, "
                                 f"{counts['updated']} updated" + report + (f"; {'; '.join(decisions)}" if decisions else ""))

    # ------------------------------------------------------- the team
    def _covered(self, cap: dict) -> bool:
        terms = {cap["name"].lower(), *(k.lower() for k in cap["keywords"])}
        for a in self.m.agents:
            have = " ".join([a.spec.name, a.spec.role, *a.spec.handles]).lower()
            if any(term in have for term in terms):
                return True
        return False

    def _review_team(self, t: float, today: str) -> list[str]:
        """Apply the spawn rule to every capability and return what was decided, in words."""
        if self.cfg.spawn_mode == "off":
            return []
        decisions = []
        for cap in self.cfg.capabilities:
            ledger = [e for e in self.state["evidence"].get(cap["name"], []) if t / 86400 - e["day"] <= self.cfg.window_days]
            self.state["evidence"][cap["name"]] = ledger
            notes = sorted({e["note"] for e in ledger})
            if len(notes) < self.cfg.min_evidence or self._covered(cap):
                continue
            reason = (f"{len(notes)} findings in the last {self.cfg.window_days} days call for '{cap['name']}' "
                      f"and no agent covers it (" + "; ".join(notes[:4]) + ")")
            block = self._blocked(t)
            if self.cfg.spawn_mode == "propose" or block:
                if cap["name"] not in self.state["proposed"]:
                    self.state["proposed"].append(cap["name"])
                    why_not = block or "spawn_mode is 'propose'"
                    decisions.append(f"proposed a '{cap['role']}' agent, not created because {why_not}")
                    self.vault.append("Agents/Spawn log.md", "Agent spawn log", [
                        f"## {today} - Proposed: {cap['role']}", "", f"- Purpose: {cap['purpose']}",
                        f"- Why: {reason}", f"- Not created because: {why_not}",
                        *[f"- Evidence: [[{n}]]" for n in notes]])
                continue
            agent = self._create(cap, reason)
            self.state["last_spawn"] = t
            self.state["spawned"].append({"name": agent.spec.name, "capability": cap["name"], "role": cap["role"],
                                          "date": today, "reason": reason})
            decisions.append(f"created agent {agent.spec.name} ({cap['role']})")
            self.vault.append("Agents/Spawn log.md", "Agent spawn log", [
                f"## {today} - Created: {agent.spec.name} ({cap['role']})", "", f"- Purpose: {cap['purpose']}",
                f"- Why: {reason}", *[f"- Evidence: [[{n}]]" for n in notes]])
        return decisions

    def _blocked(self, t: float) -> str:
        """The safeguards. Returns the reason spawning is not allowed right now, or ''."""
        if len(self.m.agents) >= self.cfg.max_agents:
            return f"the team is at its cap of {self.cfg.max_agents} agents"
        if len(self.state["spawned"]) >= self.cfg.max_spawned:
            return f"the watchdog has already created its limit of {self.cfg.max_spawned} agents"
        last = self.state["last_spawn"]
        if last is not None and t - last < self.cfg.spawn_cooldown_minutes * 60:
            return f"the last spawn was under {self.cfg.spawn_cooldown_minutes:g} minutes ago"
        return ""

    def _create(self, cap: dict | None, reason: str, restore: dict | None = None):
        if cap is None:                                   # the capability was removed from the config
            return None
        name = restore["name"] if restore else cap["name"].title().replace(" ", "").replace("-", "") + "Bot"
        if any(a.spec.name == name for a in self.m.agents):
            return None
        first = [] if restore else [TaskSpec(title=cap.get("first_task") or f"Set up as {cap['role']}", details=cap["purpose"])]
        spec = AgentSpec(name=name, role=cap["role"], adapter=self.cfg.spawn_adapter,
                         command=self.cfg.spawn_command or None, tasks=first,
                         handles=[cap["name"], *cap["keywords"]], thresholds=self.m.cfg.thresholds)
        return self.m.add_agent(spec, ("restored from an earlier run: " if restore else "") + reason)

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=2), encoding="utf-8")

    def summary(self) -> str:
        return (f"Watchdog: {self._scans} scans, {len(self.vault.notes())} notes, "
                f"{len(self.state['spawned'])} agents created, {len(self.state['proposed'])} proposed")
