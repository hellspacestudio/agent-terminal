# Agent room (Blender scene + clickable web page)

A top-down room with six placeholder robot agents. In the browser, left-click an
agent to whip it and right-click to burn it; a replacement appears afterwards.

## Files

| File | What it is |
| --- | --- |
| `../blender/build_agent_room.py` | One Blender script that builds the room, agents, both animations, and can export |
| `../blender/agent_room.blend` | The scene the script produced, saved |
| `agent_room.glb` | The exported scene with five animation clips |
| `index.html` | The web page: loads the .glb and handles the clicks |

## Reproduce it

### 1. Build the scene in Blender (tested on Blender 5.3)

1. Open Blender. Go to the **Scripting** tab.
2. **Text > Open**, pick `blender/build_agent_room.py`, press **Run Script** (Alt+P).
3. A new scene called **AgentRoom** appears. Your other scenes are untouched.
   Re-running the script rebuilds only that scene.
4. Press **Numpad 0** for the top-down camera, then **Space** to play:
   - frames 1 to 25: Scout types
   - frames 30 to 66: whip crack and pain reaction
   - frames 70 to 136: panic, then fire consumes Scout and leaves ash
   - frames 142 to 160: a replacement pops in

### 2. Export for the web

In Blender's Python console (Scripting tab), after running the script:

```python
import bpy
bpy.data.texts["build_agent_room.py"].as_module().export_glb(r"C:\path\to\room3d\agent_room.glb")
```

Or by hand: **File > Export > glTF 2.0**, format **GLB**, and under **Animation**
set **Animation mode: NLA Tracks** and tick **Set all glTF Animation starting at 0**.

### 3. Run the web page

The page must be served by a web server (browsers block loading the model from a
plain file). In PowerShell, from this folder:

```powershell
python -m http.server 8765
```

Then open http://localhost:8765 in a browser.

## What the agents do

- **Rig:** every agent has its own armature: `Root > Body > Head`, and
  `Body > UpperL > ForeL` / `UpperR > ForeR` for the arms. Each mesh part follows
  exactly one bone (rigid skinning, since they are robots). Bone names end in the
  agent's name (`Body_Scout`) so every name in the file is unique.
- **Typing (`AgentType`):** a 1-second loop that plays by default. Forearms tap in
  turn, the head follows the screen.
- **Pain (`AgentHit`):** when the lash lands the agent jolts up, arches back with
  its arms flung out, then doubles over and shudders before straightening back to
  the keyboard. The page adds a red flash, a whip crack and a short yelp.
- **Burn (`AgentBurn`):** arms flail overhead and the head shakes, then the agent
  slumps and shrinks into the ash while a robot scream and fire crackle play.
- **Sound** is synthesised in the page with the Web Audio API (functions
  `sfxCrack`, `sfxYelp`, `sfxScream` in `index.html`), so there are no audio files.
  Each agent screams at its own pitch. The **Sound on/off** button mutes it.

## Watchdog and shift commander

The agents are placeholders, so the page gives each one **simulated** readings:
speed (words per minute), efficiency (% useful output) and error rate (%). Now and
then one develops a fault. The numbers show on each agent's card.

**Watchdog** checks every agent once a second and incinerates it automatically if
it fails any check for the whole grace period:

| Condition | Check | Default |
|---|---|---|
| Slow | speed below `minSpeed` | 25 wpm |
| Inefficient | useful output below `minEfficiency` | 50% |
| Malfunctioning | error rate above `maxErrors` | 30% |

Guards against mistakes: no checks for `warmup` (8 s) after an agent starts, the
same check must fail for `grace` (6 s) in a row, readings are smoothed, and an
agent is not judged while it recovers from a whipping.

**Shift commander** (the red robot with the cap) patrols the aisle. When an agent
has been slow or inefficient for `commanderDelay` (2 s) it walks over and whips it.
A whipping:

1. may cure the fault (`whipCuresSlow` 75%, `whipCuresInefficient` 50%, never a malfunction),
2. makes the agent 20% faster for 12 seconds,
3. restarts the agent's grace period, so it gets a second chance.

The commander whips an agent at most `commanderMaxWhips` (2) times per bad spell;
after that the watchdog takes over. Malfunctions go straight to the watchdog.

**Handoff.** Each agent works through a task (0 to 100%, shown on its card). When
an agent is incinerated, by the watchdog or by hand, it leaves a handoff for its
replacement: how far the task got and what killed it. The replacement resumes at
that percentage instead of 0%, is `handoffLesson` (10%) better at whatever killed
its predecessor, and takes longer to develop a fault. Switch it off with `handoff`
or the checkbox in the panel.

Change the thresholds in the **Watchdog** panel on the page (saved in your browser),
or edit `WATCHDOG_DEFAULTS` near the top of the script in `index.html`. The panel
also has buttons to break a random agent so you can watch it work.

## Growth and departments

The room starts with six agents and grows on its own. The trigger is finished
tasks: every `tasksPerHire` of them (default 4) one agent is hired into the
busiest department, up to `maxAgents` (default 12).

- **Gradual:** the east wall slides out as work gets done. It creeps a little
  with each finished task and completes the new bay when the hire arrives. The
  camera and the card bar follow.
- **Departments:** at `deptAt` agents (default 8) everyone is re-seated by
  department. Each department gets a tinted, named floor area and its own section
  of cards under the room. A department needs `deptMin` members (default 2);
  smaller ones share "General".
- **Stable:** desks glide to their new seats with their agent. Tasks, health,
  whipping, burning, handoffs, the watchdog and the commander carry on unchanged.

Tune it in the Growth panel (top left), or in `GROWTH_DEFAULTS` near the top of
the script in `index.html`. Which roles form which department is the
`DEPARTMENTS` list right below it. This all happens in the web page; the Blender
file still holds the original six-desk room.

## The look

The room is a dark-fantasy dungeon chamber: flagstone floor with mossy slabs,
stone-block walls, four braziers, four wall torches, a standing torch, bone
piles, a bookcase of tomes with a skull, and a blood-red runner. Desks carry a
candle, a goblet and parchment. Cold moonlight from above keeps the agents
readable; the fires add warm, flickering light. It is all in `build_room` and
the palette at the top of `build()` in the script.

## How it is put together

- **Everything is keyframed, nothing is simulated.** Blender's particle and smoke
  fire cannot be exported to the web, so the fire is ten teardrop meshes that
  flicker by scale, twelve embers that drift upward, and an ash pile that grows.
- **The whip** is a tapered tube skinned to a 9-bone chain. It swings in the
  horizontal plane (so the motion reads from above) with each bone snapping
  slightly later than the one before, which makes the travelling "crack".
- **One clip per NLA track name.** The script pushes every action onto a named
  NLA track; the glTF exporter merges tracks with the same name into one clip:
  `WhipCrack`, `FireBurn`, `AgentType`, `AgentHit`, `AgentBurn`, `AgentSpawn`,
  plus `CommanderIdle` and `CommanderWhip` for the shift commander (built by
  `build_commander` in the script; the page moves it around the room).
- **The effects and clips are authored once, on Scout.** The web page clones the
  whip and fire to whichever agent you click, and replays the four agent clips on
  that agent's rig by swapping `_Scout` for the agent's name in the clip's bone
  names. That works because all six rigs are identical and the clips only move
  bones, never the rig object.
- **Added in the web page, not in Blender:** the sounds, the red pain flash, the
  body turning black as it burns, the flickering orange light, the hover ring,
  and the respawn timing.

## Change things

- Agents, names, roles, colours and positions: the `AGENTS` list at the top of the script.
- Animation timing and poses: the keyframe lists in `build_whip`, `build_fire` and
  `animate_agent`. Poses are written per bone in degrees; `BASE` is the typing pose.
- After any change: run the script again, export again, reload the page.
