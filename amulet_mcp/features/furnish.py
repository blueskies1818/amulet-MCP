"""Fill a room with furniture by theme, without blocking doors, stairs, ladders or the way between them."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Optional

import numpy as np

from amulet_mcp.geometry import solids
from amulet_mcp.core.objects import Cells, Obj
from amulet_mcp.geometry.walk import STEPS, Space

NAMES = {(0, -1): "north", (1, 0): "east", (0, 1): "south", (-1, 0): "west"}


@dataclass
class Piece:
    """Cells are (right, up, away from the wall): block. FRONT, BACK, LEFT and RIGHT in a block become compass sides."""

    name: str
    cells: dict
    use: tuple = ((0, 1),)  # (right, away) cells that must stay free to use it
    share: float = 1.0  # how often it is wanted compared with the others
    most: int = 99
    pair: bool = False  # try to put a second one opposite


def P(name, cells, use=((0, 1),), share=1.0, most=99, pair=False) -> Piece:
    return Piece(name, cells, use, share, most, pair)


def _stack(block: str, wide: int, high: int) -> dict:
    return {(u, v, 0): block for u in range(wide) for v in range(high)}


WOOD = "WOOD"  # replaced by the chosen wood
SHELF = P("bookcase", _stack("bookshelf", 2, 3), ((0, 1), (1, 1)), 3)
TALL_SHELF = P("tall bookcase", {**_stack("bookshelf", 3, 3), (1, 1, 0): "java:chiseled_bookshelf[facing=FRONT]"}, ((0, 1), (1, 1), (2, 1)), 2)
CHEST = P("chest", {(0, 0, 0): "java:chest[facing=FRONT]"}, share=1)
BARRELS = P("barrels", {(0, 0, 0): "java:barrel[facing=up]", (1, 0, 0): "java:barrel[facing=FRONT]", (0, 1, 0): "java:barrel[facing=FRONT]"}, ((0, 1), (1, 1)), 2)
BED = P(
    "bed", {
        (0, 0, 0): "java:COLOUR_bed[facing=BACK,part=head]", (0, 0, 1): "java:COLOUR_bed[facing=BACK,part=foot]",
        (1, 0, 0): "java:WOOD_planks", (1, 1, 0): "java:lantern",
    }, ((1, 1),), 2, pair=True,
)  # fmt: skip
GRAND_BED = P(
    "canopy bed", {
        **{(u, 0, 0): "java:COLOUR_bed[facing=BACK,part=head]" for u in (1, 2)}, **{(u, 0, 1): "java:COLOUR_bed[facing=BACK,part=foot]" for u in (1, 2)},
        **{(u, v, w): "java:WOOD_fence" for u in (0, 3) for v in range(3) for w in (0, 2)},
        **{(u, 3, w): "java:COLOUR_wool" if w in (0, 2) or u in (0, 3) else "java:WOOD_slab[type=bottom]" for u in range(4) for w in range(3)},
        (1, 1, 0): "java:WOOD_trapdoor[facing=FRONT,open=true,half=bottom]", (2, 1, 0): "java:WOOD_trapdoor[facing=FRONT,open=true,half=bottom]",
    }, ((1, 3), (2, 3)), most=1,
)  # fmt: skip
WARDROBE = P("wardrobe", {(0, 0, 0): "java:barrel[facing=FRONT]", (0, 1, 0): "java:barrel[facing=FRONT]", (1, 0, 0): "java:barrel[facing=FRONT]", (1, 1, 0): "java:barrel[facing=FRONT]", (0, 2, 0): "java:WOOD_slab[type=bottom]", (1, 2, 0): "java:WOOD_slab[type=bottom]"}, ((0, 1), (1, 1)), 1, 2)
DESK = P("desk", {(0, 0, 0): "java:WOOD_slab[type=top]", (1, 0, 0): "java:WOOD_slab[type=top]", (0, 1, 0): "java:candle[candles=3,lit=true]", (1, 0, 1): "java:WOOD_stairs[facing=FRONT]"}, ((0, 1),), 1, 3)
LECTERN = P("lectern", {(0, 0, 0): "java:lectern[facing=FRONT]"}, share=0.5, most=2)
SOFA = P("sofa", {(0, 0, 0): "java:WOOD_stairs[facing=BACK]", (1, 0, 0): "java:WOOD_stairs[facing=BACK]", (2, 0, 0): "java:WOOD_stairs[facing=BACK]"}, ((0, 1), (1, 1), (2, 1)), 1, 2)
PLANT = P("plant", {(0, 0, 0): "java:COLOUR_glazed_terracotta[facing=FRONT]", (0, 1, 0): "java:azalea_leaves[persistent=true]"}, (), 0.7, 4, True)
FURNACES = P("furnaces", {(0, 0, 0): "java:blast_furnace[facing=FRONT,lit=true]", (1, 0, 0): "java:furnace[facing=FRONT,lit=true]", (0, 1, 0): "java:bricks", (1, 1, 0): "java:bricks", (0, 2, 0): "java:brick_slab", (1, 2, 0): "java:brick_slab"}, ((0, 1), (1, 1)), 2, 2)
FORGE = P(
    "forge hearth", {
        **{(u, 0, 0): "java:bricks" for u in (0, 4)}, **{(u, v, 0): "java:bricks" for u in (0, 4) for v in (1, 2)}, (1, 0, 0): "java:magma_block",
        (2, 0, 0): "java:campfire[facing=FRONT]", (3, 0, 0): "java:magma_block", **{(u, 3, 0): "java:bricks" for u in range(5)}, (2, 4, 0): "java:bricks",
        **{(u, 2, 0): "java:brick_stairs[facing=BACK,half=top]" for u in (1, 2, 3)},
    }, tuple((u, 1) for u in range(5)), most=1,
)  # fmt: skip
ANVIL = P("anvil", {(0, 0, 0): "java:anvil[facing=LEFT]"}, share=1, most=2)
SMITHING = P("workbenches", {(0, 0, 0): "java:smithing_table", (1, 0, 0): "java:grindstone[face=floor,facing=FRONT]", (2, 0, 0): "java:stonecutter[facing=FRONT]"}, ((0, 1), (1, 1), (2, 1)), 1, 1)
QUENCH = P("quenching trough", {(0, 0, 0): "java:water_cauldron[level=3]"}, share=1, most=2)
COUNTER = P(
    "kitchen counter", {
        (0, 0, 0): "java:smoker[facing=FRONT,lit=true]", (1, 0, 0): "java:WOOD_slab[type=top]", (2, 0, 0): "java:water_cauldron[level=3]", (3, 0, 0): "java:crafting_table",
        (1, 1, 0): "java:cake", (0, 2, 0): "java:WOOD_trapdoor[facing=FRONT,half=top,open=false]", (1, 2, 0): "java:WOOD_trapdoor[facing=FRONT,half=top,open=false]",
        (3, 1, 0): "java:potted_red_tulip",
    }, tuple((u, 1) for u in range(4)), most=2,
)  # fmt: skip
HEARTH = P(
    "fireplace", {
        **{(u, v, 0): "java:bricks" for u in (0, 1, 3, 4) for v in range(3)}, **{(u, 3, 0): "java:bricks" for u in range(1, 4)}, (2, 2, 0): "java:bricks",
        (2, 0, 0): "java:campfire[facing=FRONT]", **{(u, 2, 1): "java:polished_andesite_stairs[facing=BACK,half=top]" for u in range(5)},
        (0, 3, 1): "java:candle[candles=2,lit=true]", (4, 3, 1): "java:candle[candles=3,lit=true]",
    }, tuple((u, 1) for u in range(5)), most=1,
)  # fmt: skip
BAR = P(
    "bar", {
        **{(u, 0, 0): "java:barrel[facing=FRONT]" for u in range(5)}, **{(u, 1, 0): "java:barrel[facing=FRONT]" for u in (0, 2, 4)}, (1, 1, 0): "java:brewing_stand", (3, 1, 0): "java:lantern",
        **{(u, 0, 2): "java:WOOD_slab[type=top]" for u in range(5)}, (1, 1, 2): "java:candle[candles=2,lit=true]", (3, 1, 2): "java:cake",
    }, ((0, 1), (4, 1), (1, 3), (3, 3)), most=1,
)  # fmt: skip
THRONE = P(
    "throne", {
        **{(u, 0, w): "java:polished_diorite" for u in range(5) for w in range(2)}, **{(u, 0, 2): "java:quartz_stairs[facing=BACK]" for u in range(5)},
        (2, 1, 0): "java:quartz_stairs[facing=BACK]", (1, 1, 0): "gold_block", (3, 1, 0): "gold_block", (2, 2, 0): "java:COLOUR_wool", (2, 3, 0): "java:COLOUR_wool",
        (1, 2, 0): "java:COLOUR_wool", (3, 2, 0): "java:COLOUR_wool", (2, 4, 0): "gold_block", (0, 1, 0): "gold_block", (4, 1, 0): "gold_block", (0, 2, 0): "java:lantern", (4, 2, 0): "java:lantern",
    }, ((1, 3), (2, 3), (3, 3)), most=1,
)  # fmt: skip
HANGING = P("hanging cloth", {(0, 2, 0): "java:COLOUR_wall_banner[facing=FRONT]"}, (), 2, 8, True)
SHIELDS = P("weapon stand", {(0, 0, 0): "java:WOOD_fence", (0, 1, 0): "java:tripwire_hook[facing=FRONT]", (1, 0, 0): "java:target"}, ((0, 1), (1, 1)), 1, 3)
GOLD = P("heap of gold", {(0, 0, 0): "gold_block", (1, 0, 0): "gold_block", (0, 0, 1): "raw_gold_block", (0, 1, 0): "java:gold_block", (1, 1, 0): "java:light_weighted_pressure_plate"}, (), 2, 5)
GEMS = P("gems on a stand", {(0, 0, 0): "java:polished_blackstone", (0, 1, 0): "java:diamond_block"}, share=1, most=2, pair=True)
GEMS2 = P("gems on a stand", {(0, 0, 0): "java:polished_blackstone", (0, 1, 0): "java:emerald_block"}, share=1, most=2, pair=True)
POTIONS = P("potion bench", {(0, 0, 0): "java:WOOD_slab[type=top]", (1, 0, 0): "java:WOOD_slab[type=top]", (2, 0, 0): "java:water_cauldron[level=2]", (0, 1, 0): "java:brewing_stand", (1, 1, 0): "java:candle[candles=4,lit=true]"}, ((0, 1), (1, 1), (2, 1)), 1, 2)
SKULL = P("skull shelf", {(0, 0, 0): "bookshelf", (0, 1, 0): "java:skeleton_skull[rotation=0]"}, share=0.6, most=2)
ALTAR = P(
    "altar", {
        **{(u, 0, w): "java:smooth_quartz" for u in range(5) for w in range(2)}, **{(u, 1, 0): "java:quartz_slab[type=top]" for u in range(1, 4)}, (2, 2, 0): "java:gold_block",
        (0, 1, 0): "java:candle[candles=4,lit=true]", (4, 1, 0): "java:candle[candles=4,lit=true]", **{(u, 0, 2): "java:quartz_stairs[facing=BACK]" for u in range(5)},
    }, ((1, 3), (2, 3), (3, 3)), most=1,
)  # fmt: skip
CRATES = P("crates", {(0, 0, 0): "java:barrel[facing=up]", (1, 0, 0): "java:hay_block", (0, 1, 0): "java:composter", (0, 0, 1): "java:barrel[facing=up]"}, ((1, 1),), 2)
SACKS = P("sacks", {(0, 0, 0): "java:brown_wool", (1, 0, 0): "java:white_wool", (0, 1, 0): "java:brown_carpet"}, ((0, 1), (1, 1)), 1, 4)


@dataclass
class Theme:
    wall: list
    focus: Optional[Piece] = None  # goes in the middle of the wall across from the door
    centre: str = ""  # table, long tables, pews, bookcases, enchanting or map
    rug: str = "rug"  # rug, runner or none
    colour: str = "red"


THEMES = {
    "throne_room": Theme([HANGING, PLANT, GEMS], THRONE, "", "runner", "red"),
    "great_hall": Theme([HANGING, HEARTH, BARRELS, PLANT], None, "long tables", "none", "red"),
    "dining_room": Theme([HEARTH, BARRELS, PLANT, SOFA], None, "table", "rug", "red"),
    "library": Theme([SHELF, TALL_SHELF, DESK, LECTERN], None, "bookcases", "rug", "green"),
    "study": Theme([SHELF, DESK, LECTERN, CHEST, PLANT], None, "map", "rug", "blue"),
    "bedroom": Theme([WARDROBE, DESK, CHEST, PLANT, SOFA], GRAND_BED, "", "rug", "blue"),
    "barracks": Theme([BED, CHEST, SHIELDS], None, "table", "none", "gray"),
    "tavern": Theme([BARRELS, HEARTH, SOFA], BAR, "tables", "none", "green"),
    "kitchen": Theme([COUNTER, BARRELS, HEARTH, CRATES], None, "table", "none", "white"),
    "forge": Theme([FURNACES, SMITHING, ANVIL, QUENCH, BARRELS], FORGE, "", "none", "gray"),
    "armoury": Theme([SHIELDS, CHEST, SMITHING, HANGING], None, "table", "rug", "gray"),
    "treasury": Theme([GOLD, CHEST, GEMS, GEMS2], None, "", "rug", "purple"),
    "alchemy": Theme([POTIONS, SKULL, SHELF, CHEST], None, "", "rug", "purple"),
    "enchanting": Theme([LECTERN, CHEST, DESK], None, "enchanting", "rug", "purple"),
    "chapel": Theme([HANGING, PLANT], ALTAR, "pews", "runner", "white"),
    "storage": Theme([CRATES, BARRELS, CHEST, SACKS], None, "", "none", "brown"),
}


class NoFloor(ValueError):
    pass


class Room:
    def __init__(self, world, dimension: str, p1, p2, wood: str, colour: str, seed: int):
        self.lo, self.hi = np.minimum(p1, p2), np.maximum(p1, p2)
        if self.hi[1] - self.lo[1] < 1:
            raise ValueError("A room needs at least 2 blocks of height. from_pos is the lowest air block, to_pos the highest.")
        dim = world.dim(dimension)
        bounds = world.level.bounds(dim)
        low = np.maximum(self.lo - (2, 2, 2), (-(1 << 25), int(bounds.min_y), -(1 << 25)))
        high = np.minimum(self.hi + (2, 1, 2), (1 << 25, int(bounds.max_y) - 1, 1 << 25))
        self.s = Space(world, dimension, tuple(map(int, low)), tuple(map(int, high)), 1_000_000)
        self.wood, self.colour, self.rnd = wood, colour, random.Random(seed)
        self.stand = self.s.places()
        self.y = int(self.lo[1] - self.s.lo[1])
        inside = np.zeros(self.s.size[::2], bool)
        a, b = self.lo - self.s.lo, self.hi - self.s.lo
        inside[a[0] : b[0] + 1, a[2] : b[2] + 1] = True
        self.air = np.isin([n[0] in solids.AIR for n in self.s.names], True)[self.s.grid]
        self.solid = np.array([solids.opaque(*n) for n in self.s.names])[self.s.grid]
        self.floor = inside & self.stand[:, self.y]
        self.height = int(self.hi[1] - self.lo[1] + 1)
        if self.floor.sum() < 6:
            raise NoFloor(f"Hardly any floor to stand on at y={int(self.lo[1])}. from_pos must be the lowest layer of air, just above the floor.")
        self.ways = self._ways(inside)
        self.busy = np.zeros(self.floor.shape, bool)
        self.needed = self.ways.copy()
        self.placed: list = []
        self.cells: dict = {}
        cells = np.argwhere(self.floor)
        self.mid = (cells.min(0) + cells.max(0)) / 2
        door = np.argwhere(self.ways)
        self.door = door.mean(0) if len(door) else np.array([self.mid[0], cells[:, 1].max()])
        span = cells.max(0) - cells.min(0) + 1
        d = (self.door - self.mid) / span
        # The room is entered from this side; the focus goes opposite.
        self.entry = max(STEPS, key=lambda s: s[0] * d[0] + s[1] * d[1])
        self.ceiling = self._ceiling()

    def _ways(self, inside: np.ndarray) -> np.ndarray:
        """Floor cells that lead out of the room, or to stairs and ladders inside it."""
        ways = np.zeros_like(inside)
        s, y = self.s, self.y
        steep = np.array([n[0].endswith("_stairs") for n in s.names])[s.grid]
        for x, z in np.argwhere(self.floor).tolist():
            for dx, dz in STEPS:
                i, k = x + dx, z + dz
                if not inside[i, k]:
                    near = [j for j in (y - 1, y, y + 1) if 0 <= j < s.size[1]]
                    ways[x, z] |= any(s.door[i, j, k] or s.locked[i, j, k] or self.stand[i, j, k] for j in near)
                elif s.climb[i, y : y + 2, k].any() or steep[i, y, k] or not self.floor[i, k] and self._hole(i, k) or s.door[i, y, k]:
                    ways[x, z] = True
            if s.climb[x, y, z] or s.door[x, y, z]:
                ways[x, z] = True
        return ways

    def _hole(self, i: int, k: int) -> bool:
        return bool(self.s.open[i, self.y, k] and self.y > 0 and self.s.open[i, self.y - 1, k])

    def _ceiling(self) -> np.ndarray:
        """How many free blocks there are above each floor cell."""
        free = np.zeros(self.floor.shape, int)
        for x, z in np.argwhere(self.floor).tolist():
            column = self.air[x, self.y :, z]
            free[x, z] = len(column) if column.all() else int(np.argmin(column))
        return free

    def _joined(self, busy: np.ndarray, needed: np.ndarray) -> bool:
        free = self.floor & ~busy
        want = np.argwhere(needed)
        if (needed & ~free).any():
            return False
        if not free.any():
            return True
        start = tuple(want[0]) if len(want) else tuple(np.argwhere(free)[0])
        seen = np.zeros_like(free)
        seen[start] = True
        queue = [start]
        while queue:
            x, z = queue.pop()
            for dx, dz in STEPS:
                n = (x + dx, z + dz)
                if free[n] and not seen[n]:
                    seen[n] = True
                    queue.append(n)
        return not (needed & ~seen).any() and int((free & ~seen).sum()) <= 2

    def put(self, piece: Piece, at, away, on_wall: bool = True) -> bool:
        """at is where the piece's (0, 0) cell goes; away points from the wall into the room."""
        ax, az = away
        rx, rz = -az, ax
        spot = lambda u, w: (at[0] + rx * u + ax * w, at[1] + rz * u + az * w)
        turn = {"FRONT": away, "BACK": (-ax, -az), "RIGHT": (rx, rz), "LEFT": (-rx, -rz)}
        busy, cells = self.busy.copy(), {}
        for (u, v, w), block in piece.cells.items():
            x, z = spot(u, w)
            if not (0 <= x < self.floor.shape[0] and 0 <= z < self.floor.shape[1]) or not self.floor[x, z] or v >= self.height:
                return False
            y = self.y + v
            if not self.air[x, y, z] or (x, y, z) in self.cells or self.busy[x, z]:
                return False
            if v < 2:  # anything higher leaves room to walk under
                busy[x, z] = True
            if on_wall and w == 0:
                if not self.solid[x - ax, y, z - az]:
                    return False
            cells[x, y, z] = re.sub("|".join(turn), lambda m: NAMES[turn[m[0]]], block).replace("WOOD", self.wood).replace("COLOUR", self.colour)
        needed = self.needed.copy()
        for u, w in piece.use:
            x, z = spot(u, w)
            if not (0 <= x < self.floor.shape[0] and 0 <= z < self.floor.shape[1]) or not self.floor[x, z] or busy[x, z]:
                return False
            needed[x, z] = True
        if (busy & needed).any() or not self._joined(busy, needed):
            return False
        self.busy, self.needed = busy, needed
        self.cells.update(cells)
        self.placed.append((piece.name, spot(0, 0)))
        return True

    def wall_spots(self) -> list:
        """(cell, direction into the room) for every floor cell against a wall."""
        out = []
        for x, z in np.argwhere(self.floor).tolist():
            for dx, dz in STEPS:
                if self.solid[x - dx, self.y, z - dz]:
                    out.append(((x, z), (dx, dz)))
        return out

    def furnish(self, theme: Theme, fullness: float, lights: bool) -> None:
        spots = self.wall_spots()
        if theme.focus:
            across = (-self.entry[0], -self.entry[1])
            wide = max(u for u, _, _ in theme.focus.cells)
            for away in (self.entry, *(d for d in STEPS if d not in (self.entry, across)), across):
                r = np.array((-away[1], away[0]))
                options = [c for c, d in spots if d == away]
                options.sort(key=lambda c: abs(float((np.array(c) + r * wide / 2 - self.mid) @ np.abs(r))))
                if any(self.put(theme.focus, c, away) for c in options):
                    break
        if theme.centre:
            self.centre(theme.centre, fullness)
        want = max(1.0, len(spots) * 0.55 * fullness)
        used, counts = 0.0, {}
        pool = [p for p in theme.wall for _ in range(max(1, round(p.share * 2)))]
        self.rnd.shuffle(spots)
        first = list(dict.fromkeys(p.name for p in theme.wall))
        tries = 0
        while used < want and pool and tries < 400:
            tries += 1
            # One of each before any repeats.
            left = [p for p in theme.wall if p.name in first]
            piece = left[0] if left else self.rnd.choice(pool)
            first = [n for n in first if n != piece.name]
            if counts.get(piece.name, 0) >= piece.most:
                pool = [p for p in pool if p.name != piece.name]
                continue
            hit = next(((c, d) for c, d in spots if self.put(piece, c, d)), None)
            if hit is None:
                pool = [p for p in pool if p.name != piece.name]
                continue
            counts[piece.name] = counts.get(piece.name, 0) + 1
            wide = max(u for u, _, _ in piece.cells) + 1
            used += wide if min(v for _, v, _ in piece.cells) < 2 else 0.5
            if piece.pair and counts[piece.name] < piece.most:
                c, d = hit
                along = np.array((-d[1], d[0]))
                far = 2 * self.mid - np.array(c) - along * 0
                q = np.array(c) + np.abs(d) * (far - c)
                end = (int(round(q[0])), int(round(q[1])))
                # Seen from the other side, right is left: start at the piece's other end.
                start = tuple(int(v) for v in np.array(end) + along * (wide - 1))
                if self.put(piece, start, (-d[0], -d[1])):
                    counts[piece.name] += 1
                    used += wide if min(v for _, v, _ in piece.cells) < 2 else 0.5
            self.rnd.shuffle(spots)
        if theme.rug != "none":
            self.rug(theme.rug)
        if lights:
            self.lights()

    def centre(self, kind: str, fullness: float) -> None:
        cells = np.argwhere(self.floor & ~self.busy)
        lo, hi = cells.min(0), cells.max(0)
        span = hi - lo + 1
        along = 0 if abs(self.entry[0]) else 1  # tables run away from the door
        if kind not in ("long tables", "pews", "bookcases"):
            along = int(np.argmax(span))
        across = 1 - along
        front, right = ((1, 0), (0, 1)) if along == 0 else ((0, 1), (-1, 0))
        slab, seat = "java:WOOD_slab[type=top]", "java:WOOD_stairs"
        length, width = int(span[along]), int(span[across])

        def table(n: int) -> Piece:
            made = {(1, 0, w): slab for w in range(n)}
            for w in range(n):
                made[0, 0, w], made[2, 0, w] = f"{seat}[facing=LEFT]", f"{seat}[facing=RIGHT]"
                item = ("java:candle[candles=3,lit=true]", None, "java:cake", None, "lantern", None)[w % 6] if n > 2 else "java:candle[candles=2,lit=true]"
                if item:
                    made[1, 1, w] = item
            return P("table", made, ((-1, 0), (3, 0), (-1, n - 1), (3, n - 1)))

        def tryout(piece: Piece, columns: list[float], rows: list[float]) -> int:
            """Centre the piece on each wanted (across, along) position, or as near as it fits."""
            w = max(k[0] for k in piece.cells) + 1
            d = max(k[2] for k in piece.cells) + 1
            done = 0
            for c in columns:
                for r in rows:
                    for off in (0, 1, -1, 2, -2):
                        at = [0, 0]
                        at[across] = int(round(c)) + off - (w // 2) * right[across]
                        at[along] = int(round(r - (d - 1) / 2))
                        if self.put(piece, tuple(at), front, on_wall=False):
                            done += 1
                            break
            return done

        mid = (lo + hi) / 2
        if kind == "long tables":
            n = max(3, int(length * 0.6))
            count = max(1, min(4, (width - 1) // 6))
            columns = [lo[across] + width * (i + 0.5) / count for i in range(count)]
            while n >= 2 and not tryout(table(n), columns, [mid[along]]):
                n -= 1
        elif kind == "table":
            n = min(7, max(2, length - 6))
            while n >= 1 and not tryout(table(n), [mid[across]], [mid[along]]):
                n -= 1
        elif kind == "tables":
            cols, rows = max(1, width // 6), max(1, length // 5)
            tryout(table(2), [lo[across] + width * (i + 0.5) / cols for i in range(cols)], [lo[along] + length * (i + 0.5) / rows for i in range(rows)])
        elif kind == "bookcases":
            n = min(3, (width - 6) // 2)
            if n >= 1:
                case = P("free-standing bookcase", {(u, v, 0): "bookshelf" for u in range(n) for v in range(2)} | {(0, 2, 0): "java:lantern"}, tuple((u, w) for u in (0, n - 1) for w in (1, -1)))
                rows = [lo[along] + 3 + i for i in range(0, max(1, length - 5), 3)]
                tryout(case, [mid[across] - n / 2 - 1.5, mid[across] + n / 2 + 1.5], rows[: max(1, round(len(rows) * min(1, fullness * 1.4)))])
        elif kind == "pews":
            n = max(1, min(5, (width - 5) // 2))
            towards = self.entry
            pew = P("pew", {(u, 0, 0): "java:WOOD_stairs[facing=FRONT]" if towards == front else "java:WOOD_stairs[facing=BACK]" for u in range(n)}, tuple((u, w) for u in range(n) for w in (1,)))
            tryout(pew, [mid[across] - n / 2 - 1.2, mid[across] + n / 2 + 1.2], [lo[along] + i for i in range(2, length - 1, 2)])
        elif kind == "map":
            tryout(P("map table", {(0, 0, 0): "java:cartography_table", (1, 0, 0): slab, (1, 1, 0): "java:candle[candles=2,lit=true]"}, ((0, 1), (0, -1))), [mid[across]], [mid[along]])
        elif kind == "enchanting":
            ring = {(u, v, w): "bookshelf" for u in range(5) for w in range(5) for v in (0, 1) if max(abs(u - 2), abs(w - 2)) == 2 and not (w in (0, 4) and u == 2) and not (abs(u - 2) == 2 and abs(w - 2) == 2)}
            full = P("enchanting table", {**ring, (2, 0, 2): "java:enchanting_table"}, ((2, 1), (2, 3), (2, -1), (2, 5)))
            if not tryout(full, [mid[across]], [mid[along]]):
                tryout(P("enchanting table", {(0, 0, 0): "java:enchanting_table"}, ((0, 1),)), [mid[across]], [mid[along]])

    def rug(self, kind: str) -> None:
        free = self.floor & ~self.busy & self.air[:, self.y]
        carpet = f"java:{self.colour}_carpet"
        cells = np.argwhere(free)
        if not len(cells):
            return
        span = np.argwhere(self.floor).max(0) - np.argwhere(self.floor).min(0) + 1
        across = 1 if abs(self.entry[0]) else 0
        for x, z in cells.tolist():
            d = np.abs(np.array((x, z)) - self.mid)
            if kind == "runner":
                ok = d[across] <= (1 if span[across] >= 7 else 0.5)
            else:
                ok = (d <= np.maximum(span / 2 - 2, 0.5)).all() and (d <= (4, 4)).all()
            if ok and (x, self.y, z) not in self.cells:
                self.cells[x, self.y, z] = carpet

    def lights(self) -> None:
        cells = np.argwhere(self.floor)
        lo, hi = cells.min(0), cells.max(0)
        n = [max(1, round(v / 7)) for v in (hi - lo + 1)]
        for i in range(n[0]):
            for k in range(n[1]):
                want = lo + (hi - lo + 1) * ((i + 0.5) / n[0], (k + 0.5) / n[1]) - 0.5
                spot = min(cells.tolist(), key=lambda c: abs(c[0] - want[0]) + abs(c[1] - want[1]))
                x, z = spot
                top = int(self.ceiling[x, z])
                if top < 3 or self.y + top >= self.s.size[1] or not self.solid[x, self.y + top, z]:
                    continue
                hang = min(max(0, top - 5), 3)
                if hang and all(self.floor[x + a, z + b] and self.ceiling[x + a, z + b] >= top - 1 for a, b in STEPS):
                    made = {(x, self.y + top - 1 - j, z): "java:dark_oak_fence" for j in range(hang + 1)}
                    y = self.y + top - 1 - hang
                    made.update({(x + a, y, z + b): "java:dark_oak_fence" for a, b in STEPS})
                    made.update({(x + a, y - 1, z + b): "java:lantern[hanging=true]" for a, b in STEPS})
                else:
                    made = {(x, self.y + top - 1, z): "java:lantern[hanging=true]"}
                if not any(p in self.cells or not self.air[p] for p in made):
                    self.cells.update(made)
                    self.placed.append(("chandelier" if hang else "hanging lantern", (x, z)))


def furnish(world, dimension: str, id: str, p1, p2, theme: str, wood: str, colour: str, fullness: float, lights: bool, parent: Optional[str], seed: int) -> dict:
    if theme not in THEMES:
        raise ValueError(f"No theme '{theme}'. There are: {', '.join(THEMES)}.")
    objects = world.objects
    objects._new_id(id)
    if parent:
        objects.get(parent)
    world.resolve(f"java:{wood}_planks")  # a clear error for a wood that does not exist
    low, high = np.minimum(p1, p2), np.maximum(p1, p2)
    room = problem = None
    for lift in (0, 1, 2, -1):  # being one off about where the floor is, is easily done
        try:
            room = Room(world, dimension, low + (0, lift, 0), high, wood, colour or THEMES[theme].colour, seed)
            break
        except NoFloor as e:
            problem = problem or e
        except ValueError:
            if lift == 0:
                raise
    if room is None:
        raise problem
    room.furnish(THEMES[theme], fullness, lights)
    if not room.cells:
        raise ValueError("Nothing fitted without blocking the way. The room may be too small for this theme.")
    pos = np.array(list(room.cells), np.int32) + room.s.lo
    none = Cells.of([], [])

    def run():
        dim = world.dim(dimension)
        blocks, extras = objects._resolve(Cells.of(pos, list(room.cells.values())))
        lo, hi = pos.min(0), pos.max(0)
        o = Obj(id, "captured", dim, (int(lo[0] + hi[0]) // 2, int(lo[1]), int(lo[2] + hi[2]) // 2), "south", none, none, parent, {}, ("furniture", theme))
        # The air in a room may belong to the building; the furniture takes those places over.
        objects._set(objects._put(o, pos.astype(np.int32), blocks, extras, True, False))
        counts: dict = {}
        for name, _ in room.placed:
            counts[name] = counts.get(name, 0) + 1
        ways = np.argwhere(room.ways)
        return {
            "id": id, "theme": theme, "standing_at_y": int(room.lo[1]), "furniture": counts, "blocks": len(pos),
            "kept_clear": [[int(x + room.s.lo[0]), int(room.lo[1]), int(z + room.s.lo[2])] for x, z in ways[:12]],
            **({} if len(ways) else {"note": "No way in was found, so nothing was kept clear for a door."}),
        }  # fmt: skip

    return objects._run(run)
