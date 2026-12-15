"""Send a command to the running dashboard and stream its output back here.

    python -m agentwhip.send --title "Check disk" -- powershell -NoProfile -Command "Get-PSDrive C"
    python -m agentwhip.send --title "Render" --role video -- blender -b -P shorts/make_short.py -- videos/short02
    "<script>" | python -m agentwhip.send --title "Script" --ps -     (a PowerShell script from stdin)

The job runs on the dashboard (Runner, or Producer for --role video), where it can be
watched, whipped or incinerated. This command prints the job's output as it comes and
exits with the job's exit code. If no dashboard picks the job up, it says so and exits 3.
"""
from __future__ import annotations

import argparse
import base64
import json
import secrets
import sys
import time
from datetime import datetime
from pathlib import Path

from .inbox import INBOX, OUTBOX

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    ap = argparse.ArgumentParser(prog="agentwhip.send", description=__doc__.splitlines()[0])
    ap.add_argument("--title", default="", help="what the dashboard shows for this job")
    ap.add_argument("--role", default="commands", choices=["commands", "video", "animation", "dryrun", "writer"])
    ap.add_argument("--dry-run", action="store_true",
                    help="only simulate it: the DryRun agent reports what would happen and runs nothing")
    ap.add_argument("--timeout", type=float, default=0, help="stop the job after this many seconds (default: none)")
    ap.add_argument("--cwd", default="", help="folder to run in (default: the project folder)")
    ap.add_argument("--dir", default=str(ROOT), help="the folder that holds the dashboard's config")
    ap.add_argument("--ps", metavar="SCRIPT", help="run a PowerShell script; '-' reads it from stdin")
    ap.add_argument("--wait", type=float, default=15, help="seconds to wait for the dashboard to pick it up")
    ap.add_argument("--no-follow", action="store_true", help="queue the job and return at once")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command and its arguments")
    a = ap.parse_args()

    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if a.ps is not None:
        script = sys.stdin.buffer.read().decode("utf-8-sig", "replace") if a.ps == "-" else a.ps
        enc = base64.b64encode(("$ProgressPreference='SilentlyContinue'\n" + script).encode("utf-16-le")).decode()
        cmd = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc]
        a.title = a.title or script.strip().splitlines()[0][:80] if script.strip() else a.title
    if not cmd:
        ap.error("give a command after --, or --ps")

    if a.dry_run:
        a.role = "dryrun"
    if a.timeout < 0:
        ap.error("--timeout must be 0 (none) or more seconds")
    base = Path(a.dir)
    if not base.is_dir():
        ap.error(f"--dir: no such folder: {base}")
    inbox, outbox = base / INBOX, base / OUTBOX
    inbox.mkdir(exist_ok=True)
    job_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    job = {"title": a.title or " ".join(cmd)[:80], "role": a.role, "command": cmd,
           "cwd": str(Path(a.cwd).resolve()) if a.cwd else str(base)}
    if a.timeout:
        job["timeout"] = a.timeout
    tmp = inbox / f"{job_id}.tmp"
    tmp.write_text(json.dumps(job), encoding="utf-8")
    tmp.replace(inbox / f"{job_id}.json")                  # the dashboard only reads whole .json files
    worker = {"video": "Producer", "animation": "Animator", "dryrun": "DryRun", "writer": "Writer"}.get(a.role, "Runner")
    print(f"[agentwhip] job {job_id} sent to the dashboard ({worker})", flush=True)
    if a.no_follow:
        return 0

    deadline = time.monotonic() + a.wait
    while (inbox / f"{job_id}.json").exists():
        if time.monotonic() > deadline:
            (inbox / f"{job_id}.json").unlink(missing_ok=True)
            print("[agentwhip] no dashboard picked it up: start it with  python -m agentwhip --config agents.watchdog.toml",
                  flush=True)
            return 3
        time.sleep(0.2)

    log, result = outbox / f"{job_id}.log", outbox / f"{job_id}.json"
    pos, partial = 0, b""
    out = sys.stdout.buffer

    def show(lines: list[bytes]) -> None:
        for line in lines:
            if not line.lstrip().startswith(b"@@"):        # @@progress etc. are for the dashboard, not for you
                out.write(line + b"\n")
        out.flush()

    while True:
        done = result.exists()                              # check before reading, so no last lines are missed
        if log.exists():
            with log.open("rb") as f:
                f.seek(pos)
                chunk = f.read()
            if chunk:
                pos += len(chunk)
                *lines, partial = (partial + chunk).split(b"\n")
                show([l.rstrip(b"\r") for l in lines])
        if done:
            if partial:
                show([partial.rstrip(b"\r")])
            break
        time.sleep(0.3)
    r = json.loads(result.read_text(encoding="utf-8"))
    state = "finished" if r["ok"] else "FAILED"
    print(f"[agentwhip] job {job_id} {state} (exit {r['exit_code']}){': ' + r['why'] if r['why'] else ''}", flush=True)
    return 0 if r["ok"] else (r["exit_code"] or 1)


if __name__ == "__main__":
    sys.exit(main())
