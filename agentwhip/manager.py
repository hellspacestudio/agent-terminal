"""The supervisor: runs agents, shares the budget, whips, incinerates, logs."""
from __future__ import annotations

import json
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .adapters import make_handle
from .config import AgentSpec, Config, TaskSpec
from .judge import Judge

IDLE, WORKING, STUCK, FAILED = "idle", "working", "stuck", "failed"
SPEED_WINDOW = 5.0  # seconds of output used for the speed reading


@dataclass
class Task:
    spec: TaskSpec
    progress: float = 0.0
    checkpoint: str = ""
    respawns: int = 0
    failures: list = field(default_factory=list)   # why earlier attempts were stopped (passed to the next one)
    started_at: float = 0.0


@dataclass
class Event:
    time: str
    kind: str     # SPAWN, DONE, WHIP, KILL, REPLACE, GIVEUP, ERROR, INFO
    agent: str
    role: str
    message: str


class Agent:
    def __init__(self, spec: AgentSpec):
        self.spec = spec
        self.th = spec.thresholds
        self.status = IDLE
        self.task: Task | None = None
        self.queue: deque[TaskSpec] = deque(spec.tasks)
        self.handle = None
        self.generation = 1
        self.born_at = 0.0
        self.last_output_at = 0.0
        self.window: deque[tuple[float, float]] = deque()
        self.lines: deque[str] = deque(maxlen=200)
        self.run_lines = 0
        self.whip_level = 0
        self.whip_until = 0.0
        self.rate = 0.0
        self.share = 0.0
        self.relevance: float | None = None
        self.relevance_source = ""
        self.strikes = 0
        self.next_relevance_at = 0.0
        self.slow_since: float | None = None
        self.forbidden_hit = ""
        self.kills = 0
        self.done_count = 0

    @property
    def label(self) -> str:
        return f"{self.spec.name}#{self.generation}"

    def throughput(self, now: float) -> float:
        while self.window and self.window[0][0] < now - SPEED_WINDOW:
            self.window.popleft()
        span = max(1.0, min(SPEED_WINDOW, now - self.born_at))
        return sum(u for _, u in self.window) / span


class Manager:
    def __init__(self, config: Config, log_path: Path | None = None, clock=time.monotonic):
        self.cfg = config
        self.clock = clock
        self.agents = [Agent(spec) for spec in config.agents]
        self.auto = config.thresholds.auto_incinerate
        self.judge = Judge(config.judge)
        self.events: list[Event] = []
        self.kill_count = 0
        self.replace_count = 0
        self.runtime_dir = config.base_dir / "runtime"
        self.log_path = log_path
        self._last_tick: float | None = None
        self.on_tick: list = []       # callables(now) run at the start of every tick, e.g. the Plane link
        self.finished: list[tuple] = []   # (TaskSpec, succeeded, Agent) for every task that ended
        if log_path:
            log_path.parent.mkdir(parents=True, exist_ok=True)

    # ---------------------------------------------------------------- log
    def log(self, kind: str, agent: Agent | None, message: str) -> None:
        ev = Event(
            datetime.now().strftime("%H:%M:%S"), kind,
            agent.label if agent else "-", agent.spec.role if agent else "-", message,
        )
        self.events.append(ev)
        if self.log_path:
            try:
                with self.log_path.open("a", encoding="utf-8") as f:
                    f.write(json.dumps(asdict(ev)) + "\n")
            except OSError:
                pass

    def add_agent(self, spec: AgentSpec, reason: str) -> Agent:
        """Add an agent while running (used by the watchdog). Names stay unique."""
        if any(a.spec.name == spec.name for a in self.agents):
            raise ValueError(f"an agent named {spec.name} already exists")
        agent = Agent(spec)
        self.agents.append(agent)
        self.log("SPAWN", agent, f"new agent created: {reason}")
        return agent

    # ------------------------------------------------------------- spawn
    def _spawn(self, agent: Agent, now: float) -> bool:
        try:
            agent.handle = make_handle(agent.spec, agent.task, agent.generation, self.runtime_dir)
            agent.handle.start()
        except Exception as exc:
            agent.handle = None
            self.finished.append((agent.task.spec, False, agent))
            agent.task = None
            agent.status = FAILED
            self.log("ERROR", agent, f"could not launch: {exc}")
            return False
        agent.born_at = agent.last_output_at = now
        agent.window.clear()
        agent.run_lines = 0
        agent.strikes = 0
        agent.relevance = None
        agent.slow_since = None
        agent.forbidden_hit = ""
        agent.next_relevance_at = now + agent.th.relevance_interval
        agent.status = WORKING
        return True

    def _start_next_task(self, agent: Agent, now: float) -> None:
        if not agent.queue and agent.spec.loop_tasks:
            agent.queue.extend(agent.spec.tasks)
        if not agent.queue:
            return
        agent.task = Task(agent.queue.popleft(), started_at=now)
        if self._spawn(agent, now):
            self.log("SPAWN", agent, f"started task '{agent.task.spec.title}'")

    def _complete(self, agent: Agent) -> None:
        self.log("DONE", agent, f"finished '{agent.task.spec.title}'")
        self.finished.append((agent.task.spec, True, agent))
        agent.handle.kill()
        agent.handle = None
        agent.task = None
        agent.status = IDLE
        agent.done_count += 1
        agent.whip_level = 0
        agent.rate = agent.share = 0.0

    # ---------------------------------------------------- whip / calm
    def whip(self, agent: Agent) -> None:
        """Boost priority: weight doubles per level, so the agent gets a bigger
        share of the shared rate budget (and a higher OS priority for real
        processes). Wears off after budget.whip_seconds."""
        if not agent.handle:
            self.log("INFO", agent, "nothing to whip: agent has no task")
            return
        b = self.cfg.budget
        agent.whip_level = min(b.max_whip_level, agent.whip_level + 1)
        agent.whip_until = self.clock() + b.whip_seconds
        self._allocate()
        self.log(
            "WHIP", agent,
            f"priority x{2 ** agent.whip_level} for {b.whip_seconds:.0f}s "
            f"-> {agent.share:.0%} of budget ({agent.rate:.0f} u/s)",
        )

    def calm(self, agent: Agent) -> None:
        if agent.whip_level:
            agent.whip_level = 0
            self._allocate()
            self.log("INFO", agent, "whip removed, back to normal priority")

    def _allocate(self) -> None:
        active = [a for a in self.agents if a.handle]
        total = sum(2 ** a.whip_level for a in active)
        for a in active:
            a.share = 2 ** a.whip_level / total
            a.rate = self.cfg.budget.total_rate * a.share
            a.handle.set_allocation(a.rate, a.whip_level)

    # ------------------------------------------------------ incinerate
    def incinerate(self, agent: Agent, reason: str, auto: bool = False, kind: str = "KILL") -> None:
        """Kill the running incarnation and spawn a fresh one in the same role,
        resuming the task from its last progress/checkpoint."""
        if not agent.handle or not agent.task:
            self.log("INFO", agent, "nothing to incinerate: agent has no task")
            return
        now = self.clock()
        task = agent.task
        agent.handle.kill()
        agent.handle = None
        agent.kills += 1
        self.kill_count += 1
        who = "auto" if auto else "manual"
        self.log(kind, agent, f"incinerated ({who}): {reason}")
        task.failures.append(reason)

        if auto and task.respawns >= agent.th.max_respawns:
            self.log("GIVEUP", agent, f"'{task.spec.title}' dropped after {task.respawns} replacements")
            self.finished.append((task.spec, False, agent))
            agent.task = None
            agent.status = IDLE
            agent.generation += 1
            return
        if auto:
            task.respawns += 1
        agent.generation += 1
        agent.whip_level = 0
        if self._spawn(agent, now):
            self.replace_count += 1
            resume = f"resuming at {task.progress:.0%}"
            if task.checkpoint:
                resume += f" (checkpoint: {task.checkpoint})"
            self.log("REPLACE", agent, f"fresh {agent.spec.role} spawned, {resume} of '{task.spec.title}'")
            self._allocate()

    def shutdown(self) -> None:
        for a in self.agents:
            if a.handle:
                a.handle.kill()
                a.handle = None

    # ------------------------------------------------------------ tick
    def tick(self) -> None:
        now = self.clock()
        dt = 0.0 if self._last_tick is None else min(1.0, now - self._last_tick)
        self._last_tick = now
        for hook in self.on_tick:
            hook(now)

        for a in self.agents:
            if a.whip_level and now >= a.whip_until:
                a.whip_level = 0
                self.log("INFO", a, "whip wore off")
            if a.status == IDLE and not a.handle:
                self._start_next_task(a, now)
        self._allocate()

        for a in self.agents:
            if not a.handle:
                continue
            crashed = None
            finished = False
            for ev in a.handle.poll(now, dt):
                if ev[0] == "line":
                    a.lines.append(ev[1])
                    a.run_lines += 1
                    a.window.append((now, ev[2]))
                    a.last_output_at = now
                    fr = a.task.spec.forbid_regex
                    if fr and re.search(fr, ev[1], re.I):
                        a.forbidden_hit = ev[1]
                elif ev[0] == "progress":
                    a.task.progress = ev[1]
                    a.last_output_at = now
                elif ev[0] == "checkpoint":
                    a.task.checkpoint = ev[1]
                elif ev[0] == "done":
                    finished = True
                elif ev[0] == "exit":
                    if ev[1] == 0:
                        finished = True
                    else:
                        crashed = ev[1]
            if finished:
                self._complete(a)
                continue
            if crashed is not None:
                self.incinerate(a, f"process exited with code {crashed}", auto=True, kind="CRASH")
                continue

            silent = now - a.last_output_at
            a.status = STUCK if silent >= a.th.stuck_after_seconds else WORKING
            self._score_relevance(a, now)
            if self.auto:
                reason = self._verdict(a, now, silent)
                if reason:
                    self.incinerate(a, reason, auto=True)

    def _score_relevance(self, a: Agent, now: float) -> None:
        th = a.th
        if now < a.next_relevance_at or a.run_lines < th.relevance_min_lines:
            return
        a.next_relevance_at = now + th.relevance_interval
        recent = list(a.lines)[-min(th.relevance_window, a.run_lines):]
        key = (a.spec.name, a.generation, a.task.spec.title)
        a.relevance, a.relevance_source = self.judge.score(key, a.task.spec, recent, now)
        if th.min_relevance and a.relevance < th.min_relevance:
            a.strikes += 1
        else:
            a.strikes = 0

    def _verdict(self, a: Agent, now: float, silent: float) -> str:
        """Return a reason to incinerate this agent, or '' if it is fine."""
        th = a.th
        elapsed = now - a.born_at
        if a.forbidden_hit:
            return f"wrong output: forbidden pattern in '{a.forbidden_hit[:50]}'"
        if elapsed > th.max_task_seconds:
            return f"timeout: {elapsed:.0f}s on task (limit {th.max_task_seconds:.0f}s)"
        if silent >= th.kill_stuck_after_seconds:
            return f"stuck: no output for {silent:.0f}s (limit {th.kill_stuck_after_seconds:.0f}s)"
        if a.strikes >= th.relevance_strikes:
            return (
                f"off-task: output matches task {a.relevance:.0%} "
                f"(min {th.min_relevance:.0%}, {a.relevance_source}) {a.strikes} checks in a row"
            )
        if a.status == WORKING and elapsed > th.warmup_seconds:
            tput = a.throughput(now)
            eff = tput / a.rate if a.rate else 1.0
            slow = ""
            if th.min_throughput and tput < th.min_throughput:
                slow = f"{tput:.1f} u/s (min {th.min_throughput:.1f})"
            elif th.min_efficiency and eff < th.min_efficiency:
                slow = f"{tput:.1f} u/s = {eff:.0%} of its {a.rate:.0f} u/s budget (min {th.min_efficiency:.0%})"
            if not slow:
                a.slow_since = None
            else:
                a.slow_since = a.slow_since if a.slow_since is not None else now
                if now - a.slow_since >= th.slow_grace_seconds:
                    return f"too slow: {slow} for {now - a.slow_since:.0f}s"
        return ""
