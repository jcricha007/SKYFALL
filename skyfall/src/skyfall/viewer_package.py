"""Inventory the user-built Development game. No game assets are shipped in the wheel."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
import shutil
import struct

LAUNCHER = "SkyfallFW05.stl"
MAP = "UEReferenceApp/Content/Levels/StartupLevel.umap"
ENGINE_ASSETS = (
    "Engine/Content/EngineDebugMaterials/VertexColorMaterial.uasset",
    "Engine/Content/BasicShapes/BasicShapeMaterial.uasset",
    "Engine/Content/BasicShapes/Cone.uasset",
    "Engine/Content/BasicShapes/Cube.uasset",
)
REQUIRED = ("workspace_scene_ready", "workspace_version", "workspace_finish", "workspace_pause", "workspace_drawn",
            "workspace_parts", "workspace_tiles", "workspace_tile_budget", "workspace_reply_retry",
            "hardhome_fw05", "window_receipt_version", "shutdown_version")


def file_pin(path):
    if not path.is_file() or path.is_symlink() or not path.stat().st_size:
        raise ValueError(f"Missing or invalid staged file {path.name}")
    with path.open("rb") as stream:
        return {"bytes": path.stat().st_size, "sha256": hashlib.file_digest(stream, "sha256").hexdigest()}


def launcher_pin(path):
    pin = file_pin(path)
    with path.open("rb") as stream:
        header = stream.read(84)
    if (len(header) != 84 or not header.startswith(b"SKYFALL FW05 A ground v1\0")
            or not 134 <= pin["bytes"] <= 50_000_084
            or pin["bytes"] != 84 + 50 * struct.unpack_from("<I", header, 80)[0]):
        raise ValueError("Invalid local FW05 launcher")
    return pin


def game_root(binary):
    if (binary.name != "UEReferenceApp.exe" or binary.parent.name != "Win64"
            or binary.parents[1].name != "Binaries" or binary.parents[2].name != "UEReferenceApp"):
        raise ValueError("Select the direct UEReferenceApp Win64 game executable.")
    return binary.parents[2]


def inventory(binary):
    root = game_root(binary)
    paks = root/"Content"/"Paks"
    files = sorted(p for p in paks.glob("*") if p.suffix.lower() in {".pak", ".ucas", ".utoc"})
    if not any(p.suffix.lower() == ".pak" for p in files):
        raise ValueError("Missing staged game content")
    for entry in files:
        # Unreal can emit a standalone global TOC for container metadata.
        if entry.name.lower() != "global.utoc" and entry.suffix.lower() in {".ucas", ".utoc"}:
            other = ".ucas" if entry.suffix.lower() == ".utoc" else ".utoc"
            if not entry.with_suffix(other).is_file():
                raise ValueError("Incomplete IoStore container")
    return {"binary": file_pin(binary), "launcher": launcher_pin(root/LAUNCHER),
            "containers": {p.name:file_pin(p) for p in files}}


def staged_assets(root):
    # The UAT inventory records a local source and an archive destination.
    # Match only the latter and retain no machine paths in the manifest.
    path = root.parent.parent/"Automation/Logs/FinalCopyWin64_UFSFiles.txt"
    if not path.is_file():
        raise ValueError("Missing Win64 stage inventory.")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        entries = {row[1].replace("\\", "/") for row in
                   csv.reader(stream, delimiter=" ", skipinitialspace=True) if len(row) == 2}
    assets = [MAP, *ENGINE_ASSETS]
    for asset in assets:
        if asset not in entries:
            raise ValueError(f"Missing runtime asset from the stage. Check {asset}.")
    return assets


def verify_game(binary):
    manifest = json.loads(binary.with_name("redpoint-viewer.json").read_bytes())
    if (not isinstance(manifest, dict) or manifest.get("cooked_workspace") != 1
            or manifest.get("staged_assets") != [MAP, *ENGINE_ASSETS]
            or any(manifest.get(key) != 1 for key in REQUIRED)):
        raise ValueError("Missing or outdated staged viewer manifest. Restage the Development game.")
    if manifest.get("game") != inventory(binary):
        raise ValueError("Staged game changed after packaging.")
    return manifest


def finalize(project, binary):
    root = game_root(binary)
    if project.resolve() == root.resolve():
        raise ValueError("Archive into a fresh directory outside the source project.")
    manifest = json.loads((project/"redpoint-viewer.json").read_bytes())
    if any(manifest.get(key) != 1 for key in REQUIRED):
        raise ValueError("Rebuild the viewer overlay before packaging.")
    assets = staged_assets(root)
    # FW05 is read with FPaths::ProjectDir and is not a cooked Unreal asset.
    launcher = project/LAUNCHER
    source = launcher_pin(launcher)
    target = root/LAUNCHER
    if not target.exists():
        with launcher.open("rb") as inp, target.open("xb") as out:
            shutil.copyfileobj(inp, out)
    if launcher_pin(target) != source:
        raise ValueError("Launcher differs from the prepared project.")
    manifest.update(cooked_workspace=1, staged_assets=assets, game=inventory(binary))
    with binary.with_name("redpoint-viewer.json").open("x", encoding="utf-8") as stream:
        json.dump(manifest, stream, sort_keys=True, indent=2)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--binary", type=Path)
    action.add_argument("--engine-assets", action="store_true")
    args = parser.parse_args()
    if args.engine_assets:
        print(*ENGINE_ASSETS, sep="\n")
        return
    try:
        if args.project:
            finalize(args.project.resolve(strict=True), args.binary.resolve(strict=True))
        result = verify_game(args.binary.resolve(strict=True))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("Game archive verified", result["game"]["binary"]["sha256"])


if __name__ == "__main__":
    main()
