"""Strategist: starts new Shorts built on the winners, up to `new_shorts_per_day`.

Each one is a folder videos/sw-YYMMDD-N/ and a Writer job (shorts/swarm_short.py) that writes it from the
swarm's brief and the winners' scripts, then queues its render for the Producer. It lands on the review
page as "waiting for you" like every other Short: nothing is posted without your Yes.
"""
from __future__ import annotations

import sys
import time

from .data import ROOT, VIDEOS
from . import knowledge


def made_today(kb: dict) -> int:
    return kb.get("made", {}).get(time.strftime("%Y-%m-%d"), 0)


def plan(cfg: dict, send) -> list[str]:
    """Queue today's new Shorts if the swarm knows enough. Returns the folders started."""
    kb = knowledge.load()
    per_day = int(cfg.get("new_shorts_per_day", 0))
    if per_day <= 0 or len(kb.get("winners", [])) < cfg.get("min_winners", 2):
        return []
    started = []
    for _ in range(per_day - made_today(kb)):
        n = 1
        while (VIDEOS / f"sw-{time.strftime('%y%m%d')}-{n}").exists():
            n += 1
        folder = VIDEOS / f"sw-{time.strftime('%y%m%d')}-{n}"
        folder.mkdir(parents=True)
        send(f"swarm: new Short {folder.name}", "writer", [sys.executable, "-u", "shorts/swarm_short.py", f"videos/{folder.name}"])
        started.append(folder.name)
    if started:
        kb = knowledge.load()
        day = time.strftime("%Y-%m-%d")
        kb.setdefault("made", {})[day] = kb.get("made", {}).get(day, 0) + len(started)
        knowledge._save(kb)
    return started


__all__ = ["plan", "made_today", "ROOT"]
