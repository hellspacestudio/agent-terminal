"""Adapters: how an agent is actually launched, watched and killed.

An adapter is a small "handle" object for ONE running incarnation of an agent:

    start()                      launch it
    poll(now, dt) -> [events]    what happened since the last poll
    set_allocation(rate, level)  its share of the budget + whip level
    kill()                       stop it for good

Events are tuples:
    ("line", text, units)   one line of output; units ~ tokens of work
    ("progress", fraction)  0..1
    ("checkpoint", text)    something a replacement can resume from
    ("done",)               task finished
    ("exit", code)          the process ended

To support another kind of agent, write a class with these four methods and
register it in ADAPTERS at the bottom of this file.
"""
from __future__ import annotations

import json
import os
import queue
import random
import shlex
import subprocess
import sys
import threading
from pathlib import Path

from .judge import keywords_for


class AgentHandle:
    def __init__(self, spec, task, generation: int, runtime_dir: Path):
        self.spec = spec
        self.task = task  # manager.Task: .spec, .progress, .checkpoint
        self.generation = generation
        self.runtime_dir = runtime_dir

    def start(self) -> None: ...
    def poll(self, now: float, dt: float) -> list[tuple]: return []
    def set_allocation(self, rate: float, level: int) -> None: ...
    def kill(self) -> None: ...


# --------------------------------------------------------------------------
# Mock adapter: a simulated agent, used by the demo. No real work happens.
# --------------------------------------------------------------------------
_VERBS = ["analysing", "drafting", "checking", "refining", "summarising", "testing"]
_OFF_TOPIC = [
    "Honestly the best banana bread uses overripe fruit.",
    "Let me reorganise my desktop icons first.",
    "Fun fact: octopuses have three hearts.",
    "Thinking about a new colour scheme for the terminal.",
    "Ranking my favourite pizza toppings instead.",
    "Did you know Venus spins backwards?",
]


class MockHandle(AgentHandle):
    """Options under [agents.mock]:
    fault        "none" | "slow" | "stall" | "drift"  (first incarnation only)
    fault_after  seconds before the fault starts
    fault_chance chance (0..1) that a later incarnation/task develops a random fault
    """

    def start(self) -> None:
        opts = self.spec.mock
        self.rng = random.Random()
        self.rate = 0.0
        self.age = 0.0
        self.done_units = self.task.progress * self.task.spec.size
        self.next_checkpoint = (int(self.task.progress * 10) + 1) / 10
        self.pending_units = 0.0
        self.line_timer = 0.0
        self.step = 0
        self.keywords = keywords_for(self.task.spec) or ["task"]
        self.fault = "none"
        if opts.get("fault", "none") != "none" and not getattr(self.spec, "_fault_used", False):
            self.fault = opts["fault"]
            self.spec._fault_used = True  # the configured fault happens once
        elif self.rng.random() < opts.get("fault_chance", 0.0):
            self.fault = self.rng.choice(["slow", "stall", "drift"])
        self.fault_after = opts.get("fault_after", 8.0)

    def set_allocation(self, rate: float, level: int) -> None:
        self.rate = rate

    def poll(self, now: float, dt: float) -> list[tuple]:
        self.age += dt
        faulty = self.fault != "none" and self.age >= self.fault_after
        if faulty and self.fault == "stall":
            return []  # silent
        eff = 0.08 if faulty and self.fault == "slow" else 1.0
        made = self.rate * eff * dt * self.rng.uniform(0.8, 1.2)
        drifting = faulty and self.fault == "drift"
        if not drifting:
            self.done_units += made
        self.pending_units += made
        self.line_timer += dt

        events: list[tuple] = []
        if self.line_timer >= 0.5:
            self.line_timer = 0.0
            self.step += 1
            if drifting:
                text = self.rng.choice(_OFF_TOPIC)
            else:
                text = f"{self.rng.choice(_VERBS)} {self.rng.choice(self.keywords)} (step {self.step})"
            events.append(("line", text, self.pending_units))
            self.pending_units = 0.0
            frac = min(1.0, self.done_units / self.task.spec.size)
            events.append(("progress", frac))
            while frac >= self.next_checkpoint and self.next_checkpoint < 1.0:
                events.append(("checkpoint", f"{int(self.next_checkpoint * 100)}% saved"))
                self.next_checkpoint = round(self.next_checkpoint + 0.1, 1)
            if frac >= 1.0:
                events.append(("done",))
        return events


# --------------------------------------------------------------------------
# Subprocess adapter: any command-line agent.
# --------------------------------------------------------------------------
_PRIORITY_WIN = {0: 0x20, 1: 0x8000}  # NORMAL, ABOVE_NORMAL; level 2+ = HIGH (0x80)


def _set_os_priority(pid: int, level: int) -> None:
    """Whip level -> OS scheduling priority. Best effort, never raises."""
    try:
        if sys.platform == "win32":
            import ctypes
            k32 = ctypes.windll.kernel32
            handle = k32.OpenProcess(0x0200, False, pid)  # PROCESS_SET_INFORMATION
            if handle:
                k32.SetPriorityClass(handle, _PRIORITY_WIN.get(level, 0x80))
                k32.CloseHandle(handle)
        else:
            os.setpriority(os.PRIO_PROCESS, pid, -5 * level)  # needs rights to go below 0
    except Exception:
        pass



def retry_note(task) -> str:
    """No blind retries: tell a replacement agent what went wrong before, so it changes approach."""
    failures = getattr(task, "failures", [])
    if not failures:
        return ""
    why = "; ".join(f"attempt {i + 1}: {r}" for i, r in enumerate(failures[-3:]))
    return (f"This is attempt {len(failures) + 1}. Earlier attempts were stopped ({why}). "
            "Do not repeat the same approach: work out why it failed and try a meaningfully different one.")

class SubprocessHandle(AgentHandle):
    """Runs `command` once per task and reads its stdout line by line.

    Placeholders in the command: {task} {role} {name} {checkpoint} {progress} {details} {ref} {retry_note}
    {retry_note} is empty on a first attempt. On a replacement it says why earlier attempts were
    stopped and that the agent must change its approach rather than repeat it.
    The same values are passed as environment variables AGENT_TASK, AGENT_ROLE,
    AGENT_NAME, AGENT_CHECKPOINT, AGENT_PROGRESS, plus AGENT_CONTROL_FILE.

    Optional protocol lines the agent may print (everything else is output):
        @@progress 0.42      @@checkpoint <text>      @@done
    Exit code 0 = task done. Any other exit code = crash -> replaced.
    """

    def start(self) -> None:
        t = self.task
        values = {
            "task": t.spec.title, "role": self.spec.role, "name": self.spec.name,
            "checkpoint": t.checkpoint, "progress": f"{t.progress:.3f}",
            "details": t.spec.details, "ref": t.spec.ref,
            "retry_note": retry_note(t),
        }
        cmd = self.spec.command
        if isinstance(cmd, str):
            cmd = shlex.split(cmd, posix=(os.name != "nt"))
            cmd = [c.strip('"') for c in cmd] if os.name == "nt" else cmd
        args = []
        for arg in cmd:
            for key, val in values.items():
                arg = arg.replace("{" + key + "}", val)
            args.append(arg)

        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        self.control_file = self.runtime_dir / f"{self.spec.name}.control.json"
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        env.pop("PLANE_API_KEY", None)   # worker agents have no business with the Plane key
        env.update({f"AGENT_{k.upper()}": v for k, v in values.items()})
        env["AGENT_CONTROL_FILE"] = str(self.control_file)
        env.update({k: str(v) for k, v in self.spec.env.items()})

        self._alloc = None
        self._queue: queue.Queue = queue.Queue()
        self._exit_sent = False
        self.proc = subprocess.Popen(
            args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            cwd=self.spec.cwd or self.runtime_dir.parent,  # default: the config's folder
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    def _read(self) -> None:
        for line in self.proc.stdout:
            self._queue.put(line.rstrip("\r\n"))
        self.proc.wait()

    def poll(self, now: float, dt: float) -> list[tuple]:
        reader_done = not self._reader.is_alive()  # check BEFORE draining
        events: list[tuple] = []
        while True:
            try:
                line = self._queue.get_nowait()
            except queue.Empty:
                break
            if line.startswith("@@progress"):
                try:
                    events.append(("progress", max(0.0, min(1.0, float(line.split()[1])))))
                except (IndexError, ValueError):
                    pass
            elif line.startswith("@@checkpoint"):
                events.append(("checkpoint", line[len("@@checkpoint"):].strip()))
            elif line.strip() == "@@done":
                events.append(("done",))
            elif line.strip():
                events.append(("line", line, max(1.0, len(line) / 4)))  # ~4 chars per token
        if reader_done and not self._exit_sent:
            self._exit_sent = True
            events.append(("exit", self.proc.returncode))
        return events

    def set_allocation(self, rate: float, level: int) -> None:
        alloc = (round(rate, 1), level)
        if alloc == self._alloc:
            return
        if self._alloc is None or self._alloc[1] != level:
            _set_os_priority(self.proc.pid, level)
        self._alloc = alloc
        try:  # cooperative agents can read this to pace themselves
            self.control_file.write_text(
                json.dumps({"rate_budget": alloc[0], "whip_level": level}), encoding="utf-8"
            )
        except OSError:
            pass

    def kill(self) -> None:
        if self.proc.poll() is not None:
            return
        try:
            if os.name == "nt":  # kill the whole process tree
                subprocess.run(
                    ["taskkill", "/T", "/F", "/PID", str(self.proc.pid)],
                    capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                self.proc.kill()
        except Exception:
            self.proc.kill()


ADAPTERS = {"mock": MockHandle, "subprocess": SubprocessHandle}


def make_handle(spec, task, generation: int, runtime_dir: Path) -> AgentHandle:
    return ADAPTERS[spec.adapter](spec, task, generation, runtime_dir)
