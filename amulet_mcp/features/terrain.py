"""Shape and dress the ground. Buildings, trees, water and named objects are never touched."""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Optional

import numpy as np

from amulet_mcp.geometry import parts
from amulet_mcp.core.objects import Cells, Obj
from amulet_mcp.core.paint import noise

SOIL = {"grass_block", "dirt", "podzol", "mycelium", "coarse_dirt", "rooted_dirt", "dirt_with_roots", "moss_block", "pale_moss_block", "mud"}
GROUND = SOIL | {
    "sand", "red_sand", "gravel", "clay", "stone", "deepslate", "granite", "diorite", "andesite", "tuff", "calcite", "sandstone",
    "red_sandstone", "terracotta", "bedrock", "snow_block", "snow", "dirt_path", "grass_path", "cobblestone", "mossy_cobblestone", "packed_ice",
}  # fmt: skip
PLANTS = {
    "short_grass", "tall_grass", "grass", "fern", "large_fern", "bush", "firefly_bush", "dead_bush", "deadbush", "leaf_litter", "wildflowers",
    "pink_petals", "poppy", "dandelion", "cornflower", "azure_bluet", "oxeye_daisy", "allium", "blue_orchid", "lily_of_the_valley",
    "red_tulip", "orange_tulip", "white_tulip", "pink_tulip", "sunflower", "lilac", "rose_bush", "peony", "sweet_berry_bush",
    "brown_mushroom", "red_mushroom", "snow_layer", "short_dry_grass", "tall_dry_grass", "moss_carpet",
}  # fmt: skip
TALL = {"tall_grass", "large_fern", "sunflower", "lilac", "rose_bush", "peony"}
MAX_COLUMNS = 40_000
MEADOW = "62%java:short_grass, 12%java:fern, 8%java:tall_grass, 5%java:bush, 5%java:poppy, 4%java:dandelion, 4%java:cornflower"
CLIFF = "55%stone, 25%andesite, 20%cobblestone"


def rolling(X, Z, size: float, seed: int) -> np.ndarray:
    """Smooth random hills between 0 and 1, about `size` blocks across, with finer detail on top."""
    total, weight, amount = 0.0, 0.0, 1.0
    for octave in range(3):
        u, v = np.asarray(X) / size, np.asarray(Z) / size
        i, j = np.floor(u).astype(int), np.floor(v).astype(int)
        f, g = u - i, v - j
        f, g = f * f * (3 - 2 * f), g * g * (3 - 2 * g)
        at = lambda a, b: noise(i + a, np.zeros_like(i), j + b, seed + octave)
        total = total + amount * ((at(0, 0) * (1 - f) + at(1, 0) * f) * (1 - g) + (at(0, 1) * (1 - f) + at(1, 1) * f) * g)
        weight, amount, size = weight + amount, amount / 2, max(size / 2, 1.5)
    return total / weight


def ease(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


@dataclass
class Ground:
    dim: str
    lo: np.ndarray
    grid: np.ndarray  # x, y, z -> palette index
    palette: list
    h: np.ndarray  # height index of the ground in each column
    free: np.ndarray  # columns that may be changed
    plant: np.ndarray
    X: np.ndarray
    Z: np.ndarray


class Terrain:
    def __init__(self, world):
        self.w = world

    def _names(self, palette) -> list[str]:
        out = []
        for b in palette:
            native = self.w._native(b)
            out.append(native.base_name if hasattr(native, "base_name") and not native.extra_blocks else "?")
        return out

    def look(self, dimension: str, a, b, create: bool) -> Ground:
        from amulet.api.selection import SelectionBox

        w, dim = self.w, self.w.dim(dimension)
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        if np.prod(hi - lo + 1) > MAX_COLUMNS:
            raise ValueError(f"That is {np.prod(hi - lo + 1):,} columns; the limit is {MAX_COLUMNS:,} (200x200). Split it up.")
        bounds = w.level.bounds(dim)
        box = SelectionBox((int(lo[0]), int(bounds.min_y), int(lo[1])), (int(hi[0]) + 1, int(bounds.max_y), int(hi[1]) + 1))
        w._ensure_chunks(dim, box, create)
        grid, palette = w.grid(dim, box)
        names = self._names(palette)
        ground = np.array([n in GROUND for n in names])
        plant = np.array([n in PLANTS for n in names])
        empty = np.array([n in ("air", "cave_air", "void_air") for n in names]) | plant
        solid = ~empty[grid]
        h = grid.shape[1] - 1 - np.argmax(solid[:, ::-1], axis=1)
        X, Z = np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1), indexing="ij")
        i, k = np.indices(h.shape)
        # Walls often contain natural stone. So a column only counts as ground if nothing man-made is near its
        # top, and bare rock does not count beside something built that is about as high.
        natural = ground | empty | np.array([n.endswith("_ore") or n in ("water", "lava") for n in names])
        free = solid.any(1) & ground[grid[i, h, k]]
        for d in range(1, 25):
            free = free & (natural[grid[i, np.maximum(h - d, 0), k]] | (h < d))
        rock = ~np.array([n in SOIL for n in names])[grid[i, h, k]]
        for _ in range(8):
            tall = np.pad(np.where(free, -1, h), 1, constant_values=-1)
            beside = np.maximum.reduce([np.roll(tall, (p, q), (0, 1))[1:-1, 1:-1] for p in (-1, 0, 1) for q in (-1, 0, 1)])
            caught = free & rock & (beside >= h - 1)
            if not caught.any():
                break
            free = free & ~caught
        base = np.array([lo[0], int(bounds.min_y), lo[1]])
        for o in w.objects.all.values():
            if o.dimension == dim:
                p = o.cells.pos[:, [0, 2]] - lo
                p = p[((p >= 0) & (p < h.shape)).all(1)]
                free[p[:, 0], p[:, 1]] = False
        return Ground(dim, base, grid, palette, h, free, plant, X, Z)

    @staticmethod
    def near_built(free: np.ndarray, reach: int) -> np.ndarray:
        """0 beside something built, rising to 1 `reach` blocks away."""
        if reach < 1:
            return np.ones(free.shape)
        dist = np.where(free, reach, 0)
        for step in range(1, reach):
            p = np.pad(dist, 1, constant_values=reach)
            close = np.minimum.reduce([p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
            dist = np.minimum(dist, close + 1)
        return dist / max(reach, 1)

    @staticmethod
    def _oval(g: Ground, seed: int, wobble: float = 0.35) -> np.ndarray:
        """0 in the middle of the area to 1 at an uneven edge."""
        sx, sz = g.h.shape
        d = np.hypot((np.arange(sx) - (sx - 1) / 2)[:, None] / (sx / 2), (np.arange(sz) - (sz - 1) / 2)[None] / (sz / 2))
        return d * (1 + wobble * rolling(g.X, g.Z, max(4, min(sx, sz) / 3), seed + 50))

    def _ids(self, g: Ground, text: str, X, Y, Z, seed: int) -> np.ndarray:
        paint, options = self.w.paint(text, seed)
        first = len(g.palette)
        g.palette += [b for b, _ in options]
        Y = np.asarray(Y)
        return first + paint.pick(X, Y, Z, int(Y.min()), int(Y.max()))

    def _apply(self, g: Ground, new: np.ndarray) -> int:
        where = np.argwhere(new != g.grid)
        blocks = np.empty(len(where), object)
        ids = new[tuple(where.T)]
        for v in np.unique(ids):
            blocks[ids == v] = g.palette[int(v)]
        self.w.objects._write(g.dim, (where + g.lo).astype(np.int32), blocks, {})
        return len(where)

    def _reshape(self, g: Ground, target: np.ndarray, surface: Optional[str], under: str, cliff: str, bed: str, water: Optional[int], seed: int, rough: float = 0) -> dict:
        """Move the ground to new heights, carrying its surface and plants along."""
        top = g.grid.shape[1] - 4
        want = np.rint(target).astype(int)
        target = np.where(g.free, np.clip(want, 1, top), g.h)
        level = None if water is None else int(water) - int(g.lo[1])
        cols = np.argwhere(g.free & (target != g.h))
        if not len(cols):
            raise ValueError("Nothing to change here: the ground is already like that, or everything is built on.")
        new = g.grid.copy()
        x, z = cols.T
        X, Z, Y = g.X[x, z], g.Z[x, z], target[x, z]
        ids = lambda text, s: self._ids(g, text, X, Y + g.lo[1], Z, s)
        tops = ids(surface, seed) if surface else g.grid[x, g.h[x, z], z]
        fill, beds = ids(under, seed + 3), ids(bed, seed + 5)
        soil = np.array([n in SOIL for n in self._names(g.palette)])
        wet = self._ids(g, "water", X, Y, Z, 0)[0] if level is not None else 0
        around = np.pad(target, 1, mode="edge")
        lowest = np.minimum.reduce([around[:-2, 1:-1], around[2:, 1:-1], around[1:-1, :-2], around[1:-1, 2:]])
        steep = []
        for n in range(len(cols)):
            i, k, a, b = x[n], z[n], g.h[x[n], z[n]], Y[n]
            plants = [p for p in g.grid[i, a + 1 : a + 3, k] if g.plant[p]] if a + 3 <= new.shape[1] else []
            new[i, a + 1 : a + 1 + len(plants), k] = 0
            if b > a:
                if soil[g.grid[i, a, k]]:
                    new[i, a, k] = fill[n]
                new[i, a + 1 : b, k] = fill[n]
            else:
                new[i, b + 1 : a + 1, k] = 0
            new[i, b, k] = tops[n]
            if level is not None and b < a and b < level:
                new[i, b, k] = beds[n]
                new[i, b + 1 : level + 1, k] = wet
            else:
                new[i, b + 1 : b + 1 + len(plants), k] = plants
            if b - lowest[i, k] >= 3:
                steep += [(i, y, k) for y in range(max(lowest[i, k] + 1, 1), b)]
        # Bare rock shows through in patches where it is steep, instead of only on sheer drops.
        if rough:
            drop = Y - lowest[x, z]
            show = (drop >= 2) & (rolling(X, Z, 6, seed + 8) > 0.72 - 0.3 * rough) & (np.ones(len(cols), bool) if level is None else Y >= level)
            if show.any():
                new[x[show], Y[show], z[show]] = self._ids(g, cliff, X[show], Y[show] + g.lo[1], Z[show], seed + 7)
                for up in (1, 2):
                    over = new[x[show], Y[show] + up, z[show]]
                    new[x[show], Y[show] + up, z[show]] = np.where(np.append(g.plant, np.zeros(len(g.palette) - len(g.plant), bool))[over], 0, over)
        if steep:
            s = np.array(steep)
            new[tuple(s.T)] = self._ids(g, cliff, s[:, 0] + g.lo[0], s[:, 1] + g.lo[1], s[:, 2] + g.lo[2], seed + 7)
        out = {"blocks_set": self._apply(g, new), "ground_from": int(Y.min() + g.lo[1]), "ground_to": int(Y.max() + g.lo[1])}
        if (want[g.free] < 1).any():
            out["note"] = "Digging stopped at the bottom of the world. Raise the land first for deeper water."
        if not g.free.all():
            out["columns_left_alone"] = int((~g.free).sum())
        return out

    def sculpt(self, dimension: str, a, b, action: str, height: int, level: Optional[int], surface, under: str, cliff: str, bed: str, water, margin: int, seed: int, create: bool, flat: float = 0.7, rough: float = 0.5) -> dict:
        def run():
            g = self.look(dimension, a, b, create)
            d = self._oval(g, seed)
            size = max(6, min(g.h.shape) / 2.5)
            bumps = rolling(g.X, g.Z, size, seed)
            h = g.h.astype(float)
            soft = self.near_built(g.free, margin)
            if action in ("hill", "plateau", "pit"):
                if action == "plateau":
                    # The uneven outline is kept outside the flat top, so the top is as large as asked for.
                    plain = np.hypot(*(np.abs(v - (a_ + b_) / 2) / ((b_ - a_ + 1) / 2) for v, a_, b_ in ((g.X, g.X.min(), g.X.max()), (g.Z, g.Z.min(), g.Z.max()))))
                    d = np.maximum(plain, np.where(plain > flat, d, 0))
                    slope = np.clip((1 - d) / max(1 - flat, 0.05), 0, 1)
                    shape = ease(slope)
                else:
                    shape = ease((1 - d) * 1.15) * (0.75 + 0.5 * bumps)
                # Without this a slope is a stack of even terraces.
                lumps = (rolling(g.X, g.Z, 9, seed + 60) - 0.5) + 0.7 * (rolling(g.X, g.Z, 3.5, seed + 61) - 0.5)
                broken = lumps * rough * min(height, 14) * 1.1 * np.clip(4 * shape * (1 - shape), 0, 1)
                target = h + ((-1 if action == "pit" else 1) * height * shape + broken) * soft
            elif action == "roughen":
                target = h + (bumps - 0.5) * 2 * height * ease((1 - d) * 2.5) * soft
            elif action == "flatten":
                goal = level - g.lo[1] if level is not None else np.median(h[g.free]) if g.free.any() else 0
                target = h + (goal - h) * ease((1 - d) * 3)
            else:  # smooth
                known, value = g.free.astype(float), np.where(g.free, h, 0)
                for _ in range(max(1, height)):
                    box = lambda v: sum(np.pad(v, 1, mode="edge")[1 + p : v.shape[0] + 1 + p, 1 + q : v.shape[1] + 1 + q] for p in (-1, 0, 1) for q in (-1, 0, 1))
                    value, known = box(value) / 9, box(known) / 9
                target = h + (np.divide(value, known, out=h.copy(), where=known > 0) - h) * ease((1 - d) * 4)
            out = self._reshape(g, target, surface, under, cliff, bed, water, seed, rough if action in ("hill", "plateau") else 0)
            if action == "plateau":
                out["flat_top"] = self._level_part(g, np.rint(target), int(np.median(np.rint(target)[plain <= flat * 0.5])))
            return out

        return self.w._edit(run)

    @staticmethod
    def _level_part(g: Ground, y: np.ndarray, level: int) -> dict:
        """The largest centred rectangle, in the area's own proportions, that is all at one height."""
        sx, sz = y.shape
        for share in np.arange(1, 0, -0.02):
            i, k = int(sx * (1 - share) / 2), int(sz * (1 - share) / 2)
            if (y[i : sx - i, k : sz - k] == level).all():
                return {"y": level + int(g.lo[1]), "from_xz": [int(g.lo[0]) + i, int(g.lo[2]) + k], "to_xz": [int(g.lo[0]) + sx - 1 - i, int(g.lo[2]) + sz - 1 - k]}
        return {"y": level + int(g.lo[1])}

    def dress(self, dimension: str, a, b, block: str, replace: Optional[list[str]], coverage: float, seed: int, create: bool) -> dict:
        def run():
            g = self.look(dimension, a, b, create)
            names = np.array(self._names(g.palette), object)
            x, z = np.nonzero(g.free & self._patches(g, coverage, seed))
            if replace:
                want = {self.w.parse_block(r).base_name for r in replace}
                keep = np.isin(names[g.grid[x, g.h[x, z], z]], list(want))
                x, z = x[keep], z[keep]
            if not len(x):
                raise ValueError("No open ground matched there.")
            new = g.grid.copy()
            new[x, g.h[x, z], z] = self._ids(g, block, g.X[x, z], g.h[x, z] + g.lo[1], g.Z[x, z], seed)
            return {"blocks_set": self._apply(g, new)}

        return self.w._edit(run)

    @staticmethod
    def _patches(g: Ground, coverage: float, seed: int) -> np.ndarray:
        """Natural-looking blotches covering about this share of the area."""
        if coverage >= 1:
            return np.ones(g.h.shape, bool)
        n = rolling(g.X, g.Z, 7, seed + 20) + 0.25 * (noise(g.X, np.zeros_like(g.X), g.Z, seed + 21) - 0.5)
        return n >= np.quantile(n, 1 - coverage)

    def scatter(self, dimension: str, a, b, plants: str, density: float, seed: int, create: bool) -> dict:
        def run():
            g = self.look(dimension, a, b, create)
            names = np.array(self._names(g.palette), object)
            i, k = np.indices(g.h.shape)
            open_ = g.free & np.isin(names[g.grid[i, g.h, k]], list(SOIL)) & (names[g.grid[i, g.h + 1, k]] == "air")
            clumps = np.clip(rolling(g.X, g.Z, 6, seed + 30) * 2, 0, 2)  # thick in places, bare in others
            x, z = np.nonzero(open_ & (noise(g.X, np.ones_like(g.X), g.Z, seed + 31) < density * clumps))
            if not len(x):
                raise ValueError("No open soil or grass there to plant on.")
            new = g.grid.copy()
            paint, _ = self.w.paint(plants, seed)
            choice = paint.pick(g.X[x, z], g.h[x, z], g.Z[x, z], 0, 1)
            for n, text in enumerate(paint.blocks):
                here = choice == n
                name = text.removeprefix("java:").partition("[")[0].removeprefix("minecraft:")
                tall = name in TALL and "[" not in text
                for up, half in enumerate(("lower", "upper") if tall else ("",)):
                    block = self.w.resolve(f"java:{name}[half={half}]" if tall else text)[0]
                    g.palette.append(block)
                    new[x[here], g.h[x[here], z[here]] + 1 + up, z[here]] = len(g.palette) - 1
            return {"plants": len(x), "blocks_set": self._apply(g, new)}

        return self.w._edit(run)

    def path(self, dimension: str, points, width: int, kind: str, block: Optional[str], depth: int, water: Optional[int], seed: int, create: bool) -> dict:
        pts = np.array(points, float)
        ends = np.vstack([2 * pts[0] - pts[1], pts, 2 * pts[-1] - pts[-2]])
        line = []
        for p0, p1, p2, p3 in zip(ends, ends[1:], ends[2:], ends[3:]):  # a smooth curve through every point
            t = np.linspace(0, 1, int(np.abs(p2 - p1).max()) * 2 + 2)[:, None]
            line.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t**2 + (3 * p1 - p0 - 3 * p2 + p3) * t**3))
        line = np.vstack(line)
        pad = width + 3

        def run():
            g = self.look(dimension, np.floor(line.min(0)).astype(int) - pad, np.ceil(line.max(0)).astype(int) + pad, create)
            d = np.full(g.h.shape, np.inf)
            for px, pz in line:
                d = np.minimum(d, np.hypot(g.X - px, g.Z - pz))
            d = d / (width / 2) * (0.8 + 0.5 * rolling(g.X, g.Z, 4, seed))
            x, z = np.nonzero(g.free & (d <= 1))
            if not len(x):
                raise ValueError("There is no open ground along that line.")
            if kind == "river":
                level = int(water) - g.lo[1] if water is not None else int(np.percentile(g.h[x, z], 10))
                bank = np.where(d <= 1, level - np.maximum(1, np.rint(depth * (1 - d**2))), np.minimum(g.h, level + (d - 1) * width))
                target = np.where(d < 2.2, np.minimum(g.h, bank), g.h)
                return self._reshape(g, target, None, "dirt", CLIFF, block or "50%gravel, 30%sand, 20%clay", int(level + g.lo[1]), seed)
            new = g.grid.copy()
            above = g.grid[x, g.h[x, z] + 1, z]
            for up in (1, 2):
                y = g.h[x, z] + up
                clear = g.plant[g.grid[x, y, z]] & g.plant[above]
                new[x[clear], y[clear], z[clear]] = 0
            mix = block or "45%java:dirt_path, 30%gravel, 25%coarse_dirt"
            new[x, g.h[x, z], z] = self._ids(g, mix, g.X[x, z], g.h[x, z] + g.lo[1], g.Z[x, z], seed)
            return {"blocks_set": self._apply(g, new)}

        return self.w._edit(run)

    def forest(self, dimension: str, id: str, a, b, count: int, kinds: list[str], spacing: int, seed: int, tags: list[str], create: bool, clear: int = 3) -> dict:
        o = self.w.objects
        o._new_id(id)
        rnd = random.Random(seed)

        def run():
            g = self.look(dimension, a, b, create)
            names = np.array(self._names(g.palette), object)
            i, k = np.indices(g.h.shape)
            soil = np.isin(names[g.grid[i, g.h, k]], list(SOIL))
            # Paths, gravel, sand and water are kept clear, not just buildings.
            room = g.free & soil & (self.near_built(g.free, 4) >= 1) & (self.near_built(g.free & soil, clear) >= 1)
            spots = np.argwhere(room).tolist()
            rnd.shuffle(spots)
            chosen: list = []
            for s in spots:
                if len(chosen) == count:
                    break
                if all((s[0] - c[0]) ** 2 + (s[1] - c[1]) ** 2 >= spacing**2 for c in chosen):
                    chosen.append(s)
            if not chosen:
                raise ValueError("There is no room for trees there. They need open soil a few blocks away from buildings.")
            cells: dict = {}
            for x, z in chosen:
                kind = rnd.choice(kinds)
                made = parts.tree(
                    height=rnd.randint(8, 13) if kind == "spruce" else rnd.randint(5, 8), log=f"{kind}_log",
                    leaves=f"{kind}_leaves", shape="conifer" if kind == "spruce" else "round", seed=rnd.randrange(1 << 30),
                )  # fmt: skip
                for (dx, dy, dz), text in made.items():
                    pos = (int(g.X[x, z]) + dx, int(g.h[x, z] + g.lo[1]) + 1 + dy, int(g.Z[x, z]) + dz)
                    if "_log" in text or pos not in cells:
                        cells[pos] = text
            pos = np.array(list(cells), np.int32)
            texts = Cells.of(pos, list(cells.values()))
            blocks, extras = o._resolve(texts)
            passable = np.array([n == "air" or n in PLANTS for n in self._names(list(o._live(g.dim, pos)[0]))])
            pos, blocks = pos[passable], blocks[passable]
            none = Cells.of([], [])
            lo = pos.min(0)
            made = Obj(id, "captured", g.dim, tuple(int(v) for v in ((lo[0] + pos[:, 0].max()) // 2, lo[1], (lo[2] + pos[:, 2].max()) // 2)), "south", none, none, None, {}, tuple(tags))
            o._set(o._put(made, pos, blocks, {}, False, create))
            return {"trees": len(chosen), **o.summary(o.all[id])}

        return o._run(run)
