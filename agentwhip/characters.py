"""Characters: the 3D models the owner wants in the videos, each with a description of its role.

The review page's Characters section adds, edits and removes them. Everything lives in characters/:

    characters/characters.json          the list the rest of the project reads (see below)
    characters/<id>/<model file>        the uploaded model, plus any textures or .bin files it needs
    characters/.removed/<id>-<time>/    removed characters are moved here, never deleted

characters.json:
    {"characters": [{"id": "grave-keeper", "name": "Grave Keeper", "role": "...",
                     "model": "characters/grave-keeper/keeper.glb", "format": "glb",
                     "files": ["keeper.glb", "skin.png"], "size": 1234567,
                     "created": "...", "updated": "..."}]}
`model` is relative to the agent-terminal folder; Blender imports .glb/.gltf, .fbx, .obj and links .blend.
Model files are not saved in git (see .gitignore); characters.json is.

    python -m agentwhip.characters          (prints the list)
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIR = Path(os.environ.get("AGENTWHIP_CHARACTERS_DIR") or ROOT / "characters")
INDEX = DIR / "characters.json"
MODELS = {".glb", ".gltf", ".fbx", ".obj", ".blend"}
EXTRAS = {".bin", ".png", ".jpg", ".jpeg", ".tga", ".webp", ".mtl", ".bmp", ".tif", ".tiff"}
MAX_BYTES = 500 * 1024 * 1024
_lock = threading.Lock()


class CharacterError(ValueError):
    pass


def load() -> list[dict]:
    try:
        return json.loads(INDEX.read_text(encoding="utf-8")).get("characters", [])
    except (OSError, ValueError, AttributeError):
        return []


def _save(chars: list[dict]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = INDEX.with_suffix(".tmp")
    tmp.write_text(json.dumps({"characters": chars}, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(INDEX)


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:40] or "character"


def _clean(name: str, role: str) -> tuple[str, str]:
    name, role = (name or "").strip(), (role or "").strip()
    if not name:
        raise CharacterError("give the character a name")
    if len(name) > 60:
        raise CharacterError("the name is too long (60 characters at most)")
    if not role:
        raise CharacterError("describe the role this character plays")
    if len(role) > 4000:
        raise CharacterError("the role description is too long (4000 characters at most)")
    return name, role


def _with_files(c: dict) -> dict:
    folder = DIR / c["id"]
    files = sorted(p.name for p in folder.iterdir() if p.is_file() and not p.name.startswith(".")) if folder.is_dir() else []
    model = next((f for f in files if Path(f).suffix.lower() in MODELS and f == c.get("model_file")), None) \
        or next((f for f in files if Path(f).suffix.lower() in MODELS), None)
    c["files"] = files
    c["model_file"] = model
    c["model"] = f"characters/{c['id']}/{model}" if model else None
    c["format"] = Path(model).suffix.lower().lstrip(".") if model else None
    c["size"] = sum((folder / f).stat().st_size for f in files)
    return c


def listing() -> list[dict]:
    return load()


def get(cid: str) -> dict | None:
    return next((c for c in load() if c["id"] == cid), None)


def create(name: str, role: str) -> dict:
    name, role = _clean(name, role)
    with _lock:
        chars = load()
        if any(c["name"].lower() == name.lower() for c in chars):
            raise CharacterError(f"there is already a character called {name}")
        cid, n = _slug(name), 1
        while any(c["id"] == cid for c in chars) or (DIR / cid).exists():
            n += 1
            cid = f"{_slug(name)}-{n}"
        now = time.strftime("%Y-%m-%d %H:%M")
        c = {"id": cid, "name": name, "role": role, "model": None, "model_file": None, "format": None,
             "files": [], "size": 0, "created": now, "updated": now}
        (DIR / cid).mkdir(parents=True, exist_ok=True)
        chars.append(c)
        _save(chars)
    return c


def edit(cid: str, name: str, role: str) -> dict:
    name, role = _clean(name, role)
    with _lock:
        chars = load()
        c = next((x for x in chars if x["id"] == cid), None)
        if not c:
            raise CharacterError("no such character")
        if any(x["name"].lower() == name.lower() and x["id"] != cid for x in chars):
            raise CharacterError(f"there is already a character called {name}")
        c.update(name=name, role=role, updated=time.strftime("%Y-%m-%d %H:%M"))
        _save(chars)
    return c


def add_file(cid: str, filename: str, stream, length: int, replace_model: bool = True) -> dict:
    """Save one uploaded file (read from stream, length bytes) into the character's folder.
    A new model file replaces the old model; textures and .bin files are kept next to it."""
    fname = Path((filename or "").replace("\\", "/")).name.strip()
    ext = Path(fname).suffix.lower()
    if not fname or ext not in MODELS | EXTRAS:
        raise CharacterError(f"{fname or 'that file'}: use a .glb, .gltf, .fbx, .obj or .blend model "
                             "(or a texture / .bin file that belongs with it)")
    if length <= 0:
        raise CharacterError(f"{fname} is empty")
    if length > MAX_BYTES:
        raise CharacterError(f"{fname} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    fname = re.sub(r'[<>:"|?*\x00-\x1f]', "_", fname)
    folder = DIR / cid
    if not get(cid):
        raise CharacterError("no such character")
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".upload-{os.getpid()}-{threading.get_ident()}"
    left = length
    with open(tmp, "wb") as out:
        while left > 0:
            chunk = stream.read(min(left, 1 << 20))
            if not chunk:
                break
            out.write(chunk)
            left -= len(chunk)
    if left:
        tmp.unlink(missing_ok=True)
        raise CharacterError(f"{fname}: the upload stopped part way; try again")
    if ext == ".glb":
        with open(tmp, "rb") as f:
            magic = f.read(4)
        if magic != b"glTF":
            tmp.unlink(missing_ok=True)
            raise CharacterError(f"{fname} is not a real .glb file")
    with _lock:
        chars = load()
        c = next((x for x in chars if x["id"] == cid), None)
        if not c:
            tmp.unlink(missing_ok=True)
            raise CharacterError("no such character")
        if ext in MODELS and replace_model and c.get("model_file") and c["model_file"] != fname:
            old = folder / c["model_file"]
            if old.exists():
                keep = DIR / ".removed" / f"{cid}-{time.strftime('%Y%m%d-%H%M%S')}"
                keep.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old), str(keep / old.name))
        tmp.replace(folder / fname)
        if ext in MODELS:
            c["model_file"] = fname
        _with_files(c)
        c["updated"] = time.strftime("%Y-%m-%d %H:%M")
        _save(chars)
    return c


def remove(cid: str) -> None:
    with _lock:
        chars = load()
        c = next((x for x in chars if x["id"] == cid), None)
        if not c:
            raise CharacterError("no such character")
        folder = DIR / cid
        if folder.exists():
            dest = DIR / ".removed" / f"{cid}-{time.strftime('%Y%m%d-%H%M%S')}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(folder), str(dest))
        _save([x for x in chars if x["id"] != cid])


if __name__ == "__main__":
    for c in load():
        print(f"{c['name']:<24} {c.get('format') or 'no model':<8} {c.get('model') or '-'}\n    {c['role'][:100]}")
