"""python -m agentwhip.swarm save <file.json> | cycle | brief | status"""
import json
import sys
from pathlib import Path

from . import agent, data, knowledge


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "save" and len(sys.argv) == 3:
        data.save(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig")))
        print(f"saved {data.PERF} (the dashboard's swarm runs its cycle on the next tick)")
    elif cmd == "cycle":
        agent.cycle()             # no Strategist here: new Shorts only start from the dashboard
    elif cmd == "brief":
        print(knowledge.brief())
    elif cmd == "status":
        kb = knowledge.load()
        print(f"mode {kb.get('mode', '-')}, {kb.get('videos', 0)} videos, {len(knowledge.active_rules(kb))} active rules, "
              f"updated {kb.get('updated', 'never')}")
    else:
        print(__doc__)
        return 2
    return 0


sys.exit(main())
