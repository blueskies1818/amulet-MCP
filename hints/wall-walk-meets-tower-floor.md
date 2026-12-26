# Castle wall-walks do not line up with the tower floors

**When:** curtain walls run into towers, and people should be able to walk from the wall top into the tower.

**What went wrong:** walls 11 high and tower floors every 6 blocks ended up two blocks apart. Every doorway then
needed steps cut by hand, and the rear towers were never joined to the walls at all.

**What worked:** choose the heights together before building anything. Pick the tower's floor spacing first, then make
the walkway level equal to one of its floors (floors every 6: a walkway 6 or 12 up). Then cut each doorway at that
level and run `check_walkable` from the courtyard to prove that all the towers can be reached.
