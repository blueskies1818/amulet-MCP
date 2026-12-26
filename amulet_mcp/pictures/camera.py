"""Pictures from inside a build: a perspective camera at any point, with the game's own kind of light."""

from __future__ import annotations

import numpy as np
from PIL import Image

from amulet_mcp.pictures import render
from amulet_mcp.geometry import solids
from amulet_mcp.geometry import walk

# How bright each side is drawn, as in the game: tops, then north and south, then east and west.
SHADE = np.array([0.62, 1.0, 0.82])


class Faces:
    """Every face of every kind of block in flat arrays, so that all rays can be tested at once."""

    def __init__(self, blocks: list[tuple[str, dict]]):
        self.first, self.count = np.zeros(len(blocks), int), np.zeros(len(blocks), int)
        rows, pixels, known, size = [], [], {}, 0
        for i, block in enumerate(blocks):
            faces = render.assets().faces(*block)
            self.first[i], self.count[i] = len(rows), len(faces)
            for f in faces:
                if id(f["tex"]) not in known:
                    known[id(f["tex"])] = size
                    pixels.append(f["tex"].reshape(-1, 4))
                    size += len(pixels[-1])
                rows.append((f, known[id(f["tex"])]))
        pts = np.array([f["pts"] for f, _ in rows], float)
        self.p, self.e1, self.e2 = pts[:, 0], pts[:, 1] - pts[:, 0], pts[:, 2] - pts[:, 0]
        self.n = np.cross(self.e2, self.e1)
        out = np.array([f["normal"] for f, _ in rows], float)
        self.n *= np.sign((self.n * out).sum(1))[:, None]
        self.uv = np.array([f["uv"] for f, _ in rows], float) / 16
        self.spin = np.array([f["spin"] % 4 for f, _ in rows], int)
        self.tint = np.array([f["tint"] or (255, 255, 255) for f, _ in rows], float) / 255
        self.tex = np.array([t for _, t in rows], int)
        self.shape = np.array([f["tex"].shape[:2] for f, _ in rows], int)
        self.pixels = np.concatenate(pixels)
        # Solved once: a = (x - p) . g1 and b = (x - p) . g2 give the place on the face.
        a, b, c = (self.e1**2).sum(1), (self.e1 * self.e2).sum(1), (self.e2**2).sum(1)
        det = np.where(a * c - b * b < 1e-12, np.inf, a * c - b * b)[:, None]
        self.g1 = (self.e1 * c[:, None] - self.e2 * b[:, None]) / det
        self.g2 = (self.e2 * a[:, None] - self.e1 * b[:, None]) / det


def _sky(d: np.ndarray) -> np.ndarray:
    up = np.clip(d[:, 1:2], 0, 1) ** 0.6
    return np.array([190, 212, 238]) * (1 - up) + np.array([104, 150, 222]) * up


def light(grid: np.ndarray, blocks: list[tuple[str, dict]]) -> np.ndarray:
    """0 to 15 in each cell, from the open sky and from lamps."""
    kinds = [(n, tuple(sorted(p.items()))) for n, p in blocks]
    dull = np.array([solids.opaque(*k) for k in kinds])[grid]
    shut = dull | np.array([n.endswith(("_slab", "_stairs", "leaves")) or n in ("water", "lava") for n, _ in blocks])[grid]
    glow = np.array([solids.glow(*k) for k in kinds], np.int8)[grid]
    open_sky = np.cumsum(shut[:, ::-1], 1)[:, ::-1] == 0
    return walk.spread(np.where(open_sky, np.int8(15), glow), ~dull)


def picture(grid: np.ndarray, blocks: list[tuple[str, dict]], eye: np.ndarray, aim: np.ndarray, fov: float, width: int, height: int) -> Image.Image:
    """eye and aim are in the grid's own coordinates."""
    forward = aim - eye
    if np.linalg.norm(forward) < 1e-6:
        raise ValueError("look_at must differ from position.")
    forward = forward / np.linalg.norm(forward)
    side = np.cross(forward, (0, 1, 0))
    right = side / np.linalg.norm(side) if np.linalg.norm(side) > 1e-6 else np.array([1.0, 0, 0])
    up = np.cross(right, forward)
    over = 2 if width * height <= 700_000 else 1
    w, h = width * over, height * over
    reach = np.tan(np.radians(fov) / 2)
    X, Y = np.meshgrid((np.arange(w) + 0.5) / w * 2 - 1, 1 - (np.arange(h) + 0.5) / h * 2)
    d = forward + X.reshape(-1, 1) * reach * right + Y.reshape(-1, 1) * reach * h / w * up
    d /= np.linalg.norm(d, axis=1)[:, None]
    d[np.abs(d) < 1e-9] = 1e-9
    colour = _sky(d)
    faces, bright = Faces(blocks), light(grid, blocks)
    level = 0.22 + 0.78 * (np.arange(16) / 15) ** 1.3

    size = np.array(grid.shape)
    # One flat array with a rim around it, so a ray that leaves the region is found by its cell alone.
    rim = len(blocks)
    padded = np.full(size + 2, rim, np.int32)
    padded[1:-1, 1:-1, 1:-1] = grid
    padded, strides = padded.ravel(), np.array([(size[1] + 2) * (size[2] + 2), size[2] + 2, 1])
    bright = np.pad(bright, 1).ravel()
    count = np.append(faces.count, 0)
    stops = np.append(faces.count > 0, True)[padded]
    # Skip ahead to the region when the camera stands outside it.
    t0, t1 = (0 - eye) / d, (size - eye) / d
    enter = np.maximum(np.minimum(t0, t1).max(1), 0)
    ray = np.nonzero(np.maximum(t0, t1).min(1) > enter + 1e-6)[0]
    dirs, t = d[ray], enter[ray] + 1e-6
    cell = np.clip(np.floor(eye + dirs * t[:, None]).astype(int), 0, size - 1)
    nxt = ((cell + (dirs > 0)) - eye) / dirs
    at_cell = (cell + 1) @ strides
    move = (np.sign(dirs).astype(int) * strides).ravel()
    delta = (1 / np.abs(dirs)).ravel()
    nxt, before = nxt.ravel(), at_cell.copy()
    base = np.arange(len(ray)) * 3
    dead = np.zeros(len(ray), bool)
    while len(ray):
        hit = np.nonzero(stops[at_cell] & ~dead)[0]
        kind = padded[at_cell[hit]]
        dead[hit[kind == rim]] = True
        hit, kind = hit[kind != rim], kind[kind != rim]
        if len(hit):
            n = count[kind]
            who = np.repeat(np.arange(len(hit)), n)
            offset = np.arange(len(who)) - np.repeat(np.cumsum(n) - n, n)
            f = faces.first[kind[who]] + offset
            who = hit[who]
            slope = (faces.n[f] * dirs[who]).sum(1)
            front = slope < -1e-9
            who, f, slope = who[front], f[front], slope[front]
            corner = np.stack(np.unravel_index(at_cell[who], size + 2), 1) - 1
            start = eye - corner - faces.p[f]
            far = -(faces.n[f] * start).sum(1) / slope
            at = start + dirs[who] * far[:, None]
            a, b = (at * faces.g1[f]).sum(1), (at * faces.g2[f]).sum(1)
            ok = (a >= -1e-6) & (a <= 1 + 1e-6) & (b >= -1e-6) & (b <= 1 + 1e-6) & (far > 0.02)
            who, f, far, a, b = who[ok], f[ok], far[ok], a[ok], b[ok]
            for s in range(1, 4):
                turn = faces.spin[f] >= s
                a, b = np.where(turn, b, a), np.where(turn, 1 - a, b)
            uv, shape = faces.uv[f], faces.shape[f]
            u = np.clip((uv[:, 0] + (uv[:, 2] - uv[:, 0]) * a) * shape[:, 1], 0, shape[:, 1] - 1).astype(int)
            v = np.clip((uv[:, 1] + (uv[:, 3] - uv[:, 1]) * b) * shape[:, 0], 0, shape[:, 0] - 1).astype(int)
            texel = faces.pixels[faces.tex[f] + v * shape[:, 1] + u]
            ok = texel[:, 3] > 60
            who, f, far, texel = who[ok], f[ok], far[ok], texel[ok]
            order = np.lexsort((far, who))
            who, first = np.unique(who[order], return_index=True)
            f, texel = f[order][first], texel[order][first]
            if len(who):
                lit = np.maximum(bright[before[who]], bright[at_cell[who]])
                normal = faces.n[f] / np.linalg.norm(faces.n[f], axis=1)[:, None]
                shade = (normal**2 * SHADE).sum(1)
                shade = np.where(normal[:, 1] < -0.5, 0.55, shade)
                colour[ray[who]] = texel[:, :3] * faces.tint[f] * (shade * level[lit])[:, None]
                dead[who] = True
        x, y, z = nxt[base], nxt[base + 1], nxt[base + 2]
        i = base + np.where(x <= y, np.where(x <= z, 0, 2), np.where(y <= z, 1, 2))
        before = at_cell
        at_cell = np.where(dead, at_cell, at_cell + move[i])
        nxt[i] += delta[i]
        if dead.mean() > 0.12:
            keep = ~dead
            wide = np.repeat(keep, 3)
            ray, dirs, at_cell, before = ray[keep], dirs[keep], at_cell[keep], before[keep]
            move, delta, nxt, dead = move[wide], delta[wide], nxt[wide], dead[keep]
            base = base[: len(ray)]
    img = Image.fromarray(np.clip(colour, 0, 255).astype(np.uint8).reshape(h, w, 3))
    return img.resize((width, height), Image.BOX) if over > 1 else img


def open_up(grid: np.ndarray, blocks: list[tuple[str, dict]], toward, cut_x, cut_z, hide_roof: bool) -> np.ndarray:
    """Take away what hides the inside: a slice on the camera's side, or everything above the topmost rooms."""
    grid = grid.copy()
    if cut_x is not None:
        grid[slice(max(cut_x + 1, 0), None) if toward[0] >= -1e-9 else slice(0, max(cut_x, 0))] = 0
    if cut_z is not None:
        grid[:, :, slice(max(cut_z + 1, 0), None) if toward[2] >= -1e-9 else slice(0, max(cut_z, 0))] = 0
    if hide_roof:
        air = np.array([n in solids.AIR for n, _ in blocks])[grid]
        sx, sy, sz = grid.shape
        above = np.cumsum(~air[:, ::-1], 1)[:, ::-1] > 0  # something here or higher up
        room = air & above
        room[:, 1:] &= air[:, :-1]
        room[:, 0] = False
        ceiling = np.where(room.any(1), sy - 1 - room[:, ::-1].argmax(1), -1)
        # Walls have no gap of their own: cut them level with the rooms beside them.
        near = np.pad(ceiling, 2, constant_values=-1)
        near = np.max([near[2 + i : 2 + i + sx, 2 + k : 2 + k + sz] for i in range(-2, 3) for k in range(-2, 3)], 0)
        level = np.where(ceiling >= 0, ceiling, near)
        y = np.arange(sy)[None, :, None]
        grid[(level[:, None] >= 0) & (y > level[:, None])] = 0
    return grid
