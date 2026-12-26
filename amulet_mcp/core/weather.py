"""Age a build: moss low down, cracks, hanging vines and stones missing from the top."""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np

from amulet_mcp.core.paint import noise

MOSSY = {
    "stone_bricks": "mossy_stone_bricks", "cobblestone": "mossy_cobblestone", "stone_brick_stairs": "mossy_stone_brick_stairs",
    "stone_brick_slab": "mossy_stone_brick_slab", "stone_brick_wall": "mossy_stone_brick_wall", "cobblestone_stairs": "mossy_cobblestone_stairs",
    "stone_stairs": "mossy_cobblestone_stairs", "cobblestone_slab": "mossy_cobblestone_slab", "cobblestone_wall": "mossy_cobblestone_wall",
}  # fmt: skip
CRACKED = {
    "stone_bricks": "cracked_stone_bricks", "deepslate_bricks": "cracked_deepslate_bricks", "deepslate_tiles": "cracked_deepslate_tiles",
    "nether_bricks": "cracked_nether_bricks", "nether_brick": "cracked_nether_bricks", "polished_blackstone_bricks": "cracked_polished_blackstone_bricks",
}  # fmt: skip
STONE = set(MOSSY) | set(CRACKED) | set(CRACKED.values()) | {
    "mossy_stone_bricks", "mossy_cobblestone", "stone", "andesite", "polished_andesite", "granite", "diorite", "cobbled_deepslate", "polished_deepslate",
    "deepslate", "tuff", "tuff_bricks", "brick_block", "bricks", "calcite", "sandstone", "blackstone",
}  # fmt: skip
HEAVY = ("_log", "chest", "barrel", "lantern")


def _patchy(P: np.ndarray, seed: int, size: float = 4.0) -> np.ndarray:
    """0..1, smooth over a few blocks, so moss grows in patches instead of speckles."""
    q = P / size
    i = np.floor(q).astype(int)
    f = q - i
    f = f * f * (3 - 2 * f)
    total = 0.0
    for a in (0, 1):
        for b in (0, 1):
            for c in (0, 1):
                w = (f[:, 0] if a else 1 - f[:, 0]) * (f[:, 1] if b else 1 - f[:, 1]) * (f[:, 2] if c else 1 - f[:, 2])
                total = total + w * noise(i[:, 0] + a, i[:, 1] + b, i[:, 2] + c, seed)
    return total


def _split(text: str) -> tuple[str, str]:
    name, _, props = text.partition("[")
    return name.removeprefix("java:").removeprefix("minecraft:"), f"[{props}" if props else ""


def wear(cells: dict, moss: float = 0.0, cracks: float = 0.0, vines: float = 0.0, missing: float = 0.0, seed: int = 0, free: Optional[Callable] = None) -> dict:
    """A copy of cells with age on it. Mixes are left as they are apart from their moss and cracks."""
    if not cells:
        return {}
    out = dict(cells)
    P = np.array(list(cells), float)
    lo, hi = P[:, 1].min(), P[:, 1].max()
    low = 1 - (P[:, 1] - lo) / max(1.0, hi - lo)  # 1 at the foot, 0 at the top
    X, Y, Z = P.astype(int).T
    damp = _patchy(P, seed + 1) * 0.6 + noise(X, Y, Z, seed + 2) * 0.4
    roll = noise(X, Y, Z, seed + 3)
    is_air = lambda p: p not in out or _split(out[p])[0] == "air"
    for n, (pos, text) in enumerate(cells.items()):
        if "%" in text or ">" in text:
            text = _pick(text, pos, lo, hi, seed)
        name, props = _split(text)
        new = None
        if name in MOSSY and damp[n] < moss * (0.35 + 0.65 * low[n] ** 1.5):
            new = MOSSY[name]
        elif name in CRACKED and roll[n] < cracks * 0.6:
            new = CRACKED[name]
        if new:
            out[pos] = ("java:" if text.startswith("java:") else "") + new + props
    if missing:
        tops = [p for p in cells if _split(out[p])[0] in STONE and is_air((p[0], p[1] + 1, p[2]))]
        exposed = [p for p in tops if p[1] > lo + 3 and sum(is_air((p[0] + a, p[1], p[2] + b)) for a, b in ((1, 0), (-1, 0), (0, 1), (0, -1))) >= 2]
        if exposed:
            E = np.array(exposed)
            for p, r in zip(exposed, noise(*E.T, seed + 4)):
                if r < missing * 0.5:
                    del out[p]
    if vines:
        faces = {(0, 1): "north", (0, -1): "south", (1, 0): "west", (-1, 0): "east"}  # the side of the vine that clings
        starts = [
            ((x + a, y, z + b), cling) for (x, y, z), t in cells.items() if (x, y, z) in out and _split(out[x, y, z])[0] in STONE and not out[x, y, z].endswith("]")
            for (a, b), cling in faces.items() if (x + a, y, z + b) not in cells and y > lo + 2
        ]  # fmt: skip
        if starts:
            S = np.array([p for p, _ in starts], float)
            grow = _patchy(S, seed + 5, 5.0) * 0.5 + noise(*S.astype(int).T, seed + 6) * 0.5
            limit = np.quantile(grow, min(1.0, vines * 0.12))
            hang = noise(*S.astype(int).T, seed + 7)
            chosen: dict = {}
            for (p, cling), g, h in zip(starts, grow, hang):
                if g <= limit:
                    for k in range(1 + int(h * 7)):
                        q = (p[0], p[1] - k, p[2])
                        if q in cells or q[1] < lo:
                            break
                        chosen.setdefault(q, f"java:vine[{cling}=true]")
            if free is not None and chosen:
                ok = free(np.array(list(chosen), np.int32))
                stop: set = set()
                for (q, t), good in sorted(zip(chosen.items(), ok), key=lambda v: -v[0][0][1]):
                    if not good or (q[0], q[1] + 1, q[2]) in stop:
                        stop.add(q)
                    else:
                        out[q] = t
            else:
                out.update(chosen)
    return out


def _pick(text: str, pos, lo: float, hi: float, seed: int) -> str:
    """The block a mix gives at one place, so that aged parts can still be told apart block by block."""
    from amulet_mcp.core.paint import Paint

    p = _PAINTS.get(text) or _PAINTS.setdefault(text, Paint(text, 0))
    x, y, z = (np.array([v]) for v in pos)
    return p.blocks[int(p.pick(x, y, z, int(lo), int(hi))[0])]


_PAINTS: dict = {}
