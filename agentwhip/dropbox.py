"""Drop page: add agents while the dashboard runs, by dropping agent files on a web page.

    http://127.0.0.1:8770        (the dashboard prints the address in its event log)

A dropped file is checked with exactly the rules the config file uses, saved in
agents.d/ next to the config (so it is loaded again on the next start), and
registered with the running Manager. The agent starts on the next tick.

Safety: the page only listens on this computer. Every request must carry a token
that is written into the page itself, so another website open in your browser
cannot add agents (an agent can run any command you give it).
"""
from __future__ import annotations

import json
import queue
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .config import AGENTS_DIR, ConfigError, parse_agent_file
from .manager import Manager

MAX_BYTES = 256 * 1024
TEMPLATE = (Path(__file__).with_name("drop.html")).read_text(encoding="utf-8")


class DropBox:
    def __init__(self, manager: Manager, port: int = 8770):
        self.m = manager
        self.dir = manager.cfg.base_dir / AGENTS_DIR
        self.token = secrets.token_urlsafe(24)
        self.added: list[dict] = []                 # this session's drops, newest last, for the page
        self._jobs: queue.Queue = queue.Queue()      # (filename, text, specs, reply queue): handled on the manager's thread
        manager.on_tick.append(self._drain)
        self.server = ThreadingHTTPServer(("127.0.0.1", port), self._handler())
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        manager.log("INFO", None, f"Drop page: open http://127.0.0.1:{self.port} and drop agent files on it")

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    # ------------------------------------------------- manager thread
    def _drain(self, now: float) -> None:
        while not self._jobs.empty():
            filename, text, specs, reply = self._jobs.get()
            try:
                reply.put(self._register(filename, text, specs))
            except Exception as exc:                # never let one bad drop stop the dashboard
                reply.put({"ok": False, "file": filename, "error": f"could not add it: {exc}"})

    def _register(self, filename: str, text: str, specs) -> dict:
        taken = {a.spec.name.lower() for a in self.m.agents}
        clash = [s.name for s in specs if s.name.lower() in taken]
        if clash:
            return {"ok": False, "file": filename,
                    "error": f"an agent named {', '.join(clash)} already exists. Rename it in the file and drop it again."}
        self.dir.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_-]+", "-", Path(filename).stem).strip("-") or "agent"
        path, n = self.dir / f"{stem}{Path(filename).suffix.lower()}", 2
        while path.exists():                        # never overwrite an earlier drop
            path, n = self.dir / f"{stem}-{n}{Path(filename).suffix.lower()}", n + 1
        path.write_text(text, encoding="utf-8")
        added = []
        for spec in specs:
            self.m.add_agent(spec, f"added by drag and drop from {filename}")
            added.append({"name": spec.name, "role": spec.role, "adapter": spec.adapter, "tasks": len(spec.tasks)})
        self.added += [dict(a, file=path.name) for a in added]
        return {"ok": True, "file": filename, "saved_as": f"{AGENTS_DIR}/{path.name}", "agents": added}

    def snapshot(self) -> list[dict]:
        """Every agent the dashboard knows, for the page's list. Read from the manager's lists without changing them."""
        dropped = {a["name"]: a["file"] for a in self.added}
        out = []
        for a in list(self.m.agents):
            task = a.task.spec.title if a.task else ""
            out.append({"name": a.spec.name, "role": a.spec.role, "status": a.status, "task": task,
                        "done": a.done_count, "dropped": a.spec.name in dropped, "file": dropped.get(a.spec.name, "")})
        return out

    # ------------------------------------------------- web side
    def _handler(self):
        box = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):           # keep the terminal dashboard clean
                pass

            def _send(self, code: int, body: bytes, kind: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, data) -> None:
                self._send(code, json.dumps(data).encode(), "application/json")

            def _local(self) -> bool:               # blocks pages that reach this port through another host name
                host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
                return host in ("127.0.0.1", "localhost")

            def _allowed(self) -> bool:
                return self._local() and secrets.compare_digest(self.headers.get("X-Drop-Token", ""), box.token)

            def do_GET(self):
                if not self._local():
                    return self._json(403, {"error": "open the page at http://127.0.0.1"})
                if self.path in ("/", "/index.html"):
                    page = TEMPLATE.replace("__TOKEN__", box.token).replace("__DIR__", AGENTS_DIR)
                    return self._send(200, page.encode(), "text/html; charset=utf-8")
                if self.path == "/agents":
                    if not self._allowed():
                        return self._json(403, {"error": "missing token: reload the page"})
                    return self._json(200, {"agents": box.snapshot()})
                self._json(404, {"error": "not found"})

            def do_POST(self):
                if self.path != "/agents":
                    return self._json(404, {"error": "not found"})
                if not self._allowed():
                    return self._json(403, {"error": "this page is out of date: reload it and drop the file again"})
                size = int(self.headers.get("Content-Length") or 0)
                if size > MAX_BYTES:
                    return self._json(413, {"ok": False, "error": f"the file is larger than {MAX_BYTES // 1024} KB"})
                try:
                    body = json.loads(self.rfile.read(size) or b"{}")
                    filename, text = str(body["filename"]), str(body["text"]).lstrip("\ufeff")
                except (ValueError, KeyError, TypeError):
                    return self._json(400, {"ok": False, "error": "the upload was garbled; try again"})
                try:
                    specs = parse_agent_file(Path(filename).name, text, box.m.cfg.thresholds)
                except ConfigError as exc:
                    return self._json(422, {"ok": False, "file": filename, "error": str(exc)})
                reply: queue.Queue = queue.Queue()
                box._jobs.put((Path(filename).name, text, specs, reply))
                try:
                    result = reply.get(timeout=10)
                except queue.Empty:
                    return self._json(503, {"ok": False, "file": filename,
                                            "error": "the dashboard is not running its loop; is it paused or closed?"})
                self._json(200 if result["ok"] else 409, result)

        return Handler
