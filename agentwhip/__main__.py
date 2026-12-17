"""Entry point:  python -m agentwhip --demo"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from .config import ConfigError, load_config
from .manager import Manager

ROOT = Path(__file__).resolve().parent.parent


def headless(manager: Manager, seconds: float, fast: bool) -> None:
    """Run without the TUI and print the event log. Used for testing."""
    sim = [0.0]
    if fast:  # simulated clock: only sensible for mock agents
        manager.clock = lambda: sim[0]
    shown = 0
    end = manager.clock() + seconds
    try:
        while manager.clock() < end:
            manager.tick()
            for ev in manager.events[shown:]:
                print(f"{ev.time} {ev.kind:<8} {ev.agent:<11} {ev.message}", flush=True)
            shown = len(manager.events)
            if fast:
                sim[0] += 0.25
            else:
                time.sleep(0.25)
    finally:
        manager.shutdown()
    print(f"-- {manager.kill_count} kills, {manager.replace_count} replacements --")


def main() -> int:
    ap = argparse.ArgumentParser(prog="agentwhip", description="Terminal dashboard for AI agents.")
    ap.add_argument("--demo", action="store_true", help="run with built-in mock agents")
    ap.add_argument("--config", help="path to a TOML config (default: agents.toml)")
    ap.add_argument("--headless", type=float, metavar="SECONDS",
                    help="no TUI: run for SECONDS and print the event log")
    ap.add_argument("--fast", action="store_true",
                    help="with --headless: simulated time (mock agents only)")
    ap.add_argument("--drop-port", type=int, default=8770, metavar="PORT",
                    help="port of the drop page for adding agents (default 8770)")
    ap.add_argument("--no-drop", action="store_true", help="do not start the drop page")
    ap.add_argument("--drop", action="store_true", help="with --headless: start the drop page too")
    ap.add_argument("--review-port", type=int, default=8771, metavar="PORT",
                    help="port of the review page for watching and approving Shorts (default 8771)")
    ap.add_argument("--no-review", action="store_true", help="do not start the review page")
    ap.add_argument("--no-inbox", action="store_true",
                    help="do not take jobs sent with  python -m agentwhip.send  (no Runner or Producer agent)")
    args = ap.parse_args()

    if args.demo:
        path = ROOT / "agents.demo.toml"
    elif args.config:
        path = Path(args.config)
    else:
        path = Path("agents.toml")
        if not path.is_file():
            print("No agents.toml here. Try:  python -m agentwhip --demo\n"
                  "or copy agents.example.toml to agents.toml and edit it.")
            return 2
    try:
        config = load_config(path)
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return 2

    manager = Manager(config, log_path=config.base_dir / "logs" / "events.jsonl")
    link = None
    if config.plane:                      # optional [plane] section: tasks come from a Plane project
        from .plane import PlaneLink
        link = PlaneLink(manager, config.plane)
    dog = None
    if config.watchdog:                   # optional [watchdog] section: trend notes and team growth
        from .watchdog import Watchdog
        dog = Watchdog(manager, config.watchdog)
    culler = None
    if config.cull:                       # optional [cull] section: retire redundant agents
        from .culler import Culler
        culler = Culler(manager, config.cull)
    keeper = None
    if config.gitkeeper:                  # optional [gitkeeper] section: save points through the Git MCP server
        from .gitkeeper import KeeperHook
        keeper = KeeperHook(manager, config.gitkeeper)
    from .auditor import AuditorAgent      # the Auditor: paces YouTube requests, watches stalls and repeat failures
    AuditorAgent(manager)                 # (before the inbox, so it can hold a job before the inbox takes it)
    from .swarm.agent import attach as swarm_on   # the revenue swarm: learns from your posted videos' numbers
    from .series import _send as send_job
    swarm_on(manager, send_job)
    if not args.no_inbox:                 # job inbox: commands and video jobs sent with  python -m agentwhip.send
        from .inbox import Inbox
        Inbox(manager, culler=culler, config_name=path.name)
    review = None
    if not args.no_review and (not args.headless or args.drop):   # review page: watch, comment on, approve the Shorts
        from .review import ReviewPage
        try:
            review = ReviewPage(manager, config.base_dir / "videos", args.review_port)
        except OSError as exc:
            manager.log("ERROR", None, f"Review page off: port {args.review_port} is busy ({exc.strerror}).")
    box = None
    if not args.no_drop and (not args.headless or args.drop):   # drop page: add agents while running
        from .dropbox import DropBox
        try:
            box = DropBox(manager, args.drop_port)
        except OSError as exc:
            manager.log("ERROR", None, f"Drop page off: port {args.drop_port} is busy ({exc.strerror}). "
                                       "Start with --drop-port and another number.")
    if args.headless:
        try:
            headless(manager, args.headless, args.fast)
        finally:
            if box:
                box.close()
            if review:
                review.close()
        if dog and hasattr(dog, "vault"):
            print(f"-- {dog.summary()} --")
        if link:
            print(f"-- {link.summary()} --")
        if keeper and keeper.keeper:
            keeper.keeper.git.close()
        return 0
    from .app import WhipApp
    try:
        WhipApp(manager, demo=args.demo, culler=culler).run()
    finally:
        if keeper and keeper.keeper:
            keeper.keeper.git.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
