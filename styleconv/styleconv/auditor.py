"""Auditor agent.

Reviews every pack the other agents produce before it is accepted:

    1. swarm review - several reviewers, each a separate Claude call with one angle,
                      check the pack at the same time
    2. re-check     - the writer agent revises against the findings, and the same
                      swarm checks the revision (up to `rounds` times)
    3. confirm      - a chief-auditor call to Claude reads everything, gives the
                      final verdict and turns the findings into lessons
    4. evolve       - lessons are saved per agent and added to that agent's
                      instructions on every later run; a log tracks the trend

Run `python -m styleconv.auditor` to see the improvement report.
"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from .agent import CONVERT_SYSTEM, PACK_SCHEMA, Limits, Theme, _obj, _STR, originality

AGENTS = ("extract", "convert")          # the agents that can be given lessons
SEVERITIES = ("blocker", "major", "minor")

# Each angle is one reviewer in the swarm. Add or remove entries to change the swarm.
ANGLES = {
    "structure": "Does the story follow the skeleton's structure and pacing? Is the hook inside the first "
                 "two seconds, is the rule stated in one short sentence, do the shot times run in order "
                 "without gaps or overlaps, and does the total length match the skeleton?",
    "theme": "Does everything belong to the theme? Look for anything on the theme's never-include list, "
             "for elements that break the setting or tone, and for names or facts that change between "
             "shots, assets and captions.",
    "production": "Could a 3D artist and a sound designer build this without asking questions? Every "
                  "character, place, prop and sound a shot uses must appear in the asset lists, and every "
                  "listed asset must be used. Flag visuals too vague to build.",
    "publishing": "Are the titles, captions and hashtags truthful to the video and suited to each platform? "
                  "Flag anything misleading, spam-like, or likely to break platform rules, and anything "
                  "that reads as a copy of an existing video rather than an original.",
}

FINDINGS_SCHEMA = _obj({
    "findings": {"type": "array", "items": _obj({
        "severity": {"type": "string", "enum": list(SEVERITIES)},
        "where": {**_STR, "description": 'The part concerned, like "shot 3 voiceover" or "tiktok hashtags"'},
        "problem": _STR,
        "fix": {**_STR, "description": "The specific change that would resolve it"},
    })},
})

CONFIRM_SCHEMA = _obj({
    "verdict": {"type": "string", "enum": ["accept", "reject"]},
    "summary": {**_STR, "description": "Two sentences for the person running the system"},
    "escalations": {"type": "array", "items": _STR,
                    "description": "Problems a human must decide; empty when there are none"},
    "lessons": {"type": "array", "items": _obj({
        "agent": {"type": "string", "enum": list(AGENTS)},
        "lesson": {**_STR, "description": "One general instruction that would have prevented a finding"},
        "reinforces": {"type": "integer",
                       "description": "Number of the existing lesson this repeats, or -1 if it is new"},
    })},
})

REVIEW_SYSTEM = """\
You are one reviewer in a panel auditing a production pack for a short-form video before it is made. \
Other reviewers cover other angles, so stay on yours and go deep on it.

Your angle: {angle}

Report only real problems that would hurt the finished video or get it rejected, each with the \
specific fix. A pack with no problems on your angle gets an empty list; do not invent findings to \
seem thorough. Severity: "blocker" means it must not be made as written, "major" means it clearly \
weakens the video, "minor" is polish."""

CONFIRM_SYSTEM = """\
You are the chief auditor for a pipeline of AI agents that turn a story skeleton into a production \
pack for a short-form video. A panel of reviewers has checked the pack, the writer has revised it, \
and the panel has checked it again. You give the final verdict.

Accept the pack when no blocker or major problem remains. Reject it otherwise. List under \
escalations anything a human has to decide, such as a legal or policy risk you cannot settle.

Then help the agents improve. For each kind of mistake the panel found, including ones already \
fixed, write a lesson for the agent that caused it: "extract" writes the skeleton, "convert" writes \
the pack. A lesson is a general instruction for all future videos, with its reason, never a note \
about this one video. You are shown the lessons each agent already has; when a finding repeats one, \
reinforce it by number instead of writing a near-duplicate. Write no lesson when the panel found \
nothing worth one."""


# ---------------------------------------------------------------- lessons (the agents' memory)

class Lessons:
    """Per-agent lessons, kept in a JSON file and added to each agent's instructions."""

    def __init__(self, path: Path, max_per_agent: int = 8):
        self.path, self.max = Path(path), max_per_agent
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def top(self, agent: str) -> list[dict]:
        """The lessons that have come up most often: those are the ones worth the prompt space."""
        return sorted(self.data.get(agent, []), key=lambda l: -l["seen"])[: self.max]

    def for_prompt(self, agent: str, system: str) -> str:
        top = self.top(agent)
        if not top:
            return system
        lines = "\n".join(f"- {l['text']}" for l in top)
        return f"{system}\n\nLessons from audits of your earlier work. Apply them:\n{lines}"

    def numbered(self) -> str:
        out = []
        for agent in AGENTS:
            out.append(f"{agent}:")
            out += [f"  {i}. {l['text']} (seen {l['seen']}x)" for i, l in enumerate(self.data.get(agent, []))] or ["  none yet"]
        return "\n".join(out)

    def learn(self, items: list[dict]) -> list[str]:
        added, today = [], time.strftime("%Y-%m-%d")
        for it in items:
            known = self.data.setdefault(it["agent"], [])
            i = it["reinforces"]
            if 0 <= i < len(known):
                known[i]["seen"] += 1
                known[i]["last"] = today
            else:
                known.append({"text": it["lesson"], "seen": 1, "first": today, "last": today})
                added.append(f"{it['agent']}: {it['lesson']}")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        return added


# ---------------------------------------------------------------- the audit

@dataclass
class AuditSettings:
    rounds: int = 2                 # how many times the writer may revise and be re-checked
    block_on: tuple = ("blocker", "major")   # severities that force a revision


def _swarm(pack: dict, skeleton: dict, theme: Theme, backend) -> list[dict]:
    """Every angle reviews the same pack at once; findings are merged and tagged with the angle."""
    material = (f"<theme>\n{theme.brief()}\n</theme>\n\n<skeleton>\n{json.dumps(skeleton, indent=2)}\n</skeleton>\n\n"
                f"<pack>\n{json.dumps(pack, indent=2)}\n</pack>")

    def review(item):
        name, angle = item
        found = backend.ask(f"audit:{name}", REVIEW_SYSTEM.format(angle=angle), material, FINDINGS_SCHEMA)
        return [{**f, "angle": name} for f in found["findings"]]

    with ThreadPoolExecutor(max_workers=len(ANGLES)) as pool:
        return [f for found in pool.map(review, ANGLES.items()) for f in found]


def audit(result: dict, source: str, theme: Theme, backend, lessons: Lessons,
          settings: AuditSettings = AuditSettings(), limits: Limits = Limits(),
          log_path: Path | None = None, log=print) -> dict:
    """Audit one conversion result in place. Returns the audit record (also stored in result["audit"])."""
    skeleton, pack = result["skeleton"], result["pack"]
    history, findings = [], []
    for round_no in range(settings.rounds + 1):
        log(f"audit  swarm review, pass {round_no + 1} ({len(ANGLES)} reviewers)")
        findings = _swarm(pack, skeleton, theme, backend)
        counts = {s: sum(f["severity"] == s for f in findings) for s in SEVERITIES}
        history.append({"pass": round_no + 1, **counts, "findings": findings})
        blocking = [f for f in findings if f["severity"] in settings.block_on]
        if not blocking or round_no == settings.rounds:
            break
        log(f"audit  {len(blocking)} blocking finding(s): the writer revises")
        request = (f"<theme>\n{theme.brief()}\n</theme>\n\n<skeleton>\n{json.dumps(skeleton, indent=2)}\n</skeleton>\n\n"
                   f"<your_previous_pack>\n{json.dumps(pack, indent=2)}\n</your_previous_pack>\n\n"
                   f"<audit_findings>\n{json.dumps(findings, indent=2)}\n</audit_findings>\n\n"
                   "Auditors reviewed your pack and found the problems above. Return the full pack again "
                   "with every finding resolved, changing nothing that was not flagged.")
        pack = backend.ask("convert", lessons.for_prompt("convert", CONVERT_SYSTEM), request, PACK_SCHEMA)

    # The revision is new text, so the copy check runs again on it
    script = " ".join(s["voiceover"] + " " + s["on_screen_text"] for s in pack["shots"])
    report = originality(source, script)
    report["passed"] = report["shared_phrases"] <= limits.max_shared_phrases and report["longest_run"] <= limits.max_run

    log("audit  chief auditor confirms with Claude")
    everything = [{"pass": h["pass"], "findings": h["findings"]} for h in history]
    final = backend.ask("confirm", CONFIRM_SYSTEM, (
        f"<final_pack>\n{json.dumps(pack, indent=2)}\n</final_pack>\n\n"
        f"<review_history>\n{json.dumps(everything, indent=2)}\n</review_history>\n\n"
        f"<copy_check>\n{json.dumps(report)}\n</copy_check>\n\n"
        f"<existing_lessons>\n{lessons.numbered()}\n</existing_lessons>"), CONFIRM_SCHEMA)
    if not report["passed"]:
        final["verdict"] = "reject"     # the copy check is code, and the model cannot overrule it
        final["escalations"].append("The revised script shares too much wording with the source.")

    new_lessons = lessons.learn(final["lessons"])
    record = {
        "verdict": final["verdict"], "summary": final["summary"], "escalations": final["escalations"],
        "passes": [{k: h[k] for k in ("pass", *SEVERITIES)} for h in history],
        "remaining_findings": findings, "new_lessons": new_lessons,
    }
    result["pack"], result["originality"], result["audit"] = pack, report, record
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M"), "theme": theme.name,
                                "source": result.get("source_file", ""), "verdict": final["verdict"],
                                "passes": record["passes"], "new_lessons": len(new_lessons),
                                "escalations": len(final["escalations"])}) + "\n")
    return record


# ---------------------------------------------------------------- improvement report

def report(log_path: Path, lessons_path: Path) -> str:
    if not log_path.exists():
        return "No audits logged yet."
    runs = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    first_pass = lambda r: r["passes"][0]["blocker"] + r["passes"][0]["major"]
    avg = lambda rs: sum(map(first_pass, rs)) / len(rs) if rs else 0.0
    half = len(runs) // 2
    out = [f"Audits: {len(runs)}",
           f"Accepted: {sum(r['verdict'] == 'accept' for r in runs)} of {len(runs)}",
           f"Accepted with no revision needed: {sum(len(r['passes']) == 1 and r['verdict'] == 'accept' for r in runs)}",
           f"Serious findings on the first pass, average per video: {avg(runs):.1f}"]
    if half:
        out.append(f"  earlier half {avg(runs[:half]):.1f}  ->  later half {avg(runs[half:]):.1f}  "
                   "(falling means the agents are learning)")
    lessons = Lessons(lessons_path)
    for agent in AGENTS:
        out.append(f"\nLessons for {agent}:")
        out += [f"  seen {l['seen']}x  {l['text']}" for l in lessons.top(agent)] or ["  none yet"]
    return "\n".join(out)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(prog="styleconv.auditor", description="Show how the agents are improving.")
    ap.add_argument("--out", type=Path, default=Path("out"), help="output folder (use out/mock for mock runs)")
    a = ap.parse_args()
    print(report(a.out / "audit_log.jsonl", a.out / "lessons.json"))
