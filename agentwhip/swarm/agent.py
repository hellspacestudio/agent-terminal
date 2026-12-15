"""SwarmAgent: runs the swarm's cycle on the dashboard.

On every tick it checks whether runtime/performance.json changed (the daily Metricool task wrote new
numbers) or `cycle_hours` passed. Then: Collector -> Ranker -> Analyst -> Keeper, and the Strategist
queues today's new Shorts. Each step reports to the event log as SWARM.
"""
from __future__ import annotations

import threading

from . import data, knowledge, patterns, rank, strategist


def cycle(say=print, send=None) -> dict:
    cfg = data.settings()
    rows = data.collect()
    mode, ranked = rank.rank(rows, cfg.get("rank", {}))
    say(f"Collector: {len(rows)} posted videos with numbers; Ranker: {len(ranked)} with enough views, ranked by {mode}")
    findings = patterns.find(ranked, cfg.get("knowledge", {}).get("min_top_videos", 2))
    change = knowledge.update(mode, ranked, findings, cfg.get("knowledge", {}))
    say(f"Analyst: {len(findings)} patterns; Keeper: {change['added']} new, {change['strengthened']} stronger, "
        f"{change['weakened']} weaker, {change['retired']} retired; {len(knowledge.active_rules())} rules in use")
    started = []
    if send:
        started = strategist.plan(cfg.get("strategist", {}), send)
        if started:
            say(f"Strategist: started {len(started)} new Short(s) built on the winners: {', '.join(started)}")
    return {"mode": mode, "videos": len(ranked), "findings": len(findings), "change": change, "started": started}


class SwarmAgent:
    def __init__(self, manager, send):
        self.m, self.send = manager, send
        self._stamp = None
        self._next = 0.0
        self._busy = False
        self._notes: list[str] = []
        manager.on_tick.append(self.tick)
        manager.log("SWARM", None, "Revenue swarm on: learns from your posted videos' numbers; every writer reads what it learns")

    def tick(self, now: float) -> None:
        if self._busy:
            return
        try:
            stamp = data.PERF.stat().st_mtime
        except OSError:
            stamp = None
        if stamp == self._stamp and now < self._next:        # no new numbers and not time yet
            return
        hours = data.settings().get("strategist", {}).get("cycle_hours", 6)
        self._stamp, self._next, self._busy = stamp, now + hours * 3600, True

        def run():
            notes: list[str] = []
            try:
                cycle(say=notes.append, send=self.send)
            except Exception as exc:     # noqa: BLE001  the swarm must never take the dashboard down
                notes.append(f"cycle failed: {type(exc).__name__}: {exc}")
            self._notes += notes
            self._busy = False
        threading.Thread(target=run, daemon=True).start()

    def drain(self, now: float) -> None:              # log from the manager's thread
        while self._notes:
            self.m.log("SWARM", None, self._notes.pop(0))


def attach(manager, send) -> SwarmAgent:
    agent = SwarmAgent(manager, send)
    manager.on_tick.append(agent.drain)
    return agent


__all__ = ["cycle", "attach", "SwarmAgent"]
