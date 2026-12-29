"""Discover installed Windows simulation tools in a SKYFALL workspace.

Discovery never installs, launches, or modifies the supplied runtimes. Preparation
copies the reference viewer; the PowerShell frontend builds that copy before
activation. No legacy launcher or process-name cleanup is used.
"""
from __future__ import annotations
import argparse
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import uuid

from .model import write_json
from .scenario import default_scenario, validate_scenario
from .native_viewer import install_overlay, install_cesium_overlay
from .native_toolchain import find_cesium_toolchain


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def owned(root, path):
    """Resolve junctions/symlinks before allowing writes under .runtime."""
    root = Path(root).resolve()
    runtime = root / ".runtime"
    if runtime.resolve() != runtime:
        raise ValueError("SKYFALL .runtime must be an ordinary directory, not a link/junction")
    path = Path(path).resolve()
    if not path.is_relative_to(runtime) or path == runtime:
        raise ValueError("Output must be inside skyfall/.runtime")
    return path


def discover(root, *, sitl=None, uproject=None, unreal=None, mission_planner=None, stl=None, environ=None):
    root = Path(root).resolve()
    env = os.environ if environ is None else environ
    simulation = root / ".runtime/native-windows"
    legacy = root.parent / "software/Simulation"
    problems = []
    candidates = {}
    paths = {}

    def file(key, value):
        p = Path(value).expanduser().resolve() if value else None
        paths[key] = str(p) if p else None
        if p is None or not p.is_file():
            problems.append(f"{key}: missing file; supply --{key.replace('_', '-')} explicitly")
            return None
        return p

    def local_input(relative):
        candidate = simulation / relative
        if not candidate.exists() and (legacy / relative).is_file():
            return legacy / relative
        return candidate

    exe = file("sitl", sitl or env.get("SKYFALL_SITL") or local_input("sitl/ArduPlane.exe"))
    if exe:
        with exe.open("rb") as stream:
            if stream.read(2) != b"MZ": problems.append("sitl: expected the existing native Windows executable, not a Linux/WSL binary")
        if not (exe.parent / "cygwin1.dll").is_file():
            problems.append("sitl: cygwin1.dll is missing beside ArduPlane.exe; reuse the complete existing SITL installation")
        else:
            from .sitl_discovery import missing_runtime_files
            if missing := missing_runtime_files(exe):
                problems.append("sitl: missing beside ArduPlane.exe: " + ", ".join(missing))

    model = file("stl", stl or env.get("SKYFALL_STL") or local_input("assets/edf_demo_assembly.stl"))
    if model:
        with model.open("rb") as stream:
            header = stream.read(84)
        if len(header) != 84 or not struct.unpack("<I", header[80:84])[0] or model.stat().st_size != 84 + 50 * struct.unpack("<I", header[80:84])[0]:
            problems.append("stl: expected a binary STL, not a Git LFS pointer or incomplete file")

    project_value = uproject or env.get("SKYFALL_UPROJECT")
    local_project = root / ".runtime/jsbsim/UnrealEngine/UEReferenceApp.uproject"
    if not project_value:
        project_value = local_project if local_project.is_file() else env.get("OXCART_UPROJECT")
    if not project_value:
        # Known checkout locations only. Never crawl the user's drives or choose
        # arbitrarily between different prepared viewer projects.
        bases = [root.parent / "jsbsim", root.parent.parent / "jsbsim", Path("C:/Tools/jsbsim")]
        if env.get("USERPROFILE"):
            home = Path(env["USERPROFILE"])
            bases += [home / "jsbsim", home / "Documents/jsbsim", home / "Desktop/jsbsim"]
        found = sorted({str((b / "UnrealEngine/UEReferenceApp.uproject").resolve()) for b in bases
                        if (b / "UnrealEngine/UEReferenceApp.uproject").is_file()})
        candidates["uproject"] = found
        if len(found) == 1: project_value = found[0]
    project = file("uproject", project_value)
    config = {}
    if project:
        try:
            config = json.loads(project.read_text(encoding="utf-8-sig"))
            if not isinstance(config, dict): raise ValueError("project must be a JSON object")
        except (ValueError, OSError) as exc:
            problems.append(f"uproject: cannot read project metadata: {exc}")
            config = {}
        if project.name != "UEReferenceApp.uproject":
            problems.append("uproject: select the existing JSBSim UEReferenceApp.uproject")
        for relative in ("Source/UEReferenceApp/UEReferenceApp.Build.cs", "Content/Levels/StartupLevel.umap"):
            if not (project.parent / relative).is_file(): problems.append(f"uproject: missing {relative}")
        plugin = project.parent / "Plugins/JSBSimFlightDynamicsModel"
        if project == local_project or (plugin / "Source/ThirdParty/JSBSim.Build.cs").is_file():
            required = ("JSBSimFlightDynamicsModel.uplugin", "Source/ThirdParty/JSBSim/Lib/JSBSim.dll",
                        "Source/ThirdParty/JSBSim/Lib/JSBSim.lib", "Source/ThirdParty/JSBSim/Include/FGFDMExec.h")
            missing = [name for name in required if not (plugin / name).is_file()]
            if missing:
                problems.append("uproject: build JSBSimForUnreal.sln in Release x64. Missing " + ", ".join(missing))

    engine = Path(unreal).expanduser().resolve() if unreal else None
    if engine is None:
        bases = [Path(env.get("ProgramFiles", "C:/Program Files")) / "Epic Games"]
        if env.get("USERPROFILE"):
            bases.append(Path(env["USERPROFILE"]) / "Epic Games")
        found = sorted({p.resolve() for epic in bases for p in epic.glob("UE_*")
                        if (p / "Engine/Binaries/Win64/UnrealEditor.exe").is_file()})
        candidates["unreal"] = [str(p) for p in found]
        matches = [p for p in found if p.name == f"UE_{config.get('EngineAssociation', '')}"]
        if len(matches) == 1: engine = matches[0]
        elif len(found) == 1: engine = found[0]
    paths["unreal"] = str(engine) if engine else None
    if not engine or not (engine / "Engine/Binaries/Win64/UnrealEditor.exe").is_file() or not (engine / "Engine/Build/BatchFiles/Build.bat").is_file():
        problems.append("unreal: select the engine used by the prepared viewer with --unreal")

    mp = mission_planner
    if not mp:
        for key, fallback in (("ProgramFiles(x86)", "C:/Program Files (x86)"), ("ProgramFiles", "C:/Program Files")):
            candidate = Path(env.get(key, fallback)) / "Mission Planner/MissionPlanner.exe"
            if candidate.is_file(): mp = candidate; break
    file("mission_planner", mp)
    return {"schema_version": 1, "ready": not problems, "paths": paths,
            "candidates": candidates, "problems": problems}


def check_windows_build_path(target):
    """Check the long JSBSim editor action reported by UnrealBuildTool 5.7.

    This is an early check for the reference plugin, not an inventory of every
    path another engine version or additional plugin might generate.
    """
    action = target / ("Plugins/JSBSimFlightDynamicsModel/Intermediate/Build/Win64/x64/"
                       "UnrealEditor/Development/JSBSimFlightDynamicsModelEditor/"
                       "UnrealEditor-JSBSimFlightDynamicsModelEditor.dll.rsp")
    if len(str(action)) >= 260:
        raise ValueError(f"Unreal Windows build path is {len(str(action))} characters; "
                         f"keep it below 260 by using a shorter SKYFALL checkout path: {action}")


def prepare_native(root, discovery, scenario=None, cesium_plugin=None):
    if not discovery["ready"]: raise ValueError("Native setup is incomplete: " + "; ".join(discovery["problems"]))
    paths = discovery["paths"]
    source = Path(paths["uproject"]).parent
    plugin = None
    toolchain = None
    if cesium_plugin:
        from .world import CESIUM_VERSION
        plugin = Path(cesium_plugin).resolve()
        descriptor = plugin / "CesiumForUnreal.uplugin"
        data = json.loads(descriptor.read_text(encoding="utf-8-sig"))
        if data.get("VersionName") != CESIUM_VERSION:
            raise ValueError("Use the pinned Cesium for Unreal 2.31.0 plugin")
        version = json.loads((Path(paths["unreal"]) / "Engine/Build/Build.version").read_text())
        if (version.get("MajorVersion"), version.get("MinorVersion")) != (5, 7):
            raise ValueError("This Cesium integration is pinned to Unreal 5.7")
        # Reject an incompatible linker before copying a multi-GB viewer. This
        # also covers direct preparation and refresh of an existing Cesium setup.
        toolchain = find_cesium_toolchain()
    # Unreal's generated JSBSim plugin paths approach MAX_PATH on Windows.
    # Keep the unique workspace short; never overwrite an existing build.
    workspace = owned(root, Path(root) / ".runtime" / f"n-{uuid.uuid4().hex[:8]}")
    target = workspace / "viewer"
    if target.is_relative_to(source): raise ValueError("Source viewer cannot contain the SKYFALL destination")
    if sys.platform == "win32" and (source / "Plugins/JSBSimFlightDynamicsModel").is_dir():
        check_windows_build_path(target)

    def ignore(directory, names):
        excluded = {"Intermediate", "Saved", "DerivedDataCache", ".vs", ".git"}
        if Path(directory) == source: excluded.add("Binaries")
        # Plugin Binaries and JSBSim DLLs are retained from the prepared project.
        for name in names:
            p = Path(directory) / name
            if name not in excluded and (p.is_symlink() or getattr(p, "is_junction", lambda: False)()):
                raise ValueError(f"Viewer contains a link/junction; use an ordinary prepared copy: {p}")
        return excluded.intersection(names)

    workspace.mkdir(parents=True)
    shutil.copytree(source, target, ignore=ignore)
    install_overlay(target)
    version_path = Path(paths["unreal"]) / "Engine/Build/Build.version"
    if version_path.is_file():
        version = json.loads(version_path.read_bytes())
        if (version.get("MajorVersion"), version.get("MinorVersion")) == (5, 9):
            from .native_viewer import adapt_ue59_copy
            adapt_ue59_copy(target)
    if plugin:
        destination = target / "Plugins/CesiumForUnreal"
        if destination.exists():
            raise ValueError("Source project already contains Cesium; choose the original reference project")
        def plugin_ignore(directory, names):
            # Installed plugins ship precompiled module manifests and libraries
            # under Intermediate/Build; these are part of the distribution.
            excluded = {"Saved", "DerivedDataCache", ".vs", ".git"}
            for name in names:
                child = Path(directory) / name
                if name not in excluded and (child.is_symlink() or getattr(child, "is_junction", lambda: False)()):
                    raise ValueError(f"Cesium plugin contains a link/junction: {child}")
            return excluded.intersection(names)
        shutil.copytree(plugin, destination, ignore=plugin_ignore)
        install_cesium_overlay(target)
    project = target / "UEReferenceApp.uproject"
    if scenario is None:
        scenario = default_scenario()
        scenario.update(name="SKYFALL native Windows / JSBSim EDF mission", sitl_executable=paths["sitl"],
                        mission_planner_command=[paths["mission_planner"]], require_viewer=True,
                        sitl_terrain=False)
        scenario["viewer_command"] = [str(Path(paths["unreal"]) / "Engine/Binaries/Win64/UnrealEditor.exe"),
            str(project), "/Game/Levels/StartupLevel?game=/Script/UEReferenceApp.OxcartGameMode",
            "-game", "-windowed", "-ResX=1600", "-ResY=900", f"-OxcartStl={paths['stl']}"]
    else:
        scenario = deepcopy(validate_scenario(scenario))
        scenario["viewer_command"][1] = str(project)
        scenario.pop("native_setup", None)
    scenario["viewer_status"] = True
    manifest = {"schema_version": 1, "state": "prepared", "paths": paths,
        "project": str(project), "scenario": validate_scenario(scenario),
        "source_hashes": {k: digest(paths[k]) for k in ("sitl", "uproject", "stl")},
        "cesium_plugin": str(plugin) if plugin else None,
        "build": {"executable": str(Path(paths["unreal"]) / "Engine/Build/BatchFiles/Build.bat"),
                  "arguments": ["UEReferenceAppEditor", "Win64", "Development", f"-Project={project}", "-WaitMutex", "-NoHotReloadFromIDE"]}}
    if toolchain:
        manifest["build"]["toolchain"] = toolchain
        manifest["build"]["arguments"] += [f"-Compiler={toolchain['compiler']}",
                                            f"-CompilerVersion={toolchain['version']}"]
    write_json(workspace / "setup.json", manifest)
    return workspace / "setup.json"


def prepare_refresh(root, cesium_plugin=None):
    """Rebuild a fresh copy from saved inputs, retaining the active flight settings."""
    root = Path(root).resolve()
    pointer = json.loads(owned(root, root / ".runtime/native.json").read_text())
    setup = owned(root, pointer["setup"])
    previous = json.loads(setup.read_text())
    scenario_path = owned(root, pointer["scenario"])
    scenario = validate_scenario(json.loads(scenario_path.read_text()))
    command = scenario.get("viewer_command", [])
    if (previous.get("state") != "built" or scenario_path.parent != setup.parent or
            len(command) < 2 or command[1] != previous["project"] or
            not scenario.get("require_viewer")):
        raise ValueError("Active native configuration is inconsistent; configure explicitly")
    paths = previous["paths"]
    # Never change an edited executable selection silently during a viewer rebuild.
    if scenario["sitl_executable"] != paths["sitl"]:
        raise ValueError("Active SITL path differs from setup; configure explicitly")
    result = discover(root, **{k: paths[k] for k in ("sitl", "uproject", "unreal", "mission_planner", "stl")})
    return prepare_native(root, result, scenario=scenario, cesium_plugin=cesium_plugin or previous.get("cesium_plugin"))


def activate(root, setup):
    setup = owned(root, setup)
    data = json.loads(setup.read_text())
    project = owned(root, data["project"])
    if project.parent != setup.parent / "viewer": raise ValueError("Setup project does not belong to this workspace")
    binary = project.parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll"
    if not binary.is_file(): raise FileNotFoundError("Native viewer build has not produced UEReferenceApp.dll; configuration was not activated")
    for key, expected in data["source_hashes"].items():
        if digest(data["paths"][key]) != expected: raise ValueError(f"{key} changed during setup; configure again")
    data.update(state="built", viewer_sha256=digest(binary))
    data["scenario"]["native_setup"] = {"manifest": str(setup),
        "source_hashes": data["source_hashes"], "viewer_sha256": data["viewer_sha256"]}
    scenario = setup.parent / "scenario.json"
    write_json(scenario, validate_scenario(data["scenario"]))
    write_json(setup, data)
    pointer = owned(root, Path(root) / ".runtime/native.json")
    temporary = owned(root, pointer.with_name(f"native-{uuid.uuid4().hex}.tmp"))
    write_json(temporary, {"scenario": str(scenario), "setup": str(setup)})
    temporary.replace(pointer)
    return scenario


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("check", "prepare", "activate", "configured"))
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--reuse-configured", action="store_true", help="Prepare a fresh viewer using saved native inputs and active scenario settings")
    for option in ("sitl", "uproject", "unreal", "mission-planner", "stl", "setup", "cesium-plugin"):
        parser.add_argument("--" + option)
    args = parser.parse_args(argv)
    try:
        if args.reuse_configured:
            if args.command != "prepare" or any(getattr(args, k) for k in ("sitl", "uproject", "unreal", "mission_planner", "stl", "setup")):
                raise ValueError("--reuse-configured is only supported by prepare without new path overrides")
            print(prepare_refresh(args.root, cesium_plugin=args.cesium_plugin))
            return 0
        if args.command == "activate":
            if not args.setup: raise ValueError("--setup is required")
            print(activate(args.root, args.setup))
        elif args.command == "configured":
            data = json.loads(owned(args.root, args.root / ".runtime/native.json").read_text())
            scenario = owned(args.root, data["scenario"])
            if not scenario.is_file(): raise FileNotFoundError("Configured scenario is missing; configure again")
            print(scenario)
        else:
            result = discover(args.root, **{k: getattr(args, k) for k in ("sitl", "uproject", "unreal", "mission_planner", "stl")})
            if args.command == "check":
                print(json.dumps(result, indent=2))
                return 0 if result["ready"] else 1
            print(prepare_native(args.root, result, cesium_plugin=args.cesium_plugin))
        return 0
    except (ValueError, OSError, KeyError) as exc:
        print(f"SKYFALL native setup: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__": raise SystemExit(main())
