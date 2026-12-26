"""Find, download and read 3D models, and turn them into blocks matched to their real colours."""

from __future__ import annotations

import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Optional

import numpy as np

from amulet_mcp.pictures import colours
from amulet_mcp.core import worlds
from amulet_mcp.core.objects import Cells, Obj
from amulet_mcp.geometry.parts import variant

AGENT = "amulet-mcp/1.0"
MAX_FILE = 300_000_000
MAX_FACES = 6_000_000
MAX_CELLS = 600_000
DIRECT = {".glb", ".gltf", ".obj", ".stl", ".ply", ".off", ".3mf"}
BLENDER = {".blend", ".fbx", ".dae", ".usd", ".usda", ".usdc", ".usdz", ".abc", ".x3d"}
EXTRAS = {".bin", ".mtl", ".png", ".jpg", ".jpeg", ".webp", ".tga", ".bmp", ".tif", ".tiff"}
UP = {  # turns that bring an axis of the file to the top
    "y": ((1, 0, 0), (0, 1, 0), (0, 0, 1)), "-y": ((1, 0, 0), (0, -1, 0), (0, 0, -1)), "z": ((1, 0, 0), (0, 0, 1), (0, -1, 0)),
    "-z": ((1, 0, 0), (0, 0, -1), (0, 1, 0)), "x": ((0, -1, 0), (1, 0, 0), (0, 0, 1)), "-x": ((0, 1, 0), (-1, 0, 0), (0, 0, 1)),
}  # fmt: skip
Z_UP = {".stl", ".ply", ".off", ".3mf"}


# ---------------------------------------------------------------- fetching


def _public(url: str) -> None:
    """Only https, and never an address on this computer or its network."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.port not in (None, 443):
        raise ValueError(f"Only plain https links can be downloaded, not {url[:200]}.")
    try:
        found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)}
    except OSError:
        raise ValueError(f"{parts.hostname} was not found.") from None
    if not all(ipaddress.ip_address(a.partition("%")[0]).is_global for a in found):
        raise ValueError(f"{parts.hostname} is not a public address.")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url: str, timeout: int = 60):
    url = urllib.parse.quote(url, safe=":/?&=%#+,;@!$'()*[]~")
    _public(url)
    opener = urllib.request.build_opener(_Redirects)
    try:
        return opener.open(urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=timeout)
    except urllib.error.HTTPError as e:
        raise ValueError(f"{urllib.parse.urlsplit(url).hostname} answered {e.code} for that link.") from None
    except (urllib.error.URLError, OSError) as e:
        raise ValueError(f"The download failed: {getattr(e, 'reason', e)}.") from None


def fetch(url: str, target: Path, limit: int = MAX_FILE) -> Path:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    size = 0
    with _open(url) as r, open(partial, "wb") as f:
        while chunk := r.read(1 << 20):
            size += len(chunk)
            if size > limit:
                break
            f.write(chunk)
    if size > limit:
        partial.unlink()
        raise ValueError(f"That file is larger than {limit // 1_000_000} MB.")
    partial.replace(target)
    return target


@lru_cache(maxsize=32)
def _json(url: str, hour: int) -> Any:
    with _open(url) as r:
        return json.loads(r.read(60_000_000))


def _ask(url: str) -> Any:
    return _json(url, int(time.time() // 3600))


def folder() -> Path:
    return Path(os.environ.get("AMULET_MCP_MODELS") or worlds.BACKUPS.parent / "models")


# ---------------------------------------------------------------- libraries


def find(query: str, source: str, limit: int) -> dict:
    """Search the free libraries that need no account."""
    out, trouble = [], []
    for name, search in (("polyhaven", _polyhaven), ("smithsonian", _smithsonian)):
        if source in ("all", name):
            try:
                out.append(search(query, limit))
            except ValueError as e:
                trouble.append(f"{name}: {e}")
    if trouble and not out:
        raise ValueError("; ".join(trouble))
    found = [m for row in zip(*(o + [None] * (limit - len(o)) for o in out)) for m in row if m][:limit]
    return {"models": found, **({"problems": trouble} if trouble else {}), **({} if found else {"note": "Nothing found. Try one plain English noun, such as chair, statue, ship or skull."})}


def _polyhaven(query: str, limit: int) -> list[dict]:
    words = [w.rstrip("s") for w in re.findall(r"[a-z0-9]+", query.lower())]
    scored = []
    for id, a in _ask("https://api.polyhaven.com/assets?type=models").items():
        name = f"{id} {a.get('name', '')}".lower().replace("_", " ")
        rest = " ".join([*a.get("tags", []), *a.get("categories", [])]).lower()
        score = sum(3 * (w in name) + (w in rest) for w in words)
        if score and all(w in name or w in rest for w in words):
            scored.append((-score, -a.get("download_count", 0), id, a))
    out = []
    for *_, id, a in sorted(scored, key=lambda s: s[:3])[:limit]:
        entry = {"model": f"polyhaven:{id}", "title": a.get("name", id), "about": ", ".join(a.get("tags", [])[:6]), "licence": "CC0, free for any use"}
        if a.get("dimensions"):
            entry["width_depth_height_m"] = [round(v / 1000, 2) for v in a["dimensions"]]
        out.append(entry)
    return out


def _smithsonian(query: str, limit: int) -> list[dict]:
    url = "https://3d-api.si.edu/api/v1.0/content/file/search?" + urllib.parse.urlencode({"q": query, "file_type": "glb", "rows": 100})
    order = {"Medium": 0, "High": 1, "Low": 2, "AR": 3, "Thumb": 4}
    best: dict = {}
    for row in _ask(url).get("rows", []):
        c = row.get("content", {})
        uri, rank = c.get("uri", ""), order.get(c.get("quality"), 5)
        key = row.get("title", uri)
        if urllib.parse.urlsplit(uri).hostname == "3d-api.si.edu" and (key not in best or rank < best[key][0]):
            best[key] = (rank, uri, c.get("usage"))
    return [
        {"model": f"smithsonian:{uri.partition('3d-api.si.edu/')[2]}", "title": title, "about": "museum scan", "licence": usage or "see 3d.si.edu"}
        for title, (_, uri, usage) in list(best.items())[:limit]
    ]


def obtain(model: str) -> Path:
    """A file on this computer for a path, an https link, 'polyhaven:id' or 'smithsonian:path'. Downloads are kept."""
    source, _, rest = model.partition(":")
    if source == "polyhaven":
        if not re.fullmatch(r"[\w-]+", rest):
            raise ValueError(f"'{rest}' is not a Poly Haven id. Use find_models.")
        home = folder() / "polyhaven" / rest
        files = _ask(f"https://api.polyhaven.com/files/{rest}").get("gltf") or {}
        size = next((s for s in ("1k", "2k", "4k") if s in files), None)
        if size is None:
            raise ValueError(f"Poly Haven has no model '{rest}'. Use find_models.")
        main = files[size]["gltf"]
        for name, item in {PurePosixPath(urllib.parse.urlsplit(main["url"]).path).name: main, **main.get("include", {})}.items():
            target = _inside(home, name)
            if target.suffix.lower() in DIRECT | EXTRAS and not target.is_file():
                fetch(item["url"], target)
        return _main_file(home)
    if source == "smithsonian":
        return _download("https://3d-api.si.edu/" + rest.lstrip("/"), "smithsonian")
    if source == "https":
        return _download(model, "web")
    if source == "http":
        raise ValueError("Only https links can be downloaded.")
    path = Path(model).expanduser()
    if not path.is_file():
        raise ValueError(f"There is no file {path}. Give a file, an https link, or a 'model' value from find_models.")
    if path.suffix.lower() == ".zip":
        return _unpack(path, folder() / "unpacked" / f"{worlds._slug(str(path.resolve()))}-{path.stat().st_mtime_ns}")
    return path


def _inside(home: Path, name: str) -> Path:
    target = (home / name.replace("\\", "/")).resolve()
    if not target.is_relative_to(home.resolve()) or ":" in name:
        raise ValueError(f"Refused a file that points outside its folder: {name[:80]}.")
    return target


def _download(url: str, group: str) -> Path:
    name = PurePosixPath(urllib.parse.unquote(urllib.parse.urlsplit(url).path)).name
    ext = PurePosixPath(name).suffix.lower()
    if ext not in DIRECT | BLENDER | {".zip"}:
        raise ValueError(f"The link must lead straight to a model file ({', '.join(sorted(DIRECT | BLENDER))}) or a .zip with one in it, not a web page.")
    import hashlib

    home = folder() / group / f"{re.sub(r'[^A-Za-z0-9-]+', '_', PurePosixPath(name).stem)[:40]}-{hashlib.sha256(url.encode()).hexdigest()[:10]}"
    target = home / f"model{ext}"
    if not target.is_file():
        fetch(url, target)
    return _unpack(target, home / "files") if ext == ".zip" else target


def _unpack(archive: Path, home: Path) -> Path:
    """Only model files and textures come out of a zip, with limits on number and size."""
    if not home.is_dir():
        try:
            z = zipfile.ZipFile(archive)
        except zipfile.BadZipFile:
            raise ValueError(f"{archive.name} is not a working zip file.") from None
        with z:
            wanted = [i for i in z.infolist() if not i.is_dir() and PurePosixPath(i.filename).suffix.lower() in DIRECT | BLENDER | EXTRAS]
            if len(wanted) > 2000 or sum(i.file_size for i in wanted) > 2 * MAX_FILE:
                raise ValueError(f"{archive.name} holds too much to unpack.")
            places = [(i, _inside(home, i.filename)) for i in wanted]
            temp = home.with_name(home.name + ".tmp")
            shutil.rmtree(temp, ignore_errors=True)
            left = 2 * MAX_FILE
            for info, target in places:
                target = temp / target.relative_to(home.resolve())
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "wb") as dst:
                    while chunk := src.read(1 << 20):
                        left -= len(chunk)  # the sizes a zip states cannot be trusted
                        if left < 0:
                            raise ValueError(f"{archive.name} holds too much to unpack.")
                        dst.write(chunk)
            if temp.is_dir():
                temp.replace(home)
    return _main_file(home)


def _main_file(home: Path) -> Path:
    files = [f for f in home.rglob("*") if f.is_file()] if home.is_dir() else []
    order = [".glb", ".gltf", ".obj", ".fbx", ".blend", ".dae", ".usdz", ".usd", ".usdc", ".usda", ".3mf", ".ply", ".stl", ".off", ".abc", ".x3d"]
    found = sorted((f for f in files if f.suffix.lower() in order), key=lambda f: (order.index(f.suffix.lower()), -f.stat().st_size))
    if not found:
        raise ValueError("There is no model file in that download.")
    return found[0]


# ---------------------------------------------------------------- reading


def blender() -> Optional[str]:
    """Blender on this computer: AMULET_MCP_BLENDER, the PATH, or the usual folders."""
    given = os.environ.get("AMULET_MCP_BLENDER")
    if given:
        return given if Path(given).is_file() else None
    if shutil.which("blender"):
        return shutil.which("blender")
    places = []
    for root in filter(None, (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"))):
        places += Path(root).glob("Blender Foundation/*/blender.exe")
        places += Path(root).glob("Steam/steamapps/common/Blender/blender.exe")
    places += [p for p in (Path("/Applications/Blender.app/Contents/MacOS/Blender"),) if p.is_file()]
    version = lambda p: [int(n) for n in re.findall(r"\d+", p.parent.name)]
    return str(max(places, key=version)) if places else None


def convert(path: Path) -> Path:
    """Let Blender turn a file into GLB. Scripts inside the file are not run."""
    program = blender()
    if program is None:
        raise ValueError(
            f"Reading {path.suffix} files needs Blender, which was not found. Install it from blender.org, or set AMULET_MCP_BLENDER to "
            "blender.exe. Files in .glb, .gltf, .obj, .stl, .ply and .3mf format work without it."
        )
    with tempfile.TemporaryDirectory(prefix="amulet_mcp_") as work:
        out = Path(work) / "model.glb"
        script = Path(__file__).with_name("blender_export.py")
        command = [
            program, "--background", "--factory-startup", "--disable-autoexec", "--offline-mode", "--python-exit-code", "1",
            "--python", str(script), "--", str(path.resolve()), str(out),
        ]  # fmt: skip
        flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
        try:
            done = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, timeout=600, cwd=work, text=True, encoding="utf-8", errors="replace", **flags)
        except subprocess.TimeoutExpired:
            raise ValueError("Blender took more than 10 minutes on that file.") from None
        if done.returncode or not out.is_file():
            lines = [t for t in (done.stdout + done.stderr).splitlines() if re.search(r"error|cannot|not |fail", t, re.I)]
            raise ValueError(f"Blender could not convert {path.name}: {' | '.join(lines[-3:]) or 'no reason given'}")
        keep = folder() / "converted" / f"{worlds._slug(str(path.resolve()))}-{path.stat().st_mtime_ns}.glb"
        keep.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(out), keep)
        return keep


class Skin:
    """Colour, opacity and texture places for the triangles of one mesh."""

    def __init__(self, mesh):
        visual = mesh.visual
        self.image = self.uv = self.corner = None
        self.flat = np.array([200, 200, 200, 255], float)
        self.cutout = False
        if visual.kind == "texture":
            m = visual.material
            factor = getattr(m, "baseColorFactor", None)
            if factor is None and getattr(m, "image", None) is None:  # beside a texture, .obj files hold a meaningless grey here
                factor = getattr(m, "diffuse", None)
            if factor is None:
                factor = [255, 255, 255, 255]
            factor = np.asarray(factor, float).ravel()
            factor = factor * 255 if np.asarray(factor).max() <= 1.0 and not hasattr(m, "diffuse") else factor
            self.flat = np.append(factor, 255.0)[:4] if len(factor) == 3 else factor[:4]
            picture = getattr(m, "baseColorTexture", None)
            picture = getattr(m, "image", None) if picture is None else picture
            self.cutout = getattr(m, "alphaMode", None) in ("MASK", "BLEND")
            if picture is not None and visual.uv is not None and len(visual.uv) == len(mesh.vertices):
                picture = picture.convert("RGBA")
                picture.thumbnail((2048, 2048))
                self.image, self.uv = np.asarray(picture, np.uint8), np.nan_to_num(np.asarray(visual.uv, float))[mesh.faces]
        elif visual.kind in ("vertex", "face"):
            if visual.kind == "vertex":
                self.corner = np.asarray(visual.vertex_colors, float)[mesh.faces]
            else:
                self.corner = np.repeat(np.asarray(visual.face_colors, float)[:, None], 3, 1)

    def look(self, face: np.ndarray, weight: np.ndarray) -> np.ndarray:
        """RGBA at points given as triangle numbers and corner weights."""
        if self.corner is not None:
            return (self.corner[face] * weight[..., None]).sum(1)
        if self.image is None:
            return np.repeat(self.flat[None], len(face), 0)
        uv = (self.uv[face] * weight[..., None]).sum(1)
        h, w = self.image.shape[:2]
        x = np.minimum((uv[:, 0] % 1 * w).astype(int), w - 1)
        y = np.minimum(((1 - uv[:, 1]) % 1 * h).astype(int), h - 1)
        return self.image[y, x] * (self.flat / 255)


def read(path: Path) -> tuple[list, bool]:
    """The meshes of a file with their transforms applied, and whether z is its up direction."""
    ext = path.suffix.lower()
    if ext in BLENDER:
        path, ext = convert(path), ".glb"
    if ext not in DIRECT:
        raise ValueError(f"Cannot read {ext or 'that kind of'} files. Use {', '.join(sorted(DIRECT | BLENDER))}.")
    if path.stat().st_size > 2 * MAX_FILE:
        raise ValueError("That model file is too large.")
    import trimesh

    try:
        scene = trimesh.load_scene(str(path), process=False)
        meshes = [g for g in scene.dump(concatenate=False) if isinstance(g, trimesh.Trimesh) and len(g.faces)]
    except Exception as e:
        raise ValueError(f"{path.name} could not be read: {type(e).__name__}: {e}") from e
    if not meshes:
        raise ValueError(f"{path.name} has no surfaces in it.")
    if sum(len(m.faces) for m in meshes) > MAX_FACES:
        raise ValueError(f"That model has more than {MAX_FACES:,} triangles.")
    return meshes, ext in Z_UP


# ---------------------------------------------------------------- blocks


def _sample(corners: np.ndarray, skin: Skin, gap: float):
    """Points spread over triangles no further apart than gap, with their colours, in batches."""
    longest = np.sqrt(((corners - np.roll(corners, 1, 1)) ** 2).sum(2)).max(1)
    cuts = np.maximum(np.ceil(longest / gap), 1).astype(int)
    if (cuts.astype(float) ** 2).sum() > 4e8:
        raise ValueError("That model has too much surface for this size. Make it smaller.")
    for n in np.unique(cuts):
        i, j = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
        low = i + j < n
        high = i + j < n - 1
        a = np.concatenate([(i[low] + 1 / 3), (i[high] + 2 / 3)]) / n
        b = np.concatenate([(j[low] + 1 / 3), (j[high] + 2 / 3)]) / n
        weights = np.stack([1 - a - b, a, b], 1)
        faces = np.nonzero(cuts == n)[0]
        size = max(1, 1_000_000 // len(weights))
        for k in range(0, len(faces), size):
            f = np.repeat(faces[k : k + size], len(weights))
            w = np.tile(weights, (len(faces[k : k + size]), 1))
            yield (corners[f] * w[..., None]).sum(1), skin.look(f, w)


def voxels(meshes: list, up: str, turn: int, size: Optional[float], height: Optional[float], scale: Optional[float], halves: bool):
    """(cells, linear colour, share that is see-through, model size). With halves, y counts half blocks."""
    points = [np.asarray(m.vertices, float)[m.faces] for m in meshes]
    points = [p @ np.array(UP[up], float).T for p in points]
    for _ in range(turn // 90 % 4):
        points = [np.stack([-p[..., 2], p[..., 1], p[..., 0]], -1) for p in points]
    lo, hi = np.min([p.min((0, 1)) for p in points], 0), np.max([p.max((0, 1)) for p in points], 0)
    span = hi - lo
    if not np.isfinite(span).all() or span.max() <= 0:
        raise ValueError("That model has no size.")
    factor = scale or (height / max(span[1], 1e-9) if height else (size or 32) / span.max())
    grid = np.maximum(np.ceil(span * factor - 1e-6), 1).astype(int)
    if grid.max() > 384:
        raise ValueError(f"That would be {' x '.join(map(str, grid))} blocks. The limit is 384 a side.")
    shape = grid * (1, 2 if halves else 1, 1)
    middle = (lo + hi) / 2
    base = np.array([middle[0], lo[1], middle[2]])
    offset = np.array([grid[0] / 2, 0, grid[2] / 2])
    total = np.zeros((int(np.prod(shape)), 5))
    for p, mesh in zip(points, meshes):
        skin = Skin(mesh)
        for at, rgba in _sample((p - base) * factor + offset, skin, 0.4 / (2 if halves else 1)):
            clear = rgba[:, 3] < 180
            if skin.cutout and skin.image is not None:
                keep = rgba[:, 3] >= 110
                at, rgba, clear = at[keep], rgba[keep], clear[keep]
            cell = np.clip((at * (1, shape[1] / grid[1], 1)).astype(int), 0, shape - 1)
            index = np.ravel_multi_index(cell.T, shape)
            light = colours.linear(np.clip(rgba[:, :3], 0, 255))
            for i, values in enumerate((*light.T, np.ones(len(at)), clear)):
                total[:, i] += np.bincount(index, values, len(total))
    # A cell only just touched by a corner makes surfaces lumpy; keep those with a fair share of points.
    count = total[:, 3]
    usual = np.median(count[count > 0]) if (count > 0).any() else 0
    index = np.nonzero(count > usual * 0.08)[0]
    if not len(index):
        raise ValueError("Everything in that model is see-through.")
    cells = np.stack(np.unravel_index(index, shape), 1)
    return cells, total[index, :3] / count[index, None], total[index, 4] / count[index], span, grid


def cluster(labs: np.ndarray, count: int, weights: Optional[np.ndarray] = None) -> tuple[np.ndarray, np.ndarray]:
    """k-means. The same input always gives the same groups."""
    weights = np.ones(len(labs)) if weights is None else weights
    rnd = np.random.default_rng(0)
    pick = rnd.choice(len(labs), min(len(labs), 20_000), replace=False)
    some, w = labs[pick], weights[pick]
    centres = [some[int(np.argmax(w))]]
    gap = np.full(len(some), np.inf)
    for _ in range(count - 1):  # each next one as far as possible from the others
        gap = np.minimum(gap, ((some - centres[-1]) ** 2).sum(1))
        if gap.max() < 1e-5:
            break
        centres.append(some[int(np.argmax(gap * w**0.5))])
    centres = np.array(centres)
    for _ in range(25):
        near = ((some[:, None] - centres[None]) ** 2).sum(2).argmin(1)
        new = np.array([np.average(some[near == i], axis=0, weights=w[near == i]) if (near == i).any() else c for i, c in enumerate(centres)])
        if np.allclose(new, centres, atol=1e-4):
            break
        centres = new
    near = np.concatenate([((part[:, None] - centres[None]) ** 2).sum(2).argmin(1) for part in np.array_split(labs, len(labs) // 200_000 + 1)])
    return centres, near


def _fill(shell: np.ndarray) -> np.ndarray:
    """Cells closed in on all sides by the shell."""
    outside = np.zeros(np.array(shell.shape) + 2, bool)
    free = np.ones_like(outside)
    free[1:-1, 1:-1, 1:-1] = ~shell
    outside[0] = outside[-1] = outside[:, 0] = outside[:, -1] = outside[:, :, 0] = outside[:, :, -1] = True
    while True:
        before = int(outside.sum())
        for axis in range(3):
            for flip in (False, True):
                o, f = np.moveaxis(outside, axis, 0), np.moveaxis(free, axis, 0)
                if flip:
                    o, f = o[::-1], f[::-1]
                for i in range(1, len(o)):
                    o[i] |= o[i - 1] & f[i]
        if int(outside.sum()) == before:
            return ~outside[1:-1, 1:-1, 1:-1] & ~shell


def bring(world, id: str, model: str, at, dimension: str, size, height, scale, up: str, rotation: int, block: str, only: list[str], avoid: list[str], palette: int, smooth: bool, slabs: bool, interior: str, brightness: float, saturation: float, parent, tags: list[str], overwrite: bool, create: bool) -> dict:
    if sum(v is not None for v in (size, height, scale)) > 1:
        raise ValueError("Give only one of size, height and scale.")
    world._need_edit()
    objects = world.objects
    objects._new_id(id)
    if parent:
        objects.get(parent)
    origin = objects.place(at)
    path = obtain(model)
    meshes, z_up = read(path)
    up = ("z" if z_up else "y") if up == "auto" else up
    cells, light, clear, span, grid = voxels(meshes, up, rotation, size, height, scale, slabs)
    if len(cells) > MAX_CELLS * (2 if slabs else 1):
        raise ValueError(f"That would be {len(cells):,} blocks; the limit is {MAX_CELLS:,}. Make it smaller.")
    rgb = 255 * np.where(light <= 0.0031308, light * 12.92, 1.055 * np.clip(light, 1e-9, None) ** (1 / 2.4) - 0.055)
    labs = colours.oklab(np.clip(rgb * brightness, 0, 255)) * (1, saturation, saturation)

    half = {}
    if slabs:
        both = np.zeros((*grid[[0]], grid[1], grid[2], 2), bool)
        both[cells[:, 0], cells[:, 1] // 2, cells[:, 2], cells[:, 1] % 2] = True
        key = np.ravel_multi_index((cells[:, 0], cells[:, 1] // 2, cells[:, 2]), grid)
        spots, inverse = np.unique(key, return_inverse=True)
        n = np.bincount(inverse).astype(float)
        labs = np.stack([np.bincount(inverse, labs[:, i]) / n for i in range(3)], 1)
        clear = np.bincount(inverse, clear) / n
        cells = np.stack(np.unravel_index(spots, grid), 1)
        lone = ~both[tuple(cells.T)].all(1)
        half = {int(i): "bottom" if both[tuple(cells[i])][0] else "top" for i in np.nonzero(lone)[0]}
    texts = np.empty(len(cells), object)
    report: list = []
    if block:
        world.paint(block)
        lo, hi = 0, int(cells[:, 1].max())
        paint, _ = world.paint(block)
        choice = paint.pick(*cells.T, lo, hi)
        for i, name in enumerate(paint.blocks):
            texts[choice == i] = name
    else:
        rows = world.colour_rows(only, avoid, [], False)
        if not rows:
            raise ValueError("No blocks are left with those filters.")
        known, rough = np.array([r[2] for r in rows]), np.array([r[3] for r in rows])
        centres, near = cluster(labs, palette)
        weight = 0.5 if smooth else 0.15
        for i, centre in enumerate(centres):
            here = near == i
            if not here.any():
                continue
            gap = np.linalg.norm((known - centre) * (1, 2, 2), axis=1)  # a wrong hue spoils a surface more than a wrong brightness
            best = int(np.argmin(gap + rough * weight))
            texts[here] = f"java:{rows[best][0]}"
            report.append({"block": rows[best][4], "wanted": colours.to_hex(colours.from_oklab(centre)), "difference": round(float(gap[best]) * 100, 1), "count": int(here.sum())})
        merged: dict = {}
        for r in sorted(report, key=lambda r: -r["count"]):
            if r["block"] in merged:
                merged[r["block"]]["count"] += r["count"]
            else:
                merged[r["block"]] = r
        report = list(merged.values())
        texts[clear > 0.5] = "java:glass"
    if half:
        made: dict = {}
        for i, where in half.items():
            name = str(texts[i]).removeprefix("java:").partition("[")[0]
            if name not in made:
                made[name] = _slab(world, name)
            if made[name]:
                texts[i] = f"java:{made[name]}[type={where}]"
    if interior != "hollow":
        shell = np.zeros(grid, bool)
        shell[tuple(cells.T)] = True
        inside = np.argwhere(_fill(shell))
        common = Counter(texts.tolist()).most_common(1)[0][0]
        common = common if "glass" not in common and "_slab" not in common else "java:stone"
        fill = common if interior == "solid" else interior
        world.resolve(fill)
        cells = np.vstack([cells, inside])
        texts = np.concatenate([texts, np.full(len(inside), fill, object)])
        if len(cells) > 4 * MAX_CELLS:
            raise ValueError("Filled in, that is too many blocks. Use interior='hollow' or a smaller size.")
    shift = np.array(origin) - (grid[0] // 2, 0, grid[2] // 2)
    pos = (cells + shift).astype(np.int32)
    none = Cells.of([], [])
    name = path.stem if path.stem != "model" else path.parent.name

    def run():
        dim = world.dim(dimension)
        blocks, extras = objects._resolve(Cells.of(pos, texts.tolist()))
        o = Obj(id, "captured", dim, tuple(origin), "south", none, none, parent, {}, tuple(tags))
        objects._set(objects._put(o, pos, blocks, extras, overwrite, create))
        lo, hi = objects.box(objects.all[id])
        return {
            "id": id, "file": str(path), "name": name, "from": lo.tolist(), "to": hi.tolist(), "blocks": len(pos),
            "model_size": [round(float(v), 3) for v in span], "triangles": int(sum(len(m.faces) for m in meshes)),
            **({"materials": report[:20]} if report else {}),
        }  # fmt: skip

    return objects._run(run)


def _slab(world, name: str) -> Optional[str]:
    slab = variant(name, "slab")
    try:
        world.resolve(f"java:{slab}")
    except ValueError:
        return None
    return slab


def picture_palette(world, file: str, count: int, only: list[str], avoid: list[str], shapes: list[str], smooth: bool):
    """The main colours of a picture, and blocks that match them."""
    from PIL import Image

    if file.startswith("https:"):
        import hashlib

        path = folder() / "pictures" / hashlib.sha256(file.encode()).hexdigest()[:16]
        if not path.is_file():
            fetch(file, path, 40_000_000)
    else:
        path = Path(file).expanduser()
    if not path.is_file():
        raise ValueError(f"There is no picture {path}.")
    try:
        img = Image.open(path)
        img.draft("RGB", (400, 400))
        img = img.convert("RGBA")
    except Exception as e:
        raise ValueError(f"{path.name} could not be read as a picture: {e}") from None
    img.thumbnail((200, 200))
    px = np.asarray(img, float).reshape(-1, 4)
    labs = colours.oklab(px[px[:, 3] > 128][:, :3])
    if not len(labs):
        raise ValueError("That picture is completely see-through.")
    centres, near = cluster(labs, count)
    share = np.bincount(near, minlength=len(centres)) / len(near)
    order = np.argsort(-share)
    wanted = [colours.to_hex(colours.from_oklab(centres[i])) for i in order]
    found, _, swatch = world.spectrum(wanted, len(wanted), only, avoid, shapes, smooth, False)
    for s, i in zip(found, order):
        s["share"] = f"{share[i] * 100:.0f}%"
    ramp = [found[k]["block"] for k in np.argsort([centres[i][0] for i in order])]
    return found, " > ".join(dict.fromkeys(ramp)), swatch
