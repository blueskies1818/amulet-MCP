"""Create worlds, edit them, save, reopen from disk and compare."""

import numpy as np
import pytest

from amulet_mcp import server as s
from amulet_mcp.core import worlds
from amulet_mcp.core.engine import World
from amulet_mcp.geometry.shapes import SHAPES, shape_mask

STAIRS = {"bedrock": "oak_stairs[weirdo_direction=2]", "java": "oak_stairs[facing=north]"}
CASES = [("bedrock", None), ("java", (1, 21, 8)), ("java", (1, 21, 1)), ("java", (1, 20, 1))]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(worlds, "BACKUPS", tmp_path / "backups")
    monkeypatch.delenv("AMULET_MCP_OBJECTS", raising=False)
    yield
    s._close_all()


def make(tmp_path, platform, version, generator="flat"):
    path = worlds.create_world(
        "Test", platform, version, generator, None, "creative", "easy", 5, (0, -60, 0), True, str(tmp_path / "w")
    )
    return path, World(path, True)


def reopen(path, w):
    w.save()
    w.close()
    return World(path, False)


@pytest.mark.parametrize("platform,version", CASES)
def test_everything_survives_a_save(tmp_path, platform, version):
    path, w = make(tmp_path, platform, version)
    assert w.flat[-1] == ("minecraft:grass_block", 1)
    w.fill("overworld", (0, -50, 0), (20, -45, 20), "stone", "hollow_box", None, False)
    w.set_blocks("overworld", [{"x": 1, "y": -40, "z": 1, "block": STAIRS[platform]}, {"x": 3, "y": -40, "z": 3, "block": "chest"}], False)
    w.set_container(
        "overworld", (3, -40, 3),
        [
            {"id": "diamond_sword", "slot": 4, "name": "Bob's \"Blade\"", "lore": ["one"], "enchantments": {"sharpness": 5}, "damage": 7},
            {"id": "stone", "count": 130},
        ],
        False,
    )  # fmt: skip
    w.build("overworld", (5, -40, 5), [["AB", "A "], [" A"]], {"A": "gold_block", "B": "glass"}, False)
    w.spawn("overworld", "cow", [2.5, -40, 2.5], None)
    w.set_settings({"name": "Renamed", "difficulty": "hard", "spawn": [1, -59, 2]})
    w = reopen(path, w)
    try:
        assert w.wrapper.level_name == "Renamed"
        assert w.info()["spawn"] == [1, -59, 2]
        counts = w.read("overworld", (0, -50, 0), (20, -45, 20), "counts")["counts"]
        assert counts == {"minecraft:stone": 21 * 21 * 2 + 80 * 4, "minecraft:air": 19 * 19 * 4}
        key, value = STAIRS[platform].partition("[")[2].rstrip("]").split("=")
        assert f"{key}={value}" in w.find("overworld", (0, -40, 0), (9, -40, 9), ["oak_stairs"], 5)["blocks"][0]["block"]
        got = {i["slot"]: i for i in w.get_container("overworld", (3, -40, 3))["items"]}
        assert [got[k]["count"] for k in (0, 1, 2)] == [64, 64, 2]
        sword = got[4]
        assert (sword["id"], sword["name"], sword["lore"]) == ("minecraft:diamond_sword", "Bob's \"Blade\"", ["one"])
        assert (sword["enchantments"], sword["damage"]) == ({"sharpness": 5}, 7)
        gold = w.find("overworld", (0, -40, 0), (15, -30, 15), ["gold_block"], 9)["blocks"]
        assert sorted(g["pos"] for g in gold) == [[5, -40, 5], [5, -40, 6], [6, -39, 5]]
        assert w.entities("overworld", (0, -45, 0), (9, -35, 9), "cow")["total"] == 1
        # untouched ground in the edited chunks matches what the game generates
        assert w.surface("overworld", 25, 25, 25, 25)["heights"] == [[-61]]
        with pytest.raises(ValueError, match="read-only"):
            w.fill("overworld", (0, 0, 0), (1, 1, 1), "stone", "box", None, False)
    finally:
        w.close()


@pytest.mark.parametrize("ext", [".mcstructure", ".schem", ".construction"])
@pytest.mark.parametrize("platform", ["bedrock", "java"])
def test_structures(tmp_path, platform, ext):
    path, w = make(tmp_path, platform, None)
    try:
        w.build("overworld", (0, 0, 0), [["SGC"]], {"S": "stone", "G": "gold_block", "C": "chest"}, False)
        w.set_container("overworld", (2, 0, 0), [{"id": "apple", "count": 3}], True)
        file = str(tmp_path / f"s{ext}")
        w.export_structure("overworld", (0, 0, 0), (2, 0, 0), file, False)
        w.import_structure(file, "overworld", (10, 5, 10), 0, "none", True, True, False)
        assert w.get_container("overworld", (12, 5, 10))["items"][0]["count"] == 3
        for turn, expect in ((90, {(20, 20), (20, 22)}), (180, {(20, 20), (22, 20)}), (270, {(20, 20), (20, 22)})):
            r = w.import_structure(file, "overworld", (20, 5, 20), turn, "none", True, True, False)
            ends = w.find("overworld", (15, 5, 15), (30, 5, 30), ["stone", "chest"], 9)["blocks"]
            assert {(b["pos"][0], b["pos"][2]) for b in ends} == expect, (turn, r)
            w.undo()
            assert w.find("overworld", (15, 5, 15), (30, 5, 30), ["stone"], 9)["total"] == 0
    finally:
        w.close()


def test_mistakes_change_nothing(tmp_path):
    path, w = make(tmp_path, "bedrock", None, "default")
    try:
        with pytest.raises(ValueError, match="oak_planks"):
            w.fill("overworld", (0, 0, 0), (1, 1, 1), "oak_plank", "box", None, True)
        with pytest.raises(ValueError, match="Options"):
            w.parse_block("oak_stairs[weirdo_direction=9]")
        with pytest.raises(ValueError, match="not been generated"):
            w.fill("overworld", (0, 0, 0), (1, 1, 1), "stone", "box", None, False)
        with pytest.raises(ValueError, match="y must be"):
            w.fill("overworld", (0, 0, 0), (1, 999, 1), "stone", "box", None, True)
        assert not w.unsaved
        with pytest.raises(RuntimeError, match="open in Minecraft"):
            World(path, False)
    finally:
        w.close()


def test_replace_and_block_data_cleanup(tmp_path):
    _, w = make(tmp_path, "bedrock", None)
    try:
        w.fill("overworld", (0, 0, 0), (3, 0, 0), "chest", "box", None, False)
        w.set_container("overworld", (0, 0, 0), [{"id": "apple"}], False)
        assert w.fill("overworld", (0, 0, 0), (5, 0, 5), "dirt", "box", ["chest"], False)["blocks_set"] == 4
        w.fill("overworld", (0, 0, 0), (0, 0, 0), "chest", "box", None, False)
        assert w.get_container("overworld", (0, 0, 0))["items"] == []
    finally:
        w.close()


def test_old_superflat_grass_name(tmp_path):
    path, w = make(tmp_path, "bedrock", None)
    root = w.wrapper.root_tag.compound
    root["FlatWorldLayers"] = type(root["FlatWorldLayers"])(root["FlatWorldLayers"].py_str.replace("grass_block", "grass"))
    w._dirty_root = True
    w = reopen(path, w)
    w.close()
    w = World(path, True)
    try:
        w.fill("overworld", (0, 0, 0), (0, 0, 0), "stone", "box", None, False)
        assert w.find("overworld", (0, -64, 0), (15, -50, 15), ["grass_block"], 1)["total"] == 256
    finally:
        w.close()


def test_backup_restore(tmp_path):
    path, w = make(tmp_path, "bedrock", None)
    backup = w.backup
    w.fill("overworld", (0, 0, 0), (0, 0, 0), "stone", "box", None, False)
    w.save()
    w.close()
    worlds.restore_backup(backup)
    w = World(path, False)
    assert w.info()["dimensions"]["minecraft:overworld"]["chunks"] == 0
    w.close()
    assert [b["kind"] for b in worlds.list_backups()].count("backup") == 2
    with pytest.raises(ValueError):
        worlds.restore_backup(str(tmp_path))


@pytest.mark.parametrize("shape", SHAPES)
def test_shapes_do_not_depend_on_chunking(shape):
    grid = lambda x0, x1: np.meshgrid(np.arange(x0, x1), np.arange(0, 9), np.arange(0, 9), indexing="ij")
    p = ((0, 0, 0), (8, 8, 8))
    whole = shape_mask(shape, *grid(0, 9), *p)
    split = np.concatenate([shape_mask(shape, *grid(0, 4), *p), shape_mask(shape, *grid(4, 9), *p)])
    assert whole.any() and (whole == split).all()
    if shape == "line":
        assert whole.sum() == 9


def stone_at(path, y):
    w = World(path, False)
    try:
        return w.find("overworld", (0, y, 0), (0, y, 0), ["stone"], 1)["total"] == 1
    finally:
        w.close()


def kinds():
    return [b["kind"] for b in worlds.list_backups()]


@pytest.mark.parametrize("platform,version", CASES[:2])
def test_snapshots_go_back_to_a_stage_and_vanish_on_close(tmp_path, platform, version):
    path, w = make(tmp_path, platform, version)
    w.close()
    s.open_world(path, editable=True)
    saves = []
    for y in (0, 1, 2, 3):
        s.fill_region((0, y, 0), (0, y, 0), "stone", create_chunks=True)
        saves.append(s.save_world()["snapshot"])
    assert kinds().count("snapshot") == worlds.KEEP_SNAPSHOTS == 3
    assert saves[0] not in [b["backup"] for b in worlds.list_backups()]
    assert s.close_world(keep_snapshots=True)["snapshots_deleted"] == 0

    s.restore_backup(saves[1])
    assert [stone_at(path, y) for y in (0, 1, 2, 3)] == [True, True, False, False]
    # Only looking at the world leaves them alone; finishing an edit clears them, and only them.
    s.open_world(path)
    s.close_world()
    assert kinds().count("snapshot") == 3
    before = kinds().count("backup")
    s.open_world(path, editable=True)
    assert s.close_world()["snapshots_deleted"] == 3
    assert set(kinds()) == {"backup"} and len(kinds()) == before + 1
    assert stone_at(path, 1)


def test_snapshots_survive_a_stopped_server(tmp_path):
    path, w = make(tmp_path, "bedrock", None)
    w.close()
    s.open_world(path, editable=True)
    s.save_world()
    s._close_all()
    assert "snapshot" in kinds()


def test_a_failed_snapshot_does_not_fail_the_save(tmp_path, monkeypatch):
    path, w = make(tmp_path, "bedrock", None)
    w.fill("overworld", (0, 0, 0), (0, 0, 0), "stone", "box", None, True)

    def full(*args):
        raise OSError("disk full")

    monkeypatch.setattr(worlds, "make_snapshot", full)
    assert w.save()["snapshot_problem"] == "disk full"
    w.close()
    assert stone_at(path, 0)


def test_other_worlds_keep_their_snapshots(tmp_path):
    # Same folder name, so both use the same place under backups.
    for side in ("a", "b"):
        path = tmp_path / side / "w"
        path.mkdir(parents=True)
        (path / "x").write_text(side)
        worlds.make_snapshot(str(path), side)
    assert worlds.drop_snapshots(str(tmp_path / "a" / "w")) == 1
    assert [b["world_name"] for b in worlds.list_backups()] == ["b"]
