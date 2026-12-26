"""Cut evenly spaced windows and doorways into a wall that is already there."""

from __future__ import annotations

import numpy as np

from amulet_mcp.core.objects import Cells
from amulet_mcp.geometry.parts import SIDES, back, slab, stair

STYLES = ("arched", "square", "slit", "round", "shuttered", "door", "archway")


def _shape(style: str, width: int, height: int) -> set[tuple[int, int]]:
    """(along, up) cells, counted from the left end and the sill."""
    mid, r = (width - 1) / 2, width / 2
    if style == "round":
        return {(u, v) for u in range(width) for v in range(width) if (u - mid) ** 2 + (v - mid) ** 2 <= r * r + 0.3}
    if style in ("arched", "archway") and width > 1:
        spring = height - r
        return {(u, v) for u in range(width) for v in range(height) if v + 0.5 <= spring or (u - mid) ** 2 + (v + 0.5 - spring) ** 2 <= r * r + 0.3}
    return {(u, v) for u in range(width) for v in range(height)}


def cut(world, dimension: str, p1, p2, facing: str, style: str, width: int, height: int, sill: int, count: int, spacing: int, glass: str, trim: str, wood: str) -> dict:
    lo, hi = np.minimum(p1, p2), np.maximum(p1, p2)
    side, deep = (0, 2) if facing in ("north", "south") else (2, 0)
    sign = SIDES[facing][deep // 2 if deep == 0 else 1]
    run, thick, tall = (int(hi[i] - lo[i] + 1) for i in (side, deep, 1))
    if style in ("door", "archway"):
        sill = 0
        height = max(height, 2)
    if style == "door":
        width, height = min(width, 2), 2
    if style == "slit":
        width = 1
    if style == "round":
        height = width
    if thick > 8:
        raise ValueError(f"The wall is {thick} thick between those corners. Give only the wall itself, at most 8 thick.")
    if sill + height > tall or width > run:
        raise ValueError(f"A {width}x{height} opening {sill} up does not fit in a stretch {run} long and {tall} high.")
    if not count:
        count = max(1, (run - width) // spacing + 1)
    if count * width + (count - 1) > run:
        raise ValueError(f"{count} openings of width {width} do not fit in {run} blocks.")
    # Equal gaps between openings and half a gap at the ends.
    gap = run / count
    starts = [int(lo[side] + round(gap * (i + 0.5) - width / 2)) for i in range(count)]
    outer = int(hi[deep] if sign > 0 else lo[deep])
    # Left to right as seen from outside does not matter: every style is symmetrical.
    cells: dict = {}

    def put(u: int, v: int, depth: int, block: str) -> None:
        p = [0, 0, 0]
        p[side], p[1], p[deep] = u, int(lo[1]) + sill + v, outer - sign * depth
        cells[tuple(p)] = block

    shape = _shape(style, width, height)
    axis = "east=true,west=true" if side == 0 else "north=true,south=true"
    for s in starts:
        for u, v in shape:
            for d in range(thick):
                put(s + u, v, d, "air")
            pane = min(1, thick - 1)
            if style == "slit":
                put(s + u, v, pane, f"java:iron_bars[{axis}]")
            elif style not in ("door", "archway") and glass:
                put(s + u, v, pane, glass)
        if style in ("arched", "archway", "round") and trim:
            for u, v in shape:
                for a, b in ((-1, 0), (1, 0), (0, 1), (0, -1)):
                    if (u + a, v + b) not in shape and not (b < 0 and style == "archway") and sill + v + b >= 0 and sill + v + b < tall and lo[side] <= s + u + a <= hi[side]:
                        put(s + u + a, v + b, 0, trim)
        if style in ("square", "slit", "shuttered", "arched") and trim and sill > 0:
            for u in range(width):
                put(s + u, -1, -1, stair(trim, back(facing), top=True))
        if style in ("square", "slit", "shuttered") and trim and sill + height < tall:
            for u in range(width):
                put(s + u, height, 0, stair(trim, back(facing), top=True) if style != "square" else trim)
        if style == "shuttered":
            for u in (-1, width):
                for v in range(height):
                    put(s + u, v, -1, f"java:{wood}_trapdoor[facing={facing},open=true,half=bottom]")
        if style == "door":
            for u in range(width):
                hinge = "left" if (u == 0) == (facing in ("north", "east")) else "right"
                for v, half in ((0, "lower"), (1, "upper")):
                    put(s + u, v, 0, f"java:{wood}_door[facing={back(facing)},half={half},hinge={hinge}]")
            if trim and tall > 2:
                for u in range(width):
                    put(s + u, 2, -1, slab(trim, top=False))

    pos = np.array(list(cells), np.int32)

    def write():
        dim = world.dim(dimension)
        world.box(dim, tuple(pos.min(0).tolist()), tuple(pos.max(0).tolist()), 1 << 40)
        now, _ = world.objects._live(dim, pos)
        there = [world.joins.java(b)[0] for b in now]
        if sum(n not in ("air", "cave_air") for n in there) < len(there) / 4:
            raise ValueError("There is hardly any wall between those corners. Check the position with read_region.")
        # Trim that sticks out only goes where there is room for it.
        out = pos[:, deep] == outer + sign
        keep = np.array([not o or n in ("air", "cave_air", "short_grass", "vine") for o, n in zip(out, there)])
        blocks, extras = world.objects._resolve(Cells.of(pos, list(cells.values())))
        order = np.nonzero(keep)[0]
        world.objects._write(dim, pos[order], blocks[order], {n: extras[i] for n, i in enumerate(order.tolist()) if i in extras})
        name = "x" if side == 0 else "z"
        return {"openings": count, "each": [width, height], f"left_edges_{name}": starts, "sill_y": int(lo[1]) + sill, "blocks_set": len(order)}

    return world._edit(write)
