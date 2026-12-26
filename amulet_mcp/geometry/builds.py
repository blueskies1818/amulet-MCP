"""More parts: castle pieces, stairs, bridges and street furniture. Same rules as parts.py."""

from __future__ import annotations

import math

import numpy as np

from amulet_mcp.geometry.parts import GROUNDED, PARTS, SIDES, STONE, Cells, Ground, back, roof_window, shift, slab, stair, tower, variant

LAMP, HANGING = "java:lantern", "java:lantern[hanging=true]"


def part(grounded: bool = False):
    def add(f):
        PARTS[f.__name__] = f
        if grounded:
            GROUNDED.add(f.__name__)
        return f

    return add


def _box(c: Cells, x, y, z, block: str) -> None:
    for i in range(x[0], x[1] + 1):
        for j in range(y[0], y[1] + 1):
            for k in range(z[0], z[1] + 1):
                c[i, j, k] = block


def _arch(half: int, height: int):
    """Cells (x, y) of a round-topped opening 2 * half + 1 wide."""
    r = half + 0.5
    spring = height - r
    return {(x, y) for x in range(-half, half + 1) for y in range(height) if y + 0.5 <= spring or x * x + (y + 0.5 - spring) ** 2 <= r * r + 0.3}


def _parapet(c: Cells, cells: list, y: int, wall: str) -> None:
    """Battlements along an ordered run of cells."""
    for i, (x, z) in enumerate(cells):
        c[x, y, z] = wall
        if i % 3 < 2:
            c[x, y + 1, z] = wall


@part()
def gatehouse(
    width: int = 9, height: int = 15, depth: int = 7, arch: int = 5, arch_height: int = 7, towers: bool = True, tower_radius: int = 4,
    tower_height: int = 22, portcullis: bool = True, open: bool = True, colours: str = "blue, yellow",
    wall: str = STONE, trim: str = "polished_andesite", roof: str = "dark_oak_planks",
) -> Cells:  # fmt: skip
    """A gate block with an arched passage, portcullis, hanging cloths, battlements and a tower on each side.
    open raises the portcullis; colours are wool colours for the cloths and flags, or empty for none."""
    if not width % 2 or not arch % 2 or arch > width - 4 or arch_height > height - 5 or arch_height < arch // 2 + 3 or depth < 5:
        raise ValueError("A gatehouse needs odd width and arch, arch at most width - 4, arch_height between arch/2 + 3 and height - 5, and depth >= 5.")
    c: Cells = {}
    w, d = width // 2, depth // 2
    dyes = [k.strip() for k in colours.split(",") if k.strip()]
    if towers:
        r = tower_radius
        for i, s in enumerate((-1, 1)):  # each opens at the back and onto the deck over the gate
            t = tower(
                radius=r, height=max(tower_height, height + 7), wall=wall, trim=trim, roof=roof, door=False,
                doors=f"north, {'east' if s < 0 else 'west'}@{height - 1}",
                flag=f"{dyes[i % len(dyes)]}_wool" if dyes else "",
            )  # fmt: skip
            c.update(shift(t, s * (w + r), 0, 0))
    _box(c, (-w, w), (0, height - 1), (-d, d), wall)
    hole = _arch(arch // 2, arch_height)
    for x, y in hole:
        for z in range(-d - 1, d + 2):
            c[x, y + 1, z] = "air"
    for x, y in {(x + a, y + b) for x, y in hole for a, b in ((1, 0), (-1, 0), (0, 1))} - hole:
        c[x, y + 1, d] = trim
    if portcullis:
        for x, y in hole:
            if not open or y >= arch_height - 2:
                c[x, y + 1, 1] = "java:iron_bars[east=true,west=true]"
    for x in range(-w, w + 1):
        for s, side in ((1, "north"), (-1, "south")):
            c[x, height - 1, s * (d + 1)] = stair(trim, side, top=True)
        _parapet(c, [(i, d + 1) for i in range(-w, w + 1)], height, wall)
        _parapet(c, [(i, -d - 1) for i in range(-w, w + 1)], height, wall)
    for s in (-1, 1):
        x = s * (arch // 2 + 1)
        c[x, arch_height, d + 1] = trim
        c[x, arch_height - 1, d + 1] = HANGING
        if dyes and height - arch_height >= 7:
            for k in range(arch_height + 2, height - 1):
                c[x, k, d + 1] = f"{dyes[0]}_wool"
                if arch // 2 + 2 <= w:
                    c[x + s, k, d + 1] = f"{dyes[-1]}_wool"
    return c


@part()
def keep(
    width: int = 23, depth: int = 25, storeys: int = 2, storey: int = 9, corner_towers: bool = True, great_tower: bool = True,
    great_height: int = 46, wall: str = STONE, trim: str = "polished_andesite", roof: str = "dark_oak_planks",
    floor: str = "spruce_planks", glass: str = "60%yellow_stained_glass, 40%orange_stained_glass", flag: str = "",
) -> Cells:  # fmt: skip
    """A great hall with upper floors joined by stairs, tall windows, a gable roof, turrets at the front and a great tower behind.
    The rooms are empty: fill them with furnish_room."""
    if width < 15 or depth < 17 or not width % 2 or not depth % 2 or storey < 6 or not 1 <= storeys <= 6:
        raise ValueError("A keep needs an odd width >= 15, an odd depth >= 17, storey >= 6 and 1 to 6 storeys.")
    c: Cells = {}
    w, d, top = width // 2, depth // 2, storeys * storey
    if great_tower:
        r = min(8, w - 3)
        c.update(shift(tower(radius=r, height=max(great_height, top + 10), wall=wall, trim=trim, roof=roof, floor_every=storey, flag=flag), 0, 0, -d - r + 1))
    for x in range(-w, w + 1):
        for z in range(-d, d + 1):
            edge = max(abs(x) - w, abs(z) - d) >= -1
            if z <= -d + 1 and great_tower and (x, 1, z) in c and abs(x) <= 3:
                continue
            for y in range(top + 1):
                c[x, y, z] = wall if edge else (floor if y % storey == 0 and y else "polished_andesite") if y % storey == 0 else "air"
    if great_tower:  # the way through to the tower on every floor and the attic
        for s in range(storeys + 1):
            for z in range(-d - 1, -d + 3):
                for y in (1, 2, 3):
                    c[0, s * storey + y, z] = "air"
                c[0, s * storey, z] = wall
    for z in range(-d + 4, d - 3, 5):
        for s in range(storeys):
            tall = storey - (5 if s else 4)
            for side in (-1, 1):
                for y in range(s * storey + 3, s * storey + 3 + tall):
                    for dz in (0, 1):
                        c[side * w, y, z + dz] = "air"
                        c[side * (w - 1), y, z + dz] = glass
                for dz in (0, 1):
                    c[side * (w + 1), s * storey + 2, z + dz] = stair(trim, "west" if side > 0 else "east", top=True)
        for side in (-1, 1):
            if z + 3 < d - 3:
                for y in range(top - 1):
                    c[side * (w + 1), y, z + 3] = wall
                c[side * (w + 1), top - 1, z + 3] = stair(trim, "west" if side > 0 else "east")
    for s in range(1, storeys):  # stairs along the east wall
        for i in range(storey):
            for x in (w - 3, w - 2):
                y, z = (s - 1) * storey + 1 + i, d - 5 - i
                for k in (1, 2, 3):
                    c[x, y + k, z] = "air"
                c[x, y, z] = stair(floor, "north")
                if i:
                    c[x, y - 1, z] = slab(floor, top=True)
        for i in range(storey - 1):
            c[w - 4, s * storey + 1, d - 5 - i] = f"java:{variant(floor, 'fence')}"
    for y in range(w + 3):  # the roof
        x = w + 1 - y
        for z in range(-d, d + 2):
            for s, face in ((-1, "east"), (1, "west")):
                if x >= 0:
                    c[s * x, top + 1 + y, z] = stair(roof, face) if x else roof
                    if x and y:
                        c.setdefault((s * (x - 1), top + 1 + y, z), roof)
        if x > 0:
            for i in range(-x + 1, x):
                if abs(i) <= w:
                    c[i, top + 1 + y, d] = wall
                    c.setdefault((i, top + 1 + y, -d), wall)
    for x in range(-2, 3):  # a round window in the gable
        for y in range(-2, 3):
            if x * x + y * y <= 6:
                c[x, top + 1 + w // 2 + y, d] = glass
    for x, y in _arch(1, 5):
        for z in (d - 1, d, d + 1):
            c[x, y + 1, z] = "air"
    for x in range(-3, 4):
        for z in (d + 1, d + 2):
            c[x, 0, z] = trim
    for s in (-1, 1):
        for y in range(1, 6):
            c[2 * s, y, d + 1] = trim
        c[2 * s, 4, d + 2] = HANGING
        c[2 * s, 5, d + 2] = slab(trim, top=True)
        for y in range(storey + 3, top - 1):
            for x in (5, 6):
                if storeys > 1 and x < w - 3:
                    c[s * x, y, d], c[s * x, y, d - 1] = "air", glass
    if corner_towers:
        for i, s in enumerate((-1, 1)):
            t = tower(radius=3, height=top + 8 + 6 * i, wall=wall, trim=trim, roof=roof, roof_height=14, flag=flag)
            c.update({k: v for k, v in shift(t, s * (w + 1), 0, d + 1).items() if not (abs(k[0]) < w - 1 and k[2] < d - 1)})
    return c


@part()
def stairs(
    height: int = 6, width: int = 2, style: str = "straight", block: str = "stone_bricks", radius: int = 1, railing: str = "",
) -> Cells:  # fmt: skip
    """A way up that cuts its own hole through the floor above. at is the first step, on the lower floor; height is how far the upper
    floor's surface is above the lower one. style is straight (climbs away from its front, width wide) or spiral (radius 1 to 4)."""
    if height < 2 or width < 1:
        raise ValueError("Stairs need height >= 2 and width >= 1.")
    c: Cells = {}
    if style == "straight":
        xs = range(-(width // 2), width - width // 2)
        for i in range(height):
            for x in xs:
                for k in (1, 2, 3):
                    if i + k <= height + 1:
                        c[x, i + k, -i] = "air"
        for i in range(height):
            for x in xs:
                c[x, i, -i] = stair(block, "north")
                if i and height - i > 0:
                    c[x, i - 1, -i] = slab(block, top=True)
        if railing:
            for i in range(2, height):
                for x in (xs[0] - 1, xs[-1] + 1):
                    c[x, height, -i + 1] = railing
        return c
    if style != "spiral" or not 1 <= radius <= 4:
        raise ValueError("style must be straight or spiral, and radius 1 to 4.")
    ring = [(x, z) for x in range(-radius, radius + 1) for z in range(-radius, radius + 1) if (x, z) != (0, 0) and (radius == 1 or x * x + z * z <= (radius + 0.45) ** 2)]
    turn = 8 * radius
    for x, z in ring:
        k = int(((math.atan2(-x, z) / (2 * math.pi)) % 1) * turn + 1e-9)
        for n in range(k, 2 * height, turn):
            y = n // 2
            for up in (1, 2, 3):
                if y + up <= height + 1:
                    c.setdefault((x, y + up, z), "air")
            c[x, y, z] = slab(block, top=bool(n % 2))
    for y in range(height + 1):
        c[0, y, 0] = block
    return c


@part(grounded=True)
def bridge(
    length: int = 21, width: int = 5, rise: int = 2, span: int = 9, wall: str = "50%stone_bricks, 30%andesite, 20%cobblestone",
    deck: str = "60%cobblestone, 40%andesite", trim: str = "stone_bricks", lamps: bool = True, ground: Ground = lambda x, z: 0,
) -> Cells:  # fmt: skip
    """A humped stone bridge from front to back with arches between its piers, which reach down to the ground or river bed.
    at is the middle of the deck, level with the land at both ends. rise is the hump; span is the distance between piers."""
    if length < 5 or width < 3 or span < 4 or not width % 2:
        raise ValueError("A bridge needs length >= 5, span >= 4 and an odd width >= 3.")
    c: Cells = {}
    half, w = length / 2, width // 2
    count = max(1, round(length / span))
    count += count % 2 == 0  # an arch, not a pier, in the middle of the river
    step = length / count
    top = lambda z: round(2 * rise * math.cos(math.pi * z / (length + 1)))  # in half blocks
    zs = range(-(length // 2), length - length // 2)
    for z in zs:
        y2 = max(0, top(z + 0.5 * (length % 2 == 0)))
        y, low = y2 // 2, y2 % 2 == 0
        along = (z + half) % step - step / 2  # 0 in the middle of an arch
        bed = min(ground(x, z) for x in range(-w - 1, w + 2))
        pier = abs(along) > step / 2 - 1
        room = max(1.0, min(step / 2 - 1, y - bed))
        under = bed if pier else y - 1 - math.ceil(room * (1 - math.sqrt(max(0, 1 - (along / (step / 2)) ** 2))))
        for x in range(-w - 1, w + 2):
            for k in range(min(under, y - 1), y + low):
                c[x, k, z] = wall if abs(x) > w or k < y else deck
            if abs(x) <= w:
                c[x, y, z] = deck if low else slab(trim)
            for k in range(1, 4):
                c.setdefault((x, y + k, z), "air")
        post = z in (zs[0], zs[-1]) or pier
        for s in (-1, 1):
            c[s * (w + 1), y, z] = trim
            c[s * (w + 1), y + 1, z] = trim if post else f"java:{variant(trim, 'wall')}"
            if post and lamps and (z in (zs[0], zs[-1]) or abs(along) > step / 2 - 0.6):
                c[s * (w + 1), y + 2, z] = LAMP
    return c


@part()
def well(wall: str = "60%cobblestone, 40%stone_bricks", post: str = "spruce_fence", roof: str = "dark_oak_planks", depth: int = 3) -> Cells:
    """A roofed well. at is on the ground; the shaft goes depth blocks down."""
    c: Cells = {}
    for x in range(-2, 3):
        for z in range(-2, 3):
            if max(abs(x), abs(z)) == 2:
                c[x, 0, z] = wall
            else:
                for y in range(-depth, 1):
                    c[x, y, z] = wall if max(abs(x), abs(z)) == 1 and y < 0 else "water" if y < 0 else "air"
                c[x, -depth - 1, z] = wall
    for x in (-2, 2):
        for z in (-2, 2):
            for y in (1, 2):
                c[x, y, z] = f"java:{post}"
    for k in range(3):
        r = 3 - k
        for x in range(-3, 4):
            for s, face in ((-1, "south"), (1, "north")):
                c[x, 3 + k, s * r] = stair(roof, face)
            for z in range(-r + 1, r):
                if abs(x) == 2:
                    c[x, 3 + k, z] = roof
    for x in range(-3, 4):
        c[x, 6, 0] = slab(roof)
    c[0, 5, 0], c[0, 4, 0], c[0, 3, 0] = f"java:{variant(roof, 'fence')}", f"java:{variant(roof, 'fence')}", HANGING
    return c


@part()
def stall(width: int = 7, depth: int = 4, colours: str = "red, white", wood: str = "spruce", goods: str = "barrel, hay_block, java:composter, java:pumpkin, java:melon") -> Cells:
    """A market stall with a striped awning, counter and goods."""
    if width < 5 or depth < 3 or not width % 2:
        raise ValueError("A stall needs an odd width >= 5 and depth >= 3.")
    c: Cells = {}
    w = width // 2
    dyes = [k.strip() for k in colours.split(",")]
    stock = [g.strip() for g in goods.split(",") if g.strip()]
    for x in (-w, w):
        for z in (0, -depth + 1):
            for y in range(3):
                c[x, y, z] = f"java:{wood}_fence"
    for x in range(-w + 1, w):
        c[x, 0, 0] = f"java:{wood}_slab[type=top]" if x % 2 else "barrel"
        if stock and x % 2 == 0:
            c[x, 0, -depth + 1] = stock[(x + w) % len(stock)]
    c[w - 1, 1, 0], c[-w + 1, 1, 0] = LAMP, "java:flower_pot"
    for x in range(-w, w + 1):
        wool = f"{dyes[(x + w) % len(dyes)]}_wool"
        for z in range(-depth, 2):
            c[x, 3 + max(0, min(z + depth - 1, -z, 2)), z] = wool
    return c


@part()
def lamp_post(height: int = 5, post: str = "dark_oak_fence", base: str = "polished_andesite", arms: int = 2) -> Cells:
    """A street lamp with lanterns hanging from 1, 2 or 4 arms."""
    if height < 3 or arms not in (1, 2, 4):
        raise ValueError("A lamp post needs height >= 3 and 1, 2 or 4 arms.")
    c: Cells = {(0, 0, 0): base, (0, 1, 0): f"java:{variant(base, 'wall')}" if base in ("stone_bricks", "cobblestone", "andesite") else f"java:{post}"}
    for y in range(2, height):
        c[0, y, 0] = f"java:{post}"
    for side in ("south", "north", "east", "west")[:arms]:
        dx, dz = SIDES[side]
        c[dx, height - 1, dz], c[dx, height - 2, dz] = f"java:{post}", HANGING
    c[0, height, 0] = slab("dark_oak_planks" if "oak" in post else base)
    return c


@part()
def fireplace(width: int = 5, height: int = 5, chimney: int = 4, block: str = "java:bricks", mantel: str = "polished_andesite") -> Cells:
    """A hearth with a chimney breast, to stand against the inside of a wall. at is the fire; it needs one block of depth behind."""
    if width < 3 or not width % 2 or height < 4:
        raise ValueError("A fireplace needs an odd width >= 3 and height >= 4.")
    c: Cells = {}
    w = width // 2
    for y in range(height):
        for x in range(-w, w + 1):
            c[x, y, -1] = block
            if abs(x) == w or y >= 2:
                c[x, y, 0] = block
    for x in range(-w + 1, w):
        c[x, 0, 0], c[x, 1, 0] = "java:campfire[facing=south]" if x == 0 or width > 5 else "java:polished_andesite", "air"
    for x in range(-w, w + 1):
        c[x, 2, 1] = stair(mantel, "north", top=True)
    c[-w, 3, 1], c[w, 3, 1] = "java:candle[candles=3,lit=true]", "java:candle[candles=2,lit=true]"
    for k in range(chimney):
        s = max(0, w - 1 - k)
        for x in range(-s, s + 1):
            c[x, height + k, -1] = block
            if k < 2:
                c[x, height + k, 0] = block
    return c


@part()
def chandelier(radius: int = 2, drop: int = 2, arm: str = "dark_oak_fence", lights: str = "java:lantern[hanging=true]") -> Cells:
    """A hanging light. at is the cell just under the ceiling; it hangs down from there."""
    if not 1 <= radius <= 6 or drop < 1:
        raise ValueError("A chandelier needs radius 1 to 6 and drop >= 1.")
    c: Cells = {(0, -k, 0): f"java:{arm}" for k in range(drop + 1)}
    for x, z in [(a, 0) for a in range(-radius, radius + 1)] + [(0, a) for a in range(-radius, radius + 1)]:
        c[x, -drop, z] = f"java:{arm}"
    if radius > 2:
        for t in range(48 * radius):
            a = math.tau * t / (48 * radius)
            c[round(radius * math.cos(a)), -drop, round(radius * math.sin(a))] = f"java:{arm}"
    rim = [(x, z) for x, y, z in c if y == -drop and max(abs(x), abs(z)) == radius and (radius < 3 or x == 0 or z == 0 or abs(x) == abs(z))]
    for x, z in [*rim, (0, 0)]:
        c[x, -drop - 1, z] = lights
    return c


@part()
def dormer(width: int = 5, depth: int = 5, height: int = 3, wall: str = "white_terracotta", frame: str = "dark_oak_log", roof: str = "dark_oak_planks", glass: str = "glass_pane") -> Cells:
    """A gabled roof window. at is the middle of its front sill; it reaches back into the roof behind it."""
    if width < 3 or not width % 2 or depth < 2 or height < 2:
        raise ValueError("A dormer needs an odd width >= 3, depth >= 2 and height >= 2.")
    c: Cells = {}
    if width == 3:
        for d in range(depth):
            roof_window(c, 0, 0, 0, "south", wall, roof, glass, depth)
        return c
    w = width // 2
    for z in range(0, -depth, -1):
        for y in range(height):
            for x in range(-w, w + 1):
                c[x, y, z] = (f"java:{frame}[axis=y]" if abs(x) == w else glass if y < height - 1 else wall) if z == 0 else wall if abs(x) == w else "air"
        for k in range(w + 2):
            x = w + 1 - k
            for s, face in ((-1, "east"), (1, "west")):
                c[s * x, height - 1 + k, z] = stair(roof, face) if x else roof
            for i in range(-x + 1, x):
                if abs(i) <= w and k:
                    c[i, height - 1 + k, z] = wall if z == 0 else "air"
    for x in range(-w, w + 1):
        c[x, -1, 1] = stair(roof, "north", top=True)
    return c


@part(grounded=True)
def buttress(height: int = 14, reach: int = 6, width: int = 1, wall: str = STONE, trim: str = "polished_andesite", pinnacle: bool = True, ground: Ground = lambda x, z: 0) -> Cells:
    """A flying buttress. at is at the foot of the wall it props up; the pier stands reach blocks in front."""
    if height < 6 or reach < 3 or width < 1:
        raise ValueError("A buttress needs height >= 6, reach >= 3 and width >= 1.")
    c: Cells = {}
    foot = max(3, round(height * 0.55))
    for x in range(-(width // 2), width - width // 2):
        for z in range(reach + 1):
            t = z / reach
            over = height - round((height - foot) * t)
            under = foot - 1 + round((height - 1 - foot) * math.sqrt(max(0, 1 - t * t)) * 0.95)
            for y in range(min(under, over - 2), over):
                c[x, y, z] = wall
            c[x, over, z] = stair(trim, "north")
        for z in (reach, reach + 1):
            for y in range(min(0, ground(x, z)), foot + 1):
                c[x, y, z] = wall
        c[x, foot + 1, reach + 1] = stair(trim, "north")
        c[x, 0, reach + 2] = stair(trim, "north")
        if pinnacle:
            for k in range(2):
                c[x, foot + 1 + k, reach] = wall
            c[x, foot + 3, reach] = f"java:{variant('stone_bricks', 'wall')}"
    return c


def _curve(points: np.ndarray, closed: bool, curved: bool) -> np.ndarray:
    """Points about half a block apart along the line."""
    pts = np.vstack([points, points[:1]]) if closed else points
    if curved:
        ends = np.vstack([points[-1:], pts, points[1:2]]) if closed else np.vstack([2 * pts[0] - pts[1], pts, 2 * pts[-1] - pts[-2]])
        out = []
        for p0, p1, p2, p3 in zip(ends, ends[1:], ends[2:], ends[3:]):
            t = np.linspace(0, 1, 40)[:, None]
            out.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t**2 + (3 * p1 - p0 - 3 * p2 + p3) * t**3))
        pts = np.vstack(out)
    lengths = np.hypot(*np.diff(pts, axis=0).T)
    at = np.concatenate([[0], np.cumsum(lengths)])
    want = np.arange(0, at[-1] + 0.25, 0.5)
    return np.stack([np.interp(want, at, pts[:, i]) for i in (0, 1)], 1)


@part(grounded=True)
def curtain(
    points: str = "-20 0, 0 6, 20 0", closed: bool = False, curved: bool = False, height: int = 10, thickness: int = 3, spacing: int = 7,
    towers: bool = True, tower_radius: int = 5, tower_height: int = 20, tower_top: str = "roof", flip: bool = False,
    follow_ground: bool = True, wall: str = STONE, trim: str = "polished_andesite", roof: str = "dark_oak_planks",
    flags: str = "", ground: Ground = lambda x, z: 0,
) -> Cells:  # fmt: skip
    """A castle wall along any line, with a walkway on top, a parapet on the outer side and towers at the points whose doors
    open onto the walkway. points are 'x z' pairs counted from at. closed joins the last point to the first; curved bends
    smoothly through them; follow_ground steps the wall up and down slopes; flip swaps which side is the outside; flags is a list of wool colours."""
    try:
        pts = np.array([[float(v) for v in p.split()] for p in points.split(",") if p.strip()])
        assert pts.ndim == 2 and pts.shape[1] == 2 and len(pts) >= 2 + closed
    except (ValueError, AssertionError):
        raise ValueError("points must be 'x z' pairs such as '-20 0, 0 6, 20 0' (three or more when closed).") from None
    if height < 5 or thickness < 2 or spacing < 4:
        raise ValueError("A curtain needs height >= 5, thickness >= 2 and spacing >= 4.")
    tower_height = max(tower_height, height + 9)
    line = _curve(pts, closed, curved)
    if len(line) > 1200:
        raise ValueError("That wall is longer than 600 blocks. Split it up.")
    c: Cells = {}
    way = np.gradient(line, axis=0)
    way /= np.maximum(np.hypot(*way.T), 1e-9)[:, None]
    out = np.stack([-way[:, 1], way[:, 0]], 1)
    if closed:  # outwards is away from the middle
        area = np.sum(line[:-1, 0] * line[1:, 1] - line[1:, 0] * line[:-1, 1])
        out = out if area < 0 else -out
    elif np.sum(out[:, 1]) < 0:  # otherwise the front is the outside
        out = -out
    out = -out if flip else out
    reach = thickness / 2 + 2.2
    lo, hi = np.floor(line.min(0) - reach).astype(int), np.ceil(line.max(0) + reach).astype(int)
    X, Z = (g.ravel() for g in np.meshgrid(np.arange(lo[0], hi[0] + 1), np.arange(lo[1], hi[1] + 1), indexing="ij"))
    near, dist = np.zeros(len(X), int), np.full(len(X), np.inf)
    for i, p in enumerate(line):
        d = np.hypot(X - p[0], Z - p[1])
        better = d < dist - 1e-9
        near[better], dist[better] = i, d[better]
    keep_ = dist <= reach
    X, Z, near = X[keep_], Z[keep_], near[keep_]
    side = (X - line[near, 0]) * out[near, 0] + (Z - line[near, 1]) * out[near, 1]  # above 0 is outside
    past = np.abs((X - line[near, 0]) * way[near, 0] + (Z - line[near, 1]) * way[near, 1]) > 0.75
    half = thickness / 2
    soil = {(int(x), int(z)): ground(int(x), int(z)) if follow_ground else 0 for x, z in zip(X, Z)}
    level = np.zeros(len(line))
    for x, z, n in zip(X.tolist(), Z.tolist(), near.tolist()):
        level[n] = max(level[n], soil[x, z]) if level[n] else soil[x, z]
    # Steps are at least 4 blocks long and one block high where the slope allows, so the walkway can be walked.
    wide = [level[max(0, i - 8) : i + 9].max() for i in range(len(line))]
    base = np.array([wide[i // 8 * 8] for i in range(len(line))])
    for i in range(1, len(base)):
        base[i] = max(base[i], base[i - 1] - (1 if i % 2 == 0 else 0))
    for i in range(len(base) - 2, -1, -1):
        base[i] = max(base[i], base[i + 1] - (1 if i % 2 == 0 else 0))
    if closed:
        base[:2] = base[-2:] = max(base[0], base[-1])
    for x, z, n, s, over in zip(X.tolist(), Z.tolist(), near.tolist(), side.tolist(), past.tolist()):
        if over and not closed:
            continue
        y0, y1 = soil[x, z], int(base[n]) + height - 1  # y1 is the walkway
        face = max(SIDES, key=lambda k: SIDES[k][0] * out[n, 0] + SIDES[k][1] * out[n, 1])
        post = (n // 2) % spacing < 1
        if abs(s) <= half:
            for y in range(y0 - 1, y1 + 1):
                c[x, y, z] = wall
            if (n // 2) % spacing == spacing // 2 and height >= 8 and not n % 2:
                for y in (y1 - height // 2, y1 - height // 2 - 1):
                    c[x, y, z] = "java:iron_bars" if abs(s) < 0.6 else "air"
        elif half < s <= half + 1.1:
            for y in range(y0 - 1, y1 - 2 if post else y0 + 1):
                c[x, y, z] = wall
            if not post:
                c[x, y0, z] = stair(trim, back(face))
            c[x, y1 - 1, z] = stair(trim, back(face), top=True) if not post else wall
            c[x, y1, z] = c[x, y1 + 1, z] = wall
            if (n // 2) % 4 < 2:
                c[x, y1 + 2, z] = wall
            elif post:
                c[x, y1 + 2, z] = LAMP
        elif half + 1.1 < s and post:
            for y in range(y0 - 1, y0 + 1):
                c[x, y, z] = wall
            c[x, y0 + 1, z] = stair(trim, back(face))
    if towers:
        dyes = [f.strip() for f in flags.split(",") if f.strip()]
        for i, (px, pz) in enumerate(np.rint(pts).astype(int).tolist()):
            n = int(np.argmin(np.hypot(line[:, 0] - px, line[:, 1] - pz)))
            foot = min((ground(px + a, pz + b) for a in range(-tower_radius, tower_radius + 1, 2) for b in range(-tower_radius, tower_radius + 1, 2)), default=0) if follow_ground else 0
            sides = []
            for ahead in (tower_radius * 2 + 2, -tower_radius * 2 - 2):
                m = (n + ahead) % len(line) if closed else n + ahead
                if 0 <= m < len(line):
                    v = line[m] - (px, pz)
                    s = max(SIDES, key=lambda k: SIDES[k][0] * v[0] + SIDES[k][1] * v[1])
                    sides.append(f"{s}@{int(base[m]) + height - 1 - foot}")
            inner = max(SIDES, key=lambda k: -SIDES[k][0] * out[n, 0] - SIDES[k][1] * out[n, 1])
            tall = max([tower_height + int(base[n]) - foot, *(int(v.partition("@")[2]) + 9 for v in sides)])
            t = tower(
                radius=tower_radius, height=tall, wall=wall, trim=trim, roof=roof, door=False, doors=", ".join(dict.fromkeys([inner, *sides])),
                top=tower_top, gallery=tower_top == "roof", flag=f"{dyes[i % len(dyes)]}_wool" if dyes else "",
            )  # fmt: skip
            c.update(shift(t, px, foot, pz))
            for x in range(-tower_radius, tower_radius + 1):
                for z in range(-tower_radius, tower_radius + 1):
                    if x * x + z * z <= (tower_radius + 0.45) ** 2:
                        for y in range(ground(px + x, pz + z) - 1 if follow_ground else -1, foot):
                            c[px + x, y, pz + z] = "cobblestone"
    return c
