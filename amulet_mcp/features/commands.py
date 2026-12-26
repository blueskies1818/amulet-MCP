"""Rows of command blocks from a script (see script.py), written so that they run when the game loads the world."""

from __future__ import annotations

import json
import math

import numpy as np
from amulet_nbt import ByteTag, IntTag, StringTag

from amulet_mcp.core.objects import Cells, Obj
from amulet_mcp.features import script as language
from amulet_mcp.geometry import solids

KINDS = ["command_block", "repeating_command_block", "chain_command_block"]  # in the order of Bedrock's LPCommandMode
PLAIN_NAMES = 4325  # Java 1.21.5 stores names as plain text


def layout(programs: list, at, along: str, width: int) -> list:
    """(position, kind, facing, command, title) per block. Rows snake back and forth; one empty row between programs."""
    out, row = [], 0
    ahead, back, side = ("east", "west", "south") if along == "x" else ("south", "north", "east")
    for p in programs:
        for i, command in enumerate(p.commands):
            r, c = divmod(i, width)
            turn = c == width - 1 and i < len(p.commands) - 1
            c = c if r % 2 == 0 else width - 1 - c
            dx, dz = (c, row + r) if along == "x" else (row + r, c)
            facing = side if turn else ahead if r % 2 == 0 else back
            out.append(((at[0] + dx, at[1], at[2] + dz), KINDS[2 if i else 1], facing, command, "" if i else p.title))
        row += math.ceil(len(p.commands) / width) + 1
    return out


def _data(world, ublock, ube, kind: str, command: str, title: str):
    block, be = world.from_universal(ublock, ube)
    if be is None or not hasattr(be, "nbt"):
        raise ValueError("This world's version cannot hold command blocks.")
    auto, nbt = kind != KINDS[0], be.nbt.compound
    nbt.update({"Command": StringTag(command), "auto": ByteTag(int(auto)), "TrackOutput": ByteTag(1)})
    if world.platform == "bedrock":
        nbt.update({"LPCommandMode": IntTag(KINDS.index(kind)), "LPRedstoneMode": ByteTag(int(not auto)), "CustomName": StringTag(title), "ExecuteOnFirstTick": ByteTag(1)})
    elif title:
        nbt["CustomName"] = StringTag(title if world.version >= PLAIN_NAMES else json.dumps({"text": title}, ensure_ascii=False))
    return world.to_universal(block, be)[1]


def _loader(world, id: str, lo, hi) -> list[str]:
    if world.platform == "bedrock":
        return [f"tickingarea remove {id}", f"tickingarea add {lo[0]} {lo[1]} {lo[2]} {hi[0]} {hi[1]} {hi[2]} {id}"]
    return [f"forceload add {lo[0]} {lo[2]} {hi[0]} {hi[2]}"]


def _notes(world, lo, dimension: str) -> list[str]:
    root, out = world._settings_root(), []
    cheats = root.get("commandsEnabled" if world.platform == "bedrock" else "allowCommands")
    if cheats is not None and not int(cheats):
        out.append("Cheats are off in this world, so commands may not run. Turn them on with set_world_settings.")
    if world.platform == "bedrock" and "commandblocksenabled" in root and not int(root["commandblocksenabled"]):
        out.append("Command blocks are switched off here. Turn them on with set_world_settings {'commandblocksenabled': true}.")
    spawn = [int(root[k]) for k in ("SpawnX", "SpawnZ") if k in root]
    if dimension != "minecraft:overworld" or (spawn and max(abs(spawn[0] - lo[0]), abs(spawn[1] - lo[2])) > 48):
        out.append("The machine is away from the world's spawn. It starts once a player has been near it.")
    return out


def build(world, id: str, source: str, at, along: str, width: int, keep_loaded: bool, preview: bool, overwrite: bool, dimension: str, create: bool) -> dict:
    objects, dim = world.objects, world.dim(dimension)
    at = objects.place(at)
    old = objects.all.get(id)
    if old is not None and "script" not in old.params:
        raise ValueError(f"There already is an object '{id}' that is not a command machine.")
    result = language.compile_script(source, id, world.platform, world.version)
    blocks = layout(result.programs, at, along, width)
    span = np.array([b[0] for b in blocks])
    lo, hi = span.min(0).tolist(), span.max(0).tolist()
    if keep_loaded:  # its text needs the size, which grows by one row at most
        hi[0 if along == "z" else 2] += 1
        result = language.compile_script(source, id, world.platform, world.version, _loader(world, id, lo, hi))
        blocks = layout(result.programs, at, along, width)
        span = np.array([b[0] for b in blocks])
        lo, hi = span.min(0).tolist(), span.max(0).tolist()
    heads = [b[0] for b in blocks if b[1] == KINDS[1]]
    summary: dict = {
        "id": id, "command_blocks": len(blocks) + len(result.triggers), "from": lo, "to": hi,
        "programs": [{"title": p.title, "starts_at": list(h), "blocks": len(p.commands)} for p, h in zip(result.programs, heads)],
    }  # fmt: skip
    if result.triggers:
        summary["put_a_button_on"] = [list(t[0]) for t in result.triggers]
    if preview:
        for entry, p in zip(summary["programs"], result.programs):
            entry["commands"] = p.commands
        return {"preview": True, **summary, **({"warnings": result.warnings} if result.warnings else {})}
    blocks += [(pos, KINDS[0], "up", command, title) for pos, command, title in result.triggers]
    pos = np.array([b[0] for b in blocks], np.int32)
    if len({tuple(p) for p in pos.tolist()}) < len(pos):
        raise ValueError("Two command blocks would be in the same place. Move 'when powered at' or the machine.")

    def run():
        if old is not None:
            objects._lift(old)
            del objects.all[id]
        if not overwrite:
            there, _ = objects._live(dim, pos)
            blocked = sorted({world.joins.java(b)[0] for b in set(there.tolist())} - solids.AIR)
            if blocked:
                raise ValueError(f"The place is not empty: {', '.join(blocked[:6])}. Choose air, or pass overwrite=true to replace them.")
        found = [world.resolve(f"java:{kind}[facing={facing}]") for _, kind, facing, _, _ in blocks]
        ublocks = np.empty(len(blocks), object)
        extras = {}
        for i, ((_, kind, _, command, title), (ublock, ube)) in enumerate(zip(blocks, found)):
            ublocks[i] = ublock
            extras[i] = _data(world, ublock, ube, kind, command, title)
        none = Cells.of([], [])
        o = Obj(id, "captured", dim, tuple(at), "south", none, none, None, {"script": source}, ("commands",))
        objects._set(objects._put(o, pos, ublocks, extras, overwrite, create))
        if world.platform == "java":
            # Java runs a repeating block only when the chunk lists it as due. Bedrock makes that list itself.
            for x, y, z in heads:
                chunk = world.level.get_chunk(x >> 4, z >> 4, dim)
                chunk.misc.setdefault("block_ticks", {})[(x, y, z)] = (f"minecraft:{KINDS[1]}", 1, 0)
                chunk.changed = True
        notes = [*result.warnings, *_notes(world, lo, dim)]
        return {**summary, **({"notes": notes} if notes else {})}

    return objects._run(run)

