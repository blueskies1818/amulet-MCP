"""Mixes, mob health, pictures, parts and named objects."""

import asyncio
import json

import numpy as np
import pytest

from amulet_mcp.core import mobs
from amulet_mcp.geometry import parts
from amulet_mcp.pictures import render
from amulet_mcp import server as s
from amulet_mcp.core import worlds
from amulet_mcp.core.engine import World
from amulet_mcp.core.paint import Paint
from test_worlds import isolated, make, reopen  # noqa: F401

ALL = ((-40, -64, -40), (60, 20, 60))


def snapshot(w):
    dim = w.dim("overworld")
    grid, palette = w.grid(dim, w.box(dim, *ALL, 10**8))
    names = np.array([str(b) for b in palette], object)
    return names[grid]


@pytest.fixture(params=["bedrock", "java"])
def w(request, tmp_path):
    world = make(tmp_path, request.param, None)[1]
    world.fill("overworld", (-40, -61, -40), (60, -61, 60), "grass_block", "box", None, False)
    yield world
    world.close()


def test_mix_shares_and_gradient():
    X, Y, Z = np.meshgrid(np.arange(40), np.arange(40), np.arange(40), indexing="ij")
    got = Paint("70%stone, 30%dirt").pick(X, Y, Z, 0, 39)
    assert abs((got == 0).mean() - 0.7) < 0.02
    p = Paint("stone > dirt > oak_log[pillar_axis=x]")
    got = p.pick(X, Y, Z, 0, 39)
    assert (got[:, 0] == 0).all() and (got[:, -1] == 2).all() and len(p.blocks) == 3
    assert (got[7:9, 3:5, 1:9] == p.pick(X[7:9, 3:5, 1:9], Y[7:9, 3:5, 1:9], Z[7:9, 3:5, 1:9], 0, 39)).all()


def test_friendly_directions(tmp_path):
    w = make(tmp_path, "bedrock", None)[1]
    try:
        for text, want in {
            "oak_stairs[facing=north,half=top]": {"weirdo_direction": "3", "upside_down_bit": "1"},
            "ladder[facing=east]": {"facing_direction": "5"},
            "java:oak_stairs[facing=west]": {"weirdo_direction": "1"},
            "java:spruce_slab[type=top]": {"minecraft:vertical_half": "top"},
        }.items():
            props = w.block_details(text.partition("[")[0].removeprefix("java:")) and w.parse_block(text).properties
            assert {k: str(props[k].py_data) for k in want} == want, text
        with pytest.raises(ValueError, match="java:"):
            w.parse_block("bed[facing=north]")
    finally:
        w.close()


def test_mobs_get_health(tmp_path):
    path, w = make(tmp_path, "bedrock", None)
    for i, kind in enumerate(("horse", "iron_golem", "cow")):
        assert "warning" not in w.spawn("overworld", kind, [2.5 + i, -60, 2.5], None)
    assert "warning" in w.spawn("overworld", "hrose", [2.5, -60, 5.5], None)
    w = reopen(path, w)
    try:
        chunk = w.level.get_chunk(0, 0, w.dim("overworld"))
        health = {}
        for e in chunk._native_entities:
            for a in e.nbt.compound.get("Attributes", []):
                if a["Name"].py_str == "minecraft:health":
                    health[e.base_name] = (float(a["Current"]), float(a["Max"]))
        assert health["iron_golem"] == (100, 100) and health["cow"] == (10, 10)
        assert 15 <= health["horse"][0] <= 30 and health["horse"][0] == health["horse"][1]
    finally:
        w.close()


def test_build_layers_reports_mistakes(w):
    r = w.build("overworld", (0, -61, 0), [["##", "#"]], {"#": "stone"}, False)
    assert r["replaced"] == {"minecraft:grass_block": 3} and "y=[-61]" in r["warning"]


@pytest.mark.parametrize("jar", [True, False])
def test_picture(w, jar, monkeypatch):
    if not jar:
        monkeypatch.setattr(render, "assets", lambda a=render.Assets(None): a)
    w.build("overworld", (0, -60, 0), [["RRRR", "RRRR"], ["S  L"]], {"R": "red_wool", "S": "java:oak_stairs[facing=north]", "L": "lantern"}, False)
    img = np.asarray(w.render("overworld", (0, -60, 0), (3, -59, 1), 0, 0, 400)).astype(int)
    middle = img[img.shape[0] * 3 // 4, img.shape[1] // 2]
    assert middle[0] > 80 and middle[0] > middle[1] * 2
    assert (img[4, img.shape[1] // 2] == render.SKY).all()  # nothing between the stairs and the lantern
    with pytest.raises(ValueError, match="air"):
        w.render("overworld", (0, 0, 0), (3, 3, 3), 0, 0, 400)


CHANGES = {
    "keep": {"width": 25}, "bridge": {"length": 27}, "well": {"depth": 2}, "buttress": {"height": 17}, "stall": {"width": 9},
    "chandelier": {"radius": 3}, "lamp_post": {"arms": 4}, "tree": {"height": 14},
}  # fmt: skip


@pytest.mark.parametrize("kind", list(parts.PARTS))
@pytest.mark.parametrize("facing", ["south", "west"])
def test_parts_come_and_go(w, kind, facing):
    before = snapshot(w)
    o = w.objects
    made = o.create("a", kind, [5, -60, 5], (0, 0, 0), facing, {}, None, [], "overworld", False, False)
    assert made["blocks"] > (40 if "height" in parts.describe()[kind]["params"] and kind != "lamp_post" else 8) and not o.changed(o.get("a"))
    first = snapshot(w)
    w.undo()
    assert not o.all and (snapshot(w) == before).all()
    w.redo()
    assert "a" in o.all and (snapshot(w) == first).all()
    change = CHANGES.get(kind, {"height": 14})
    o.edit("a", change, None, None, {}, False, False)
    assert (snapshot(w) != first).any()
    o.edit("a", {k: parts.describe()[kind]["params"][k] for k in change}, None, None, {}, False, False)
    assert (snapshot(w) == first).all()
    o.move("a", None, (3, 0, -2), 0)
    o.move("a", None, (-3, 0, 2), 0)
    assert (snapshot(w) == first).all()
    for _ in range(4):
        o.move("a", None, (0, 0, 0), 90)
    assert (snapshot(w) == first).all()
    o.remove("a", False)
    assert (snapshot(w) == before).all()


def test_turning_matches_building_that_way(w):
    o = w.objects
    o.create("a", "hall", [5, -60, 5], (0, 0, 0), "south", {"wall": "calcite", "base": "stone"}, None, [], "overworld", False, False)
    o.move("a", None, (0, 0, 0), 90)
    assert o.get("a").facing == "west"
    turned = snapshot(w)
    o.remove("a", False)
    o.create("a", "hall", [5, -60, 5], (0, 0, 0), "west", {"wall": "calcite", "base": "stone"}, None, [], "overworld", False, False)
    assert (snapshot(w) == turned).all()


def test_families_containers_and_hand_changes(w):
    o = w.objects
    o.create("keep", "tower", [0, -60, 0], (0, 0, 0), "south", {}, None, ["stone"], "overworld", False, False)
    w.set_blocks("overworld", [{"x": 12, "y": -60, "z": 0, "block": "chest"}], False)
    w.set_container("overworld", (12, -60, 0), [{"id": "apple", "count": 3}], False)
    o.define("loot", (12, -60, 0), (12, -60, 0), "keep", [], {"lid": [12, -59, 0]}, "south", [], "overworld")
    o.move("keep", None, (0, 0, 20), 0)
    assert w.get_container("overworld", (12, -60, 20))["items"][0]["count"] == 3
    assert o.place("loot.lid") == (12, -59, 20)
    o.copy("keep", "twin", None, (25, 0, 0), 0, "none", 1)
    assert o.get("twin_loot").parent == "twin" and w.get_container("overworld", (37, -60, 20))["items"][0]["count"] == 3
    w.set_blocks("overworld", [{"x": 5, "y": -50, "z": 20, "block": "gold_block"}], False)
    assert len(o.changed(o.get("keep"))) == 1
    with pytest.raises(ValueError, match="by hand"):
        o.edit("keep", {"height": 30}, None, None, {}, False, False)
    o.edit("keep", {"height": 30}, None, None, {}, True, False)
    with pytest.raises(ValueError, match="under itself"):
        o.edit("keep", {}, "loot", None, {}, False, False)
    with pytest.raises(ValueError, match="no setting"):
        o.edit("keep", {"hieght": 30}, None, None, {}, False, False)
    with pytest.raises(ValueError, match="inside other objects"):
        o.move("loot", "keep.origin", (5, 5, 0), 0)
    assert w.get_container("overworld", (12, -60, 20))["items"][0]["count"] == 3


def test_neighbours_keep_their_blocks(w):
    o = w.objects
    o.create("a", "wall", [0, -60, 0], (0, 0, 0), "south", {}, None, [], "overworld", False, False)
    alone = snapshot(w)
    r = o.create("b", "tower", [12, -60, 0], (0, 0, 0), "south", {}, None, [], "overworld", False, False)
    assert "skipped" in r and not o.changed(o.get("a"))
    o.remove("b", False)
    assert (snapshot(w) == alone).all()
    o.create("b", "tower", [12, -60, 0], (0, 0, 0), "south", {}, None, [], "overworld", True, False)
    assert not o.changed(o.get("a")) and not o.changed(o.get("b"))


def test_restyle_keeps_direction(w):
    o = w.objects
    o.create("a", "tower", [0, -60, 0], (0, 0, 0), "south", {}, None, ["t"], "overworld", False, False)
    find = lambda b: sorted(map(tuple, (x["pos"] for x in w.find("overworld", *ALL, [b], 1000)["blocks"])))
    old = {d: find(f"dark_oak_stairs[facing={d},half=bottom]") for d in ("north", "east")}
    o.restyle("tag:t", {"dark_oak_stairs": "warped_stairs", "dark_oak_planks": "50%warped_planks, 50%blue_wool"}, 0)
    assert old["north"] and {d: find(f"warped_stairs[facing={d},half=bottom]") for d in old} == old
    assert not find("dark_oak_stairs") and find("blue_wool") and not o.changed(o.get("a"))


def test_objects_are_saved_and_follow_backups(tmp_path):
    path, w = make(tmp_path, "bedrock", None)
    w.objects.create("a", "tree", [0, -60, 0], (0, 0, 0), "south", {}, None, ["t"], "overworld", False, False)
    w = reopen(path, w)
    assert w.objects.get("a").tags == ("t",) and not w.objects.changed(w.objects.get("a"))
    w.close()
    w = World(path, True)
    backup = w.backup
    w.objects.remove("a", False)
    w = reopen(path, w)
    assert not w.objects.all
    w.close()
    worlds.restore_backup(backup)
    w = World(path, False)
    assert not w.objects.changed(w.objects.get("a"))
    w.close()


def test_every_mob_is_a_whole_record():
    assert all(isinstance(v, int) or len(v) == 2 for v in mobs.HEALTH.values())


def test_through_the_protocol(tmp_path):
    from mcp import Client

    path, w = make(tmp_path, "bedrock", None)
    w.close()

    async def go():
        async with Client(s.mcp) as c:
            await c.call_tool("open_world", {"world": path, "editable": True})
            r = await c.call_tool("create_object", {"id": "a", "part": "tower", "at": [0, -60, 0]})
            assert not r.is_error, r
            r = await c.call_tool("create_object", {"id": "b", "part": "tree", "at": "a.east", "offset": [6, 0, 0], "parent": "a"})
            assert not r.is_error, r
            r = await c.call_tool("copy_region", {"from_pos": [0, -60, 0], "to_pos": [1, -59, 1], "destination": [30, -60, 0], "count": 3, "step": [4, 0, 0]})
            assert not r.is_error, r
            r = await c.call_tool("render_view", {"from_pos": [-10, -61, -10], "to_pos": [20, -20, 10], "size": 300})
            assert not r.is_error and [x.type for x in r.content] == ["image"], r
            r = await c.call_tool("list_objects", {})
            assert {o["id"] for o in json.loads(r.content[0].text)["objects"]} == {"a", "b"}

    asyncio.run(go())
