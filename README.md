# AgentWhip

A terminal dashboard for bossing AI agents around: watch them, **whip** the ones
you want faster, and **incinerate** (kill and replace) the slow or off-task ones.

## Setup (Windows PowerShell)

1. Install Python 3.11 or newer, if `python --version` does not work:

   ```powershell
   winget install --id Python.Python.3.12 --source winget --scope user
   ```

   Then **open a new terminal** so `python` is found.

2. In this folder, install the one dependency:

   ```powershell
   python -m pip install -r requirements.txt
   ```

## Run the demo

```powershell
python -m agentwhip --demo
```

Six fake agents start. Within about 30 seconds three of them misbehave and get
incinerated and replaced on their own: `Sloth` (too slow), `Drift` (off-task
output) and `Mute` (stops responding). Watch the event log at the bottom right.

Use Windows Terminal for best results (the old console window draws it less nicely).

## Keys

| Key | Action |
| --- | --- |
| `↑` / `↓` | Select an agent |
| `w` | **Whip**: boost the selected agent's priority (press again for more, up to x8) |
| `c` | Calm: remove the whip |
| `x` | **Incinerate** the selected agent now and spawn a replacement |
| `a` | Turn auto-incinerate on / off |
| `k` | Cull: retire the agents the culler proposed (see Git keeper and culling) |
| `u` | Undo the last cull |
| `q` | Quit (stops all agents) |

## What you see

- **Status**: `idle` (no task), `working`, `stuck` (no output for a while), `failed` (could not launch).
- **Time**: time on the current task. **Speed**: work units per second over the last 5 seconds (1 unit ≈ 1 token ≈ 4 characters of output).
- **Budget**: this agent's share of the shared rate budget. **On-task**: how well recent output matches the task.
- **Agent#2** means the second incarnation: the first one was incinerated.

## How it works

**Whip.** All running agents share one rate budget (`total_rate` units/sec).
Each agent has a weight, normally 1. A whip doubles it (x2, x4, x8) for
`whip_seconds`, so that agent gets a bigger slice and everyone else a smaller one.
For real processes the whip also raises the Windows process priority
(Above Normal, then High) and writes the new budget to a small control file
(`AGENT_CONTROL_FILE`) that an agent can read to pace itself.

**Auto-incinerate.** Every quarter second each agent is checked against the
thresholds in the config:

| Reason | Rule |
| --- | --- |
| timeout | on the task longer than `max_task_seconds` |
| stuck | no output for `kill_stuck_after_seconds` |
| too slow | speed below `min_throughput` (or below `min_efficiency` × its budget) for `slow_grace_seconds` |
| off-task | fewer than `min_relevance` of the last `relevance_window` lines match the task, `relevance_strikes` checks in a row |
| wrong output | a line matches the task's `forbid_regex` |
| crash | the process exits with a non-zero code |

The agent is killed and a fresh one starts in the same role on the same task,
continuing from the last reported progress and checkpoint. After `max_respawns`
automatic replacements the task is dropped, so nothing loops forever.

**Event log.** Every kill, replacement and whip is shown with its reason and
also saved to `logs/events.jsonl`.

## Using your own agents

Copy `agents.example.toml` to `agents.toml`, edit it, and run:

```powershell
python -m agentwhip
```

To try the example file as-is (two small real processes, one hangs and gets replaced):

```powershell
python -m agentwhip --config agents.example.toml
```

### Assumptions (change these to fit how your agents really run)

- **An agent is a command-line program.** The `subprocess` adapter starts your
  `command` once per task and reads what it prints. The task text is passed in
  through `{task}` in the command and the `AGENT_TASK` environment variable.
  Exit code 0 means "task done".
- **Output is the health signal.** Speed is measured from printed text; silence means stuck.
- **"Wrong output" is a keyword match by default.** A line counts as on-task if it
  contains one of the task's `keywords` (default: the words of the task title) or
  matches `expect_regex`. This is cheap but crude, so pick keywords with care.
  For a smarter check, set `[judge] command` to a script that asks an LLM and
  prints a 0 to 1 score (see `examples/judge_example.py` for the format).
- **Resuming is cooperative.** A replacement gets `{checkpoint}` and `{progress}`
  (also `AGENT_CHECKPOINT`, `AGENT_PROGRESS`). Agents that print `@@progress 0.4`
  and `@@checkpoint some text` can pick up where the last one stopped; agents that
  don't simply start the task again. See `examples/echo_agent.py`.
- **The budget is advisory for real agents.** The dashboard cannot throttle
  someone else's API calls. It raises OS priority and publishes the budget; an
  agent has to read the control file to obey it. In the demo the budget is enforced.

Agents that are not command-line programs (an HTTP service, a queue worker) need
a new adapter: a small class with `start`, `poll`, `set_allocation` and `kill`
in `agentwhip/adapters.py`.

## Tasks from Plane

Add a `[plane]` section to your config and the agents take their tasks from a
Plane project instead of from the config file. The Plane link only dispatches;
the dashboard still runs, watches, whips and replaces the agents.

Try it with a pretend project (no account needed):

```powershell
python -m agentwhip --config agents.plane-demo.toml
```

For a real project:

1. In Plane, open Profile Settings, Personal Access Tokens, and add a token.
2. Put it in an environment variable. Do not put it in the config file.
   ```powershell
   $env:PLANE_API_KEY = "paste-your-token-here"
   ```
3. In `[plane]`, set `fake = false`, `workspace` (the slug in your Plane URLs) and
   `project_id` (in the project's URL).

How it decides:

- **Pickup:** every `poll_seconds` it reads the project's work items and takes
  those in a `backlog` or `unstarted` state.
- **Routing:** a label `agent:<Name>` picks that agent. Otherwise a label equal to
  an agent's `role` or one of its `handles` picks that pool of agents. Otherwise a
  matching word in the title. Otherwise `default_agent`, if set.
- **Hand-off:** the agent gets the item's name as `{task}`, its description as
  `{details}` and its id as `{ref}` (also `AGENT_DETAILS`, `AGENT_REF`).
- **Swarm:** every idle matching agent gets an item at once, up to `max_parallel`.
  Urgent items go first. Give several agents the same role to make a pool.
- **Dependencies:** a parent item waits for its sub-items. An item whose
  description has a line like `Depends on: #12, #15` waits for those items.
- **Reporting:** on pickup it moves the item to the first "started" state and
  comments who took it; when done, to the first "completed" state. If no agent
  matches, or an agent gives up, it comments once and leaves the item for you.

All settings are in the `[plane]` block of `agents.plane-demo.toml`.

## Adding agents by drag and drop

While the dashboard runs, open **http://127.0.0.1:8770** in your browser and drop
agent files on the page (or click it to choose them). Each one is checked,
added to the running dashboard and starts its tasks at once. No restart needed.

An agent file is TOML or JSON with the same settings as an `[[agents]]` entry.
`name` and `role` are required and the name must be new:

```toml
name = "Hooksmith"
role = "hook writer"
adapter = "mock"
tasks = ["Write three hooks for the next video"]
```

Put several `[[agents]]` tables in one file to add several at once. Examples are
in `examples/agents/`, including `broken-example.toml` to see an error.

- **Success:** a green line names the agents added and where the file was saved.
  They show "added here" in the list below, which refreshes every 2 seconds.
- **Errors:** a red line says why: wrong file type, broken TOML/JSON with line and
  column, missing name or role, an unknown setting, a subprocess agent without a
  command, or a name that already exists. Nothing is added from a file with an error.
- **Kept:** dropped files are saved in `agents.d/` next to your config and loaded
  again at every start. Delete a file there to remove that agent next time.
- **Safety:** the page only listens on this computer, and requests need a token
  that is written into the page, so other websites cannot add agents.

Options: `--drop-port 8771` for another port, `--no-drop` to turn it off.

## Trend watchdog and Obsidian notes

Add a `[watchdog]` section and a watchdog scans your niche on a timer, keeps
notes in your Obsidian vault, and adds an agent when the team has a gap.

Try it with sample data (no account needed; notes go to `runtime/demo-vault`):

```powershell
python -m agentwhip --config agents.watchdog-demo.toml
```

For real use, in `[watchdog]`: set `fake = false`, `vault` to your vault's folder,
`niche`, and add `[[watchdog.sources]]`. Two kinds of source work today:

- `rss`: any RSS or Atom feed. A YouTube channel's feed needs no key.
- `youtube_search`: most-viewed recent videos for a search. Needs a YouTube Data
  API key in the `YOUTUBE_API_KEY` environment variable.
- `agent_reach`: uses Agent Reach (`agent-reach.exe`, installed with uv). `query` searches
  a platform (`channel`, default `youtube`) and `videos` reads single links, both with view
  and like counts and no API key. If Agent Reach is rate-limited, that scan notes it and the
  other sources carry on.

TikTok and Instagram have no open feed for this, so they are not read directly.

**Notes.** One note per finding in `Viral Research/Formats`, `Topics` or
`Breakouts`. Each has the same properties (title, type, tags, keywords, created,
updated, seen) and the same sections (summary, why it works, evidence with source
links, how to use it, related notes). A finding that matches an existing note adds
its new evidence to that note instead of making a second one. `Index.md` lists
everything; `Log/` has one entry per scan. The watchdog only writes inside its
own folder.

**Analysis.** With `analyser = "auto"` it uses Claude when you are signed in
(`ant auth login`, or `ANTHROPIC_API_KEY`), and otherwise a simple built-in
analyser that spots repeated title openers, repeated subjects and view outliers.

**When it adds an agent.** You list the kinds of agent it may add under
`[[watchdog.capabilities]]`, each with keywords, a role and a purpose. The rule:
a capability gets an agent when at least `min_evidence` different findings called
for it within `window_days` and no current agent covers it.

**Safeguards.** `max_agents` (total cap), `max_spawned` (cap on watchdog-made
agents), `spawn_cooldown_minutes`, one agent per capability, and it can never
create a kind of agent you did not list. `spawn_mode = "propose"` makes it write
the proposal down and create nothing. Every decision, with its reason and the
notes behind it, is in `Viral Research/Agents/Spawn log.md`.

## Git keeper and culling

Two helpers that keep the workspace clean. Both are off until you add their
section to the config.

**Assumptions** (change them if they do not fit): your code is in a Git
repository; Git is reached through the official Git MCP server
(`mcp-server-git`), started as a child process and limited to that one
repository; your agents are the ones this dashboard runs.

One-time setup:

```powershell
pip install mcp-server-git mcp
```

### Save points, rollback and the archive

Run these from this folder (replace the path with your repository):

```powershell
python -m agentwhip.gitkeeper --repo "C:\path\to\repo" save "before refactor"
```

| Command | What it does |
| --- | --- |
| `save "reason"` | commits your changes (if any) and makes a branch `savepoint/<time>-<reason>` |
| `savepoints` | lists save points, with whether the check passed |
| `rollback savepoint/...` | shows the plan. Add `--yes` to do it: your work is saved first, then you are moved to a **new** branch `restore/...` that starts at the save point. Your old branch is not touched. |
| `archive` | lists old files: unchanged for 90 days (`--days`) and not mentioned by any other file. Add `--yes` to move them out. `--paths old/ a.py` picks files yourself. |
| `unarchive <batch>` | puts an archive batch back |
| `undo` | reverses the last rollback or archive (add `--yes`) |
| `log` | everything the keeper did |

The archive is a separate folder beside the repository, `<repo>-archive/<date-time>/`,
so it never shows up in your working tree or in Git. Files there are read-only,
and each batch has a `MANIFEST.json` (what, why, checksum) and a `README.txt`
saying how to put it back. A save point is made before every archive, so the
files are also in Git.

Inside the dashboard, add:

```toml
[gitkeeper]
repo = 'C:\path\to\repo'
savepoint_minutes = 30          # automatic save point when there are changes
check = "python -m pytest -q"   # optional: marks save points good or bad
stale_days = 90
```

It then makes save points on its own, and when the check fails it **suggests**
the rollback command for the last good save point. It never rolls back or
archives by itself.

### Culling redundant agents

```toml
[cull]
mode = "propose"        # or "auto", or "off"
idle_minutes = 10
max_failed_kills = 4
min_per_role = 1
max_culls_per_hour = 3
protect = ["Scout"]
```

| Rule | When |
| --- | --- |
| twin | two agents with the same role, command and tasks. The one that finished less goes; its waiting tasks move to the twin. |
| idle | nothing to do for `idle_minutes` while another agent covers the role |
| burner | incinerated `max_failed_kills` times without finishing anything |

In `propose` mode the event log shows `PROPOSE` and nothing happens until you
press **k**. Retiring stops the agent's process and parks it (status `retired`);
press **u** to bring back the last one, with the tasks its twin has not started.
It never takes the last agent of a role, a protected agent, or one you brought
back. Every proposal, cull and restore goes to `logs/culls.jsonl`.

## Sending jobs, dry runs and reviewing videos

While the dashboard runs, every command can go through it. Three worker agents
take the jobs: **Runner** (commands), **Producer** (video renders), **Animator**
(rigging and animation, see below) and **DryRun** (simulations). Each job shows in the agent table and event log, and its output
streams back to the terminal that sent it.

```powershell
python -m agentwhip.send --title "Check disk" -- powershell -NoProfile -Command "Get-PSDrive C"
"Get-ChildItem videos" | python -m agentwhip.send --ps -
python -m agentwhip.send --role video --title "render short04" -- python shorts/pipeline.py videos/short04
python -m agentwhip.send --timeout 60 -- python slow_script.py
```

Add `--dry-run` to see what a job **would** do, step by step, without running
anything. Risky steps (deletes, overwrites, pushes, network calls) are flagged:

```powershell
python -m agentwhip.send --dry-run -- git push origin main
```

`send` exits with the job's own exit code, or 3 if no dashboard picked the job
up. Jobs and their logs are in `inbox/` and `outbox/` (not in Git).

**Review page.** The dashboard also serves http://127.0.0.1:8771 (only on this
PC). It shows every Short in `videos/` with a player, the narration, a chat box
for change requests and **Yes, upload it** / **No** buttons. Decisions are kept
in `videos/<name>/review.json`. Scripts check them before uploading:

```powershell
python -m agentwhip.review check videos/short02      # exit 0 only if approved
python -m agentwhip.review reply videos/short02 "Done: eyes appear sooner"
python -m agentwhip.review status videos/short02 scheduled "Thu 17 Dec"
```

Options: `--review-port 8771`, `--no-review`, `--no-inbox`.

**Pressing No starts a full new version, never a patch.** The review page queues
`shorts/redo.py` for the **Writer** agent, and the card shows "Making a new version":

1. The old version's files move to `videos/<name>/versions/vN/` (nothing is deleted).
2. The Runner re-watches the reference videos: `shorts/references.py` puts each
   reference video's transcript into its note in the Obsidian vault
   (`C:\Hellspace\Viral Research\Videos`), using the free youtube-transcript-api in
   `vendor/transcripts`.
3. The Writer (Claude, through the `claude` command) reads the vault's style notes,
   "What performs best", the transcripts, every earlier version and all your
   comments, and writes a new story. Its hook and title are scored; a weak or broken
   result gets one rewrite told exactly what was wrong.
4. The Producer records the narration and renders the video from the start (with the Animator).
5. The card goes back to "Waiting for you" with a note on what changed. No again
   repeats the loop; Yes lets the daily task schedule it.

If a stage fails, the old version is put back and the card says which stage failed;
press No to try again. Test the writing part alone with
`python shorts/redo.py videos/short02 --no-render` (while the dashboard runs).

## How a Short is made (and the Animator)

`shorts/pipeline.py` runs four stages. The Producer agent runs the pipeline and hands
the middle stage to the **Animator** agent (role `animation`):

1. **Narration.** `videos/<name>/voice/lineN.mp3` (ElevenLabs) if they are there, else the
   free Windows voice (`shorts/voice.py`).
2. **Set** (`shorts/build_scene.py`, Producer). A 1080x1920 dungeon with brick-and-stone
   materials, torch light with flicker, fog, glow and depth of field. One shot per narration
   line, timed to the voice; sound effects, ambience and music from `shorts/sfx/`.
3. **Animator** (`shorts/animate.py`). Rigs every character (hips, spine, head, arms, legs)
   and animates them: walks and runs, breathing, sway, look-arounds, heads that turn to whoever
   matters, talk gestures and nods, and a posture for each mood. Each face is 2D: brows, eyes,
   pupils, blinking lids and six mouths (flat, smile, frown, open, o, grit), switched to match
   the mood, with lip flap while talking. Then it checks its work and writes
   `animation_report.json`: every character on screen must move, blink in any shot over
   3 seconds, and show the face its mood asks for. If not, the render does not start.
4. **Render** (`shorts/render.py`, Producer). Cuts the shots together, draws sharp
   word-by-word captions (key words in yellow) and writes `short.mp4`. Every frame is saved
   in `frames/` first, so a render that gets stopped carries on from the last saved frame when
   it is sent again; the frames are deleted once the MP4 is made.
   `--stills` renders one picture per shot instead, for a quick check.

A story is `videos/<name>/story.json`: 8-12 lines, each picking a shot and a mood:

```json
{"text": "Then the far torches died one by one...", "shot": "dark", "with": ["brother"],
 "mood": {"hero": "shocked", "brother": "scared"}, "caption": "ROWAN"}
```

Shots: hall, walk, talk, square (safe room with a crystal and villagers), stairs_down,
stairs_run, dark (a shade comes out of the dark), gate, closeup, eyes. Moods: neutral,
happy, sad, scared, shocked, angry, determined. The shot library is `shorts/shots.py`.

Paid sounds are made by Claude through the connectors (agentwhip jobs cannot call them) and
saved as files, so renders themselves never spend credits. The sound library in `shorts/sfx/`
is shared by every Short.

## Credit budgets and the Pause button

Paid tools (3D AI Studio, ElevenLabs, vidIQ, OpenArt) are checked before every call by a
Claude Code hook in `~/.claude/settings.json`, which runs `agentwhip/credits.py hook`. It works in
every Claude session and scheduled task, and takes effect in sessions started after it was added.

- **Budget per video.** Spending counts for the "current video". The pipeline and the redo
  step set it themselves; by hand: `python -m agentwhip.credits use short04`. A call that would
  take that video over its budget for a service is blocked, and Claude is told to stop and ask you.
- **Warnings.** Once a video has used 80% of a budget, the review page shows a yellow warning
  on its card and Claude gets a warning message. At 100% the card turns red: "Budget reached".
- **Pause.** The button at the top of the review page (http://127.0.0.1:8771) pauses all credit
  use; the bar turns red until you press **Resume**. By command: `python -m agentwhip.credits pause`
  and `... resume`.

Change the defaults and the 80% threshold in `credits.toml` (no restart needed). Raise one
video's budget with `python -m agentwhip.credits budget short04 3daistudio 80`, and see
everything with `python -m agentwhip.credits status`. The record is in `credits/ledger.jsonl`.

Costs are estimates written down before each call: the connector's published price where it
gives one (3D AI Studio sound effects, vidIQ video), the characters sent for ElevenLabs speech,
otherwise the estimate in `credits.toml`. Price quotes (`estimate_only`, `quoteOnly`, no
`confirm_cost`) and free calls (balances, lists, stats) are never counted or blocked.

## The Auditor (YouTube pacing and blocks)

Every YouTube request any agent makes goes through one gate, `agentwhip/auditor.py`. It keeps
the agents well within YouTube's limits and stops when YouTube says stop. It does not solve
CAPTCHAs, pretend to be a person, or switch tools to get round a block.

- **Two lanes.** *public*: everything unofficial from this PC (caption pages, oEmbed, RSS,
  Agent Reach / yt-dlp), one shared lane and one shared pause. *official*: the YouTube Data
  API, counted in quota units (search 100, a video's details 1).
- **Pacing.** At most 40 public requests an hour for all agents together, at least 20 s apart
  plus a random 0-25 s, so agents never fire in a burst. The official lane uses at most 80% of
  its 10,000 daily units.
- **Blocks.** A 429, a 403, IpBlocked, a rate limit, or a CAPTCHA / "confirm you're not a bot"
  pauses the whole public lane: 30 min, doubling with each new block (up to 24 h). A wait that
  YouTube or Agent Reach names is honoured. Five failures in the last ten requests double the
  spacing for an hour.
- **Recovery.** Timeouts, dropped connections and 5xx answers are retried 3 times with
  exponential backoff. Blocks are never retried. The only fallback is the official API (the
  watchdog's Agent Reach search falls back to it when `YOUTUBE_API_KEY` is set). Captions of
  other people's videos have no official fallback, so reference fetching waits.
- **Flow health.** In the dashboard it warns when a job prints nothing for 15 min and stops it
  at 45 min (120 min for video and animation renders), so the queue keeps moving. A job whose
  title failed 3 times in a row is held in `inbox/held`, and its sender is told why. Move the
  file back to `inbox/` once the cause is fixed.
- **When YouTube blocks or asks for a check,** a red panel at the top of the review page says
  what YouTube said and what to do. "Open YouTube" opens it in your browser; "I've checked,
  try again" makes ONE test request. If it works, the agents continue by themselves. If not,
  the pause starts again, longer. A check passed in your browser often does not unblock the
  tools, because YouTube blocks this PC's address for a while; then waiting is the fix.

Settings: `auditor.toml` (changes apply on the next request). Every decision, with its reason,
is in `logs/auditor.md` and in the dashboard's event log as AUDIT lines.

```powershell
python -m agentwhip.auditor status
```

```powershell
python -m agentwhip.auditor log
```

```powershell
python -m agentwhip.auditor resume public
```

## Testing without the screen

```powershell
python -m agentwhip --demo --headless 60 --fast
```

Prints the event log for 60 simulated seconds and exits.

## Files

| File | What it is |
| --- | --- |
| `agents.demo.toml` | the demo agents and thresholds |
| `agents.example.toml` | template for real agents, every setting explained |
| `agentwhip/manager.py` | budget, whip, checks, incinerate and replace, event log |
| `agentwhip/adapters.py` | mock adapter and subprocess adapter |
| `agentwhip/judge.py` | on-task scoring (keywords, optional LLM judge) |
| `agentwhip/app.py` | the screen |
| `agentwhip/gitkeeper.py` | save points, rollback, archive, through the Git MCP server |
| `agentwhip/culler.py` | finds and retires redundant agents |

## YouTube skills (third party)

Eleven Claude Code skills from [youtube-agent-skill](https://github.com/jakeschincariol/youtube-agent-skill)
by Jake Schincariol, MIT licence (`third_party/youtube-agent-skill/LICENSE`). They live in
`.claude/skills/`, so Claude Code opened in this folder can use `/yt-script`, `/yt-package`,
`/yt-retention`, `/yt-viral`, `/yt-shorts` and the rest. None of them publishes anything.

Fill in `third_party/youtube-agent-skill/templates/voice.md` and copy it to
`%USERPROFILE%\.claude\youtube\voice.md`: every skill reads it.

The six Python tools run on their own, for example:

```powershell
python .claude\skills\yt-script\hookscore.py --hook "your first line"
python .claude\skills\yt-package\title.py --title "your title" --thumb "THUMB TEXT"
```

`hookscore.py` is tuned for talking-head and how-to hooks (numbers, "you", stakes). Story-style
Shorts hooks score low on it by design, so read its score as a hint, not a verdict.

## More third-party skills (added 2026-12-17)

Eight more skill sets from open-source repositories, in `.claude/skills/`. Each folder keeps its
`LICENSE` and a `SOURCE.md` with the repository, the commit copied and any change made here.
None of them publishes anything, and none of their scripts was run when they were added.

| Skill | For | Source and licence |
| --- | --- | --- |
| `in-this-town-story` | Writer: "In this town" / "In this world" scripts, with `check.mjs` (Node 18+) | [viewgum/in-this-town-story-skill](https://github.com/viewgum/in-this-town-story-skill), CC BY 4.0, by ViewGum |
| `rules-horror-story` | Writer: rules horror scripts, with `check.mjs` (Node 18+) | [viewgum/rules-horror-story-skill](https://github.com/viewgum/rules-horror-story-skill), CC BY 4.0, by ViewGum |
| `storytelling-hooks` | Writer: hooks built on six storytelling levers | [yaxeen/storytelling-skills](https://github.com/yaxeen/storytelling-skills), MIT, by Muhammad Yasin |
| `ffmpeg-skill` | Cutter and Producer: local FFmpeg edits, 9:16 exports, loudness and checks (FFmpeg 6.1+, Python 3.10+) | [kajisho5/ffmpeg-skill](https://github.com/kajisho5/ffmpeg-skill), MIT, by kajisho5 |
| `caption-and-hashtags` | TikTok and Reels roles: caption, hashtags and first comment | [Ootto-AI/claude-content-skills](https://github.com/Ootto-AI/claude-content-skills), MIT, by Ootto (advert removed) |
| `systematic-debugging` | Every agent: find the root cause before fixing (see CLAUDE.md) | [obra/superpowers](https://github.com/obra/superpowers), MIT, by Jesse Vincent |
| `blender-core`, `blender-animation`, `blender-camera-framing`, `blender-rendering` | Animator, Pixel and Producer. **Text only**: their scripts are not installed yet. They need Blender 5.2 LTS or 5.3 | [EL4CTEO/blender-skills](https://github.com/EL4CTEO/blender-skills), MIT, by EL4CTEO |
| `animate-roblox-characters` | Animator: R6/R15 Roblox animation. **Text only**: its scripts and assets are not installed yet. It needs Blender 4.5+, a Blender MCP server and Pillow | [dillydog580/animate-roblox-characters](https://github.com/dillydog580/animate-roblox-characters), MIT, by Roblox Animation Skill Contributors |

### Blotato ContentSkills (added 2026-12-17)

Two skills from [blotato/contentskills](https://github.com/blotato/contentskills) at commit `003a60a6`, MIT, by Blotato. They were changed to read the brief from `brand-brief.md` in this folder instead of the ContentSkills server, and their Blotato scheduling hand-offs were removed (see each `SOURCE.md`). They were picked by running them on short01 and short02; the reports are in `third_party\skills\_contentskills-tests\`.

| Skill | For | Notes |
| --- | --- | --- |
| `post-grader` | Writer, before a script goes to the Producer; TikTok and Reels roles for captions | Scores a hook out of 10 (hook is 50%) with the top 3 fixes. Unlike `hookscore.py`, it reads story hooks fairly. It marks fiction down on polarity and share-worthiness, so read 7+ as good for a story |
| `post-writer` | TikTok and Reels roles | Caption under the platform's hashtag limit that doesn't give away the twist; runs `post-grader` on it. Use with `caption-and-hashtags` for the first comment and alt text |

`brand-brief.md` was drafted from this project's files; lines marked **(guess)** need checking. Tested and not installed: `viral-hooks` (for business posts; repeats `storytelling-hooks` on stories), `repurpose` (always writes LinkedIn and X posts, and its 8/10 gate can't pass on fiction), `brand-brief` (its interview rewrites the whole brief from a template and drops the notes in it). Their adapted copies stay in `third_party\skills\`.

The remote tools that added them cannot write inside `.claude`, so they were delivered to
`third_party\skills\`. Copy them into place once, from this folder:

```powershell
Get-ChildItem third_party\skills -Directory | Where-Object Name -notin 'viral-hooks','repurpose','brand-brief','_contentskills-tests' | Copy-Item -Destination .claude\skills -Recurse -Force
```

Story checkers on their own:

```powershell
node .claude\skills\in-this-town-story\check.mjs --seconds 60 my-script.txt
node .claude\skills\rules-horror-story\check.mjs --seconds 60 my-script.txt
```

The two viewgum skills are licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/):
credit ViewGum and link the repository when you share them; they are used here unchanged.

## Platforms (Agent Reach)

The review page has a **Platforms** section: YouTube, Twitter/X, Reddit, Instagram, Facebook,
Bilibili, Xiaohongshu, GitHub and Web, each with its status. Agent Reach only reads; it never posts.

- **Connect** installs what a platform needs (Node and OpenCLI for the sign-in platforms, kept
  under `~/.agent-reach/tools`). The first time, Agent Reach's own Chrome window opens the Chrome
  Web Store: click **Add to Chrome** there for the OpenCLI extension.
- **Sign in** opens the platform's own login page in that Chrome window. You sign in there; then
  press **I've signed in**. No password is ever typed into the page or stored by these tools; the
  session stays in Agent Reach's Chrome profile (`~/.agent-reach/browser/profile`).
- **Test** runs a live check (YouTube's goes through the Auditor). **Sign out** forgets the session.
- Agent Reach's browser is CloakBrowser (the owner's choice; set with `agent-reach browser setup --retry-cloak`).
  If its setup fails with CERTIFICATE_VERIFY_FAILED, set
  `$env:SSL_CERT_FILE = "$env:APPDATA\uv\tools\agent-reach\Lib\site-packages\certifi\cacert.pem"` in that window first.

Monitoring: the Trend Watchdog searches Reddit, Twitter/X and Instagram once per scan
(`agents.watchdog.toml`). Reading on request: any job can run `agent-reach <platform> <action>`.
From the command line: `python -m agentwhip.platforms status`.

## Links, Characters, Miniseries and Revenue (review page)

- **Links**: paste account or video links (YouTube, TikTok, Instagram, Twitter/X, Reddit, Facebook and any other
  site). Each gets a note in `C:\Hellspace\Viral Research\Links\Accounts|Videos` (frontmatter: url, type, platform,
  date_added, status; plus a "My notes" section) and a Writer job, `shorts/replicate.py`: research through Agent Reach,
  then an original script in your style, written into the note and `runtime/links/<id>/story.json`.
  Queue: `runtime/links.json` (`python -m agentwhip.links`). Statuses: queued, researching, writing, done, needs
  sign-in, failed (Retry).
- **Characters**: name, role description and 3D model (.glb best; .gltf, .fbx, .obj, .blend) per character, in
  `characters/`. The project reads `characters/characters.json`; model files stay out of git. Episodes use the roles.
- **Miniseries**: drop series bibles (.md, .txt, .docx, .json). Each is saved in `series/<id>/`; "Make episodes"
  queues `shorts/episode.py` for the Writer per episode, which writes `videos/<id>-eNN/story.json` and queues its render
  for the Producer. Progress (writing, waiting to render, rendering %, ready) shows per episode.
- **Revenue**: posted Shorts show YouTube estimated revenue from Metricool, with its period, from `runtime/revenue.json`
  (`python -m agentwhip.revenue save <file>`; Claude fetches it through the Metricool connector). No TikTok revenue.

The Writer's jobs use the `claude` command: sign it in once (`claude`, then `/login`) or they fail with that reason.

## Revenue swarm (`agentwhip/swarm`, settings in `swarm.toml`)

Learns from your own posted videos and feeds what wins back into every writer. It runs on the dashboard
(SWARM lines in the event log) whenever new numbers arrive, and every `cycle_hours`.

- **Collector** (`data.py`): YouTube and TikTok numbers from Metricool (`runtime/performance.json`), each joined to
  the Short it came from (title or YouTube id) and described as features: hook, title, length, shots, publish time.
- **Ranker** (`rank.py`): views, watch time and full-watch rate until 3+ videos have revenue; then revenue and revenue
  per 1,000 views. Videos under 100 views are left out. The top third are the winners.
- **Analyst** (`patterns.py`): what the winners share that the others don't, with the evidence.
- **Keeper** (`knowledge.py`): the shared knowledge base, `runtime/knowledge.json` and the vault note
  `Viral Research/Performance/My winners.md`. Rules found again get stronger; rules that stop winning fade and retire.
  Redo, link replication and miniseries episodes all put this brief in their prompt.
- **Strategist** (`strategist.py`): once there are 2+ winners, writes and renders `new_shorts_per_day` new Shorts
  built on them (`shorts/swarm_short.py`); they wait on the review page for your Yes like every other Short.

Numbers arrive daily from the scheduled task "Revenue swarm: daily Metricool numbers" (07:00), which runs
`python -m agentwhip.swarm save runtime/metricool-latest.json`. Also: `python -m agentwhip.swarm cycle | brief | status`.
