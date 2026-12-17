"""Job inbox: run commands through the dashboard from outside it.

    python -m agentwhip.send --title "Render short02" --role video -- blender -b ...

`send` drops a job file in inbox/ next to the config. On its next tick the dashboard
hands it to one of two agents it adds for this:

    Runner    (role "commands")  any command, e.g. what Claude runs for you
    Producer  (role "video")     the video pipeline: narration, Blender renders

The job runs as that agent's task, so it shows in the table and the event log and can be
whipped or incinerated like any agent. Jobs wait in the agent's queue, one at a time.
While it runs, all output goes to outbox/<id>.log; when it ends, outbox/<id>.json holds
the result (ok, exit code, why it stopped). `send` streams the log and returns the result.

No blind retries: a job that fails is not started again by itself (max_respawns 0).
The result says why it stopped, so the sender can change approach before trying again.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from .config import AgentSpec, TaskSpec, Thresholds

INBOX, OUTBOX = "inbox", "outbox"
JOBRUN = Path(__file__).with_name("jobrun.py")
WORKERS = {   # role in a job -> the agent that runs it
    "commands": ("Runner", "Runs commands sent to the dashboard (from Claude or the command line)", 1800),
    "video": ("Producer", "Makes the Shorts: narration, Blender stills and renders", 7200),  # a 75 s Short is ~1800 frames at ~2 s each
    "animation": ("Animator", "Rigs and animates the characters and sets their 2D faces so they look alive", 1800),
    "dryrun": ("DryRun", "Simulates a job and reports what it would do, without running it", 300),
    "writer": ("Writer", "Rewrites rejected Shorts, researches and replicates your linked accounts and videos, and writes miniseries episodes from series bibles (YouTube captions, then Agent Reach)", 3600),
}
DRYRUN = Path(__file__).with_name("dryrun.py")
GIT_DIRS = [r"C:\Program Files\Git\cmd"]   # Git is installed here but not always on PATH; jobs and dry runs both get it


def worker_thresholds(base: Thresholds, max_seconds: float) -> Thresholds:
    """Jobs are judged by their exit code, not by speed or wording: those checks are off."""
    return Thresholds(
        auto_incinerate=base.auto_incinerate, max_task_seconds=max_seconds,
        stuck_after_seconds=60, kill_stuck_after_seconds=900, warmup_seconds=10,
        min_throughput=0, min_efficiency=0, min_relevance=0, max_respawns=0,
    )


class Inbox:
    def __init__(self, manager):
        self.m = manager
        base = manager.cfg.base_dir
        self.inbox, self.outbox = base / INBOX, base / OUTBOX
        self.inbox.mkdir(exist_ok=True)
        self.outbox.mkdir(exist_ok=True)
        self.jobs: dict[str, dict] = {}            # job id -> job, while it is queued or running
        self._seen = len(manager.finished)
        self._next_scan = 0.0
        self.workers = {role: self._worker(role, *w) for role, w in WORKERS.items()}
        manager.on_tick.append(self._tick)
        manager.log("INFO", None, f"Job inbox on: jobs sent with 'python -m agentwhip.send' run here "
                                  f"({', '.join(a.spec.name for a in self.workers.values())})")

    def _worker(self, role: str, name: str, purpose: str, max_seconds: float):
        for a in self.m.agents:
            if a.spec.name == name:
                return a
        path = os.environ.get("PATH", "")
        extra = [d for d in GIT_DIRS if Path(d).is_dir() and d.lower() not in path.lower()]
        spec = AgentSpec(
            name=name, role=role, adapter="subprocess",
            command=[sys.executable, "-u", str(JOBRUN), "{ref}"],
            cwd=str(self.m.cfg.base_dir),
            env={"PATH": os.pathsep.join(extra + [path])} if extra else {},
            thresholds=worker_thresholds(self.m.cfg.thresholds, max_seconds),
        )
        return self.m.add_agent(spec, purpose)

    # ------------------------------------------------------------ manager thread
    def _tick(self, now: float) -> None:
        self._collect()
        if now >= self._next_scan:
            self._next_scan = now + 0.5
            for path in sorted(self.inbox.glob("*.json")):
                self._take(path)

    def _take(self, path: Path) -> None:
        job_id = path.stem
        try:
            job = json.loads(path.read_text(encoding="utf-8-sig"))   # files saved by PowerShell start with a BOM
            cmd = job["command"]
            if not (isinstance(cmd, list) and cmd and all(isinstance(c, str) for c in cmd)):
                raise ValueError("'command' must be a list of strings")
        except (OSError, ValueError, KeyError) as exc:
            self._result(job_id, False, None, f"bad job file: {exc}")
            path.unlink(missing_ok=True)
            return
        role = job.get("role", "commands")
        agent = self.workers.get(role) or self.workers["commands"]
        job.update(id=job_id, log=str(self.outbox / f"{job_id}.log"))
        job_file = self.outbox / f"{job_id}.job.json"
        if agent is self.workers["dryrun"]:        # the job's own command is only read, never run
            job["simulate"], job["command"] = cmd, [sys.executable, "-I", str(DRYRUN), str(job_file)]
            job.pop("timeout", None)
        job_file.write_text(json.dumps(job, indent=1), encoding="utf-8")
        path.unlink(missing_ok=True)
        Path(job["log"]).touch()
        title = str(job.get("title") or " ".join(cmd))[:80]
        agent.queue.append(TaskSpec(title=title, ref=str(job_file), details=job.get("details", "")))
        self.jobs[job_id] = job
        waiting = len(agent.queue) - 1 + (1 if agent.task else 0)
        self.m.log("INFO", agent, f"job {job_id} queued: '{title}'" + (f" ({waiting} ahead)" if waiting else ""))

    def _collect(self) -> None:
        for spec, ok, agent in self.m.finished[self._seen:]:
            job_id = Path(spec.ref).name.removesuffix(".job.json") if spec.ref else ""
            if job_id in self.jobs:
                exit_file = self.outbox / f"{job_id}.exit"
                code = int(exit_file.read_text()) if exit_file.exists() else None
                why = next((e.message for e in reversed(self.m.events)   # the cause, not the GIVEUP that follows it
                            if e.agent.startswith(agent.spec.name + "#") and e.kind in
                            ("DONE", "CRASH", "KILL", "ERROR")), "")
                why = why.replace("incinerated (auto): ", "stopped: ")
                self._result(job_id, ok and code in (0, None), code, why)
                del self.jobs[job_id]
        self._seen = len(self.m.finished)

    def _result(self, job_id: str, ok: bool, code, why: str) -> None:
        data = {"id": job_id, "ok": ok, "exit_code": code, "why": why, "finished": time.strftime("%Y-%m-%d %H:%M:%S")}
        tmp = self.outbox / f"{job_id}.json.tmp"
        tmp.write_text(json.dumps(data), encoding="utf-8")
        tmp.replace(self.outbox / f"{job_id}.json")
