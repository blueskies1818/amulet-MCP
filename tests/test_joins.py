"""Fences, panes, walls and stair corners, names of the other edition, and edits inside edits."""

import pytest

from test_building import snapshot, w  # noqa: F401
from test_worlds import isolated  # noqa: F401


def java(w, x, y, z):
    dim = w.dim("overworld")
    grid, palette = w.grid(dim, w.box(dim, (x, y, z), (x, y, z), 1))
    return w.to_java(palette[int(grid[0, 0, 0])])[1]


def sides(w, x, y, z):
    return {k[0] for k in ("north", "south", "east", "west") if java(w, x, y, z)[k] not in ("false", "none")}


def put(w, *blocks):
    return w.set_blocks("overworld", [{"x": x, "y": y, "z": z, "block": b} for x, y, z, b in blocks], False)


def test_joining(w):
    put(w, (0, -60, 0, "java:oak_fence"), (1, -60, 0, "java:spruce_fence"), (2, -60, 0, "stone"), (0, -60, 1, "java:nether_brick_fence"))
    assert sides(w, 0, -60, 0) == {"e"} and sides(w, 1, -60, 0) == {"e", "w"} and sides(w, 0, -60, 1) == set()
    put(w, (5, -60, 0, "java:glass_pane"), (6, -60, 0, "java:iron_bars"), (7, -60, 0, "java:oak_leaves[persistent=true]"), (5, -60, 1, "java:cobblestone_wall"))
    assert sides(w, 5, -60, 0) == {"e", "s"} and sides(w, 6, -60, 0) == {"w"}
    # Taking a neighbour away lets go again, and undo brings the join back.
    put(w, (2, -60, 0, "air"))
    assert sides(w, 1, -60, 0) == {"w"}
    w.undo()
    assert sides(w, 1, -60, 0) == {"e", "w"}
    # Back of a stair is a full side, its front is not. Slabs are never one. Works across a chunk border.
    put(w, (15, -60, 5, "java:oak_fence"), (16, -60, 5, "java:stone_stairs[facing=west]"), (15, -60, 6, "java:stone_slab"), (14, -60, 5, "java:stone_stairs[facing=west]"))
    assert sides(w, 15, -60, 5) == {"e"}
    put(w, (20, -60, 5, "java:oak_fence"), (21, -60, 5, "java:oak_fence_gate[facing=north]"), (20, -60, 6, "java:oak_fence_gate[facing=north]"))
    assert sides(w, 20, -60, 5) == {"e"}


def test_walls(w):
    w.fill("overworld", (0, -60, 0), (4, -59, 0), "java:cobblestone_wall", "box", None, False)
    low, high = java(w, 2, -60, 0), java(w, 2, -59, 0)
    assert (low["east"], low["up"], high["east"], high["up"]) == ("tall", "false", "low", "false")
    assert java(w, 0, -59, 0)["up"] == "true"


@pytest.mark.parametrize("other,shape", [((0, -1, "east"), "outer_right"), ((0, -1, "west"), "outer_left"), ((0, 1, "east"), "inner_right"), ((0, 1, "west"), "inner_left"), ((0, 1, "north"), "straight")])
def test_stair_corners(w, other, shape):
    dx, dz, facing = other
    put(w, (3, -60, 3, "java:oak_stairs[facing=north]"), (3 + dx, -60, 3 + dz, f"java:oak_stairs[facing={facing}]"))
    assert java(w, 3, -60, 3)["shape"] == shape


def test_other_editions_names(w):
    name = "bricks" if w.platform == "bedrock" else "brick_block"
    r = w.build("overworld", (0, -60, 0), [["#"]], {"#": name}, False)
    assert r["blocks_set"] == 1 and list(r["names_read_as"]) == [name]
    assert w.to_java(w.resolve(name)[0])[0] == "bricks"
    with pytest.raises(ValueError, match="not a block"):
        w.fill("overworld", (0, -60, 0), (0, -60, 0), "stoone", "box", None, False)


def test_nested_edits_are_one_step(w):
    before = snapshot(w)

    def both(fail):
        w.fill("overworld", (0, -60, 0), (3, -58, 3), "stone", "box", None, False)
        w.objects.create("a", "tree", [10, -60, 10], (0, 0, 0), "south", {}, None, [], "overworld", False, False)
        if fail:
            raise ValueError("no")
        return {}

    with pytest.raises(ValueError, match="no"):
        w._edit(lambda: both(True))
    assert (snapshot(w) == before).all() and not w.objects.all
    w._edit(lambda: both(False))
    w.undo()
    assert (snapshot(w) == before).all() and not w.objects.all


def test_connect_repairs_old_work(w):
    put(w, (0, -60, 0, "java:oak_fence"), (1, -60, 0, "java:oak_fence"))
    w.joins.settle, keep = (lambda t: 0), w.joins.settle
    put(w, (0, -60, 0, "java:oak_fence"), (1, -60, 0, "java:oak_fence"))
    assert sides(w, 0, -60, 0) == set()
    w.joins.settle = keep
    assert w.connect("overworld", (0, -60, 0), (1, -60, 0))["blocks_changed"] == 2 and sides(w, 0, -60, 0) == {"e"}
