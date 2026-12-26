"""Match colours to blocks by the real average colour of their textures."""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Callable, Optional

import numpy as np
from PIL import Image, ImageDraw

from amulet_mcp.pictures import render

# Not useful as a building colour: they change, fall, melt, do something, or duplicate another block.
SKIP = re.compile(
    r"_ore$|command_block|shulker|glazed|spawner|infested|structure|jigsaw|test_|barrier|^tnt$|furnace|smoker|table$|loom|"
    r"barrel|composter|jukebox|note_block|bee|dispenser|dropper|observer|lamp|^target$|lodestone|anchor|bulb|crafter|shelf|"
    r"magma|budding|sculk|^ice$|frosted_ice|pumpkin|jack_o|melon|vault|farmland|mushroom_block|mushroom_stem|"
    r"^(?!dead_).*coral_block|sponge|dried_|creaking_heart|chest|^(exposed_|weathered_|oxidized_)?(copper_block|(cut|chiseled)_copper|copper)$"
)
FALLING = re.compile(r"^(red_)?sand$|gravel|concrete_powder|suspicious")


def parse_hex(text: str) -> np.ndarray:
    m = re.fullmatch(r"#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", text.strip())
    if not m:
        raise ValueError(f"'{text}' is not a hex colour. Use e.g. #1e3a8a.")
    h = m[1] if len(m[1]) == 6 else "".join(c * 2 for c in m[1])
    return np.array([int(h[i : i + 2], 16) for i in (0, 2, 4)], float)


def to_hex(rgb) -> str:
    return "#" + "".join(f"{int(round(float(v))):02x}" for v in np.clip(rgb, 0, 255))


def linear(rgb) -> np.ndarray:
    c = np.asarray(rgb, float) / 255
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def oklab(rgb) -> np.ndarray:
    """A colour space where equal distances look about equally different."""
    lms = linear(rgb) @ np.array([[0.4122214708, 0.2119034982, 0.0883024619], [0.5363325363, 0.6806995451, 0.2817188376], [0.0514459929, 0.1073969566, 0.6299787005]])
    return np.cbrt(lms) @ np.array([[0.2104542553, 1.9779984951, 0.0259040371], [0.7936177850, -2.4285922050, 0.7827717662], [-0.0040720468, 0.4505937099, -0.8086757660]])


def from_oklab(lab) -> np.ndarray:
    L, a, b = np.asarray(lab, float).T
    l, m, s = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, (L - 0.1055613458 * a - 0.0638541728 * b) ** 3, (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    c = np.clip(np.stack([
        4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
        -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
        -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s,
    ], -1), 0, 1)  # fmt: skip
    return 255 * np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def measure(name: str, props: dict) -> Optional[tuple[np.ndarray, float]]:
    """Average colour and roughness of a full, solid block whose sides all look alike."""
    faces = render.assets().faces(name, props)
    if any("guess" in f for f in faces) or not render.Scene._is_cube(faces):
        return None
    means, rough = [], []
    for f in faces:
        px = f["tex"][..., :3].reshape(-1, 3).astype(float) * (np.array(f["tint"]) / 255 if f["tint"] else 1)
        lab = oklab(px)
        light = linear(px).mean(0)
        means.append(255 * np.where(light <= 0.0031308, light * 12.92, 1.055 * light ** (1 / 2.4) - 0.055))
        rough.append(float(np.sqrt(((lab - lab.mean(0)) ** 2).sum(1).mean())))
    labs = oklab(np.array(means))
    if np.linalg.norm(labs - labs.mean(0), axis=1).max() > 0.06:
        return None
    return np.mean(means, 0), float(np.mean(rough))


@lru_cache(maxsize=1)
def table(names: tuple[str, ...], defaults: Callable) -> list[tuple[str, np.ndarray, np.ndarray, float]]:
    if render.assets().zip is None:
        raise ValueError("Matching colours needs block textures, and no Java client was found. Install one or set AMULET_MCP_JAR.")
    out = []
    for name in names:
        if SKIP.search(name) or not any(f"assets/minecraft/{d}/{name}.json" in render.assets().names for d in ("blockstates",)):
            continue
        got = measure(name, defaults(name))
        if got:
            out.append((name, got[0], oklab(got[0]), got[1]))
    return out


def spectrum(rows: list, colours: list[str], steps: int, smooth: bool) -> list[dict]:
    """One best block per step between the colours, with runners-up. No block is used twice if another is nearly as close."""
    if not rows:
        raise ValueError("No blocks are left with those filters.")
    stops = oklab(np.array([parse_hex(c) for c in colours]))
    at = np.linspace(0, len(stops) - 1, steps) if steps > 1 else np.zeros(1)
    wanted = np.stack([np.interp(at, np.arange(len(stops)), stops[:, i]) for i in range(3)], 1)
    labs = np.array([r[2] for r in rows])
    rough = np.array([r[3] for r in rows])
    out, used = [], set()
    for target in wanted:
        # A wrong hue stands out more in a blend than a wrong brightness.
        gap = np.linalg.norm((labs - target) * (1, 1.6, 1.6), axis=1)
        score = gap + rough * (0.8 if smooth else 0.35)
        order = np.argsort(score, kind="stable")
        pick = next((i for i in order[:6] if i not in used and score[i] <= score[order[0]] + 0.025), order[0])
        used.add(pick)
        rest = [int(i) for i in order[:6] if i != pick][:3]
        out.append({
            "wanted": to_hex(from_oklab(target)), "block": rows[pick][0], "colour": to_hex(rows[pick][1]),
            "difference": round(float(gap[pick]) * 100, 1), "also": [rows[i][0] for i in rest],
        })  # fmt: skip
    return out


def swatch(steps: list[dict], defaults: Callable) -> Image.Image:
    """Asked-for colours above the textures of the chosen blocks."""
    cell = max(48, min(96, 1200 // len(steps)))
    img = Image.new("RGB", (cell * len(steps), cell * 2 + cell // 2), (30, 30, 30))
    draw = ImageDraw.Draw(img)
    for i, s in enumerate(steps):
        draw.rectangle((i * cell, 0, (i + 1) * cell - 1, cell // 2 - 1), fill=s["wanted"])
        face = next(f for f in render.assets().faces(s["block"], defaults(s["block"])) if f["cull"] == (0, 0, 1))
        px = face["tex"][..., :3] * (np.array(face["tint"]) / 255 if face["tint"] else 1)
        tile = Image.fromarray(px.astype(np.uint8)).resize((cell, cell), Image.NEAREST)
        for k in (0, 1):
            img.paste(tile, (i * cell, cell // 2 + k * cell))
    return img
