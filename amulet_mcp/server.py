"""MCP tools. All the work happens in engine.py and worlds.py."""

from __future__ import annotations

import atexit
import functools
import json
import logging
import sys
import threading
from pathlib import Path
from typing import Annotated, Any, Literal, Optional

from mcp.server import MCPServer
from mcp.server.mcpserver import Image
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field, ValidationError, validate_call

# stdout carries the MCP protocol, so logs must go to stderr.
logging.basicConfig(stream=sys.stderr, level=logging.WARNING)

from amulet_mcp.features import commands
from amulet_mcp.features import decor
from amulet_mcp.features import furnish
from amulet_mcp.features import models
from amulet_mcp.features import openings
from amulet_mcp.features import script as command_script
from amulet_mcp.geometry import parts
from amulet_mcp.pictures import render
from amulet_mcp.features import steps as batch
from amulet_mcp.features import terrain
from amulet_mcp.geometry import walk
from amulet_mcp.core import worlds
from amulet_mcp.core.engine import World

INSTRUCTIONS = """\
Create, inspect and edit Minecraft worlds (Bedrock and Java) while the game is NOT in that world.

Workflow: list_worlds -> open_world (editable=true to change things; this makes a full backup first)
-> look around with surface_map / read_region -> edit -> save_world -> close_world.
Edits stay in memory until save_world; undo/redo cover blocks, containers and entities.

- "world" in every tool is the id open_world returned. Omit it when one world is open.
- Coordinates are blocks. +x is east, +z is south, y is up. Regions include both corners.
- Block names use the world's own edition and version, e.g. Bedrock
  oak_stairs[weirdo_direction=2] vs Java oak_stairs[facing=north]. Use block_info to look them up.
- facing=north and half=top also work on Bedrock stairs, slabs and ladders. Any block can be written the Java
  way with java: in front, e.g. java:red_bed[facing=east,part=head] or java:spruce_trapdoor[facing=north,open=true].
- Wherever a block to place is asked for, a mix or a bottom-to-top gradient works too:
  "70%stone_bricks, 30%andesite" or "cobbled_deepslate > stone_bricks > calcite".
- Always read the area before building there. Afterwards look at it with render_view and fix what looks wrong.
- Ready-made parts: create_object (towers, walls along a line, gatehouses, keeps, halls, stairs, bridges, wells and
  more, see list_parts). Other details: build_layers. Bulk shapes: fill_region.
- Windows and doors in a wall that stands: add_openings. A furnished room: furnish_room.
- Game logic (timers, buttons, zones, scores, waves): build_commands turns a short script into command blocks.
- Anything repeated, spaced out or symmetrical: run_steps, with loops, sums and mirror. It is one undo step.
- Statues, vehicles, animals, furniture and other real things: find_models, then import_model.
- A look taken from a picture: picture_palette.
- To build with colours, block_spectrum turns hex colours into matching blocks.
- Ground: sculpt_terrain first, then draw_path, plant_trees, paint_ground and scatter_plants. These leave
  buildings, trees, water and named objects alone, so they are safe to use around a finished build.
- Fences, panes, walls and stair corners are joined up by themselves after every edit.
- See inside with render_view (cut_x, cut_z, hide_roof) or camera_view, which looks from any point as a player would.
- When a building is done: check_walkable finds rooms nobody can get to, and light_area lights the dark ones.
- Name the parts of a build (create_object / define_object / group_objects) so they can be changed, moved or restyled later.

Making builds look good: plan an uneven outline with one dominant tower; use 3 to 5 materials with clear jobs
and a roof that contrasts with the walls; never leave a wall flat for more than about 6 blocks (buttresses,
recessed windows, overhangs); mix wall materials, darker at the bottom; finish with small details.
- Save after each finished stage. If something goes wrong after saving, restore_backup brings back an earlier save
  or the world from before editing.
- Hints from earlier builders are in HINTS_FOLDER. Look there before a hard job, and if you
  work your way out of a tricky building or game-logic problem, leave a short hint (its README.md says how).
""".replace("HINTS_FOLDER", str(Path(__file__).parents[1] / "hints"))

mcp = MCPServer("amulet", instructions=INSTRUCTIONS, log_level="WARNING")
_open: dict[str, World] = {}
_lock = threading.RLock()

WorldId = Annotated[Optional[str], Field(description="Id from open_world. Optional if one world is open.")]
Dim = Annotated[str, Field(description="overworld, nether, end, or a full dimension id")]
Pos = Annotated[list[int], Field(min_length=3, max_length=3, description="[x, y, z]")]
Seed = Annotated[int, Field(ge=0, description="Changes the pattern of a mix")]
Create = Annotated[bool, Field(description="Allow writing where the game has not generated terrain yet")]


class Item(BaseModel):
    id: str = Field(description="Item id, e.g. diamond_sword. Not checked, so spell it exactly.")
    count: int = Field(1, description="0 clears the given slot. Above 64 is split when no slot is given.")
    slot: Optional[int | str] = Field(
        None, description="Slot number, or helmet/chestplate/leggings/boots/offhand for players. Omit for the first free slot."
    )
    name: Optional[str] = Field(None, description="Custom display name")
    lore: Optional[list[str]] = None
    enchantments: Optional[dict[str, int]] = Field(None, description="e.g. {'sharpness': 5}")
    damage: Optional[int] = Field(None, description="Durability used up")
    nbt: Optional[str] = Field(None, description="Extra SNBT merged into the item's tag/components")


class PlacedBlock(BaseModel):
    x: int
    y: int
    z: int
    block: str


TOOLS: dict[str, Any] = {}


def tool(fn):
    """Register a tool: one call at a time, with readable errors."""
    TOOLS[fn.__name__] = fn

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        with _lock:
            try:
                return fn(*args, **kwargs)
            except ToolError:
                raise
            except Exception as e:
                if not isinstance(e, (ValueError, RuntimeError)):
                    logging.exception("%s failed", fn.__name__)
                raise ToolError(f"{e}" if isinstance(e, ValueError) else f"{type(e).__name__}: {e}") from e

    return mcp.tool()(wrapped)


def _world(world: Optional[str]) -> World:
    if world is None:
        if len(_open) == 1:
            return next(iter(_open.values()))
        raise ValueError(f"Say which world. Open: {list(_open)}" if _open else "No world is open. Use open_world.")
    if world not in _open:
        raise ValueError(f"'{world}' is not open. Open: {list(_open) or 'none'}.")
    return _open[world]


def _specs(entries: list[Item]) -> list[dict]:
    return [e.model_dump(exclude_none=True) for e in entries]


# ---------------------------------------------------------------- worlds


@tool
def list_worlds() -> dict:
    """List the Minecraft worlds on this computer, newest first, and which are open here."""
    return {"open": {k: w.path for k, w in _open.items()}, "worlds": worlds.list_worlds()}


@tool
def create_world(
    name: str,
    platform: Literal["bedrock", "java"] = "bedrock",
    generator: Annotated[Literal["void", "flat", "default"], Field(description="void = empty, flat = superflat, default = normal terrain made by the game")] = "flat",
    layers: Annotated[Optional[list[str]], Field(description="Flat layers bottom to top, e.g. ['bedrock','dirt*2','grass_block']")] = None,
    gamemode: Literal["survival", "creative", "adventure"] = "creative",
    difficulty: Literal["peaceful", "easy", "normal", "hard"] = "normal",
    seed: Optional[int] = None,
    spawn: Annotated[Optional[list[int]], Field(min_length=3, max_length=3, description="[x, y, z]; default is on the ground")] = None,
    cheats: bool = True,
    version: Annotated[Optional[list[int]], Field(description="Game version such as [1,21,8]. Newer games upgrade it on open.")] = None,
    folder: Annotated[Optional[str], Field(description="Parent folder. Default is the game's own worlds folder.")] = None,
) -> dict:
    """Create a new world and open it for editing. Void worlds get a small stone platform at spawn."""
    if spawn is None:
        depth = sum(c for _, c in worlds.parse_layers(layers or worlds.CLASSIC_FLAT))
        spawn = [0, 64, 0] if generator != "flat" else [0, depth - 64, 0]
    path = worlds.create_world(
        name, platform, version, generator, layers, gamemode, difficulty, seed, tuple(spawn), cheats, folder
    )
    try:
        w = World(path, editable=True)
    except Exception as e:
        raise RuntimeError(f"The world was created at {path} but could not be opened: {e}") from e
    key = _key(w)
    _open[key] = w
    if generator == "void":
        x, y, z = spawn
        w.fill("overworld", (x - 2, y - 1, z - 2), (x + 2, y - 1, z + 2), "stone", "box", None, True)
        w.save()
    return {"world": key, **w.info()}


def _key(w: World) -> str:
    base = w.wrapper.level_name or "world"
    key, n = base, 1
    while key in _open:
        n += 1
        key = f"{base} ({n})"
    return key


@tool
def open_world(
    world: Annotated[str, Field(description="World name or folder path")],
    editable: Annotated[bool, Field(description="true makes a full backup, then allows edits")] = False,
) -> dict:
    """Open a world. Minecraft must not have it open. Returns the id to use in other tools."""
    path = worlds.resolve(world)
    for key, w in _open.items():
        if w.path == path:
            if editable and not w.editable:
                raise ValueError(f"'{key}' is open read-only. close_world it first, then reopen.")
            return {"world": key, **w.info()}
    w = World(path, editable)
    key = _key(w)
    _open[key] = w
    return {"world": key, **w.info()}


@tool
def world_info(world: WorldId = None) -> dict:
    """Version, dimensions, generated area, spawn and unsaved state of an open world."""
    return _world(world).info()


@tool
def save_world(world: WorldId = None) -> dict:
    """Write all pending edits to disk, then keep a snapshot of the world as it is now.

    Save after each finished stage: list_backups and restore_backup can go back to any of the last few.
    Snapshots are deleted by close_world."""
    return _world(world).save()


@tool
def close_world(
    world: WorldId = None,
    discard_changes: Annotated[bool, Field(description="Must be true to close with unsaved edits")] = False,
    keep_snapshots: Annotated[bool, Field(description="true when you are about to restore one of them")] = False,
) -> dict:
    """Close a world so Minecraft can open it again. Deletes its snapshots; the backup from before editing stays."""
    w = _world(world)
    if w.unsaved and not discard_changes:
        raise ValueError("There are unsaved changes. Call save_world, or pass discard_changes=true.")
    w.close()
    for key in [k for k, v in _open.items() if v is w]:
        del _open[key]
    dropped = worlds.drop_snapshots(w.path) if w.editable and not keep_snapshots else 0
    return {"closed": w.path, "backup": w.backup, "snapshots_deleted": dropped}


@tool
def undo(world: WorldId = None) -> dict:
    """Undo the last block, container or entity edit. Player and world-setting edits are not covered."""
    return _world(world).undo()


@tool
def redo(world: WorldId = None) -> dict:
    """Redo the last undone edit."""
    return _world(world).redo()


@tool
def list_backups() -> list[dict]:
    """Copies of worlds made by this server, newest first.

    kind "backup" was made before editing and is never deleted automatically. kind "snapshot" was made by save_world
    and goes when the world is closed; one that is still here is from a session that is open or stopped early."""
    return worlds.list_backups()


@tool
def restore_backup(backup: Annotated[str, Field(description="Backup folder from list_backups")]) -> dict:
    """Replace a world with one of its backups or snapshots. The current state is backed up first."""
    target = next((b["world_path"] for b in worlds.list_backups() if b["backup"] == backup), None)
    for key, w in _open.items():
        if w.path == target:
            raise ValueError(f"'{key}' is open here. Call close_world with keep_snapshots=true first.")
    return worlds.restore_backup(backup)


@tool
def export_world(
    world: Annotated[str, Field(description="World name or folder path. It must be closed.")],
    file: Annotated[str, Field(description="Destination ending in .mcworld (Bedrock) or .zip (Java)")],
    overwrite: bool = False,
) -> dict:
    """Pack a world into one file for sharing."""
    path = worlds.resolve(world)
    if any(w.path == path for w in _open.values()):
        raise ValueError("Close the world first (close_world).")
    worlds.check_not_in_use(path)
    return {"file": worlds.export_mcworld(path, file, overwrite)}


@tool
def set_world_settings(
    changes: Annotated[dict[str, Any], Field(description="e.g. {'name':'Hub','gamemode':'creative','difficulty':'easy','time':6000,'spawn':[0,64,0],'keepinventory':true}. Java game rules: 'GameRules.keepInventory'.")],
    world: WorldId = None,
) -> dict:
    """Change level.dat settings and game rules. See get_nbt with target 'level' for every key."""
    return _world(world).set_settings(changes)


# ---------------------------------------------------------------- reading


@tool
def read_region(from_pos: Pos, to_pos: Pos, mode: Annotated[Literal["layers", "counts"], Field(description="layers = a text map per y level (max 20,000 blocks); counts = totals per block")] = "layers", dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Read the blocks in a region."""
    return _world(world).read(dimension, tuple(from_pos), tuple(to_pos), mode)


@tool
def surface_map(x1: int, z1: int, x2: int, z2: int, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Height and type of the highest block in each column (max 64x64). In the nether this is the roof."""
    return _world(world).surface(dimension, x1, z1, x2, z2)


@tool
def find_blocks(from_pos: Pos, to_pos: Pos, blocks: Annotated[list[str], Field(min_length=1, description="Names, optionally with properties")], limit: Annotated[int, Field(ge=1, le=1000)] = 100, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Find where certain blocks are, e.g. chests or spawners."""
    return _world(world).find(dimension, tuple(from_pos), tuple(to_pos), blocks, limit)


@tool
def block_info(query: Annotated[str, Field(description="Part of a block name, or an exact name to see its properties")], world: WorldId = None) -> dict:
    """Search block names for this world's version and show an exact match's properties."""
    w = _world(world)
    matches = w.search_blocks(query)
    out: dict[str, Any] = {"matches": matches}
    if query.lower().removeprefix("minecraft:") in matches:
        out["details"] = w.block_details(query)
    return out


SaveTo = Annotated[Optional[str], Field(description="Also save the picture as this .png file")]


@tool
def render_view(
    from_pos: Pos,
    to_pos: Pos,
    view: Annotated[Literal["southeast", "northeast", "northwest", "southwest", "south", "east", "north", "west", "top"], Field(description="Where the camera stands. The corners look down at an angle; the sides look straight on.")] = "southeast",
    yaw: Annotated[Optional[float], Field(description="Instead of view: side the camera stands on in degrees. 0 south, 90 east, 180 north, 270 west")] = None,
    pitch: Annotated[Optional[float], Field(ge=-30, le=90, description="Camera height angle; 0 level, 90 straight down")] = None,
    size: Annotated[int, Field(ge=200, le=1600, description="Longest side in pixels")] = 1000,
    cut_x: Annotated[Optional[int], Field(description="Slice the build open at this x, leaving out what is nearer the camera")] = None,
    cut_z: Annotated[Optional[int], Field(description="The same at this z")] = None,
    hide_roof: Annotated[bool, Field(description="Leave out everything above the topmost rooms. For lower storeys, lower the top of the region.")] = False,
    save_to: SaveTo = None,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> Image:
    """Picture of a region with its real textures, unsaved edits included. Mobs, sign text and banner patterns are not shown."""
    y, p = render.VIEWS[view]
    img = _world(world).render(
        dimension, tuple(from_pos), tuple(to_pos), y if yaw is None else yaw, p if pitch is None else pitch, size, cut_x, cut_z, hide_roof
    )
    return _picture(img, save_to)


@tool
def camera_view(
    position: Annotated[list[float], Field(min_length=3, max_length=3, description="Where the eyes are. A player's eyes are 1.6 above the floor.")],
    look_at: Annotated[list[float], Field(min_length=3, max_length=3, description="Point in the middle of the picture")],
    fov: Annotated[float, Field(ge=20, le=120, description="Width of view in degrees")] = 80,
    distance: Annotated[int, Field(ge=16, le=128, description="How far to see. Farther is slower.")] = 64,
    width: Annotated[int, Field(ge=200, le=1600)] = 900,
    height: Annotated[int, Field(ge=200, le=1200)] = 560,
    save_to: SaveTo = None,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> Image:
    """Picture as seen by someone standing in the world, lit by the sky and by lamps. The best way to judge an interior; takes some seconds."""
    return _picture(_world(world).photograph(dimension, position, look_at, fov, distance, width, height), save_to)


def _picture(img, save_to: Optional[str]) -> Image:
    data = render.png(img)
    if save_to:
        if not save_to.lower().endswith(".png"):
            raise ValueError("save_to must end in .png.")
        try:
            with open(save_to, "xb") as f:
                f.write(data)
        except FileExistsError:
            raise ValueError(f"{save_to} already exists.") from None
    return Image(data=data, format="png")


@tool
def block_spectrum(
    colours: Annotated[list[str], Field(min_length=1, max_length=12, description="Hex colours to blend through in order, e.g. ['#0b1d51', '#7fd1ff']")],
    steps: Annotated[int, Field(ge=1, le=24, description="How many blocks")] = 7,
    only: Annotated[list[str], Field(description="Keep blocks whose name contains one of these, e.g. ['wool', 'concrete']")] = [],
    avoid: Annotated[list[str], Field(description="Drop blocks whose name contains one of these")] = [],
    must_have: Annotated[list[Literal["stairs", "slab", "wall"]], Field(description="Only materials that also come in these shapes, for roofs and trim")] = [],
    smooth: Annotated[bool, Field(description="Prefer plain textures over busy ones")] = False,
    include_falling: Annotated[bool, Field(description="Allow sand, gravel and concrete powder")] = False,
    world: WorldId = None,
) -> list:
    """Blocks whose real texture colours run from one hex colour to the next, with a picture. `gradient` can be used as the block in any building tool; it runs bottom to top. A difference above about 12 is a visibly poor match. The same block may repeat when nothing else comes close."""
    found, gradient, img = _world(world).spectrum(colours, steps, only, avoid, must_have, smooth, include_falling)
    return [json.dumps({"gradient": gradient, "steps": found}), Image(data=render.png(img), format="png")]


# ---------------------------------------------------------------- building


@tool
def fill_region(
    from_pos: Pos,
    to_pos: Pos,
    block: Annotated[str, Field(description="e.g. stone, oak_log[pillar_axis=x], air to clear, or a mix or gradient")],
    shape: Annotated[
        Literal["box", "hollow_box", "walls", "frame", "sphere", "hollow_sphere", "cylinder", "hollow_cylinder", "pyramid", "hollow_pyramid", "cone", "hollow_cone", "spire", "hollow_spire", "dome", "hollow_dome", "tube", "gable_x", "hollow_gable_x", "gable_z", "hollow_gable_z", "arch_x", "arch_z", "line"],
        Field(description="Fitted inside the region. Round shapes are vertical; tube is a cylinder without ends; spire is a cone that flares at the bottom; gable_x is a pitched roof with its ridge along x; arch_x is a round-topped opening that is wide along x (fill it with air); line runs from from_pos to to_pos."),
    ] = "box",
    replace: Annotated[Optional[list[str]], Field(description="Only change these blocks, e.g. ['dirt','grass_block']")] = None,
    thickness: Annotated[int, Field(ge=1, le=16, description="Of hollow shapes, walls and tube")] = 1,
    seed: Seed = 0,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Fill a region or shape with a block, or swap blocks using replace. Hollow shapes keep what is inside."""
    return _world(world).fill(dimension, tuple(from_pos), tuple(to_pos), block, shape, replace, create_chunks, thickness, seed)


@tool
def set_blocks(blocks: Annotated[list[PlacedBlock], Field(min_length=1, max_length=5000)], create_chunks: Create = False, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Place individual blocks."""
    return _world(world).set_blocks(dimension, [b.model_dump() for b in blocks], create_chunks)


@tool
def build_layers(
    origin: Annotated[list[int], Field(min_length=3, max_length=3, description="Lowest x, y, z corner")],
    layers: Annotated[list[list[str]], Field(description="Bottom to top. Each layer is rows of increasing z; each character is one block of increasing x.")],
    legend: Annotated[dict[str, str], Field(description="Character to block, e.g. {'#':'stone_bricks','.':'air'}. A space keeps the existing block.")],
    seed: Seed = 0,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Build a structure from text drawings, one per y level. The best tool for houses and details."""
    return _world(world).build(dimension, tuple(origin), layers, legend, create_chunks, seed)


Rotation = Annotated[Literal[0, 90, 180, 270], Field(description="Degrees around the vertical axis")]


@tool
def copy_region(
    from_pos: Pos,
    to_pos: Pos,
    destination: Annotated[list[int], Field(min_length=3, max_length=3, description="Where the lowest corner of the copy goes")],
    rotation: Rotation = 0,
    mirror: Literal["none", "x", "z"] = "none",
    include_air: bool = True,
    include_entities: bool = False,
    count: Annotated[int, Field(ge=1, le=64, description="How many copies to make")] = 1,
    step: Annotated[list[int], Field(min_length=3, max_length=3, description="[x, y, z] from each copy to the next")] = [0, 0, 0],
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    destination_dimension: Optional[str] = None,
    world: WorldId = None,
    destination_world: Annotated[Optional[str], Field(description="Another open world, even of the other edition")] = None,
) -> dict:
    """Copy blocks and containers elsewhere in the same world or into another open world."""
    from amulet.api.selection import SelectionGroup

    src = _world(world)
    dst = _world(destination_world) if destination_world else src
    dim = src.dim(dimension)
    sel = SelectionGroup(src.box(dim, tuple(from_pos), tuple(to_pos), 32_000_000))
    if count > 1 and not any(step):
        raise ValueError("Give a step when count is more than 1.")
    places = [tuple(d + n * s for d, s in zip(destination, step)) for n in range(count)]
    paste = lambda at: dst.paste(
        src.level, dim, sel, destination_dimension or dimension, at,
        rotation, mirror, include_air, include_entities, create_chunks,
    )  # fmt: skip
    return paste(places[0]) if count == 1 else dst._edit(lambda: {"copies": [paste(at) for at in places]})


@tool
def export_structure(from_pos: Pos, to_pos: Pos, file: Annotated[str, Field(description="Path ending in .mcstructure, .schem, .schematic or .construction")], overwrite: bool = False, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Save a region as a structure file."""
    return _world(world).export_structure(dimension, tuple(from_pos), tuple(to_pos), file, overwrite)


@tool
def import_structure(
    file: Annotated[str, Field(description="A .mcstructure, .schem, .schematic or .construction file")],
    destination: Annotated[list[int], Field(min_length=3, max_length=3, description="Where its lowest corner goes")],
    rotation: Rotation = 0,
    mirror: Literal["none", "x", "z"] = "none",
    include_air: bool = True,
    include_entities: bool = True,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Paste a structure file into the world, converting between editions if needed."""
    return _world(world).import_structure(
        file, dimension, tuple(destination), rotation, mirror, include_air, include_entities, create_chunks
    )


# ---------------------------------------------------------------- terrain

XZ = Annotated[list[int], Field(min_length=2, max_length=2, description="[x, z]")]


@tool
def sculpt_terrain(
    from_xz: XZ,
    to_xz: XZ,
    action: Annotated[Literal["hill", "plateau", "pit", "roughen", "flatten", "smooth"], Field(description="hill = rounded, plateau = flat top with steep sides, roughen = random bumps")],
    height: Annotated[int, Field(ge=1, le=100, description="Blocks up or down; for smooth, how strongly")] = 6,
    level: Annotated[Optional[int], Field(description="flatten: y to level to. Default is the middle height there.")] = None,
    surface: Annotated[Optional[str], Field(description="New top block or mix. Default keeps what is there.")] = None,
    under: str = "dirt",
    cliff: Annotated[str, Field(description="Shown where the ground drops 3 or more")] = terrain.CLIFF,
    water_level: Annotated[Optional[int], Field(description="Fill changed ground below this y with water, e.g. pit for a lake")] = None,
    bed: Annotated[str, Field(description="Ground under that water")] = "50%gravel, 30%sand, 20%clay",
    flat_top: Annotated[float, Field(ge=0.1, le=0.95, description="plateau: share of the width that is flat. The result says where it is.")] = 0.7,
    rough: Annotated[float, Field(ge=0, le=1, description="How uneven slopes and cliffs are; 0 gives smooth steps")] = 0.5,
    margin: Annotated[int, Field(ge=0, le=16, description="Ease off this many blocks from buildings")] = 4,
    seed: Seed = 0,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Reshape the ground in an uneven oval that fills the area (max 200x200), carrying grass and plants along."""
    return _world(world).terrain.sculpt(dimension, from_xz, to_xz, action, height, level, surface, under, cliff, bed, water_level, margin, seed, create_chunks, flat_top, rough)


@tool
def paint_ground(from_xz: XZ, to_xz: XZ, block: Annotated[str, Field(description="Block or mix for the top layer")], replace: Annotated[Optional[list[str]], Field(description="Only these surface blocks")] = None, coverage: Annotated[float, Field(gt=0, le=1, description="Below 1 it is laid in natural patches")] = 1.0, seed: Seed = 0, create_chunks: Create = False, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Change the top layer of open ground."""
    return _world(world).terrain.dress(dimension, from_xz, to_xz, block, replace, coverage, seed, create_chunks)


@tool
def scatter_plants(from_xz: XZ, to_xz: XZ, plants: Annotated[str, Field(description="Plant or mix. Two-block plants are placed whole.")] = terrain.MEADOW, density: Annotated[float, Field(gt=0, le=1, description="Share of the ground covered")] = 0.25, seed: Seed = 0, create_chunks: Create = False, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Grow grass and flowers in natural clumps on open soil."""
    return _world(world).terrain.scatter(dimension, from_xz, to_xz, plants, density, seed, create_chunks)


@tool
def draw_path(
    points: Annotated[list[XZ], Field(min_length=2, max_length=50, description="[x, z] points; a smooth curve goes through all of them")],
    width: Annotated[int, Field(ge=1, le=30)] = 4,
    kind: Annotated[Literal["path", "river"], Field(description="path follows the ground; river is dug out and filled")] = "path",
    block: Annotated[Optional[str], Field(description="Path surface or river bed, block or mix")] = None,
    depth: Annotated[int, Field(ge=1, le=20, description="River depth in the middle")] = 3,
    water_level: Annotated[Optional[int], Field(description="River surface y. Default is the low end of the ground along it.")] = None,
    seed: Seed = 0,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Lay a winding path or dig a river along points."""
    return _world(world).terrain.path(dimension, points, width, kind, block, depth, water_level, seed, create_chunks)


@tool
def plant_trees(
    id: Annotated[str, Field(description="Name for this group; it becomes an object you can move, restyle or remove")],
    from_xz: XZ,
    to_xz: XZ,
    count: Annotated[int, Field(ge=1, le=200)] = 10,
    kinds: Annotated[list[Literal["oak", "birch", "spruce", "jungle", "acacia", "dark_oak", "cherry", "mangrove"]], Field(min_length=1)] = ["oak", "birch"],
    spacing: Annotated[int, Field(ge=2, le=40, description="Least distance between trunks")] = 7,
    keep_clear: Annotated[int, Field(ge=0, le=20, description="Least distance from paths and other bare ground")] = 3,
    tags: list[str] = ["trees"],
    seed: Seed = 0,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Plant varied trees on open soil, away from buildings."""
    return _world(world).terrain.forest(dimension, id, from_xz, to_xz, count, kinds, spacing, seed, tags, create_chunks, keep_clear)


# ---------------------------------------------------------------- objects

At = Annotated[Optional[list[int] | str], Field(description="[x, y, z] or another object's anchor such as 'keep.top'. Every object has origin, center, top, bottom, north, south, east and west, plus its own.")]
Shift = Annotated[list[int], Field(min_length=3, max_length=3, description="Extra [x, y, z] offset")]
ObjId = Annotated[str, Field(description="Object id")]
Overwrite = Annotated[bool, Field(description="Take over places that belong to other objects. Normally those are left alone.")]
Facing = Literal["south", "west", "north", "east"]


Targets = Annotated[str | list[str], Field(description="An id (with everything under it), 'tag:name', or a list of those")]


@tool
def list_parts() -> dict:
    """The ready-made parts create_object can build, with every setting and its default."""
    return parts.describe()


@tool
def create_object(
    id: ObjId,
    part: Annotated[str, Field(description="From list_parts: tower, wall, curtain, gatehouse, keep, hall, stairs, bridge, well, stall, lamp_post, fireplace, chandelier, dormer, buttress, tree")],
    at: At,
    offset: Shift = [0, 0, 0],
    facing: Annotated[Facing, Field(description="Which way its front looks")] = "south",
    settings: Annotated[dict[str, Any], Field(description="Only the ones to change, see list_parts")] = {},
    parent: Annotated[Optional[str], Field(description="Object this belongs to; it moves along with it")] = None,
    tags: list[str] = [],
    overwrite: Overwrite = False,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Build a named part that can be changed later with edit_object. `at` is the middle of its lowest layer."""
    if at is None:
        raise ValueError("Say where with at.")
    return _world(world).objects.create(id, part, at, offset, facing, settings, parent, tags, dimension, overwrite, create_chunks)


@tool
def define_object(
    id: ObjId,
    from_pos: Pos,
    to_pos: Pos,
    parent: Optional[str] = None,
    tags: list[str] = [],
    anchors: Annotated[dict[str, list[int]], Field(description="Named world positions, e.g. {'door': [0, 64, 5]}")] = {},
    facing: Facing = "south",
    ignore: Annotated[list[str], Field(description="Blocks in the region that are not part of it")] = ["grass_block", "dirt", "bedrock"],
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Name blocks that are already there, so they can be moved, copied, restyled or removed as one. Air and other objects' blocks are left out."""
    return _world(world).objects.define(id, tuple(from_pos), tuple(to_pos), parent, tags, anchors, facing, ignore, dimension)


@tool
def list_objects(target: Annotated[Optional[str], Field(description="An id (with everything under it) or 'tag:name'. Omit for all.")] = None, check_changes: Annotated[bool, Field(description="Also count blocks changed since the object was placed")] = False, world: WorldId = None) -> dict:
    """Named objects with their place, size, settings, parent and tags."""
    return _world(world).objects.list(target, check_changes)


@tool
def edit_object(
    id: ObjId,
    settings: Annotated[dict[str, Any], Field(description="Settings to change; the part is rebuilt with them")] = {},
    parent: Annotated[Optional[str], Field(description="New parent, or '' for none")] = None,
    tags: Optional[list[str]] = None,
    anchors: Annotated[dict[str, list[int]], Field(description="Anchors to add, as world positions")] = {},
    discard_changes: Annotated[bool, Field(description="Rebuild even if blocks were changed by hand, losing those changes")] = False,
    overwrite: Overwrite = False,
    world: WorldId = None,
) -> dict:
    """Change an object, e.g. settings={'height': 30} for a taller tower. Refuses if it would undo changes made by hand."""
    return _world(world).objects.edit(id, settings, parent, tags, anchors, discard_changes, overwrite)


@tool
def move_object(id: ObjId, to: At = None, by: Shift = [0, 0, 0], rotation: Rotation = 0, world: WorldId = None) -> dict:
    """Move or turn an object and everything under it, containers included. What it covered comes back. Mobs stay."""
    if to is None and not any(by) and not rotation:
        raise ValueError("Give to, by or rotation.")
    return _world(world).objects.move(id, to, by, rotation)


@tool
def copy_object(id: ObjId, new_id: str, to: At = None, by: Annotated[list[int], Field(min_length=3, max_length=3, description="Step between copies")] = [0, 0, 0], rotation: Rotation = 0, mirror: Literal["none", "x", "z"] = "none", count: Annotated[int, Field(ge=1, le=64)] = 1, world: WorldId = None) -> dict:
    """Copy an object and everything under it, once or in a row. Several copies are named new_id_1, new_id_2 and so on."""
    return _world(world).objects.copy(id, new_id, to, by, rotation, mirror, count)


@tool
def remove_object(id: ObjId, keep_blocks: Annotated[bool, Field(description="Only forget the name")] = False, world: WorldId = None) -> dict:
    """Remove an object and everything under it, putting back what was there before."""
    return _world(world).objects.remove(id, keep_blocks)


@tool
def restyle_object(target: Targets, swaps: Annotated[dict[str, str], Field(description="Old block to new block or mix, e.g. {'dark_oak_stairs': 'warped_stairs'}. Direction and shape are kept.")], seed: Seed = 0, world: WorldId = None) -> dict:
    """Swap materials in one object or in everything with a tag."""
    return _world(world).objects.restyle(target, swaps, seed)


@tool
def group_objects(id: ObjId, members: Annotated[list[str], Field(min_length=1, description="Ids or 'tag:name'")], tags: list[str] = [], world: WorldId = None) -> dict:
    """Put objects under one name, so they can be moved, copied, restyled, weathered or removed together."""
    return _world(world).objects.group(id, members, tags)


@tool
def weather_object(
    target: Targets,
    moss: Annotated[float, Field(ge=0, le=1, description="Mossy blocks, mostly low down")] = 0.3,
    cracks: Annotated[float, Field(ge=0, le=1)] = 0.2,
    vines: Annotated[float, Field(ge=0, le=1, description="Vines hanging down outside walls")] = 0.2,
    missing: Annotated[float, Field(ge=0, le=1, description="Stones gone from the top, for a ruin")] = 0,
    seed: Seed = 0,
    world: WorldId = None,
) -> dict:
    """Make objects look old. Parts keep the look when edit_object rebuilds them."""
    return _world(world).objects.weather(target, moss, cracks, vines, missing, seed)


# ---------------------------------------------------------------- rooms and finishing


@tool
def add_openings(
    from_pos: Annotated[list[int], Field(min_length=3, max_length=3, description="One lower corner of the wall stretch; its y is the floor the sill is counted from")],
    to_pos: Annotated[list[int], Field(min_length=3, max_length=3, description="Opposite upper corner. The box should be just the wall, as thick as it is.")],
    facing: Annotated[Facing, Field(description="Which way the outside of the wall looks")],
    style: Annotated[Literal["arched", "square", "slit", "round", "shuttered", "door", "archway"], Field(description="archway is an open passage")] = "arched",
    width: Annotated[int, Field(ge=1, le=15)] = 2,
    height: Annotated[int, Field(ge=1, le=30)] = 3,
    sill: Annotated[int, Field(ge=0, le=60, description="Blocks from the bottom of the box to the opening")] = 2,
    count: Annotated[int, Field(ge=0, le=100, description="0 = as many as fit at that spacing")] = 0,
    spacing: Annotated[int, Field(ge=2, le=60, description="From one opening to the next")] = 5,
    glass: Annotated[str, Field(description="Block or mix, or '' for none")] = "glass_pane",
    trim: Annotated[str, Field(description="Lintels and sills")] = "polished_andesite",
    wood: Annotated[str, Field(description="Wood type of doors and shutters, e.g. dark_oak")] = "spruce",
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Cut evenly spaced windows, doors or archways into a wall that stands, with glass, lintels and sills."""
    return openings.cut(_world(world), dimension, tuple(from_pos), tuple(to_pos), facing, style, width, height, sill, count, spacing, glass, trim, wood)


@tool
def furnish_room(
    id: Annotated[str, Field(description="Name for the furniture, to move, restyle or remove it later")],
    from_pos: Annotated[list[int], Field(min_length=3, max_length=3, description="Corner of the room in the lowest layer of air, just above the floor")],
    to_pos: Annotated[list[int], Field(min_length=3, max_length=3, description="Opposite corner, just under the ceiling. Walls inside the box are left out by themselves.")],
    theme: Literal["throne_room", "great_hall", "dining_room", "library", "study", "bedroom", "barracks", "tavern", "kitchen", "forge", "armoury", "treasury", "alchemy", "enchanting", "chapel", "storage"],
    wood: Annotated[str, Field(description="Wood type, e.g. dark_oak")] = "spruce",
    colour: Annotated[str, Field(description="Dye colour for carpets, beds and cloths. '' = what suits the theme")] = "",
    fullness: Annotated[float, Field(ge=0.1, le=1)] = 0.6,
    lights: bool = True,
    parent: Annotated[Optional[str], Field(description="Object this belongs to, e.g. the keep")] = None,
    seed: Seed = 0,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Fill an empty room with furniture along its walls and in the middle. Doors, stairs and the ways between them stay free."""
    return furnish.furnish(_world(world), dimension, id, tuple(from_pos), tuple(to_pos), theme, wood, colour, fullness, lights, parent, seed)


@tool
def check_walkable(
    start: Annotated[list[int], Field(min_length=3, max_length=3, description="Where a player starts, e.g. in front of the gate")],
    from_pos: Pos,
    to_pos: Annotated[list[int], Field(min_length=3, max_length=3, description="The box to check, with some ground around the build (max 6 million blocks)")],
    targets: Annotated[dict[str, list[int]], Field(description="Places that must be reachable, e.g. {'throne': [10, 65, 20]}")] = {},
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Walk through a build on paper: jumping, stairs, ladders, doors and drops of up to 3. Lists rooms that cannot be reached and what is in the way. Sealed roof spaces are listed too."""
    return walk.check(_world(world), dimension, tuple(start), tuple(from_pos), tuple(to_pos), targets)


@tool
def light_area(
    from_pos: Pos,
    to_pos: Pos,
    block: Annotated[str, Field(description="Light to use. Lanterns hang from ceilings, torches go on walls.")] = "lantern",
    least: Annotated[int, Field(ge=1, le=14, description="Light level every floor should have. 1 stops monsters.")] = 1,
    max_lights: Annotated[int, Field(ge=1, le=500)] = 60,
    place: Annotated[bool, Field(description="false only reports the dark places")] = True,
    indoors_only: bool = True,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Find floors where monsters could appear at night and light them with few lamps, out of the way."""
    return walk.light(_world(world), dimension, tuple(from_pos), tuple(to_pos), block, least, max_lights, place, indoors_only)


@tool
def connect_blocks(from_pos: Pos, to_pos: Pos, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Join fences, panes, bars, walls and stair corners that are already there. New edits do this by themselves."""
    return _world(world).connect(dimension, tuple(from_pos), tuple(to_pos))


@tool
def place_banner(
    pos: Pos,
    colour: Annotated[str, Field(description="Dye colour of the cloth")],
    patterns: Annotated[list[str], Field(max_length=16, description=f"'dye pattern' in the order they are laid on, e.g. ['yellow cross', 'black border']. Patterns: {', '.join(decor.PATTERNS)}")] = [],
    facing: Facing = "south",
    standing: Annotated[bool, Field(description="On the ground; otherwise it hangs on the wall behind it")] = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Hang or stand a real banner with patterns."""
    return decor.banner(_world(world), dimension, tuple(pos), colour, patterns, facing, standing)


@tool
def place_sign(
    pos: Pos,
    text: Annotated[str, Field(description="Up to 4 lines separated by \\n")],
    back: Annotated[str, Field(description="Text on the other side")] = "",
    kind: Annotated[Literal["wall", "standing", "hanging", "wall_hanging"], Field(description="hanging needs a block above it")] = "wall",
    facing: Facing = "south",
    wood: str = "oak",
    colour: str = "black",
    glowing: bool = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Place a sign with text on it."""
    return decor.sign(_world(world), dimension, tuple(pos), text, back, wood, kind, facing, colour, glowing)


@tool
def place_armor_stand(
    pos: Pos,
    gear: Annotated[dict[str, str | Item], Field(description="helmet, chestplate, leggings, boots, mainhand and offhand, each an item id or a full item, e.g. {'helmet': 'iron_helmet', 'mainhand': {'id': 'iron_sword', 'enchantments': {'sharpness': 1}}}")] = {},
    facing: Facing = "south",
    arms: Annotated[bool, Field(description="Java: show arms even when empty-handed")] = False,
    name: Optional[str] = None,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Put up an armour stand, dressed. It is an entity, so render_view does not show it."""
    worn = {k: v.model_dump(exclude_none=True) if isinstance(v, Item) else v for k, v in gear.items()}
    return decor.armour_stand(_world(world), dimension, tuple(pos), worn, facing, arms, name)


# ---------------------------------------------------------------- 3D models and pictures


@tool
def find_models(
    query: Annotated[str, Field(min_length=2, description="English noun, e.g. ship, chair, lion, triceratops")],
    source: Annotated[Literal["all", "polyhaven", "smithsonian"], Field(description="polyhaven = props and furniture; smithsonian = museum scans of statues, fossils, aircraft")] = "all",
    limit: Annotated[int, Field(ge=1, le=40)] = 12,
) -> dict:
    """Search free 3D model libraries on the internet. Give a result's `model` to import_model. Sends only the search words."""
    return models.find(query, source, limit)


@tool
def import_model(
    id: ObjId,
    model: Annotated[str, Field(description="A `model` from find_models, a file on this computer, or a direct https link to a file. .glb, .gltf, .obj, .stl, .ply, .3mf and .zip work as they are; .blend, .fbx, .dae and .usd need Blender installed.")],
    at: At,
    size: Annotated[Optional[float], Field(gt=0, le=384, description="Longest side in blocks. Default 32. Give only one of size, height and scale.")] = None,
    height: Annotated[Optional[float], Field(gt=0, le=384, description="Height in blocks")] = None,
    scale: Annotated[Optional[float], Field(gt=0, description="Blocks per unit of the model. 1 is life size for most models.")] = None,
    up: Annotated[Literal["auto", "x", "-x", "y", "-y", "z", "-z"], Field(description="Which way is up in the file. Change it if the model lies on its side.")] = "auto",
    rotation: Rotation = 0,
    block: Annotated[str, Field(description="Build it all from this block or mix, e.g. for a stone statue. Default matches the model's own colours.")] = "",
    only: Annotated[list[str], Field(description="Match colours only with blocks whose name contains one of these, e.g. ['wool', 'concrete', 'terracotta']")] = [],
    avoid: list[str] = [],
    colours: Annotated[int, Field(ge=1, le=48, description="How many shades to tell apart. Fewer looks cleaner.")] = 12,
    smooth: Annotated[bool, Field(description="Prefer plain textures")] = True,
    slabs: Annotated[bool, Field(description="Use half slabs for finer shapes where the material has them")] = False,
    interior: Annotated[str, Field(description="'hollow' leaves the inside alone, 'solid' fills it, or name a block")] = "hollow",
    brightness: Annotated[float, Field(gt=0, le=4)] = 1,
    saturation: Annotated[float, Field(ge=0, le=4)] = 1,
    parent: Optional[str] = None,
    tags: list[str] = ["model"],
    overwrite: Overwrite = False,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Build a 3D model out of blocks matched to its real texture colours. `at` is the middle of its underside. It becomes a named object. Look at it with render_view: detail needs size, about 30 blocks for furniture and 60 or more for ships and animals."""
    if at is None:
        raise ValueError("Say where with at.")
    return models.bring(
        _world(world), id, model, at, dimension, size, height, scale, up, rotation, block, only, avoid, colours, smooth, slabs,
        interior, brightness, saturation, parent, tags, overwrite, create_chunks,
    )  # fmt: skip


@tool
def picture_palette(
    file: Annotated[str, Field(description="Picture on this computer, or a direct https link to one")],
    count: Annotated[int, Field(ge=2, le=16, description="How many main colours")] = 7,
    only: list[str] = [],
    avoid: list[str] = [],
    must_have: Annotated[list[Literal["stairs", "slab", "wall"]], Field(description="Only materials that also come in these shapes")] = [],
    smooth: bool = False,
    world: WorldId = None,
) -> list:
    """The main colours of a reference picture with blocks that match, largest share first. `dark_to_light` is a ready mix for a gradient."""
    found, ramp, img = models.picture_palette(_world(world), file, count, only, avoid, must_have, smooth)
    return [json.dumps({"dark_to_light": ramp, "colours": found}), Image(data=render.png(img), format="png")]


# ---------------------------------------------------------------- many edits at once

IN_STEPS = [
    "fill_region", "set_blocks", "build_layers", "copy_region", "import_structure", "sculpt_terrain", "paint_ground", "scatter_plants",
    "draw_path", "plant_trees", "create_object", "define_object", "edit_object", "move_object", "copy_object", "remove_object",
    "restyle_object", "group_objects", "weather_object", "add_openings", "furnish_room", "light_area", "connect_blocks", "place_banner",
    "place_sign", "place_armor_stand", "import_model", "set_container", "spawn_entity", "remove_entities",
]  # fmt: skip


@tool
def run_steps(
    steps: Annotated[list[dict[str, Any]], Field(min_length=1, max_length=500, description=(
        "Each step is {tool, args} with that tool's own arguments (leave out world), or {steps: [...]} for a group. Optional keys: "
        "for = {'i': 5} (0 to 4), {'i': {'from': 0, 'to': 30, 'step': 6}} (to included) or {'c': ['red', 'blue']}, several names give every combination; "
        "if = '=i % 2 == 0'; set = {'h': '=h + 2'}. In args, '=x + i*6' becomes the number and 'tower_{i}' is filled in. "
        "Sums know + - * / // % **, comparisons, a if b else c, row[i] (runs round), rand(a,b), min, max, abs, round, floor, ceil, sqrt, sin and cos in degrees."
    ))],
    variables: Annotated[dict[str, Any], Field(description="e.g. {'x': 100, 'y': 64, 'colours': ['red', 'white']}")] = {},
    mirror: Annotated[dict[Literal["x", "z"], float], Field(description="Repeat everything these steps build on the other side of a line: {'x': 100} mirrors across the block x=100, {'x': 100.5} between 100 and 101. Both x and z give four-way symmetry. Named objects get a twin called id_mirror; entities are not mirrored.")] = {},
    seed: Seed = 0,
    world: WorldId = None,
) -> dict:
    """Run many edits in one go with variables, loops and symmetry. It is all one undo step, and if any step fails nothing is changed. Example: steps=[{'tool': 'fill_region', 'for': {'i': 8}, 'args': {'from_pos': ['=x+i*6', '=y', 0], 'to_pos': ['=x+i*6', '=y+9', 0], 'block': 'stone_bricks'}}]"""
    w = _world(world)
    key = next(k for k, v in _open.items() if v is w)

    def call(name: str, args: dict) -> Any:
        if args.get("world", key) != key or args.get("destination_world", key) not in (None, key):
            raise ValueError("All steps work in the same world.")
        try:
            return validate_call(TOOLS[name])(**{**args, "world": key})
        except ValidationError as e:
            raise ValueError("; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()[:4])) from None

    return batch.run(w, steps, variables, mirror, seed, call, IN_STEPS)


# ---------------------------------------------------------------- command blocks


@tool
def build_commands(
    id: Annotated[str, Field(description="Name for the machine, small letters and digits. It is also its scoreboard. Building again with the same id replaces it.")],
    script: Annotated[str, Field(description="Indented like Python. The language:\n" + command_script.HELP)],
    at: Annotated[At, Field(description="Lowest corner of the machine, one block high. Pick air that players cannot reach, near the world's spawn.")],
    along: Annotated[Literal["x", "z"], Field(description="Direction of the rows")] = "x",
    width: Annotated[int, Field(ge=2, le=64, description="Longest row before it turns back")] = 16,
    keep_loaded: Annotated[bool, Field(description="Keep the machine running when players are far away")] = True,
    preview: Annotated[bool, Field(description="Only show the commands it would make")] = False,
    overwrite: Annotated[bool, Field(description="Replace blocks that are in the way")] = False,
    create_chunks: Create = False,
    dimension: Dim = "overworld",
    world: WorldId = None,
) -> dict:
    """Write game logic as a simple script and get working rows of command blocks. The scoreboards, tags and timers it needs are made for you. list_objects shows the script again; remove_object takes the machine away."""
    if at is None:
        raise ValueError("Say where with at.")
    return commands.build(_world(world), id, script, at, along, width, keep_loaded, preview, overwrite, dimension, create_chunks)


# ---------------------------------------------------------------- inventories


@tool
def get_container(pos: Pos, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Items in a chest, barrel, shulker box, hopper, furnace and so on. Each half of a double chest is separate."""
    return _world(world).get_container(dimension, tuple(pos))


@tool
def set_container(pos: Pos, items: list[Item], replace: Annotated[bool, Field(description="Empty the container first")] = False, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Put items in a container. Listed slots are overwritten and the rest kept unless replace is true."""
    return _world(world).set_container(dimension, tuple(pos), _specs(items), replace)


@tool
def list_players(world: WorldId = None) -> dict:
    """Ids of players saved in the world. '~local_player' is the singleplayer owner."""
    return {"players": _world(world).player_ids()}


Player = Annotated[str, Field(description="Id from list_players")]


@tool
def get_player(player: Player = "~local_player", world: WorldId = None) -> dict:
    """A player's position, gamemode, XP, inventory, armor and ender chest."""
    return _world(world).get_player(player)


@tool
def set_player_items(items: list[Item], player: Player = "~local_player", section: Literal["inventory", "ender_chest"] = "inventory", replace: Annotated[bool, Field(description="Clear the section first, armor included")] = False, world: WorldId = None) -> dict:
    """Give or change a player's items. Slots 0-8 are the hotbar and 9-35 the rest."""
    return _world(world).set_items(player, _specs(items), section, replace)


@tool
def set_player(player: Player = "~local_player", position: Annotated[Optional[list[float]], Field(description="Feet position [x, y, z]")] = None, dimension: Optional[str] = None, gamemode: Optional[Literal["survival", "creative", "adventure", "spectator"]] = None, xp_level: Annotated[Optional[int], Field(ge=0)] = None, world: WorldId = None) -> dict:
    """Move a player or change their gamemode or XP level."""
    return _world(world).set_player(player, position, dimension, gamemode, xp_level)


# ---------------------------------------------------------------- entities and NBT


@tool
def list_entities(from_pos: Pos, to_pos: Pos, type: Annotated[Optional[str], Field(description="e.g. villager")] = None, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """List mobs, dropped items and other entities in a region (first 200)."""
    return _world(world).entities(dimension, tuple(from_pos), tuple(to_pos), type)


@tool
def spawn_entity(type: Annotated[str, Field(description="Entity id, e.g. cow. Not checked, so spell it exactly.")], pos: Annotated[list[float], Field(min_length=3, max_length=3)], nbt: Annotated[Optional[str], Field(description="Extra SNBT in the world's own format")] = None, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Add an entity."""
    return _world(world).spawn(dimension, type, pos, nbt)


@tool
def remove_entities(from_pos: Pos, to_pos: Pos, type: Annotated[Optional[str], Field(description="Omit to remove every entity in the region")] = None, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Remove entities in a region."""
    return _world(world).remove_entities(dimension, tuple(from_pos), tuple(to_pos), type)


Target = Annotated[str, Field(description="'level', 'player:<id>' or 'block:x,y,z'")]


@tool
def get_nbt(target: Target, path: Annotated[str, Field(description="Dotted path, e.g. 'Inventory.0'. Empty = everything")] = "", dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Read raw data (SNBT) of level.dat, a player or a block such as a sign or spawner."""
    return _world(world).get_nbt(target, path, dimension)


@tool
def set_nbt(target: Target, path: str, snbt: Annotated[Optional[str], Field(description="New typed value, e.g. '1b', '\"text\"' or '{a:1}'. Omit to delete the tag.")] = None, dimension: Dim = "overworld", world: WorldId = None) -> dict:
    """Change one raw value, for things without their own tool: sign text, spawner mobs, player health."""
    return _world(world).set_nbt(target, path, snbt, dimension)


def _close_all() -> None:
    for w in _open.values():
        try:
            w.close()
        except Exception:
            logging.exception("Could not close %s", w.path)
    _open.clear()


def main() -> None:
    atexit.register(_close_all)
    mcp.run("stdio")
