"""An open world and every edit that can be made to it."""

from __future__ import annotations

import copy
import difflib
import logging
import os
import re
import string
from collections import Counter
from functools import lru_cache
from typing import Any, Callable, Iterator, Optional

import amulet
import numpy as np
from amulet.api.block import Block
from amulet.api.block_entity import BlockEntity
from amulet.api.chunk import Chunk
from amulet.api.entity import Entity
from amulet.api.errors import ChunkDoesNotExist, ChunkLoadError
from amulet.api.selection import SelectionBox, SelectionGroup
from amulet.level.formats.construction import ConstructionFormatWrapper
from amulet.level.formats.leveldb_world.chunk import ChunkData
from amulet.level.formats.mcstructure import MCStructureFormatWrapper
from amulet.level.formats.schematic import SchematicFormatWrapper
from amulet.level.formats.sponge_schem import SpongeSchemFormatWrapper
from amulet.utils.matrix import displacement_matrix, transform_matrix
from amulet_nbt import (
    ByteTag,
    CompoundTag,
    DoubleTag,
    FloatTag,
    IntTag,
    ListTag,
    LongTag,
    NamedTag,
    ShortTag,
    StringTag,
    from_snbt,
    load as load_nbt,
    utf8_escape_encoder,
)

from amulet_mcp.pictures import camera
from amulet_mcp.pictures import colours
from amulet_mcp.core import items
from amulet_mcp.core import mobs
from amulet_mcp.geometry import parts
from amulet_mcp.pictures import render
from amulet_mcp.core import worlds
from amulet_mcp.core.joins import Joins, Touched
from amulet_mcp.core.objects import Objects
from amulet_mcp.core.paint import Paint
from amulet_mcp.features.terrain import Terrain
from amulet_mcp.geometry.shapes import shape_mask

DIMENSIONS = {
    "overworld": "minecraft:overworld",
    "nether": "minecraft:the_nether",
    "the_nether": "minecraft:the_nether",
    "end": "minecraft:the_end",
    "the_end": "minecraft:the_end",
}
BEDROCK_DIM_IDS = {"minecraft:overworld": 0, "minecraft:the_nether": 1, "minecraft:the_end": 2}
FACING = {
    "weirdo_direction": ["east", "west", "south", "north"],
    "facing_direction": ["down", "up", "north", "south", "west", "east"],
}
LOCAL = "~local_player"
MAX_EDIT = 32_000_000
MAX_COUNT = 64_000_000
MAX_PRINT = 20_000
MAX_RENDER = 6_000_000
JAVA_VERSION = (26, 4, 0)  # only used to translate names
ARMOR = ["helmet", "chestplate", "leggings", "boots"]
JAVA_ARMOR_SLOTS = {"helmet": 103, "chestplate": 102, "leggings": 101, "boots": 100, "offhand": -106}
JAVA_EQUIPMENT = {"helmet": "head", "chestplate": "chest", "leggings": "legs", "boots": "feet", "offhand": "offhand"}
CONTAINER_SIZES = {
    "hopper": 5, "dispenser": 9, "dropper": 9, "crafter": 9, "brewing_stand": 5,
    "furnace": 3, "lit_furnace": 3, "blast_furnace": 3, "lit_blast_furnace": 3,
    "smoker": 3, "lit_smoker": 3, "chest": 27, "trapped_chest": 27, "barrel": 27,
}  # fmt: skip
SYMBOLS = string.ascii_uppercase + string.ascii_lowercase + string.digits + "#@%&*+=$!?~^<>/|"
Point = tuple[int, int, int]


def container_size(base_name: str) -> Optional[int]:
    if "shulker_box" in base_name or base_name.endswith("copper_chest"):
        return 27
    return CONTAINER_SIZES.get(base_name)


def split_props(text: str) -> dict[str, str]:
    out = {}
    for part in filter(None, (p.strip() for p in text.split(","))):
        key, eq, value = part.partition("=")
        if not eq:
            raise ValueError(f"Bad block property '{part}'. Use name[key=value,...].")
        out[key.strip().strip('"')] = value.strip().strip('"')
    return out


def prop_text(tag: Any) -> str:
    return tag.py_str if isinstance(tag, StringTag) else str(tag.py_int)


def block_text(block: Any) -> str:
    """minecraft:oak_stairs[facing=north] ; extra layers are joined with ' + '."""
    if not isinstance(block, Block):
        return f"entity:{block.namespaced_name}"
    parts = []
    for layer in block.block_tuple:
        props = ",".join(f"{k}={prop_text(v)}" for k, v in sorted(layer.properties.items()))
        parts.append(layer.namespaced_name + (f"[{props}]" if props else ""))
    return " + ".join(parts)


def friendly(base: str, props: dict, key: str, value: str) -> tuple[str, str]:
    """Let facing=north and half=top work on Bedrock's numbered properties."""
    if key in props or f"minecraft:{key}" in props:
        return key, value
    if key == "facing":
        for name, sides in FACING.items():
            if name in props and value.lower() in sides:
                return name, str(sides.index(value.lower()))
        if "minecraft:cardinal_direction" in props:
            return "minecraft:cardinal_direction", value
        raise ValueError(f"{base} has no plain facing here. Write it the Java way, e.g. java:{base}[facing={value}].")
    if key in ("half", "type") and value.lower() in ("top", "bottom"):
        if "upside_down_bit" in props:
            return "upside_down_bit", str(int(value.lower() == "top"))
        if "minecraft:vertical_half" in props:
            return "minecraft:vertical_half", value
    return key, value


def get_path(root: Any, path: str) -> Any:
    tag = root
    for key in filter(None, path.split(".")) if path else ():
        tag = _step(tag, key, path)
    return tag


def _step(tag: Any, key: str, path: str) -> Any:
    try:
        return tag[int(key)] if isinstance(tag, ListTag) else tag[key]
    except (KeyError, IndexError, ValueError, TypeError):
        known = list(tag.keys()) if isinstance(tag, CompoundTag) else f"0..{len(tag) - 1}" if isinstance(tag, ListTag) else "nothing (it is a value)"
        raise ValueError(f"'{key}' in path '{path}' not found. Available: {known}") from None


def coerce(value: Any, like: Any) -> Any:
    """Make a JSON value into the same tag type as `like`."""
    if isinstance(like, StringTag):
        return StringTag(str(value).lower() if isinstance(value, bool) else str(value))
    for cls in (ByteTag, ShortTag, IntTag, LongTag):
        if isinstance(like, cls):
            return cls(int(value))
    for cls in (FloatTag, DoubleTag):
        if isinstance(like, cls):
            return cls(float(value))
    raise ValueError(f"Cannot set a {type(like).__name__} from a plain value; use set_nbt.")


class UnknownBlock(ValueError):
    pass


class World:
    def __init__(self, path: str, editable: bool):
        worlds.check_not_in_use(path)
        self.path = path
        self.editable = editable
        self.backup: Optional[str] = None
        name = amulet.load_format(path).level_name
        if editable:
            # Copied before opening: opening a Bedrock database already rewrites its files.
            self.backup = str(worlds.make_backup(path, name))
        self.level = amulet.load_level(path)
        self.wrapper = self.level.level_wrapper
        self.platform = self.wrapper.platform
        self.version = self.wrapper.version
        self.translator = self.level.translation_manager.get_version(
            self.platform, self.version
        ).block
        manager = self.level.translation_manager
        self.java = manager.get_version("java", JAVA_VERSION).block
        # Names of the other edition are understood too, when this world's own version has no such block.
        self.other = self.java if self.platform == "bedrock" else manager.get_version("bedrock", max(manager.version_numbers("bedrock"))).block
        self.flat = worlds.flat_layers(self.wrapper)
        self._players: dict[str, NamedTag] = {}
        self._dirty_players: set[str] = set()
        self._dirty_root = False
        self._new_chunks = 0
        self._colours: Optional[list] = None
        self.objects = Objects(self)
        self.terrain = Terrain(self)
        self.joins = Joins(self)
        self.touched = Touched()
        self._depth = 0
        self._renamed: dict[str, str] = {}
        self._object_steps: dict[int, tuple[dict, dict]] = {}
        self._native = lru_cache(maxsize=None)(self._native_uncached)

    # ------------------------------------------------------------ session

    @property
    def unsaved(self) -> bool:
        return bool(self.level.changed or self._dirty_players or self._dirty_root or self.objects.dirty)

    def _need_edit(self) -> None:
        if not self.editable:
            raise ValueError("This world is open read-only. Reopen it with editable=true.")

    def save(self) -> dict:
        self._need_edit()
        changed = list(self.level.chunks.changed_chunks())
        players = sorted(self._dirty_players)
        for pid in players:
            self._write_player(pid)
        # Amulet logs chunks it fails to write and carries on; turn that into an error.
        errors: list[str] = []
        handler = logging.Handler(logging.ERROR)
        handler.emit = lambda record: errors.append(record.getMessage())
        logger = logging.getLogger("amulet")
        logger.addHandler(handler)
        try:
            self.level.save()
        finally:
            logger.removeHandler(handler)
        if errors:
            raise RuntimeError(
                f"The save was incomplete: {len(errors)} error(s), first: {errors[0]}. "
                f"The backup from before editing is at {self.backup}."
            )
        self._dirty_players.clear()
        self._dirty_root = False
        self.objects.save()
        result = {"saved": self.path, "chunks_written": len(changed), "players_written": players, "backup": self.backup}
        try:
            made = worlds.make_snapshot(self.path, self.wrapper.level_name, getattr(self.wrapper, "level_db", None))
            result["snapshot"] = made and str(made)
        except Exception as e:
            # The world itself is saved, so this must not look like a failed save.
            result["snapshot"] = None
            result["snapshot_problem"] = str(e)
        return result

    def close(self) -> None:
        self.level.close()

    def _commit(self) -> None:
        self.level.create_undo_point()

    def _edit(self, fn: Callable[[], Any]) -> Any:
        """Run an edit as one undo step, rolling back if it fails. An edit inside another joins its step."""
        self._need_edit()
        if self._depth:
            return fn()
        self._new_chunks = 0
        self._renamed = {}
        self.touched = Touched()
        records = dict(self.objects.all)
        count = self.level.history_manager.undo_count
        self._depth += 1
        try:
            result = fn()
            self.joins.settle(self.touched)
        except BaseException:
            self.level.restore_last_undo_point()
            self.objects.all = records
            raise
        finally:
            self._depth -= 1
            self.touched = Touched()
        self._commit()
        now = self.level.history_manager.undo_count
        if now != count:
            ids = {k for k in {*records, *self.objects.all} if records.get(k) is not self.objects.all.get(k)}
            self._object_steps[now] = ({k: records.get(k) for k in ids}, {k: self.objects.all.get(k) for k in ids})
        if isinstance(result, dict):
            if self._new_chunks:
                result["new_chunks_created"] = self._new_chunks
            if self._renamed:
                result["names_read_as"] = dict(self._renamed)
        return result

    def connect(self, dimension: str, p1: Point, p2: Point) -> dict:
        """Join up what is already there."""
        def run():
            dim = self.dim(dimension)
            box = self.box(dim, p1, p2, MAX_EDIT)
            touched = Touched()
            touched.add_box(dim, tuple(map(int, box.min)), tuple(int(v) - 1 for v in box.max))
            return {"blocks_changed": self.joins.settle(touched)}

        return self._edit(run)

    def _step_objects(self, count: int, side: int) -> None:
        for id, record in self._object_steps.get(count, ({}, {}))[side].items():
            self.objects.dirty = True
            if record is None:
                self.objects.all.pop(id, None)
            else:
                self.objects.all[id] = record

    def undo(self) -> dict:
        self._need_edit()
        before = self.level.history_manager.undo_count
        self.level.undo()
        if before:
            self._step_objects(before, 0)
        return {"undone": before > 0, "steps_left": self.level.history_manager.undo_count}

    def redo(self) -> dict:
        self._need_edit()
        before = self.level.history_manager.redo_count
        self.level.redo()
        if before:
            self._step_objects(self.level.history_manager.undo_count, 1)
        return {"redone": before > 0, "steps_left": self.level.history_manager.redo_count}

    def info(self) -> dict:
        dims = {}
        for dim in self.level.dimensions:
            coords = list(self.wrapper.all_chunk_coords(dim))
            box = self.level.bounds(dim)
            entry: dict[str, Any] = {"chunks": len(coords), "y_range": [int(box.min_y), int(box.max_y) - 1]}
            if coords:
                a = np.array(coords)
                entry["generated_x"] = [int(a[:, 0].min()) * 16, int(a[:, 0].max()) * 16 + 15]
                entry["generated_z"] = [int(a[:, 1].min()) * 16, int(a[:, 1].max()) * 16 + 15]
            dims[dim] = entry
        root = self._settings_root()
        spawn = [root[k].py_int for k in ("SpawnX", "SpawnY", "SpawnZ") if k in root]
        return {
            "name": self.wrapper.level_name,
            "path": self.path,
            "platform": self.platform,
            "version": self.wrapper.game_version_string,
            "editable": self.editable,
            "unsaved_changes": self.unsaved,
            "generator": "normal terrain" if self.flat is None else f"flat {self.flat}",
            "spawn": spawn,
            "dimensions": dims,
            "backup": self.backup,
        }

    # ------------------------------------------------------------ blocks

    def dim(self, name: str) -> str:
        full = DIMENSIONS.get(name.lower(), name)
        if full not in self.level.dimensions:
            raise ValueError(f"No dimension '{name}'. This world has: {list(self.level.dimensions)}.")
        return full

    def box(self, dim: str, p1: Point, p2: Point, limit: int) -> SelectionBox:
        lo, hi = tuple(map(min, p1, p2)), tuple(map(max, p1, p2))
        bounds = self.level.bounds(dim)
        if lo[1] < bounds.min_y or hi[1] >= bounds.max_y:
            raise ValueError(f"y must be between {bounds.min_y} and {bounds.max_y - 1} in {dim}.")
        volume = int(np.prod([int(b) - int(a) + 1 for a, b in zip(lo, hi)], dtype=object))
        if volume > limit:
            raise ValueError(f"That region is {volume:,} blocks; the limit here is {limit:,}. Split it up.")
        return SelectionBox(lo, tuple(v + 1 for v in hi))

    def parse_block(self, text: str) -> Block:
        """Parse a block in this world's own naming, or in Java's after "java:"."""
        if not text.strip().startswith("java:"):
            try:
                return self._parse(text, self.translator)
            except UnknownBlock:
                pass
        block = self.from_universal(*self.resolve(text))[0]
        if not isinstance(block, Block):
            raise ValueError(f"'{text}' has no counterpart in this world's version.")
        return block

    def resolve(self, text: str) -> tuple[Block, Optional[BlockEntity]]:
        """Universal block, plus its extra data such as a bed's colour."""
        text = text.strip()
        translator = self.java
        if text.startswith("java:"):
            block = self._parse(text[5:], self.java)
        else:
            try:
                return self.to_universal(self._parse(text, self.translator))
            except UnknownBlock:
                try:
                    block, translator = self._parse(text, self.other), self.other
                except UnknownBlock:
                    block = None
                if block is None:
                    raise
        ublock, ube, _ = translator.to_universal(block, force_blockstate=True)
        ube = ube if isinstance(ube, BlockEntity) else None
        if not text.startswith("java:"):
            native = self.from_universal(ublock, ube)[0]
            if not isinstance(native, Block) or native.namespace == "universal_minecraft":
                raise UnknownBlock(f"'{text}' is a block of the other edition with no counterpart in this world's version.")
            self._renamed[text.partition("[")[0]] = native.base_name
        return ublock, ube

    def paint(self, text: str, seed: int = 0) -> tuple[Paint, list]:
        p = Paint(text, seed)
        return p, [self.resolve(b) for b in p.blocks]

    def _parse(self, text: str, translator) -> Block:
        out = None
        for part in text.split(" + "):
            m = re.fullmatch(r"\s*(?:([\w.-]+):)?([\w./-]+)\s*(?:\[(.*)\])?\s*", part)
            if not m:
                raise ValueError(f"Cannot read block '{part}'. Use e.g. oak_stairs[key=value].")
            ns, base = (m[1] or "minecraft").lower(), m[2].lower()
            given = split_props(m[3] or "")
            try:
                spec = translator.get_specification(ns, base, force_blockstate=True)
            except KeyError:
                if ns == "minecraft":
                    raise UnknownBlock(
                        f"'{base}' is not a block in {self.platform} {self.wrapper.game_version_string}. "
                        f"Similar: {', '.join(self.search_blocks(base, 8)) or 'none'}."
                    ) from None
                block = Block(ns, base, {k: StringTag(v) for k, v in given.items()})
            else:
                props = dict(spec.default_properties)
                for key, value in given.items():
                    key, value = friendly(base, props, key, value)
                    full = key if key in props else f"minecraft:{key}"
                    if full not in props:
                        raise ValueError(f"{base} has no property '{key}'. It has: {list(props) or 'none'}.")
                    options = spec.valid_properties[full]
                    want = {"true": "1", "false": "0"}.get(value.lower(), value.lower())
                    match = next(
                        (o for o in options if prop_text(o).lower() in (value.lower(), want)), None
                    )
                    if match is None:
                        raise ValueError(f"{base}[{key}] cannot be '{value}'. Options: {[prop_text(o) for o in options]}.")
                    props[full] = match
                block = Block(ns, base, props)
            out = block if out is None else out + block
        return out

    def search_blocks(self, query: str, limit: int = 50) -> list[str]:
        names = sorted(self.translator.base_names("minecraft", force_blockstate=True))
        query = query.lower().removeprefix("minecraft:")
        hits = [n for n in names if query in n]
        hits += [n for n in difflib.get_close_matches(query, names, limit, 0.6) if n not in hits]
        return hits[:limit]

    def block_details(self, name: str) -> dict:
        block = self.parse_block(name)
        spec = self.translator.get_specification(block.namespace, block.base_name, force_blockstate=True)
        return {
            "block": block.namespaced_name,
            "default": {k: prop_text(v) for k, v in spec.default_properties.items()},
            "properties": {k: [prop_text(o) for o in v] for k, v in spec.valid_properties.items()},
        }

    def to_universal(self, block: Block, be: Optional[BlockEntity] = None):
        layers = block.block_tuple
        ublock, ube, _ = self.translator.to_universal(layers[0], be, force_blockstate=True)
        for layer in layers[1:]:
            ublock += self.translator.to_universal(layer, force_blockstate=True)[0]
        return ublock, ube if isinstance(ube, BlockEntity) else None

    def from_universal(self, ublock: Block, ube: Optional[BlockEntity] = None):
        layers = ublock.block_tuple
        out, extra, _ = self.translator.from_universal(layers[0], ube, force_blockstate=True)
        if isinstance(out, Block):
            for layer in layers[1:]:
                sub = self.translator.from_universal(layer, force_blockstate=True)[0]
                if isinstance(sub, Block):
                    out += sub
        return out, extra

    def _native_uncached(self, ublock: Block):
        return self.from_universal(ublock)[0]

    def _new_chunk(self, cx: int, cz: int, dim: str) -> Chunk:
        chunk = self.level.create_chunk(cx, cz, dim)
        self._new_chunks += 1
        if self.flat and dim == "minecraft:overworld":
            # Match what the game would have generated, so no hole is left.
            y = int(self.level.bounds(dim).min_y)
            for name, count in self.flat:
                if name != "minecraft:air":
                    ublock, _ = self.to_universal(self.parse_block(name))
                    chunk.blocks[0:16, y : y + count, 0:16] = chunk.block_palette.get_add_block(ublock)
                y += count
        chunk.changed = True
        return chunk

    def _ensure_chunks(self, dim: str, box: SelectionBox, create: bool) -> None:
        missing = [c for c in box.chunk_locations() if not self.level.has_chunk(*c, dim)]
        if not missing:
            return
        if not create and not (self.flat and dim == "minecraft:overworld"):
            raise ValueError(
                f"{len(missing)} chunk(s) here have not been generated by the game yet, e.g. "
                f"block x={missing[0][0] * 16} z={missing[0][1] * 16}. Writing there makes chunks that are empty "
                "apart from this edit, so natural terrain will never appear in them. "
                "Pick explored land, or pass create_chunks=true to do it anyway."
            )
        for c in missing:
            self._new_chunk(*c, dim)

    def _parts(self, dim: str, box: SelectionBox) -> Iterator[tuple[Chunk, tuple, np.ndarray, Point]]:
        """Yield (chunk, slices, block ids, min corner) for each existing chunk in the box."""
        for cx, cz in sorted(box.chunk_locations()):
            try:
                chunk = self.level.get_chunk(cx, cz, dim)
            except ChunkDoesNotExist:
                continue
            except ChunkLoadError as e:
                raise RuntimeError(f"Chunk {cx},{cz} could not be read: {e}") from e
            part = box.intersection(SelectionBox.create_chunk_box(cx, cz))
            x0, y0, z0 = map(int, part.min)
            x1, y1, z1 = map(int, part.max)
            slices = (
                slice(x0 - cx * 16, x1 - cx * 16),
                slice(y0, y1),
                slice(z0 - cz * 16, z1 - cz * 16),
            )
            yield chunk, slices, np.array(chunk.blocks[slices]), (x0, y0, z0)

    def _write(self, dim: str, chunk: Chunk, slices: tuple, ids: np.ndarray, origin: Point, mask: np.ndarray, ublock: Block, ube: Optional[BlockEntity]) -> int:
        count = int(mask.sum())
        if not count:
            return 0
        ids[mask] = chunk.block_palette.get_add_block(ublock)
        chunk.blocks[slices] = ids
        for loc in list(chunk.block_entities.keys()):
            rel = tuple(a - b for a, b in zip(loc, origin))
            if all(0 <= r < s for r, s in zip(rel, mask.shape)) and mask[rel]:
                del chunk.block_entities[loc]
        if ube is not None:
            for rel in np.argwhere(mask):
                loc = tuple(int(a + b) for a, b in zip(rel, origin))
                chunk.block_entities[loc] = ube.new_at_location(*loc)
        self.touched.add(dim, origin[0] >> 4, origin[2] >> 4, slices[0], origin[1], slices[2], mask)
        chunk.changed = True
        return count

    def _matcher(self, wanted: list[str]) -> Callable[[Chunk, np.ndarray], np.ndarray]:
        """Match by name, plus only those properties that were written out."""
        tests = []
        for text in wanted:
            block = self.parse_block(text)
            given = split_props(text.partition("[")[2].rpartition("]")[0])
            if text.strip().startswith("java:"):
                keys = list(block.properties) if given else []  # Java names do not map one to one
            else:
                names = [friendly(block.base_name, block.properties, k, v)[0] for k, v in given.items()]
                keys = [k if k in block.properties else f"minecraft:{k}" for k in names]
            tests.append((block.namespaced_name, {k: block.properties[k] for k in keys}))

        def match(chunk: Chunk, ids: np.ndarray) -> np.ndarray:
            hits = []
            for i in np.unique(ids):
                native = self._native(chunk.block_palette[int(i)])
                if isinstance(native, Block) and any(
                    native.namespaced_name == n and all(native.properties.get(k) == v for k, v in p.items())
                    for n, p in tests
                ):
                    hits.append(i)
            return np.isin(ids, hits)

        return match

    @staticmethod
    def _grid(ids: np.ndarray, origin: Point):
        axes = [np.arange(o, o + n) for o, n in zip(origin, ids.shape)]
        return np.meshgrid(*axes, indexing="ij")

    def fill(self, dimension: str, p1: Point, p2: Point, block: str, shape: str, replace: Optional[list[str]], create: bool, thickness: int = 1, seed: int = 0) -> dict:
        def run():
            dim = self.dim(dimension)
            box = self.box(dim, p1, p2, MAX_EDIT)
            paint, options = self.paint(block, seed)
            match = self._matcher(replace) if replace else None
            if match is None:
                self._ensure_chunks(dim, box, create)
            changed = 0
            for chunk, slices, ids, origin in self._parts(dim, box):
                mask = shape_mask(shape, *self._grid(ids, origin), p1, p2, thickness)
                if match is not None:
                    mask = mask & match(chunk, ids)
                choice = paint.pick(*self._grid(ids, origin), int(box.min_y), int(box.max_y) - 1)
                for i, (ublock, ube) in enumerate(options):
                    changed += self._write(dim, chunk, slices, ids, origin, mask & (choice == i), ublock, ube)
            return {"blocks_set": changed, "block": ", ".join(block_text(self.parse_block(b)) for b in paint.blocks)}

        return self._edit(run)

    def set_blocks(self, dimension: str, blocks: list[dict], create: bool) -> dict:
        def run():
            dim = self.dim(dimension)
            # Parse everything first so a typo changes nothing.
            jobs = [((int(b["x"]), int(b["y"]), int(b["z"])), self.resolve(b["block"])) for b in blocks]
            for pos, (ublock, ube) in jobs:
                box = self.box(dim, pos, pos, 1)
                self._ensure_chunks(dim, box, create)
                for chunk, slices, ids, origin in self._parts(dim, box):
                    self._write(dim, chunk, slices, ids, origin, np.ones(ids.shape, bool), ublock, ube)
            return {"blocks_set": len(jobs)}

        return self._edit(run)

    def build(self, dimension: str, origin: Point, layers: list[list[str]], legend: dict[str, str], create: bool, seed: int = 0) -> dict:
        def run():
            dim = self.dim(dimension)
            if not layers or not any(layers):
                raise ValueError("layers is empty.")
            depth = max(len(layer) for layer in layers)
            width = max((len(row) for layer in layers for row in layer), default=0)
            if not width:
                raise ValueError("layers has no blocks.")
            if any(len(k) != 1 for k in legend):
                raise ValueError("Each legend key must be a single character.")
            grid = np.full((width, len(layers), depth), " ")
            for y, layer in enumerate(layers):
                for z, row in enumerate(layer):
                    grid[: len(row), y, z] = list(row)
            unknown = set(np.unique(grid).tolist()) - set(legend) - {" "}
            if unknown:
                raise ValueError(f"These characters are not in the legend: {sorted(unknown)}. A space keeps the existing block.")
            far = tuple(o + s - 1 for o, s in zip(origin, grid.shape))
            box = self.box(dim, origin, far, MAX_EDIT)
            blocks = {k: self.paint(v, seed) for k, v in legend.items() if k != " "}
            air = self._matcher(["air"])
            replaced: Counter = Counter()
            self._ensure_chunks(dim, box, create)
            changed = 0
            for chunk, slices, ids, corner in self._parts(dim, box):
                off = [c - o for c, o in zip(corner, origin)]
                part = grid[tuple(slice(o, o + n) for o, n in zip(off, ids.shape))]
                for i, n in zip(*np.unique(ids[(part != " ") & ~air(chunk, ids)], return_counts=True)):
                    replaced[block_text(self._native(chunk.block_palette[int(i)])).partition("[")[0]] += int(n)
                XYZ = self._grid(ids, corner)
                for key, (paint, options) in blocks.items():
                    choice = paint.pick(*XYZ, int(box.min_y), int(box.max_y) - 1)
                    for i, (ublock, ube) in enumerate(options):
                        changed += self._write(dim, chunk, slices, ids, corner, (part == key) & (choice == i), ublock, ube)
            result = {"blocks_set": changed, "from": list(origin), "to": list(far)}
            if replaced:
                result["replaced"] = dict(replaced.most_common(12))
            ragged = [
                origin[1] + y for y, layer in enumerate(layers) if len({len(r) for r in layer if r.strip()}) > 1
            ]
            if ragged:
                result["warning"] = f"Rows of different lengths at y={ragged[:20]}. Check that they line up."
            return result

        return self._edit(run)

    # ------------------------------------------------------------ reading

    def read(self, dimension: str, p1: Point, p2: Point, mode: str) -> dict:
        dim = self.dim(dimension)
        if mode not in ("layers", "counts"):
            raise ValueError("mode must be 'layers' or 'counts'.")
        box = self.box(dim, p1, p2, MAX_PRINT if mode == "layers" else MAX_COUNT)
        lo = tuple(map(int, box.min))
        size = tuple(int(b - a) for a, b in zip(box.min, box.max))
        counts: Counter = Counter()
        grid = np.full(size, "", dtype=object) if mode == "layers" else None
        seen = 0
        for chunk, _, ids, origin in self._parts(dim, box):
            seen += ids.size
            values, inverse, n = np.unique(ids, return_inverse=True, return_counts=True)
            names = [block_text(self._native(chunk.block_palette[int(v)])) for v in values]
            for name, k in zip(names, n):
                counts[name] += int(k)
            if grid is not None:
                off = [o - a for o, a in zip(origin, lo)]
                target = tuple(slice(o, o + s) for o, s in zip(off, ids.shape))
                grid[target] = np.array(names, dtype=object)[inverse.reshape(ids.shape)]
        result: dict[str, Any] = {"from": list(lo), "size": list(size)}
        missing = int(np.prod(size, dtype=object)) - seen
        if missing:
            result["ungenerated_blocks"] = missing
        if grid is None:
            result["counts"] = dict(counts.most_common())
            return result
        legend = {"minecraft:air": ".", "": " "}
        solid = [n for n, _ in counts.most_common() if n != "minecraft:air"]
        for name, symbol in zip(solid, SYMBOLS):
            legend[name] = symbol
        for name in solid[len(SYMBOLS) :]:
            legend[name] = "\u00a4"
            result["note"] = "\u00a4 marks rarer blocks; read a smaller region to tell them apart."
        result["legend"] = {s: n for n, s in legend.items() if n in counts and s != "\u00a4"}
        result["how_to_read"] = f"Each layer is one y level. Rows go z={lo[2]} upward, characters go x={lo[0]} upward."
        result["layers"] = {
            str(lo[1] + y): ["".join(legend[grid[x, y, z]] for x in range(size[0])) for z in range(size[2])]
            for y in range(size[1])
        }
        return result

    def to_java(self, ublock: Block) -> tuple[str, dict[str, str]]:
        """Java name and properties, which is what the game's model files are keyed by."""
        block = self.java.from_universal(ublock.block_tuple[0], force_blockstate=True)[0]
        if not isinstance(block, Block) or block.namespace == "universal_minecraft":
            block = self._native(ublock)
        return block.base_name, {k: prop_text(v).lower() for k, v in block.properties.items()}

    def grid(self, dim: str, box: SelectionBox) -> tuple[np.ndarray, list[Block]]:
        """The box as an array of indices into a list of universal blocks. Index 0 is air."""
        lo = np.array(box.min, int)
        out = np.zeros(tuple(int(b - a) for a, b in zip(box.min, box.max)), np.int32)
        palette = [Block("universal_minecraft", "air")]
        seen = {palette[0]: 0}
        for chunk, _, ids, origin in self._parts(dim, box):
            values, inverse = np.unique(ids, return_inverse=True)
            table = []
            for v in values:
                block = chunk.block_palette[int(v)]
                if block not in seen:
                    seen[block] = len(palette)
                    palette.append(block)
                table.append(seen[block])
            off = np.array(origin) - lo
            out[tuple(slice(o, o + n) for o, n in zip(off, ids.shape))] = np.array(table)[inverse.reshape(ids.shape)]
        return out, palette

    def _java_defaults(self, name: str) -> dict[str, str]:
        spec = self.java.get_specification("minecraft", name, force_blockstate=True)
        return {k: prop_text(v).lower() for k, v in spec.default_properties.items()}

    def colour_rows(self, only: list[str], avoid: list[str], shapes: list[str], falling: bool) -> list:
        """Full blocks this world has, as (Java name, rgb, oklab, roughness, own name)."""
        if self._colours is None:
            names = tuple(sorted(self.java.base_names("minecraft", force_blockstate=True)))
            here = set(self.translator.base_names("minecraft", force_blockstate=True))
            self._colours = []
            for row in colours.table(names, self._java_defaults):
                try:
                    native = self.parse_block(f"java:{row[0]}")
                except ValueError:
                    continue
                # A block this version lacks may translate to a stand-in; only trust a faithful round trip.
                back = self.java.from_universal(self.resolve(f"java:{row[0]}")[0], force_blockstate=True)[0]
                if native.base_name in here and isinstance(back, Block) and back.base_name == row[0]:
                    self._colours.append((*row, block_text(native).removeprefix("minecraft:")))
            self._shapes = here
        return [
            r for r in self._colours
            if (not only or any(o in r[0] for o in only)) and not any(a in r[0] for a in avoid)
            and (falling or not colours.FALLING.search(r[0]))
            and all(parts.variant(r[0], s) in self._shapes for s in shapes)
        ]  # fmt: skip

    def spectrum(self, wanted: list[str], steps: int, only: list[str], avoid: list[str], shapes: list[str], smooth: bool, falling: bool):
        rows = self.colour_rows(only, avoid, shapes, falling)
        found = colours.spectrum(rows, wanted, steps, smooth)
        picture = colours.swatch(found, self._java_defaults)
        native = {r[0]: r[4].partition("[")[0] if r[4].partition("[")[0] not in ("wool", "concrete") else r[4] for r in rows}
        for s in found:
            s["block"], s["also"] = native[s["block"]], [native[n] for n in s["also"]]
        row = [s["block"] for s in found]
        return found, " > ".join(b for i, b in enumerate(row) if i == 0 or b != row[i - 1]), picture

    def render(self, dimension: str, p1: Point, p2: Point, yaw: float, pitch: float, size: int, cut_x: Optional[int] = None, cut_z: Optional[int] = None, hide_roof: bool = False):
        dim = self.dim(dimension)
        box = self.box(dim, p1, p2, MAX_RENDER)
        grid, palette = self.grid(dim, box)
        blocks = [self.to_java(b) for b in palette]
        if cut_x is not None or cut_z is not None or hide_roof:
            at = lambda v, lo: None if v is None else v - int(lo)
            grid = camera.open_up(grid, blocks, render._axes(yaw, pitch)[2], at(cut_x, box.min_x), at(cut_z, box.min_z), hide_roof)
        if not grid.any():
            raise ValueError("There is nothing but air in that region.")
        return render.picture(grid, blocks, yaw, pitch, size)

    def photograph(self, dimension: str, eye: list[float], aim: list[float], fov: float, distance: int, width: int, height: int):
        """A picture as a player standing there would see it."""
        dim = self.dim(dimension)
        bounds = self.level.bounds(dim)
        eye, aim = np.array(eye, float), np.array(aim, float)
        lo, hi = np.floor(eye).astype(int) - distance, np.floor(eye).astype(int) + distance
        # Nothing behind the camera can be seen, though a little is kept for the light it gives.
        way = (aim - eye) / max(np.linalg.norm(aim - eye), 1e-6)
        for i in (0, 2):
            if abs(way[i]) > np.sin(np.radians(min(fov / 2 + 25, 89))):
                lo[i], hi[i] = (lo[i], int(eye[i]) + 16) if way[i] < 0 else (int(eye[i]) - 16, hi[i])
        lo[1], hi[1] = max(lo[1], int(bounds.min_y)), min(hi[1], int(bounds.max_y) - 1)
        if lo[1] > hi[1]:
            raise ValueError(f"That is too far above or below the world (y {int(bounds.min_y)} to {int(bounds.max_y) - 1}).")
        grid, palette = self.grid(dim, self.box(dim, tuple(lo.tolist()), tuple(hi.tolist()), 40_000_000))
        blocks = [self.to_java(b) for b in palette]
        used = np.nonzero(grid.any((0, 2)))[0]
        if not len(used):
            raise ValueError("There is nothing but air within view.")
        top = int(used[-1]) + 1
        return camera.picture(grid[:, :top], blocks, eye - lo, aim - lo, fov, width, height)

    def surface(self, dimension: str, x1: int, z1: int, x2: int, z2: int) -> dict:
        dim = self.dim(dimension)
        bounds = self.level.bounds(dim)
        lo, hi = (min(x1, x2), min(z1, z2)), (max(x1, x2), max(z1, z2))
        w, d = hi[0] - lo[0] + 1, hi[1] - lo[1] + 1
        if w * d > 4096:
            raise ValueError(f"That is {w}x{d} columns; the limit is 4096 (64x64).")
        ymin, ymax = int(bounds.min_y), int(bounds.max_y) - 1
        box = SelectionBox((lo[0], ymin, lo[1]), (hi[0] + 1, ymax + 1, hi[1] + 1))
        heights: list[list] = [[None] * w for _ in range(d)]
        tops: Counter = Counter()
        names: list[list] = [[""] * w for _ in range(d)]
        for chunk, _, ids, (x0, _, z0) in self._parts(dim, box):
            native = {int(i): block_text(self._native(chunk.block_palette[int(i)])) for i in np.unique(ids)}
            air = [i for i, n in native.items() if n == "minecraft:air"]
            solid = ~np.isin(ids, air)
            top = ids.shape[1] - 1 - np.argmax(solid[:, ::-1, :], axis=1)
            for x in range(ids.shape[0]):
                for z in range(ids.shape[2]):
                    if solid[x, top[x, z], z]:
                        name = native[int(ids[x, top[x, z], z])].partition("[")[0]
                        heights[z0 - lo[1] + z][x0 - lo[0] + x] = ymin + int(top[x, z])
                        names[z0 - lo[1] + z][x0 - lo[0] + x] = name
                        tops[name] += 1
        legend = {n: s for (n, _), s in zip(tops.most_common(), SYMBOLS)}
        return {
            "from": list(lo),
            "how_to_read": f"Rows go z={lo[1]} upward, columns go x={lo[0]} upward. null = nothing there.",
            "heights": heights,
            "legend": {s: n for n, s in legend.items()},
            "top_blocks": ["".join(legend.get(n, " ") if n else " " for n in row) for row in names],
        }

    def find(self, dimension: str, p1: Point, p2: Point, blocks: list[str], limit: int) -> dict:
        dim = self.dim(dimension)
        box = self.box(dim, p1, p2, MAX_COUNT)
        match = self._matcher(blocks)
        found, total = [], 0
        for chunk, _, ids, origin in self._parts(dim, box):
            hits = np.argwhere(match(chunk, ids))
            total += len(hits)
            for rel in hits[: max(0, limit - len(found))]:
                native = self._native(chunk.block_palette[int(ids[tuple(rel)])])
                found.append({"pos": [int(a + b) for a, b in zip(rel, origin)], "block": block_text(native)})
        return {"total": total, "shown": len(found), "blocks": found}

    # ------------------------------------------------------------ structures

    def paste(self, source, src_dim: str, src_sel: SelectionGroup, dimension: str, at: Point, rotation: int, mirror: str, include_air: bool, include_entities: bool, create: bool) -> dict:
        if rotation % 90:
            raise ValueError("rotation must be 0, 90, 180 or 270.")
        if mirror not in ("none", "x", "z"):
            raise ValueError("mirror must be 'none', 'x' or 'z'.")

        def run():
            dim = self.dim(dimension)
            turn = (0.0, float(rotation % 360), 0.0)
            scale = (-1.0 if mirror == "x" else 1.0, 1.0, -1.0 if mirror == "z" else 1.0)
            # Amulet places the centre; work out where the lowest corner lands instead.
            centre = ((src_sel.max_array + src_sel.min_array) // 2).astype(int)
            matrix = np.matmul(
                transform_matrix(scale, tuple(np.radians(turn)), (0, 0, 0)), displacement_matrix(*-centre)
            )
            ends = [np.matmul(matrix, [*p, 1])[:3] for p in (src_sel.min_array, src_sel.max_array)]
            low = np.rint(np.minimum(*ends)).astype(int)
            size = np.rint(np.abs(ends[1] - ends[0])).astype(int)
            far = tuple(int(a + s - 1) for a, s in zip(at, size))
            box = self.box(dim, at, far, MAX_EDIT)
            self._ensure_chunks(dim, box, create)
            self.level.paste(
                source, src_dim, src_sel, dim,
                tuple(int(a - b) for a, b in zip(at, low)),
                scale, turn, True, include_entities,
                () if include_air else (Block("universal_minecraft", "air"),),
            )  # fmt: skip
            self.touched.add_box(dim, tuple(map(int, box.min)), tuple(int(v) - 1 for v in box.max))
            return {"pasted_from": list(at), "pasted_to": list(far), "size": size.tolist()}

        return self._edit(run)

    def import_structure(self, file: str, *args) -> dict:
        self._need_edit()
        if not os.path.isfile(file):
            raise ValueError(f"No file at {file}.")
        source = amulet.load_level(file)
        try:
            dim = source.dimensions[0]
            return self.paste(source, dim, source.bounds(dim), *args)
        finally:
            source.close()

    def export_structure(self, dimension: str, p1: Point, p2: Point, file: str, overwrite: bool) -> dict:
        dim = self.dim(dimension)
        sel = SelectionGroup(self.box(dim, p1, p2, MAX_EDIT))
        file = os.path.abspath(file)
        if os.path.exists(file) and not overwrite:
            raise ValueError(f"{file} already exists. Pass overwrite=true to replace it.")
        ext = os.path.splitext(file)[1].lower()
        same = self.platform
        native = self.version
        bedrock = native if same == "bedrock" else (1, 21, 130)
        java = native if same == "java" else (1, 21, 8)
        formats = {
            ".mcstructure": (MCStructureFormatWrapper, "bedrock", bedrock, {"format_version": 1}),
            ".schem": (SpongeSchemFormatWrapper, "java", java, {}),
            ".schematic": (SchematicFormatWrapper, same, (1, 12, 2), {}),
            ".construction": (ConstructionFormatWrapper, same, native, {}),
        }
        if ext not in formats:
            raise ValueError(f"The file must end in one of: {', '.join(formats)}.")
        cls, platform, version, extra = formats[ext]
        os.makedirs(os.path.dirname(file), exist_ok=True)
        out = cls(file)
        out.create_and_open(platform, version, sel, True, **extra)
        out.translation_manager = self.level.translation_manager
        try:
            written = 0
            for cx, cz in sel.chunk_locations():
                try:
                    out.commit_chunk(self.level.get_chunk(cx, cz, dim), out.dimensions[0])
                    written += 1
                except ChunkDoesNotExist:
                    continue
            if not written:
                raise ValueError("Nothing is generated in that region.")
            out.save()
        finally:
            out.close()
        return {"file": file, "bytes": os.path.getsize(file)}

    # ------------------------------------------------------------ block entities

    def _block_at(self, dimension: str, pos: Point):
        dim = self.dim(dimension)
        self.box(dim, pos, pos, 1)
        x, y, z = pos
        try:
            chunk = self.level.get_chunk(x >> 4, z >> 4, dim)
        except ChunkDoesNotExist:
            raise ValueError(f"The chunk at {pos} has not been generated.") from None
        ublock = chunk.get_block(x & 15, y, z & 15)
        block, be = self.from_universal(ublock, chunk.block_entities.get(pos))
        return chunk, block, be if isinstance(be, BlockEntity) else None

    def _put_block_entity(self, chunk: Chunk, pos: Point, block: Block, be: BlockEntity) -> None:
        ublock, ube = self.to_universal(block, be)
        if ube is None:
            raise ValueError(f"{block_text(block)} cannot hold block data.")
        chunk.set_block(pos[0] & 15, pos[1], pos[2] & 15, ublock)
        chunk.block_entities[pos] = ube.new_at_location(*pos)
        chunk.changed = True

    def _container(self, dimension: str, pos: Point):
        chunk, block, be = self._block_at(dimension, pos)
        size = container_size(block.base_name) if isinstance(block, Block) else None
        if size is None:
            raise ValueError(f"The block at {list(pos)} is {block_text(block)}, which is not a container.")
        if be is None:  # placed without data: take the block's default
            _, ube = self.to_universal(block)
            _, be = self.from_universal(self.to_universal(block)[0], ube)
        if be is None:
            raise ValueError(f"{block_text(block)} has no container data.")
        return chunk, block, be, size

    def _item_builder(self) -> Callable[[dict], CompoundTag]:
        def states(item_id: str) -> Optional[CompoundTag]:
            ns, _, base = item_id.partition(":")
            try:
                spec = self.translator.get_specification(ns, base, force_blockstate=True)
            except KeyError:
                return None
            return CompoundTag(dict(spec.default_properties))

        return lambda spec: items.make_item(spec, self.platform, self.version, states)

    @staticmethod
    def _slots(tag: Any) -> dict[int, CompoundTag]:
        if not isinstance(tag, ListTag):
            return {}
        return {i["Slot"].py_int: i for i in tag if "Slot" in i and not items.is_empty(i)}

    @staticmethod
    def _slot_list(slots: dict[int, CompoundTag]) -> ListTag:
        out = []
        for slot, item in sorted(slots.items()):
            item = copy.deepcopy(item)
            item["Slot"] = ByteTag(slot)
            out.append(item)
        return ListTag(out)

    def get_container(self, dimension: str, pos: Point) -> dict:
        _, block, be, size = self._container(dimension, pos)
        slots = self._slots(be.nbt.compound.get("Items"))
        return {
            "block": block_text(block),
            "slots": size,
            "items": [items.read_item(i, s) for s, i in sorted(slots.items())],
        }

    def set_container(self, dimension: str, pos: Point, specs: list[dict], replace: bool) -> dict:
        def run():
            chunk, block, be, size = self._container(dimension, pos)
            be = copy.deepcopy(be)
            valid = list(range(size))
            slots = items.apply_items(
                self._slots(be.nbt.compound.get("Items")), specs, valid, valid, self._item_builder(), replace
            )
            be.nbt.compound["Items"] = self._slot_list(slots)
            for key in ("LootTable", "LootTableSeed"):  # would overwrite the items on first open
                if key in be.nbt.compound:
                    del be.nbt.compound[key]
            self._put_block_entity(chunk, pos, block, be)

        self._edit(run)
        return self.get_container(dimension, pos)

    # ------------------------------------------------------------ players

    def _player_file(self, pid: str) -> str:
        sub = ("players", "data") if self.version >= worlds.JAVA_NEW_LAYOUT else ("playerdata",)
        return os.path.join(self.path, *sub, f"{pid}.dat")

    def player_ids(self) -> list[str]:
        ids = []
        for pid in self.level.all_player_ids():
            try:
                if "Inventory" in self._player(pid):  # Bedrock also stores account pointers
                    ids.append(pid)
            except Exception:
                continue
        return sorted(ids, key=lambda p: (p != LOCAL, p))

    def _player(self, pid: str) -> CompoundTag:
        if pid in ("", "local", "me"):
            pid = LOCAL
        if pid not in self._players:
            if self.platform == "java" and pid != LOCAL:
                path = self._player_file(pid)
                if not re.fullmatch(r"[0-9a-fA-F-]+", pid) or not os.path.isfile(path):
                    raise ValueError(f"No player '{pid}'. See list_players.")
                self._players[pid] = load_nbt(path)
            else:
                if not self.level.has_player(pid):
                    raise ValueError(f"No player '{pid}'. See list_players; a new world has none until someone joins.")
                raw = self.wrapper._get_raw_player_data(pid)
                self._players[pid] = raw if isinstance(raw, NamedTag) else NamedTag(raw)
        return self._players[pid].compound

    def _touch_player(self, pid: str) -> None:
        self._dirty_players.add(LOCAL if pid in ("", "local", "me") else pid)

    def _write_player(self, pid: str) -> None:
        tag = self._players[pid]
        if self.platform == "bedrock":
            key = pid if pid == LOCAL else f"player_{pid}"
            data = tag.to_nbt(compressed=False, little_endian=True, string_encoder=utf8_escape_encoder)
            self.wrapper.level_db.put(key.encode("utf-8"), data)
        elif pid == LOCAL:
            self.wrapper.root_tag.compound["Data"]["Player"] = tag.compound
        else:
            tag.save_to(self._player_file(pid), compressed=True)
            # In singleplayer the game reads the copy in level.dat, so keep it in step.
            data = self.wrapper.root_tag.compound["Data"]
            local = data.get("Player")
            if isinstance(local, CompoundTag) and "UUID" in local and local["UUID"] == tag.compound.get("UUID"):
                data["Player"] = tag.compound

    def _load_slots(self, p: CompoundTag, section: str) -> dict:
        if section == "ender_chest":
            return self._slots(p.get("EnderChestInventory" if self.platform == "bedrock" else "EnderItems"))
        slots: dict = self._slots(p.get("Inventory"))
        if self.platform == "bedrock":
            for name, item in zip(ARMOR, p.get("Armor", [])):
                if not items.is_empty(item):
                    slots[name] = item
            off = p.get("Offhand")
            if off is not None and len(off) and not items.is_empty(off[0]):
                slots["offhand"] = off[0]
        else:
            for name, num in JAVA_ARMOR_SLOTS.items():
                if num in slots:
                    slots[name] = slots.pop(num)
            for name, key in JAVA_EQUIPMENT.items():
                item = p.get("equipment", {}).get(key)
                if not items.is_empty(item):
                    slots[name] = item
        return slots

    def _store_slots(self, p: CompoundTag, section: str, slots: dict) -> None:
        bedrock = self.platform == "bedrock"
        if section == "ender_chest":
            p["EnderChestInventory" if bedrock else "EnderItems"] = self._slot_list(slots)
            return
        worn = {k: v for k, v in slots.items() if isinstance(k, str)}
        main = {k: v for k, v in slots.items() if isinstance(k, int)}
        if bedrock:
            empty = lambda: CompoundTag(
                {"Name": StringTag(""), "Count": ByteTag(0), "Damage": ShortTag(0), "WasPickedUp": ByteTag(0)}
            )

            def bare(name: str) -> CompoundTag:
                item = copy.deepcopy(worn[name]) if name in worn else empty()
                item.pop("Slot", None)
                return item

            # The game always writes all 36 slots, blank ones included.
            p["Inventory"] = self._slot_list({i: main.get(i, empty()) for i in range(36)})
            extra = [copy.deepcopy(i) for i in list(p.get("Armor", []))[4:]]
            p["Armor"] = ListTag([bare(n) for n in ARMOR] + extra)
            p["Offhand"] = ListTag([bare("offhand")])
        elif self.version >= items.JAVA_TEXT_NBT:
            p["Inventory"] = self._slot_list(main)
            equipment = CompoundTag({k: v for k, v in p.get("equipment", {}).items() if k not in JAVA_EQUIPMENT.values()})
            for name, item in worn.items():
                item = copy.deepcopy(item)
                item.pop("Slot", None)
                equipment[JAVA_EQUIPMENT[name]] = item
            p["equipment"] = equipment
        else:
            main.update({JAVA_ARMOR_SLOTS[k]: v for k, v in worn.items()})
            p["Inventory"] = self._slot_list(main)

    def get_player(self, pid: str) -> dict:
        p = self._player(pid)
        key = lambda kv: (isinstance(kv[0], str), str(kv[0]).zfill(3))
        read = lambda section: [items.read_item(i, s) for s, i in sorted(self._load_slots(p, section).items(), key=key)]
        pos = [round(float(v), 2) for v in p["Pos"]] if "Pos" in p else None
        if pos and self.platform == "bedrock":
            pos[1] = round(pos[1] - 1.62, 2)  # Bedrock stores eye height
        dim = p.get("DimensionId", p.get("Dimension"))
        if dim is not None and not isinstance(dim, StringTag):
            ids = {v: k for k, v in BEDROCK_DIM_IDS.items()} if self.platform == "bedrock" else {0: "minecraft:overworld", -1: "minecraft:the_nether", 1: "minecraft:the_end"}
            dim = ids.get(dim.py_int, dim.py_int)
        elif dim is not None:
            dim = dim.py_str
        mode = p.get("PlayerGameMode", p.get("playerGameType"))
        level = p.get("PlayerLevel", p.get("XpLevel"))
        modes = {v: k for k, v in worlds.GAMEMODES.items()}
        return {
            "position": pos,
            "dimension": dim,
            "gamemode": None if mode is None else modes.get(mode.py_int, "world default" if mode.py_int == 5 else mode.py_int),
            "xp_level": None if level is None else level.py_int,
            "inventory": read("inventory"),
            "ender_chest": read("ender_chest"),
        }

    def set_items(self, pid: str, specs: list[dict], section: str, replace: bool) -> dict:
        self._need_edit()
        if section not in ("inventory", "ender_chest"):
            raise ValueError("section must be 'inventory' or 'ender_chest'.")
        p = self._player(pid)
        order = list(range(36 if section == "inventory" else 27))
        valid = order + ([*ARMOR, "offhand"] if section == "inventory" else [])
        slots = items.apply_items(self._load_slots(p, section), specs, order, valid, self._item_builder(), replace)
        self._store_slots(p, section, slots)
        self._touch_player(pid)
        return {section: self.get_player(pid)[section]}

    def set_player(self, pid: str, position: Optional[list[float]], dimension: Optional[str], gamemode: Optional[str], xp_level: Optional[int]) -> dict:
        self._need_edit()
        p = self._player(pid)
        bedrock = self.platform == "bedrock"
        # Validate first so a bad value changes nothing.
        dim = self.dim(dimension) if dimension else None
        mode = worlds._choice(gamemode, worlds.GAMEMODES, "gamemode") if gamemode else None
        if position is not None:
            if len(position) != 3:
                raise ValueError("position must be [x, y, z].")
            x, y, z = map(float, position)
            p["Pos"] = ListTag(
                [FloatTag(x), FloatTag(y + 1.62001), FloatTag(z)] if bedrock else [DoubleTag(x), DoubleTag(y), DoubleTag(z)]
            )
            p["Motion"] = ListTag([(FloatTag if bedrock else DoubleTag)(0)] * 3)
        if dim:
            if bedrock:
                p["DimensionId"] = IntTag(BEDROCK_DIM_IDS[dim])
            elif isinstance(p.get("Dimension"), IntTag):
                p["Dimension"] = IntTag({"minecraft:overworld": 0, "minecraft:the_nether": -1, "minecraft:the_end": 1}[dim])
            else:
                p["Dimension"] = StringTag(dim)
        if mode is not None:
            # Bedrock numbers spectator 6, not 3
            p["PlayerGameMode" if bedrock else "playerGameType"] = IntTag(6 if bedrock and mode == 3 else mode)
        if xp_level is not None:
            p["PlayerLevel" if bedrock else "XpLevel"] = IntTag(int(xp_level))
        self._touch_player(pid)
        out = self.get_player(pid)
        return {k: out[k] for k in ("position", "dimension", "gamemode", "xp_level")}

    # ------------------------------------------------------------ entities

    def entities(self, dimension: str, p1: Point, p2: Point, kind: Optional[str]) -> dict:
        found = [e for _, _, e in self._entities(dimension, p1, p2, kind)]
        return {
            "total": len(found),
            "entities": [
                {"id": e.namespaced_name, "pos": [round(float(v), 2) for v in e.location]} for e in found[:200]
            ],
        }

    def _entities(self, dimension: str, p1: Point, p2: Point, kind: Optional[str]):
        dim = self.dim(dimension)
        box = self.box(dim, p1, p2, MAX_COUNT)
        want = items.namespaced(kind) if kind else None
        for cx, cz in sorted(box.chunk_locations()):
            if not self.level.has_chunk(cx, cz, dim):
                continue
            for e in self.level.get_chunk(cx, cz, dim)._native_entities:
                if all(a <= v < b for a, v, b in zip(box.min, e.location, box.max)) and want in (None, e.namespaced_name):
                    yield cx, cz, e

    def remove_entities(self, dimension: str, p1: Point, p2: Point, kind: Optional[str]) -> dict:
        def run():
            dim, chunks, total = self.dim(dimension), {}, 0
            for cx, cz, e in self._entities(dimension, p1, p2, kind):
                chunks.setdefault((cx, cz), set()).add(id(e))
                total += 1
            for (cx, cz), drop in chunks.items():
                chunk = self.level.get_chunk(cx, cz, dim)
                self.level.set_native_entites(cx, cz, dim, [e for e in chunk._native_entities if id(e) not in drop])
            return {"removed": total}

        return self._edit(run)

    def spawn(self, dimension: str, kind: str, pos: list[float], nbt: Optional[str]) -> dict:
        def run():
            dim = self.dim(dimension)
            x, y, z = map(float, pos)
            block = tuple(int(np.floor(v)) for v in (x, y, z))
            self._ensure_chunks(dim, self.box(dim, block, block, 1), False)
            cx, cz = block[0] >> 4, block[2] >> 4
            tag = from_snbt(nbt) if nbt else CompoundTag()
            if not isinstance(tag, CompoundTag):
                raise ValueError("nbt must be an SNBT compound.")
            ns, _, base = items.namespaced(kind).partition(":")
            known = self.platform != "bedrock" or ns != "minecraft" or mobs.complete(base, tag)
            current = list(self.level.get_chunk(cx, cz, dim)._native_entities)
            self.level.set_native_entites(cx, cz, dim, [*current, Entity(ns, base, x, y, z, NamedTag(tag))])
            if self.platform == "bedrock" and self.version >= (1, 18, 30):
                # Without this marker Amulet silently skips entities, e.g. in new chunks.
                misc = self.level.get_chunk(cx, cz, dim).misc
                misc.setdefault("bedrock_chunk_data", ChunkData())[b"digp"] = b""
            result = {"spawned": f"{ns}:{base}", "pos": [x, y, z]}
            if not known:
                result["warning"] = "Unknown health for this entity. If it is a mob it may load with too little; check the id."
            return result

        return self._edit(run)

    # ------------------------------------------------------------ settings and raw NBT

    def _settings_root(self) -> CompoundTag:
        root = self.wrapper.root_tag.compound
        return root if self.platform == "bedrock" else root["Data"]

    def set_settings(self, changes: dict[str, Any]) -> dict:
        self._need_edit()
        root = self._settings_root()
        aliases = {"name": "LevelName", "gamemode": "GameType", "difficulty": "Difficulty", "time": "Time" if self.platform == "bedrock" else "DayTime"}
        jobs = []
        for key, value in changes.items():
            if key == "spawn":
                if "SpawnX" not in root:
                    raise ValueError("This world stores its spawn differently; use get_nbt/set_nbt on target 'level'.")
                jobs += [(root, k, IntTag(int(v))) for k, v in zip(("SpawnX", "SpawnY", "SpawnZ"), value, strict=True)]
                continue
            if key == "gamemode" and isinstance(value, str):
                value = worlds._choice(value, worlds.GAMEMODES, "gamemode")
            if key == "difficulty" and isinstance(value, str):
                value = worlds._choice(value, worlds.DIFFICULTIES, "difficulty")
            path = aliases.get(key, key)
            head, _, last = path.rpartition(".")
            parent = get_path(root, head)
            if not isinstance(parent, CompoundTag) or last not in parent:
                near = difflib.get_close_matches(last, list(parent.keys()), 6, 0.4)
                raise ValueError(f"No setting '{path}'. Similar: {near}. Use set_nbt to add a new one.")
            jobs.append((parent, last, coerce(value, parent[last])))
        for parent, last, tag in jobs:
            parent[last] = tag
        self._dirty_root = True
        return {"changed": {k: v.to_snbt() for _, k, v in jobs}}

    def _target(self, target: str, dimension: str):
        """Return (root compound, function that records the change)."""
        kind, _, rest = target.partition(":")
        if kind == "level":
            return self._settings_root(), lambda: setattr(self, "_dirty_root", True)
        if kind == "player":
            return self._player(rest), lambda: self._touch_player(rest)
        if kind == "block":
            try:
                pos = tuple(int(v) for v in rest.split(","))
                assert len(pos) == 3
            except (ValueError, AssertionError):
                raise ValueError("Use target 'block:x,y,z'.") from None
            chunk, block, be = self._block_at(dimension, pos)
            if be is None:
                raise ValueError(f"{block_text(block)} at {rest} has no block data.")
            be = copy.deepcopy(be)
            return be.nbt.compound, lambda: self._put_block_entity(chunk, pos, block, be)
        raise ValueError("target must be 'level', 'player:<id>' or 'block:x,y,z'.")

    def get_nbt(self, target: str, path: str, dimension: str) -> dict:
        root, _ = self._target(target, dimension)
        text = get_path(root, path).to_snbt()
        if len(text) > 20_000:
            tag = get_path(root, path)
            return {"too_long": len(text), "keys": list(tag.keys()) if isinstance(tag, CompoundTag) else len(tag), "hint": "Give a longer path."}
        return {"snbt": text}

    def set_nbt(self, target: str, path: str, snbt: Optional[str], dimension: str) -> dict:
        if not path:
            raise ValueError("path is required.")

        def run():
            root, done = self._target(target, dimension)
            head, _, last = path.rpartition(".")
            parent = get_path(root, head)
            key: Any = int(last) if isinstance(parent, ListTag) else last
            if snbt is None:
                _step(parent, last, path)
                del parent[key]
            else:
                parent[key] = from_snbt(snbt)
            done()
            return {"path": path, "value": None if snbt is None else parent[key].to_snbt()}

        return self._edit(run)
