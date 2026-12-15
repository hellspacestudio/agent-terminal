"""Decide whether an agent's output matches its task.

Default: keyword / regex matching. A line is "on-task" when it contains one of
the task's keywords or matches expect_regex. The score is the fraction of the
recent lines that are on-task (0..1).

Optional: an external judge command (for example a script that asks an LLM).
It receives JSON on stdin: {"task": ..., "keywords": [...], "output": [...]}
and must print a number between 0 and 1. It runs in a background thread; its
latest answer replaces the keyword score.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading

from .config import JudgeConfig, TaskSpec

_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "into", "onto", "over",
    "then", "them", "their", "have", "will", "your", "about", "write", "make",
    "create", "using", "each", "every", "some", "when", "what", "which",
}


def keywords_for(task: TaskSpec) -> list[str]:
    if task.keywords:
        return [k.lower() for k in task.keywords]
    words = re.findall(r"[A-Za-z][A-Za-z0-9_-]{3,}", task.title.lower())
    return [w for w in dict.fromkeys(words) if w not in _STOP]


def keyword_score(task: TaskSpec, lines: list[str]) -> float:
    if not lines:
        return 1.0
    kws = keywords_for(task)
    expect = re.compile(task.expect_regex, re.I) if task.expect_regex else None
    if not kws and not expect:
        return 1.0  # nothing to compare against
    hits = 0
    for line in lines:
        low = line.lower()
        if any(k in low for k in kws) or (expect and expect.search(line)):
            hits += 1
    return hits / len(lines)


class Judge:
    def __init__(self, cfg: JudgeConfig):
        self.cfg = cfg
        self._lock = threading.Lock()
        self._results: dict[tuple, float] = {}   # (agent, generation, title) -> score
        self._pending: set[tuple] = set()
        self._last_request: dict[tuple, float] = {}
        self.last_error = ""

    def score(self, key: tuple, task: TaskSpec, lines: list[str], now: float) -> tuple[float, str]:
        """Return (score, source) where source is 'keywords' or 'judge'."""
        if self.cfg.command:
            self._maybe_request(key, task, lines, now)
            with self._lock:
                if key in self._results:
                    return self._results[key], "judge"
        return keyword_score(task, lines), "keywords"

    def _maybe_request(self, key, task, lines, now):
        with self._lock:
            if key in self._pending:
                return
            if now - self._last_request.get(key, -1e9) < self.cfg.interval_seconds:
                return
            self._pending.add(key)
            self._last_request[key] = now
        payload = json.dumps(
            {"task": task.title, "keywords": keywords_for(task), "output": list(lines)}
        )
        threading.Thread(target=self._run, args=(key, payload), daemon=True).start()

    def _run(self, key, payload):
        try:
            cmd = self.cfg.command
            out = subprocess.run(
                cmd, input=payload, capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=self.cfg.timeout_seconds,
                shell=isinstance(cmd, str),
            ).stdout
            nums = re.findall(r"\d*\.?\d+", out)
            if nums:
                with self._lock:
                    self._results[key] = max(0.0, min(1.0, float(nums[-1])))
            else:
                self.last_error = "judge printed no number"
        except Exception as exc:  # a broken judge must never take the dashboard down
            self.last_error = str(exc)
        finally:
            with self._lock:
                self._pending.discard(key)
