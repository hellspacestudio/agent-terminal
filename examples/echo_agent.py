"""A tiny stand-in "real" agent for trying the subprocess adapter.

It shows the whole contract a command-line agent can follow:
  * read the task from argv / AGENT_TASK
  * resume from AGENT_PROGRESS (set when it is a replacement)
  * print normal output lines, plus optional @@progress / @@checkpoint lines
  * exit 0 when done

Usage:  python examples/echo_agent.py "<task>" [--hang-at 0.5]
"""
import os
import sys
import time

task = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("AGENT_TASK", "nothing")
hang_at = float(sys.argv[sys.argv.index("--hang-at") + 1]) if "--hang-at" in sys.argv else None
start = float(os.environ.get("AGENT_PROGRESS") or 0)
resumed = start > 0

steps = 20
for i in range(int(start * steps), steps):
    frac = (i + 1) / steps
    if hang_at is not None and not resumed and frac >= hang_at:
        time.sleep(3600)  # simulate a hung agent; only the first incarnation hangs
    print(f"working on: {task} (step {i + 1}/{steps})", flush=True)
    print(f"@@progress {frac:.2f}", flush=True)
    if (i + 1) % 5 == 0:
        print(f"@@checkpoint step {i + 1}", flush=True)
    time.sleep(0.5)
print("@@done", flush=True)
