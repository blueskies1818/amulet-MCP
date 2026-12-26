"""Draw a region as a picture, using block models and textures from an installed Java client.

Nothing from the game is shipped here. Without a Java install, blocks are drawn as plain coloured cubes.
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image

# name -> (yaw, pitch). Yaw is the side the camera stands on: 0 = south, 90 = east, 180 = north.
VIEWS = {
    "southeast": (45, 30), "northeast": (135, 30), "northwest": (225, 30), "southwest": (315, 30),
    "south": (0, 0), "east": (90, 0), "north": (180, 0), "west": (270, 0), "top": (0, 90),
}  # fmt: skip
SKY = np.array([150, 185, 225], np.float32)
DIRS = {"down": (0, -1, 0), "up": (0, 1, 0), "north": (0, 0, -1), "south": (0, 0, 1), "west": (-1, 0, 0), "east": (1, 0, 0)}
TINTS = {"water": (63, 118, 228), "leaves": (89, 150, 48), "spruce": (97, 153, 97), "birch": (128, 167, 85)}
GRASS = (124, 178, 80)
KEYWORDS = [
    ("water", (63, 118, 228)), ("lava", (220, 95, 20)), ("glass", (190, 215, 225)), ("leaves", (70, 120, 45)),
    ("grass", (110, 160, 70)), ("dirt", (134, 96, 67)), ("deepslate", (75, 75, 80)), ("blackstone", (45, 40, 48)),
    ("quartz", (235, 230, 222)), ("sand", (218, 206, 160)), ("brick", (125, 122, 120)), ("stone", (125, 125, 125)),
    ("dark_oak", (66, 43, 20)), ("spruce", (114, 84, 48)), ("birch", (192, 175, 121)), ("oak", (162, 130, 78)),
    ("gold", (246, 208, 61)), ("iron", (215, 215, 215)), ("lantern", (240, 190, 100)), ("torch", (250, 210, 110)),
    ("red", (160, 40, 35)), ("blue", (55, 60, 165)), ("green", (85, 110, 30)), ("white", (230, 230, 230)),
]  # fmt: skip
# Blocks the game draws with special code rather than a model: box in 1/16ths and a stand-in texture.
SPECIAL = [
    ("chest", (1, 0, 1, 15, 14, 15), "oak_planks"), ("shulker_box", (0, 0, 0, 16, 16, 16), None),
    ("wall_banner", (1, 0, 0, 15, 16, 2), "{colour}_wool"), ("banner", (6, 0, 6, 10, 30, 10), "{colour}_wool"),
    ("_bed", (0, 3, 0, 16, 9, 16), "{colour}_wool"), ("wall_hanging_sign", (1, 0, 7, 15, 10, 9), "oak_planks"),
    ("wall_sign", (0, 4, 0, 16, 12, 2), "oak_planks"), ("sign", (0, 6, 7, 16, 16, 9), "oak_planks"),
    ("wall_head", (4, 4, 0, 12, 12, 8), "bone_block_side"), ("head", (4, 0, 4, 12, 8, 12), "bone_block_side"),
    ("skull", (4, 0, 4, 12, 8, 12), "bone_block_side"), ("decorated_pot", (1, 0, 1, 15, 16, 15), "terracotta"),
]  # fmt: skip


def client_jar() -> Optional[Path]:
    """Newest plain Java client on this computer, or AMULET_MCP_JAR."""
    if os.environ.get("AMULET_MCP_JAR"):
        return Path(os.environ["AMULET_MCP_JAR"])
    base = Path(os.environ.get("APPDATA") or Path.home(), ".minecraft", "versions")
    jars = [j for j in base.glob("*/*.jar") if j.stem.replace(".", "").isdigit()]
    return max(jars, key=lambda j: tuple(map(int, j.stem.split("."))), default=None)


def _turn(p: np.ndarray, rx: int, ry: int) -> np.ndarray:
    """Rotate points about the block centre the way blockstate files mean it."""
    p = p - 0.5
    for _ in range(rx // 90 % 4):
        p = np.stack([p[:, 0], p[:, 2], -p[:, 1]], 1)
    for _ in range(ry // 90 % 4):
        p = np.stack([-p[:, 2], p[:, 1], p[:, 0]], 1)
    return p + 0.5


def _corners(face: str, a, b) -> np.ndarray:
    """Top-left, top-right, bottom-left of a face as seen from outside."""
    (x0, y0, z0), (x1, y1, z1) = a, b
    return np.array({
        "north": [(x1, y1, z0), (x0, y1, z0), (x1, y0, z0)],
        "south": [(x0, y1, z1), (x1, y1, z1), (x0, y0, z1)],
        "west": [(x0, y1, z0), (x0, y1, z1), (x0, y0, z0)],
        "east": [(x1, y1, z1), (x1, y1, z0), (x1, y0, z1)],
        "up": [(x0, y1, z0), (x1, y1, z0), (x0, y1, z1)],
        "down": [(x0, y0, z1), (x1, y0, z1), (x0, y0, z0)],
    }[face], float)  # fmt: skip


def _default_uv(face: str, a, b):
    (x0, y0, z0), (x1, y1, z1) = a, b
    return {
        "north": (16 - x1, 16 - y1, 16 - x0, 16 - y0), "south": (x0, 16 - y1, x1, 16 - y0),
        "west": (z0, 16 - y1, z1, 16 - y0), "east": (16 - z1, 16 - y1, 16 - z0, 16 - y0),
        "up": (x0, z0, x1, z1), "down": (x0, 16 - z1, x1, 16 - z0),
    }[face]  # fmt: skip


class Assets:
    def __init__(self, jar: Optional[Path]):
        self.zip = zipfile.ZipFile(jar) if jar and jar.is_file() else None
        self.names = set(self.zip.namelist()) if self.zip else set()

    def _json(self, kind: str, name: str) -> Optional[dict]:
        path = f"assets/minecraft/{kind}/{name.removeprefix('minecraft:')}.json"
        return json.loads(self.zip.read(path)) if path in self.names else None

    @lru_cache(maxsize=None)
    def texture(self, name: str) -> Optional[np.ndarray]:
        path = f"assets/minecraft/textures/{name.removeprefix('minecraft:')}.png"
        if path not in self.names:
            return None
        img = Image.open(io.BytesIO(self.zip.read(path))).convert("RGBA")
        side = min(img.size)  # animated textures stack their frames downwards
        return np.asarray(img.crop((0, 0, img.width, side)), np.uint8)

    @lru_cache(maxsize=None)
    def model(self, name: str) -> tuple[list, dict]:
        data = self._json("models", name) or {}
        elements, textures = self.model(data["parent"]) if "parent" in data else ([], {})
        own = {k: v["sprite"] if isinstance(v, dict) else v for k, v in data.get("textures", {}).items()}
        return data.get("elements", elements), {**textures, **own}

    @staticmethod
    def _when(cond: dict, props: dict) -> bool:
        if "OR" in cond:
            return any(Assets._when(c, props) for c in cond["OR"])
        if "AND" in cond:
            return all(Assets._when(c, props) for c in cond["AND"])
        return all(props.get(k) in str(v).lower().split("|") for k, v in cond.items())

    def faces(self, name: str, props: dict) -> list[dict]:
        """Every textured face of a block: corners in block units, texture, uv, culling direction."""
        out = []
        for alias in (name, name.removeprefix("iron_"), f"iron_{name}"):
            state = self._json("blockstates", alias) if self.zip else None
            if state:
                break
        applied, borrowed = [], None
        if self.zip and not state:
            # Newer than the installed client: use the stone brick shape with this material's own texture.
            for kind in ("stairs", "slab", "wall"):
                stem = name.removesuffix(f"_{kind}")
                skin = next((t for t in (stem, f"{stem}s", f"{stem}_planks") if f"assets/minecraft/textures/block/{t}.png" in self.names), None)
                if stem != name and skin:
                    state, borrowed = self._json("blockstates", f"stone_brick_{kind}"), f"block/{skin}"
        if state and "variants" in state:
            for key, value in state["variants"].items():
                want = dict(p.split("=") for p in key.split(",") if "=" in p)
                if all(props.get(k, v) == v for k, v in want.items()):
                    applied.append(value)
                    break
        elif state:
            applied = [p["apply"] for p in state["multipart"] if "when" not in p or self._when(p["when"], props)]
        for choice in applied:
            choice = choice[0] if isinstance(choice, list) else choice
            elements, textures = self.model(choice["model"])
            if borrowed:
                textures = {k: borrowed for k in textures}
            for el in elements:
                out += self._element(name, el, textures, choice.get("x", 0), choice.get("y", 0))
        return out or self._fallback(name, props)

    def _element(self, name: str, el: dict, textures: dict, rx: int, ry: int) -> list[dict]:
        out = []
        a, b = el["from"], el["to"]
        for face, spec in el.get("faces", {}).items():
            tex = spec["texture"]
            for _ in range(9):
                if not tex.startswith("#"):
                    break
                tex = textures.get(tex[1:], "missing")
            pixels = self.texture(tex)
            if pixels is None:
                continue
            pts = _corners(face, a, b) / 16
            normal = np.array([[0.5, 0.5, 0.5], np.array(DIRS[face]) + 0.5])
            r = el.get("rotation")
            if r and "axis" in r:
                pts, normal = self._tilt(pts, r), self._tilt(normal, r)
            pts, normal = _turn(pts, rx, ry), _turn(normal, rx, ry)
            cull = None
            if "cullface" in spec:
                cull = tuple(np.rint(_turn(np.array([DIRS[face]]) + 0.5, rx, ry)[0] - 0.5).astype(int))
            out.append({
                "pts": pts, "normal": normal[1] - normal[0], "tex": pixels,
                "uv": spec.get("uv") or _default_uv(face, a, b), "spin": spec.get("rotation", 0) // 90,
                "tint": self._tint(name, tex) if "tintindex" in spec else None, "cull": cull,
            })  # fmt: skip
        return out

    @staticmethod
    def _tilt(p: np.ndarray, r: dict) -> np.ndarray:
        o, t = np.array(r["origin"]) / 16, np.radians(r.get("angle", 0))
        i, j = {"x": (1, 2), "y": (2, 0), "z": (0, 1)}[r["axis"]]
        q = p - o
        u, v = q[:, i].copy(), q[:, j].copy()
        q[:, i], q[:, j] = u * np.cos(t) - v * np.sin(t), u * np.sin(t) + v * np.cos(t)
        if r.get("rescale"):
            q[:, [i, j]] /= np.cos(t)
        return q + o

    @staticmethod
    def _tint(name: str, tex: str):
        if re.search(r"^(cherry|pale_oak|azalea|flowering_azalea)_leaves$", name):
            return None  # already in their own colour
        if "leaves" in name or "vine" in name:
            return next((TINTS[k] for k in ("spruce", "birch") if k in name), TINTS["leaves"])
        return GRASS

    def _fallback(self, name: str, props: dict) -> list[dict]:
        box, tex, tint = (0, 0, 0, 16, 16, 16), None, None
        if name in ("air", "cave_air", "void_air", "barrier", "light", "structure_void", "moving_piston"):
            return []
        for key, shape, stand_in in SPECIAL:
            if name.endswith(key):
                box = shape
                tex = self.texture("block/" + (stand_in or name).replace("{colour}", name.removesuffix(key).strip("_") or "white"))
                break
        if name in ("water", "lava"):
            tex, box = self.texture(f"block/{name}_still"), (0, 0, 0, 16, 14 if props.get("level", "0") == "0" else 8, 16)
            tint = TINTS["water"] if name == "water" else None
        if tex is None:
            tex = self.texture(f"block/{name}")
        if tex is None:
            colour = next((c for k, c in KEYWORDS if k in name), None)
            if colour is None:
                h = zlib.crc32(name.encode())
                colour = (90 + h % 110, 90 + h // 256 % 110, 90 + h // 65536 % 110)
            tex = np.full((16, 16, 4), 255, np.uint8)
            tex[..., :3] = colour
        full = box == (0, 0, 0, 16, 16, 16)
        turn = {"south": 0, "west": 90, "north": 180, "east": 270}.get(props.get("facing"), 0)
        a, b = box[:3], box[3:]
        return [{
            "pts": _turn(_corners(f, a, b) / 16, 0, turn), "normal": _turn(np.array([np.array(n) + 0.5]), 0, turn)[0] - 0.5,
            "tex": tex, "uv": _default_uv(f, [min(v, 16) for v in a], [min(v, 16) for v in b]), "spin": 0, "tint": tint,
            "guess": True, "cull": n if full or name in ("water", "lava") and n[1] <= 0 else None,
        } for f, n in DIRS.items()]  # fmt: skip


@lru_cache(maxsize=1)
def assets() -> Assets:
    return Assets(client_jar())


def _axes(yaw: float, pitch: float):
    """Screen right, screen up and towards-the-camera as world vectors."""
    y, p = np.radians(yaw), np.radians(pitch)
    toward = np.array([np.sin(y) * np.cos(p), np.sin(p), np.cos(y) * np.cos(p)])
    right = np.array([np.cos(y), 0, -np.sin(y)])
    return right, np.cross(toward, right), toward


class Scene:
    """Blocks as an id grid, plus the list of faces for each id."""

    def __init__(self, grid: np.ndarray, blocks: list[tuple[str, dict]]):
        self.grid = grid
        self.faces = [assets().faces(*b) for b in blocks]
        solid = np.array([self._is_cube(f) for f in self.faces] + [False])
        same = [n for n, _ in blocks]
        self.liquid = np.array([n in ("water", "lava") or "glass" in n and "pane" not in n for n in same] + [False])
        padded = np.full([s + 2 for s in grid.shape], len(blocks), np.int32)
        padded[1:-1, 1:-1, 1:-1] = grid
        self.padded, self.solid = padded, solid
        self.where = {}
        order = np.argsort(grid, axis=None, kind="stable")
        ids, starts = np.unique(grid.ravel()[order], return_index=True)
        for i, part in zip(ids, np.split(order, starts[1:])):
            self.where[int(i)] = np.stack(np.unravel_index(part, grid.shape), 1)

    @staticmethod
    def _is_cube(faces: list[dict]) -> bool:
        covered = {f["cull"] for f in faces if f["cull"] and f["tex"][..., 3].min() > 250 and np.ptp(f["pts"], axis=0).sum() > 1.99}
        return len(covered) == 6

    def draw(self, yaw: float, pitch: float, scale: float, colour: bool):
        """Rasterise with a depth buffer. Returns (rgb, normal light, depth, origin)."""
        right, up, toward = _axes(yaw, pitch)
        sx, sy, sz = self.grid.shape
        corners = np.array([(x, y, z) for x in (0, sx) for y in (0, sy) for z in (0, sz)], float)
        u, v = corners @ right * scale, -(corners @ up) * scale
        origin = np.array([u.min() - 2, v.min() - 2])
        w, h = int(np.ceil(np.ptp(u))) + 4, int(np.ceil(np.ptp(v))) + 4
        depth = np.full(w * h, -np.inf, np.float32)
        rgb = np.tile(SKY, (w * h, 1)) if colour else None
        shade = np.zeros((w * h, 3), np.float32) if colour else None
        for i, cells in self.where.items():
            for face in self.faces[i]:
                if face["normal"] @ toward <= 1e-6:
                    continue
                at = cells
                if face["cull"] is not None:
                    near = self.padded[tuple((cells + 1 + np.array(face["cull"])).T)]
                    hidden = self.solid[near] | ((near == i) & self.liquid[i])
                    at = cells[~hidden]
                if len(at):
                    self._face(face, at, right, up, toward, scale, origin, w, h, depth, rgb, shade)
        shape = (h, w)
        return (
            rgb.reshape(h, w, 3) if colour else None, shade.reshape(h, w, 3) if colour else None,
            depth.reshape(shape), origin,
        )  # fmt: skip

    @staticmethod
    def _face(face, at, right, up, toward, scale, origin, w, h, depth, rgb, shade):
        p = face["pts"]
        flat = np.stack([p @ right * scale, -(p @ up) * scale], 1)
        e1, e2 = flat[1] - flat[0], flat[2] - flat[0]
        det = e1[0] * e2[1] - e1[1] * e2[0]
        if abs(det) < 1e-6:
            return
        quad = np.array([flat[0], flat[1], flat[2], flat[1] + e2])
        lo = np.floor(quad.min(0)).astype(int)
        nx, ny = (np.ceil(quad.max(0)).astype(int) - lo + 1).tolist()
        px, py = (g.ravel() for g in np.meshgrid(np.arange(nx) + lo[0], np.arange(ny) + lo[1]))
        z_at, z1, z2 = p @ toward
        z1, z2 = z1 - z_at, z2 - z_at
        tex, (u0, v0, u1, v1) = face["tex"], face["uv"]
        th, tw = tex.shape[:2]
        for start in range(0, len(at), max(1, 4_000_000 // len(px))):
            cell = at[start : start + max(1, 4_000_000 // len(px))].astype(float)
            sx, sy = cell @ right * scale - origin[0], -(cell @ up) * scale - origin[1]
            bx, by = np.floor(sx), np.floor(sy)
            dx = px + 0.5 - (sx - bx)[:, None] - flat[0, 0]
            dy = py + 0.5 - (sy - by)[:, None] - flat[0, 1]
            a, b = (dx * e2[1] - dy * e2[0]) / det, (dy * e1[0] - dx * e1[1]) / det
            n, k = np.nonzero((a >= 0) & (a < 1) & (b >= 0) & (b < 1))
            if not len(n):
                continue
            a, b = a[n, k], b[n, k]
            idx = ((by[n] + py[k]) * w + bx[n] + px[k]).astype(np.int64)
            z = ((cell @ toward)[n] + z_at + a * z1 + b * z2).astype(np.float32)
            s, t = a, b
            for _ in range(face["spin"]):
                s, t = t, 1 - s
            tx = np.clip((u0 + (u1 - u0) * s) / 16 * tw, 0, tw - 1).astype(int)
            ty = np.clip((v0 + (v1 - v0) * t) / 16 * th, 0, th - 1).astype(int)
            texel = tex[ty, tx]
            keep = (texel[:, 3] > 60) & (z > depth[idx])
            idx, z, texel = idx[keep], z[keep], texel[keep]
            np.maximum.at(depth, idx, z)
            if rgb is not None:
                win = depth[idx] == z
                idx, c = idx[win], texel[win, :3].astype(np.float32)
                rgb[idx] = c * (np.array(face["tint"], np.float32) / 255) if face["tint"] else c
                shade[idx] = face["normal"]


def picture(grid: np.ndarray, blocks: list[tuple[str, dict]], yaw: float, pitch: float, size: int, shadows: bool = True) -> Image.Image:
    scene = Scene(grid, blocks)
    right, up, toward = _axes(yaw, pitch)
    dims = np.array(grid.shape, float)
    extent = max(np.abs(right) @ dims, np.abs(up) @ dims, 1)
    final = min(size / extent, 64)
    over = 2 if size * 2 <= 3200 else 1
    scale = final * over
    rgb, normals, depth, origin = scene.draw(yaw, pitch, scale, True)
    hit = np.isfinite(depth)
    # The sun stands over the viewer's left shoulder, so shapes always have a lit and a shaded side.
    sun = (yaw - 35, 50)
    sr, su, st = _axes(*sun)
    light = np.clip(normals @ st, 0, None)
    if shadows:
        sscale = min(1600 / max(np.abs(sr) @ dims, np.abs(su) @ dims, 1), 16)
        _, _, smap, sorigin = scene.draw(*sun, sscale, False)
        v, u = np.nonzero(hit)
        x, y = (u + 0.5 + origin[0]) / scale, -(v + 0.5 + origin[1]) / scale
        world = x[:, None] * right + y[:, None] * up + depth[hit][:, None] * toward + normals[hit] * 0.08
        mu = np.clip((world @ sr * sscale - sorigin[0]).astype(int), 0, smap.shape[1] - 1)
        mv = np.clip((-(world @ su) * sscale - sorigin[1]).astype(int), 0, smap.shape[0] - 1)
        dark = smap[mv, mu] > world @ st + 0.15
        lit = light[hit]
        lit[dark] = 0
        light[hit] = lit
    fill = 0.52 + 0.10 * normals[..., 1] + 0.05 * np.abs(normals[..., 0])
    rgb[hit] *= (fill + 0.62 * light)[hit][:, None]
    img = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
    return img.resize((max(1, img.width // over), max(1, img.height // over)), Image.BOX) if over > 1 else img


def png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()
