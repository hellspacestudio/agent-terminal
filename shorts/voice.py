"""Records the narration for a Short, free and on this PC.

    python shorts/voice.py videos/short02 story.json [--voice kokoro|windows]

story.json: {"title": "...", "lines": [{"text": "...", "caption": "TWO WORDS"}, ... 5 lines]}
Writes line1.wav .. lineN.wav and lines.json (text, caption, seconds) for make_short.py.

The default voice is Kokoro-82M (pip install kokoro soundfile; eSpeak NG from winget for unusual
words), a local neural voice: SHORTS_KOKORO_VOICE picks the speaker (am_michael by default).
If Kokoro is missing or fails on a line, that line falls back to the built-in Windows voice
(Microsoft David Desktop), so a recording never stops for want of a voice. --voice windows (or
SHORTS_VOICE=windows) uses the Windows voice for every line.
"""
import argparse, json, os, subprocess, sys, wave
from pathlib import Path

KOKORO_VOICE = os.environ.get("SHORTS_KOKORO_VOICE", "am_michael")
KOKORO_SPEED = float(os.environ.get("SHORTS_KOKORO_SPEED", "0.95"))
ESPEAK = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "eSpeak NG"
_pipe = None


def windows_voice(text: str, wav: Path) -> None:
    text = text.replace("'", "''")
    ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$s.SelectVoice('Microsoft David Desktop'); $s.Rate = -2; "
          f"$s.SetOutputToWaveFile('{wav}'); $s.Speak('{text}'); $s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


def kokoro_voice(text: str, wav: Path) -> None:
    global _pipe
    if (ESPEAK / "libespeak-ng.dll").exists():                 # misaki's fallback for words it doesn't know
        os.environ.setdefault("PHONEMIZER_ESPEAK_LIBRARY", str(ESPEAK / "libespeak-ng.dll"))
        os.environ.setdefault("PHONEMIZER_ESPEAK_PATH", str(ESPEAK / "espeak-ng.exe"))
    import numpy as np
    import soundfile as sf
    if _pipe is None:
        from kokoro import KPipeline
        _pipe = KPipeline(lang_code=KOKORO_VOICE[0], repo_id="hexgrad/Kokoro-82M")
    chunks = [a.cpu().numpy() if hasattr(a, "cpu") else np.asarray(a)
              for _, _, a in _pipe(text, voice=KOKORO_VOICE, speed=KOKORO_SPEED) if a is not None]
    if not chunks:
        raise RuntimeError("Kokoro produced no audio")
    sf.write(str(wav), np.concatenate(chunks), 24000, subtype="PCM_16")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder")
    ap.add_argument("story")
    ap.add_argument("--voice", choices=("kokoro", "windows"), default=os.environ.get("SHORTS_VOICE", "kokoro"))
    a = ap.parse_args()
    folder, story = Path(a.folder), json.loads(Path(a.story).read_text(encoding="utf-8-sig"))
    folder.mkdir(parents=True, exist_ok=True)
    out, used = [], []
    for i, ln in enumerate(story["lines"], 1):
        wav = folder / f"line{i}.wav"
        who = "windows"
        if a.voice == "kokoro":
            try:
                kokoro_voice(ln["text"], wav)
                who = f"kokoro:{KOKORO_VOICE}"
            except Exception as exc:                                 # fall back for this line only
                print(f"line {i}: Kokoro failed ({type(exc).__name__}: {str(exc)[:120]}); using the Windows voice")
        if who == "windows":
            windows_voice(ln["text"], wav)
        used.append(who)
        with wave.open(str(wav)) as w:
            out.append({"n": i, "seconds": round(w.getnframes() / w.getframerate(), 2), "text": ln["text"], "caption": ln.get("caption", "")})
    (folder / "lines.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (folder / "story.json").write_text(json.dumps(story, indent=1), encoding="utf-8")
    print(f"{len(out)} lines, {sum(o['seconds'] for o in out):.1f}s, voice: " + ", ".join(sorted(set(used))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
