"""Join fences, panes, bars and walls to their neighbours, and turn stair corners, the way the game does.

The game only works this out when a block is placed or updated in play, so blocks written to a save need it done for them.
"""

from __future__ import annotations

from functools import lru_cache

import numpy as np
from amulet.api.block import Block
from amulet_nbt import StringTag

from amulet_mcp.geometry import solids

ORDER = ["north", "east", "south", "west"]  # clockwise from above
BACK = dict(zip(ORDER, ORDER[2:] + ORDER[:2]))
LEFT = dict(zip(ORDER, ORDER[-1:] + ORDER[:-1]))
PANES = {"glass_pane", "stained_glass_pane", "bars"}
JOINABLE = PANES | {"fence", "wall", "stairs"}
UP = np.array([0, 1, 0])
OFFSETS = [np.array(solids.SIDES[s]) for s in ORDER]


class Touched:
    """Which cells an edit wrote, kept per chunk so that very large edits stay small in memory."""

    def __init__(self):
        self.parts: dict = {}

    def add(self, dim: str, cx: int, cz: int, x: slice, y0: int, z: slice, mask: np.ndarray) -> None:
        whole = np.zeros((16, mask.shape[1], 16), bool)
        whole[x, :, z] = mask
        self.parts.setdefault((dim, cx, cz), []).append((y0, whole))

    def add_points(self, dim: str, cx: int, cz: int, pos: np.ndarray) -> None:
        y0 = int(pos[:, 1].min())
        whole = np.zeros((16, int(pos[:, 1].max()) - y0 + 1, 16), bool)
        whole[pos[:, 0] & 15, pos[:, 1] - y0, pos[:, 2] & 15] = True
        self.parts.setdefault((dim, cx, cz), []).append((y0, whole))

    def add_box(self, dim: str, lo, hi) -> None:
        for cx in range(lo[0] >> 4, (hi[0] >> 4) + 1):
            for cz in range(lo[2] >> 4, (hi[2] >> 4) + 1):
                x = slice(max(lo[0] - cx * 16, 0), min(hi[0] - cx * 16, 15) + 1)
                z = slice(max(lo[2] - cz * 16, 0), min(hi[2] - cz * 16, 15) + 1)
                self.add(dim, cx, cz, x, lo[1], z, np.ones((x.stop - x.start, hi[1] - lo[1] + 1, z.stop - z.start), bool))

    def has(self, dim: str, pos: np.ndarray) -> np.ndarray:
        out = np.zeros(len(pos), bool)
        for cx, cz in np.unique(pos[:, [0, 2]] >> 4, axis=0).tolist():
            here = np.nonzero((pos[:, 0] >> 4 == cx) & (pos[:, 2] >> 4 == cz))[0]
            p = pos[here]
            for y0, mask in self.parts.get((dim, cx, cz), ()):
                y = p[:, 1] - y0
                ok = (y >= 0) & (y < mask.shape[1])
                out[here[ok]] |= mask[p[ok, 0] & 15, y[ok], p[ok, 2] & 15]
        return out

    def points(self, dim: str) -> np.ndarray:
        """Every written position, once."""
        found = []
        for (d, cx, cz), parts in self.parts.items():
            if d == dim:
                got = [np.argwhere(mask) + (cx * 16, y0, cz * 16) for y0, mask in parts]
                found.append(np.unique(np.vstack(got), axis=0))
        return np.vstack(found).astype(np.int32) if found else np.empty((0, 3), np.int32)


class Joins:
    def __init__(self, world):
        self.w = world
        self.java = lru_cache(maxsize=None)(self._java)
        self.solve = lru_cache(maxsize=200_000)(self._solve)

    def _java(self, block: Block) -> tuple[str, tuple]:
        name, props = self.w.to_java(block)
        return name, tuple(sorted(props.items()))

    def settle(self, touched: Touched) -> int:
        """Rework every joinable block that was written, or stands beside something that was."""
        jobs: dict = {}
        for (dim, cx, cz), parts in list(touched.parts.items()):
            lo, hi = min(y for y, _ in parts) - 1, max(y + m.shape[1] for y, m in parts) + 1
            spread = [(cx, cz)]
            for dx, dz, edge in ((-1, 0, np.s_[0, :, :]), (1, 0, np.s_[15, :, :]), (0, -1, np.s_[:, :, 0]), (0, 1, np.s_[:, :, 15])):
                if any(m[edge].any() for _, m in parts):
                    spread.append((cx + dx, cz + dz))
            for c in spread:
                a, b = jobs.get((dim, *c), (lo, hi))
                jobs[dim, *c] = min(a, lo), max(b, hi)
        changed = 0
        for (dim, cx, cz), (lo, hi) in jobs.items():
            if not self.w.level.has_chunk(cx, cz, dim):
                continue
            bounds = self.w.level.bounds(dim)
            lo, hi = max(lo, int(bounds.min_y)), min(hi, int(bounds.max_y))
            chunk = self.w.level.get_chunk(cx, cz, dim)
            ids = np.array(chunk.blocks[0:16, lo:hi, 0:16])
            wanted = [i for i in np.unique(ids) if self._joinable(chunk.block_palette[int(i)])]
            if not wanted:
                continue
            pos = np.argwhere(np.isin(ids, wanted)) + (cx * 16, lo, cz * 16)
            near = touched.has(dim, pos)
            for d in (*OFFSETS, UP, -UP):
                near |= touched.has(dim, pos + d)
            if near.any():
                changed += self._fix(dim, chunk, pos[near])
        return changed

    @staticmethod
    def _joinable(block: Block) -> bool:
        return block.namespace == "universal_minecraft" and block.base_name in JOINABLE

    def _fix(self, dim: str, chunk, pos: np.ndarray) -> int:
        looks = [pos, *(pos + d for d in OFFSETS), pos + UP, *(pos + UP + d for d in OFFSETS)]
        table: dict = {}
        rows = np.empty((len(pos), len(looks)), np.int64)
        for k, p in enumerate(looks):
            blocks = self.w.objects._live(dim, p)[0]
            rows[:, k] = [table.setdefault(b, len(table)) for b in blocks]
        blocks = list(table)
        kinds, back = np.unique(rows, axis=0, return_inverse=True)
        back, changed = back.ravel(), 0
        y0, y1 = int(pos[:, 1].min()), int(pos[:, 1].max()) + 1
        ids = np.array(chunk.blocks[0:16, y0:y1, 0:16])
        for n, row in enumerate(kinds):
            old = blocks[row[0]]
            new = self.solve(*(blocks[i] for i in row))
            if new != old:
                p = pos[back == n]
                ids[p[:, 0] & 15, p[:, 1] - y0, p[:, 2] & 15] = chunk.block_palette.get_add_block(new)
                changed += len(p)
        if changed:
            chunk.blocks[0:16, y0:y1, 0:16] = ids
            chunk.changed = True
        return changed

    def _meets(self, a: Block, b: Block, side: str) -> bool:
        """Does fence, pane or wall `a` join `b`, which stands on that side of it?"""
        if b.namespace == "universal_minecraft":
            if b.base_name == "fence_gate" and a.base_name in ("fence", "wall"):
                facing = b.properties["facing"].py_str
                return ORDER.index(facing) % 2 != ORDER.index(side) % 2
            if a.base_name == "fence" and b.base_name == "fence":
                nether = [str(x.properties["material"].py_str) == "nether_brick" for x in (a, b)]
                return nether[0] == nether[1]
            if a.base_name != "fence" and (b.base_name in PANES or b.base_name == "wall"):
                return True
        return BACK[side] in solids.joins(*self.java(b))

    def _solve(self, me: Block, n: Block, e: Block, s: Block, w: Block, up: Block, *above: Block) -> Block:
        around = dict(zip(ORDER, (n, e, s, w)))
        props = {k: v.py_str for k, v in me.properties.items()}
        if me.base_name == "stairs":
            props["shape"] = self._corner(props, around)
        else:
            sides = {k: self._meets(me, b, k) for k, b in around.items()}
            if me.base_name == "wall":
                props.update(self._wall(me, sides, up, dict(zip(ORDER, above))))
            else:
                props.update({k: str(v).lower() for k, v in sides.items()})
        layer = Block(me.namespace, me.base_name, {k: StringTag(v) for k, v in props.items()})
        for extra in me.block_tuple[1:]:
            layer += extra
        return layer

    def _wall(self, me: Block, sides: dict, up: Block, above: dict) -> dict:
        upper = up.base_name == "wall" and up.namespace == "universal_minecraft"
        over = {k: self._meets(up, b, k) for k, b in above.items()} if upper else {}
        covered = len(solids.full_sides(*self.java(up))) == 4
        out = {k: "none" if not v else "tall" if covered or over.get(k) else "low" for k, v in sides.items()}
        straight = lambda d: any(d) and d["north"] == d["south"] and d["east"] == d["west"] and d["north"] != d["east"]
        post = not straight({k: v != "none" for k, v in out.items()})
        if not post and not covered:
            name = self.java(up)[0]
            post = upper and not straight(over) or name.endswith(("torch", "lantern", "fence", "sign", "banner"))
        return {**out, "up": str(bool(post)).lower()}

    @staticmethod
    def _corner(props: dict, around: dict) -> str:
        me, half = props["facing"], props["half"]

        def stair(side: str):
            b = around[side]
            if b.namespace == "universal_minecraft" and b.base_name == "stairs" and b.properties["half"].py_str == half:
                return b.properties["facing"].py_str
            return None

        for side, name, flip in ((me, "outer", True), (BACK[me], "inner", False)):
            other = stair(side)
            if other and ORDER.index(other) % 2 != ORDER.index(me) % 2:
                if stair(BACK[other] if flip else other) != me:
                    return f"{name}_{'left' if other == LEFT[me] else 'right'}"
        return "straight"
