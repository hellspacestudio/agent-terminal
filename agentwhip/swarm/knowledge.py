"""Keeper: the swarm's shared knowledge base, and the brief every writing agent reads.

runtime/knowledge.json:
    {"updated", "mode": "views" | "revenue", "cycles", "videos": N,
     "rules": {id: {"text", "kind", "strength", "seen", "missed", "status": "active" | "retired", ...}},
     "winners": [{"title", "platform", "views", "revenue", "score", "hook", "url"}],
     "history": [{"time", "mode", "videos", "added", "strengthened", "weakened", "retired"}]}

A rule found again gets stronger; a rule not found (or reversed) gets weaker and is retired below
`retire_below` once it has been checked twice. The same knowledge is written to the vault as
Viral Research/Performance/My winners.md so the owner can read it too.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .data import RUNTIME

KB = RUNTIME / "knowledge.json"
VAULT = Path(os.environ.get("AGENTWHIP_LINKS_VAULT") or r"C:\Hellspace\Viral Research")


def load() -> dict:
    try:
        return json.loads(KB.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"rules": {}, "winners": [], "history": [], "cycles": 0}


def _save(kb: dict) -> None:
    KB.parent.mkdir(parents=True, exist_ok=True)
    tmp = KB.with_suffix(".tmp")
    tmp.write_text(json.dumps(kb, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(KB)


def update(mode: str, ranked: list[dict], findings: list[dict], cfg: dict) -> dict:
    kb = load()
    lr, floor = cfg.get("learn_rate", 0.4), cfg.get("retire_below", 0.2)
    found = {f["id"]: f for f in findings}
    change = {"added": 0, "strengthened": 0, "weakened": 0, "retired": 0}
    if ranked and kb.get("mode") and kb["mode"] != mode:          # views -> revenue: what earns now counts more
        for r in kb["rules"].values():
            r["strength"] = round(r["strength"] * 0.5, 3)
    for rid, f in found.items():
        r = kb["rules"].get(rid)
        if not r:
            kb["rules"][rid] = dict(f, seen=1, missed=0, status="active", since=time.strftime("%Y-%m-%d"), mode=mode)
            change["added"] += 1
            continue
        flipped = r.get("kind") != f["kind"]
        r["strength"] = round((1 - lr) * r["strength"] + lr * (0 if flipped else f["strength"]), 3)
        r.update(text=f["text"] if not flipped else r["text"], seen=r.get("seen", 0) + 1, mode=mode)
        if "target" in f:
            r["target"] = f["target"]
        change["weakened" if flipped else "strengthened"] += 1
        if r["status"] == "retired" and not flipped:
            r["status"] = "active"
    if ranked:                                                   # only real new data can weaken a rule
        for rid, r in kb["rules"].items():
            if rid in found or r["status"] == "retired":
                continue
            r["strength"] = round((1 - lr) * r["strength"], 3)
            r["missed"] = r.get("missed", 0) + 1
            change["weakened"] += 1
    for r in kb["rules"].values():
        if r["status"] == "active" and r["strength"] < floor and r.get("seen", 0) + r.get("missed", 0) >= 2:
            r["status"] = "retired"
            change["retired"] += 1
    winners = [r for r in ranked if r.get("winner")]
    kb.update(updated=time.strftime("%Y-%m-%d %H:%M"), mode=mode, videos=len(ranked), cycles=kb.get("cycles", 0) + 1,
              winners=[{"title": w["title"], "platform": w["platform"], "views": w.get("views"), "revenue": w.get("revenue"),
                        "score": w["score"], "url": w.get("url", ""), "folder": w.get("folder"),
                        "hook": (w["story"]["lines"][0].get("text") if w.get("story") and w["story"].get("lines")
                                 and isinstance(w["story"]["lines"][0], dict) else None)} for w in winners[:8]])
    kb["history"] = (kb.get("history", []) + [dict(change, time=kb["updated"], mode=mode, videos=len(ranked))])[-50:]
    _save(kb)
    write_note(kb)
    return change


def active_rules(kb: dict | None = None) -> list[dict]:
    kb = kb or load()
    return sorted((r for r in kb.get("rules", {}).values() if r["status"] == "active"), key=lambda r: r["strength"], reverse=True)


def brief(kb: dict | None = None, limit: int = 12) -> str:
    """The part of every writer's prompt that carries what the swarm has learned."""
    kb = kb or load()
    rules = active_rules(kb)[:limit]
    if not kb.get("winners") and not rules:
        return "(No performance data on the owner's own videos yet: nothing learned so far.)"
    what = "revenue and revenue per 1,000 views" if kb.get("mode") == "revenue" else "views and watch time (no revenue data yet)"
    out = [f"Learned from {kb.get('videos', 0)} of the owner's posted videos, ranked by {what}; updated {kb.get('updated', '?')}."]
    if kb.get("winners"):
        out.append("TOP VIDEOS (make more like these):")
        for w in kb["winners"]:
            money = f", revenue {w['revenue']}" if w.get("revenue") else ""
            out.append(f"- {w['title']} ({w['platform']}, {w.get('views')} views{money})" + (f" | hook: {w['hook']}" if w.get("hook") else ""))
    if rules:
        out.append("WHAT WORKS (strongest first; follow these):")
        out += [f"- {r['text']} [strength {r['strength']:.2f}]" for r in rules]
    retired = [r for r in kb.get("rules", {}).values() if r["status"] == "retired"]
    if retired:
        out.append("STOPPED WORKING (don't rely on these any more): " + "; ".join(r["text"].split(" (")[0] for r in retired[:6]))
    return "\n".join(out)


def write_note(kb: dict) -> None:
    folder = VAULT / "Performance"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "My winners.md").write_text(
            "---\ntitle: \"My winners\"\ntype: swarm-knowledge\ntags: [viral-research, swarm]\n"
            f"updated: {kb.get('updated', '')}\nmode: {kb.get('mode', '')}\n---\n# My winners\n\n"
            "_Written by the revenue swarm from your own posted videos (Metricool numbers). Every writing agent reads this._\n\n"
            + brief(kb, limit=30).replace("\n", "\n\n", 1) + "\n", encoding="utf-8")
    except OSError:
        pass
