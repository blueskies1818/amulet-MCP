"""Runs inside Blender: turn a scene file into one GLB. Arguments after --: source, target."""

import sys

import bpy

source, target = sys.argv[sys.argv.index("--") + 1 :][:2]
kind = source.lower().rpartition(".")[2]
if kind == "blend":
    bpy.ops.wm.open_mainfile(filepath=source, load_ui=False, use_scripts=False)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    calls = {
        "fbx": ("import_scene.fbx", "wm.fbx_import"), "dae": ("wm.collada_import",), "abc": ("wm.alembic_import",),
        "usd": ("wm.usd_import",), "usda": ("wm.usd_import",), "usdc": ("wm.usd_import",), "usdz": ("wm.usd_import",),
        "obj": ("wm.obj_import",), "x3d": ("import_scene.x3d",),
    }  # fmt: skip
    for name in calls[kind]:
        group, call = name.split(".")
        if call in dir(getattr(bpy.ops, group)):
            getattr(getattr(bpy.ops, group), call)(filepath=source)
            break
    else:
        sys.exit(f"This version of Blender cannot read .{kind} files.")
bpy.ops.export_scene.gltf(filepath=target, export_format="GLB", export_apply=True, export_animations=False, export_yup=True, use_renderable=True)
