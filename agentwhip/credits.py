"""Credit controls: a budget per video, warnings, and a pause switch for every paid tool.

Credits are only spent through Claude's paid connectors (3D AI Studio, ElevenLabs, vidIQ, OpenArt).
A Claude Code hook (PreToolUse, set in ~/.claude/settings.json) runs `credits.py hook` before every
call to those connectors, in every session and scheduled task. It lets free calls through, and for a
paid call it estimates the cost and:
  - blocks it while credit use is PAUSED (the Pause button on the review page, or `credits pause`);
  - blocks it if it would take the current video over its budget for that service;
  - lets it run and records it in credits/ledger.jsonl otherwise, with a warning once the video
    has used `warn_at` (default 80%) of a budget.

    python -m agentwhip.credits status              # usage of every video, and paused or not
    python -m agentwhip.credits use short02         # spends from now on count for short02
    python -m agentwhip.credits use general         # ...or for the general bucket
    python -m agentwhip.credits pause | resume
    python -m agentwhip.credits budget short02 3daistudio 80     # raise one video's budget
    python -m agentwhip.credits add short02 elevenlabs 900 "voice by hand"

Defaults and the warning threshold live in credits.toml in the project folder. Costs are the
connector's published prices where it states them, else the estimates in credits.toml; a call that
is only a price quote (estimate_only, quoteOnly, no confirm_cost) costs nothing.
"""
from __future__ import annotations

import json
import math
import os
import sys
import time
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "credits.toml"
DATA = Path(os.environ.get("AGENTWHIP_CREDITS_DIR") or ROOT / "credits")   # the override is for tests
LEDGER, STATE = DATA / "ledger.jsonl", DATA / "state.json"

SERVERS = {   # connector id in the tool name -> service
    "8d52eef4-07a0-4f0c-9ff9-fe378cf9d276": "3daistudio",
    "c53da372-f2b9-4f31-ad3c-f7562e62f0bc": "elevenlabs",
    "db650332-e723-4b75-9aeb-a730e18f0c42": "vidiq",
    "5d405148-58cf-4b1c-8ae1-9bf900cbcdfe": "openart",
}
UNITS = {"3daistudio": "credits", "elevenlabs": "characters", "vidiq": "credits", "openart": "credits"}
DEFAULTS = {
    "warn_at": 0.8,
    "budget": {"3daistudio": 40, "elevenlabs": 5000, "vidiq": 20, "openart": 20},
    "estimate": {"3daistudio": 10, "elevenlabs": 1000, "vidiq": 10, "openart": 10},
}

# Which tools spend. Everything else on these connectors (lists, reads, stats, balances) is free.
PAID = {
    "3daistudio": ("generate_", "edit_image", "texture_model", "remesh", "low_poly_model", "material_from_image",
                   "remove_background", "unwrap_uvs", "convert_model"),
    "elevenlabs": ("creative_generate_", "creative_edit_image", "creative_design_voice", "creative_transcribe_audio",
                   "creative_run_flow_nodes", "creative_run_app", "creative_execute_sandbox"),
    "vidiq": ("vidiq_generate_video", "vidiq_image_generate", "vidiq_voiceover_generate", "vidiq_audio_generate",
              "vidiq_sound_effect_generate", "vidiq_generate_music", "vidiq_generate_thumbnail", "vidiq_refine_thumbnail",
              "vidiq_edit_media", "vidiq_media_upscale", "vidiq_media_remove", "vidiq_audio_separate_stems",
              "vidiq_generate_clips", "vidiq_motion_graphics", "vidiq_compose", "vidiq_watch_shortform_content",
              "vidiq_video_watch", "vidiq_generate_comment_replies", "vidiq_generate_video_chapters"),
    "openart": ("openart_generate_", "openart_run_audio_tool", "openart_run_video_tool"),
}
KNOWN = {   # tool -> fixed estimate, where the connector documents one
    "vidiq_generate_video": 120, "vidiq_watch_shortform_content": 10, "vidiq_audio_separate_stems": 15,
    "vidiq_edit_media": 1,
}


# ------------------------------------------------------------------ config and state
def config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG.exists():
        raw = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        cfg["warn_at"] = float(raw.get("warn_at", cfg["warn_at"]))
        for k in ("budget", "estimate"):
            cfg[k].update({s: float(v) for s, v in raw.get(k, {}).items()})
        cfg["videos"] = raw.get("videos", {})
    cfg.setdefault("videos", {})
    for name, b in state().get("budgets", {}).items():         # set with `credits budget`
        cfg["videos"].setdefault(name, {}).update(b)
    return cfg


def state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"paused": False, "video": "general", "budgets": {}}


def save_state(data: dict) -> None:
    DATA.mkdir(exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def set_paused(paused: bool, by: str = "you") -> dict:
    s = state()
    s.update(paused=paused, paused_at=time.strftime("%Y-%m-%d %H:%M") if paused else None, paused_by=by if paused else None)
    save_state(s)
    return s


def budget(video: str, service: str, cfg: dict | None = None) -> float:
    cfg = cfg or config()
    return float(cfg["videos"].get(video, {}).get(service, cfg["budget"].get(service, 0)))


def entries() -> list[dict]:
    try:
        return [json.loads(l) for l in LEDGER.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError:
        return []


def record(video: str, service: str, amount: float, tool: str, note: str = "") -> None:
    DATA.mkdir(exist_ok=True)
    with LEDGER.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "video": video, "service": service,
                            "amount": amount, "tool": tool, "note": note}) + "\n")


def usage(video: str, cfg: dict | None = None, log: list[dict] | None = None) -> dict:
    """service -> {used, budget, unit, share, level ok|warn|over} for one video."""
    cfg = cfg or config()
    log = entries() if log is None else log
    out = {}
    for s in UNITS:
        used = sum(e["amount"] for e in log if e["video"] == video and e["service"] == s)
        b = budget(video, s, cfg)
        share = used / b if b > 0 else (1.0 if used else 0.0)
        out[s] = {"used": round(used, 1), "budget": b, "unit": UNITS[s], "share": round(share, 3),
                  "level": "over" if share >= 1 else "warn" if share >= cfg["warn_at"] else "ok"}
    return out


def overview(videos: list[str] | None = None) -> dict:
    cfg, log, s = config(), entries(), state()
    names = sorted(set(videos or []) | {e["video"] for e in log} | {"general"})
    return {"paused": bool(s.get("paused")), "paused_at": s.get("paused_at"), "current": s.get("video", "general"),
            "warn_at": cfg["warn_at"], "videos": {n: usage(n, cfg, log) for n in names},
            "recent": log[-8:][::-1]}


# ------------------------------------------------------------------ the hook
def classify(tool_name: str, args: dict) -> tuple[str | None, float]:
    """(service, estimated cost) for a tool call; service None or cost 0 means it spends nothing."""
    parts = tool_name.split("__")
    if len(parts) < 3 or parts[0] != "mcp" or parts[1] not in SERVERS:
        return None, 0
    service, tool = SERVERS[parts[1]], parts[2]
    if not tool.startswith(PAID[service]):
        return service, 0
    if args.get("estimate_only") or args.get("quoteOnly"):
        return service, 0
    if service == "3daistudio" and not args.get("confirm_cost"):
        return service, 0                                   # without confirm_cost the server only quotes
    n = int(args.get("num_outputs") or args.get("generations_count") or 1)
    if service == "3daistudio" and tool == "generate_sound_effect":
        return service, math.ceil(float(args.get("duration_seconds") or 5) / 2) * n
    if service == "elevenlabs" and tool == "creative_generate_speech":
        n = int(args.get("generations_count") or 2)          # the connector's default is 2 takes
        return service, len(str(args.get("prompt", ""))) * n
    if tool in KNOWN:
        return service, KNOWN[tool] * n
    return service, config()["estimate"].get(service, 10) * n


def decide(tool_name: str, args: dict) -> tuple[str, str]:
    """('free'|'allow'|'warn'|'deny', message)."""
    service, cost = classify(tool_name, args)
    if not service or cost <= 0:
        return "free", ""
    s, cfg = state(), config()
    video = s.get("video") or "general"
    tool = tool_name.split("__")[-1]
    unit = UNITS[service]
    if s.get("paused"):
        return "deny", (f"Credit use is PAUSED (since {s.get('paused_at') or 'earlier'}). {tool} would spend about "
                        f"{cost:g} {service} {unit}. Nothing may spend credits until the owner presses Resume on the "
                        f"review page or runs: python -m agentwhip.credits resume. Do not try another paid tool instead.")
    u = usage(video, cfg)[service]
    if u["used"] + cost > u["budget"]:
        return "deny", (f"Credit budget reached for '{video}': {service} has used {u['used']:g} of {u['budget']:g} {unit}, "
                        f"and {tool} would add about {cost:g}. Stop credit-using steps for this video and ask the owner "
                        f"to raise its budget (python -m agentwhip.credits budget {video} {service} <amount>).")
    record(video, service, cost, tool, "estimate before the call")
    after = (u["used"] + cost) / u["budget"] if u["budget"] else 1
    if after >= cfg["warn_at"]:
        return "warn", (f"Credit warning for '{video}': {service} is at {u['used'] + cost:g} of {u['budget']:g} {unit} "
                        f"({after:.0%}) after this call.")
    return "allow", ""


def hook() -> int:
    raw = sys.stdin.buffer.read().decode("utf-8", "replace")
    try:
        event = json.loads(raw)
        verdict, msg = decide(event.get("tool_name", ""), event.get("tool_input") or {})
    except Exception as exc:                                   # never fail open on a paid call
        name = ""
        try:
            name = json.loads(raw).get("tool_name", "")
        except Exception:
            pass
        service, cost = classify(name, {}) if name else (None, 0)
        if not service:
            return 0
        verdict, msg = "deny", f"The credit check failed ({type(exc).__name__}: {exc}), so this paid call was blocked."
    if verdict == "deny":
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                                 "permissionDecisionReason": msg}}))
    elif verdict == "warn":
        print(json.dumps({"systemMessage": msg}))
    return 0


# ------------------------------------------------------------------ command line
def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("status", [])
    if cmd == "hook":
        return hook()
    if cmd in ("pause", "resume"):
        set_paused(cmd == "pause", by="command line")
        print("Credit use PAUSED: every paid tool call is blocked until you resume." if cmd == "pause"
              else "Credit use resumed.")
        return 0
    if cmd == "use" and rest:
        s = state()
        s["video"] = rest[0]
        save_state(s)
        print(f"credits now count for '{rest[0]}'")
        return 0
    if cmd == "budget" and len(rest) == 3 and rest[1] in UNITS:
        s = state()
        s.setdefault("budgets", {}).setdefault(rest[0], {})[rest[1]] = float(rest[2])
        save_state(s)
        print(f"{rest[0]}: {rest[1]} budget is now {float(rest[2]):g} {UNITS[rest[1]]}")
        return 0
    if cmd == "add" and len(rest) >= 3 and rest[1] in UNITS:
        record(rest[0], rest[1], float(rest[2]), "by hand", " ".join(rest[3:]))
        print("recorded")
        return 0
    if cmd == "check" and rest:            # exit 0 if the current video may spend, 1 if paused or out of budget
        s = state()
        if s.get("paused"):
            print("paused")
            return 1
        over = [k for k, v in usage(s.get("video", "general")).items() if v["level"] == "over"]
        if rest[0] in over:
            print(f"over budget: {rest[0]}")
            return 1
        print("ok")
        return 0
    if cmd == "status":
        o = overview()
        if "--json" in rest:
            print(json.dumps(o, indent=1))
            return 0
        print(f"Credit use: {'PAUSED since ' + str(o['paused_at']) if o['paused'] else 'on'}   "
              f"current video: {o['current']}   warn at {o['warn_at']:.0%}")
        for name, u in o["videos"].items():
            cells = [f"{s} {v['used']:g}/{v['budget']:g}" + {"warn": " (!)", "over": " (FULL)"}.get(v["level"], "")
                     for s, v in u.items()]
            print(f"  {name:10} " + "   ".join(cells))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
