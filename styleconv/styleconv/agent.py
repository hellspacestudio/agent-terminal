"""Style-conversion agent.

Takes the transcript (or a description) of a short video and a theme file, and
produces a production pack for a new, original video in that theme:

    1. extract   - reduce the source to a theme-free story skeleton
    2. convert   - write a new script and storyboard in the chosen theme
    3. check     - measure how much wording the new script shares with the source
    4. write     - save pack.json and a readable pack.md

Only the structure of the source carries over. Its wording never does: step 2
does not see the source transcript at all, only the skeleton from step 1.
"""
from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

MODEL = "claude-opus-5-5"
PLATFORMS = ("youtube_shorts", "instagram_reels", "tiktok")


# ---------------------------------------------------------------- theme

@dataclass
class Theme:
    name: str
    setting: str
    look: str
    tone: str
    characters: list[str] = field(default_factory=list)
    vocabulary: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    opening_line: str = ""      # optional house phrase every video starts with

    def brief(self) -> str:
        lines = [
            f"Theme name: {self.name}",
            f"Setting: {self.setting}",
            f"Visual look: {self.look}",
            f"Tone: {self.tone}",
            f"Character types: {', '.join(self.characters) or 'your choice'}",
            f"Vocabulary to use naturally: {', '.join(self.vocabulary) or 'none given'}",
            f"Never include: {', '.join(self.avoid) or 'nothing listed'}",
        ]
        if self.opening_line:
            lines.append(f'Every video opens with the words: "{self.opening_line}"')
        return "\n".join(lines)


def load_theme(path: str | Path) -> Theme:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    known = set(Theme.__dataclass_fields__)
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown theme keys {sorted(unknown)}; allowed: {sorted(known)}")
    missing = {"name", "setting", "look", "tone"} - set(data)
    if missing:
        raise ValueError(f"{path}: theme is missing {sorted(missing)}")
    return Theme(**data)


# ---------------------------------------------------------------- schemas

def _obj(props: dict, **extra) -> dict:
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False, **extra}


_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}

SKELETON_SCHEMA = _obj({
    "hook": {**_STR, "description": "What grabs attention in the first two seconds, described abstractly"},
    "world_rule": {**_STR, "description": "The one strange rule the story is built on, stated abstractly"},
    "protagonist": {**_STR, "description": "The lead's role in the story, with no names or setting details"},
    "beats": {"type": "array", "items": _obj({
        "purpose": {**_STR, "description": "setup, escalation, turn, payoff and so on"},
        "what_happens": {**_STR, "description": "The event, described without the source's setting or wording"},
    })},
    "twist": _STR,
    "ending": {**_STR, "description": "closed, cliffhanger, viewer choice, loop back to the start..."},
    "length_seconds": {"type": "integer"},
    "pacing": {**_STR, "description": "Sentence length, cut rate, where the tension peaks"},
})

_POST = _obj({"title": _STR, "caption": _STR, "hashtags": _STRS})

PACK_SCHEMA = _obj({
    "title": _STR,
    "premise": {**_STR, "description": "One sentence"},
    "shots": {"type": "array", "items": _obj({
        "seconds": {**_STR, "description": 'Time range, like "0-2"'},
        "visual": {**_STR, "description": "What is on screen, concrete enough to build"},
        "voiceover": _STR,
        "on_screen_text": _STR,
        "sfx": _STR,
    })},
    "assets": _obj({
        "characters": _STRS,
        "environments": _STRS,
        "props": _STRS,
        "sfx": {**_STRS, "description": "One prompt per sound, ready for a sound-effects generator"},
    }),
    "platforms": _obj({name: _POST for name in PLATFORMS}),
})


# ---------------------------------------------------------------- prompts

EXTRACT_SYSTEM = """\
You analyse short-form story videos so that their structure can be reused for a completely new story.

Read the transcript or description and return the story skeleton. The skeleton is the only thing a \
writer downstream will see, and they must not be able to reconstruct the original from it. So \
describe everything abstractly: roles instead of names, "a place everyone lives" instead of the \
actual place, the kind of rule instead of the rule's wording. Quote nothing from the source.

What matters is why the video holds attention: what the first two seconds promise, how the single \
rule creates danger, where the story turns, and how it ends."""

CONVERT_SYSTEM = """\
You write original short-form video stories (30 to 60 seconds, vertical video) for a channel with a \
fixed visual theme. You are given the theme and a story skeleton: an abstract outline of a structure \
that is known to hold attention.

Write a new story that follows the skeleton's structure and pacing and lives entirely inside the \
theme. Invent the world rule, characters, events and twist yourself so that they belong to the theme; \
a viewer should take it for a story conceived for this channel. Keep the hook inside the first two \
seconds and state the rule in one short sentence, because viewers decide whether to stay almost \
immediately.

The voiceover is read aloud by one narrator: short spoken sentences, present tense, no stage \
directions. Each shot's visual must be concrete enough for a 3D artist to build without asking \
questions. Asset prompts should each stand alone, since they go to separate tools.

Titles, captions and hashtags differ per platform. YouTube Shorts favours a short repeatable title \
formula. Instagram Reels captions invite a comment, for example a choice. TikTok captions are a \
single casual line. Use three to five hashtags each and keep them truthful to the content.

Respect the theme's "never include" list strictly. It exists to keep the channel clear of other \
people's characters, logos and music."""


# ---------------------------------------------------------------- model access

class ClaudeBackend:
    """Calls the Claude API. Needs credentials: `ant auth login` or ANTHROPIC_API_KEY."""

    def __init__(self, model: str = MODEL, effort: str = "medium"):
        import anthropic
        self._anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model, self.effort = model, effort

    def ask(self, step: str, system: str, user: str, schema: dict) -> dict:
        a = self._anthropic
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config={"effort": self.effort,
                               "format": {"type": "json_schema", "schema": schema}},
                # If a safety classifier declines, the API re-runs the request on a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except TypeError as e:
            if "authentication" not in str(e):
                raise
            raise SystemExit("No Claude credentials found. Run `ant auth login`, or set ANTHROPIC_API_KEY, "
                             "then try again. (Use --mock to test without them.)")
        except a.AuthenticationError:
            raise SystemExit("Claude sign-in failed. Run `ant auth login`, or set ANTHROPIC_API_KEY.")
        except a.RateLimitError:
            raise SystemExit("Rate limited by the Claude API after retries. Try again in a minute.")
        except a.APIStatusError as e:
            raise SystemExit(f"Claude API error {e.status_code} during '{step}': {e.message}")
        except a.APIConnectionError:
            raise SystemExit("Could not reach the Claude API. Check the internet connection.")
        if response.stop_reason == "refusal":
            raise SystemExit(f"The model declined the '{step}' step for this input.")
        if response.stop_reason == "max_tokens":
            raise SystemExit(f"The '{step}' answer was cut off; the source may be too long.")
        return json.loads(next(b.text for b in response.content if b.type == "text"))


class MockBackend:
    """Offline stand-in that returns canned answers. It proves the plumbing
    (theme loading, checks, files) without credentials. It does not write stories."""

    def __init__(self):
        self.theme_reviews = 0

    def ask(self, step: str, system: str, user: str, schema: dict) -> dict:
        if step.startswith("audit:"):          # the theme reviewer objects once, then is satisfied
            if step == "audit:theme":
                self.theme_reviews += 1
                if self.theme_reviews % 2 == 1:
                    return {"findings": [{"severity": "major", "where": "shot 2 visual",
                                          "problem": "[mock] placeholder visual", "fix": "[mock] describe it"}]}
            return {"findings": []}
        if step == "confirm":
            return {"verdict": "accept", "summary": "[mock] One finding was raised and fixed.", "escalations": [],
                    "lessons": [{"agent": "convert", "lesson": "[mock] Describe every visual concretely.",
                                 "reinforces": 0 if "0. [mock]" in user else -1}]}
        if step == "extract":
            return {
                "hook": "A calm statement of a rule that sounds harmless",
                "world_rule": "Everyone in a closed community obeys one absolute rule",
                "protagonist": "A young member of the community who doubts the rule",
                "beats": [
                    {"purpose": "setup", "what_happens": "The rule is shown being obeyed without question"},
                    {"purpose": "escalation", "what_happens": "The lead notices the cost of the rule"},
                    {"purpose": "turn", "what_happens": "The lead breaks the rule on purpose"},
                    {"purpose": "payoff", "what_happens": "The true reason for the rule is revealed"},
                ],
                "twist": "The rule protected the community from the lead, not the other way round",
                "ending": "cliffhanger",
                "length_seconds": 45,
                "pacing": "Short sentences, a cut every two to three seconds, tension peaks at the turn",
            }
        theme = re.search(r"Theme name: (.+)", user).group(1)
        word = (re.search(r"Vocabulary to use naturally: ([^,\n]+)", user) or [0, "place"])[1]
        opening = re.search(r'opens with the words: "(.+)"', user)
        opening = opening.group(1) if opening else "Here,"
        post = {"title": f"[mock] {theme}", "caption": "[mock] caption", "hashtags": ["#mock"]}
        return {
            "title": f"[mock] {theme}",
            "premise": "Mock output: run without --mock for a real story.",
            "shots": [
                {"seconds": "0-2", "visual": f"Wide shot of the {word}", "voiceover": f"{opening} nobody breaks the rule.",
                 "on_screen_text": "THE RULE", "sfx": "low hum"},
                {"seconds": "2-45", "visual": "Placeholder", "voiceover": "Until today.",
                 "on_screen_text": "", "sfx": "heartbeat"},
            ],
            "assets": {"characters": ["placeholder"], "environments": [word], "props": [], "sfx": ["low hum", "heartbeat"]},
            "platforms": {name: post for name in PLATFORMS},
        }


# ---------------------------------------------------------------- originality check

def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", text.lower())


def originality(source: str, new_text: str, shingle: int = 4) -> dict:
    """How much wording the new script shares with the source.

    shared_phrases: fraction of the new script's 4-word phrases that also occur in the source.
    longest_run:    the longest run of consecutive words copied from the source.
    """
    src, new = _words(source), _words(new_text)
    grams = lambda w: {tuple(w[i:i + shingle]) for i in range(len(w) - shingle + 1)}
    src_grams, new_grams = grams(src), grams(new)
    shared = len(new_grams & src_grams) / len(new_grams) if new_grams else 0.0
    # longest common run of words (dynamic programming over two rows)
    longest, prev = 0, [0] * (len(src) + 1)
    for w in new:
        row = [0] * (len(src) + 1)
        for j, s in enumerate(src, 1):
            if w == s:
                row[j] = prev[j - 1] + 1
                longest = max(longest, row[j])
        prev = row
    return {"shared_phrases": round(shared, 3), "longest_run": longest}


# ---------------------------------------------------------------- pipeline

@dataclass
class Limits:
    max_shared_phrases: float = 0.05   # at most 5% of 4-word phrases may match the source
    max_run: int = 6                   # at most 6 consecutive words may match
    retries: int = 1                   # rewrites to attempt when a check fails


def convert(source: str, theme: Theme, backend, limits: Limits = Limits(), log=print, lessons=None) -> dict:
    """`lessons` is the auditor's memory (auditor.Lessons); it adds what earlier
    audits taught each agent to that agent's instructions."""
    with_lessons = lambda agent, system: lessons.for_prompt(agent, system) if lessons else system
    log("1/3  extracting the story skeleton")
    skeleton = backend.ask("extract", with_lessons("extract", EXTRACT_SYSTEM),
                           f"<source_video>\n{source.strip()}\n</source_video>", SKELETON_SCHEMA)

    request = (f"<theme>\n{theme.brief()}\n</theme>\n\n"
               f"<skeleton>\n{json.dumps(skeleton, indent=2)}\n</skeleton>")
    feedback, pack, report = "", None, None
    for attempt in range(limits.retries + 1):
        log(f"2/3  writing the {theme.name} version" + (" (rewrite)" if attempt else ""))
        pack = backend.ask("convert", with_lessons("convert", CONVERT_SYSTEM), request + feedback, PACK_SCHEMA)
        log("3/3  checking it against the source")
        script = " ".join(s["voiceover"] + " " + s["on_screen_text"] for s in pack["shots"])
        report = originality(source, script)
        report["passed"] = (report["shared_phrases"] <= limits.max_shared_phrases
                            and report["longest_run"] <= limits.max_run)
        banned = [b for b in theme.avoid if len(b) > 3 and b.lower() in json.dumps(pack).lower()]
        if banned:
            report["passed"], report["banned_terms"] = False, banned
        if report["passed"]:
            break
        feedback = ("\n\nYour previous draft was rejected: an automatic check found it too close to "
                    f"another video's wording or using banned terms ({json.dumps(report)}). "
                    "Write a different story on the same skeleton with fresh events and phrasing.")
    return {"theme": theme.name, "skeleton": skeleton, "pack": pack, "originality": report}


# ---------------------------------------------------------------- output

def to_markdown(result: dict) -> str:
    p, o = result["pack"], result["originality"]
    out = [f"# {p['title']}", "", f"Theme: {result['theme']}", "", p["premise"], "",
           f"Originality check: {'passed' if o['passed'] else 'FAILED - do not publish as is'} "
           f"({o['shared_phrases']:.0%} shared phrases, longest copied run {o['longest_run']} words)", "",
           "## Storyboard", "", "| Time | Visual | Voiceover | Text | SFX |", "|---|---|---|---|---|"]
    cell = lambda s: str(s).replace("|", "/").replace("\n", " ")
    out += [f"| {cell(s['seconds'])} | {cell(s['visual'])} | {cell(s['voiceover'])} | "
            f"{cell(s['on_screen_text'])} | {cell(s['sfx'])} |" for s in p["shots"]]
    out += ["", "## Voiceover script", "", " ".join(s["voiceover"] for s in p["shots"]), "", "## Assets to make"]
    for kind, items in p["assets"].items():
        out += ["", f"**{kind.title()}**", ""] + [f"- {i}" for i in items or ["none"]]
    out += ["", "## Posting"]
    for name, post in p["platforms"].items():
        out += ["", f"**{name.replace('_', ' ').title()}**", "", f"- Title: {post['title']}",
                f"- Caption: {post['caption']}", f"- Hashtags: {' '.join(post['hashtags'])}"]
    a = result.get("audit")
    if a:
        passes = ", then ".join(f"{h['blocker']} blocker / {h['major']} major / {h['minor']} minor" for h in a["passes"])
        out += ["", "## Audit", "", f"Verdict: **{a['verdict'].upper()}**. {a['summary']}", "",
                f"Findings per review pass: {passes}"]
        if a["escalations"]:
            out += ["", "**Needs your decision**", ""] + [f"- {e}" for e in a["escalations"]]
        if a["remaining_findings"]:
            out += ["", "**Still open**", ""] + [f"- ({f['severity']}, {f['angle']}) {f['where']}: {f['problem']}"
                                                 for f in a["remaining_findings"]]
        if a["new_lessons"]:
            out += ["", "**New lessons for the agents**", ""] + [f"- {l}" for l in a["new_lessons"]]
    return "\n".join(out) + "\n"


def save(result: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pack.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    (out_dir / "pack.md").write_text(to_markdown(result), encoding="utf-8")
    return out_dir / "pack.md"
