"""Ready-made parts for create_object.

A part returns {(x, y, z): block text}. x=0, z=0 is its middle, y=0 its lowest layer, and its front faces
south (+z). Block texts may be mixes (see paint.py); directional blocks use java: names so they can be turned.
"""

from __future__ import annotations

import inspect
import math
from typing import Callable

from amulet_mcp.core.paint import parse

SIDES = {"north": (0, -1), "south": (0, 1), "west": (-1, 0), "east": (1, 0)}
# Dark at the foot, worn in the middle, cleaner at the top. A repeated step takes up more of the height.
_WORN = "65%stone_bricks, 20%andesite, 15%cracked_stone_bricks"
STONE = f"60%cobbled_deepslate, 40%cobblestone > {_WORN} > {_WORN} > {_WORN} > 80%stone_bricks, 20%andesite"
Cells = dict[tuple[int, int, int], str]


def main_block(text: str) -> str:
    """The commonest block of a mix, in its middle step."""
    steps = parse(text)
    return max(steps[len(steps) // 2])[1].removeprefix("minecraft:")


def variant(text: str, kind: str) -> str:
    """stone_bricks + stairs -> stone_brick_stairs"""
    name = main_block(text)
    for end, new in (("bricks", "brick"), ("tiles", "tile"), ("_planks", ""), ("_block", "")):
        if name.endswith(end):
            name = name.removesuffix(end) + new
            break
    return f"{name}_{kind}"


def stair(text: str, facing: str, top: bool = False) -> str:
    """A stair whose high side is towards `facing`."""
    return f"java:{variant(text, 'stairs')}[facing={facing},half={'top' if top else 'bottom'}]"


def slab(text: str, top: bool = False) -> str:
    return f"java:{variant(text, 'slab')}[type={'top' if top else 'bottom'}]"


def side_of(x: float, z: float) -> str:
    if abs(x) > abs(z):
        return "east" if x > 0 else "west"
    return "south" if z > 0 else "north"


def back(side: str) -> str:
    return {"north": "south", "south": "north", "east": "west", "west": "east"}[side]


def _disc(r: float, square: bool) -> set[tuple[int, int]]:
    n = math.ceil(r)
    return {
        (x, z) for x in range(-n, n + 1) for z in range(-n, n + 1)
        if (max(abs(x), abs(z)) <= r if square else x * x + z * z <= (r + 0.45) ** 2)
    }  # fmt: skip


def _rim(disc: set) -> set:
    return {(x, z) for x, z in disc if any((x + a, z + b) not in disc for a, b in SIDES.values())}


ROOFS = {
    "flared": lambda t: (1 - t) ** 1.45,
    "cone": lambda t: 1 - t,
    "bell": lambda t: 0.62 * (1 - t) ** 0.55 + 0.38 * (1 - t) ** 5,
    "stepped": lambda t: 1 - math.floor(t * 4) / 4 - 0.12 * (t * 4 % 1),
    "onion": lambda t: 0.72 + 0.4 * math.sin(math.pi * t / 0.6) if t < 0.6 else 0.72 * (1 - (t - 0.6) / 0.4) ** 1.8,
}


def _roof(cells: Cells, y0: int, r: int, height: int, roof: str, square: bool, shape: str = "flared", lean: int = 0) -> tuple[int, int]:
    """A steep roof with stairs along each step. Returns the y above its tip and how far the tip has moved in x."""
    if shape not in ROOFS and shape != "broken":
        raise ValueError(f"roof_shape must be one of: {', '.join([*ROOFS, 'broken'])}.")
    curve = ROOFS["flared" if shape == "broken" else shape]
    off = [round(lean * (y / height) ** 2) for y in range(height)]
    discs = [{(x + off[y], z) for x, z in _disc(max(0, (r + 1) * curve(y / height)), square)} for y in range(height)]
    for y, disc in enumerate(discs):
        above = discs[y + 1] if y + 1 < height else set()
        below = discs[y - 1] if y else disc
        for x, z in disc - (above & below if y else set()):
            if len(disc) == 1 or (x, z) not in _rim(disc) or (x, z) in above:
                cells[x, y0 + y, z] = roof
            else:
                cells[x, y0 + y, z] = stair(roof, back(side_of(x - off[y], z)))
        for x, z in _rim(above):  # a solid backing behind the stairs, so there are no gaps
            cells.setdefault((x, y0 + y, z), roof)
    if shape == "broken":  # a bite out of one side, ragged at the edge
        for y in range(height // 3, height):
            for x, z in _disc(r + 2, True):
                ragged = (x * 73856093 ^ z * 19349663 ^ y * 83492791) % 7 / 3
                if x + z * 0.4 + ragged > (height - y) / height * r - 0.5:
                    cells.pop((x, y0 + y, z), None)
        cells.pop((0, y0 + height, 0), None)
    return y0 + height, off[-1]


def shift(cells: Cells, dx: int, dy: int, dz: int) -> Cells:
    return {(x + dx, y + dy, z + dz): b for (x, y, z), b in cells.items()}


def roof_window(cells: Cells, x: int, y: int, z: int, side: str, wall: str, roof: str, glass: str, depth: int = 3) -> None:
    """A small gabled window on a roof. x, y, z is the middle of its front at sill height."""
    dx, dz = SIDES[side]
    ax, az = abs(dz), abs(dx)  # along the wall
    for d in range(depth):
        bx, bz = x - dx * d, z - dz * d
        for k in (0, 1):
            cells[bx, y + k, bz] = glass if d == 0 else "air"
            for s in (-1, 1):
                cells[bx + ax * s, y + k, bz + az * s] = wall
        for s in (-1, 1):
            face = ("west" if s > 0 else "east") if ax else ("north" if s > 0 else "south")
            cells[bx + ax * s, y + 2, bz + az * s] = stair(roof, face)
            cells[bx + ax * 2 * s, y + 1, bz + az * 2 * s] = stair(roof, face)
        cells[bx, y + 2, bz] = wall
        cells[bx, y + 3, bz] = slab(roof)


def _doors(text: str, front: bool) -> list[tuple[str, int]]:
    """'south, east@11' -> sides with the floor level of each door."""
    out = [("south", 0)] if front else []
    for part in filter(None, (p.strip() for p in text.split(","))):
        side, _, level = part.partition("@")
        if side not in SIDES or not (level or "0").isdigit():
            raise ValueError(f"Cannot read door '{part}'. Use e.g. 'north, east@11' (side@floor level).")
        out.append((side, int(level or 0)))
    return list(dict.fromkeys(out))


def _merlons(cells: Cells, y: int, rim: set, wall: str) -> None:
    for x, z in rim:
        cells[x, y, z] = wall
        if (x + z) % 2 == 0:
            cells[x, y + 1, z] = slab(wall)


def _window(cells: Cells, x: int, y: int, z: int, side: str, trim: str, glass: str, tall: int = 2) -> None:
    """Glass set one block back under a lintel, with a sill sticking out. x, z is the wall's outer face."""
    dx, dz = SIDES[side]
    for k in range(tall):
        cells[x, y + k, z] = "air"
        cells[x - dx, y + k, z - dz] = glass
    cells[x + dx, y - 1, z + dz] = stair(trim, back(side), top=True)
    cells[x, y + tall, z] = stair(trim, back(side), top=True)


def tower(
    radius: int = 5, height: int = 24, square: bool = False,
    wall: str = STONE,
    trim: str = "polished_andesite", roof: str = "dark_oak_planks", wood: str = "spruce_planks", glass: str = "glass_pane",
    top: str = "roof", roof_height: int = 0, gallery: bool = True, buttresses: bool = True,
    floor_every: int = 6, door: bool = True, flag: str = "", doors: str = "",
    roof_shape: str = "flared", roof_windows: bool = False, roof_lean: int = 0,
) -> Cells:  # fmt: skip
    """A hollow tower. top is 'roof' or 'battlements'; gallery adds an overhanging upper storey; flag is a wool block.
    door is at the front; doors adds more as side@height, e.g. 'east@11, west@11' to meet a wall 11 high. Without any door
    the shaft is solid. roof_shape is flared, cone, bell, stepped, onion or broken."""
    if radius < 3 or height < 8 or floor_every < 4:
        raise ValueError("A tower needs radius >= 3, height >= 8 and floor_every >= 4.")
    c: Cells = {}
    disc = _disc(radius, square)
    rim, inside = _rim(disc), disc - _rim(disc)
    ways = _doors(doors, door)
    if any(h > height - 4 - 4 * gallery for _, h in ways):
        raise ValueError("A door is too high up for this tower's height.")
    for x, z in disc:
        for y in range(height):
            c[x, y, z] = wall if (x, z) in rim else "air"
    for x, z in _rim(_disc(radius + 1, square)):  # a wider foot
        c[x, 0, z] = wall
        c[x, 1, z] = stair(trim, back(side_of(x, z)))
    levels = {h for _, h in ways}
    floors = sorted({y for y in range(0, height - 3, floor_every) if y == 0 or all(abs(y - h) >= 4 or y == h for h in levels)} | levels)
    for y, following in zip(floors, [*floors[1:], None]):
        for x, z in inside:
            c[x, y, z] = wood
        c[0, following - 1 if following else y + 1, 0] = f"java:lantern[hanging={'true' if following else 'false'}]"
    if buttresses:
        for x, z in rim:
            if (x + z) % 3 == 0 and x and z:
                side = side_of(x, z)
                dx, dz = SIDES[side]
                stop = height - (6 if gallery else 3)
                for y in range(2, stop):
                    c[x + dx, y, z + dz] = wall
                c[x + dx, stop, z + dz] = stair(trim, back(side))
    r, y = radius, height
    if gallery:
        r = radius + 1
        for x, z in _rim(_disc(r, square)):
            side = side_of(x, z)
            c[x, height - 5, z] = stair(trim, back(side), top=True)
            for k in range(height - 4, height):
                c[x, k, z] = "java:stripped_spruce_log[axis=y]" if (x + z) % 3 == 0 else wood
            if (x + z) % 3 == 1:
                c[x, height - 3, z] = glass
        for x, z in rim:
            for k in range(height - 4, height):
                c[x, k, z] = "air"
            c[x, height - 5, z] = wood
    free = next((s for s in ("west", "east", "north", "south") if s not in {w for w, _ in ways}), None)
    if free is None:
        raise ValueError("Leave one side without a door: the ladder needs it.")
    for side, (dx, dz) in SIDES.items():
        for y0 in floors:
            if side == free and ways:
                continue  # the ladder stands there
            if y0 + 4 < height - (5 if gallery else 1) and not any(side == s and -4 < y0 - h < 5 for s, h in ways):
                _window(c, dx * radius, y0 + 2, dz * radius, side, trim, glass)
    if ways:
        lx, lz = SIDES[free]
        for k in range(1, floors[-1] + 1):
            c[lx * (radius - 1), k, lz * (radius - 1)] = f"java:ladder[facing={back(free)}]"
    else:
        for x, z in inside:
            for k in range(0, height - (4 if gallery else 0)):
                c[x, k, z] = "cobblestone"
        for k in range(1, height):
            c.pop((0, k, 0), None) if gallery and k >= height - 4 else None
    for side, h in ways:
        dx, dz = SIDES[side]
        for d in (radius - 1, radius, radius + 1, radius + 2):
            for k in (1, 2):
                c[dx * d, h + k, dz * d] = "air"
        c[dx * radius, h, dz * radius] = wall
        if h == 0:
            c[dx * (radius + 1), 0, dz * (radius + 1)] = wall
        elif c.get((dx * (radius + 1), h, dz * (radius + 1)), "air") != "air":
            c.pop((dx * (radius + 1), h, dz * (radius + 1)))
        c[dx * radius, h + 3, dz * radius] = stair(trim, back(side), top=True)
    if top == "roof":
        tall = roof_height or round(r * 2.4)
        tip, mid = _roof(c, y, r + 1, tall, roof, square, roof_shape, roof_lean)
        if roof_windows and r >= 4:
            up = max(1, tall // 6)
            reach = max(z for x, k, z in c if k == y + up and x == 0)
            for side, (dx, dz) in SIDES.items():
                roof_window(c, dx * reach, y + up, dz * reach, side, wood, roof, glass)
    elif top == "battlements":
        for x, z in _disc(r, square):
            c[x, y, z] = wall
        for x, z in _rim(_disc(r + 1, square)):
            c[x, y, z] = stair(trim, back(side_of(x, z)), top=True)
        _merlons(c, y + 1, _rim(_disc(r + 1, square)), wall)
        if ways:  # the ladder goes on to the roof
            for k in range(floors[-1] + 1, y + 1):
                c[lx * (radius - 1), k, lz * (radius - 1)] = f"java:ladder[facing={back(free)}]"
                c[lx * radius, k, lz * radius] = wall
        tip, mid = y + 1, 0
    else:
        raise ValueError("top must be 'roof' or 'battlements'.")
    if flag and roof_shape != "broken":
        for k in range(5):
            c[mid, tip + k, 0] = "java:spruce_fence"
        for x, k in ((1, 4), (2, 4), (3, 4), (1, 3), (2, 3)):
            c[mid + x, tip + k, 0] = flag
    return c


def wall(
    length: int = 30, height: int = 10, thickness: int = 3, spacing: int = 6,
    wall: str = STONE,
    trim: str = "polished_andesite", windows: bool = True, lanterns: bool = True, battlements: bool = True,
) -> Cells:  # fmt: skip
    """A thick wall along x with buttresses, recessed bays, slits and an overhanging parapet on its front."""
    if length < 3 or height < 5 or thickness < 2 or spacing < 3:
        raise ValueError("A wall needs length >= 3, height >= 5, thickness >= 2 and spacing >= 3.")
    c: Cells = {}
    x0 = -(length // 2)
    front, rear = thickness // 2, thickness // 2 - thickness + 1
    for i in range(length):
        x, step = x0 + i, i % spacing
        post = step == 0 or i == length - 1
        for y in range(height):
            for z in range(rear, front + 1):
                c[x, y, z] = wall
        if post:
            for y in range(height - 2):
                c[x, y, front + 1] = wall
            c[x, 0, front + 2] = wall
            c[x, 1, front + 2] = stair(trim, "north")
        else:
            c[x, 0, front + 1] = stair(trim, "north")
            if windows and step == spacing // 2 and height >= 7:
                for y in (height // 2 - 1, height // 2):
                    for z in range(rear, front + 1):
                        c[x, y, z] = "air"
                    c[x, y, front - 1] = "java:iron_bars[east=true,west=true]"
        if battlements:
            c[x, height - 2, front + 1] = stair(trim, "north", top=True)
            c[x, height - 1, front + 1] = wall
            c[x, height, front + 1] = wall
            if i % 4 < 2:
                c[x, height + 1, front + 1] = wall
            elif lanterns and post:
                c[x, height + 1, front + 1] = "java:lantern"
    return c


def hall(
    width: int = 13, depth: int = 19, height: int = 7, base: str = "70%stone_bricks, 30%andesite",
    wall: str = "white_terracotta", frame: str = "dark_oak_log", roof: str = "dark_oak_planks",
    floor: str = "spruce_planks", glass: str = "glass_pane", door: bool = True, chimney: bool = True,
) -> Cells:  # fmt: skip
    """A timber-framed building with a stone foot, shuttered windows and a steep overhanging roof. Its door is in the front gable."""
    if width < 7 or depth < 7 or height < 5 or not width % 2 or not depth % 2:
        raise ValueError("A hall needs an odd width and depth of at least 7, and height >= 5.")
    c: Cells = {}
    w, d = width // 2, depth // 2
    wood = frame.removesuffix("_log")
    post = f"java:{frame}[axis=y]" if frame.endswith("_log") else frame
    for x in range(-w, w + 1):
        for z in range(-d, d + 1):
            c[x, 0, z] = floor
            for y in range(1, height):
                if abs(x) < w and abs(z) < d:
                    c[x, y, z] = "air"
                    continue
                run = z + d if abs(x) == w else x + w
                corner = abs(x) == w and abs(z) == d
                axis = "z" if abs(x) == w else "x"
                if corner or run % 4 == 0 and y > 2:
                    c[x, y, z] = post
                elif y <= 2:
                    c[x, y, z] = base
                elif y == height - 1:
                    c[x, y, z] = f"java:{frame}[axis={axis}]" if frame.endswith("_log") else frame
                else:
                    c[x, y, z] = wall
                if run % 4 == 2 and 3 <= y < height - 1 and not corner:
                    c[x, y, z] = glass
                    side = side_of(x if abs(x) == w else 0, z if abs(z) == d else 0)
                    dx, dz = SIDES[side]
                    if y == 3:
                        c[x + dx, 2, z + dz] = f"java:{wood}_trapdoor[facing={side},half=top,open=false]"
    for y in range(w + 2):  # the roof climbs one block per step inwards
        x = w + 1 - y
        for z in range(-d - 1, d + 2):
            for sx, face in ((-x, "east"), (x, "west")):
                c[sx, height - 1 + y, z] = stair(roof, face) if x else roof
                if y and x < w:
                    c.setdefault((sx + (1 if sx < 0 else -1 if sx > 0 else 0), height - 1 + y, z), roof)
            if abs(z) == d:
                for gx in range(-x + 1, x):
                    if abs(gx) < w + 1:
                        c[gx, height - 1 + y, z] = post if gx == 0 else wall
    for z in (-d, d):
        c[0, height + 1, z] = glass
    for z in range(-d + 3, d - 1, 5):
        c[0, height - 1, z] = "java:lantern[hanging=true]"
        for x in range(-w + 1, w):
            c[x, height, z] = f"java:{frame}[axis=x]" if frame.endswith("_log") else frame
    if door:
        for half, y in (("lower", 1), ("upper", 2)):
            c[0, y, d] = f"java:{wood}_door[facing=north,half={half}]"
        c[0, 3, d] = post
        c[0, 0, d + 1] = stair(base, "north")
        for x in (-1, 1):
            c.pop((x, 2, d + 1), None)
            c[x, 1, d], c[x, 2, d] = base, base
            c[x, 3, d + 1] = "java:lantern[hanging=true]"
            c[x, 4, d + 1] = slab(roof, top=True)
        c.pop((0, 2, d + 1), None)
    if chimney:
        for y in range(height + w + 3):
            c[-w - 1, y, -d + 3] = base
        c[-w - 1, height + w + 3, -d + 3] = "java:campfire"
    return c


def tree(height: int = 7, log: str = "oak_log", leaves: str = "oak_leaves", shape: str = "round", seed: int = 1) -> Cells:
    """A tree with an uneven crown and spreading roots. shape is 'round' or 'conifer'."""
    import random

    rnd, c = random.Random(seed), {}
    if shape == "conifer":
        for y in range(2, height + 2):
            r = (height + 2 - y) * 0.36 + (0.9 if y % 2 else -0.2)
            for x in range(-5, 6):
                for z in range(-5, 6):
                    if x * x + z * z <= r * r + rnd.uniform(-0.6, 0.3):
                        c[x, y, z] = f"java:{leaves}[persistent=true]"
        c[0, height + 1, 0] = f"java:{leaves}[persistent=true]"
    elif shape != "round":
        raise ValueError("shape must be 'round' or 'conifer'.")
    blobs = [] if shape == "conifer" else [(0, height, 0, 2.6)] + [
        (rnd.randint(-2, 2), height - rnd.randint(1, 2), rnd.randint(-2, 2), rnd.uniform(1.7, 2.4)) for _ in range(4)
    ]
    for bx, by, bz, r in blobs:
        for x in range(-5, 6):
            for y in range(-3, 4):
                for z in range(-5, 6):
                    if x * x + (y * 1.3) ** 2 + z * z <= r * r + rnd.uniform(-0.8, 0.4):
                        c[bx + x, by + y, bz + z] = f"java:{leaves}[persistent=true]"
    for y in range(height + 1):
        c[0, y, 0] = f"java:{log}[axis=y]"
    for dx, dz in SIDES.values():
        if rnd.random() < 0.6:
            c[dx, 0, dz] = f"java:{log}[axis=y]"
    return c


PARTS: dict[str, Callable[..., Cells]] = {"tower": tower, "wall": wall, "hall": hall, "tree": tree}
GROUNDED: set[str] = set()  # parts that ask how high the ground is, through a `ground` argument
Ground = Callable[[int, int], int]


def _settings(f) -> dict:
    return {k: v for k, v in inspect.signature(f).parameters.items() if k != "ground"}


def describe() -> dict:
    return {
        k: {"about": " ".join((f.__doc__ or "").split()), "params": {p.name: p.default for p in _settings(f).values()}}
        for k, f in PARTS.items()
    }


def generate(kind: str, params: dict, ground: Ground = lambda x, z: 0) -> Cells:
    """ground(x, z) is the first free height there, counted from the part's own origin."""
    if kind not in PARTS:
        raise ValueError(f"No part called '{kind}'. There are: {', '.join(PARTS)}.")
    known = _settings(PARTS[kind])
    for key, value in params.items():
        if key not in known:
            raise ValueError(f"{kind} has no setting '{key}'. It has: {', '.join(known)}.")
        want = type(known[key].default)
        if type(value) is not want:
            raise ValueError(f"{kind}.{key} must be {want.__name__}, not {value!r}.")
        if want is int and not -256 <= value <= 256 or want is int and value < 0 and known[key].default >= 0 and key != "roof_lean":
            raise ValueError(f"{kind}.{key} must be between 0 and 256.")
    return PARTS[kind](**params, **({"ground": ground} if kind in GROUNDED else {}))


from amulet_mcp.geometry import builds  # noqa: E402,F401  registers the larger parts
