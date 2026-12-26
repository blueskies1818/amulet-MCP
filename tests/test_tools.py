"""Rooms, openings, walking, light, cutaways, decor, steps, palettes and 3D models."""

import json
import zipfile

import numpy as np
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from amulet_mcp.features import furnish
from amulet_mcp.features import models
from amulet_mcp import server as s
from amulet_mcp.core.engine import World
from test_building import snapshot
from test_worlds import CASES, isolated, make, reopen  # noqa: F401

trimesh = pytest.importorskip("trimesh")


@pytest.fixture(params=["bedrock", "java"])
def w(request, tmp_path, monkeypatch):
    monkeypatch.setenv("AMULET_MCP_MODELS", str(tmp_path / "models"))
    world = make(tmp_path, request.param, None)[1]
    world.fill("overworld", (-40, -61, -40), (60, -61, 60), "grass_block", "box", None, True)
    s._open["w"] = world
    return world


def names(w, p1, p2):
    return {k.partition("[")[0].removeprefix("minecraft:") for k in w.read("overworld", p1, p2, "counts")["counts"]}


def room(w, x=0, z=0):
    w.fill("overworld", (x, -61, z), (x + 14, -54, z + 16), "stone_bricks", "hollow_box", None, False)
    s.add_openings([x, -60, z + 16], [x + 14, -55, z + 16], "south", "door", count=1)


def test_openings_and_walking(w):
    w.fill("overworld", (0, -61, 0), (14, -54, 16), "stone_bricks", "hollow_box", None, False)
    ask = lambda: s.check_walkable([7, -60, 20], [-3, -61, -3], [18, -50, 24], {"middle": [7, -60, 8]})
    shut = ask()
    assert shut["targets"]["middle"] == "NOT reachable" and shut["unreachable_rooms"][0]["in_the_way"] == ["stone_bricks"]
    s.add_openings([0, -60, 16], [14, -55, 16], "south", "door", count=1)
    s.add_openings([14, -60, 0], [14, -55, 16], "east", "arched")
    done = ask()
    assert done["targets"]["middle"] == "reachable" and "unreachable_rooms" not in done
    assert {"glass_pane"} <= names(w, (14, -60, 0), (14, -55, 16))
    with pytest.raises(ToolError, match="does not fit"):
        s.add_openings([0, -60, 0], [14, -55, 0], "north", width=5, height=9)


@pytest.mark.parametrize("theme", list(furnish.THEMES))
def test_furnished_rooms_stay_open(w, theme):
    room(w)
    before = snapshot(w)
    got = s.furnish_room("f", [1, -60, 1], [13, -55, 15], theme)
    assert sum(got["furniture"].values()) >= 3 and got["kept_clear"]
    walked = s.check_walkable([7, -60, 20], [-3, -61, -3], [18, -50, 24])
    assert walked["reachable_places"] > 60 and "unreachable_rooms" not in walked
    s.remove_object("f")
    assert (snapshot(w) == before).all()


def test_furnish_finds_the_floor(w):
    room(w)
    assert s.furnish_room("f", [1, -61, 1], [13, -55, 15], "library")["standing_at_y"] == -60


def test_light_area(w):
    room(w)
    box = ([0, -61, 0], [14, -54, 16])
    assert s.light_area(*box, place=False)["dark_places_before"] > 100
    lit = s.light_area(*box)
    assert lit["dark_places_after"] == 0 and 1 <= lit["lights_placed"] <= 8
    assert s.light_area(*box)["dark_places_before"] == 0


def pixels(image):
    import io

    return np.asarray(Image.open(io.BytesIO(image.data)).convert("RGB"), int)


def test_seeing_inside(w):
    room(w)
    w.fill("overworld", (5, -60, 5), (9, -58, 9), "gold_block", "box", None, False)
    gold = lambda img: int(((img[..., 0] > 150) & (img[..., 1] > 120) & (img[..., 2] < 110)).sum())
    box = ([-1, -61, -1], [15, -50, 17])
    assert gold(pixels(s.render_view(*box, size=400))) < 60
    assert gold(pixels(s.render_view(*box, size=400, hide_roof=True))) > 500
    assert gold(pixels(s.render_view(*box, view="south", size=400, cut_z=10))) > 500
    assert gold(pixels(s.render_view(*box, view="north", size=400, cut_z=4))) > 500
    s.light_area([0, -61, 0], [14, -54, 16])
    seen = pixels(s.camera_view([7.5, -58.4, 14], [7.5, -58.4, 7], width=300, height=200))
    assert seen.shape == (200, 300, 3) and gold(seen) > 1000
    away = pixels(s.camera_view([7.5, -58.4, 14], [7.5, -58.4, 30], width=300, height=200))
    assert gold(away) == 0
    with pytest.raises(ToolError, match="look_at"):
        s.camera_view([1, -58, 1], [1, -58, 1])


@pytest.mark.parametrize("platform,version", CASES)
def test_decor_survives_a_save(tmp_path, platform, version):
    path, w = make(tmp_path, platform, version)
    s._open["w"] = w
    warned = s.place_banner([3, -58, 3], "red", ["yellow cross", "black border"], "north")
    assert "behind" in warned["warning"] and warned["patterns"] == 2
    s.place_sign([5, -60, 3], "Say \"hi\"\nthere", "back", "standing", "west", "spruce", "red", True)
    s.place_armor_stand([6, -60, 3], {"helmet": "iron_helmet", "mainhand": s.Item(id="iron_sword")}, "west", name="Bob")
    with pytest.raises(ToolError, match="Patterns"):
        s.place_banner([3, -57, 3], "red", ["yellow zebra"])
    del s._open["w"]
    w = reopen(path, w)
    try:
        nbt = {x: w._block_at("overworld", (x, y, 3))[2].nbt.to_snbt() for x, y in ((3, -58), (5, -60))}
        assert ("cross" in nbt[3] or '"cr"' in nbt[3]) and "hi" in nbt[5] and "back" in nbt[5]
        stand = next(e for _, _, e in w._entities("overworld", (0, -64, 0), (9, 0, 9), None)).nbt.to_snbt()
        assert "iron_helmet" in stand and "iron_sword" in stand and "Bob" in stand
    finally:
        w.close()


def test_steps_loop_mirror_and_undo(w):
    before = snapshot(w)
    done = s.run_steps(
        [
            {"set": {"h": "=y + 4"}},
            {"tool": "fill_region", "for": {"i": {"from": 1, "to": 9, "step": 4}}, "if": "=i != 5", "args": {"from_pos": ["=x+i", "=y", 0], "to_pos": ["=x+i", "=h", 0], "block": "{mats[i//4]}"}},
            {"for": {"n": 2}, "steps": [{"tool": "create_object", "args": {"id": "lamp_{n}", "part": "lamp_post", "at": ["=x+15", "=y", "=n*8"]}}]},
            {"tool": "set_blocks", "args": {"blocks": [{"x": "=x+3", "y": "=y", "z": 5, "block": "java:oak_stairs[facing=east]"}]}},
        ],
        {"x": 10, "y": -60, "mats": ["gold_block", "stone", "iron_block"]},
        {"x": 10},
    )
    assert done["edits"] == 5 and done["objects"] == ["lamp_0", "lamp_1", "lamp_0_mirror", "lamp_1_mirror"]
    at = lambda x, y, z: next(iter(w.read("overworld", (x, y, z), (x, y, z), "counts")["counts"]))
    assert at(11, -56, 0) == at(9, -56, 0) == "minecraft:gold_block" and at(19, -60, 0) == at(1, -60, 0) == "minecraft:iron_block"
    assert at(15, -60, 0) == "minecraft:air"
    assert w.joins.java(w.parse_block(at(7, -60, 5)) and w.to_universal(w.parse_block(at(7, -60, 5)))[0])[1][0] == ("facing", "west")
    assert not w.objects.changed(w.objects.get("lamp_0_mirror"))
    w.undo()
    assert (snapshot(w) == before).all() and not w.objects.all
    w.redo()
    assert len(w.objects.all) == 4


def test_failing_step_changes_nothing(w):
    before = snapshot(w)
    fill = {"tool": "fill_region", "args": {"from_pos": [0, -60, 0], "to_pos": [3, -57, 3], "block": "stone"}}
    tree = {"tool": "create_object", "args": {"id": "t", "part": "tree", "at": [10, -60, 10]}}
    for bad, why in (
        ({"tool": "fill_region", "args": {"from_pos": [0, 0, 0], "to_pos": [1, 1, 1], "block": "nonsense"}}, "not a block"),
        ({"tool": "save_world", "args": {}}, "cannot be used"),
        ({"tool": "fill_region", "args": {"from_pos": [0, 0], "to_pos": [1, 1, 1], "block": "stone"}}, "from_pos"),
        ({"tool": "fill_region", "args": {"from_pos": ["=nope", 0, 0], "to_pos": [1, 1, 1], "block": "stone"}}, "not known"),
        ({"tool": "fill_region", "args": {"from_pos": ["=().__class__", 0, 0], "to_pos": [1, 1, 1], "block": "stone"}}, "not allowed"),
        ({"tool": "fill_region", "args": {"from_pos": ["=9**9**9", 0, 0], "to_pos": [1, 1, 1], "block": "stone"}}, "too large"),
    ):
        with pytest.raises(ToolError, match=why):
            s.run_steps([fill, tree, bad])
        assert (snapshot(w) == before).all() and not w.objects.all


def test_four_way_symmetry(w):
    s.run_steps([{"tool": "create_object", "args": {"id": "t", "part": "tower", "at": [30, -60, 30]}}], {}, {"x": 10.5, "z": 10.5})
    assert len(w.objects.all) == 4
    origins = sorted(o.origin for o in w.objects.all.values())
    assert origins == [(-9, -60, -9), (-9, -60, 30), (30, -60, -9), (30, -60, 30)]


def test_groups_and_weather(w):
    for i in range(2):
        s.create_object(f"t{i}", "wall", [0, -60, i * 20], settings={"length": 14})
    before = snapshot(w)
    s.group_objects("walls", ["t0", "t1"])
    assert s.weather_object("walls", moss=0.8, cracks=0.5)["blocks_changed"] > 20
    assert any("mossy" in n for n in names(w, (-10, -60, -5), (10, -45, 25)))
    s.edit_object("t0", {"height": 12})
    assert any("mossy" in n for n in names(w, (-10, -60, -5), (10, -45, 5)))
    s.restyle_object(["t0", "t1"], {"andesite": "diorite"})
    assert "andesite" not in names(w, (-10, -60, -5), (10, -45, 25))
    s.move_object("walls", by=[5, 0, 0])
    s.remove_object("walls")
    assert not w.objects.all and (snapshot(w)[:, 4:] == snapshot(w)[0, 4, 0]).all() and before.shape


def test_plateau_says_where_it_is_flat(w):
    got = s.sculpt_terrain([-35, -35], [35, 35], "plateau", 8, flat_top=0.6)
    top = got["flat_top"]
    lo, hi = top["from_xz"], top["to_xz"]
    assert hi[0] - lo[0] > 20
    heights = np.array(s.surface_map(lo[0], lo[1], hi[0], hi[1])["heights"])
    assert (heights == heights[0, 0]).all() and top["y"] in (heights[0, 0], heights[0, 0] + 1)
    # A slope, not a staircase of rings: heights vary along the same distance.
    assert len(set(np.array(s.surface_map(-34, -10, -20, 10)["heights"]).ravel().tolist())) > 4


def test_trees_keep_off_the_path(w):
    s.draw_path([[-35, 0], [35, 0]], 4)
    s.plant_trees("wood", [-35, -12], [35, 12], 40, keep_clear=4)
    trunks = [o.origin for o in w.objects.all.values()]
    assert trunks and all(abs(z) >= 5 for _, _, z in trunks if len(trunks) > 1)


def cube(tmp_path, name="cube.glb"):
    """A red box two high with a blue lid, written with vertex colours."""
    low, lid = trimesh.creation.box((2, 1, 1)), trimesh.creation.box((2, 1, 1))
    low.apply_translation((0, 0.5, 0)), lid.apply_translation((0, 1.5, 0))
    low.visual.vertex_colors, lid.visual.vertex_colors = [160, 40, 35, 255], [50, 55, 160, 255]
    path = tmp_path / name
    trimesh.Scene([low, lid]).export(str(path))
    return path


def test_model_becomes_blocks(w, tmp_path):
    path = cube(tmp_path)
    before = snapshot(w)
    got = s.import_model("m", str(path), [0, -60, 0], size=12, only=["wool", "concrete"])
    assert got["to"][0] - got["from"][0] == 11 and got["to"][1] - got["from"][1] == 11 and got["from"][1] == -60
    seen = names(w, (-6, -60, -6), (6, -40, 6))
    assert any("red" in n for n in seen) and any("blue" in n for n in seen)
    assert "red" in next(iter(names(w, (0, -60, 0), (0, -60, 0)))) and "blue" in next(iter(names(w, (0, -49, 0), (0, -49, 0))))
    s.move_object("m", by=[10, 0, 0])
    s.remove_object("m")
    assert (snapshot(w) == before).all()
    assert names(w, (0, -55, 0), (0, -55, 0)) == {"air"}
    s.import_model("n", str(path), [0, -60, 0], height=12, interior="solid", block="stone", rotation=90, up="z")
    assert names(w, (0, -55, 0), (0, -55, 0)) == {"stone"}


def test_model_with_slabs_and_texture(w, tmp_path):
    ball = trimesh.creation.icosphere(3)
    uv = np.stack([ball.vertices[:, 0] / 2 + 0.5, ball.vertices[:, 1] / 2 + 0.5], 1)
    skin = np.zeros((64, 64, 3), np.uint8)
    skin[:32], skin[32:] = (235, 235, 235), (30, 30, 30)  # white above, black below
    ball.visual = trimesh.visual.TextureVisuals(uv, image=Image.fromarray(skin))
    ball.export(str(tmp_path / "ball.obj"))
    with zipfile.ZipFile(tmp_path / "ball.zip", "w") as z:
        for f in tmp_path.iterdir():
            if f.suffix in (".obj", ".mtl", ".png", ".jpg"):
                z.write(f, f"inner/{f.name}")
    got = s.import_model("m", str(tmp_path / "ball.zip"), [0, -60, 0], size=20, slabs=True)
    assert got["triangles"] == 1280
    top, low = (w.objects.anchors(w.objects.get("m"))[k] for k in ("top", "bottom"))
    look = lambda y: pixels_at(w, y)
    assert look(top[1] - 3) > 150 > 80 > look(low[1] + 3)
    s.import_model("k", str(tmp_path / "ball.zip"), [30, -60, 0], size=20, slabs=True, only=["quartz", "stone"])
    assert any("slab" in n for n in names(w, (18, -60, -12), (42, -40, 12)))


def pixels_at(w, y):
    """Average brightness of the materials in one layer."""
    from amulet_mcp.pictures import render

    dim = w.dim("overworld")
    grid, palette = w.grid(dim, w.box(dim, (-12, y, -12), (12, y, 12), 10**6))
    shades = [np.mean([f["tex"][..., :3].mean() for f in render.assets().faces(*w.to_java(palette[i]))]) for i in np.unique(grid[grid > 0])]
    return float(np.mean(shades))


def test_models_refuse_what_they_should(w, tmp_path, monkeypatch):
    for link, why in {
        "http://example.com/a.glb": "https", "https://127.0.0.1/a.glb": "public", "https://localhost/a.glb": "public",
        "https://user:pw@example.com/a.glb": "https", "https://example.com/page.html": "straight to a model",
        str(tmp_path / "none.glb"): "no file", "polyhaven:../../x": "not a Poly Haven id",
    }.items():  # fmt: skip
        with pytest.raises(ToolError, match=why):
            s.import_model("m", link, [0, -60, 0])
    with zipfile.ZipFile(tmp_path / "evil.zip", "w") as z:
        z.writestr("../../outside.obj", "v 0 0 0")
    with pytest.raises(ToolError, match="outside"):
        s.import_model("m", str(tmp_path / "evil.zip"), [0, -60, 0])
    assert not list(tmp_path.rglob("outside.obj")) and not (tmp_path.parent / "outside.obj").exists()
    (tmp_path / "junk.glb").write_bytes(b"not a model")
    with pytest.raises(ToolError, match="could not be read"):
        s.import_model("m", str(tmp_path / "junk.glb"), [0, -60, 0])
    monkeypatch.setattr(models, "blender", lambda: None)
    (tmp_path / "x.blend").write_bytes(b"BLENDER")
    with pytest.raises(ToolError, match="needs Blender"):
        s.import_model("m", str(tmp_path / "x.blend"), [0, -60, 0])
    assert not w.objects.all


def test_picture_palette(w, tmp_path):
    img = Image.new("RGB", (90, 60), (125, 125, 125))
    img.paste((160, 40, 35), (0, 0, 30, 60))
    img.save(tmp_path / "p.png")
    text, swatch = s.picture_palette(str(tmp_path / "p.png"), 2)
    got = json.loads(text)
    assert [c["share"] for c in got["colours"]] == ["67%", "33%"] and "red" in got["colours"][1]["block"] and swatch.data
    w.fill("overworld", (0, -50, 0), (3, -45, 3), got["dark_to_light"], "box", None, False)
