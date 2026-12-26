"""Colour matching and terrain."""

import numpy as np
import pytest

from amulet_mcp.pictures import colours
from amulet_mcp.pictures import render
from amulet_mcp.features import terrain
from test_building import snapshot, w  # noqa: F401
from test_worlds import isolated, make  # noqa: F401

A, B = (-30, -30), (50, 50)
needs_textures = pytest.mark.skipif(render.client_jar() is None, reason="no Java client installed")


def heights(w):
    return w.terrain.look("overworld", A, B, False).h - 3


def test_colour_conversion_round_trips():
    rgb = np.array([[12, 200, 77], [255, 255, 255], [0, 0, 0], [130, 20, 220]], float)
    assert np.allclose(colours.from_oklab(colours.oklab(rgb)), rgb, atol=0.6)
    assert (colours.parse_hex("#fa0") == colours.parse_hex("ffaa00")).all()
    with pytest.raises(ValueError, match="hex"):
        colours.parse_hex("blue")


@needs_textures
def test_spectrum(w):
    found, gradient, img = w.spectrum(["#000000", "#ffffff"], 6, [], [], [], False, False)
    light = [colours.oklab(colours.parse_hex(s["colour"]))[0] for s in found]
    assert light == sorted(light) and light[0] < 0.3 and light[-1] > 0.9
    assert len({s["block"] for s in found}) == 6 and img.width > 200
    w.fill("overworld", (0, 0, 0), (5, 20, 5), gradient, "box", None, False)  # usable as it is
    found, _, _ = w.spectrum(["#3b2510", "#e0c890"], 4, ["planks"], ["oak"], ["stairs", "slab"], True, False)
    assert all("planks" in s["block"] and "oak" not in s["block"] for s in found)
    assert not {"end_portal", "exposed_copper_golem_statue", "barrier"} & {c[0] for c in w._colours}
    with pytest.raises(ValueError, match="filters"):
        w.spectrum(["#fff"], 1, ["nothing_like_this"], [], [], False, False)


def test_hill_and_undo(w):
    before = snapshot(w)
    w.terrain.scatter("overworld", A, B, terrain.MEADOW, 0.3, 0, False)
    r = w.terrain.sculpt("overworld", A, B, "hill", 12, None, None, "dirt", terrain.CLIFF, "gravel", None, 4, 1, False, rough=0)
    h = heights(w)
    assert 8 <= h.max() <= 16 and h.min() == 0 and h[0, 0] == 0 and r["ground_to"] == h.max() - 61
    top = w.find("overworld", (-30, -61, -30), (50, 20, 50), ["grass_block"], 1)["total"]
    assert top == 81 * 81  # one grass block per column, none buried
    w.terrain.sculpt("overworld", A, B, "smooth", 3, None, None, "dirt", terrain.CLIFF, "gravel", None, 4, 1, False)
    assert np.abs(np.diff(heights(w), axis=0)).max() <= np.abs(np.diff(h, axis=0)).max()
    for _ in range(3):
        w.undo()
    assert (snapshot(w) == before).all()


def test_buildings_are_left_alone(w):
    w.objects.create("t", "tower", [10, -60, 10], (0, 0, 0), "south", {}, None, [], "overworld", False, False)
    w.fill("overworld", (30, -60, 30), (34, -55, 34), "50%stone_bricks, 50%andesite", "box", None, False)
    count = lambda: w.read("overworld", (30, -60, 30), (34, -55, 34), "counts")["counts"]
    was = count()
    t = w.terrain
    r = t.sculpt("overworld", A, B, "plateau", 8, None, None, "dirt", terrain.CLIFF, "gravel", None, 4, 0, False)
    t.dress("overworld", A, B, "podzol", None, 0.5, 0, False)
    t.path("overworld", [(-20, 10), (10, 10), (45, 40)], 5, "path", None, 3, None, 0, False)
    t.path("overworld", [(-20, 0), (10, 12), (45, 30)], 5, "river", None, 3, None, 0, False)
    t.scatter("overworld", A, B, terrain.MEADOW, 0.4, 0, False)
    t.forest("overworld", "woods", A, B, 15, ["oak", "spruce"], 6, 0, ["trees"], False)
    assert not w.objects.changed(w.objects.get("t")) and count() == was and r["columns_left_alone"] > 100
    w.objects.remove("woods", False)
    assert w.find("overworld", (-40, -60, -40), (60, 20, 60), ["spruce_leaves"], 1)["total"] == 0


def test_lake_and_paint_share(w):
    t = w.terrain
    t.sculpt("overworld", A, B, "plateau", 10, None, None, "dirt", terrain.CLIFF, "gravel", None, 0, 0, False)
    y = int(np.median(t.look("overworld", (5, 5), (15, 15), False).h)) - 64
    t.sculpt("overworld", (0, 0), (20, 20), "pit", 6, None, None, "dirt", terrain.CLIFF, "clay", y, 0, 0, False)
    water = w.find("overworld", (0, -64, 0), (20, 20, 20), ["water"], 1000)["blocks"]
    assert water and max(b["pos"][1] for b in water) == y
    assert w.find("overworld", (0, -64, 0), (20, 20, 20), ["clay"], 1)["total"] > 20
    n = t.dress("overworld", (-30, 30), (0, 50), "podzol", None, 0.3, 0, False)["blocks_set"]
    assert abs(n / (31 * 21) - 0.3) < 0.05


def test_tall_plants_are_whole(w):
    w.terrain.scatter("overworld", (0, 0), (20, 20), "java:rose_bush", 0.5, 0, False)
    dim = w.dim("overworld")
    grid, palette = w.grid(dim, w.box(dim, (0, -60, 0), (20, -59, 20), 10**6))
    halves = [w.to_java(b)[1].get("half") if w.to_java(b)[0] == "rose_bush" else None for b in palette]
    low = np.isin(grid[:, 0], [i for i, h in enumerate(halves) if h == "lower"])
    high = np.isin(grid[:, 1], [i for i, h in enumerate(halves) if h == "upper"])
    assert low.any() and (low == high).all()


@needs_textures
def test_tools_through_the_protocol(tmp_path):
    import asyncio
    import json

    from mcp import Client

    from amulet_mcp import server as s

    path, world = make(tmp_path, "bedrock", None)
    world.close()
    area = {"from_xz": [0, 0], "to_xz": [40, 40]}
    calls = [
        ("sculpt_terrain", {**area, "action": "hill", "height": 8}),
        ("draw_path", {"points": [[0, 0], [20, 25], [40, 30]]}),
        ("paint_ground", {**area, "block": "podzol", "coverage": 0.2}),
        ("scatter_plants", area),
        ("plant_trees", {"id": "woods", **area, "count": 4}),
        ("remove_object", {"id": "woods"}),
    ]

    async def go():
        async with Client(s.mcp) as c:
            await c.call_tool("open_world", {"world": path, "editable": True})
            r = await c.call_tool("block_spectrum", {"colours": ["#222222", "#eeeeee"], "steps": 5})
            assert not r.is_error and [x.type for x in r.content] == ["text", "image"], r
            assert len(json.loads(r.content[0].text)["steps"]) == 5
            for name, args in calls:
                r = await c.call_tool(name, args)
                assert not r.is_error, (name, r)

    asyncio.run(go())
