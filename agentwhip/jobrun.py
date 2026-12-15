"""Runs one inbox job for an agentwhip agent:  python jobrun.py <job.json>

Started by the Runner or Producer agent (see inbox.py). It runs the job's command,
prints every line (so the dashboard shows it and can judge it) and copies it to the
job's log file (so the sender sees the whole output). Exits with the command's code.
Standalone on purpose: no imports from the agentwhip package.
"""
import json
import subprocess
import sys
import threading
from pathlib import Path

job_file = Path(sys.argv[1])
job = json.loads(job_file.read_text(encoding="utf-8"))
log = Path(job["log"])
attempt = log.with_suffix(".attempts")
n = int(attempt.read_text()) + 1 if attempt.exists() else 1
attempt.write_text(str(n))

with log.open("a", encoding="utf-8") as out:
    if n > 1:
        note = f"[agentwhip] attempt {n}: started again from the dashboard"
        print(note, flush=True)
        out.write(note + "\n")
    try:
        proc = subprocess.Popen(
            job["command"], cwd=job.get("cwd") or None,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        msg = f"[agentwhip] could not start the command: {exc}"
        print(msg, flush=True)
        out.write(msg + "\n")
        log.with_suffix(".exit").write_text("127")
        sys.exit(127)
    timer, expired = None, []
    if job.get("timeout"):                          # the job's own time limit, set with  send --timeout
        def _expire():
            expired.append(True)
            msg = f"[agentwhip] time limit of {job['timeout']}s reached: stopping the command"
            print(msg, flush=True)
            out.write(msg + "\n")
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        timer = threading.Timer(float(job["timeout"]), _expire)
        timer.daemon = True
        timer.start()
    for line in proc.stdout:
        print(line, end="" if line.endswith("\n") else "\n", flush=True)
        out.write(line if line.endswith("\n") else line + "\n")
        out.flush()
    code = proc.wait()
    if timer:
        timer.cancel()
    if expired:
        code = 124
log.with_suffix(".exit").write_text(str(code))
sys.exit(code)
