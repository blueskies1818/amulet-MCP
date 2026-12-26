# Buildings and landscapes

Unless the user asks for something simple, aim for grand, detailed and textured; "correct but plain" disappoints. Most dull builds
share the same faults: a box outline, one wall material, flat surfaces, empty rooms and bare ground around them.

## Order of work

1. **Site.** Shape the ground with `sculpt_terrain` before building. A plateau, river or slope gives a build its reason to be there.
2. **Outline.** One dominant mass, then two or three smaller ones at different heights. If the shadow would be a rectangle, change it.
3. **Palette.** 3 to 5 materials, each with one job: foot, wall, trim, roof, accent. The roof contrasts with the walls.
   Use a mix or gradient, darker at the bottom: `cobbled_deepslate > 70%stone_bricks, 30%andesite > stone_bricks`.
4. **Depth.** Break any wall longer than about 6 blocks with a buttress, recess, overhang or window. `add_openings` cuts rows of windows.
5. **Inside.** `furnish_room` per room, a different theme each. Link floors with the `stairs` part.
6. **Around it.** Path to the door, trees, plants, lamp posts, a well or stall. `weather_object` for age, `place_banner` for colour.
7. **Check.** `render_view` from two corners, once with `hide_roof` or a cut, and `camera_view` from eye height at the entrance.
   `check_walkable` from outside with each main room as a target, then `light_area`.

`camera_view` takes several seconds, so use `render_view` for quick checks.

## Scale

- Rooms: ceilings 4 to 5 high; great halls 8 or more. A 3 high ceiling feels cramped.
- Corridors 3 wide. Main doors 2 to 3 wide, 3 to 4 high.
- Towers: height at least 3 times the width. A keep needs roughly 25 x 25, plus as much again for the yard.
- Imported models: about 30 blocks for furniture, 60 or more for ships and animals. If one lies on its side, change `up`.

## Symmetry and repeats

    run_steps(variables={'x': 100, 'y': 64, 'z': 0}, mirror={'x': 100}, steps=[
      {'tool': 'create_object', 'for': {'i': 3},
       'args': {'id': 'tower_{i}', 'part': 'tower', 'at': ['=x + 12', '=y', '=z + i*20'], 'settings': {'height': '=20 + i*4'}}}])

Mirror a gate or facade, but give the back of a build something the front lacks. Full symmetry looks like a model.
