"""Block mixes and gradients written as text.

"stone_bricks"                                   one block
"70%stone_bricks, 20%andesite, 10%cobblestone"   a random mix
"cobbled_deepslate > stone_bricks > calcite"     a gradient from the bottom up; each step may be a mix
"""

from __future__ import annotations

import re

import numpy as np


def _split(text: str, sep: str) -> list[str]:
    """Split on sep, except inside [...]."""
    parts, depth, cur = [], 0, ""
    for ch in text:
        depth += (ch == "[") - (ch == "]")
        if ch == sep and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    return [p.strip() for p in (*parts, cur)]


def parse(text: str) -> list[list[tuple[float, str]]]:
    """Steps from bottom to top, each a list of (share, block) with shares adding up to 1."""
    steps = []
    for step in _split(text, ">"):
        mix = []
        for part in _split(step, ","):
            m = re.fullmatch(r"(?:(\d+(?:\.\d+)?)\s*%\s*)?(.+)", part)
            if not m:
                raise ValueError(f"Cannot read block mix '{text}'. Use e.g. '70%stone_bricks, 30%andesite'.")
            mix.append((float(m[1]) if m[1] else 1.0, m[2]))
        total = sum(w for w, _ in mix)
        if total <= 0:
            raise ValueError(f"The shares in '{step}' add up to nothing.")
        steps.append([(w / total, b) for w, b in mix])
    return steps


def noise(X, Y, Z, seed: int) -> np.ndarray:
    """Repeatable random numbers in 0..1 that depend only on the position."""
    h = np.full(np.shape(X), (seed * 0x9E3779B1 + 0x7F4A7C15) & 0xFFFFFFFF, np.uint64)
    for v, k in ((X, 0x85EBCA6B), (Y, 0xC2B2AE35), (Z, 0x27D4EB2F)):
        h = ((h ^ (np.asarray(v, np.int64).astype(np.uint64) & 0xFFFFFFFF)) * k) & 0xFFFFFFFF
        h ^= h >> np.uint64(15)
        h = (h * 0x2C1B3C6D) & 0xFFFFFFFF
        h ^= h >> np.uint64(13)
    return h.astype(np.float64) / 2**32


class Paint:
    """Chooses one of self.blocks for every position."""

    def __init__(self, text: str, seed: int = 0):
        self.steps = parse(text)
        self.blocks = list(dict.fromkeys(b for step in self.steps for _, b in step))
        self.seed = seed

    def pick(self, X, Y, Z, ymin: int, ymax: int) -> np.ndarray:
        if len(self.blocks) == 1:
            return np.zeros(np.shape(X), int)
        level = np.zeros(np.shape(X), int)
        if len(self.steps) > 1:
            # Random dithering hides the line between one step and the next.
            t = (np.asarray(Y) - ymin + 0.5) / (ymax - ymin + 1) * len(self.steps)
            level = np.clip(np.floor(t + (noise(X, Y, Z, self.seed + 1) - 0.5) * 0.9), 0, len(self.steps) - 1).astype(int)
        roll, out = noise(X, Y, Z, self.seed), np.zeros(np.shape(X), int)
        for i, step in enumerate(self.steps):
            edges = np.cumsum([w for w, _ in step])[:-1]
            index = np.array([self.blocks.index(b) for _, b in step])
            here = level == i
            out[here] = index[np.searchsorted(edges, roll[here], side="right")]
        return out
