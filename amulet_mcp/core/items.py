"""Convert between simple item dicts and the item NBT of each Minecraft edition.

Item dict: {"id", "count", "slot", "name", "lore", "enchantments", "damage", "nbt"}.
"nbt" is SNBT merged into the Bedrock/old-Java `tag`, or into the 1.20.5+ `components`.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Optional

from amulet_nbt import (
    ByteTag,
    CompoundTag,
    IntTag,
    ListTag,
    ShortTag,
    StringTag,
    from_snbt,
)

JAVA_COMPONENTS = 3837  # 1.20.5: `tag` became `components`
JAVA_TEXT_NBT = 4325  # 1.21.5: text components are NBT, enchantments are flat
JAVA_FLATTENING = 1451  # 1.13: enchantments are named
BEDROCK_BLOCK_VERSION = 18168865  # 1.21.60, as written by the game itself
MAX_STACK = 64

BEDROCK_ENCHANTS = {
    name: i
    for i, name in enumerate(
        "protection fire_protection feather_falling blast_protection "
        "projectile_protection thorns respiration depth_strider aqua_affinity "
        "sharpness smite bane_of_arthropods knockback fire_aspect looting "
        "efficiency silk_touch unbreaking fortune power punch flame infinity "
        "luck_of_the_sea lure frost_walker mending binding_curse vanishing_curse "
        "impaling riptide loyalty channeling multishot piercing quick_charge "
        "soul_speed swift_sneak wind_burst density breach".split()
    )
}
BEDROCK_ENCHANT_NAMES = {v: k for k, v in BEDROCK_ENCHANTS.items()}
ENCHANT_ALIASES = {
    "binding": "binding_curse",
    "vanishing": "vanishing_curse",
    "curse_of_binding": "binding_curse",
    "curse_of_vanishing": "vanishing_curse",
}


def namespaced(name: str) -> str:
    name = name.strip().lower()
    if not name:
        raise ValueError("An item or entity id cannot be empty.")
    return name if ":" in name else f"minecraft:{name}"


def _enchants(spec: Any) -> dict[str, int]:
    out = {}
    for key, level in (spec or {}).items():
        key = str(key).lower().removeprefix("minecraft:")
        out[ENCHANT_ALIASES.get(key, key)] = int(level)
    return out


def _merge(dst: CompoundTag, src: CompoundTag) -> None:
    for key, value in src.items():
        if isinstance(value, CompoundTag) and isinstance(dst.get(key), CompoundTag):
            _merge(dst[key], value)
        else:
            dst[key] = value


def _custom_nbt(spec: dict) -> Optional[CompoundTag]:
    if not spec.get("nbt"):
        return None
    tag = from_snbt(spec["nbt"])
    if not isinstance(tag, CompoundTag):
        raise ValueError("Item nbt must be an SNBT compound, e.g. '{Unbreakable:1b}'.")
    return tag


def make_item(
    spec: dict,
    platform: str,
    version: Any,
    block_states: Callable[[str], Optional[CompoundTag]] = lambda _: None,
) -> CompoundTag:
    """Build item NBT without a Slot tag."""
    item_id = namespaced(spec["id"])
    count = int(spec.get("count", 1))
    if not 1 <= count <= MAX_STACK:
        raise ValueError(f"{item_id}: count must be 1-{MAX_STACK} per slot, got {count}.")
    enchants = _enchants(spec.get("enchantments"))
    name, lore = spec.get("name"), list(spec.get("lore") or [])
    damage = int(spec.get("damage") or 0)
    custom = _custom_nbt(spec)

    if platform == "bedrock":
        item = CompoundTag(
            {
                "Name": StringTag(item_id),
                "Count": ByteTag(count),
                "Damage": ShortTag(0),
                "WasPickedUp": ByteTag(0),
            }
        )
        states = block_states(item_id)
        if states is not None:
            item["Block"] = CompoundTag(
                {
                    "name": StringTag(item_id),
                    "states": states,
                    "version": IntTag(BEDROCK_BLOCK_VERSION),
                }
            )
        tag = CompoundTag()
        if damage:
            tag["Damage"] = IntTag(damage)
        if enchants:
            entries = []
            for key, level in enchants.items():
                if key.isdigit():
                    num = int(key)
                elif key in BEDROCK_ENCHANTS:
                    num = BEDROCK_ENCHANTS[key]
                else:
                    raise ValueError(
                        f"Unknown enchantment '{key}'. Known: {', '.join(BEDROCK_ENCHANTS)}."
                    )
                entries.append(
                    CompoundTag({"id": ShortTag(num), "lvl": ShortTag(level)})
                )
            tag["ench"] = ListTag(entries)
        if name or lore:
            display = tag["display"] = CompoundTag()
            if name:
                display["Name"] = StringTag(name)
            if lore:
                display["Lore"] = ListTag([StringTag(line) for line in lore])
        if custom:
            _merge(tag, custom)
        if len(tag):
            item["tag"] = tag
        return item

    book = item_id == "minecraft:enchanted_book"
    if version >= JAVA_COMPONENTS:
        item = CompoundTag({"id": StringTag(item_id), "count": IntTag(count)})

        def text(value: str):
            if version >= JAVA_TEXT_NBT:
                return CompoundTag({"text": StringTag(value), "italic": ByteTag(0)})
            return StringTag(json.dumps({"text": value, "italic": False}))

        comp = CompoundTag()
        if damage:
            comp["minecraft:damage"] = IntTag(damage)
        if enchants:
            levels = CompoundTag(
                {namespaced(key): IntTag(level) for key, level in enchants.items()}
            )
            if version < JAVA_TEXT_NBT:
                levels = CompoundTag({"levels": levels})
            key = "stored_enchantments" if book else "enchantments"
            comp[f"minecraft:{key}"] = levels
        if name:
            comp["minecraft:custom_name"] = text(name)
        if lore:
            comp["minecraft:lore"] = ListTag([text(line) for line in lore])
        if custom:
            _merge(comp, custom)
        if len(comp):
            item["components"] = comp
        return item

    item = CompoundTag({"id": StringTag(item_id), "Count": ByteTag(count)})
    tag = CompoundTag()
    if damage:
        tag["Damage"] = IntTag(damage)
    if enchants:
        if version < JAVA_FLATTENING:
            raise ValueError("Enchantments by name need a Java 1.13+ world; use nbt instead.")
        tag["StoredEnchantments" if book else "Enchantments"] = ListTag(
            [
                CompoundTag({"id": StringTag(namespaced(k)), "lvl": ShortTag(v)})
                for k, v in enchants.items()
            ]
        )
    if name or lore:
        display = tag["display"] = CompoundTag()
        as_json = lambda s: StringTag(json.dumps({"text": s, "italic": False}))
        if name:
            display["Name"] = as_json(name)
        if lore:
            display["Lore"] = ListTag([as_json(line) for line in lore])
    if custom:
        _merge(tag, custom)
    if len(tag):
        item["tag"] = tag
    return item


def is_empty(item: Any) -> bool:
    if not isinstance(item, CompoundTag):
        return True
    name = item.get("Name", item.get("id"))
    if name is None or str(getattr(name, "py_str", name)) in ("", "minecraft:air"):
        return True
    count = item.get("Count", item.get("count"))
    return count is not None and count.py_int <= 0


def _plain(tag: Any) -> str:
    """Best-effort readable text from a text component in any format."""
    if isinstance(tag, CompoundTag):
        return tag["text"].py_str if "text" in tag else tag.to_snbt()
    raw = tag.py_str if isinstance(tag, StringTag) else str(tag)
    try:
        data = json.loads(raw)
    except ValueError:
        return raw
    if isinstance(data, dict) and "text" in data:
        return data["text"]
    return data if isinstance(data, str) else raw


def read_item(item: CompoundTag, slot: Any) -> dict:
    out: dict[str, Any] = {"slot": slot}
    name = item.get("Name", item.get("id"))
    out["id"] = name.py_str if isinstance(name, StringTag) else str(name)
    count = item.get("Count", item.get("count"))
    out["count"] = count.py_int if count is not None else 1

    extra = item.get("components")
    if isinstance(extra, CompoundTag):
        ench = extra.get("minecraft:enchantments", extra.get("minecraft:stored_enchantments"))
        if isinstance(ench, CompoundTag):
            ench = ench.get("levels", ench)
            out["enchantments"] = {
                k.removeprefix("minecraft:"): v.py_int for k, v in ench.items()
            }
        if "minecraft:custom_name" in extra:
            out["name"] = _plain(extra["minecraft:custom_name"])
        if "minecraft:lore" in extra:
            out["lore"] = [_plain(line) for line in extra["minecraft:lore"]]
        if "minecraft:damage" in extra:
            out["damage"] = extra["minecraft:damage"].py_int
    else:
        extra = item.get("tag")
        if isinstance(extra, CompoundTag):
            ench = extra.get("ench", extra.get("Enchantments", extra.get("StoredEnchantments")))
            if ench is not None and len(ench):
                out["enchantments"] = {}
                for entry in ench:
                    eid = entry["id"]
                    key = (
                        eid.py_str.removeprefix("minecraft:")
                        if isinstance(eid, StringTag)
                        else BEDROCK_ENCHANT_NAMES.get(eid.py_int, str(eid.py_int))
                    )
                    out["enchantments"][key] = entry["lvl"].py_int
            display = extra.get("display")
            if isinstance(display, CompoundTag):
                if "Name" in display:
                    out["name"] = _plain(display["Name"])
                if "Lore" in display:
                    out["lore"] = [_plain(line) for line in display["Lore"]]
            if "Damage" in extra:
                out["damage"] = extra["Damage"].py_int
    if isinstance(extra, CompoundTag) and len(extra):
        out["nbt"] = extra.to_snbt()
    return out


def apply_items(
    slots: dict,
    specs: list[dict],
    fill_order: list,
    valid: list,
    build: Callable[[dict], CompoundTag],
    replace: bool,
) -> dict:
    """Return a new slot->item map. Specs without a slot go to the first empty slots,
    split into stacks. Count 0 clears a slot."""
    out = {} if replace else dict(slots)
    unplaced = []
    for spec in specs:
        slot = spec.get("slot")
        if slot is None:
            unplaced.append(spec)
            continue
        if isinstance(slot, str) and slot.lstrip("-").isdigit():
            slot = int(slot)
        if slot not in valid:
            raise ValueError(f"Slot {slot!r} is not valid here. Valid slots: {valid}.")
        if int(spec.get("count", 1)) == 0:
            out.pop(slot, None)
        else:
            out[slot] = build(spec)
    for spec in unplaced:
        left = int(spec.get("count", 1))
        if left < 1:
            raise ValueError("Give a slot when using count 0 to clear it.")
        while left:
            free = next((s for s in fill_order if s not in out), None)
            if free is None:
                raise ValueError(f"No empty slot left for {spec['id']} ({left} remaining).")
            amount = min(left, MAX_STACK)
            out[free] = build({**spec, "count": amount})
            left -= amount
    return out
