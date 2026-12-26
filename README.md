# Amulet MCP

An MCP server that lets AI assistants create, inspect and edit Minecraft worlds (Bedrock and Java)
using [Amulet](https://www.amuletmc.com)'s core library. The Amulet editor itself is not needed.

## Use

It works with any assistant that supports local (stdio) MCP servers. After the setup below, `.mcp.json` registers it
for Claude Code sessions started in this folder; in other clients, enter the same command, arguments and `PYTHONPATH`
in their MCP settings. Restart the client and approve the `amulet` server if asked. **Leave the world in Minecraft first**; a
world that is open in the game is refused.

| Area | Tools |
|---|---|
| Worlds | list, create (void / flat / normal terrain), open, save, close, settings and game rules, export to `.mcworld` / `.zip` |
| Look | pictures with real textures (`render_view`, with cutaways), eye-level pictures from any point (`camera_view`), text maps of a region, surface heights, find blocks, look up block names |
| Build | fill and shapes (cones, domes, roofs, arches...), replace, single blocks, build from text drawings, copy / rotate / mirror / repeat |
| Mixes | anywhere a block is placed: `70%stone_bricks, 30%andesite`, or bottom to top `cobbled_deepslate > stone_bricks` |
| Colours | `block_spectrum`: hex colours in, a run of matching blocks out, ready to use as a gradient |
| Many at once | `run_steps`: loops, sums, conditions and mirror symmetry over the other tools, as one undo step |
| Rooms | `furnish_room` (16 themes), `add_openings` (windows, doors), `light_area`, `check_walkable` |
| 3D models | `find_models` searches free libraries, `import_model` turns a model into blocks in its own colours |
| Pictures in | `picture_palette`: a reference picture's main colours as blocks |
| Game logic | `build_commands`: a simple script becomes working command blocks, for Bedrock or Java |
| Decor | banners with patterns, signs with text, dressed armour stands |
| Terrain | hills, plateaus, pits, lakes, rivers, paths, smoothing, ground patches, plants, trees |
| Objects | named parts that can be edited, moved, copied, grouped, weathered, restyled and removed; ready-made keep, gatehouse, tower, curtain wall, hall, stairs, bridge, well, stall, lamp post, fireplace, chandelier, dormer, buttress and tree |
| Structures | import and export `.mcstructure`, `.schem`, `.schematic`, `.construction` |
| Items | containers, player inventory, armor, offhand, ender chest, names, lore, enchantments |
| Other | player position / gamemode / XP, entities, raw NBT, undo / redo |

## Safety

- Worlds open read-only unless `editable=true`, which copies the whole world to `backups/` first.
- Nothing reaches the world's files until `save_world`.
- `restore_backup` swaps a backup in, after backing up the current state.
- Each `save_world` also keeps a snapshot, so a long build can go back to an earlier stage. The newest 3 are kept
  (`AMULET_MCP_SNAPSHOTS` changes that; 0 turns them off), and `close_world` deletes them. If the server stops before
  the world is closed they stay, and go the next time that world is edited and closed.
- The backups from before editing are never deleted automatically. Clear out `backups/` when it gets large.
- To keep a finished build, export it with `export_world`. Backups only hold the world from before.

## Objects

`create_object` builds a part from settings, and `edit_object` rebuilds it with new ones. `define_object` names
blocks that are already there. Objects can have a parent (they move together), tags (restyle every `tag:tower`
at once) and anchors (`keep.top`). Each one remembers what it covered, so removing it leaves no hole.
Rebuilding refuses to undo changes made by hand unless told to. Records are in `objects/`, saved with the
world and included in backups. New parts are added in `amulet_mcp/geometry/builds.py`.

## 3D models

`find_models` searches Poly Haven (CC0 props, furniture, ships) and the Smithsonian (museum scans); neither needs an
account, and only the search words are sent. Check the licence shown before sharing a build of a Smithsonian model.
`import_model` takes one of those results, a file on this computer, or a direct https link to a file:

- `.glb`, `.gltf`, `.obj`, `.stl`, `.ply`, `.off`, `.3mf`, or a `.zip` holding one, work as they are.
- `.blend`, `.fbx`, `.dae`, `.usd`, `.abc` and `.x3d` are converted by Blender, which must be installed (or set
  `AMULET_MCP_BLENDER` to `blender.exe`). Scripts inside a file are not run. Materials made only of Blender nodes lose
  their colour; image textures and plain colours come across.

Models from sites that need a login, such as Sketchfab, can be downloaded by hand and imported as a file.
Downloads are kept in `models/` (or `AMULET_MCP_MODELS`) and can be deleted at any time.

## Pictures

Textures and models are read from the newest Java client in `.minecraft/versions` (or `AMULET_MCP_JAR`).
Without one, blocks are plain coloured cubes. Mobs are not drawn; chests, banners and signs are simplified and show no text or patterns.
`camera_view` takes 5 to 15 seconds, more with a larger `distance` or picture.

## Terrain and colours

Terrain tools leave buildings, trees, water and named objects alone. They tell ground from buildings by its blocks,
so a hut made only of dirt or plain stone counts as ground; name it with `define_object` to protect it.

Colours are measured from the textures, so `block_spectrum` needs a Java client. Blocks newer than it are left out.

## Skill

`.agents/skills/amulet-worlds` teaches an assistant to use these tools well: building style, map design, command blocks
and functions. It follows the open [Agent Skills](https://agentskills.io) format, so it is not tied to one assistant.

- **In this folder** it is found by tools that read `.agents/skills`, such as Codex, Cursor and Gemini CLI. Claude Code finds it
  through a short pointer in `.claude/skills`.
- **In every project:** copy the `amulet-worlds` folder from `.agents/skills` to your assistant's personal skills folder,
  such as `~/.agents/skills/` or `~/.claude/skills/`. It needs nothing else from this repository except the running server.

## Hints

`hints/` holds short notes that agents leave for later agents after solving a tricky building or game-logic problem.
They are about making worlds, not about changing this server. See `hints/README.md`.

## Command scripts

`build_commands` turns a short script into rows of command blocks, with the scoreboards, tags and timers it needs:

    number wave = 0
    when powered at 0 64 5:
        wave += 1
        title "Wave {wave}"
        wait 3 seconds
        repeat i from 1 to 4:
            summon husk $(i*3) 64 20

The tool's description lists the language. `examples/` has a complete game as script and as world (`wave arena`), and a parkour demo.

## Limits

- On Java, always-active repeating command blocks start by themselves only when made with `build_commands`.
- Fences, panes, bars, walls and stair corners are joined after every edit. Older builds can be joined with `connect_blocks`.
- `check_walkable` also lists sealed roof spaces, which is usually fine.
- `run_steps` does not mirror entities. A mirrored part becomes plain blocks, without settings to edit.
- A covered container's contents are not remembered when an object is placed on top of it.

- Block names are checked against the world's version. Item and custom block names are not; unknown mobs give a warning.
- Undo does not cover player or world-setting edits.
- New Java worlds can be made up to 1.21.9; newer games upgrade them when opened.
- Java `.nbt` structure files are not supported.
- Editing ungenerated land in a normal-terrain world is refused unless `create_chunks=true`.

## Layout

    amulet_mcp/
      server.py          MCP tool definitions (entry point)
      core/              worlds, engine, objects, joins, paint, items, mobs, weather
      geometry/          shapes, solids, walking, parts, builds
      pictures/          textures, renders, camera views, colour matching
      features/          terrain, furnish, decor, openings, steps, models, script (the command language), commands
        blender_export.py  script Blender runs to convert 3D files
    tests/               pytest suite (run from this folder)
    .agents/skills/      the skill; .claude/skills only points to it
    hints/               notes between agents on tricky builds
    backups/, objects/, models/   created at runtime; your worlds and downloads, not code

## Setup from scratch (Windows, Python 3.13)

    python -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
    .venv\Scripts\python -m pytest

`amulet-leveldb` has no ready-made build for this Python, so it needs the Visual Studio 2022 C++
Build Tools. Then copy `.mcp.example.json` to `.mcp.json` and put this folder's path in it (two places,
with `\\` between folders). Update it if the folder moves.

## Licence

The code in this repository is under the [MIT licence](LICENSE). That covers this project only, not Amulet.

### Amulet's licence

This project does not contain Amulet. It uses the Amulet Team's Python libraries, which `pip` downloads separately and
which have their own terms. Nothing in this repository gives you a right to use them.

- `amulet-core` 1.9.54 and `PyMCTranslate` 1.2.54: "A licence must be purchased to use this software."
  See <https://www.amuletmc.com/>.
- `amulet-nbt` and `amulet-leveldb`: Amulet Team License 1.0.0, which allows noncommercial use and forbids competing products.

This project is not made or endorsed by the Amulet Team, Mojang or Microsoft.
