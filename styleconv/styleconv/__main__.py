"""Command line:  python -m styleconv SOURCE [SOURCE ...] --theme themes/NAME.toml"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent import ClaudeBackend, Limits, MockBackend, MODEL, convert, load_theme, save
from .auditor import AuditSettings, Lessons, audit


def main() -> int:
    ap = argparse.ArgumentParser(prog="styleconv", description="Re-create short videos in a theme you choose.")
    ap.add_argument("sources", nargs="+", type=Path,
                    help="text files, each holding one video's transcript or description")
    ap.add_argument("--theme", required=True, type=Path, help="theme file, for example themes/roblox-dungeon-sao.toml")
    ap.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    ap.add_argument("--mock", action="store_true", help="offline test run with canned answers, no Claude calls")
    ap.add_argument("--model", default=MODEL)
    ap.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--max-shared", type=float, default=Limits.max_shared_phrases,
                    help="highest allowed share of 4-word phrases matching the source (default 0.05)")
    ap.add_argument("--max-run", type=int, default=Limits.max_run,
                    help="longest allowed run of words copied from the source (default 6)")
    ap.add_argument("--retries", type=int, default=Limits.retries, help="rewrites when a check fails (default 1)")
    ap.add_argument("--no-audit", action="store_true", help="skip the auditor (it runs by default)")
    ap.add_argument("--audit-rounds", type=int, default=AuditSettings.rounds,
                    help="times the writer may revise and be re-checked (default 2)")
    args = ap.parse_args()

    theme = load_theme(args.theme)
    backend = MockBackend() if args.mock else ClaudeBackend(args.model, args.effort)
    limits = Limits(args.max_shared, args.max_run, args.retries)
    # Mock runs keep their own memory, so canned lessons never reach the real agents
    memory = args.out / ("mock" if args.mock else "")
    lessons = None if args.no_audit else Lessons(memory / "lessons.json")

    failed = 0
    for src in args.sources:
        text = src.read_text(encoding="utf-8").strip()
        if not text:
            print(f"{src}: empty, skipped")
            continue
        print(f"\n{src.name} -> {theme.name}")
        result = convert(text, theme, backend, limits, lessons=lessons)
        result["source_file"] = src.name
        ok = result["originality"]["passed"]
        why = "FAILED originality check"
        if lessons is not None:
            record = audit(result, text, theme, backend, lessons, AuditSettings(rounds=args.audit_rounds),
                           limits, log_path=memory / "audit_log.jsonl")
            ok = record["verdict"] == "accept"
            why = "REJECTED by the auditor"
            for lesson in record["new_lessons"]:
                print(f"     new lesson -> {lesson}")
        path = save(result, args.out / theme.name / src.stem)
        failed += not ok
        print(f"     {'accepted' if ok else why}: {path}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
