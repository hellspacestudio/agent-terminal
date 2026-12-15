"""The video pipeline in one command, for agentwhip's Producer agent.

    python -m agentwhip.send --role video --title "short02 stills" -- python shorts/pipeline.py videos/short02 --stills
    python -m agentwhip.send --role video --title "short02 render" -- python shorts/pipeline.py videos/short02

Steps: narration (ElevenLabs files in voice/lineN.mp3 if they are there, else the free Windows
voice), then Blender in three stages: build_scene.py (set, cameras, captions, sound), the Animator
agent (animate.py: rigs, motion, 2D faces, liveliness check) and render.py (stills or the MP4).
Prints @@progress lines so the dashboard shows how far it is. Free tools only.
"""
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"


FRAMES = [745]                                       # updated from timing.json once the set is built


def run(args, lo=0.15, hi=1.0) -> None:
    print("$ " + " ".join(str(a) for a in args), flush=True)
    p = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", bufsize=1)
    for line in p.stdout:
        line = line.rstrip()
        if "Append frame" in line:                      # Blender: "Video append frame N"
            try:
                frame = int(line.rsplit(" ", 1)[1])
                print(f"@@progress {lo + (hi - lo) * min(1.0, frame / FRAMES[0]):.3f}", flush=True)
            except ValueError:
                pass
        print(line, flush=True)
    if p.wait():
        sys.exit(f"step failed with exit code {p.returncode}: {args[0]}")


def animate(folder: Path) -> None:
    """Hand the scene to the Animator agent; do it here if no dashboard is running."""
    cmd = [BLENDER, "-b", folder / "scene.blend", "--python-exit-code", "1", "-P", HERE / "animate.py", "--", folder]
    send = [sys.executable, "-m", "agentwhip.send", "--role", "animation", "--title", f"{folder.name} animate", "--"] + cmd
    print("$ " + " ".join(str(a) for a in send), flush=True)
    r = subprocess.run([str(a) for a in send], cwd=HERE.parent)
    if r.returncode == 3:
        print("WARNING: no dashboard picked up the Animator job, animating here instead", flush=True)
        run(cmd)
    elif r.returncode:
        report = folder / "animation_report.json"
        why = ""
        if report.exists():
            why = "; ".join(json.loads(report.read_text(encoding="utf-8")).get("problems", [])[:5])
        sys.exit(f"the Animator rejected the scene (exit {r.returncode}): {why or 'see its log'}")


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    subprocess.run([sys.executable, "-I", str(HERE.parent / "agentwhip" / "credits.py"), "use", folder.name])  # paid tools now count for this video
    stills = "--stills" in sys.argv[2:]
    story = folder / "story.json"
    voiced = (folder / "voice").is_dir() and any((folder / "voice").glob("line*.mp3"))
    if story.exists() and not voiced and not (folder / "line1.wav").exists():
        run([sys.executable, "-I", HERE / "voice.py", folder, story])     # free Windows voice fallback
    print("@@progress 0.05", flush=True)
    run([BLENDER, "-b", "--python-exit-code", "1", "-P", HERE / "build_scene.py", "--", folder])
    FRAMES[0] = json.loads((folder / "timing.json").read_text(encoding="utf-8"))["frame_end"]
    print("@@progress 0.12", flush=True)
    animate(folder)
    print("@@progress 0.2", flush=True)
    if stills:
        FRAMES[0] = json.loads((folder / "timing.json").read_text(encoding="utf-8"))["shots"][-1]["end"]
    run([BLENDER, "-b", folder / "animated.blend", "--python-exit-code", "1", "-P", HERE / "render.py", "--", folder]
        + (["--stills"] if stills else []), lo=0.2)
    out = folder / ("still1.png" if stills else "short.mp4")
    if not out.exists():
        sys.exit(f"Blender finished but {out.name} is missing")
    print(f"@@progress 1.0\nOUTPUT {out}", flush=True)


if __name__ == "__main__":
    main()
