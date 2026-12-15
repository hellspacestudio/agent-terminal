# Style-conversion agent

Turns any short video into a production pack for a new, original video in a theme
you choose. The theme is one small file, so you can swap it at any time.

## What goes in, what comes out

**In:** a text file per video (its transcript, or a few lines describing what
happens) and a theme file.

**Out**, in `out/<theme>/<video>/`:

- `pack.md` - storyboard table, voiceover script, list of assets to make, and a
  title, caption and hashtags for YouTube Shorts, Instagram Reels and TikTok
- `pack.json` - the same data for other agents (editor, 3D/SFX) to read

## How it works

1. **Extract** - Claude reduces the source to a theme-free skeleton: hook, rule,
   beats, twist, pacing. No names, no wording.
2. **Convert** - Claude writes a new story from the skeleton and the theme. It
   never sees the source transcript in this step, only the skeleton.
3. **Check** - plain code compares the new script with the source. It fails the
   pack if more than 5% of 4-word phrases match, if more than 6 words in a row
   match, or if a name from the theme's `avoid` list appears. A failed pack is
   rewritten once, then marked FAILED.

## The auditor

After the three steps above, an auditor agent checks every pack before it is accepted.

1. **Swarm review** - four reviewers, each a separate Claude call with one angle
   (structure, theme, production, publishing), check the pack at the same time.
2. **Re-check** - if they find a blocker or major problem, the writer agent gets
   the findings and revises, and the same four reviewers check the revision.
   This repeats up to `--audit-rounds` times (default 2).
3. **Confirm** - a chief-auditor call to Claude reads the final pack and the whole
   review history, then accepts or rejects it and lists anything you must decide.
   The copy check is plain code and the model cannot overrule it.
4. **Evolve** - the chief auditor turns findings into general lessons for the
   agent that caused them. Lessons are saved in `out/lessons.json` and added to
   that agent's instructions on every later run. A repeated mistake reinforces
   the existing lesson instead of adding a duplicate.

Every audit is logged to `out/audit_log.jsonl`. To see whether the agents are
improving (acceptance rate, serious findings per video over time, top lessons):

```powershell
python -m styleconv.auditor
```

Each `pack.md` ends with an Audit section. Skip the auditor with `--no-audit`.
Change the reviewers by editing `ANGLES` in `styleconv/auditor.py`. An audited
video costs about seven to twelve Claude calls instead of two.

## Set up (once)

```powershell
pip install -r requirements.txt
```

The agent calls the Claude API, which needs a Claude Console account (separate
from claude.ai, billed per use). Sign in with `ant auth login`, or set an
`ANTHROPIC_API_KEY` environment variable.

## Run it

Try it offline first (canned answers, no account needed):

```powershell
python -m styleconv examples/lantern-town.txt --theme themes/roblox-dungeon-sao.toml --mock
```

Real run:

```powershell
python -m styleconv examples/lantern-town.txt --theme themes/roblox-dungeon-sao.toml
```

Several videos at once, in a different theme:

```powershell
python -m styleconv examples/lantern-town.txt my-other-video.txt --theme themes/deep-sea-station.toml
```

## Change the theme

Copy a file in `themes/`, edit it, and pass it with `--theme`. Nothing else changes.

| Key | Meaning |
|---|---|
| `name`, `setting`, `look`, `tone` | required |
| `characters`, `vocabulary` | optional lists the writer draws on |
| `opening_line` | optional phrase every video starts with |
| `avoid` | names and things that must never appear |

## Options

| Flag | Default | Meaning |
|---|---|---|
| `--out` | `out` | output folder |
| `--max-shared` | `0.05` | allowed share of 4-word phrases matching the source |
| `--max-run` | `6` | allowed run of consecutive matching words |
| `--retries` | `1` | rewrites after a failed check |
| `--effort` | `medium` | how hard the model thinks (`low` to `max`) |
| `--model` | `claude-opus-5-5` | Claude model |
| `--mock` | off | offline test run |

## Limits

- It takes text, not video files or links. Paste the transcript or describe the
  video yourself; it does not download from YouTube, TikTok or Instagram.
- The check catches copied wording, not copied ideas. Read each pack before you
  make the video.
- It produces the plan for a video, not the video.
