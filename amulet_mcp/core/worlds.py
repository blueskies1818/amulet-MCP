"""Finding, creating and backing up worlds on disk."""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import re
import shutil
import sys
import time
import zipfile
from pathlib import Path
from typing import Optional

import amulet
from amulet.level.formats.anvil_world import AnvilFormat
from amulet.level.formats.leveldb_world import LevelDBFormat
from amulet_nbt import (
    ByteTag,
    CompoundTag,
    FloatTag,
    IntArrayTag,
    IntTag,
    ListTag,
    LongTag,
    StringTag,
)
from leveldb import LevelDB

BACKUPS = Path(os.environ.get("AMULET_MCP_BACKUPS") or Path(__file__).parents[2] / "backups")
KEEP_SNAPSHOTS = int(os.environ.get("AMULET_MCP_SNAPSHOTS") or 3)
GAMEMODES = {"survival": 0, "creative": 1, "adventure": 2, "spectator": 3}
DIFFICULTIES = {"peaceful": 0, "easy": 1, "normal": 2, "hard": 3}
JAVA_NEW_LAYOUT = 4786  # 26.1 moved world data out of level.dat
CLASSIC_FLAT = ["bedrock", "dirt*2", "grass_block"]


def bedrock_dirs() -> list[Path]:
    roaming, local = os.environ.get("APPDATA", ""), os.environ.get("LOCALAPPDATA", "")
    tail = "games/com.mojang/minecraftWorlds"
    dirs = list(Path(roaming, "Minecraft Bedrock", "Users").glob(f"*/{tail}"))
    dirs.append(
        Path(local, "Packages/Microsoft.MinecraftUWP_8wekyb3d8bbwe/LocalState", tail)
    )
    return [d for d in dirs if d.is_dir()]


def java_dir() -> Path:
    return Path(os.environ.get("APPDATA", ""), ".minecraft", "saves")


def list_worlds() -> list[dict]:
    out = []
    for folder in [*bedrock_dirs(), java_dir()]:
        if not folder.is_dir():
            continue
        for path in folder.iterdir():
            if not (path / "level.dat").is_file():
                continue
            entry = {"path": str(path)}
            try:
                fmt = amulet.load_format(str(path))
                entry.update(
                    name=fmt.level_name,
                    platform=fmt.platform,
                    version=fmt.game_version_string,
                    last_played=time.strftime(
                        "%Y-%m-%d %H:%M", time.localtime(fmt.last_played)
                    ),
                )
            except Exception as e:
                entry.update(name=path.name, error=f"Unreadable: {e}")
            out.append(entry)
    return sorted(out, key=lambda w: w.get("last_played", ""), reverse=True)


def resolve(world: str) -> str:
    """Turn a folder path or a world name into a folder path."""
    if (Path(world) / "level.dat").is_file():
        return str(Path(world).resolve())
    matches = [w for w in list_worlds() if w["name"].lower() == world.strip().lower()]
    if len(matches) == 1:
        return matches[0]["path"]
    if matches:
        raise ValueError(
            f"{len(matches)} worlds are named '{world}'. Use a path: "
            + "; ".join(f"{m['path']} (played {m.get('last_played')})" for m in matches)
        )
    raise ValueError(f"No world found at or named '{world}'. Try list_worlds.")


# ---------------------------------------------------------------- backups


def _slug(path: str) -> str:
    return re.sub(r"[^\w.-]+", "_", Path(path).name)


def _copy_db(db, dest: Path) -> None:
    """Copy an open Bedrock database entry by entry; its files are locked while it is open."""
    out = LevelDB(str(dest), True)
    try:
        batch, size = {}, 0
        for key, value in db.iterate():
            batch[key] = value
            size += len(value)
            if size > 4_000_000:
                out.putBatch(batch)
                batch, size = {}, 0
        if batch:
            out.putBatch(batch)
    finally:
        out.close()


def make_backup(path: str, name: str, kind: str = "backup", db=None) -> Path:
    """Copy a world. "db" is its database when a Bedrock world is open here."""
    base = BACKUPS / _slug(path) / time.strftime("%Y%m%d-%H%M%S")
    dest, n = base, 1
    while dest.exists():
        n += 1
        dest = base.with_name(f"{base.name}-{n}")
    dest.mkdir(parents=True)
    try:
        skip = ["LOCK", "session.lock"] + (["db"] if db else [])
        shutil.copytree(path, dest / "world", ignore=shutil.ignore_patterns(*skip))
        if db:
            _copy_db(db, dest / "world" / "db")
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        raise
    from amulet_mcp.core.objects import file_for

    if file_for(path).is_file():
        shutil.copy2(file_for(path), dest / "objects.json")
    info = {"path": str(Path(path).resolve()), "name": name, "time": time.time(), "kind": kind}
    (dest / "backup.json").write_text(json.dumps(info), encoding="utf-8")
    return dest


def _snapshots(path: str) -> list[Path]:
    """This world's snapshots, oldest first. Backups are never included."""
    found = []
    for info_file in BACKUPS.glob("*/*/backup.json"):
        info = json.loads(info_file.read_text(encoding="utf-8"))
        if info.get("kind") == "snapshot" and info["path"] == str(Path(path).resolve()):
            found.append((info["time"], info_file.parent))
    return [folder for _, folder in sorted(found)]


def _delete_snapshots(folders: list[Path]) -> int:
    gone = 0
    for folder in folders:
        try:
            shutil.rmtree(folder)
            gone += 1
        except OSError:
            logging.warning("Could not delete the snapshot %s", folder)
    return gone


def make_snapshot(path: str, name: str, db=None) -> Optional[Path]:
    """Copy the world as just saved, keeping only the newest few."""
    if KEEP_SNAPSHOTS < 1:
        return None
    made = make_backup(path, name, "snapshot", db)
    _delete_snapshots(_snapshots(path)[:-KEEP_SNAPSHOTS])
    return made


def drop_snapshots(path: str) -> int:
    return _delete_snapshots(_snapshots(path))


def list_backups() -> list[dict]:
    out = []
    for info_file in BACKUPS.glob("*/*/backup.json"):
        info = json.loads(info_file.read_text(encoding="utf-8"))
        size = sum(f.stat().st_size for f in info_file.parent.rglob("*") if f.is_file())
        out.append(
            {
                "backup": str(info_file.parent),
                "kind": info.get("kind", "backup"),
                "world_name": info["name"],
                "world_path": info["path"],
                "made": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(info["time"])),
                "size_mb": round(size / 1e6, 1),
                "_t": info["time"],
            }
        )
    out.sort(key=lambda b: b.pop("_t"), reverse=True)
    return out


def restore_backup(backup: str) -> dict:
    src = Path(backup).resolve()
    if BACKUPS.resolve() not in src.parents or not (src / "backup.json").is_file():
        raise ValueError("Not a backup made by this server. See list_backups.")
    info = json.loads((src / "backup.json").read_text(encoding="utf-8"))
    target = Path(info["path"])
    safety = None
    if target.exists():
        check_not_in_use(str(target))
        safety = make_backup(str(target), info["name"])
        # Renaming first means a half-failed delete never leaves a mixed world.
        old = target.with_name(f"{target.name}.replaced-{int(time.time())}")
        target.rename(old)
        shutil.copytree(src / "world", target)
        shutil.rmtree(old)
    else:
        shutil.copytree(src / "world", target)
    from amulet_mcp.core.objects import file_for

    # The named objects must match the restored blocks.
    file_for(str(target)).unlink(missing_ok=True)
    if (src / "objects.json").is_file():
        file_for(str(target)).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src / "objects.json", file_for(str(target)))
    return {"restored": str(target), "previous_state_backed_up_to": safety and str(safety)}


def check_not_in_use(path: str) -> None:
    """Fail fast if the game (or another editor) has the world open.

    Asking Windows for unshared access fails exactly when someone else holds the file.
    """
    if sys.platform != "win32":
        return
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]  # fmt: skip
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, open_existing, sharing_violation = 0x80000000, 3, 32
    for lock in (Path(path, "db", "CURRENT"), Path(path, "session.lock")):
        if not lock.is_file():
            continue
        handle = k32.CreateFileW(str(lock), generic_read, 0, None, open_existing, 0, None)
        if handle != wintypes.HANDLE(-1).value:
            k32.CloseHandle(handle)
        elif ctypes.get_last_error() == sharing_violation:
            raise RuntimeError(
                "This world is open in Minecraft or another editor. "
                "Leave the world there first, then try again."
            )


def export_mcworld(path: str, dest: str, overwrite: bool) -> str:
    out = Path(dest)
    if out.suffix not in (".mcworld", ".zip"):
        raise ValueError("The destination must end in .mcworld (Bedrock) or .zip (Java).")
    if out.exists() and not overwrite:
        raise ValueError(f"{out} already exists. Pass overwrite=true to replace it.")
    out.parent.mkdir(parents=True, exist_ok=True)
    root = Path(path)
    prefix = Path() if out.suffix == ".mcworld" else Path(root.name)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in root.rglob("*"):
            if f.is_file() and f.name not in ("LOCK", "session.lock"):
                z.write(f, prefix / f.relative_to(root))
    return str(out)


# ---------------------------------------------------------------- creation


def parse_layers(layers: list[str]) -> list[tuple[str, int]]:
    """['bedrock', 'dirt*2'] -> [('minecraft:bedrock', 1), ('minecraft:dirt', 2)]"""
    out = []
    for layer in layers:
        name, _, count = layer.partition("*")
        name = name.strip()
        out.append((name if ":" in name else f"minecraft:{name}", int(count or 1)))
        if out[-1][1] < 1:
            raise ValueError(f"Bad layer '{layer}'. Use 'block' or 'block*count'.")
    return out


def flat_layers(wrapper) -> Optional[list[tuple[str, int]]]:
    """The superflat layers of a world from the bottom up, or None if not superflat."""
    root = wrapper.root_tag.compound
    try:
        if wrapper.platform == "bedrock":
            if root["Generator"].py_int != 2:
                return None
            data = json.loads(root["FlatWorldLayers"].py_str)
            renamed = {"minecraft:grass": "minecraft:grass_block"}  # since 1.20.70
            names = [renamed.get(b["block_name"], b["block_name"]) for b in data["block_layers"]]
            return list(zip(names, (b["count"] for b in data["block_layers"])))
        dims = root["Data"]["WorldGenSettings"]["dimensions"]
        gen = dims["minecraft:overworld"]["generator"]
        if gen["type"].py_str != "minecraft:flat":
            return None
        return [(x["block"].py_str, x["height"].py_int) for x in gen["settings"]["layers"]]
    except (KeyError, ValueError, TypeError, AttributeError):
        return None


def _choice(value: str, options: dict[str, int], what: str) -> int:
    if value not in options:
        raise ValueError(f"{what} must be one of: {', '.join(options)}.")
    return options[value]


def create_world(
    name: str,
    platform: str,
    version: Optional[list[int]],
    generator: str,
    layers: Optional[list[str]],
    gamemode: str,
    difficulty: str,
    seed: Optional[int],
    spawn: tuple[int, int, int],
    cheats: bool,
    folder: Optional[str],
) -> str:
    mode = _choice(gamemode, GAMEMODES, "gamemode")
    diff = _choice(difficulty, DIFFICULTIES, "difficulty")
    if platform not in ("bedrock", "java"):
        raise ValueError("platform must be 'bedrock' or 'java'.")
    if generator not in ("void", "flat", "default"):
        raise ValueError("generator must be 'void', 'flat' or 'default'.")
    seed = random.getrandbits(63) if seed is None else int(seed)
    flat = (
        [("minecraft:air", 1)]
        if generator == "void"
        else parse_layers(layers or CLASSIC_FLAT)
        if generator == "flat"
        else None
    )

    if folder:
        parent = Path(folder)
    elif platform == "java":
        parent = java_dir()
    else:
        # Worlds belong to a signed-in user; "Shared" is only the fallback.
        dirs = sorted(bedrock_dirs(), key=lambda d: "Shared" in d.parts)
        users = [d for d in dirs if "Shared" not in d.parts and "Users" in d.parts]
        if len(users) > 1:
            raise ValueError(
                "Several Minecraft accounts found; pass folder as one of: "
                + "; ".join(map(str, users))
            )
        if not dirs:
            raise ValueError("Minecraft Bedrock's worlds folder was not found; pass folder.")
        parent = dirs[0]

    if platform == "bedrock" and not folder:
        # Match the random folder names the game uses.
        leaf = base64.urlsafe_b64encode(os.urandom(8)).decode()
    else:
        leaf = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "world"
    path = parent / leaf
    if path.exists():
        raise ValueError(f"{path} already exists. Choose another name or folder.")
    parent.mkdir(parents=True, exist_ok=True)

    wrapper = (LevelDBFormat if platform == "bedrock" else AnvilFormat)(str(path))
    want = tuple(version) if version else ((1, 21, 130) if platform == "bedrock" else (1, 21, 8))
    if platform == "java" and want >= (26, 1):
        raise ValueError(
            "Java 26.1+ keeps world generation settings in a new layout this tool cannot "
            "write. Create the world as 1.21.8; newer versions upgrade it when opened."
        )
    if want < ((1, 16) if platform == "java" else (1, 18)):
        raise ValueError("World creation supports Java 1.16+ and Bedrock 1.18+.")
    x, y, z = spawn
    try:
        wrapper.create_and_open(platform, want)
        if platform == "bedrock":
            _bedrock_settings(wrapper, flat, mode, diff, seed, (x, y, z), cheats)
        else:
            _java_settings(wrapper, flat, mode, diff, seed, (x, y, z), cheats)
        wrapper.level_name = name
        wrapper.save()
    except Exception:
        if wrapper.is_open:
            wrapper.close()
        shutil.rmtree(path, ignore_errors=True)
        raise
    wrapper.close()
    return str(path)


def _bedrock_settings(wrapper, flat, mode, diff, seed, spawn, cheats) -> None:
    root = wrapper.root_tag.compound
    root["Generator"] = IntTag(1 if flat is None else 2)
    if flat is not None:
        root["FlatWorldLayers"] = StringTag(
            json.dumps(
                {
                    "biome_id": 1,
                    "block_layers": [{"block_name": n, "count": c} for n, c in flat],
                    "encoding_version": 6,
                    "world_version": "version.post_1_18",
                },
                separators=(",", ":"),
            )
        )
    root["RandomSeed"] = LongTag(seed)
    root["GameType"] = IntTag(mode)
    root["Difficulty"] = IntTag(diff)
    root["SpawnX"], root["SpawnY"], root["SpawnZ"] = map(IntTag, spawn)
    root["Time"] = LongTag(1000)
    for key in ("commandsEnabled", "cheatsEnabled"):
        root[key] = ByteTag(int(cheats))
    root["showcoordinates"] = ByteTag(1)
    root["MultiplayerGame"] = root["LANBroadcast"] = ByteTag(1)
    root["spawnMobs"] = root["domobspawning"] = ByteTag(1)


def _java_settings(wrapper, flat, mode, diff, seed, spawn, cheats) -> None:
    data = wrapper.root_tag.compound["Data"]
    version = wrapper.version
    S = StringTag

    def noise(settings: str, biomes: CompoundTag) -> CompoundTag:
        return CompoundTag(
            {
                "type": S("minecraft:noise"),
                "settings": S(settings),
                "seed": LongTag(seed),
                "biome_source": biomes,
            }
        )

    def preset(value: str) -> CompoundTag:
        return CompoundTag(
            {
                "type": S("minecraft:multi_noise"),
                "preset": S(value),
                "seed": LongTag(seed),
            }
        )

    if flat is None:
        if version < 2860:
            raise ValueError("Java 'default' terrain creation needs version 1.18+.")
        overworld = noise("minecraft:overworld", preset("minecraft:overworld"))
    else:
        void = flat == [("minecraft:air", 1)]
        overworld = CompoundTag(
            {
                "type": S("minecraft:flat"),
                "settings": CompoundTag(
                    {
                        "biome": S("minecraft:the_void" if void else "minecraft:plains"),
                        "features": ByteTag(0),
                        "lakes": ByteTag(0),
                        "layers": ListTag(
                            [
                                CompoundTag({"block": S(n), "height": IntTag(c)})
                                for n, c in flat
                            ]
                        ),
                        # `structures` until 1.18.1, `structure_overrides` after
                        "structures": CompoundTag({"structures": CompoundTag()}),
                        "structure_overrides": ListTag([]),
                    }
                ),
            }
        )
    end = CompoundTag({"type": S("minecraft:the_end"), "seed": LongTag(seed)})
    gens = {
        "overworld": overworld,
        "the_nether": noise("minecraft:nether", preset("minecraft:nether")),
        "the_end": noise("minecraft:end", end),
    }
    data["WorldGenSettings"] = CompoundTag(
        {
            "seed": LongTag(seed),
            "generate_features": ByteTag(int(flat is None)),
            "bonus_chest": ByteTag(0),
            "dimensions": CompoundTag(
                {
                    f"minecraft:{k}": CompoundTag(
                        {"type": S(f"minecraft:{k}"), "generator": g}
                    )
                    for k, g in gens.items()
                }
            ),
        }
    )
    data["GameType"] = IntTag(mode)
    data["Difficulty"] = ByteTag(diff)
    data["allowCommands"] = ByteTag(int(cheats))
    data["hardcore"] = ByteTag(0)
    data["initialized"] = ByteTag(1)
    data["Time"] = data["DayTime"] = LongTag(1000)
    data["SpawnX"], data["SpawnY"], data["SpawnZ"] = map(IntTag, spawn)
    data["SpawnAngle"] = FloatTag(0)
    if version > 4440:  # 1.21.9 replaced SpawnX/Y/Z
        data["spawn"] = CompoundTag(
            {
                "dimension": S("minecraft:overworld"),
                "pos": IntArrayTag(spawn),
                "yaw": FloatTag(0),
                "pitch": FloatTag(0),
            }
        )
    number = wrapper.translation_manager.get_version("java", version).version_number
    data["Version"] = CompoundTag(
        {
            "Id": IntTag(version),
            "Name": S(".".join(map(str, number))),
            "Series": S("main"),
            "Snapshot": ByteTag(0),
        }
    )
