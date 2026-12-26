# Command blocks and game logic

## Choose the right form

| Need | Use |
|---|---|
| Game logic of any kind: timers, buttons, zones, scores, waves | `build_commands`, a script that becomes command blocks |
| One or two hand-made blocks, or changing existing ones | `set_blocks` and `set_nbt` |
| Logic the user wants as files, or too large to be blocks (over about 500) | A function pack |

## Scripts: `build_commands`

    build_commands(id='gate', at=[20, 60, 0], script="""
    when powered at 5 64 3:
        fill 8 64 0 10 67 0 air
        message "The gate is open for 5 seconds."
        wait 5 seconds
        fill 8 64 0 10 67 0 iron_bars
    """)

`wait` must stand directly under `when`, `every` or `to`, not inside an `if`; put the `if` around the steps before and after it instead.
The tool's own description lists the whole language, and `assets/wave-arena.txt` in this skill is a complete game. How to use it well:

- **Write the script to a plan of states.** A `number` such as `playing` for the game, a tag or `score` for each player. Say what starts, ends and resets each.
- **`when X:` fires once** each time X becomes true; `every tick: if X:` fires 20 times a second. Most messages, rewards and spawns belong under `when`.
- **`preview=true` first** for anything long: it shows every command. Errors name the line.
- **Changing it later:** `list_objects` with the id returns the script. Edit it and call `build_commands` again with the same id; the old rows go away.
  The numbers then start from their first values again, players' scores stay. Changes made by hand in the game to those blocks are lost, so ask first.
- **Buttons:** `when powered at` places one command block. Put a button, plate or lever on it or on a solid block touching it.
- **Place** the machine where players cannot reach it, near the spawn, since it first starts when a player has been near. After that it keeps its own area loaded.
- **Regions** compare coordinates only, so a player at the same place in the nether counts too.
- Waiting for one player is not possible in a script (`wait` serves the whole world). Use a score that counts down under `every tick: for players:`.

## Placing blocks by hand

Three kinds: `command_block` (impulse), `chain_command_block`, `repeating_command_block`. Use the `java:` form in either edition:

    set_blocks([{x:10,y:64,z:5, block:'java:command_block[facing=east]'},
                {x:11,y:64,z:5, block:'java:chain_command_block[facing=east]'},
                {x:12,y:64,z:5, block:'java:chain_command_block[facing=east,conditional=true]'}])

Each block runs the one its arrow (`facing`) points at. Conditional ones run only if the block behind succeeded; Bedrock keeps
these as `conditional_bit` and `facing_direction`. Then fill in each block with `set_nbt`, target `block:x,y,z`:

| Path | Value | When |
|---|---|---|
| `Command` | `'"say Hello"'` | always. It is a quoted string; write inner quotes as `\"` |
| `auto` | `1b` | every chain block. Leave `0b` for needs redstone |
| `LPRedstoneMode` | `1b` | Bedrock, blocks that need redstone |
| `LPCommandMode` | `1` repeating, `2` chain | Bedrock |
| `TickDelay` | `20` | Bedrock: wait in ticks (20 = 1 second) |
| `CustomName` | `'"Open gate"'` | Bedrock hover note; helps the user find it later |

The Bedrock `LP...` values are what the game itself saves for such blocks. Read one back with `get_nbt` after `save_world`.
Always-active repeating blocks start by themselves on Bedrock when the world loads (seen in the game). On Java they do **not** when
placed this way: the chunk must list them as due, which only `build_commands` does. Copies made with `copy_region` have the same problem on Java.

`run_steps` cannot call `set_nbt`, so send these calls together in one message. Then add the trigger: a button or pressure plate against
the block or against a solid block touching it. Hide the machinery under the floor and keep one block of air or solid between separate chains,
as power leaks to neighbours.

## Function packs

Write `.mcfunction` files (one command per line, no leading `/`, `#` for comments) in a temporary folder, then run the script from this skill's folder:

    python scripts/make_function_pack.py "<world folder>" <name> "<folder with .mcfunction files>" --tick main

It detects the edition, puts the pack inside the world so it travels with exports, and lists it for the game. `--tick` functions run 20 times a
second; `--load` (Java only) runs once when the world loads. Run it again after changing files. The world folder is in
`list_worlds`. Open the world with `editable=true` first, for the backup, and never run it while the world is open in the game.

Call a function with `function <name>/main` on Bedrock and `function <name>:main` on Java.

**Always use fixed coordinates in functions.** A tick function does not run at a player or block, so `~ ~ ~` and `r=5` without x, y, z measure
from the wrong place. For "at each player" write `execute as @a at @s run ...`.

### Skeleton of a map (Bedrock)

`main.mcfunction`, run every tick:

    execute as @a[tag=!run.joined] run function run/join
    execute as @a[x=-3,y=-54,z=5,dx=6,dy=2,dz=2,tag=!run.playing] run function run/start
    scoreboard players add @a[tag=run.playing] run.time 1
    execute as @a[tag=run.playing] at @s if entity @s[y=-70,dy=12] run function run/fall
    execute as @a[x=-3,y=-48,z=60,dx=6,dy=2,dz=6,tag=run.playing] run function run/finish

`join.mcfunction`, once per player:

    scoreboard objectives add run.time dummy
    gamemode adventure @s
    tp @s 0 -60 -6
    tag @s add run.joined

Tags hold a player's state, scoreboards hold numbers. Each trigger must exclude those already in the state it sets, or it fires
20 times a second. Adding an objective that exists only fails quietly. Set rules here too, e.g. `gamerule falldamage false`.

A box is a corner plus `dx,dy,dz`, one less than its size in blocks; a player counts if any part touches it.

## Edition differences

| | Bedrock | Java |
|---|---|---|
| Within 5 blocks | `@a[x=0,y=64,z=0,r=5]` | `@a[x=0,y=64,z=0,distance=..5]` |
| Nearest / limit | `c=1` | `limit=1,sort=nearest` |
| Gamemode | `m=adventure` | `gamemode=adventure` |
| Player holds an item | `hasitem={item=stick}` | `if items entity @s weapon.mainhand stick` (1.20.5+) |
| Effect | `effect @s speed 10 1 true` | `effect give @s speed 10 1 true` |
| Text with scores | `titleraw @s actionbar {"rawtext":[...]}` | `title @s actionbar [...]` |
| Read or change NBT | not possible | `data get`, `data merge` |
| Load a saved build | `structure load <name> x y z` | `place template <name> x y z` |
| Commands per function call | 10,000 | set by a game rule |

Java game rules changed names in 1.21.11 (`commandBlocksEnabled` -> `command_blocks_work`). Check names for the user's version when unsure;
a wrong name makes the whole Java function file fail to load.

## Making sure it runs

- Cheats must be on. `create_world` does this by default; for others see `commandsEnabled` (Bedrock) or `allowCommands` (Java) in level data.
- Command blocks: Bedrock rule `commandblocksenabled` must not be off. A Java *server* also has to allow them.
- Only loaded chunks run command blocks. For a machine far from players on Bedrock: `tickingarea add x1 y1 z1 x2 y2 z2 name` (at most 10
  areas); Java: `forceload add x z`. Function packs run regardless, but blocks and mobs they touch must be loaded.
- For quiet play: `commandblockoutput` and `sendcommandfeedback` false.
- Nothing here can test a command. Reread each for selectors, brackets and coordinates, then give the user a short list: what to press, what
  should happen, and where the block is. A failing block shows its error under "Previous Output".
