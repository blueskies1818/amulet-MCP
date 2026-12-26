"""Banners with patterns, signs with text and armour stands, written the way each edition stores them."""

from __future__ import annotations

import json
from typing import Optional

from amulet_nbt import ByteTag, CompoundTag, FloatTag, IntTag, ListTag, ShortTag, StringTag

from amulet_mcp.geometry import solids

DYES = [
    "white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
    "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black",
]  # fmt: skip
INK = [
    0xF0F0F0, 0xF9801D, 0xC74EBD, 0x3AB3DA, 0xFED83D, 0x80C71F, 0xF38BAA, 0x474F52,
    0x9D9D97, 0x169C9C, 0x8932B8, 0x3C44AA, 0x835432, 0x5E7C16, 0xB02E26, 0x000000,
]  # fmt: skip
PATTERNS = {
    "square_bottom_left": "bl", "square_bottom_right": "br", "square_top_left": "tl", "square_top_right": "tr",
    "stripe_bottom": "bs", "stripe_top": "ts", "stripe_left": "ls", "stripe_right": "rs", "stripe_center": "cs", "stripe_middle": "ms",
    "stripe_downright": "drs", "stripe_downleft": "dls", "small_stripes": "ss", "cross": "cr", "straight_cross": "sc",
    "triangle_bottom": "bt", "triangle_top": "tt", "triangles_bottom": "bts", "triangles_top": "tts",
    "diagonal_left": "ld", "diagonal_up_right": "rud", "diagonal_up_left": "lud", "diagonal_right": "rd",
    "circle": "mc", "rhombus": "mr", "half_vertical": "vh", "half_horizontal": "hh", "half_vertical_right": "vhr",
    "half_horizontal_bottom": "hhb", "border": "bo", "curly_border": "cbo", "gradient": "gra", "gradient_up": "gru", "bricks": "bri",
    "creeper": "cre", "skull": "sku", "flower": "flo", "mojang": "moj", "globe": "glb", "piglin": "pig",
}  # fmt: skip
TURN = {"south": 0, "west": 4, "north": 8, "east": 12}
BEHIND = {"south": (0, 0, -1), "north": (0, 0, 1), "west": (1, 0, 0), "east": (-1, 0, 0)}
ARMOUR = ["helmet", "chestplate", "leggings", "boots"]
NEW_COMPONENTS = (3837, 4325)  # Java data versions: 1.20.5 renamed banner data, 1.21.5 made text and gear plain data


def _dye(name: str) -> str:
    name = name.strip().lower().replace(" ", "_").replace("grey", "gray")
    if name not in DYES:
        raise ValueError(f"No dye '{name}'. There are: {', '.join(DYES)}.")
    return name


def _java_version(world) -> int:
    v = world.wrapper.version
    return v if isinstance(v, int) else v[0]


def _hold(world, dimension: str, pos, facing: str, standing: bool, hanging: bool = False) -> Optional[str]:
    """A warning when nothing is there to hold the block up."""
    x, y, z = pos
    dx, dy, dz = (0, 1, 0) if hanging and standing else (0, -1, 0) if standing else BEHIND[facing]
    try:
        block = world._block_at(dimension, (x + dx, y + dy, z + dz))[0].get_block((x + dx) & 15, y + dy, (z + dz) & 15)
    except ValueError:
        return None
    if world.joins.java(block)[0] in solids.AIR:
        return f"There is only air {'above' if dy > 0 else 'below' if dy < 0 else 'behind'} it, so it will drop off in the game."
    return None


def _place(world, dimension: str, pos, text: str, fill) -> None:
    world.set_blocks(dimension, [{"x": pos[0], "y": pos[1], "z": pos[2], "block": text}], False)
    chunk, block, be = world._block_at(dimension, pos)
    if be is None:
        raise ValueError("This world's version cannot hold that.")
    fill(be.nbt.compound)
    world._put_block_entity(chunk, pos, block, be)


def banner(world, dimension: str, pos, colour: str, patterns: list[str], facing: str, standing: bool) -> dict:
    """patterns are 'dye pattern', laid on in order."""
    colour, layers = _dye(colour), []
    for p in patterns:
        dye, _, name = p.strip().partition(" ")
        name = name.strip().lower().replace(" ", "_")
        if name not in PATTERNS:
            raise ValueError(f"Cannot read the pattern '{p}'. Write 'dye pattern', e.g. 'yellow cross'. Patterns: {', '.join(PATTERNS)}.")
        layers.append((_dye(dye), name))
    block = f"java:{colour}_banner[rotation={TURN[facing]}]" if standing else f"java:{colour}_wall_banner[facing={facing}]"

    def fill(nbt) -> None:
        if world.platform == "bedrock":
            nbt["Patterns"] = ListTag([CompoundTag({"Pattern": StringTag(PATTERNS[n]), "Color": IntTag(15 - DYES.index(d))}) for d, n in layers])
        elif _java_version(world) >= NEW_COMPONENTS[0]:
            nbt["patterns"] = ListTag([CompoundTag({"pattern": StringTag(f"minecraft:{n}"), "color": StringTag(d)}) for d, n in layers])
        else:
            nbt["Patterns"] = ListTag([CompoundTag({"Pattern": StringTag(PATTERNS[n]), "Color": IntTag(DYES.index(d))}) for d, n in layers])

    def run():
        _place(world, dimension, pos, block, fill)
        warn = _hold(world, dimension, pos, facing, standing)
        note = "More than 6 patterns: the game shows them, but a survival loom stops at 6." if len(layers) > 6 else None
        return {"placed": f"{colour} banner", "patterns": len(layers), **({"warning": warn} if warn else {}), **({"note": note} if note else {})}

    return world._edit(run)


def sign(world, dimension: str, pos, front: str, back: str, wood: str, kind: str, facing: str, colour: str, glowing: bool) -> dict:
    colour = _dye(colour)
    name = {"wall": "wall_sign", "standing": "sign", "hanging": "hanging_sign", "wall_hanging": "wall_hanging_sign"}[kind]
    turned = f"rotation={TURN[facing]}" if kind in ("standing", "hanging") else f"facing={facing}"
    sides = []
    for text in (front, back):
        lines = text.replace("\\n", "\n").split("\n")
        if len(lines) > 4:
            raise ValueError("A sign has 4 lines a side.")
        sides.append(lines)
    limit = 10 if "hanging" in kind else 15

    def fill(nbt) -> None:
        if world.platform == "bedrock":
            ink = 0xFF000000 | INK[DYES.index(colour)]
            for key, lines in zip(("FrontText", "BackText"), sides):
                side = nbt.setdefault(key, CompoundTag())
                side.update({
                    "Text": StringTag("\n".join(lines)), "SignTextColor": IntTag(ink - (1 << 32)), "IgnoreLighting": ByteTag(int(glowing)),
                    "PersistFormatting": ByteTag(1), "TextOwner": StringTag(""),
                })  # fmt: skip
            return
        plain = _java_version(world) >= NEW_COMPONENTS[1]
        write = (lambda t: StringTag(t)) if plain else (lambda t: StringTag(json.dumps({"text": t}, ensure_ascii=False)))
        if "front_text" not in nbt and "Text1" in nbt:  # before 1.20 signs had one side
            nbt.update({f"Text{i + 1}": write(t) for i, t in enumerate((sides[0] + [""] * 4)[:4])})
            nbt.update({"Color": StringTag(colour), "GlowingText": ByteTag(int(glowing))})
            return
        for key, lines in zip(("front_text", "back_text"), sides):
            nbt[key] = CompoundTag({
                "messages": ListTag([write(t) for t in (lines + [""] * 4)[:4]]),
                "color": StringTag(colour), "has_glowing_text": ByteTag(int(glowing)),
            })  # fmt: skip

    def run():
        _place(world, dimension, pos, f"java:{wood}_{name}[{turned}]", fill)
        out = {"placed": f"{wood} {name}", "text": sides[0]}
        warn = _hold(world, dimension, pos, facing, kind in ("standing", "hanging"), "hanging" in kind)
        if warn and kind != "wall_hanging":
            out["warning"] = warn
        long = [t for lines in sides for t in lines if len(t) > limit]
        if long:
            out["note"] = f"These lines may be too long to fit: {long}"
        return out

    return world._edit(run)


def armour_stand(world, dimension: str, pos, gear: dict, facing: str, arms: bool, name: Optional[str]) -> dict:
    """gear maps helmet, chestplate, leggings, boots, mainhand and offhand to an item id or an item description."""
    slots = [*ARMOUR, "mainhand", "offhand"]
    unknown = set(gear) - set(slots)
    if unknown:
        raise ValueError(f"Unknown place {sorted(unknown)} for armour. Use {', '.join(slots)}.")
    build = world._item_builder()
    items = {k: build({"id": v} if isinstance(v, str) else dict(v)) for k, v in gear.items() if v}
    yaw = {"south": 0.0, "west": 90.0, "north": 180.0, "east": -90.0}[facing]
    tag = CompoundTag({"Rotation": ListTag([FloatTag(yaw), FloatTag(0)])})
    if world.platform == "bedrock":
        none = lambda: CompoundTag({"Name": StringTag(""), "Count": ByteTag(0), "Damage": ShortTag(0), "WasPickedUp": ByteTag(0)})
        tag["Armor"] = ListTag([items.get(k) or none() for k in ARMOUR])
        tag["Mainhand"] = ListTag([items.get("mainhand") or none()])
        tag["Offhand"] = ListTag([items.get("offhand") or none()])
        if name:
            tag.update({"CustomName": StringTag(name), "CustomNameVisible": ByteTag(1)})
    else:
        tag["ShowArms"] = ByteTag(int(arms or bool({"mainhand", "offhand"} & set(items))))
        plain = _java_version(world) >= NEW_COMPONENTS[1]
        if plain:
            where = dict(zip(slots, ("head", "chest", "legs", "feet", "mainhand", "offhand")))
            tag["equipment"] = CompoundTag({where[k]: v for k, v in items.items()})
        else:
            tag["ArmorItems"] = ListTag([items.get(k) or CompoundTag() for k in reversed(ARMOUR)])
            tag["HandItems"] = ListTag([items.get(k) or CompoundTag() for k in ("mainhand", "offhand")])
        if name:
            tag.update({"CustomName": StringTag(name if plain else json.dumps({"text": name})), "CustomNameVisible": ByteTag(1)})
    x, y, z = pos
    middle = [v + 0.5 if isinstance(v, int) else v for v in (x, z)]
    done = world.spawn(dimension, "armor_stand", [middle[0], y, middle[1]], tag.to_snbt())
    return {**done, "wearing": sorted(items)}
