"""Platforms: the social sites your agents read through Agent Reach, their status, and sign-in.

The review page's "Platforms" section uses this. Agent Reach only READS (search, read, profiles,
subtitles); it never posts. Sign-in always happens on the platform's own login page, in Agent
Reach's own Chrome window (ordinary Chrome, profile in ~/.agent-reach/browser/profile, cookies
encrypted by Windows for your account). Nothing here sees, asks for or stores a password.

    python -m agentwhip.platforms status          # every platform and its state
    python -m agentwhip.platforms check reddit    # live test (YouTube goes through the Auditor)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

EXE = Path(os.environ.get("AGENT_REACH_EXE") or Path(os.environ.get("USERPROFILE", "")) / ".local" / "bin" / "agent-reach.exe")

# The platforms the owner chose ("social only"), in the order the page shows them.
PLATFORMS = {
    "youtube":     ("YouTube", "search, video details, subtitles"),
    "twitter":     ("Twitter / X", "search, profiles, recent posts, threads"),
    "reddit":      ("Reddit", "search, posts with comments, subreddits"),
    "instagram":   ("Instagram", "search, profiles, a user's posts"),
    "facebook":    ("Facebook", "search, pages and profiles"),
    "bilibili":    ("Bilibili", "search, videos, subtitles, trending"),
    "xiaohongshu": ("Xiaohongshu", "search, notes, comments"),
    "github":      ("GitHub", "search and read repositories"),
    "web":         ("Web", "search and read any page"),
}
LABEL = {"ready": "Connected", "search_ready": "Connected", "unverified": "Installed, not tested yet",
         "not_added": "Not connected", "needs_setup": "Setup incomplete", "needs_login": "Needs sign-in",
         "cooldown": "Rate-limited for now", "needs_user_action": "Platform wants a check",
         "broken": "Not working"}

_lock = threading.Lock()
_busy: dict[str, str] = {}             # channel -> what is running now
_last: dict[str, dict] = {}            # channel -> result of the last action
_cache: dict = {"t": 0.0, "data": None}


def run(args: list[str], timeout: float = 600) -> dict:
    if not EXE.exists():
        return {"ok": False, "error": {"code": "NOT_INSTALLED", "message": f"Agent Reach is not installed ({EXE})"}}
    try:
        r = subprocess.run([str(EXE), *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": {"code": "TIMEOUT", "message": f"agent-reach {' '.join(args)} took over {timeout:.0f} s"}}
    text = (r.stdout or "").strip()
    try:
        return json.loads(text[text.find("{"):]) if "{" in text else {"ok": r.returncode == 0, "text": text}
    except ValueError:
        return {"ok": r.returncode == 0, "text": text[-2000:], "stderr": (r.stderr or "")[-1000:]}


def _channels() -> dict:
    data = run(["channels"], timeout=60)
    return {c["name"]: c for c in data.get("channels", [])}


def status(refresh: bool = False) -> list[dict]:
    """Every chosen platform: status from `agent-reach doctor` (no network) plus its sign-in kind."""
    with _lock:
        if not refresh and _cache["data"] and time.time() - _cache["t"] < 20:
            rows = _cache["data"]
        else:
            d0 = run(["doctor"], timeout=60)
            doc = {c["channel"]: c for c in (d0.get("result") or d0).get("channels", [])}
            meta = _channels()
            rows = []
            for name, (title, does) in PLATFORMS.items():
                d, m = doc.get(name, {}), meta.get(name, {})
                login = (m.get("login") or {}).get("via")
                rows.append({"channel": name, "title": title, "does": does, "status": d.get("status", "unknown"),
                             "label": LABEL.get(d.get("status", ""), d.get("status", "unknown")),
                             "connected": d.get("status") in ("ready", "search_ready"),
                             "login": login, "problems": d.get("problems", []), "checked_at": d.get("checked_at", ""),
                             "level": d.get("level", m.get("level", ""))})
            _cache.update(t=time.time(), data=rows)
    return [{**r, "busy": _busy.get(r["channel"], ""), "last": _last.get(r["channel"])} for r in rows]


def _finish(channel: str, what: str, result: dict) -> None:
    err = result.get("error") or {}
    ok = bool(result.get("ok"))
    res = result.get("result") if isinstance(result.get("result"), dict) else {}
    text = (result.get("message") or result.get("next") or res.get("next") or res.get("message")
            or result.get("text") or "")
    if not ok:
        text = f"{err.get('code', 'ERROR')}: {err.get('message', '')} {err.get('hint', '')}".strip()
    _last[channel] = {"what": what, "ok": ok, "text": str(text)[:400], "time": time.strftime("%H:%M:%S")}
    _busy.pop(channel, None)
    _cache["t"] = 0


def _check(channel: str) -> dict:
    if channel != "youtube":
        return run(["check", channel], timeout=300)
    from . import auditor                         # YouTube tests are YouTube requests: paced, and never during a block
    try:
        return auditor.call("public", lambda: _raise_if_blocked(run(["check", "youtube"], timeout=300)),
                            what="Agent Reach check youtube", say=None)
    except (auditor.Paused, auditor.Blocked) as exc:
        return {"ok": False, "error": {"code": "AUDITOR", "message": str(exc)}}


def _raise_if_blocked(result: dict) -> dict:
    code = (result.get("error") or {}).get("code", "")
    if code in ("RATE_LIMITED", "PLATFORM_BLOCKED"):
        raise RuntimeError(f"{code}: {(result.get('error') or {}).get('hint', '')}")
    return result


def start(action: str, channel: str, notify=None) -> str:
    """Run one action in the background: connect | signin | signed_in | signout | test."""
    if channel not in PLATFORMS:
        raise ValueError("not one of your platforms")
    if action not in ("connect", "signin", "signed_in", "signout", "test"):
        raise ValueError("unknown action")
    if _busy.get(channel):
        raise RuntimeError(f"{PLATFORMS[channel][0]} is busy: {_busy[channel]}")
    _busy[channel] = {"connect": "installing and connecting…", "signin": "opening the sign-in window…",
                      "signed_in": "saving the sign-in and testing…", "signout": "signing out…",
                      "test": "testing…"}[action]

    def work():
        try:
            if action == "connect":
                r = run(["add", channel], timeout=900)
                if r.get("ok"):                            # installed: test it straight away
                    test = _check(channel)
                    nxt = (r.get("result") or {}).get("next") if isinstance(r.get("result"), dict) else ""
                    r = {**test, "message": ("Connected and tested. " if test.get("ok") else "Installed; the test said: ")
                         + str(nxt or r.get("next") or "")}
            elif action == "signin":
                r = run(["login", channel], timeout=120)
                if r.get("ok"):
                    r["message"] = (f"The {PLATFORMS[channel][0]} sign-in page is open in the Agent Reach Chrome window. "
                                    f"Sign in there yourself, then press \"I've signed in\".")
            elif action == "signed_in":
                synced = run(["login", channel, "--sync"], timeout=120)       # only some platforms need it
                r = _check(channel)
                if r.get("ok") is not False:
                    r["message"] = "Signed in and tested." + ("" if synced.get("ok") else "")
            elif action == "signout":
                r = run(["logout", channel], timeout=120)
            else:
                r = _check(channel)
        except Exception as exc:
            r = {"ok": False, "error": {"code": type(exc).__name__, "message": str(exc)}}
        _finish(channel, action, r)
        if notify:
            notify(f"{PLATFORMS[channel][0]}: {action} -> {_last[channel]['text'][:160]}")

    threading.Thread(target=work, daemon=True).start()
    return _busy[channel]


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "status":
        for r in status(refresh=True):
            print(f"{r['title']:13} {r['label']:28} sign-in: {r['login'] or 'not needed'}")
        return 0
    if argv[0] == "check" and len(argv) > 1:
        print(json.dumps(_check(argv[1]), ensure_ascii=False)[:2000])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
