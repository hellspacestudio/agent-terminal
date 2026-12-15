"""Culler: finds agents that are redundant or burning compute, and retires them.

Three plain rules, checked every few seconds:

  twin       two agents do the same work: same role, same adapter and command, same task list.
             The one that has finished less is retired; its waiting tasks go to the twin.
  idle       an agent has had nothing to do for idle_minutes while another agent covers its role.
  burner     an agent was incinerated max_failed_kills times without finishing a single task.
             Its current task goes to another agent of the same role, if there is one.

Safeguards: never the last min_per_role agents of a role, never a protected name, at most
max_culls_per_hour, never an agent you brought back. In "propose" mode (the default) nothing happens until you press k in the
dashboard. Retiring only stops the agent's process and parks it: press u to bring it back,
with its tasks. Every proposal, cull and restore is logged to logs/culls.jsonl and the event log.
"""
from __future__ import annotations

import json
import time
from datetime import datetime

from .manager import FAILED, IDLE, Manager

RETIRED = "retired"


class Culler:
    def __init__(self, manager: Manager, cfg):
        self.m, self.cfg = manager, cfg
        self.idle_since: dict[str, float] = {}
        self.proposals: list[tuple] = []      # (agent, rule, reason, heir)
        self.retired: list[dict] = []         # newest last: what to give back on undo
        self.culled_at: list[float] = []
        self.spared: set[str] = set()         # agents you brought back: never proposed again this run
        self.next = 0.0
        self.path = manager.cfg.base_dir / "logs" / "culls.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if cfg.mode != "off":
            manager.on_tick.append(self.tick)
            how = "you confirm with k" if cfg.mode == "propose" else "automatic"
            manager.log("INFO", None, f"Culler on ({how}): twins, agents idle {cfg.idle_minutes:g} min, "
                                      f"agents with {cfg.max_failed_kills} kills and nothing finished")

    # ------------------------------------------------------------ helpers
    def _record(self, entry: dict) -> None:
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": datetime.now().isoformat(timespec="seconds"), **entry}) + "\n")

    def _live(self):
        return [a for a in self.m.agents if a.status not in (RETIRED, FAILED)]

    @staticmethod
    def _fingerprint(a) -> tuple:
        cmd = a.spec.command if isinstance(a.spec.command, str) else " ".join(a.spec.command or [])
        return (a.spec.role.lower(), a.spec.adapter, " ".join(cmd.split()),
                tuple(sorted(t.title.lower() for t in a.spec.tasks)))

    def _may_cull(self, a, live) -> bool:
        same_role = [b for b in live if b.spec.role == a.spec.role]
        return (a.spec.name not in self.cfg.protect and a.spec.name not in self.spared
                and len(same_role) > self.cfg.min_per_role)

    # ------------------------------------------------------------ rules
    def scan(self, now: float) -> list[tuple]:
        live, found, taken = self._live(), [], set()
        for a in live:                                       # idle clock
            if a.status == IDLE and not a.handle and not a.queue and not a.spec.loop_tasks:
                self.idle_since.setdefault(a.spec.name, now)
            else:
                self.idle_since.pop(a.spec.name, None)
        groups: dict[tuple, list] = {}
        for a in live:
            if a.spec.tasks:
                groups.setdefault(self._fingerprint(a), []).append(a)
        for twins in groups.values():                        # rule 1: twins
            if len(twins) < 2:
                continue
            twins.sort(key=lambda b: (-b.done_count, b.kills, self.m.agents.index(b)))
            keep = twins[0]
            for a in twins[1:]:
                if a.spec.name not in taken and self._may_cull(a, [b for b in live if b.spec.name not in taken]):
                    taken.add(a.spec.name)
                    found.append((a, "twin", f"does the same work as {keep.spec.name} (same role, command and tasks)", keep))
        for a in live:                                       # rule 2: idle while covered
            since = self.idle_since.get(a.spec.name)
            if a.spec.name in taken or since is None or now - since < self.cfg.idle_minutes * 60:
                continue
            rest = [b for b in live if b.spec.name not in taken]
            if self._may_cull(a, rest):
                taken.add(a.spec.name)
                found.append((a, "idle", f"nothing to do for {(now - since) / 60:.0f} min; "
                                         f"other {a.spec.role} agents cover the role", None))
        for a in live:                                       # rule 3: burner
            if a.spec.name in taken or a.done_count or a.kills < self.cfg.max_failed_kills:
                continue
            rest = [b for b in live if b.spec.name not in taken]
            if self._may_cull(a, rest):
                heir = next((b for b in rest if b is not a and b.spec.role == a.spec.role), None)
                taken.add(a.spec.name)
                found.append((a, "burner", f"incinerated {a.kills} times without finishing anything", heir))
        return found

    def tick(self, now: float) -> None:
        if now < self.next:
            return
        self.next = now + 2.0
        found = self.scan(now)
        old = {(p[0].spec.name, p[1]) for p in self.proposals}
        self.proposals = found
        for a, rule, reason, heir in found:
            if (a.spec.name, rule) in old:
                continue
            if self.cfg.mode == "auto":
                self.retire(a, rule, reason, heir)
            else:
                self.m.log("PROPOSE", a, f"cull? {reason}. Press k to retire it (u undoes)")
                self._record({"action": "propose", "agent": a.spec.name, "rule": rule, "reason": reason})

    # ------------------------------------------------------------ actions
    def retire(self, a, rule: str, reason: str, heir=None) -> bool:
        wall = time.time()
        self.culled_at = [t for t in self.culled_at if wall - t < 3600]
        if len(self.culled_at) >= self.cfg.max_culls_per_hour:
            self.m.log("INFO", a, f"not culled: limit of {self.cfg.max_culls_per_hour} culls an hour reached")
            return False
        moved = list(a.queue)
        current = a.task
        if a.handle:
            a.handle.kill()
            a.handle = None
        if current and heir is not None:
            moved.insert(0, current.spec)
        elif current:
            self.m.finished.append((current.spec, False, a))
        if heir is not None:
            heir.queue.extend(moved)
        a.queue.clear()
        a.task, a.status, a.whip_level, a.rate, a.share = None, RETIRED, 0, 0.0, 0.0
        self.culled_at.append(wall)
        self.retired.append({"agent": a, "moved": moved, "heir": heir})
        self.proposals = [p for p in self.proposals if p[0] is not a]
        handed = f"; {len(moved)} task(s) handed to {heir.spec.name}" if heir and moved else ""
        self.m.log("CULL", a, f"retired ({rule}): {reason}{handed}. Press u to undo")
        self._record({"action": "cull", "agent": a.spec.name, "rule": rule, "reason": reason,
                      "heir": heir.spec.name if heir else None, "tasks_moved": [t.title for t in moved]})
        return True

    def confirm(self) -> int:
        """The k key: carry out every open proposal."""
        done = 0
        for a, rule, reason, heir in list(self.proposals):
            done += self.retire(a, rule, reason, heir)
        if not done:
            self.m.log("INFO", None, "nothing to cull right now")
        return done

    def undo(self) -> bool:
        """The u key: bring back the most recently retired agent with the tasks it had waiting."""
        if not self.retired:
            self.m.log("INFO", None, "no culled agent to bring back")
            return False
        last = self.retired.pop()
        a, heir = last["agent"], last["heir"]
        back = []
        for t in last["moved"]:                      # take back what the heir has not started yet
            if heir is not None and t in heir.queue:
                heir.queue.remove(t)
                back.append(t)
        a.queue.extend(back)
        a.status = IDLE
        self.idle_since.pop(a.spec.name, None)
        self.spared.add(a.spec.name)
        self.m.log("RESTORE", a, f"brought back after a cull, with {len(back)} task(s)")
        self._record({"action": "restore", "agent": a.spec.name, "tasks_back": [t.title for t in back]})
        return True
