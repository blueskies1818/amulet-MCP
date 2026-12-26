---
name: amulet-worlds
description: Build, edit and design Minecraft worlds with the amulet MCP server (Bedrock and Java). Use whenever the user wants anything made or changed in a Minecraft world - a castle, house, town, terrain, statue or interior, a playable map (parkour, adventure, arena, minigame, lobby, escape room), command blocks, functions, scoreboards or game rules, importing a 3D model or structure, or fixing and restyling something already built - even if they never say "amulet" or "MCP". Also use before calling any tool of the amulet server.
license: MIT
compatibility: Needs the Amulet MCP server connected. The function-pack script also needs Python 3.
---

# Building Minecraft worlds with the amulet server

The server edits saved worlds while the game is **not** in them. You cannot run the game, so what you
have is pictures, text maps and `check_walkable`. Use them, and be plain about what only a playtest can show.

Read the reference that fits before starting:

| Job | Read |
|---|---|
| A building, town, interior or landscape | `references/building.md` |
| Something to *play*: parkour, adventure, arena, lobby, minigame | `references/map-design.md` |
| Command blocks, timers, scoreboards, triggers, any game logic | `references/command-blocks.md` |

If the amulet tools are missing, or lack `build_commands`, the server is not connected or is running old code:
ask the user to check that the Amulet MCP server is set up in their client (its README says how) and to restart the client.
Some clients show the tools with a prefix, such as `mcp__amulet__open_world` for `open_world`.

## Every job

0. If you can read files, look through the server's `hints/` folder (its own instructions give the path) and read any
   whose name matches the job. They are short notes from agents who got stuck on something similar.
1. `list_worlds`, then `open_world` with `editable=true`. This makes a full backup. A world open in the game is refused:
   ask the user to leave it. If it is not clear which world they mean, ask; do not build in a survival world on a guess.
2. Look first: `world_info` for edition and version, then `surface_map` and `render_view` where you will build.
   Heights differ (superflat ground is near y=-61, normal ground near y=64), and people build in unexpected places.
3. Edit. Check with `render_view` after each stage rather than once at the end, since mistakes are cheap early on.
4. `save_world` after each finished stage. Nothing reaches the disk before this, and each save keeps a snapshot to go back to.
   `close_world` when finished, or the user cannot open the world. That deletes the snapshots, so use `export_world` if the
   user wants a copy of the finished build.
5. Report coordinates to go to, what was made, and what has not been tried in the game.
6. If a building or logic problem took several tries, leave a hint for the next agent, as the README in `hints/` describes.

`undo` covers blocks, containers and entities, not players or world settings. `restore_backup` covers everything:
`close_world` with `keep_snapshots=true`, pick from `list_backups`, restore, open again.

## Picking a tool

- **Named parts first.** `create_object` makes towers, keeps, gatehouses, curtain walls, halls, stairs, bridges and
  more (`list_parts` shows settings). They can be edited, moved and restyled later; loose blocks cannot.
- **Repeats, spacing, symmetry:** one `run_steps` call instead of dozens. It is one undo step, and nothing changes if a step fails.
  It cannot call `build_commands`, `set_nbt`, player or world-setting tools.
- **Custom shapes:** `build_layers` for detail, `fill_region` for bulk. `define_object` afterwards, so they get a name too.
- **Real things** (animals, statues, vehicles, props): `find_models`, then `import_model`. Mention the licence for Smithsonian models.
- **A look from a picture:** `picture_palette`. **From colours:** `block_spectrum`.
- **Game logic:** `build_commands` turns a short script into command blocks.
- **Ground:** `sculpt_terrain` -> `draw_path` -> `plant_trees` -> `paint_ground` -> `scatter_plants`.

## Things that go wrong

- **Block names differ by edition.** Prefix a Java-style name with `java:` and it works in both:
  `java:lantern[hanging=true]`, `java:chain_command_block[facing=east]`. Otherwise check with `block_info`.
- **Item and entity ids are not checked.** A typo is saved without an error and is simply missing in the game.
- **y is the block, not the feet.** Someone standing on a block at y=64 has feet at y=65. `furnish_room` wants the air just above the floor.
- **Empty chunks** are refused unless `create_chunks=true`. In normal terrain that leaves a hole in the landscape, so ask the user
  to walk there once instead. In void and flat worlds it is fine.
- **Entities, sign text and banner patterns do not show in pictures.** Check them with `list_entities` and `get_nbt`.
- **Java repeating command blocks** placed with `set_blocks` never start. Use `build_commands`; see `references/command-blocks.md`.
