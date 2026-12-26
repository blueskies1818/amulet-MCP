"""Put a folder of .mcfunction files into a Minecraft world, Bedrock or Java, so the game loads them with it.

python make_function_pack.py WORLD NAME SOURCE [--tick main ...] [--load setup ...]
Needs only the standard library. Close the world in the game first.
"""

import argparse
import gzip
import json
import re
import shutil
import sys
import uuid
from pathlib import Path

MARK = "Made by make_function_pack.py"
# Java data version -> data pack format.
FORMATS = [(3465, 15), (3578, 18), (3953, 48), (4189, 61), (4325, 71), (4435, 80), (4438, 81), (4903, 107)]


def read_functions(source: Path) -> dict:
    out = {}
    for f in sorted(source.rglob("*.mcfunction")):
        rel = f.relative_to(source).with_suffix("").as_posix()
        if not re.fullmatch(r"[a-z0-9_/]+", rel):
            sys.exit(f"{rel}: use only small letters, digits and _ in names.")
        lines = f.read_text("utf-8-sig").splitlines()
        out[rel] = "\n".join(re.sub(r"^\s*/", "", line).strip() for line in lines) + "\n"
    if not out:
        sys.exit(f"No .mcfunction files in {source}.")
    return out


def check_calls(functions: dict, name: str, sep: str, wanted: list) -> None:
    """A call to a missing function fails silently in the game, so catch it here."""
    missing = [f for f in wanted if f not in functions]
    for where, text in functions.items():
        for line in text.splitlines():
            if line.startswith("#"):
                continue
            for call in re.findall(rf"\bfunction {name}[:/]([a-z0-9_/]+)", line):
                if call not in functions:
                    missing.append(f"{call} (called in {where})")
            if re.search(rf"\bfunction {name}{'/' if sep == ':' else ':'}", line):
                sys.exit(f"{where}: in this edition write 'function {name}{sep}...'.")
    if missing:
        sys.exit(f"No such function: {', '.join(missing)}. There are: {', '.join(functions)}.")


def write(path: Path, content) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content, indent=2), "utf-8")


def clear_own(pack: Path, info: Path, parts: list) -> None:
    if pack.exists():
        if not info.exists() or MARK not in info.read_text("utf-8-sig"):
            sys.exit(f"{pack} exists and was not made by this script. Choose another name.")
        for part in parts:
            shutil.rmtree(pack / part, ignore_errors=True)


def bedrock(world: Path, name: str, functions: dict, tick: list) -> Path:
    pack = world / "behavior_packs" / name
    info = pack / "manifest.json"
    clear_own(pack, info, ["functions"])
    if info.exists():
        manifest = json.loads(info.read_text("utf-8"))
        manifest["header"]["version"][2] += 1
    else:
        manifest = {
            "format_version": 2,
            "header": {"name": name, "description": MARK, "uuid": str(uuid.uuid4()), "version": [1, 0, 0], "min_engine_version": [1, 21, 0]},
            "modules": [{"type": "data", "uuid": str(uuid.uuid4()), "version": [1, 0, 0]}],
        }
    header = manifest["header"]
    manifest["modules"][0]["version"] = header["version"]
    listed = world / "world_behavior_packs.json"
    text = listed.read_text("utf-8-sig").strip() if listed.exists() else ""
    packs = [p for p in (json.loads(text) if text else []) if p["pack_id"] != header["uuid"]]
    for rel, body in functions.items():
        write(pack / "functions" / name / f"{rel}.mcfunction", body)
    if tick:
        write(pack / "functions" / "tick.json", {"values": [f"{name}/{t}" for t in tick]})
    write(info, manifest)
    write(listed, [*packs, {"pack_id": header["uuid"], "version": header["version"]}])
    return pack


def java(world: Path, name: str, functions: dict, tick: list, load: list) -> Path:
    data = gzip.decompress((world / "level.dat").read_bytes())
    at = data.find(b"\x03\x00\x0bDataVersion")
    version = int.from_bytes(data[at + 14 : at + 18], "big") if at >= 0 else FORMATS[-1][0]
    number = max([f for v, f in FORMATS if v <= version], default=FORMATS[0][1])
    pack = world / "datapacks" / name
    info = pack / "pack.mcmeta"
    clear_own(pack, info, ["data"])
    # The open upper end keeps the pack valid when a newer game upgrades the world.
    about = {"description": MARK, "pack_format": number, "min_format": number, "max_format": 9999}
    if number <= 81:  # needed by games up to 1.21.8, refused in packs only for newer ones
        about["supported_formats"] = [number, 9999]
    write(info, {"pack": about})
    for folder in ("function", "functions"):  # renamed in 1.21; each version ignores the other
        for rel, body in functions.items():
            write(pack / "data" / name / folder / f"{rel}.mcfunction", body)
        for tag, names in (("tick", tick), ("load", load)):
            if names:
                write(pack / "data/minecraft/tags" / folder / f"{tag}.json", {"values": [f"{name}:{n}" for n in names]})
    return pack


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("world", type=Path)
    p.add_argument("name")
    p.add_argument("source", type=Path)
    p.add_argument("--tick", nargs="*", default=[], help="functions to run every tick")
    p.add_argument("--load", nargs="*", default=[], help="functions to run when the world loads (Java)")
    a = p.parse_args()
    if not re.fullmatch(r"[a-z0-9_]+", a.name):
        sys.exit("The name may only have small letters, digits and _.")
    if not (a.world / "level.dat").is_file():
        sys.exit(f"{a.world} is not a world folder.")
    is_bedrock = (a.world / "db").is_dir()
    if is_bedrock and a.load:
        sys.exit("--load is for Java. On Bedrock, set things up when a player joins for the first time.")
    functions = read_functions(a.source)
    check_calls(functions, a.name, "/" if is_bedrock else ":", [*a.tick, *a.load])
    pack = bedrock(a.world, a.name, functions, a.tick) if is_bedrock else java(a.world, a.name, functions, a.tick, a.load)
    print(f"{'Bedrock' if is_bedrock else 'Java'} pack with {len(functions)} functions: {pack}")


if __name__ == "__main__":
    main()
