# A finished build is gone and only the backup from before it exists

**When:** the world was deleted or overwritten after the build, and the session that built it still has its history.

**What went wrong:** the automatic backup is made before editing, so it holds the empty world, not the build.

**What worked:** copy that backup to a new folder and run the same building calls again on the copy, in order, with the
same settings. Random parts come out the same when the calls carry the same seed. Leave out calls that failed or were
undone. Afterwards compare the named objects with the old record if there is one.

**Better:** when a build is finished, use `export_world` before closing.
