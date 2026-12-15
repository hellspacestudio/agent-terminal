"""Git keeper: keeps a repository tidy through the Git MCP server.

Every Git operation goes through MCP (the official `mcp-server-git`, started as
a child process and confined to one repository). Only moving files into the
archive is done directly, because the server has no tool for it.

    save points   a commit of any pending work, plus a branch  savepoint/<time>-<reason>
    rollback      never rewrites history: saves what you have, then switches to a
                  NEW branch  restore/...  that starts at the save point
    archive       moves old, unreferenced files out of the working tree into a
                  separate read-only folder with a manifest, then commits the removal
    undo          reverses the last rollback or archive, from the keeper's log

Destructive steps only run with --yes; without it you get the plan. Every action
is appended to .git/agentwhip-keeper.jsonl (inside .git, so it is never committed).

    python -m agentwhip.gitkeeper --repo PATH status
    python -m agentwhip.gitkeeper --repo PATH save "before refactor"
    python -m agentwhip.gitkeeper --repo PATH savepoints
    python -m agentwhip.gitkeeper --repo PATH rollback savepoint/... [--yes]
    python -m agentwhip.gitkeeper --repo PATH archive [--days 90] [--paths a.py old/] [--yes]
    python -m agentwhip.gitkeeper --repo PATH unarchive BATCH [--yes]
    python -m agentwhip.gitkeeper --repo PATH undo [--yes]
    python -m agentwhip.gitkeeper --repo PATH log
"""
from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import fnmatch
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

TEXT = {".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".toml", ".yaml", ".yml", ".md", ".html", ".css", ".txt",
        ".cfg", ".ini", ".sh", ".ps1", ".bat", ".lua", ".cs", ".java", ".go", ".rs", ".rb", ".php", ".c", ".h", ".cpp"}
PROTECT = ["README*", "LICENSE*", ".gitignore", ".gitattributes", "*.toml", "requirements*.txt", "package.json",
           "pyproject.toml", "setup.py", "__init__.py", "__main__.py", ".github/*", "agents.d/*"]


class GitError(Exception):
    pass


def _git_env() -> dict:
    """Make sure the git program is findable, also in a shell opened before Git was installed."""
    env = dict(os.environ)
    if not shutil.which("git"):
        for d in (r"C:\Program Files\Git\cmd", os.path.expandvars(r"%LOCALAPPDATA%\Programs\Git\cmd")):
            if Path(d, "git.exe").exists():
                env["PATH"] = d + os.pathsep + env.get("PATH", "")
                env["GIT_PYTHON_GIT_EXECUTABLE"] = str(Path(d, "git.exe"))
                break
    return env


class GitMCP:
    """One long-lived MCP session with mcp-server-git, usable from ordinary (non-async) code."""

    def __init__(self, repo: Path):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        self.repo = str(Path(repo).resolve())
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        ready: concurrent.futures.Future = concurrent.futures.Future()

        async def main():
            try:
                params = StdioServerParameters(command=sys.executable, env=_git_env(),
                                               args=["-m", "mcp_server_git", "--repository", self.repo])
                async with stdio_client(params) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        self.session, self.closing = session, asyncio.Event()
                        ready.set_result({t.name for t in (await session.list_tools()).tools})
                        await self.closing.wait()
            except BaseException as exc:                 # noqa: BLE001 - reported to the caller below
                if not ready.done():
                    ready.set_exception(exc)

        asyncio.run_coroutine_threadsafe(main(), self.loop)
        try:
            self.tools = ready.result(timeout=40)
        except Exception as exc:
            raise GitError(f"could not start the Git MCP server ({exc}). Install it with: pip install mcp-server-git mcp")
        missing = {"git_status", "git_add", "git_commit", "git_log", "git_show", "git_branch",
                   "git_create_branch", "git_checkout"} - self.tools
        if missing:
            raise GitError(f"the Git MCP server lacks {', '.join(sorted(missing))}; update it: pip install -U mcp-server-git")

    def call(self, tool: str, **args) -> str:
        fut = asyncio.run_coroutine_threadsafe(self.session.call_tool(tool, {"repo_path": self.repo, **args}), self.loop)
        result = fut.result(timeout=120)
        text = "\n".join(c.text for c in result.content if getattr(c, "text", None))
        if result.is_error:
            raise GitError(f"{tool}: {text.strip()}")
        return text

    def close(self) -> None:
        if hasattr(self, "closing"):
            self.loop.call_soon_threadsafe(self.closing.set)


def _slug(text: str, n: int = 32) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:n].strip("-") or "save"


class Keeper:
    def __init__(self, repo: str | Path, archive_dir: str | Path = "", check: str = "", stale_days: int = 90,
                 protect: list[str] | None = None, git: GitMCP | None = None):
        self.repo = Path(repo).resolve()
        if not (self.repo / ".git").exists():
            raise GitError(f"{self.repo} is not a Git repository (no .git folder). Run: git init \"{self.repo}\"")
        self.archive_dir = Path(archive_dir).resolve() if archive_dir else self.repo.parent / f"{self.repo.name}-archive"
        if self.archive_dir == self.repo or self.repo in self.archive_dir.parents:
            raise GitError("the archive folder must be outside the repository, or the archive would be committed")
        self.check, self.stale_days, self.protect = check, stale_days, PROTECT + list(protect or [])
        self.git = git or GitMCP(self.repo)
        self.log_path = self.repo / ".git" / "agentwhip-keeper.jsonl"

    # ------------------------------------------------------------ log
    def record(self, entry: dict) -> dict:
        entry = {"time": datetime.now().isoformat(timespec="seconds"), **entry}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return entry

    def history(self) -> list[dict]:
        if not self.log_path.exists():
            return []
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    # ------------------------------------------------------------ reading
    def status(self) -> str:
        return self.git.call("git_status")

    def dirty(self) -> bool:
        s = self.status()
        return "nothing to commit" not in s

    def branch(self) -> str:
        m = re.search(r"On branch (\S+)", self.status())
        return m.group(1) if m else ""

    def branches(self) -> list[str]:
        out = self.git.call("git_branch", branch_type="local")
        return [ln.strip().lstrip("*").strip() for ln in out.splitlines()
                if ln.strip() and not ln.lower().startswith(("local branches", "branches"))]

    def commits(self, n: int = 300) -> list[tuple[str, datetime, str]]:
        try:
            text = self.git.call("git_log", max_count=n)
        except GitError as exc:
            if "does not have any commits" in str(exc) or "bad default revision" in str(exc):
                return []
            raise
        out = []
        for sha, when, msg in re.findall(r"Commit: ([0-9a-f]{40})\s+Author: .*?\s+Date: (.+?)\s+Message: (.*?)(?=\n\s*Commit: |\Z)", text, re.S):
            out.append((sha, datetime.fromisoformat(when.strip()), msg.strip()))
        return out

    # ------------------------------------------------------------ save points
    def run_check(self) -> bool | None:
        if not self.check:
            return None
        done = subprocess.run(self.check, shell=True, cwd=self.repo, capture_output=True, timeout=900, env=_git_env())
        return done.returncode == 0

    def save(self, reason: str = "manual") -> dict:
        committed = False
        if self.dirty():
            self.git.call("git_add", files=["."])
            self.git.call("git_commit", message=f"savepoint: {reason}")
            committed = True
        if not self.commits(1):
            raise GitError("nothing to save yet: the repository has no commits and no files")
        name = f"savepoint/{datetime.now():%Y%m%d-%H%M%S}-{_slug(reason)}"
        self.git.call("git_create_branch", branch_name=name)
        good = self.run_check()
        return self.record({"action": "save", "savepoint": name, "reason": reason, "committed": committed,
                            "branch": self.branch(), "check": {True: "passed", False: "failed", None: "none"}[good]})

    def savepoints(self) -> list[dict]:
        notes = {e["savepoint"]: e for e in self.history() if e.get("action") == "save"}
        return [notes.get(b, {"savepoint": b}) for b in self.branches() if b.startswith("savepoint/")]

    def last_good(self) -> str:
        good = [s["savepoint"] for s in self.savepoints() if s.get("check") == "passed"]
        return good[-1] if good else ""

    # ------------------------------------------------------------ rollback
    def rollback(self, target: str, yes: bool = False) -> dict:
        if target not in self.branches():
            raise GitError(f"no save point or branch called '{target}'. See: savepoints")
        new = f"restore/{_slug(target.split('/')[-1], 40)}-{datetime.now():%H%M%S}"
        plan = [f"save your current work as a save point (nothing is thrown away)",
                f"create branch {new} starting at {target}", f"switch to {new}",
                f"your current branch '{self.branch()}' stays exactly as it is"]
        if not yes:
            return {"plan": plan}
        before = self.branch()
        pre = self.save(f"before rollback to {target}")
        self.git.call("git_create_branch", branch_name=new, base_branch=target)
        self.git.call("git_checkout", branch_name=new)
        return self.record({"action": "rollback", "target": target, "branch": new, "from_branch": before,
                            "pre_savepoint": pre["savepoint"]})

    # ------------------------------------------------------------ archive
    def last_touched(self) -> dict[str, datetime]:
        """When each file was last changed, read from the commits through git_show."""
        seen: dict[str, datetime] = {}
        for sha, when, _ in self.commits():
            for path in re.findall(r"^(?:\+\+\+ b|--- a)/(.+)$", self.git.call("git_show", revision=sha), re.M):
                seen.setdefault(path.strip().strip('"'), when)
        return seen

    def _files(self) -> list[str]:
        out = []
        for p in self.repo.rglob("*"):
            rel = p.relative_to(self.repo).as_posix()
            if p.is_file() and not rel.startswith(".git/"):
                out.append(rel)
        return out

    def archive_plan(self, days: int | None = None, paths: list[str] | None = None) -> list[dict]:
        days = self.stale_days if days is None else days
        files = self._files()
        if paths:                                         # chosen by hand: the folders or files you name
            wanted = [f for f in files if any(f == p.strip("/") or f.startswith(p.strip("/") + "/") for p in paths)]
            return [{"path": f, "why": "you chose it"} for f in wanted]
        touched = self.last_touched()
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        texts = {}
        for f in files:
            if Path(f).suffix.lower() in TEXT and (self.repo / f).stat().st_size < 1_000_000:
                texts[f] = (self.repo / f).read_text(encoding="utf-8", errors="ignore")
        plan = []
        for f, when in sorted(touched.items()):
            if f not in files or any(fnmatch.fnmatch(f, g) or fnmatch.fnmatch(Path(f).name, g) for g in self.protect):
                continue
            if when.astimezone(timezone.utc) > cutoff:
                continue
            stem = Path(f).stem
            users = [o for o, t in texts.items() if o != f and (f in t or (len(stem) >= 4 and re.search(rf"\b{re.escape(stem)}\b", t)))]
            if users:
                continue                                  # still used by a file that is staying: keep it
            plan.append({"path": f, "why": f"unchanged for {(datetime.now(timezone.utc) - when).days} days and not referenced by any other file"})
        return plan

    def archive(self, days: int | None = None, paths: list[str] | None = None, yes: bool = False, reason: str = "") -> dict:
        plan = self.archive_plan(days, paths)
        if not plan:
            return {"plan": [], "note": "nothing to archive"}
        if not yes:
            return {"plan": plan, "to": str(self.archive_dir)}
        pre = self.save("before archive")
        batch = f"{datetime.now():%Y%m%d-%H%M%S}"
        dest = self.archive_dir / batch
        items = []
        for entry in plan:
            src, out = self.repo / entry["path"], dest / entry["path"]
            out.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256(src.read_bytes()).hexdigest()
            shutil.move(str(src), str(out))
            out.chmod(stat.S_IREAD)                       # sterile: read-only, so nothing edits the archive by accident
            items.append({**entry, "sha256": digest})
            parent = src.parent
            while parent != self.repo and parent.exists() and not any(parent.iterdir()):
                parent.rmdir()
                parent = parent.parent
        manifest = {"batch": batch, "repo": str(self.repo), "savepoint": pre["savepoint"], "reason": reason or "stale files",
                    "files": items}
        (dest / "MANIFEST.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (dest / "README.txt").write_text(
            f"Archived from {self.repo} on {batch}.\nThese files are also in Git at {pre['savepoint']}.\n"
            f"To put them back: python -m agentwhip.gitkeeper --repo \"{self.repo}\" unarchive {batch} --yes\n", encoding="utf-8")
        self.git.call("git_add", files=["."])
        self.git.call("git_commit", message=f"archive: moved {len(items)} file(s) to {self.archive_dir.name}/{batch}")
        return self.record({"action": "archive", "batch": batch, "to": str(dest), "files": [i["path"] for i in items],
                            "pre_savepoint": pre["savepoint"]})

    def unarchive(self, batch: str, yes: bool = False) -> dict:
        dest = self.archive_dir / batch
        if not (dest / "MANIFEST.json").exists():
            raise GitError(f"no archive batch called {batch} in {self.archive_dir}")
        manifest = json.loads((dest / "MANIFEST.json").read_text(encoding="utf-8"))
        clash = [i["path"] for i in manifest["files"] if (self.repo / i["path"]).exists()]
        if clash:
            raise GitError(f"these files exist again in the repository, so nothing was moved: {', '.join(clash)}")
        if not yes:
            return {"plan": [f"move {i['path']} back" for i in manifest["files"]]}
        for i in manifest["files"]:
            src, out = dest / i["path"], self.repo / i["path"]
            src.chmod(stat.S_IREAD | stat.S_IWRITE)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(out))
        shutil.rmtree(dest)
        self.git.call("git_add", files=["."])
        self.git.call("git_commit", message=f"unarchive: restored {len(manifest['files'])} file(s) from {batch}")
        return self.record({"action": "unarchive", "batch": batch, "files": [i["path"] for i in manifest["files"]]})

    # ------------------------------------------------------------ undo
    def undo(self, yes: bool = False) -> dict:
        undone = {e.get("undoes") for e in self.history() if e.get("action") == "undo"}
        last = next((e for e in reversed(self.history())
                     if e["action"] in ("rollback", "archive") and e["time"] + e["action"] not in undone
                     and not (e["action"] == "archive" and not (self.archive_dir / e["batch"] / "MANIFEST.json").exists())), None)
        if not last:
            return {"note": "nothing to undo"}
        if last["action"] == "archive":
            result = self.unarchive(last["batch"], yes)
        else:
            if not yes:
                return {"plan": [f"save current work, then switch back to {last['from_branch']}"]}
            self.save(f"before undoing rollback to {last['target']}")
            self.git.call("git_checkout", branch_name=last["from_branch"])
            result = {"branch": last["from_branch"]}
        if not yes:
            return result
        detail = {k: v for k, v in result.items() if k not in ("time", "action")}
        return self.record({"action": "undo", "undoes": last["time"] + last["action"], "what": last["action"], **detail})


# ---------------------------------------------------------------- dashboard hook

class KeeperHook:
    """Inside the dashboard: makes a save point every few minutes when there are changes,
    runs the check, and proposes (never performs) a rollback or an archive."""

    def __init__(self, manager, cfg):
        self.m, self.cfg = manager, cfg
        self.keeper, self.busy, self.next = None, False, 0.0
        self.proposed: set[str] = set()
        try:
            self.keeper = Keeper(cfg.repo, cfg.archive_dir, cfg.check, cfg.stale_days, cfg.protect)
        except Exception as exc:
            manager.log("ERROR", None, f"Git keeper off: {exc}")
            return
        manager.on_tick.append(self.tick)
        manager.log("INFO", None, f"Git keeper on: save points every {cfg.savepoint_minutes:g} min in {self.keeper.repo.name}")

    def tick(self, now: float) -> None:
        if self.busy or now < self.next:
            return
        self.next, self.busy = now + self.cfg.savepoint_minutes * 60, True
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        k, say = self.keeper, lambda kind, text: self.m.log(kind, None, f"Git keeper: {text}")
        cmd = f'python -m agentwhip.gitkeeper --repo "{k.repo}"'
        try:
            if k.dirty():
                s = k.save("automatic")
                say("SAVE", f"save point {s['savepoint']} (check {s['check']})")
                if s["check"] == "failed" and (good := k.last_good()) and good not in self.proposed:
                    self.proposed.add(good)
                    say("PROPOSE", f"the check failed. To go back to the last good save point: {cmd} rollback {good} --yes")
            stale = k.archive_plan()
            key = ",".join(i["path"] for i in stale)
            if stale and key not in self.proposed:
                self.proposed.add(key)
                say("PROPOSE", f"{len(stale)} file(s) look stale. See them with: {cmd} archive   (add --yes to archive)")
        except Exception as exc:
            say("ERROR", str(exc))
        finally:
            self.busy = False


# ---------------------------------------------------------------- command line

def main() -> int:
    ap = argparse.ArgumentParser(prog="agentwhip.gitkeeper", description="Save points, rollback and a sterile archive, through the Git MCP server.")
    ap.add_argument("--repo", required=True, help="the Git repository to look after")
    ap.add_argument("--archive-dir", default="", help="where archived files go (default: <repo>-archive beside it)")
    ap.add_argument("--check", default="", help='command that must pass for a "good" save point, e.g. "python -m pytest -q"')
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    p = sub.add_parser("save"); p.add_argument("reason", nargs="?", default="manual")
    sub.add_parser("savepoints")
    p = sub.add_parser("rollback"); p.add_argument("target"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("archive"); p.add_argument("--days", type=int, default=90); p.add_argument("--paths", nargs="*")
    p.add_argument("--reason", default=""); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("unarchive"); p.add_argument("batch"); p.add_argument("--yes", action="store_true")
    p = sub.add_parser("undo"); p.add_argument("--yes", action="store_true")
    sub.add_parser("log")
    a = ap.parse_args()
    try:
        k = Keeper(a.repo, a.archive_dir, a.check, getattr(a, "days", 90))
    except GitError as exc:
        print(f"Error: {exc}")
        return 2
    try:
        if a.cmd == "status":
            print(k.status())
            print(f"Save points: {len(k.savepoints())}. Last good: {k.last_good() or 'none'}")
        elif a.cmd == "save":
            r = k.save(a.reason)
            print(f"Saved {r['savepoint']}" + (" (committed your changes first)" if r["committed"] else "") + f". Check: {r['check']}")
        elif a.cmd == "savepoints":
            for s in k.savepoints():
                print(f"{s['savepoint']}  {s.get('time', '')}  {s.get('reason', '')}  check: {s.get('check', '?')}")
        elif a.cmd == "log":
            for e in k.history():
                print(json.dumps(e))
        else:
            r = {"rollback": lambda: k.rollback(a.target, a.yes),
                 "archive": lambda: k.archive(a.days, a.paths, a.yes, a.reason),
                 "unarchive": lambda: k.unarchive(a.batch, a.yes), "undo": lambda: k.undo(a.yes)}[a.cmd]()
            if "plan" in r:
                print("Plan (nothing changed yet; run again with --yes to do it):" if r["plan"] else r.get("note", "Nothing to do."))
                for step in r["plan"]:
                    print("  -", step if isinstance(step, str) else f"{step['path']}: {step['why']}")
                if r.get("to"):
                    print(f"  into {r['to']}")
            elif "note" in r:
                print(r["note"])
            else:
                print("Done:", json.dumps(r))
    except GitError as exc:
        print(f"Error: {exc}")
        return 1
    finally:
        k.git.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
