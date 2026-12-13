import hashlib
import json
import os
import string
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from . import metadata

BASE = Path(__file__).resolve().parent
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE.parent / "data"))
THUMBS_DIR = DATA_DIR / "thumbs"
SETTINGS_FILE = DATA_DIR / "settings.json"
THUMBS_DIR.mkdir(parents=True, exist_ok=True)

# Folders may only be added from inside these roots (in Docker: the mounted /images).
# Empty means any folder on this machine, which suits running it locally.
IMAGE_ROOTS = [Path(p).resolve() for p in os.environ.get("IMAGE_ROOTS", "").split(os.pathsep) if p.strip()]

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
THUMB_SIZE = (480, 1440)  # width-bound: grid columns are at most ~400 css px wide

app = FastAPI(title="AI Image Explorer")
_lock = threading.Lock()
_dims_cache = {}


# ---- Settings ------------------------------------------------------------------------------------

def _load_settings():
    try:
        settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    settings.setdefault("folders", [])
    return settings


def _save_settings(settings):
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    tmp.replace(SETTINGS_FILE)


def _allowed(path: Path) -> bool:
    return not IMAGE_ROOTS or any(path == root or root in path.parents for root in IMAGE_ROOTS)


def _folder(folder_id: str) -> Path:
    for folder in _load_settings()["folders"]:
        if folder["id"] == folder_id:
            path = Path(folder["path"])
            if not path.is_dir():
                raise HTTPException(404, f"Folder not found: {folder['path']}")
            return path
    raise HTTPException(404, "Unknown folder.")


def _inside(folder_id: str, rel: str) -> Path:
    """`rel` ('a/b/c', '/'-separated, '' for the folder itself) resolved inside an added folder."""
    root = _folder(folder_id).resolve()
    parts = [p for p in rel.split("/") if p] if rel else []
    if any(p in (".", "..") or "\\" in p or ":" in p for p in parts):
        raise HTTPException(400, "Invalid path.")
    path = root.joinpath(*parts).resolve() if parts else root
    if path != root and root not in path.parents:
        raise HTTPException(400, "Invalid path.")
    return path


def _subfolder(folder_id: str, sub: str) -> Path:
    path = _inside(folder_id, sub)
    if not path.is_dir():
        raise HTTPException(404, "Folder not found.")
    return path


def _image(folder_id: str, rel: str) -> Path:
    path = _inside(folder_id, rel)
    if path.suffix.lower() not in IMAGE_TYPES or not path.is_file():
        raise HTTPException(404, "Image not found.")
    return path


def _subdirs(path: Path):
    dirs = []
    try:
        for entry in os.scandir(path):
            try:
                if entry.is_dir() and not entry.name.startswith((".", "$", "@")):
                    dirs.append(entry)
            except OSError:
                continue
    except OSError:
        pass
    return dirs


@app.get("/api/config")
def config():
    return {"roots": [str(r) for r in IMAGE_ROOTS], "restricted": bool(IMAGE_ROOTS)}


@app.get("/api/folders")
def list_folders():
    folders = _load_settings()["folders"]
    return [{**f, "exists": Path(f["path"]).is_dir()} for f in folders]


@app.post("/api/folders")
def add_folder(body: dict):
    raw = str(body.get("path", "")).strip().strip('"')
    if not raw:
        raise HTTPException(400, "Enter a folder path.")
    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise HTTPException(400, f"Not a folder: {path}")
    if not _allowed(path):
        raise HTTPException(400, "Folders must be inside: " + ", ".join(str(r) for r in IMAGE_ROOTS))
    with _lock:
        settings = _load_settings()
        if any(Path(f["path"]) == path for f in settings["folders"]):
            raise HTTPException(400, "That folder is already in the list.")
        folder = {"id": uuid.uuid4().hex[:12], "name": str(body.get("name") or "").strip() or path.name or str(path),
                  "path": str(path)}
        settings["folders"].append(folder)
        _save_settings(settings)
    return folder


@app.patch("/api/folders/{folder_id}")
def update_folder(folder_id: str, body: dict):
    with _lock:
        settings = _load_settings()
        folders = settings["folders"]
        index = next((i for i, f in enumerate(folders) if f["id"] == folder_id), None)
        if index is None:
            raise HTTPException(404, "Unknown folder.")
        if str(body.get("name", "")).strip():
            folders[index]["name"] = str(body["name"]).strip()
        if "position" in body:
            folder = folders.pop(index)
            folders.insert(max(0, min(int(body["position"]), len(folders))), folder)
        _save_settings(settings)
    return folders


@app.delete("/api/folders/{folder_id}")
def remove_folder(folder_id: str):
    with _lock:
        settings = _load_settings()
        settings["folders"] = [f for f in settings["folders"] if f["id"] != folder_id]
        _save_settings(settings)
    return {"ok": True}


@app.get("/api/browse")
def browse(path: str = ""):
    """Subfolders of `path`, for the folder picker. No path lists the roots (or drives / home)."""
    if not path:
        if IMAGE_ROOTS:
            entries = IMAGE_ROOTS
        elif os.name == "nt":
            entries = [Path(f"{d}:\\") for d in string.ascii_uppercase if Path(f"{d}:\\").exists()]
        else:
            entries = [Path("/"), Path.home()]
        return {"path": "", "parent": None, "dirs": [{"name": str(p), "path": str(p)} for p in entries]}
    current = Path(path).resolve()
    if not current.is_dir() or not _allowed(current):
        raise HTTPException(400, "Folder not available.")
    dirs = []
    try:
        for entry in os.scandir(current):
            try:
                if entry.is_dir() and not entry.name.startswith((".", "$")):
                    dirs.append({"name": entry.name, "path": str(Path(entry.path))})
            except OSError:
                continue
    except OSError as e:
        raise HTTPException(400, f"Can't read folder: {e.strerror}")
    dirs.sort(key=lambda d: d["name"].lower())
    at_root = current in IMAGE_ROOTS or current.parent == current
    parent = "" if at_root or not _allowed(current.parent) else str(current.parent)
    images = sum(1 for d in os.scandir(current) if Path(d.name).suffix.lower() in IMAGE_TYPES)
    return {"path": str(current), "parent": parent, "dirs": dirs, "images": images}


# ---- Images --------------------------------------------------------------------------------------

def _dimensions(path: Path, stat):
    key = (str(path), stat.st_mtime_ns, stat.st_size)
    if key not in _dims_cache:
        try:
            with Image.open(path) as img:
                width, height = img.size
                if img.format in ("JPEG", "WEBP", "TIFF") and img.getexif().get(0x0112, 1) in (5, 6, 7, 8):
                    width, height = height, width
        except Exception:
            width, height = 1, 1
        _dims_cache[key] = (width, height)
    return _dims_cache[key]


@app.get("/api/folders/{folder_id}/dirs")
def list_dirs(folder_id: str, sub: str = ""):
    """Subfolders of `sub` inside an added folder, for the sidebar tree."""
    path = _subfolder(folder_id, sub)
    dirs = []
    for entry in _subdirs(path):
        dirs.append({"name": entry.name, "sub": f"{sub}/{entry.name}" if sub else entry.name,
                     "hasChildren": bool(_subdirs(entry.path))})
    return sorted(dirs, key=lambda d: d["name"].lower())


@app.get("/api/folders/{folder_id}/images")
def list_images(folder_id: str, sub: str = ""):
    folder = _subfolder(folder_id, sub)
    images = []
    for entry in os.scandir(folder):
        if not entry.is_file() or Path(entry.name).suffix.lower() not in IMAGE_TYPES:
            continue
        stat = entry.stat()
        width, height = _dimensions(Path(entry.path), stat)
        images.append({"name": entry.name, "w": width, "h": height, "mtime": stat.st_mtime,
                       "size": stat.st_size, "v": f"{stat.st_mtime_ns:x}{stat.st_size:x}"})
    return images


@app.get("/api/folders/{folder_id}/image/{rel:path}")
def get_image(folder_id: str, rel: str):
    return FileResponse(_image(folder_id, rel), headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/folders/{folder_id}/thumb/{rel:path}")
def get_thumb(folder_id: str, rel: str):
    path = _image(folder_id, rel)
    stat = path.stat()
    key = hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{THUMB_SIZE}".encode()).hexdigest()
    thumb = THUMBS_DIR / key[:2] / f"{key}.webp"
    if not thumb.exists():
        try:
            with Image.open(path) as img:
                img = ImageOps.exif_transpose(img)
                if img.width <= THUMB_SIZE[0] and path.suffix.lower() != ".bmp":
                    return FileResponse(path, headers={"Cache-Control": "private, max-age=31536000, immutable"})
                img.thumbnail(THUMB_SIZE, Image.LANCZOS)
                if img.mode not in ("RGB", "RGBA"):
                    img = img.convert("RGBA" if "A" in img.getbands() or "transparency" in img.info else "RGB")
                thumb.parent.mkdir(parents=True, exist_ok=True)
                tmp = thumb.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp")
                img.save(tmp, "WEBP", quality=82, method=4)
                tmp.replace(thumb)
        except Exception:
            return FileResponse(path)  # let the browser try the original
    return FileResponse(thumb, media_type="image/webp",
                        headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.get("/api/folders/{folder_id}/meta/{rel:path}")
def get_meta(folder_id: str, rel: str):
    path = _image(folder_id, rel)
    try:
        return metadata.read(path)
    except Exception as e:
        return {"prompt": "", "negative": "", "settings": {}, "raw": {}, "error": str(e)}


@app.get("/")
def index():
    return FileResponse(BASE / "static" / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico")
def favicon():
    return Response(status_code=204)


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
