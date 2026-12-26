"""Starting health for Bedrock mobs.

A mob saved without a health value does not get its proper one when the game loads it: horses load dead
and iron golems load with 20 of 100. A pair means the game picks a random maximum in that range.
"""

from __future__ import annotations

import random

from amulet_nbt import ByteTag, CompoundTag, FloatTag, ListTag, StringTag

HEALTH = {
    "allay": 20, "armadillo": 12, "armor_stand": 6, "axolotl": 14, "bat": 6, "bee": 10, "blaze": 20, "bogged": 16,
    "breeze": 30, "camel": 32, "cat": 10, "cave_spider": 12, "chicken": 4, "cod": 3, "cow": 10, "creaking": 1,
    "creeper": 20, "dolphin": 10, "donkey": (15, 30), "drowned": 20, "elder_guardian": 80, "enderman": 40,
    "endermite": 8, "evocation_illager": 24, "fox": 20, "frog": 10, "ghast": 10, "glow_squid": 10, "goat": 10,
    "guardian": 30, "hoglin": 40, "horse": (15, 30), "husk": 20, "iron_golem": 100, "llama": (15, 30),
    "mooshroom": 10, "mule": (15, 30), "ocelot": 10, "panda": 20, "parrot": 6, "phantom": 20, "pig": 10,
    "piglin": 16, "piglin_brute": 50, "pillager": 24, "polar_bear": 30, "pufferfish": 3, "rabbit": 3,
    "ravager": 100, "salmon": 3, "sheep": 8, "shulker": 30, "silverfish": 8, "skeleton": 20, "skeleton_horse": 15,
    "sniffer": 14, "snow_golem": 4, "spider": 16, "squid": 10, "stray": 20, "strider": 20, "tadpole": 6,
    "trader_llama": (15, 30), "tropicalfish": 3, "turtle": 30, "vex": 14, "villager_v2": 20, "vindicator": 24,
    "wandering_trader": 20, "warden": 500, "witch": 26, "wither_skeleton": 20, "wolf": 8, "zoglin": 40, "zombie": 20,
    "zombie_horse": 15, "zombie_pigman": 20, "zombie_villager_v2": 20,
}  # fmt: skip


def attribute(name: str, value: float, top: float) -> CompoundTag:
    return CompoundTag({
        "Name": StringTag(f"minecraft:{name}"), "Base": FloatTag(value), "Current": FloatTag(value),
        "DefaultMax": FloatTag(top), "DefaultMin": FloatTag(0), "Max": FloatTag(top), "Min": FloatTag(0),
    })  # fmt: skip


def complete(base: str, tag: CompoundTag) -> bool:
    """Fill in what the game would have set when spawning. False if the mob's health is not known."""
    tag.setdefault("Persistent", ByteTag(1))
    have = {a["Name"].py_str for a in tag.get("Attributes", [])}
    if "minecraft:health" in have:
        return True
    health = HEALTH.get(base)
    if health is None:
        return False
    if isinstance(health, tuple):
        health = random.randint(*health)
    tag["Attributes"] = ListTag([*tag.get("Attributes", []), attribute("health", health, health)])
    return True
