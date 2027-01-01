"""Check one fresh SKYFALL build without installing or extracting its archives."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import tarfile
import zipfile


RESOURCES = (
    "skyfall/resources/workspace.cpp",
    "skyfall/resources/local-terrain.cpp",
    "skyfall/workspace_audit.py",
    "skyfall/viewer_route.py",
    "skyfall/viewer_package.py",
    "skyfall/pilot_timing.py",
    "skyfall/plotting.py",
    "skyfall/profile_capture.py",
    "skyfall/resources/articulation.cpp",
    "skyfall/studies.py",
    "skyfall/flight_assets.py",
    "skyfall/heli_dynamics.py",
    "skyfall/flight_workspace.py",
    "skyfall/sitl_runtime.py",
    "skyfall/freeflight.py",
    "skyfall/freeflight_display.py",
    "skyfall/freeflight_input.py",
    "skyfall/freeflight_ui.py",
    "skyfall/rotary.py",
    "skyfall/resources/default.json",
    "skyfall/resources/branding/skyfall.png",
    "skyfall/resources/cayley/live.mjs",
    "skyfall/_vendor/oxcart/params/edf_demo.yaml",
)
NOTICES = ("LICENSE", "THIRD_PARTY_NOTICES.md")
HELPERS = (
    "scripts/check_flight_workspace.py",
    "scripts/check_release_candidate.py",
    "scripts/Stage-WorkspaceViewer.ps1",
    "scripts/check_viewer_series.py",
    "scripts/check_freeflight_timing.py",
    "scripts/flight_study.py",
    "scripts/export_flight_inputs.py",
    "scripts/export_heli_plant.py",
    "scripts/Start-Skyfall.ps1",
    "scripts/Test-HelixFlightOwnership.ps1",
    "scripts/flight-ownership-checks.json",
    "scripts/check_mavforge_offline.py",
    "scripts/check_simulated_missions.py",
    "scripts/check_unreal_stream.py",
    "scripts/unreal_pose_probe.py",
    "scripts/stage_arduplane.py",
)


def check(directory):
    wheel, = directory.glob("skyfall_flight-*.whl")
    source, = directory.glob("skyfall_flight-*.tar.gz")
    root = source.name.removesuffix(".tar.gz")
    if not wheel.name.startswith(root + "-"):
        raise ValueError("Wheel and source versions differ")

    def verify(path, names, required):
        missing = sorted(set(required) - names)
        if missing:
            raise ValueError(f"{path.name} is missing {missing}")
        with path.open("rb") as stream:
            digest = file_digest(stream, "sha256").hexdigest()
        return {"sha256": digest, "files": len(names), "verified": required}

    with tarfile.open(source) as archive:
        names = {entry.name for entry in archive if entry.isfile()}
        required = [*NOTICES, *HELPERS, *("src/" + item for item in RESOURCES)]
        sdist = verify(source, names, [root + "/" + item for item in required])
    with zipfile.ZipFile(wheel) as archive:
        if damaged := archive.testzip():
            raise ValueError(f"Damaged wheel member {damaged}")
        names = {entry.filename for entry in archive.infolist() if not entry.is_dir()}
        required = [*RESOURCES, *(root + ".dist-info/licenses/" + item for item in NOTICES)]
        binary = verify(wheel, names, required)
    return {source.name: sdist, wheel.name: binary}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="Fresh build output with one sdist and wheel")
    print(json.dumps(check(parser.parse_args().directory), indent=2))
