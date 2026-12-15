"""Load the TOML config file into plain dataclasses."""
from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path


class ConfigError(Exception):
    pass


@dataclass
class TaskSpec:
    title: str
    keywords: list[str] = field(default_factory=list)  # empty = derive from the title
    expect_regex: str = ""   # a line matching this counts as on-task
    forbid_regex: str = ""   # a line matching this is "wrong output" straight away
    size: float = 300.0      # mock adapter only: work units needed to finish
    details: str = ""        # longer description handed to the agent ({details})
    ref: str = ""            # id of the task in an outside system, such as Plane ({ref})


@dataclass
class Thresholds:
    auto_incinerate: bool = True
    # --- too slow / timeout ---
    max_task_seconds: float = 300.0       # one incarnation may spend this long on a task
    stuck_after_seconds: float = 15.0     # no output this long -> status "stuck"
    kill_stuck_after_seconds: float = 45.0  # no output this long -> incinerate
    warmup_seconds: float = 10.0          # no speed checks before this
    min_throughput: float = 0.0           # units/sec, 0 = off
    min_efficiency: float = 0.0           # throughput / allotted rate, 0 = off
    slow_grace_seconds: float = 20.0      # must stay slow this long before the kill
    # --- wrong output ---
    relevance_interval: float = 5.0       # seconds between checks
    relevance_window: int = 10            # score the last N output lines
    relevance_min_lines: int = 5          # don't judge before this many lines
    min_relevance: float = 0.3            # 0..1, 0 = off
    relevance_strikes: int = 3            # failed checks in a row before the kill
    # --- replacement ---
    max_respawns: int = 3                 # automatic replacements per task


@dataclass
class Budget:
    total_rate: float = 120.0   # units/sec shared by all running agents
    whip_seconds: float = 30.0  # how long one whip lasts
    max_whip_level: int = 3     # weight = 2 ** level, so max x8


@dataclass
class JudgeConfig:
    command: str | list[str] | None = None  # optional external (LLM) judge
    interval_seconds: float = 20.0
    timeout_seconds: float = 30.0


@dataclass
class AgentSpec:
    name: str
    role: str
    adapter: str = "mock"
    tasks: list[TaskSpec] = field(default_factory=list)
    loop_tasks: bool = False
    command: str | list[str] | None = None  # subprocess adapter
    cwd: str | None = None
    env: dict[str, str] = field(default_factory=dict)
    mock: dict = field(default_factory=dict)  # mock adapter options
    thresholds: Thresholds = field(default_factory=Thresholds)
    handles: list[str] = field(default_factory=list)  # Plane labels this agent takes, besides its role


@dataclass
class PlaneConfig:
    workspace: str = ""                 # REQUIRED: the slug in your Plane URLs
    project_id: str = ""                # REQUIRED: the project's id
    base_url: str = "https://api.plane.so"   # change for a self-hosted Plane
    api_key_env: str = "PLANE_API_KEY"  # the key is read from this environment variable, never from this file
    poll_seconds: float = 30.0          # how often to look for new and changed work items
    max_parallel: int = 4               # work items in progress at the same time
    pickup_groups: list[str] = field(default_factory=lambda: ["backlog", "unstarted"])
    report: bool = True                 # move states and post comments in Plane
    started_state: str = ""             # state name to set on pickup ("" = first "started" state)
    done_state: str = ""                # state name to set when finished ("" = first "completed" state)
    default_agent: str = ""             # agent name for items nothing else matches ("" = leave them)
    fake: bool = False                  # use a built-in pretend Plane project (demo and tests)


@dataclass
class WatchdogConfig:
    vault: str = ""                     # REQUIRED: path to your Obsidian vault folder
    folder: str = "Viral Research"      # folder inside the vault that the watchdog owns
    niche: str = ""                     # one line describing your niche; used in tags and analysis
    interval_minutes: float = 60.0      # how often to scan the sources
    analyser: str = "auto"              # "claude", "simple" (no AI), or "auto" (claude if signed in)
    model: str = "claude-opus-5-5"
    sources: list[dict] = field(default_factory=list)       # where trends are read from
    capabilities: list[dict] = field(default_factory=list)  # skills the team may need, and the agent for each
    # --- spawning rule ---
    spawn_mode: str = "auto"            # "auto", "propose" (only write the proposal down), or "off"
    min_evidence: int = 3               # findings that must call for a capability before an agent is made
    window_days: int = 14               # ...within this many days
    # --- safeguards ---
    max_agents: int = 10                # never more agents than this in total
    max_spawned: int = 3                # never more than this many created by the watchdog
    spawn_cooldown_minutes: float = 60.0  # wait this long between two spawns
    spawn_adapter: str = "mock"         # how a spawned agent runs: "mock" or "subprocess"
    spawn_command: str = ""             # subprocess command for spawned agents; may use {role} {task} {details}
    video_notes: bool = True            # video analyst: a note per video and a "What performs best" summary
    styles: dict = field(default_factory=dict)   # source name -> the style note in Styles/ it belongs to
    fake: bool = False                  # use built-in sample data and a demo vault (demo and tests)


@dataclass
class GitKeeperConfig:
    repo: str = ""                      # REQUIRED: the Git repository to look after
    archive_dir: str = ""               # where archived files go; default <repo>-archive beside the repo
    savepoint_minutes: float = 30.0     # make a save point this often when there are changes (0 = never)
    check: str = ""                     # command that must pass for a "good" save point, e.g. "python -m pytest -q"
    stale_days: int = 90                # files unchanged this long, and used by nothing, are archive candidates
    protect: list[str] = field(default_factory=list)   # extra file patterns never to archive


@dataclass
class CullConfig:
    mode: str = "propose"               # "propose" (you confirm with the k key), "auto", or "off"
    idle_minutes: float = 10.0          # an agent with nothing to do this long, while a twin covers its role
    max_failed_kills: int = 4           # incinerated this often without finishing anything = wasting compute
    min_per_role: int = 1               # never cull the last agents of a role
    max_culls_per_hour: int = 3         # safety cap
    protect: list[str] = field(default_factory=list)   # agent names never culled


@dataclass
class Config:
    budget: Budget
    thresholds: Thresholds
    judge: JudgeConfig
    agents: list[AgentSpec]
    base_dir: Path
    plane: PlaneConfig | None = None
    watchdog: WatchdogConfig | None = None
    gitkeeper: GitKeeperConfig | None = None
    cull: CullConfig | None = None


def _build(cls, data: dict, where: str, base=None):
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"Unknown setting(s) in {where}: {', '.join(sorted(unknown))}")
    return replace(base, **data) if base is not None else cls(**data)


def _task(raw, where: str) -> TaskSpec:
    if isinstance(raw, str):
        return TaskSpec(title=raw)
    if isinstance(raw, dict) and "title" in raw:
        return _build(TaskSpec, raw, where)
    raise ConfigError(f"{where}: a task must be a string or a table with a 'title'")


AGENTS_DIR = "agents.d"   # next to the config file: one file per agent added by drag and drop


def parse_agent(raw, where: str, thresholds: Thresholds) -> AgentSpec:
    """One agent table -> AgentSpec, with the same rules as [[agents]] in the config."""
    if not isinstance(raw, dict):
        raise ConfigError(f"{where}: an agent must be a table of settings")
    raw = dict(raw)
    where = f"{where} ({raw.get('name', '?')})"
    for key in ("name", "role"):
        if not isinstance(raw.get(key), str) or not raw[key].strip():
            raise ConfigError(f"{where}: missing '{key}' (it must be text)")
    tasks = raw.get("tasks", [])
    if not isinstance(tasks, list):
        raise ConfigError(f"{where}: 'tasks' must be a list")
    raw["tasks"] = [_task(t, where) for t in tasks]
    if not isinstance(raw.get("thresholds", {}), dict):
        raise ConfigError(f"{where}: 'thresholds' must be a table")
    raw["thresholds"] = _build(Thresholds, raw.get("thresholds", {}), f"{where} thresholds", base=thresholds)
    spec = _build(AgentSpec, raw, where)
    if spec.adapter not in ("mock", "subprocess"):
        raise ConfigError(f"{where}: adapter must be 'mock' or 'subprocess'")
    if spec.adapter == "subprocess" and not spec.command:
        raise ConfigError(f"{where}: the subprocess adapter needs a 'command'")
    return spec


def parse_agent_file(filename: str, text: str, thresholds: Thresholds) -> list[AgentSpec]:
    """An agent file: TOML or JSON with the same settings as an [[agents]] entry.
    Either the settings at the top level (one agent), or one or more [[agents]] tables."""
    suffix = Path(filename).suffix.lower()
    try:
        if suffix == ".toml":
            data = tomllib.loads(text)
        elif suffix == ".json":
            data = json.loads(text)
        else:
            raise ConfigError(f"{filename}: agent files must end in .toml or .json")
    except (tomllib.TOMLDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{filename}: not valid {suffix[1:].upper()}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{filename}: expected a table of settings at the top level")
    if "agents" in data:
        extra = set(data) - {"agents"}
        if extra:
            raise ConfigError(f"{filename}: only [[agents]] tables are allowed here, found: {', '.join(sorted(extra))}")
        raws = data["agents"] if isinstance(data["agents"], list) else [data["agents"]]
    else:
        raws = [data]
    if not raws:
        raise ConfigError(f"{filename}: no agent in the file")
    specs = [parse_agent(raw, f"{filename}" + (f" agent #{i + 1}" if len(raws) > 1 else ""), thresholds)
             for i, raw in enumerate(raws)]
    names = [s.name for s in specs]
    if len(set(names)) != len(names):
        raise ConfigError(f"{filename}: two agents in this file have the same name")
    return specs


def load_config(path: str | Path) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc

    budget = _build(Budget, data.get("budget", {}), "[budget]")
    thresholds = _build(Thresholds, data.get("thresholds", {}), "[thresholds]")
    judge = _build(JudgeConfig, data.get("judge", {}), "[judge]")

    agents = [parse_agent(raw, f"[[agents]] #{i + 1}", thresholds) for i, raw in enumerate(data.get("agents", []))]
    for file in sorted((path.resolve().parent / AGENTS_DIR).glob("*")):   # agents added by drag and drop
        if file.suffix.lower() in (".toml", ".json"):
            agents += parse_agent_file(file.name, file.read_text(encoding="utf-8-sig"), thresholds)

    if not agents:
        raise ConfigError(f"{path}: no [[agents]] defined")
    names = [a.name for a in agents]
    if len(set(names)) != len(names):
        raise ConfigError(f"{path}: agent names must be unique (including the files in {AGENTS_DIR}/)")
    plane = None
    if "plane" in data:
        plane = _build(PlaneConfig, data["plane"], "[plane]")
        if not plane.fake and not (plane.workspace and plane.project_id):
            raise ConfigError("[plane]: 'workspace' and 'project_id' are required")
        if plane.default_agent and plane.default_agent not in names:
            raise ConfigError(f"[plane]: default_agent '{plane.default_agent}' is not one of the agents")
    watchdog = None
    if "watchdog" in data:
        w = watchdog = _build(WatchdogConfig, data["watchdog"], "[watchdog]")
        if not w.fake and not w.vault:
            raise ConfigError("[watchdog]: 'vault' (the path to your Obsidian vault) is required")
        if w.spawn_mode not in ("auto", "propose", "off"):
            raise ConfigError("[watchdog]: spawn_mode must be 'auto', 'propose' or 'off'")
        if w.analyser not in ("auto", "claude", "simple"):
            raise ConfigError("[watchdog]: analyser must be 'auto', 'claude' or 'simple'")
        if w.spawn_adapter == "subprocess" and not w.spawn_command:
            raise ConfigError("[watchdog]: spawn_adapter 'subprocess' needs a spawn_command")
        for i, s in enumerate(w.sources):
            if s.get("type") not in ("rss", "youtube_search", "youtube_videos", "agent_reach"):
                raise ConfigError(f"[[watchdog.sources]] #{i + 1}: type must be 'rss', 'youtube_search', 'youtube_videos' or 'agent_reach'")
            if s.get("type") == "agent_reach" and not (s.get("query") or s.get("videos")):
                raise ConfigError(f"[[watchdog.sources]] #{i + 1}: an agent_reach source needs 'query' or 'videos'")
        for i, c in enumerate(w.capabilities):
            if not all(k in c for k in ("name", "keywords", "role", "purpose")):
                raise ConfigError(f"[[watchdog.capabilities]] #{i + 1}: needs name, keywords, role and purpose")
    keeper = None
    if "gitkeeper" in data:
        keeper = _build(GitKeeperConfig, data["gitkeeper"], "[gitkeeper]")
        if not keeper.repo:
            raise ConfigError("[gitkeeper]: 'repo' (the path to a Git repository) is required")
        keeper.repo = str((path.resolve().parent / keeper.repo).resolve())
    cull = None
    if "cull" in data:
        cull = _build(CullConfig, data["cull"], "[cull]")
        if cull.mode not in ("propose", "auto", "off"):
            raise ConfigError("[cull]: mode must be 'propose', 'auto' or 'off'")
    return Config(budget, thresholds, judge, agents, path.resolve().parent, plane, watchdog, keeper, cull)
