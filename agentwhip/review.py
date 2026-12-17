"""Review page: watch the Shorts, ask for changes, and approve or reject each one.

    http://127.0.0.1:8771        (the dashboard prints the address in its event log)

For every folder videos/<name>/ it shows the video (or "not rendered yet"), its title and
narration, a chat box and Yes / No buttons. Everything is kept in videos/<name>/review.json:

    {"status": "pending" | "approved" | "rejected" | "redoing" | "scheduled",
     "messages": [{"from": "you" | "agent", "text": ..., "time": ...}], ...}

Nothing is uploaded or scheduled unless its status is "approved": the upload step checks it.
Pressing No never stops there: it queues shorts/redo.py for the Writer agent, which re-watches
the reference videos, writes and renders a new version from the start of the pipeline, and puts
it back here as "pending" (status "redoing" meanwhile). This repeats until the owner says Yes.
Change requests typed here are saved there and shown in the dashboard's event log; Claude
(or the weekly task) reads them, makes the change, and answers in the same thread.

Safety: listens only on this computer, and every request carries a token written into the page.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import auditor as au
from . import credits as cr
from . import platforms as pf
from . import links as lk
from . import characters as ch
from . import series as se
from . import revenue as rv

PAGE =(Path(__file__).with_name("review.html")).read_text(encoding="utf-8")
NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
STATUSES = ("pending", "approved", "rejected", "redoing", "scheduled")


def review_file(folder: Path) -> Path:
    return folder / "review.json"


def load_review(folder: Path) -> dict:
    try:
        data = json.loads(review_file(folder).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    data.setdefault("status", "pending")
    data.setdefault("messages", [])
    return data


def save_review(folder: Path, data: dict) -> None:
    tmp = folder / "review.json.tmp"
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(review_file(folder))


def add_message(folder: Path, sender: str, text: str) -> dict:
    data = load_review(folder)
    data["messages"].append({"from": sender, "text": text, "time": time.strftime("%Y-%m-%d %H:%M")})
    save_review(folder, data)
    return data


def open_requests(data: dict) -> list[str]:
    """Change requests typed since the agent last answered (Yes/No clicks are not requests)."""
    out = []
    for m in data["messages"]:
        if m["from"] == "agent":
            out = []
        elif m.get("kind") != "decision":
            out.append(m["text"])
    return out


def is_approved(folder: Path) -> bool:
    """The upload gate: only a video you said Yes to may be uploaded."""
    return load_review(folder)["status"] == "approved"


TAILSCALE = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Tailscale" / "tailscale.exe"
_hosts_cache: tuple[float, frozenset] = (0.0, frozenset())


def tailscale_name() -> str:
    """This PC's own Tailscale MagicDNS name (e.g. hellspace-pc.tail1234.ts.net), or '' when Tailscale
    is not installed or not signed in."""
    exe = TAILSCALE if TAILSCALE.exists() else "tailscale"
    try:
        r = subprocess.run([str(exe), "status", "--json", "--peers=false"], capture_output=True, text=True, timeout=5,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        name = (json.loads(r.stdout or "{}").get("Self") or {}).get("DNSName", "").rstrip(".").lower()
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return ""
    return name if name.endswith(".ts.net") else ""


def allowed_hosts() -> frozenset:
    """The page still listens on 127.0.0.1 only. Besides 127.0.0.1/localhost it answers to exactly one more
    name: this PC's own Tailscale name, which is what `tailscale serve` passes on when the phone (signed in
    to the same tailnet) opens https://<name>. Any other Host is refused, as before (DNS-rebinding guard)."""
    global _hosts_cache
    if time.time() - _hosts_cache[0] > 60:
        names = {"127.0.0.1", "localhost"}
        if ts := tailscale_name():
            names.add(ts)
        _hosts_cache = (time.time(), frozenset(names))
    return _hosts_cache[1]


class ReviewPage:
    def __init__(self, manager, videos_dir: Path, port: int = 8771):
        self.m = manager
        self.videos = Path(videos_dir)
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()
        self._notes: queue.Queue = queue.Queue()            # log lines, written on the manager's thread
        manager.on_tick.append(self._drain)
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        manager.log("INFO", None, f"Review page: open http://127.0.0.1:{self.port} to watch, comment on and approve the Shorts")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _drain(self, now: float) -> None:
        while not self._notes.empty():
            kind, msg = self._notes.get()
            self.m.log(kind, None, msg)
        if now >= getattr(self, "_next_credit_look", 0):      # every paid call and pause shows in the event log
            self._next_credit_look = now + 2
            log, paused = cr.entries(), bool(cr.state().get("paused"))
            seen = getattr(self, "_credit_seen", None)
            if seen is not None:
                for e in log[seen[0]:]:
                    self.m.log("CREDIT", None, f"{e['video']}: {e['tool']} ~{e['amount']:g} {e['service']} {cr.UNITS[e['service']]}")
                if paused != seen[1]:
                    self.m.log("CREDIT", None, "credit use PAUSED: paid tools are blocked" if paused else "credit use resumed")
            self._credit_seen = (len(log), paused)

    def start_redo(self, folder: Path, was_scheduled: bool) -> None:
        """No means: make a whole new version. Queue it for the Writer agent through the job inbox."""
        base = Path(self.m.cfg.base_dir)
        inbox = base / "inbox"
        inbox.mkdir(exist_ok=True)
        job_id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
        job = {"title": f"redo {folder.name}", "role": "writer", "cwd": str(base),
               "command": [sys.executable, "-u", "shorts/redo.py", str(folder)]}
        tmp = inbox / f"{job_id}.tmp"
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(inbox / f"{job_id}.json")
        data = load_review(folder)
        data["status"] = "redoing"
        save_review(folder, data)
        note = ("Not approved, so a new version is being made from the start: the agents re-watch the reference "
                "videos in your vault, rewrite it with your feedback, record and render it again. It comes back "
                "here for your Yes or No.")
        if was_scheduled:
            note += " The old version was already scheduled: delete its posts in Metricool yourself."
        add_message(folder, "agent", note)
        self._notes.put(("REVIEW", f"{folder.name}: new version queued for the Writer (job {job_id})"))

    # ------------------------------------------------------------- data
    def folder(self, name: str) -> Path | None:
        if not NAME.match(name or ""):
            return None
        f = self.videos / name
        return f if f.is_dir() else None

    def listing(self) -> list[dict]:
        out = []
        cfg, log = cr.config(), cr.entries()
        for f in sorted(self.videos.glob("*"), reverse=True):
            if not f.is_dir() or not NAME.match(f.name):
                continue
            try:
                out.append(self._entry(f))
            except Exception as exc:                 # one odd folder must not hide the others
                out.append({"name": f.name, "title": f"(could not read this folder: {exc})", "lines": [],
                            "video": False, "updated": 0, "status": "pending", "messages": [], "schedule": ""})
            out[-1]["credits"] = cr.usage(f.name, cfg, log)
            try:
                out[-1]["revenue"] = rv.for_video(load_review(f), out[-1].get("title", ""))
            except Exception:                         # revenue must never hide a video
                out[-1]["revenue"] = None
        return out

    def _entry(self, f: Path) -> dict:
        story, lines = {}, []
        for src in ("story.json", "lines.json"):     # story.json: {"title", "lines"}; lines.json: a plain list
            try:
                data = json.loads((f / src).read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                story, lines = data, data.get("lines", [])
            elif isinstance(data, list):
                lines = data
            break
        title = story.get("title", "")
        if not title:                                 # older videos keep their title in the schedule log only
            title = {"short01": "Never Answer Your Name on Floor 3"}.get(f.name, "")
        mp4 = f / "short.mp4"
        rv = load_review(f)
        return {
                "name": f.name,
                "title": title,
                "lines": [ln.get("text", "") for ln in lines if isinstance(ln, dict)],
                "video": mp4.exists(),
                "updated": int(mp4.stat().st_mtime) if mp4.exists() else 0,
                "status": rv["status"], "messages": rv["messages"][-50:],
                "schedule": rv.get("schedule", ""),
            }

    # ------------------------------------------------------------- web
    def _handler(self):
        page = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body: bytes, kind: str, extra: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _json(self, code, data):
                self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json")

            def _local(self) -> bool:
                return (self.headers.get("Host") or "").rsplit(":", 1)[0].lower() in allowed_hosts()

            def _token_ok(self, given: str) -> bool:
                return self._local() and secrets.compare_digest(given or "", page.token)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                if not self._local():
                    return self._json(403, {"error": "open the page at http://127.0.0.1"})
                path, _, query = self.path.partition("?")
                params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)
                if path in ("/", "/index.html"):
                    return self._send(200, PAGE.replace("__TOKEN__", page.token).encode(), "text/html; charset=utf-8")
                if not self._token_ok(params.get("t", "") or self.headers.get("X-Review-Token", "")):
                    return self._json(403, {"error": "missing token: reload the page"})
                if path == "/videos":
                    return self._json(200, {"videos": page.listing()})
                if path == "/auditor":
                    s = au.status()
                    s["log"] = [e for e in au.load()["events"]][-8:][::-1]
                    s["probe"] = getattr(page, "probe_result", None)
                    return self._json(200, s)
                if path == "/platforms":
                    return self._json(200, {"platforms": pf.status(refresh=params.get("refresh") == "1")})
                if path == "/links":
                    return self._json(200, {"links": lk.listing()})
                if path == "/series":
                    return self._json(200, {"series": se.listing()})
                if path == "/characters":
                    return self._json(200, {"characters": ch.listing()})
                if path == "/credits":
                    names = [f.name for f in page.videos.glob("*") if f.is_dir() and NAME.match(f.name)]
                    return self._json(200, cr.overview(names))
                m = re.match(r"^/video/([A-Za-z0-9_-]+)\.mp4$", path)
                if m and (f := page.folder(m.group(1))) and (f / "short.mp4").exists():
                    return self._video(f / "short.mp4")
                self._json(404, {"error": "not found"})

            def _video(self, mp4: Path):
                size = mp4.stat().st_size
                rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
                start, end = 0, size - 1
                if rng and (rng.group(1) or rng.group(2)):
                    if rng.group(1):
                        start = int(rng.group(1))
                        end = min(int(rng.group(2)), size - 1) if rng.group(2) else size - 1
                    else:
                        start = max(0, size - int(rng.group(2)))
                    if start > end or start >= size:
                        return self._send(416, b"", "video/mp4", {"Content-Range": f"bytes */{size}"})
                with mp4.open("rb") as fh:
                    fh.seek(start)
                    body = fh.read(end - start + 1)
                extra = {"Accept-Ranges": "bytes"}
                if rng:
                    extra["Content-Range"] = f"bytes {start}-{end}/{size}"
                self._send(206 if rng else 200, body, "video/mp4", extra)

            def do_POST(self):
                if not self._token_ok(self.headers.get("X-Review-Token", "")):
                    return self._json(403, {"error": "this page is out of date: reload it"})
                if self.path.startswith("/series/upload?"):      # a dropped series bible: raw bytes
                    from urllib.parse import parse_qs
                    name = parse_qs(self.path.partition("?")[2]).get("name", [""])[0]
                    size = int(self.headers.get("Content-Length") or 0)
                    if size > se.MAX_BYTES:
                        self.close_connection = True
                        return self._json(400, {"error": f"{name}: the file is larger than 5 MB; a series bible should be text"})
                    try:
                        s = se.add(name, self.rfile.read(size))
                    except se.BibleError as exc:
                        return self._json(400, {"error": f"{name}: {exc}"})
                    page._notes.put(("REVIEW", f"miniseries '{s['title']}' loaded from {name}"))
                    return self._json(200, {"ok": True, "series": s})
                if self.path.startswith("/characters/upload?"):   # a model file: raw bytes, can be large
                    from urllib.parse import parse_qs
                    q = {k: v[0] for k, v in parse_qs(self.path.partition("?")[2]).items()}
                    try:
                        c = ch.add_file(q.get("id", ""), q.get("name", ""), self.rfile,
                                        int(self.headers.get("Content-Length") or 0))
                    except ch.CharacterError as exc:
                        self.close_connection = True              # the unread body is dropped with the connection
                        return self._json(400, {"error": str(exc)})
                    page._notes.put(("REVIEW", f"character {c['name']}: {Path(q.get('name', '')).name} uploaded"))
                    return self._json(200, {"ok": True, "character": c})
                try:
                    size = int(self.headers.get("Content-Length") or 0)
                    if size > 64 * 1024:
                        return self._json(413, {"error": "message too long"})
                    body = json.loads(self.rfile.read(size) or b"{}")
                    folder = page.folder(str(body.get("video", "")))
                except ValueError:
                    return self._json(400, {"error": "the request was garbled; try again"})
                if self.path == "/platforms/action":            # Platforms section: connect, sign in, test...
                    try:
                        msg = pf.start(str(body.get("action", "")), str(body.get("channel", "")),
                                       notify=lambda t: page._notes.put(("REVIEW", t)))
                    except ValueError as exc:
                        return self._json(400, {"error": str(exc)})
                    except RuntimeError as exc:
                        return self._json(409, {"error": str(exc)})
                    return self._json(202, {"ok": True, "busy": msg})
                if self.path.startswith("/links/"):              # Links section: add, retry, remove
                    try:
                        if self.path == "/links/add":
                            r = lk.add(str(body.get("kind", "")), str(body.get("text", "")))
                            if r["added"]:
                                page._notes.put(("REVIEW", f"{len(r['added'])} link(s) added and sent to the Writer"))
                            return self._json(200, r)
                        if self.path == "/links/retry":
                            return self._json(200, {"ok": True, "link": lk.retry(str(body.get("id", "")))})
                        if self.path == "/links/remove":
                            lk.remove(str(body.get("id", "")))
                            return self._json(200, {"ok": True})
                    except ValueError as exc:
                        return self._json(400, {"error": str(exc)})
                    except RuntimeError as exc:
                        return self._json(409, {"error": str(exc)})
                if self.path.startswith("/series/"):              # Miniseries: make episodes, retry, remove
                    try:
                        sid = str(body.get("id", ""))
                        if self.path == "/series/episodes":
                            s = se.make_episodes(sid, body.get("count"))
                            page._notes.put(("REVIEW", f"miniseries '{s['title']}': {body.get('count')} episode(s) sent to the Writer"))
                            return self._json(200, {"ok": True})
                        if self.path == "/series/retry":
                            se.retry_episode(sid, int(body.get("n", 0)))
                            return self._json(200, {"ok": True})
                        if self.path == "/series/remove":
                            se.remove(sid)
                            return self._json(200, {"ok": True})
                    except (se.BibleError, ValueError, TypeError) as exc:
                        return self._json(400, {"error": str(exc)})
                if self.path.startswith("/characters/"):         # Characters section: add, edit, remove
                    try:
                        if self.path == "/characters/add":
                            return self._json(200, {"ok": True, "character": ch.create(str(body.get("name", "")), str(body.get("role", "")))})
                        if self.path == "/characters/edit":
                            return self._json(200, {"ok": True, "character": ch.edit(str(body.get("id", "")), str(body.get("name", "")), str(body.get("role", "")))})
                        if self.path == "/characters/remove":
                            ch.remove(str(body.get("id", "")))
                            return self._json(200, {"ok": True})
                    except ch.CharacterError as exc:
                        return self._json(400, {"error": str(exc)})
                if self.path == "/credits/pause":              # the Pause / Resume button: not tied to one video
                    paused = body.get("paused")
                    if not isinstance(paused, bool):
                        return self._json(400, {"error": "paused must be true or false"})
                    cr.set_paused(paused, by="review page")      # the credit watcher in _drain logs the change
                    return self._json(200, {"ok": True, "paused": paused})
                if self.path == "/auditor/retry":                # "I've checked, try again": one test request
                    if getattr(page, "probe_running", False):
                        return self._json(409, {"error": "a test request is already running"})
                    page.probe_running, page.probe_result = True, {"running": True, "text": "Testing YouTube once…"}

                    def run_probe():
                        try:
                            ok, text = au.resume_with_probe("public")
                        except Exception as exc:
                            ok, text = False, f"the test could not run: {exc}"
                        page.probe_result = {"running": False, "ok": ok, "text": text, "time": time.strftime("%H:%M:%S")}
                        page.probe_running = False
                        page._notes.put(("AUDIT", f"'try again' pressed on the review page: {text}"))
                    threading.Thread(target=run_probe, daemon=True).start()
                    return self._json(202, {"ok": True})
                if not folder:
                    return self._json(404, {"error": "no such video"})
                with page.lock:
                    if self.path == "/chat":
                        text = str(body.get("text", "")).strip()[:4000]
                        if not text:
                            return self._json(400, {"error": "type a message first"})
                        add_message(folder, "you", text)
                        page._notes.put(("REVIEW", f"{folder.name}: change request: {text[:120]}"))
                        return self._json(200, {"ok": True})
                    if self.path == "/decision":
                        decision = body.get("decision")
                        if decision not in ("approved", "rejected", "pending"):
                            return self._json(400, {"error": "decision must be approved, rejected or pending"})
                        data = load_review(folder)
                        if data["status"] == "redoing":
                            return self._json(409, {"error": "a new version is already being made; wait for it"})
                        if data["status"] == "scheduled" and decision != "rejected":
                            return self._json(409, {"error": "already scheduled; press No to ask for it to be pulled"})
                        if decision == "approved" and not (folder / "short.mp4").exists():
                            return self._json(409, {"error": "there is no video to approve yet"})
                        data["status"] = decision
                        data["messages"].append({"from": "you", "kind": "decision", "time": time.strftime("%Y-%m-%d %H:%M"),
                                                 "text": {"approved": "YES: approved for upload",
                                                          "rejected": "NO: not approved",
                                                          "pending": "Moved back to pending"}[decision]})
                        was_scheduled = data["status"] == "scheduled"
                        save_review(folder, data)
                        page._notes.put(("REVIEW", f"{folder.name}: {decision.upper()}"))
                        if decision == "rejected":
                            page.start_redo(folder, was_scheduled)
                            decision = "redoing"
                        return self._json(200, {"ok": True, "status": decision})
                self._json(404, {"error": "not found"})

        return Handler


def main() -> None:
    """Agent-side helper:  python -m agentwhip.review reply|status|check videos/short02 [text]"""
    import sys
    if len(sys.argv) < 3 or sys.argv[1] not in ("reply", "status", "check"):
        sys.exit("usage: python -m agentwhip.review reply <folder> <text> | status <folder> <status> | check <folder>")
    folder = Path(sys.argv[2])
    if sys.argv[1] == "reply":
        add_message(folder, "agent", " ".join(sys.argv[3:]))
        print("reply saved")
    elif sys.argv[1] == "status":
        if sys.argv[3] not in STATUSES:
            sys.exit(f"status must be one of {STATUSES}")
        data = load_review(folder)
        data["status"] = sys.argv[3]
        if len(sys.argv) > 4:
            data["schedule"] = " ".join(sys.argv[4:])
        save_review(folder, data)
        print(f"{folder.name}: {sys.argv[3]}")
    else:
        data = load_review(folder)
        print(json.dumps({"status": data["status"], "approved": data["status"] == "approved",
                          "open_requests": open_requests(data)},
                         ensure_ascii=False))
        sys.exit(0 if data["status"] == "approved" else 1)


if __name__ == "__main__":
    main()
