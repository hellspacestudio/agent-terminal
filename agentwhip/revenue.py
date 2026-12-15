"""Revenue per posted Short, as Metricool reports it (YouTube estimated revenue).

The dashboard can't reach Metricool by itself (it is a Claude connector), so Claude fetches the
figures and saves them here with:

    python -m agentwhip.revenue save <file.json>

runtime/revenue.json:
    {"updated": "2026-12-20 09:00", "source": "Metricool (YouTube estimated revenue)", "currency": "USD",
     "from": "2026-11-20", "to": "2026-12-19",
     "videos": [{"youtube_id": "abc123", "title": "...", "url": "...", "revenue": 1.23, "views": 4567}]}

A Short is matched by the YouTube id in its review.json ("youtube_id"), otherwise by its title.
Nothing here is estimated or filled in: a Short with no Metricool row shows "no data yet".
TikTok is not included: Metricool reports no TikTok revenue.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = Path(os.environ.get("AGENTWHIP_REVENUE_STORE") or ROOT / "runtime" / "revenue.json")
POSTED = ("scheduled",)          # review.json statuses that mean "sent out to be posted"


def load() -> dict:
    try:
        return json.loads(STORE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def for_video(review: dict, title: str) -> dict | None:
    """What the card shows. None for videos that were never posted (they show nothing)."""
    if review.get("status") not in POSTED and not review.get("youtube_id"):
        return None
    data = load()
    if not data:
        return {"state": "waiting", "text": "No revenue data yet: Metricool figures haven't been fetched."}
    rows = data.get("videos") or []
    yid = review.get("youtube_id")
    row = next((r for r in rows if yid and r.get("youtube_id") == yid), None) or \
        next((r for r in rows if title and _norm(r.get("title", "")) == _norm(title)), None)
    period = f"{data.get('from', '?')} to {data.get('to', '?')}"
    if not row or row.get("revenue") is None:
        return {"state": "no_data", "text": f"No revenue reported for this video yet (Metricool, {period}).",
                "updated": data.get("updated", "")}
    return {"state": "ok", "amount": float(row["revenue"]), "currency": data.get("currency", "USD"),
            "views": row.get("views"), "from": data.get("from", ""), "to": data.get("to", ""),
            "updated": data.get("updated", ""), "source": data.get("source", "Metricool"), "url": row.get("url", "")}


def save(data: dict) -> None:
    if not isinstance(data.get("videos"), list):
        raise ValueError("'videos' must be a list")
    for r in data["videos"]:
        if r.get("revenue") is not None:
            r["revenue"] = round(float(r["revenue"]), 4)
    data.setdefault("updated", time.strftime("%Y-%m-%d %H:%M"))
    data.setdefault("source", "Metricool (YouTube estimated revenue)")
    STORE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STORE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STORE)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "save":
        save(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig")))
        print(f"saved {STORE}")
    else:
        print(json.dumps(load(), indent=1) or "(no revenue data yet)")
