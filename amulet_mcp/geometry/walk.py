"""Can a player get around? Walking routes through a build, and light levels."""

from __future__ import annotations

import math
from collections import deque
from typing import Optional

import numpy as np

from amulet_mcp.geometry import solids

STEPS = ((0, -1), (1, 0), (0, 1), (-1, 0))


class Space:
    """A box of the world as arrays that say what each cell is like."""

    def __init__(self, world, dimension: str, p1, p2, limit: int = 6_000_000):
        self.w, self.dim = world, world.dim(dimension)
        box = world.box(self.dim, p1, p2, limit)
        self.lo = np.array(box.min, int)
        self.grid, self.palette = world.grid(self.dim, box)
        self.names = [world.joins.java(b) for b in self.palette]
        bodies = [solids.body(*n) for n in self.names]
        self.open = np.array([b[0] for b in bodies])[self.grid]
        self.top = np.array([b[1] for b in bodies])[self.grid]
        self.kind = np.array([b[2] for b in bodies], object)
        of = lambda *kinds: np.isin(self.kind, kinds)[self.grid]
        self.climb, self.door, self.locked, self.lava, self.low = of("climb", "water"), of("door"), of("locked"), of("lava"), of("low")
        self.size = self.grid.shape

    def name(self, cell) -> str:
        return self.names[int(self.grid[tuple(cell)])][0]

    def places(self) -> np.ndarray:
        """Cells where a player's feet can be."""
        up = lambda a, n, fill: np.concatenate([a[:, n:], np.full((a.shape[0], n, a.shape[2]), fill)], 1)
        head = up(self.open & ~self.low, 1, True)
        room = self.open & ~self.lava & head & (~self.low | up(self.open & ~self.low, 2, True) | (self.top < 0.3))
        below = np.concatenate([np.zeros_like(self.open[:, :1]), (~self.open & ~self.locked)[:, :-1]], 1)
        climb_below = np.concatenate([np.zeros_like(self.open[:, :1]), self.climb[:, :-1]], 1)
        return room & (below | self.low | self.climb | climb_below)

    def height(self, cell) -> float:
        x, y, z = cell
        if self.low[x, y, z]:
            return y + self.top[x, y, z]
        if y and not self.open[x, y - 1, z]:
            return y - 1 + self.top[x, y - 1, z]
        return float(y)

    def moves(self, stand: np.ndarray, cell):
        x, y, z = cell
        sx, sy, sz = self.size
        here = self.height(cell)
        if self.climb[x, y, z] and y + 1 < sy and stand[x, y + 1, z]:
            yield x, y + 1, z
        if y and stand[x, y - 1, z] and (self.climb[x, y - 1, z] or self.climb[x, y, z]):
            yield x, y - 1, z
        for dx, dz in STEPS:
            i, k = x + dx, z + dz
            if not (0 <= i < sx and 0 <= k < sz):
                continue
            for j in (y + 1, y, y - 1, y - 2, y - 3):
                if not 0 <= j < sy:
                    continue
                if stand[i, j, k]:
                    rise = self.height((i, j, k)) - here
                    if rise <= 1.25 and (j <= y or y + 2 >= sy or self.open[x, y + 2, z]):
                        yield i, j, k
                    if j <= y:
                        break
                elif j <= y and not (self.open[i, j, k] and (j + 1 >= sy or self.open[i, j + 1, k])):
                    break

    def flood(self, stand: np.ndarray, starts, seen: Optional[np.ndarray] = None) -> np.ndarray:
        seen = np.zeros(self.size, bool) if seen is None else seen
        queue = deque()
        for s in starts:
            if stand[tuple(s)] and not seen[tuple(s)]:
                seen[tuple(s)] = True
                queue.append(tuple(s))
        while queue:
            for n in self.moves(stand, queue.popleft()):
                if not seen[n]:
                    seen[n] = True
                    queue.append(n)
        return seen

    def nearest(self, stand: np.ndarray, pos, reach: int = 4):
        c = np.array(pos, int) - self.lo
        spots = np.argwhere(stand)
        if not len(spots):
            return None
        d = np.abs(spots - c).max(1)
        i = int(np.lexsort((np.abs(spots - c).sum(1), d))[0])
        return tuple(int(v) for v in spots[i]) if d[i] <= reach else None

    def outside(self) -> np.ndarray:
        """Cells with nothing but see-through or thin things above them, up to the top of the box."""
        solid = np.array([solids.opaque(*n) or n[0].endswith(("_slab", "_stairs", "glass")) for n in self.names])[self.grid]
        above = np.cumsum(solid[:, ::-1], 1)[:, ::-1]
        return above == 0

    def light(self) -> np.ndarray:
        """Block light, without the sky."""
        glow = np.array([solids.glow(*n) for n in self.names], np.int8)[self.grid]
        clear = ~np.array([solids.opaque(*n) for n in self.names])[self.grid]
        return spread(glow, clear)


def spread(glow: np.ndarray, clear: np.ndarray) -> np.ndarray:
    lit = glow.copy()
    for _ in range(int(glow.max(initial=0)) - 1):
        near = np.zeros_like(lit)
        for axis in range(3):
            a = [slice(None)] * 3
            b = [slice(None)] * 3
            a[axis], b[axis] = slice(1, None), slice(None, -1)
            near[tuple(a)] = np.maximum(near[tuple(a)], lit[tuple(b)])
            near[tuple(b)] = np.maximum(near[tuple(b)], lit[tuple(a)])
        new = np.maximum(lit, np.where(clear, near - 1, 0))
        if (new == lit).all():
            break
        lit = new
    return lit


def _rooms(cells: np.ndarray, least: int) -> list[np.ndarray]:
    """Groups of touching cells, largest first."""
    left = {tuple(c) for c in cells.tolist()}
    out = []
    while left:
        first = left.pop()
        group, queue = [first], [first]
        while queue:
            x, y, z = queue.pop()
            for dx, dz in STEPS:
                for dy in (0, 1, -1):
                    n = (x + dx, y + dy, z + dz)
                    if n in left:
                        left.remove(n)
                        group.append(n)
                        queue.append(n)
        if len(group) >= least:
            out.append(np.array(group))
    return sorted(out, key=len, reverse=True)


def check(world, dimension: str, start, p1, p2, targets: dict) -> dict:
    s = Space(world, dimension, p1, p2)
    stand = s.places()
    first = s.nearest(stand, start)
    if first is None:
        raise ValueError(f"There is nowhere to stand near {list(start)} inside that region.")
    seen = s.flood(stand, [first])
    at = lambda c: [int(a + b) for a, b in zip(c, s.lo)]
    indoors = ~s.outside()
    out: dict = {"start": at(first), "reachable_places": int(seen.sum())}
    if targets:
        out["targets"] = {}
        for name, pos in targets.items():
            goal = s.nearest(stand, pos, 3)
            out["targets"][name] = "no room to stand there" if goal is None else "reachable" if seen[goal] else "NOT reachable"
    missed = []
    # Standing on a table or a bookcase is not a room.
    for room in _rooms(np.argwhere(stand & ~seen & indoors & ~s.climb), 6):
        if len(missed) == 12:
            break
        if _is_furniture(s, room, seen):
            continue
        lo, hi = room.min(0), room.max(0)
        entry = {"size": len(room), "from": at(lo), "to": at(hi), "example": at(room[len(room) // 2])}
        near = np.argwhere(seen)
        gap = np.abs(near[:, None] - room[None, :: max(1, len(room) // 40)]).sum(2)
        i, j = np.unravel_index(gap.argmin(), gap.shape)
        entry["closest_reachable"] = at(near[i])
        between = _between(s, near[i], room[:: max(1, len(room) // 40)][j])
        if between:
            entry["in_the_way"] = between
        missed.append(entry)
    if missed:
        out["unreachable_rooms"] = missed
    doors = [at(c) for c in np.argwhere(s.locked)[:20:2]]
    if doors:
        out["iron_doors"] = doors
    # Openings one block high, right beside a route, are nearly always a mistake.
    low = np.zeros(s.size, bool)
    crawl = s.open & ~s.low & ~s.climb
    crawl[:, 1:] &= ~s.open[:, :-1]
    crawl[:, :-1] &= ~s.open[:, 1:]
    for dx, dz in STEPS:
        side = np.roll(seen, (dx, dz), (0, 2))
        far = np.roll(stand & indoors & ~seen, (-dx, -dz), (0, 2))  # leads somewhere not reached otherwise
        low |= crawl & side & far
    spots = np.argwhere(low[1:-1, :, 1:-1]) + (1, 0, 1)
    if len(spots):
        out["too_low_to_pass"] = [at(c) for c in spots[:12]]
    drops = _drops(s, seen)
    if drops:
        out["drops_over_4_blocks"] = {"count": len(drops), "examples": [at(c) for c in drops[:: max(1, len(drops) // 8)][:8]]}
    return out


def _is_furniture(s: Space, room: np.ndarray, seen: np.ndarray) -> bool:
    """Is this the top of something standing on a floor that can be reached?"""
    if len(room) > 24:
        return False
    touching = 0
    for x, y, z in room.tolist():
        touching += any(
            0 <= x + dx < s.size[0] and 0 <= z + dz < s.size[2] and seen[x + dx, max(0, y - 4) : y, z + dz].any()
            for dx, dz in STEPS
        )  # fmt: skip
    return touching * 3 >= len(room)


def _between(s: Space, a, b) -> list[str]:
    steps = int(np.abs(b - a).max())
    names = []
    for t in np.linspace(0, 1, steps * 2 + 1)[1:-1]:
        c = np.rint(a + (b - a) * t).astype(int)
        for up in (0, 1):
            if c[1] + up < s.size[1] and not s.open[c[0], c[1] + up, c[2]]:
                names.append(s.name((c[0], c[1] + up, c[2])))
    return list(dict.fromkeys(names))[:4]


def _drops(s: Space, seen: np.ndarray) -> list:
    out = []
    cells = np.argwhere(seen & ~s.climb)
    for dx, dz in STEPS:
        x, y, z = (cells + (dx, 0, dz)).T
        ok = (x >= 0) & (x < s.size[0]) & (z >= 0) & (z < s.size[2]) & (y >= 5)
        x, y, z, from_ = x[ok], y[ok], z[ok], cells[ok]
        fall = np.ones(len(x), bool)
        for k in range(0, 6):
            fall &= s.open[x, y - k, z] & ~s.climb[x, y - k, z] & (s.top[x, y - k, z] == 0)
        out += from_[fall].tolist()
    return [np.array(c) for c in sorted({tuple(c) for c in out})]


def light(world, dimension: str, p1, p2, block: str, least: int, limit: int, place: bool, indoors_only: bool) -> dict:
    """Find floor that is too dark at night and put lights there, where they do not block the way."""
    s = Space(world, dimension, p1, p2, 4_000_000)
    clear = ~np.array([solids.opaque(*n) for n in s.names])[s.grid]
    lit = s.light()
    floor = s.places() & ~s.climb & ~s.low
    full = np.array([solids.opaque(*n) for n in s.names])[s.grid]
    floor[:, 1:] &= full[:, :-1]
    floor[:, 0] = False
    if indoors_only:
        floor &= ~s.outside()
    dark = floor & (lit < least)
    out: dict = {"dark_places_before": int(dark.sum()), "floor_checked": int(floor.sum())}
    if not place or not dark.any():
        if dark.any():
            groups = _rooms(np.argwhere(dark), 1)
            out["largest_dark_areas"] = [{"size": len(g), "example": [int(v) for v in g[len(g) // 2] + s.lo]} for g in groups[:10]]
        return out
    name = world.joins.java(world.resolve(block)[0])[0]
    level = max(solids.glow(*world.joins.java(world.resolve(block)[0])), 1)
    if level < 6:
        raise ValueError(f"{block} gives off too little light for this.")
    hangs = name.endswith("lantern") and name != "sea_lantern" and name != "jack_o_lantern"
    torch = name.endswith("torch")
    jobs = []
    while dark.any() and len(jobs) < limit:
        # The spot in the thick of the dark, nudged to a ceiling or a wall.
        cells = np.argwhere(dark)
        sample = cells[:: max(1, len(cells) // 300)]
        counts = [(np.abs(cells - c).sum(1) < level - least).sum() for c in sample]
        c = sample[int(np.argmax(counts))]
        pos, text = _spot(s, c, floor, full, block, name, hangs, torch, level - least)
        s.open[pos] = s.open[pos] and torch
        full[pos] = False
        jobs.append({"x": int(pos[0] + s.lo[0]), "y": int(pos[1] + s.lo[1]), "z": int(pos[2] + s.lo[2]), "block": text})
        a = [max(0, v - level) for v in pos]
        b = [min(n, v + level + 1) for v, n in zip(pos, s.size)]
        part = tuple(slice(i, j) for i, j in zip(a, b))
        glow = np.zeros_like(lit[part])
        glow[tuple(v - i for v, i in zip(pos, a))] = level
        lit[part] = np.maximum(lit[part], spread(glow, clear[part]))
        lit[tuple(c)] = max(lit[tuple(c)], least)  # a spot that cannot be lit is not tried twice
        dark = floor & (lit < least)
        floor[pos] = False
    world.set_blocks(dimension, jobs, False)
    out.update(lights_placed=len(jobs), dark_places_after=int(dark.sum()), positions=[[j["x"], j["y"], j["z"]] for j in jobs[:60]])
    if dark.any():
        out["note"] = "Stopped at max_lights. Run it again to go on."
    return out


def _spot(s: Space, c, floor, full, block: str, name: str, hangs: bool, torch: bool, reach: int):
    x, y, z = map(int, c)
    air = lambda p: all(0 <= v < n for v, n in zip(p, s.size)) and s.name(p) in solids.AIR
    if hangs:
        for up in range(3, 8):
            if y + up >= s.size[1]:
                break
            if not s.open[x, y + up, z]:
                if full[x, y + up, z] and air((x, y + up - 1, z)):
                    return (x, y + up - 1, z), f"java:{name}[hanging=true]"
                break
    best = None
    for dx in range(-3, 4):
        for dz in range(-3, 4):
            p = (x + dx, y, z + dz)
            if abs(dx) + abs(dz) > min(4, reach) or not air(p) or not floor[p]:
                continue
            walls = [(a, b) for a, b in STEPS if 0 <= p[0] + a < s.size[0] and 0 <= p[2] + b < s.size[2] and full[p[0] + a, y, p[2] + b]]
            doors = any(
                s.door[i, y, k] for i in range(max(0, p[0] - 1), p[0] + 2) for k in range(max(0, p[2] - 1), p[2] + 2) if i < s.size[0] and k < s.size[2]
            )  # fmt: skip
            score = (doors, -min(len(walls), 2), abs(dx) + abs(dz))
            if best is None or score < best[0]:
                best = (score, p, walls)
    if best is None:
        return (x, y, z), block
    _, p, walls = best
    if torch and walls:
        q = (p[0], y + 1, p[2])
        side = {(0, -1): "south", (1, 0): "west", (0, 1): "north", (-1, 0): "east"}
        for a, b in walls:
            if air(q) and full[p[0] + a, y + 1, p[2] + b]:
                return q, f"java:{name.removesuffix('torch')}wall_torch[facing={side[a, b]}]"
    return p, block
