"""The video pipeline in one command, for agentwhip's Producer agent.

    python -m agentwhip.send --role video --title "short02 stills" -- python shorts/pipeline.py videos/short02 --stills
    python -m agentwhip.send --role video --title "short02 render" -- python shorts/pipeline.py videos/short02

Steps: narration with the free Windows voice (only when story.json is there and the
lines are not recorded yet), then Blender: test stills with --stills, else the full MP4.
Prints @@progress lines so the dashboard shows how far it is. Free tools only.
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BLENDER = r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"


def run(args) -> None:
    print("$ " + " ".join(str(a) for a in args), flush=True)
    p = subprocess.Popen([str(a) for a in args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, encoding="utf-8", errors="replace", bufsize=1)
    for line in p.stdout:
        line = line.rstrip()
        if "Append frame" in line:                      # Blender: "Video append frame N"
            try:
                frame = int(line.rsplit(" ", 1)[1])
                print(f"@@progress {0.15 + 0.85 * min(1.0, frame / 745):.3f}", flush=True)
            except ValueError:
                pass
        print(line, flush=True)
    if p.wait():
        sys.exit(f"step failed with exit code {p.returncode}: {args[0]}")


def main() -> None:
    folder = Path(sys.argv[1]).resolve()
    stills = "--stills" in sys.argv[2:]
    story = folder / "story.json"
    if story.exists() and not (folder / "line5.wav").exists():
        run([sys.executable, "-I", HERE / "voice.py", folder, story])
    print("@@progress 0.15", flush=True)
    run([BLENDER, "-b", "-P", HERE / "make_short.py", "--", folder] + (["--stills"] if stills else []))
    out = folder / ("still5.png" if stills else "short.mp4")
    if not out.exists():
        sys.exit(f"Blender finished but {out.name} is missing")
    print(f"@@progress 1.0\nOUTPUT {out}", flush=True)


if __name__ == "__main__":
    main()
