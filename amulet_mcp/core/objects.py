"""Named parts of a build that remember their blocks, settings, parent and what they replaced.

Records are never changed in place: every edit makes a new one, so undo only has to put old ones back.
They are kept in objects/<world>.json beside the backups, and written when the world is saved.
"""

from __future__ import annotations

import base64
import json
import os
import re
import zlib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from amulet.api.block import Block

from amulet_mcp.geometry import parts
from amulet_mcp.geometry import solids
from amulet_mcp.core import weather
from amulet_mcp.core import worlds
from amulet_mcp.core.paint import Paint

SIDES = ["south", "west", "north", "east"]  # clockwise from above, a quarter turn each
LIMIT = 2_000_000


@dataclass(frozen=True)
class Cells:
    """Positions (N x 3) with an index into a list of block texts."""

    pos: np.ndarray
    ids: np.ndarray
    palette: list[str]

    @staticmethod
    def of(pos, texts: list[str]) -> "Cells":
        palette = list(dict.fromkeys(texts))
        index = {t: i for i, t in enumerate(palette)}
        return Cells(np.array(pos, np.int32).reshape(-1, 3), np.array([index[t] for t in texts], np.int32), palette)

    def take(self, mask) -> "Cells":
        return Cells(self.pos[mask], self.ids[mask], self.palette)

    def dump(self) -> dict:
        pack = lambda a: base64.b64encode(zlib.compress(a.astype("<i4").tobytes())).decode()
        return {"pos": pack(self.pos), "ids": pack(self.ids), "palette": self.palette}

    @staticmethod
    def load(d: dict) -> "Cells":
        read = lambda s: np.frombuffer(zlib.decompress(base64.b64decode(s)), "<i4")
        return Cells(read(d["pos"]).reshape(-1, 3), read(d["ids"]), d["palette"])


@dataclass(frozen=True)
class Obj:
    id: str
    kind: str  # a part name from parts.py, "captured", or "group" (holds others, no blocks of its own)
    dimension: str
    origin: tuple[int, int, int]
    facing: str
    cells: Cells
    under: Cells  # what was there before; captured objects leave air
    parent: Optional[str] = None
    params: dict = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    anchors: dict = field(default_factory=dict)  # offsets from origin
    wear: dict = field(default_factory=dict)  # weathering, done again whenever the part is rebuilt


def o_empty(family: list[Obj]) -> bool:
    return not any(len(o.cells.pos) for o in family)


def file_for(path: str) -> Path:
    base = Path(os.environ.get("AMULET_MCP_OBJECTS") or worlds.BACKUPS.parent / "objects")
    return base / f"{worlds._slug(path)}.json"


def _keys(pos: np.ndarray) -> np.ndarray:
    p = pos.astype(np.int64) + (1 << 25, 1 << 11, 1 << 25)
    return p[:, 0] << 38 | p[:, 2] << 12 | p[:, 1]


class Objects:
    def __init__(self, world):
        self.w = world
        self.all: dict[str, Obj] = {}
        self.file = file_for(world.path)
        self.dirty = False
        self.skipped = 0
        if self.file.is_file():
            for d in json.loads(self.file.read_text(encoding="utf-8")):
                d.update(cells=Cells.load(d["cells"]), under=Cells.load(d["under"]), origin=tuple(d["origin"]), tags=tuple(d["tags"]))
                self.all[d["id"]] = Obj(**d)

    def save(self) -> None:
        if not self.dirty:
            return
        out = []
        for o in self.all.values():
            d = {k: getattr(o, k) for k in o.__dataclass_fields__}
            out.append({**d, "cells": o.cells.dump(), "under": o.under.dump()})
        self.file.parent.mkdir(parents=True, exist_ok=True)
        temp = self.file.with_suffix(".tmp")
        temp.write_text(json.dumps(out), encoding="utf-8")
        temp.replace(self.file)
        self.dirty = False

    # ------------------------------------------------------------ looking things up

    def get(self, id: str) -> Obj:
        if id not in self.all:
            raise ValueError(f"No object '{id}'. There are: {', '.join(self.all) or 'none yet'}.")
        return self.all[id]

    def family(self, id: str) -> list[Obj]:
        """The object and everything below it."""
        out = [self.get(id)]
        for o in out:
            out += [c for c in self.all.values() if c.parent == o.id]
        return out

    def box(self, o: Obj):
        """Lowest and highest corner; a group's covers its members."""
        pos = [f.cells.pos for f in ([o] if len(o.cells.pos) else self.family(o.id)) if len(f.cells.pos)]
        if not pos:
            return np.array(o.origin), np.array(o.origin)
        return np.min([p.min(0) for p in pos], 0), np.max([p.max(0) for p in pos], 0)

    def select(self, target) -> list[Obj]:
        """An id with everything below it, 'tag:name', or a list of those."""
        if not isinstance(target, str):
            return list({o.id: o for t in target for o in self.select(t)}.values())
        if not target.startswith("tag:"):
            return self.family(target)
        found = [o for o in self.all.values() if target[4:] in o.tags]
        if not found:
            raise ValueError(f"Nothing is tagged '{target[4:]}'. Tags: {sorted({t for o in self.all.values() for t in o.tags})}.")
        return found

    def anchors(self, o: Obj) -> dict[str, list[int]]:
        lo, hi = self.box(o)
        x, y, z = ((lo + hi) // 2).tolist()
        out = {
            "origin": list(o.origin), "center": [x, y, z], "top": [x, int(hi[1]) + 1, z], "bottom": [x, int(lo[1]), z],
            "west": [int(lo[0]) - 1, int(lo[1]), z], "east": [int(hi[0]) + 1, int(lo[1]), z],
            "north": [x, int(lo[1]), int(lo[2]) - 1], "south": [x, int(lo[1]), int(hi[2]) + 1],
        }  # fmt: skip
        return {**out, **{k: [a + b for a, b in zip(o.origin, v)] for k, v in o.anchors.items()}}

    def place(self, at: Any, offset=(0, 0, 0)) -> tuple[int, int, int]:
        """[x, y, z], or 'object.anchor'."""
        if isinstance(at, str):
            id, _, name = at.rpartition(".")
            points = self.anchors(self.get(id or name))
            name = name if id else "origin"
            if name not in points:
                raise ValueError(f"'{id}' has no anchor '{name}'. It has: {', '.join(points)}.")
            at = points[name]
        return tuple(int(a) + int(b) for a, b in zip(at, offset))

    def summary(self, o: Obj, check: bool = False) -> dict:
        lo, hi = self.box(o)
        out = {
            "id": o.id, "kind": o.kind, "parent": o.parent, "origin": list(o.origin), "facing": o.facing,
            "from": lo.tolist(), "to": hi.tolist(), "blocks": len(o.cells.pos),
        }  # fmt: skip
        out.update({k: v for k, v in (("tags", list(o.tags)), ("params", o.params), ("anchors", sorted(o.anchors))) if v})
        if check:
            out["changed_since"] = len(self.changed(o))
        return out

    def list(self, target: Optional[str], check: bool) -> dict:
        chosen = self.select(target) if target else list(self.all.values())
        return {"objects": [self.summary(o, check) for o in chosen]}

    # ------------------------------------------------------------ blocks

    def _live(self, dim: str, pos: np.ndarray):
        """Current universal blocks at these positions, with containers and other extra data."""
        blocks, extras = np.empty(len(pos), object), {}
        air = Block("universal_minecraft", "air")
        blocks[:] = air
        for cx, cz in np.unique(pos[:, [0, 2]] >> 4, axis=0).tolist():
            if not self.w.level.has_chunk(cx, cz, dim):
                continue
            chunk = self.w.level.get_chunk(cx, cz, dim)
            here = np.nonzero((pos[:, 0] >> 4 == cx) & (pos[:, 2] >> 4 == cz))[0]
            p = pos[here]
            y0, y1 = int(p[:, 1].min()), int(p[:, 1].max()) + 1
            ids = np.array(chunk.blocks[0:16, y0:y1, 0:16])[p[:, 0] & 15, p[:, 1] - y0, p[:, 2] & 15]
            for v in np.unique(ids):
                blocks[here[ids == v]] = chunk.block_palette[int(v)]
            for i, loc in zip(here.tolist(), map(tuple, p.tolist())):
                if loc in chunk.block_entities:
                    extras[i] = chunk.block_entities[loc]
        return blocks, extras

    def _texts(self, blocks) -> list[str]:
        from amulet_mcp.core.engine import block_text

        cache: dict = {}
        return [cache.get(b) or cache.setdefault(b, block_text(self.w._native(b))) for b in blocks]

    def _write(self, dim: str, pos: np.ndarray, blocks, extras: dict, create: bool = False) -> None:
        if not len(pos):
            return
        if len(pos) > LIMIT:
            raise ValueError(f"That is {len(pos):,} blocks; the limit for one object is {LIMIT:,}.")
        lo, hi = pos.min(0).tolist(), pos.max(0).tolist()
        self.w.box(dim, lo, hi, 1 << 62)  # checks the height
        for cx, cz in np.unique(pos[:, [0, 2]] >> 4, axis=0).tolist():
            here = np.nonzero((pos[:, 0] >> 4 == cx) & (pos[:, 2] >> 4 == cz))[0]
            p = pos[here]
            self.w.touched.add_points(dim, cx, cz, p)
            self.w._ensure_chunks(dim, self.w.box(dim, tuple(p[0].tolist()), tuple(p[0].tolist()), 1), create)
            chunk = self.w.level.get_chunk(cx, cz, dim)
            y0, y1 = int(p[:, 1].min()), int(p[:, 1].max()) + 1
            ids = np.array(chunk.blocks[0:16, y0:y1, 0:16])
            number: dict = {}
            new = [number[b] if b in number else number.setdefault(b, chunk.block_palette.get_add_block(b)) for b in blocks[here]]
            ids[p[:, 0] & 15, p[:, 1] - y0, p[:, 2] & 15] = new
            chunk.blocks[0:16, y0:y1, 0:16] = ids
            for i, loc in zip(here.tolist(), map(tuple, p.tolist())):
                if loc in chunk.block_entities:
                    del chunk.block_entities[loc]
                if i in extras:
                    chunk.block_entities[loc] = extras[i].new_at_location(*loc)
            chunk.changed = True

    def _resolve(self, cells: Cells):
        done = [self.w.resolve(t) for t in cells.palette]
        blocks = np.empty(len(cells.ids), object)
        for i, (b, _) in enumerate(done):
            blocks[cells.ids == i] = b
        extras = {i: done[k][1] for i, k in enumerate(cells.ids.tolist()) if done[k][1] is not None}
        return blocks, extras

    def changed(self, o: Obj) -> list[list]:
        """Blocks that are no longer what the object placed. Details such as fence joins are ignored."""
        if not len(o.cells.pos):
            return []
        blocks, _ = self._live(o.dimension, o.cells.pos)
        name = lambda t: t.partition("[")[0]
        return [
            [*p, name(now)] for p, i, now in zip(o.cells.pos.tolist(), o.cells.ids.tolist(), self._texts(blocks))
            if name(o.cells.palette[i]) != name(now)
        ]  # fmt: skip

    def _owned(self, dim: str, skip: set[str]) -> np.ndarray:
        got = [_keys(o.cells.pos) for o in self.all.values() if o.dimension == dim and o.id not in skip]
        return np.concatenate(got) if got else np.empty(0, np.int64)

    def _turn(self, pos: np.ndarray, blocks, quarter: int, mirror: str):
        """Mirror, then turn clockwise about 0,0."""
        m = np.diag([-1 if mirror == "x" else 1, 1, -1 if mirror == "z" else 1])
        for _ in range(quarter % 4):
            m = np.array([[0, 0, -1], [0, 1, 0], [1, 0, 0]]) @ m
        if (m == np.eye(3)).all():
            return pos, blocks
        full = np.eye(4)
        full[:3, :3] = m
        cache: dict = {}
        turned = np.empty(len(blocks), object)
        for i, b in enumerate(blocks):
            if b not in cache:
                cache[b] = self.w.level.translation_manager.transform_universal_block(b, full)
            turned[i] = cache[b]
        return pos @ m.T, turned

    def _put(self, o: Obj, pos, blocks, extras, overwrite: bool, create: bool) -> Obj:
        """Place blocks for o, remembering what they cover. Other objects keep their blocks unless overwrite."""
        kept = np.ones(len(pos), bool)
        if not overwrite:
            kept = ~np.isin(_keys(pos), self._owned(o.dimension, {o.id}))
        if not kept.any():
            raise ValueError(f"'{o.id}' would be completely inside other objects. Pick another place.")
        if any(not kept[i] for i in extras):
            raise ValueError(f"A container or similar block of '{o.id}' would land inside another object. Pick another place.")
        self.skipped += int((~kept).sum())
        order = np.nonzero(kept)[0]
        extras = {n: extras[i] for n, i in enumerate(order.tolist()) if i in extras}
        pos, blocks = np.asarray(pos)[order], blocks[order]
        before, _ = self._live(o.dimension, pos)
        self._write(o.dimension, pos, blocks, extras, create)
        if overwrite:
            taken = _keys(pos)
            for other in list(self.all.values()):
                if other.id != o.id and other.dimension == o.dimension:
                    lost = np.isin(_keys(other.cells.pos), taken)
                    if lost.all():
                        raise ValueError(f"This would cover all of '{other.id}'. Remove that object first.")
                    if lost.any():
                        self._set(replace(other, cells=other.cells.take(~lost), under=other.under.take(~np.isin(_keys(other.under.pos), taken))))
        return replace(o, cells=Cells.of(pos, self._texts(blocks)), under=Cells.of(pos, self._texts(before)))

    def _lift(self, o: Obj) -> None:
        """Put back what was there before the object."""
        self._write(o.dimension, o.under.pos, *self._resolve(o.under))

    def _set(self, o: Obj) -> None:
        self.all[o.id] = o

    def _run(self, fn):
        """One undo step covering both blocks and records."""
        before = dict(self.all)
        self.skipped = 0
        try:
            result = self.w._edit(fn)
        except BaseException:
            self.all = before
            raise
        self.dirty = True
        if self.skipped:
            result["skipped"] = f"{self.skipped} block(s) were left out because other objects own those places."
        return result

    def _new_id(self, id: str) -> str:
        if not re.fullmatch(r"[\w-]+", id):
            raise ValueError("An object id may only use letters, digits, _ and -.")
        if id in self.all:
            raise ValueError(f"There already is an object '{id}'.")
        return id

    # ------------------------------------------------------------ edits

    def _ground(self, o: Obj) -> Callable[[int, int], int]:
        """First free height at a part's own x, z, counted from its origin. Trees, plants and water do not count as ground."""
        bounds = self.w.level.bounds(o.dimension)
        known: dict = {}

        def look(x: int, z: int) -> int:
            if (x, z) not in known:
                at = self._turn(np.array([[x, 0, z]]), [], SIDES.index(o.facing), "none")[0][0] + o.origin
                y0, y1 = max(int(bounds.min_y), o.origin[1] - 64), min(int(bounds.max_y), o.origin[1] + 64)
                column = np.array([[at[0], y, at[2]] for y in range(y1 - 1, y0 - 1, -1)], np.int32)
                blocks, _ = self._live(o.dimension, column)
                known[x, z] = next((y1 - n - o.origin[1] for n, b in enumerate(blocks) if self._firm(b)), 0)
            return known[x, z]

        return look

    def _firm(self, block: Block) -> bool:
        name, props = self.w.joins.java(block)
        return solids.opaque(name, props) and not re.search(r"_log$|_wood$|_stem$", name)

    def _generate(self, o: Obj, seed: int):
        made = parts.generate(o.kind, o.params, self._ground(o))
        if o.wear:
            made = weather.wear(made, **o.wear)
        pos = np.array(list(made), np.int32)
        blocks, extras = np.empty(len(pos), object), {}
        texts = np.array(list(made.values()), object)
        for text in dict.fromkeys(texts.tolist()):
            here = np.nonzero(texts == text)[0]
            paint, options = self.w.paint(text, seed)
            # Mixes are worked out in the part's own space, so it looks the same wherever it stands.
            choice = paint.pick(*pos[here].T, int(pos[:, 1].min()), int(pos[here][:, 1].max()))
            for i, (block, extra) in enumerate(options):
                blocks[here[choice == i]] = block
                if extra is not None:
                    extras.update((n, extra) for n in here[choice == i].tolist())
        pos, blocks = self._turn(pos, blocks, SIDES.index(o.facing), "none")
        return pos + np.array(o.origin, np.int32), blocks, extras

    def create(self, id: str, kind: str, at, offset, facing: str, params: dict, parent: Optional[str], tags: list[str], dimension: str, overwrite: bool, create: bool) -> dict:
        self._new_id(id)
        if parent:
            self.get(parent)
        none = Cells.of([], [])
        o = Obj(id, kind, self.w.dim(dimension), self.place(at, offset), facing, none, none, parent, dict(params), tuple(tags))

        def run():
            self._set(self._put(o, *self._generate(o, 0), overwrite, create))
            return self.summary(self.all[id])

        return self._run(run)

    def define(self, id: str, p1, p2, parent: Optional[str], tags: list[str], anchors: dict, facing: str, ignore: list[str], dimension: str) -> dict:
        self._new_id(id)
        if parent:
            self.get(parent)
        dim = self.w.dim(dimension)
        box = self.w.box(dim, p1, p2, 8_000_000)
        grid, palette = self.w.grid(dim, box)
        pos = np.argwhere(grid != 0).astype(np.int32)
        texts = self._texts([palette[i] for i in grid[tuple(pos.T)]]) if len(pos) else []
        pos = pos + np.array(box.min, np.int32)
        skip = {self.w.parse_block(b).namespaced_name for b in ignore}
        keep = np.array([t.partition("[")[0] not in skip for t in texts], bool)
        keep &= ~np.isin(_keys(pos), self._owned(dim, set())) if len(pos) else True
        if not keep.any():
            raise ValueError("There are no free blocks in that region: it is air, ignored, or already part of other objects.")
        cells = Cells.of(pos[keep], [t for t, k in zip(texts, keep) if k])
        lo, hi = cells.pos.min(0), cells.pos.max(0)
        origin = (int(lo[0] + hi[0]) // 2, int(lo[1]), int(lo[2] + hi[2]) // 2)
        under = Cells(cells.pos, np.zeros(len(cells.pos), np.int32), ["minecraft:air"])
        rel = {k: [a - b for a, b in zip(v, origin)] for k, v in anchors.items()}

        def run():
            self._set(Obj(id, "captured", dim, origin, facing, cells, under, parent, {}, tuple(tags), rel))
            return self.summary(self.all[id])

        return self._run(run)

    def edit(self, id: str, params: dict, parent: Optional[str], tags: Optional[list[str]], anchors: dict, discard: bool, overwrite: bool) -> dict:
        o = self.get(id)
        if parent is not None:
            if parent and self.get(parent).id in {f.id for f in self.family(id)}:
                raise ValueError("An object cannot be placed under itself.")
            o = replace(o, parent=parent or None)
        if tags is not None:
            o = replace(o, tags=tuple(tags))
        if anchors:
            o = replace(o, anchors={**o.anchors, **{k: [a - b for a, b in zip(v, o.origin)] for k, v in anchors.items()}})
        if params:
            if o.kind in ("captured", "group"):
                raise ValueError(f"'{id}' was not made from a part, so it has no settings. Use restyle_object, move_object or the block tools.")
            changed = self.changed(o)
            if changed and not discard:
                raise ValueError(
                    f"{len(changed)} block(s) of '{id}' were changed by hand and rebuilding would undo that, e.g. {changed[:5]}. "
                    "Pass discard_changes=true to rebuild anyway."
                )
        new = replace(o, params={**o.params, **params})

        def run():
            if params:
                self._lift(o)
                self._set(self._put(new, *self._generate(new, 0), overwrite, False))
            else:
                self._set(new)
            return self.summary(self.all[id])

        return self._run(run)

    def move(self, id: str, to, by, rotation: int) -> dict:
        root = self.get(id)
        shift = np.array(self.place(to), np.int32) - np.array(root.origin, np.int32) if to is not None else np.zeros(3, np.int32)
        shift = shift + np.array(by, np.int32)
        family = self.family(id)
        if o_empty(family):
            raise ValueError(f"'{id}' has nothing in it.")

        def run():
            # Pick everything up before putting anything down, so parts may slide over their old places.
            lifted = [(o, self._live(o.dimension, o.cells.pos)) for o in family]
            for o in reversed(family):
                self._lift(o)
                del self.all[o.id]
            for o, (blocks, extras) in lifted:
                self._set(self._shifted(o, o.id, blocks, extras, root.origin, shift, rotation // 90, "none", o.parent))
            return {"moved": [self.summary(self.all[o.id]) for o in family]}

        return self._run(run)

    def _shifted(self, o: Obj, id: str, blocks, extras, pivot, shift, quarter: int, mirror: str, parent) -> Obj:
        about = np.array(pivot, np.int32)
        pos, blocks = self._turn(o.cells.pos - about, blocks, quarter, mirror)
        spot = lambda v: tuple(int(n) for n in self._turn(np.array([v]), [], quarter, mirror)[0][0]) if quarter % 4 or mirror != "none" else tuple(v)
        origin = tuple(int(a + b + c) for a, b, c in zip(spot([a - b for a, b in zip(o.origin, pivot)]), pivot, shift))
        kind, params = (o.kind, o.params) if mirror == "none" else ("captured", {})
        facing = SIDES[(SIDES.index(o.facing) + quarter) % 4]
        if mirror == ("x" if o.facing in ("east", "west") else "z"):
            facing = SIDES[(SIDES.index(facing) + 2) % 4]
        if o.kind == "group":
            return replace(o, id=id, origin=origin, facing=facing, parent=parent, anchors={k: list(spot(v)) for k, v in o.anchors.items()})
        new = replace(o, id=id, kind=kind, params=params, origin=origin, facing=facing, parent=parent, anchors={k: list(spot(v)) for k, v in o.anchors.items()})
        return self._put(new, pos + about + shift, blocks, extras, False, False)

    def copy(self, id: str, new_id: str, to, by, rotation: int, mirror: str, count: int) -> dict:
        root = self.get(id)
        family = self.family(id)
        first = np.array(self.place(to), np.int32) - np.array(root.origin, np.int32) if to is not None else np.zeros(3, np.int32)
        if to is None and not any(by):
            raise ValueError("Say where the copy goes with to or by.")

        def run():
            live = [self._live(o.dimension, o.cells.pos) for o in family]
            made = []
            for n in range(1, count + 1):
                base = new_id if count == 1 else f"{new_id}_{n}"
                # With "to", the first copy lands there and "by" is the step between copies.
                shift = first + np.array(by, np.int32) * (n - 1 if to is not None else n)
                names = {o.id: self._new_id(base if o is root else f"{base}_{o.id}") for o in family}
                for o, (blocks, extras) in zip(family, live):
                    parent = names.get(o.parent, o.parent)
                    self._set(self._shifted(o, names[o.id], blocks, extras, root.origin, shift, rotation // 90, mirror, parent))
                    made.append(self.summary(self.all[names[o.id]]))
            return {"copies": made}

        return self._run(run)

    def remove(self, id: str, keep_blocks: bool) -> dict:
        family = self.family(id)

        def run():
            for o in reversed(family):
                if not keep_blocks:
                    self._lift(o)
                del self.all[o.id]
            return {"removed": [o.id for o in family], "blocks_kept": keep_blocks}

        return self._run(run)

    def group(self, id: str, members: list[str], tags: list[str]) -> dict:
        """Put objects under one name, so they move, copy, restyle and go together."""
        self._new_id(id)
        chosen = self.select(members)
        inside = {o.id for o in chosen}
        tops = [o for o in chosen if o.parent not in inside]
        if len({o.dimension for o in tops}) > 1:
            raise ValueError("Those objects are in different dimensions.")
        none = Cells.of([], [])

        def run():
            boxes = [self.box(o) for o in tops]
            lo, hi = np.min([b[0] for b in boxes], 0), np.max([b[1] for b in boxes], 0)
            origin = (int(lo[0] + hi[0]) // 2, int(lo[1]), int(lo[2] + hi[2]) // 2)
            self._set(Obj(id, "group", tops[0].dimension, origin, "south", none, none, None, {}, tuple(tags)))
            for o in tops:
                self._set(replace(o, parent=id))
            return {**self.summary(self.all[id]), "members": [o.id for o in tops]}

        return self._run(run)

    def weather(self, target, moss: float, cracks: float, vines: float, missing: float, seed: int) -> dict:
        """Age objects. Parts remember it, so a later edit_object keeps the look."""
        chosen = [o for o in self.select(target) if len(o.cells.pos)]
        amounts = {"moss": moss, "cracks": cracks, "vines": vines, "missing": missing, "seed": seed}

        def run():
            total = 0
            for o in chosen:
                blocks, extras = self._live(o.dimension, o.cells.pos)
                texts = self._texts(blocks)
                was = {tuple(p): t for p, t in zip(o.cells.pos.tolist(), texts)}
                now = weather.wear(was, **amounts, free=lambda pos: self._empty(o.dimension, pos))
                fresh = {p: t for p, t in now.items() if was.get(p) != t}
                gone = [p for p in was if p not in now]
                if gone:
                    here = np.array(gone, np.int32)
                    back = Cells(o.under.pos, o.under.ids, o.under.palette).take(np.isin(_keys(o.under.pos), _keys(here)))
                    self._write(o.dimension, here, *self._resolve(Cells.of(here, ["minecraft:air"] * len(here))))
                    self._write(o.dimension, back.pos, *self._resolve(back))
                cells = o.cells.take(~np.isin(_keys(o.cells.pos), _keys(np.array(gone, np.int32)))) if gone else o.cells
                under = o.under.take(~np.isin(_keys(o.under.pos), _keys(np.array(gone, np.int32)))) if gone else o.under
                wear = amounts if o.kind in parts.PARTS else {}
                bare = replace(o, cells=cells, under=under, wear=wear)
                self._set(bare)
                if fresh:
                    spots = np.array(list(fresh), np.int32)
                    before, _ = self._live(o.dimension, spots)
                    made, more = self._resolve(Cells.of(spots, list(fresh.values())))
                    self._write(o.dimension, spots, made, more)
                    new = ~np.isin(_keys(spots), _keys(cells.pos))
                    old_under = [under.palette[i] for i in under.ids]
                    pos = np.vstack([cells.pos, spots[new]])
                    self._set(replace(
                        bare, cells=Cells.of(pos, self._texts(self._live(o.dimension, pos)[0])),
                        under=Cells.of(np.vstack([under.pos, spots[new]]), old_under + self._texts(before[new])),
                    ))  # fmt: skip
                total += len(fresh) + len(gone)
            return {"blocks_changed": total, "objects": [o.id for o in chosen]}

        return self._run(run)

    def _empty(self, dim: str, pos: np.ndarray) -> np.ndarray:
        blocks, _ = self._live(dim, pos)
        free = np.array([self.w.joins.java(b)[0] in solids.AIR for b in blocks], bool)
        return free & ~np.isin(_keys(pos), self._owned(dim, set()))

    def restyle(self, target, swaps: dict[str, str], seed: int) -> dict:
        """Swap materials. A plain block name keeps direction and shape properties."""
        chosen = self.select(target)
        table = {self.w.parse_block(k).namespaced_name: Paint(v, seed) for k, v in swaps.items()}

        def run():
            total = 0
            for o in chosen:
                blocks, extras = self._live(o.dimension, o.cells.pos)
                texts = np.array(self._texts(blocks), object)
                lo, hi = self.box(o)
                hit = np.zeros(len(texts), bool)
                for text in dict.fromkeys(texts.tolist()):
                    paint = table.get(text.partition("[")[0])
                    if paint is None:
                        continue
                    here = np.nonzero(texts == text)[0]
                    choice = paint.pick(*o.cells.pos[here].T, int(lo[1]), int(hi[1]))
                    for i, name in enumerate(paint.blocks):
                        blocks[here[choice == i]] = self._carry(text, name)
                    hit[here] = True
                if hit.any():
                    order = np.nonzero(hit)[0]
                    self._write(o.dimension, o.cells.pos[order], blocks[order], {n: extras[i] for n, i in enumerate(order.tolist()) if i in extras})
                    self._set(replace(o, cells=Cells.of(o.cells.pos, self._texts(blocks))))
                    total += int(hit.sum())
            return {"blocks_changed": total, "objects": [o.id for o in chosen]}

        return self._run(run)

    def _carry(self, old: str, new: str) -> Block:
        """The new block with whatever properties of the old one it shares."""
        block, _ = self.w.resolve(new)
        if "[" in new or new.startswith("java:") or "[" not in old:
            return block
        native, was = self.w.parse_block(new), self.w.parse_block(old)
        props = {**native.properties, **{k: v for k, v in was.properties.items() if k in native.properties}}
        return self.w.to_universal(Block(native.namespace, native.base_name, props))[0]
