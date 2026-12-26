# Designing maps people play

A map is a sequence of decisions for the player. Settle those before placing blocks: rebuilding a room is cheap, rebuilding a route is not.

## 1. Write the plan first

Show the user a short plan and fill gaps with sensible choices. Ask only about what changes the build: edition, players, solo, co-op or versus.

- **Goal** in one sentence, and how the map knows it is reached.
- **Route:** areas in order. For each: what is new here, how one fails, where one restarts.
- **Coordinates:** a table with every area's box, spawn, checkpoint and trigger. The logic is written from it.
- **Rules:** gamemode, PvP, mob spawning, day cycle, keep inventory.

Teach one idea in a safe place, use it for real, then combine it with the previous one. Alternate tension and rest.

## 2. Build in passes

1. **World:** `create_world` with `void` for floating courses and arenas, `flat` for towns, `default` for landscapes (the game must generate that
   land first). For an existing world, pick an empty spot.
2. **Blockout:** plain shapes only, at full scale, one named object per area.
3. **Route test:** `check_walkable` with every goal as a target. It knows steps, ladders and drops of up to 3 but does not judge jumps:
   work those out from the numbers below.
4. **Logic:** `references/command-blocks.md`. Do this before decorating, as it moves walls.
5. **Detail:** `references/building.md`, one look per area so players know where they are.
6. **Guide the eye:** light, path and a tall landmark at the goal. `camera_view` from each spawn at eye height (feet + 1.6)
   shows whether the way on is visible. Use signs only for what the space cannot say.
7. **Close the edges:** `barrier` walls and ceilings, or drops that send players back. Look for ways to climb out.
8. **Settings:** `set_world_settings` for spawn, gamemode, difficulty and time. Adventure mode stops players breaking the map but still lets
   them use buttons, levers and chests. Move the player with `set_player`: someone who has played the world before does not return to its spawn.
9. **Save, close, `export_world`** to `.mcworld` or `.zip`. Command blocks and the function pack go along.

## Numbers

| Thing | Value |
|---|---|
| Longest running jump, level | 4 blocks of air (hard); 3 comfortable; 2 easy |
| Running jump going 1 up | 3 blocks of air (hard); 2 comfortable |
| Highest step by jumping | 1 block (slabs and carpets count: 1.25 is the limit) |
| Fall without damage | 3 blocks; about 23 kills an unprotected player |
| Checkpoints | every 30 to 60 seconds of play |
| Duel arena | 20 to 30 across; add about 8 per extra player pair |
| Corridors in combat | 4 or more wide, so mobs do not block them |
| Mob spawning | light level 0; `light_area` with `least=1` prevents it |

## By type

- **Parkour:** wide first jumps, 3 x 3 pads at checkpoints, a visible goal. Send players back below a y level instead of killing them.
- **Adventure:** loot in chests with `set_container`, story on signs or lectern books, gates that open on a trigger.
- **Arena:** two or more ways out of every spot, cover that breaks long sight lines, spawns out of sight of each other. Test symmetry with `mirror`.
- **Lobby:** every choice visible from the spawn, one button per choice, no way to fall out.
- **Escape room:** each puzzle gives exactly one thing the next needs. Write the chain down and check it for loops and dead ends.
- **Mob waves:** spawn with commands during play, not `spawn_entity`; mobs in the save file are there before the player arrives.

## Before handing over

Give the user a playtest list, because these cannot be tested from here: start the game, reach the goal, fail once in each area, leave and
rejoin halfway, try with two players if it is multiplayer, and reset and play again.
