"""Dry run of one inbox job, for agentwhip's DryRun agent:  python dryrun.py <job.json>

Simulates the job end to end and prints what it WOULD do, in order, with a flag on
anything risky or likely to fail. Nothing in the job is executed: the command is only
read and taken apart. The only checks made are read-only (does a program, file or folder
exist; is a file readable). No writes, deletes, network calls or processes of the job.

    python -m agentwhip.send --dry-run -- git push origin main
    "Remove-Item C:\\temp\\x -Recurse -Force" | python -m agentwhip.send --dry-run --ps -

Standalone on purpose: no imports from the agentwhip package, so it shares nothing that
could run the job by accident.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sys
from pathlib import Path

BANNER = "=" * 64
OK, WRITE, RISK, FAIL, NET, INFO = "ok", "WRITES", "RISKY", "WILL FAIL", "NETWORK", "info"

# PowerShell verbs and common aliases, by what they do
PS_READ = re.compile(r"^(get|test|select|where|measure|sort|group|format|out-string|out-host|write-(output|host|verbose)|"
                     r"convertto|convertfrom|compare|find|resolve|join-path|split-path|start-sleep|import-module|add-type|"
                     r"foreach-object|%|\?|ls|dir|cat|type|echo|pwd|cd|set-location|push-location|pop-location)\b", re.I)
PS_DELETE = re.compile(r"^(remove-item|rm|del|erase|rmdir|rd|ri|clear-content|clear-item|remove-\w+)\b", re.I)
PS_WRITE = re.compile(r"^(set-content|add-content|out-file|new-item|ni|mkdir|md|copy-item|copy|cp|cpi|move-item|move|mv|mi|"
                      r"rename-item|ren|set-\w+|new-\w+|export-\w+|expand-archive|compress-archive|tee-object)\b", re.I)
PS_PROCESS = re.compile(r"^(stop-process|kill|spps|stop-service|restart-\w+|start-process|saps|start|"
                        r"stop-computer|restart-computer|invoke-expression|iex|start-job)\b", re.I)
PS_NET = re.compile(r"^(invoke-webrequest|iwr|curl|wget|invoke-restmethod|irm|send-mailmessage|start-bitstransfer)\b", re.I)
GIT_READ = {"status", "log", "diff", "show", "branch", "remote", "fetch", "ls-files", "rev-parse", "describe", "blame", "grep"}
GIT_RISKY = {"push", "reset", "clean", "rebase", "filter-branch", "gc", "prune"}
PY_WRITE = re.compile(r"open\([^)]*['\"][wax+]|\.write_(text|bytes)\(|\bmkdir\(|shutil\.(copy|move)|\.rename\(|\.replace\(", re.I)
PY_DELETE = re.compile(r"os\.(remove|unlink|rmdir)|shutil\.rmtree|\.unlink\(|\.rmdir\(", re.I)
PY_NET = re.compile(r"requests\.(post|put|delete|patch)|urllib|http\.client|urlopen|socket\.", re.I)
PY_PROC = re.compile(r"subprocess|os\.system|os\.popen", re.I)


class Report:
    def __init__(self):
        self.steps: list[tuple[str, str, str]] = []     # (flag, action, note)

    def add(self, flag: str, action: str, note: str = "") -> None:
        self.steps.append((flag, action, note))

    def print(self, title: str, command: list[str]) -> None:
        out = [BANNER, "DRY RUN - NOTHING WAS EXECUTED. This is what the job WOULD do.", BANNER,
               f"Job:     {title}", f"Command: {' '.join(command)[:300]}", "", "Steps, in order:"]
        if not self.steps:
            self.add(INFO, "nothing recognisable to do", "the command could not be taken apart")
        for i, (flag, action, note) in enumerate(self.steps, 1):
            out.append(f" {i:>2}. [{flag:<9}] {action}" + (f"\n                  -> {note}" if note else ""))
        flags = {f for f, _, _ in self.steps}
        out += ["", "Verdict:"]
        if FAIL in flags:
            out.append("  LIKELY TO FAIL: fix the steps marked WILL FAIL before running it for real.")
        if RISK in flags:
            out.append("  RISKY: it deletes, overwrites, pushes or stops something. Check those steps.")
        if NET in flags:
            out.append("  NETWORK: it talks to an outside service; that may change things there.")
        if WRITE in flags:
            out.append("  WRITES: it creates or changes files.")
        if not flags & {FAIL, RISK, NET, WRITE}:
            out.append("  Looks read-only and safe to run.")
        out += [BANNER, "DRY RUN - nothing above was run, written, deleted or sent.", BANNER]
        print("\n".join(out), flush=True)


def which(prog: str) -> str | None:
    p = Path(prog)
    if p.is_absolute() or "\\" in prog or "/" in prog:
        return str(p) if p.exists() else None
    return shutil.which(prog)


def check_path(r: Report, raw: str, cwd: Path, must_exist: bool, what: str) -> None:
    p = Path(raw.strip("'\""))
    p = p if p.is_absolute() else cwd / p
    if p.exists():
        r.add(OK, f"{what} found: {p}")
    elif must_exist:
        r.add(FAIL, f"{what} is missing: {p}")


# ------------------------------------------------------------------ PowerShell
def split_ps(script: str) -> list[str]:
    """Statements of a script: lines and ';', ignoring comments and text in quotes."""
    out, cur, quote, depth = [], "", "", 0
    for line in script.splitlines():
        line = re.sub(r"(^|\s)#.*$", "", line) if not quote else line
        for ch in line:
            if quote:
                cur += ch
                if ch == quote:
                    quote = ""
                continue
            if ch in "'\"":
                quote = ch
            elif ch in "{(":
                depth += 1
            elif ch in "})":
                depth -= 1
            if ch == ";" and depth <= 0:
                out.append(cur.strip())
                cur = ""
            else:
                cur += ch
        if not quote and depth <= 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += "\n"
    out.append(cur.strip())
    return [s for s in out if s]


def ps_statement(r: Report, stmt: str, cwd: Path) -> None:
    for seg in re.split(r"\s\|\s", stmt):                 # each command in a pipeline
        seg = seg.strip()
        seg = re.sub(r"^\$[\w:]+\s*=\s*", "", seg)       # "$x = Get-Thing" -> "Get-Thing"
        seg = seg.lstrip("&. ").strip()
        if not seg:
            continue
        word = seg.split()[0].strip("'\"").lower()
        short = seg if len(seg) < 120 else seg[:117] + "..."
        if seg[0] in "'\"@" or re.match(r"^-?\d", seg):    # a value ("text", 42, @(...)), not a command
            r.add(OK, f"value: {short}")
            continue
        if PS_DELETE.match(word):
            forced = " with -Recurse/-Force: no confirmation, no recycle bin" if re.search(r"-recurse|-force", seg, re.I) else ""
            r.add(RISK, f"DELETE: {short}", "would delete data" + forced)
        elif PS_NET.match(word):
            method = re.search(r"-method\s+(\w+)", seg, re.I)
            changes = method and method.group(1).lower() in ("post", "put", "delete", "patch")
            r.add(RISK if changes else NET, f"network call: {short}",
                  f"{method.group(1).upper()} request: changes data on that server" if changes else "reads from the internet")
        elif PS_PROCESS.match(word):
            r.add(RISK, f"starts/stops a program or runs text as code: {short}")
        elif re.search(r"(^|\s)(>>?|\*>)\s*\S", seg) or PS_WRITE.match(word):
            r.add(WRITE, f"write: {short}")
        elif word in ("git", "git.exe"):
            git(r, seg.split()[1:], cwd)
        elif word in ("python", "python.exe", "py") or word.endswith("python.exe"):
            python(r, seg.split()[1:], cwd)
        elif word.endswith("blender.exe") or word == "blender":
            r.add(INFO, f"Blender: {short}")
        elif PS_READ.match(word) or word.startswith("$") or word.startswith("[") or word in ("if", "foreach", "for", "else", "}", "{", "try", "catch", "finally", "return", "param", "function"):
            r.add(OK, f"read/logic: {short}")
        else:
            found = which(word)
            words = seg.split()
            sentence = (not found and len(words) >= 3 and not any(w.startswith(("-", "/", "$", "\\")) or ":" in w or "." in w
                                                                 for w in words))
            note = ("this reads like a sentence, not a command: the request is unclear. Say which command or "
                    "pipeline to run (e.g. python shorts/pipeline.py videos/short02)") if sentence else (
                found or "no such command or program was found on this computer")
            r.add(INFO if found else FAIL, f"runs '{word}': {short}", note)


def powershell(r: Report, script: str, cwd: Path) -> None:
    r.add(INFO, "start PowerShell (no profile)")
    stmts = split_ps(script)
    if not stmts:
        r.add(INFO, "the script is empty: nothing would happen")
    for s in stmts:
        ps_statement(r, s, cwd)


# ------------------------------------------------------------------ programs
def git(r: Report, args: list[str], cwd: Path) -> None:
    sub = next((a for a in args if not a.startswith("-")), "")
    line = "git " + " ".join(args)
    if not which("git"):
        r.add(FAIL, line, "git is not installed or not on PATH")
    elif sub in GIT_READ:
        r.add(OK, line, "read-only")
    elif sub in GIT_RISKY or "--force" in args or "-f" in args or "--hard" in args:
        r.add(RISK, line, "can lose work or change the shared repository" + (" (push publishes it)" if sub == "push" else ""))
    else:
        r.add(WRITE, line, "changes the repository")
    if not (cwd / ".git").exists() and sub:
        r.add(FAIL, f"no Git repository in {cwd}")


def python(r: Report, args: list[str], cwd: Path) -> None:
    if "-c" in args:
        code = args[args.index("-c") + 1] if args.index("-c") + 1 < len(args) else ""
        r.add(INFO, "run Python code given on the command line")
        python_code(r, code, "the code")
        return
    if "-m" in args:
        mod = args[args.index("-m") + 1] if args.index("-m") + 1 < len(args) else ""
        rest = args[args.index("-m") + 2:]
        if mod == "agentwhip.gitkeeper":
            sub = next((a for a in rest if a in ("status", "save", "savepoints", "rollback", "archive", "unarchive", "undo", "log")), "")
            flag = OK if sub in ("status", "savepoints", "log") else (RISK if sub in ("rollback", "archive", "undo") else WRITE)
            r.add(flag, f"Git keeper: {sub or '?'} {' '.join(rest)}", "rollback/archive move or restore files" if flag == RISK else "")
        else:
            r.add(INFO, f"run Python module {mod} {' '.join(rest)}")
        return
    script = next((a for a in args if a.endswith(".py")), "")
    if not script:
        r.add(INFO, "start Python " + " ".join(args))
        return
    path = Path(script) if Path(script).is_absolute() else cwd / script
    rest = args[args.index(script) + 1:]
    if not path.exists():
        r.add(FAIL, f"run {script}", f"the script is missing: {path}")
        return
    if path.name == "pipeline.py" and path.parent.name == "shorts":
        video_pipeline(r, path.parent, rest, cwd)
        return
    r.add(INFO, f"run Python script {path.name} {' '.join(rest)}")
    try:
        python_code(r, path.read_text(encoding="utf-8", errors="replace"), path.name)
    except OSError as exc:
        r.add(FAIL, f"cannot read {path}: {exc}")


def python_code(r: Report, code: str, what: str) -> None:
    if PY_DELETE.search(code):
        r.add(RISK, f"{what} deletes files")
    if PY_WRITE.search(code):
        r.add(WRITE, f"{what} writes or moves files")
    if PY_NET.search(code):
        r.add(NET, f"{what} talks to the network")
    if PY_PROC.search(code):
        r.add(INFO, f"{what} starts other programs (not followed by this dry run)")


def video_pipeline(r: Report, shorts: Path, rest: list[str], cwd: Path) -> None:
    folder = Path(rest[0]) if rest else None
    stills = "--stills" in rest
    if not folder:
        r.add(FAIL, "video pipeline", "no video folder was given (e.g. videos/short02)")
        return
    folder = folder if folder.is_absolute() else cwd / folder
    blender = Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe")
    r.add(OK if folder.is_dir() else FAIL, f"video folder {folder}", "" if folder.is_dir() else "it does not exist")
    story, lines = folder / "story.json", folder / "lines.json"
    if story.exists() and not (folder / "line5.wav").exists():
        try:
            n = len(json.loads(story.read_text(encoding="utf-8-sig"))["lines"])
            r.add(WRITE, f"record {n} narration lines with the Windows voice (free)", f"writes line1..{n}.wav and lines.json")
        except (ValueError, KeyError) as exc:
            r.add(FAIL, "record narration", f"story.json is not valid: {exc}")
    elif (folder / "line5.wav").exists():
        r.add(OK, "narration already recorded: skipped")
    elif not lines.exists():
        r.add(FAIL, "narration", "no story.json and no recorded lines: nothing to make the video from")
    if not blender.exists():
        r.add(FAIL, "Blender", f"not found at {blender}")
    if stills:
        r.add(WRITE, "Blender: build the scene and render 5 test stills (about 1 minute)", "writes short.blend and still1..5.png")
    else:
        done = (folder / "short.mp4").exists()
        r.add(RISK if done else WRITE, "Blender: render the full Short, 745 frames (about 3 minutes)",
              "OVERWRITES the existing short.mp4" if done else "writes short.blend and short.mp4")
    r.add(OK, "no upload, posting or paid service: the pipeline only makes files")


def classify(r: Report, cmd: list[str], cwd: Path) -> None:
    prog = Path(cmd[0]).name.lower()
    if prog in ("powershell", "powershell.exe", "pwsh", "pwsh.exe"):
        if "-EncodedCommand" in cmd or "-encodedcommand" in [c.lower() for c in cmd]:
            idx = [c.lower() for c in cmd].index("-encodedcommand")
            script = base64.b64decode(cmd[idx + 1]).decode("utf-16-le", "replace")
            script = script.replace("$ProgressPreference='SilentlyContinue'\n", "", 1)
        elif "-Command" in cmd or "-command" in [c.lower() for c in cmd]:
            idx = [c.lower() for c in cmd].index("-command")
            script = " ".join(cmd[idx + 1:])
        else:
            script = ""
        powershell(r, script, cwd)
        return
    found = which(cmd[0])
    if not found:
        r.add(FAIL, f"start '{cmd[0]}'", "no such program was found on this computer")
        return
    if prog in ("git", "git.exe"):
        git(r, cmd[1:], cwd)
    elif prog.startswith("python") or prog == "py.exe":
        python(r, cmd[1:], cwd)
    elif prog == "blender.exe":
        if "-P" in cmd:
            i = cmd.index("-P")
            if i + 1 < len(cmd) and Path(cmd[i + 1]).name == "make_short.py":
                video_pipeline(r, Path(cmd[i + 1]).parent, cmd[cmd.index("--") + 1:] if "--" in cmd else [], cwd)
                return
        r.add(INFO, "run Blender " + " ".join(cmd[1:]))
    elif prog in ("cmd", "cmd.exe"):
        rest = " ".join(cmd[1:])
        ps_statement(r, re.sub(r"^/[cCkK]\s*", "", rest), cwd)
    else:
        r.add(INFO, f"run {found} " + " ".join(cmd[1:]), "an unknown program: its effects cannot be predicted")


def main() -> int:
    for d in (r"C:\Program Files\Git\cmd",):           # the same PATH the real job gets (see inbox.GIT_DIRS)
        if Path(d).is_dir() and d.lower() not in os.environ.get("PATH", "").lower():
            os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    cmd, title = job.get("simulate") or job["command"], job.get("title", "")
    cwd = Path(job.get("cwd") or ".")
    r = Report()
    if not cwd.is_dir():
        r.add(FAIL, f"run in folder {cwd}", "the folder does not exist")
    else:
        r.add(OK, f"run in folder {cwd}")
        try:
            classify(r, cmd, cwd)
        except Exception as exc:                       # a dry run must never crash the agent
            r.add(INFO, "could not take the command apart completely", f"{type(exc).__name__}: {exc}")
    r.print(title, cmd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
