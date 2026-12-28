"""Find the VS 2022 x64 toolset used by the pinned Cesium UE 5.7 package.

Read-only preflight; selection is passed to UBT for this build, never written
to the user's global BuildConfiguration.xml. Cesium v2.31.0's Windows57 job
uses MSVC 14.44: .github/workflows/build.yml in CesiumGS/cesium-unreal.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys


INSTALL_HELP = (
    "Cesium 2.31.0 / UE 5.7 requires the VS 2022 MSVC 14.44 x64 toolset. "
    "In Visual Studio Installer, update Visual Studio 2022 to 17.14, then "
    "Modify > Individual components > install MSVC v143 - VS 2022 C++ x64/x86 "
    "build tools (v14.44-17.14). Component ID: "
    "Microsoft.VisualStudio.Component.VC.14.44.17.14.x86.x64. "
    "Rerun Configure-Cesium.ps1 after installation."
)


def find_cesium_toolchain(environ=None):
    env = os.environ if environ is None else environ
    # vswhere includes custom install locations and standalone Build Tools.
    # Do not use -latest: an older VS instance may contain the required toolset.
    installer = Path(env.get("ProgramFiles(x86)", "C:/Program Files (x86)"))
    vswhere = installer / "Microsoft Visual Studio/Installer/vswhere.exe"
    if not vswhere.is_file():
        raise ValueError(f"Visual Studio discovery tool is missing: {vswhere}. {INSTALL_HELP}")
    try:
        result = subprocess.run(
            [str(vswhere), "-products", "*", "-version", "[17.0,18.0)", "-format", "json", "-utf8"],
            check=True, capture_output=True, encoding="utf-8-sig", timeout=20)
    except (OSError, UnicodeError, subprocess.SubprocessError) as exc:
        raise ValueError(f"Could not query Visual Studio installations: {exc}. {INSTALL_HELP}") from exc
    try:
        installations = json.loads(result.stdout)
        if not isinstance(installations, list) or any(
                not isinstance(item, dict) or not isinstance(item.get("installationPath"), str)
                or not item["installationPath"] for item in installations):
            raise ValueError("expected a list of Visual Studio installation paths")
    except ValueError as exc:
        raise ValueError(f"Invalid Visual Studio discovery result: {exc}. {INSTALL_HELP}") from exc

    found, incomplete, candidates = set(), [], []
    required = ("bin/Hostx64/x64/cl.exe", "bin/Hostx64/x64/link.exe",
                "include/vector", "lib/x64/msvcprt.lib")
    for installation in installations:
        base = Path(installation["installationPath"]) / "VC/Tools/MSVC"
        for directory in base.glob("*"):
            if not directory.is_dir():
                continue
            found.add(directory.name)
            if not re.fullmatch(r"14\.44\.\d+", directory.name):
                continue
            missing = [name for name in required if not (directory / name).is_file()]
            if missing:
                incomplete.append(f"{directory}: missing {', '.join(missing)}")
                continue
            candidates.append(directory)
    if not candidates:
        details = "; ".join(incomplete) or "Installed MSVC versions: " + (", ".join(sorted(found)) or "none")
        raise ValueError(f"{INSTALL_HELP} {details}")
    selected = max(candidates, key=lambda path: (tuple(map(int, path.name.split("."))), str(path)))
    return {"compiler": "VisualStudio2022", "version": selected.name, "directory": str(selected)}


def main():
    try:
        print(json.dumps(find_cesium_toolchain(), indent=2))
        return 0
    except (ValueError, OSError) as exc:
        print(f"REDPOINT Cesium toolset: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
