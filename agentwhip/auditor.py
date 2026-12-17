"""The Auditor: one gate for every YouTube request, plus flow-health checks for the agents.

Every YouTube request any agent makes goes through `auditor.call(lane, fn)`:

    public    YouTube pages, caption pages, oEmbed, RSS feeds and Agent Reach / yt-dlp: all of them
              come from this PC, so they share ONE lane and one pause.
    official  the YouTube Data API v3 (needs YOUTUBE_API_KEY), counted in quota units.

What the gate does
  * Rate: at most `per_hour` public requests an hour, spaced by at least `min_gap_seconds` plus a
    random spread (so several agents never fire in a burst). The official lane stays under
    `use_share` of its daily quota.
  * Risk: a 429, a 403, "IpBlocked"/"RequestBlocked", an Agent Reach RATE_LIMITED, or a CAPTCHA /
    "confirm you're not a bot" page pauses that lane. The pause starts at `backoff_start_minutes`
    and doubles with each new block (up to `backoff_max_hours`); a wait YouTube itself names is
    honoured if longer. A failure spike (`spike_failures` of the last 10 calls) doubles the spacing.
  * Recovery: timeouts, dropped connections and 5xx answers are retried with exponential backoff
    (`retries` times). Blocks are never retried and never routed around: the whole public lane
    waits. The only fallback is the official API, where the caller has one.
  * Reporting: every decision is written to logs/auditor.md and shown in the dashboard (AUDIT).

Settings live in auditor.toml. State is shared by every process in runtime/auditor.json.

    python -m agentwhip.auditor status          # lanes, pauses, usage
    python -m agentwhip.auditor resume public   # end a pause early (your call)
"""
from __future__ import annotations

import json
import os
import random
import re
import sys
import time
import tomllib
import urllib.request
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = Path(os.environ.get("AGENTWHIP_AUDITOR_CONFIG") or ROOT / "auditor.toml")   # the override is for tests
DIR = Path(os.environ.get("AGENTWHIP_AUDITOR_DIR") or ROOT)          # the override is for tests
STATE, LOCK, LOG = DIR / "runtime" / "auditor.json", DIR / "runtime" / "auditor.lock", DIR / "logs" / "auditor.md"
LANES = ("public", "official")

DEFAULTS = {
    "public": {"per_hour": 40, "min_gap_seconds": 20, "spread_seconds": 25, "max_wait_minutes": 15},
    "official": {"daily_units": 10000, "use_share": 0.8, "min_gap_seconds": 1, "spread_seconds": 1, "max_wait_minutes": 5},
    "risk": {"backoff_start_minutes": 30, "backoff_max_hours": 24, "calm_after_hours": 6, "spike_failures": 5},
    "recovery": {"retries": 3, "retry_base_seconds": 5},
    "flow": {"silent_warn_minutes": 15, "silent_stop_minutes": 45, "repeat_fail_hold": 3,
             "queue_warn_minutes": 60, "long_roles": ["video", "animation"], "long_silent_stop_minutes": 120},
}

BLOCK_RE = re.compile(r"\b(429|403)\b|too many requests|ipblocked|requestblocked|rate.?limit|captcha|"
                      r"confirm you.?re not a bot|unusual traffic|sign in to confirm|quotaexceeded|quota exceeded", re.I)
TRANSIENT_RE = re.compile(r"timed? ?out|timeout|temporar|connection (reset|aborted|refused)|remote end closed|"
                          r"\b5\d\d\b|bad gateway|service unavailable|urlopen error|name resolution", re.I)
WAIT_RE = re.compile(r"wait (\d+) seconds", re.I)


class Paused(RuntimeError):
    """The lane is paused or full; the caller should stop for now (not retry)."""


class Blocked(RuntimeError):
    """YouTube answered with a block signal; the lane is now paused."""


# ------------------------------------------------------------------ config, state, log
def config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    if CONFIG.exists():
        for k, v in tomllib.loads(CONFIG.read_text(encoding="utf-8")).items():
            if isinstance(v, dict) and k in cfg:
                cfg[k].update(v)
    return cfg


@contextmanager
def locked():
    """A lock shared by every process: the state file is read and written inside it."""
    LOCK.parent.mkdir(parents=True, exist_ok=True)
    start = time.time()
    while True:
        try:
            fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                if time.time() - LOCK.stat().st_mtime > 30:           # a crashed holder: take the lock over
                    LOCK.unlink(missing_ok=True)
                    continue
            except OSError:
                pass
            if time.time() - start > 60:
                raise RuntimeError("Auditor lock is stuck; delete runtime/auditor.lock if no agent is running")
            time.sleep(0.05 + random.random() * 0.05)
    try:
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        yield
    finally:
        LOCK.unlink(missing_ok=True)


def _blank() -> dict:
    return {lane: {"next_at": 0, "paused_until": 0, "pause_reason": "", "blocks": 0, "last_block": 0,
                   "recent": [], "stamps": [], "slow_until": 0} for lane in LANES} | \
           {"official_units": {"day": "", "used": 0}, "events": []}


def load() -> dict:
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
        base = _blank()
        for k, v in base.items():
            data.setdefault(k, v)
            if isinstance(v, dict):
                for kk, vv in v.items():
                    data[k].setdefault(kk, vv)
        return data
    except (OSError, ValueError):
        return _blank()


def save(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    state["events"] = state["events"][-200:]
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def note(state: dict, kind: str, text: str) -> None:
    """Record one decision: in the state (the dashboard shows it) and in logs/auditor.md."""
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    state["events"].append({"t": time.time(), "time": stamp, "kind": kind, "text": text})
    LOG.parent.mkdir(parents=True, exist_ok=True)
    new = not LOG.exists()
    with LOG.open("a", encoding="utf-8") as f:
        if new:
            f.write("# Auditor log\n\nEvery change the Auditor made, and why. Newest at the bottom.\n\n")
        f.write(f"- {stamp} **{kind}** {text}\n")


def classify(err: BaseException | str) -> str:
    """'block', 'transient' or 'fail' (a normal miss, e.g. a video without captions)."""
    text = f"{type(err).__name__}: {err}" if isinstance(err, BaseException) else str(err)
    code = getattr(err, "code", None) or getattr(getattr(err, "response", None), "status_code", None)
    if code in (429, 403) or BLOCK_RE.search(text):
        return "block"
    if isinstance(code, int) and 500 <= code < 600:
        return "transient"
    if isinstance(err, (TimeoutError, ConnectionError)) or TRANSIENT_RE.search(text):
        return "transient"
    return "fail"


def _today_pt() -> str:
    """The official quota resets at midnight Pacific time."""
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600))


# ------------------------------------------------------------------ the gate
def _reserve(lane: str, units: int, what: str) -> float:
    """Take the next slot in the lane, or raise Paused. Returns the time to start at."""
    cfg = config()
    c = cfg[lane]
    with locked():
        s = load()
        L = s[lane]
        now = time.time()
        if L["paused_until"] > now:
            raise Paused(f"{lane} lane paused until {time.strftime('%H:%M', time.localtime(L['paused_until']))}: {L['pause_reason']}")
        if L["paused_until"]:                                      # a pause just ran out
            L["paused_until"], L["pause_reason"] = 0, ""
            note(s, "RESUME", f"{lane} lane: the pause ended, requests start again slowly")
        if L["blocks"] and now - L["last_block"] > cfg["risk"]["calm_after_hours"] * 3600:
            L["blocks"] = 0
            note(s, "CALM", f"{lane} lane: {cfg['risk']['calm_after_hours']} h without a block, backoff reset")
        if lane == "official":
            q = s["official_units"]
            if q["day"] != _today_pt():
                q.update(day=_today_pt(), used=0)
            cap = c["daily_units"] * c["use_share"]
            if q["used"] + units > cap:
                note(s, "HOLD", f"official API: {q['used']}+{units} units would pass {cap:g} of the daily quota; waiting for the reset")
                save(s)
                raise Paused(f"official API quota share used ({q['used']:g} of {cap:g} units today)")
            q["used"] += units
        else:
            L["stamps"] = [t for t in L["stamps"] if now - t < 3600]
            if len(L["stamps"]) >= c["per_hour"]:
                wait = 3600 - (now - L["stamps"][0])
                if wait > c["max_wait_minutes"] * 60:
                    save(s)
                    raise Paused(f"public lane full: {c['per_hour']} requests in the last hour; next slot in {wait / 60:.0f} min")
                L["next_at"] = max(L["next_at"], L["stamps"][0] + 3600)
        gap = c["min_gap_seconds"] + random.uniform(0, c["spread_seconds"])
        if L["slow_until"] > now:
            gap *= 2
        start = max(now, L["next_at"])
        if start - now > c["max_wait_minutes"] * 60:
            save(s)
            raise Paused(f"{lane} lane busy: next free slot in {(start - now) / 60:.0f} min")
        L["next_at"] = start + gap
        L["stamps"].append(start)
        save(s)
    return start


def _outcome(lane: str, kind: str, what: str, err: str = "") -> None:
    cfg = config()
    with locked():
        s = load()
        L = s[lane]
        now = time.time()
        L["recent"] = (L["recent"] + [kind])[-10:]
        if kind == "block":
            L["blocks"] += 1
            L["last_block"] = now
            minutes = min(cfg["risk"]["backoff_start_minutes"] * 2 ** (L["blocks"] - 1), cfg["risk"]["backoff_max_hours"] * 60)
            named = WAIT_RE.search(err)
            if named:
                minutes = max(minutes, int(named.group(1)) / 60 + 1)
            L["paused_until"] = now + minutes * 60
            L["pause_reason"] = f"{what}: {err[:160]}"
            note(s, "PAUSE", f"{lane} lane paused {minutes:.0f} min (block #{L['blocks']} in a row; next one doubles it). "
                             f"Signal from {what}: {err[:200]}")
        bad = L["recent"].count("transient") + L["recent"].count("block")
        if bad >= cfg["risk"]["spike_failures"] and L["slow_until"] < now:
            L["slow_until"] = now + 3600
            note(s, "SLOW", f"{lane} lane: {bad} of the last {len(L['recent'])} requests failed; spacing doubled for 1 h")
        save(s)


def _short(exc: BaseException) -> str:
    """First 120 characters, plus any trailing [diagnosis] (e.g. which certificate a host served)."""
    text = str(exc)
    head = text[:120]
    i = text.rfind(" [")
    if i > 120 and text.rstrip(">").endswith("]"):
        head += " …" + text[i:]
    return head


def call(lane: str, fn, *args, what: str = "request", units: int = 1, say=print, **kw):
    """Run one YouTube request through the gate. Retries only transient errors; a block pauses the lane
    and raises Blocked; a paused or full lane raises Paused. Other errors are returned to the caller."""
    if lane not in LANES:
        raise ValueError(f"unknown lane {lane!r}")
    cfg = config()
    tries = cfg["recovery"]["retries"]
    for attempt in range(tries + 1):
        start = _reserve(lane, units, what)
        wait = start - time.time()
        if wait > 5 and say:
            say(f"[auditor] {what}: waiting {wait:.0f} s for the next {lane} slot")
        if wait > 0:
            time.sleep(wait)
        try:
            result = fn(*args, **kw)
        except Exception as exc:
            kind = classify(exc)
            _outcome(lane, kind, what, f"{type(exc).__name__}: {exc}")
            if kind == "block":
                raise Blocked(f"{what}: {type(exc).__name__}: {exc}") from exc
            if kind == "transient" and attempt < tries:
                pause = cfg["recovery"]["retry_base_seconds"] * 2 ** attempt * random.uniform(1, 1.5)
                with locked():
                    s = load()
                    note(s, "RETRY", f"{what}: {type(exc).__name__}: {_short(exc)}. Try {attempt + 2} of {tries + 1} in {pause:.0f} s")
                    save(s)
                if say:
                    say(f"[auditor] {what}: {type(exc).__name__}; retry {attempt + 2}/{tries + 1} in {pause:.0f} s")
                time.sleep(pause)
                continue
            raise
        _outcome(lane, "ok", what)
        return result


def block_signal(text: str, lane: str = "public", what: str = "request") -> None:
    """For tools that report a block in their output instead of raising (e.g. Agent Reach's JSON)."""
    _outcome(lane, "block", what, text)
    raise Blocked(f"{what}: {text}")


CHECK_RE = re.compile(r"captcha|not a bot|unusual traffic|sign in to confirm", re.I)
PROBE_URL = "https://www.youtube.com/oembed?format=json&url=https%3A%2F%2Fwww.youtube.com%2Fwatch%3Fv%3DjNQXAC9IVRw"


def what_happened(reason: str) -> dict:
    """Plain words for the review page: what YouTube asked for and what the owner can do."""
    if CHECK_RE.search(reason):
        return {"kind": "verification",
                "title": "YouTube asked for a human check (CAPTCHA / \"confirm you're not a bot\")",
                "steps": ["Open YouTube in your own browser on this PC and play any video.",
                          "If YouTube shows a check there, complete it yourself.",
                          "Press \"I've checked, try again\". The Auditor makes ONE test request.",
                          "If YouTube still refuses this PC's tools, it waits longer by itself; nothing else to do."],
                "note": "A check you pass in the browser does not always unblock the tools: YouTube often blocks "
                        "this PC's address for a while. The Auditor never solves checks for you."}
    return {"kind": "rate", "title": "YouTube is limiting requests from this PC (429 / 403 / rate limit)",
            "steps": ["Nothing to complete: this is a timed limit, not a check.",
                      "Wait for the pause to end (shown above); requests restart slowly by themselves.",
                      "Or press \"I've checked, try again\" to make ONE test request now."],
            "note": "Pressing it too often makes the next pause longer."}


def resume_with_probe(lane: str = "public") -> tuple[bool, str]:
    """The owner says 'try again': lift the pause and make one test request. Blocked again -> a longer pause."""
    with locked():
        s = load()
        L = s[lane]
        was = L["pause_reason"]
        L["paused_until"], L["next_at"] = 0, 0
        note(s, "PROBE", f"{lane} lane: the owner pressed 'try again' after: {was[:160] or 'no pause'}; one test request")
        save(s)

    def probe():
        req = urllib.request.Request(PROBE_URL, headers={"User-Agent": "agentwhip-auditor"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status
    try:
        call(lane, probe, what="test request after 'try again'", say=None) if lane == "public" else None
    except Blocked as exc:
        return False, f"Still blocked, so the lane is paused again (longer this time): {exc}"
    except Paused as exc:
        return False, str(exc)
    except Exception as exc:
        return False, f"The test request failed for another reason ({type(exc).__name__}: {exc}); the lane stays open"
    with locked():
        s = load()
        s[lane]["blocks"] = max(0, s[lane]["blocks"] - 1)
        note(s, "RESUME", f"{lane} lane: test request worked, agents continue (slowly)")
        save(s)
    return True, "YouTube answered normally: the agents continue."


def status() -> dict:
    s, cfg, now = load(), config(), time.time()
    out = {}
    for lane in LANES:
        L = s[lane]
        out[lane] = {"paused": L["paused_until"] > now,
                     "paused_until": time.strftime("%H:%M", time.localtime(L["paused_until"])) if L["paused_until"] > now else "",
                     "reason": L["pause_reason"] if L["paused_until"] > now else "",
                     "blocks_in_a_row": L["blocks"], "slowed": L["slow_until"] > now,
                     "last_hour": len([t for t in L["stamps"] if now - t < 3600]),
                     "recent": "".join({"ok": ".", "transient": "t", "block": "B", "fail": "f"}.get(k, "?") for k in L["recent"]),
                     "help": what_happened(L["pause_reason"]) if L["paused_until"] > now else None}
    out["public"]["per_hour"] = cfg["public"]["per_hour"]
    q = s["official_units"]
    out["official"]["units_today"] = q["used"] if q["day"] == _today_pt() else 0
    out["official"]["unit_cap"] = cfg["official"]["daily_units"] * cfg["official"]["use_share"]
    return out


# ------------------------------------------------------------------ flow health (inside the dashboard)
def _dur(minutes: float) -> str:
    return f"{minutes * 60:.0f} s" if minutes < 1 else f"{minutes:.0f} min"


class AuditorAgent:
    """Runs on the dashboard's tick: shows gate decisions, watches stalls, queues and repeat failures."""

    def __init__(self, manager, inbox_dir: Path | None = None):
        self.m = manager
        self.inbox = Path(inbox_dir or manager.cfg.base_dir / "inbox")
        self.held = self.inbox / "held"
        self._seen_events = len(load()["events"])
        self._seen_finished = len(manager.finished)
        self.fail_streak: dict[str, int] = {}
        self.warned: dict[str, float] = {}
        self._next = 0.0
        manager.on_tick.append(self.tick)
        manager.log("AUDIT", None, "Auditor on: every YouTube request is paced and checked; decisions go to logs/auditor.md")

    def _log(self, text: str, agent=None) -> None:
        self.m.log("AUDIT", agent, text)
        with locked():
            s = load()
            note(s, "FLOW", text)
            save(s)
        self._seen_events += 1

    def tick(self, now: float) -> None:
        self._failures(config()["flow"])                    # every tick, before the inbox takes new jobs:
        if any(n >= config()["flow"]["repeat_fail_hold"] for n in self.fail_streak.values()):
            self._hold_repeats()                            # a repeat job must be held before it is queued
        if now < self._next:
            return
        self._next = now + 2
        cfg = config()["flow"]
        events = load()["events"]                                  # gate decisions from any process
        if len(events) < self._seen_events:
            self._seen_events = 0
        for e in events[self._seen_events:]:
            if e["kind"] != "FLOW":
                self.m.log("AUDIT", None, f"{e['kind']}: {e['text'][:220]}")
        self._seen_events = len(events)
        self._stalls(cfg, now)

    @staticmethod
    def _key(title: str) -> str:
        return re.sub(r"\d{6,}|\s+", " ", title.lower()).strip()

    def _failures(self, cfg: dict) -> None:
        for spec, ok, agent in self.m.finished[self._seen_finished:]:
            key = self._key(spec.title)
            self.fail_streak[key] = 0 if ok else self.fail_streak.get(key, 0) + 1
            if self.fail_streak[key] == cfg["repeat_fail_hold"]:
                self._log(f"'{spec.title}' failed {cfg['repeat_fail_hold']} times in a row: new jobs with this title are held in "
                          f"inbox/held until the cause is fixed (move the file back to inbox/ to run it)", agent)
        self._seen_finished = len(self.m.finished)

    def _hold_repeats(self) -> None:
        limit = config()["flow"]["repeat_fail_hold"]
        for path in self.inbox.glob("*.json"):
            try:
                title = str(json.loads(path.read_text(encoding="utf-8-sig")).get("title", ""))
            except (OSError, ValueError):
                continue                                           # the inbox reports bad files itself
            if self.fail_streak.get(self._key(title), 0) >= limit:
                self.held.mkdir(exist_ok=True)
                path.replace(self.held / path.name)
                why = (f"held by the Auditor: '{title}' already failed {limit} times in a row. Fix the cause or change "
                       f"the approach, then move inbox/held/{path.name} back to inbox/ to run it")
                outbox = self.inbox.parent / "outbox"                # the sender waits for this answer
                outbox.mkdir(exist_ok=True)
                tmp = outbox / f"{path.stem}.json.tmp"
                tmp.write_text(json.dumps({"id": path.stem, "ok": False, "exit_code": None, "why": why,
                                           "finished": time.strftime("%Y-%m-%d %H:%M:%S")}), encoding="utf-8")
                tmp.replace(outbox / f"{path.stem}.json")
                self._log(f"held job {path.stem} '{title}': it already failed {limit} times in a row unchanged")

    def _stalls(self, cfg: dict, now: float) -> None:
        for a in list(self.m.agents):
            if not getattr(a, "task", None):
                continue
            silent = (now - a.last_output_at) / 60 if a.last_output_at else 0
            long = a.spec.role in cfg["long_roles"]
            stop = cfg["long_silent_stop_minutes"] if long else cfg["silent_stop_minutes"]
            key = f"{a.spec.name}:{a.generation}:{id(a.task)}"
            if silent >= stop:
                self._log(f"{a.spec.name} printed nothing for {_dur(silent)} on '{a.task.spec.title}': stopped it so the queue "
                          f"keeps moving (limit {stop} min for role '{a.spec.role}')", a)
                self.m.incinerate(a, f"Auditor: silent for {_dur(silent)}", auto=True)
            elif silent >= cfg["silent_warn_minutes"] and now - self.warned.get(key, 0) > 15 * 60:
                self.warned[key] = now
                self._log(f"{a.spec.name} has printed nothing for {_dur(silent)} on '{a.task.spec.title}' (stops at {stop} min)", a)
            queued = len(getattr(a, "queue", []))
            qkey = f"q:{a.spec.name}"
            if queued and a.task and now - getattr(a.task, "started_at", now) > cfg["queue_warn_minutes"] * 60 \
                    and now - self.warned.get(qkey, 0) > 30 * 60:
                self.warned[qkey] = now
                self._log(f"{a.spec.name}: {queued} job(s) waiting behind one that has run over {cfg['queue_warn_minutes']} min", a)


# ------------------------------------------------------------------ command line
def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "status"
    if cmd == "status":
        print(json.dumps(status(), indent=1))
        return 0
    if cmd == "resume" and len(argv) > 1 and argv[1] in LANES:
        with locked():
            s = load()
            s[argv[1]].update(paused_until=0, pause_reason="", blocks=0)
            note(s, "RESUME", f"{argv[1]} lane resumed by hand")
            save(s)
        print(f"{argv[1]} lane resumed")
        return 0
    if cmd == "log":
        print(LOG.read_text(encoding="utf-8")[-4000:] if LOG.exists() else "(no decisions yet)")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
