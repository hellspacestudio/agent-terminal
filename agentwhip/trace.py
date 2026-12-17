"""Trace a REAL run of a command and list every program it started (the dry run can't see children).

    python -m agentwhip.trace -- python shorts/pipeline.py --help
    python -m agentwhip.trace --keep -- python shorts/references.py --limit 1

Unlike agentwhip/dryrun.py this EXECUTES the command, so use it on jobs you would run anyway.
It records the run with Sysinternals Process Monitor (free, vendor/procmon, from
download.sysinternals.com):

    Procmon64 /AcceptEula /Quiet /Minimized /BackingFile <run>.pml   start capturing
    <your command>                                                  runs normally
    Procmon64 /Terminate                                            stop capturing
    Procmon64 /OpenLog <run>.pml /SaveAs <run>.csv                  export
then keeps only the "Process Create" rows that descend from the traced command and writes
logs/trace-<time>.csv plus a short tree on screen. --keep keeps the full .pml for Procmon's UI.

Process Monitor loads a kernel driver, so it needs an elevated (Run as administrator) terminal.
Without one this says so and runs nothing.
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROCMON = Path(os.environ.get("PROCMON", ROOT / "vendor" / "procmon" / "Procmon64.exe"))


def elevated() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def children(rows: list[dict], root_pid: int) -> list[dict]:
    """Process Create rows whose parent chain leads back to root_pid."""
    tree, keep = {root_pid}, []
    for r in rows:                                     # rows are in time order, so parents come first
        if int(r.get("PID") or -1) in tree:
            m = re.search(r"PID:\s*(\d+)", r.get("Detail", ""))
            if m:
                tree.add(int(m.group(1)))
            keep.append(r)
    return keep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--keep", action="store_true", help="keep the full .pml capture")
    ap.add_argument("command", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    cmd = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not cmd:
        ap.error("give the command after --")
    if not PROCMON.exists():
        print(f"Process Monitor is missing: {PROCMON}\nDownload https://download.sysinternals.com/files/ProcessMonitor.zip into vendor/procmon")
        return 2
    if not elevated():
        print("Process Monitor needs administrator rights (it loads a kernel driver).\n"
              "Open Terminal with 'Run as administrator', cd to the project and run the same line again. Nothing was run.")
        return 3
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    pml, full_csv, out_csv = logs / f"trace-{stamp}.pml", logs / f"trace-{stamp}-all.csv", logs / f"trace-{stamp}.csv"
    pm = lambda *args, **kw: subprocess.run([str(PROCMON), "/AcceptEula", *args], **kw)   # every call: no EULA dialog
    subprocess.Popen([str(PROCMON), "/AcceptEula", "/Quiet", "/Minimized", "/BackingFile", str(pml)])
    try:
        # /WaitForIdle hung for good on 2026-12-16, so wait for the capture file to appear instead.
        for _ in range(60):
            if pml.exists() and pml.stat().st_size > 0:
                break
            time.sleep(0.5)
        else:
            print("Process Monitor did not start capturing within 30 s.")
            return 4
        time.sleep(1)
        t0 = time.time()
        p = subprocess.Popen(cmd)
        code = p.wait()
        took = time.time() - t0
        time.sleep(1)
    finally:                                     # never leave a capture running: it grows by MBs a second
        pm("/Terminate", timeout=120)
    pm("/Quiet", "/OpenLog", str(pml), "/SaveAs", str(full_csv), timeout=600)
    with full_csv.open(encoding="utf-8-sig", errors="replace") as fh:
        rows = [r for r in csv.DictReader(fh) if r.get("Operation") == "Process Create"]
    mine = children(rows, p.pid)
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["Time of Day", "Process Name", "PID", "Path", "Detail", "Result"], extrasaction="ignore")
        w.writeheader()
        w.writerows(mine)
    full_csv.unlink(missing_ok=True)
    if not a.keep:
        pml.unlink(missing_ok=True)
    print(f"exit {code} after {took:.1f} s; {len(mine)} child program(s) started:")
    for r in mine:
        print(f"  {r.get('Time of Day', '')[:12]}  {r.get('Process Name', '')} -> {r.get('Path', '')}  [{r.get('Detail', '')[:90]}]")
    print(f"saved {out_csv.relative_to(ROOT)}")
    return code


if __name__ == "__main__":
    sys.exit(main())
