"""What a block is like to walk through, stand on, join to or see by. Everything is keyed by Java names."""

from __future__ import annotations

import re
from functools import lru_cache

import numpy as np

from amulet_mcp.pictures import render

SIDES = {"north": (0, 0, -1), "east": (1, 0, 0), "south": (0, 0, 1), "west": (-1, 0, 0)}
AIR = {"air", "cave_air", "void_air"}
CLIMB = {"ladder", "vine", "scaffolding", "weeping_vines", "twisting_vines", "cave_vines", "weeping_vines_plant", "twisting_vines_plant", "cave_vines_plant"}
# No collision: a player walks straight through these.
OPEN = re.compile(
    r"torch$|_sign$|banner$|button$|pressure_plate$|rail$|sapling$|tulip$|_carpet$|carpet$|orchid|allium|bluet|daisy|cornflower|"
    r"dandelion|poppy|lily_of|wither_rose|sunflower|lilac|rose_bush|peony|torchflower|fern$|grass$|bush$|roots$|sprouts$|"
    r"^(brown|red|crimson|warped)_(mushroom|fungus)$|wheat|carrots|potatoes|beetroots|stem$|sugar_cane|kelp|seagrass|"
    r"tripwire|redstone_wire|lever|cobweb|fire$|structure_void|light$|leaf_litter|wildflowers|petals|glow_lichen|coral$|coral_fan$|"
    r"coral_wall_fan$|nether_portal|end_portal$|pitcher|hanging_moss|resin_clump|sculk_vein|repeater|comparator"
)
NOT_OPEN = re.compile(r"grass_block|mushroom_stem|dead_bush_block")
# Collides, but does not fill its cell.
PART = re.compile(
    r"slab$|stairs$|fence$|fence_gate$|_wall$|pane$|bars$|door$|chest$|_bed$|lantern$|chain$|candle|cake$|anvil$|table$|"
    r"brewing_stand|cauldron|hopper|campfire|pot$|potted|head$|skull$|bell$|grindstone|stonecutter|lectern|rod$|conduit|egg$|"
    r"sea_pickle|bamboo$|cactus|cocoa|daylight|dirt_path|farmland|snow$|composter|dripstone|cluster$|bud$|dripleaf|chorus|shelf$|armor|statue|spawn"
)
NOT_PART = re.compile(r"crafting_table|cartography_table|fletching_table|smithing_table|jack_o_lantern|sea_lantern|bookshelf|snow_block")
# Full blocks that fences, panes and walls refuse to join.
SHY = re.compile(r"leaves$|shulker_box$|^barrier$|pumpkin$|^melon$|jack_o_lantern")
CLEAR = re.compile(r"glass|leaves$|^ice$|slime_block|honey_block|barrier")
LIGHT = [
    (r"sea_lantern|glowstone|jack_o_lantern|shroomlight|froglight|beacon|^lava|^fire$|end_gateway|end_portal$|conduit|lava_cauldron", 15),
    (r"soul_(lantern|torch|wall_torch|campfire|fire)", 10), (r"redstone.*torch", 7), (r"lantern$|campfire", 15), (r"torch$|end_rod", 14),
    (r"crying_obsidian", 10), (r"enchanting_table|ender_chest|glow_lichen", 7), (r"magma_block", 3),
]  # fmt: skip


@lru_cache(maxsize=None)
def full_sides(name: str, props: tuple = ()) -> frozenset:
    """Horizontal sides whose face fills the whole cell, which is what fences, panes and walls join to."""
    p = dict(props)
    every = frozenset(SIDES)
    if name in AIR or name in CLIMB or name in ("water", "lava") or p.get("waterlogged") == "true" and OPEN.search(name):
        return frozenset()
    if name.endswith("_slab"):
        return every if p.get("type") == "double" else frozenset()
    if name.endswith("_stairs"):
        return frozenset({p.get("facing", "north")})
    faces = render.assets().faces(name, p) if render.assets().zip else []
    if faces and not any("guess" in f for f in faces):
        found = set()
        for f in faces:
            pts = f["pts"]
            whole = np.ptp(np.vstack([pts, pts[1] + pts[2] - pts[0]]), axis=0)
            for side, d in SIDES.items():
                if f["cull"] == d and sorted(np.rint(whole * 16).astype(int)) == [0, 16, 16]:
                    found.add(side)
        return frozenset(found)
    partial = OPEN.search(name) and not NOT_OPEN.search(name) or PART.search(name) and not NOT_PART.search(name)
    return frozenset() if partial else every


def joins(name: str, props: tuple = ()) -> frozenset:
    return frozenset() if SHY.search(name) else full_sides(name, props)


@lru_cache(maxsize=None)
def body(name: str, props: tuple = ()) -> tuple[bool, float, str]:
    """(can a body pass, height of the top to stand on, kind). kind is '', climb, water, lava, door, locked or low."""
    p = dict(props)
    if name in AIR:
        return True, 0, ""
    if name in ("water", "bubble_column"):
        return True, 0, "water"
    if name == "lava":
        return True, 0, "lava"
    if name in CLIMB:
        return True, 0, "climb"
    if name.endswith("trapdoor"):
        if p.get("open") == "true":
            return True, 0, ""
        return (False, 1, "") if p.get("half") == "top" else (True, 0.2, "low")
    if name.endswith("_door"):
        return (True, 0, "door") if p.get("open") == "true" or name != "iron_door" else (False, 9, "locked")
    if name.endswith("fence_gate"):
        return True, 0, "door"
    if name.endswith("_slab"):
        return (True, 0.5, "low") if p.get("type", "bottom") == "bottom" else (False, 1, "")
    if name == "snow":
        return (True, 0, "") if int(p.get("layers", 1)) < 5 else (True, 0.5, "low")
    if OPEN.search(name) and not NOT_OPEN.search(name):
        return True, 0, ""
    if name.endswith(("fence", "_wall")):
        return False, 1.5, ""
    if name.endswith("_bed"):
        return True, 0.5, "low"
    return False, 1, ""


@lru_cache(maxsize=None)
def glow(name: str, props: tuple = ()) -> int:
    p = dict(props)
    if p.get("lit") == "false":
        return 0
    if name.endswith("candle") or name.endswith("candle_cake"):
        return 3 * int(p.get("candles", 1)) if p.get("lit") == "true" else 0
    if name == "redstone_lamp" or name.endswith("copper_bulb"):
        return 15 if p.get("lit") == "true" else 0
    if name in ("furnace", "smoker", "blast_furnace"):
        return 13 if p.get("lit") == "true" else 0
    return next((level for pattern, level in LIGHT if re.search(pattern, name)), 0)


@lru_cache(maxsize=None)
def opaque(name: str, props: tuple = ()) -> bool:
    return len(full_sides(name, props)) == 4 and not CLEAR.search(name)
