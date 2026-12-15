"""Records the narration for a Short with the free Windows voice.

    python shorts/voice.py videos/short02 story.json

story.json: {"title": "...", "lines": [{"text": "...", "caption": "TWO WORDS"}, ... 5 lines]}
Writes line1.wav .. line5.wav and lines.json (text, caption, seconds) for make_short.py.
"""
import json, subprocess, sys, wave
from pathlib import Path

folder, story = Path(sys.argv[1]), json.loads(Path(sys.argv[2]).read_text(encoding="utf-8-sig"))
folder.mkdir(parents=True, exist_ok=True)
out = []
for i, ln in enumerate(story["lines"], 1):
    wav = folder / f"line{i}.wav"
    text = ln["text"].replace("'", "''")
    ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$s.SelectVoice('Microsoft David Desktop'); $s.Rate = -2; "
          f"$s.SetOutputToWaveFile('{wav}'); $s.Speak('{text}'); $s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    with wave.open(str(wav)) as w:
        out.append({"n": i, "seconds": round(w.getnframes() / w.getframerate(), 2), "text": ln["text"], "caption": ln.get("caption", "")})
(folder / "lines.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
(folder / "story.json").write_text(json.dumps(story, indent=1), encoding="utf-8")
print(f"{len(out)} lines, {sum(o['seconds'] for o in out):.1f}s")