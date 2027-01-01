"""Run isolated SKYFALL Windows checks serially. Never label partial evidence a release."""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def cases(groups, leg, accelerated_leg=None):
    if not 20 <= leg <= 600 or (accelerated_leg is not None and not 20 <= accelerated_leg <= 600):
        raise ValueError("Each route leg must be 20 to 600 seconds.")
    for group in groups:
        if group == "terrain":
            for rate, modes in ((1, (False, True)), (12, (True, False))):
                seconds = accelerated_leg if rate == 12 and accelerated_leg is not None else leg
                for flat in modes:
                    options = ["--size", "1080p", "--orbit", "--route-rate", str(rate), "--leg", str(seconds)]
                    yield f"{rate}x-{'flat' if flat else 'streamed'}", options + (["--flat"] if flat else [])
        elif group == "graphics":
            for label, extra in (("1080p", []), ("1440p", []), ("1440p-low-shadows", ["--no-shadows"])):
                yield label, ["--size", label.split("-")[0], "--orbit", "--replay", "--trace", *extra]
        elif group == "cycles":
            for i in range(5):
                yield f"restart-{i+1}", ["--replay"]
        elif group == "links":
            yield "simulated-links", ["--sitl", "--replay"]
        elif group == "endurance":
            yield "ten-minutes", ["--endurance", "--replay"]
        elif group == "campaign":
            yield "campaign", []
        else:
            raise ValueError(f"Unknown group {group}")


def digest(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def game_identity(binary, project):
    from skyfall.viewer_package import verify_game, LAUNCHER
    archive = verify_game(binary)
    overlay = json.loads((project/"redpoint-viewer.json").read_bytes())
    if overlay.get("workspace_scene_ready") != 1 or any(
            archive.get(key) != value for key, value in overlay.items()):
        raise ValueError("The staged game and editor have different viewer capabilities.")
    if archive["game"]["launcher"]["sha256"] != digest(project/LAUNCHER):
        raise ValueError("The staged launcher differs from the editor project.")
    return archive["game"]


def candidate(root, cooked=None):
    def git(*args):
        return subprocess.check_output(["git", "-C", str(root), *args], text=True, timeout=60).strip()

    if git("status", "--porcelain"):
        raise ValueError("Use a clean checkout for integrated comparisons.")
    import skyfall
    package = Path(skyfall.__file__).resolve().parent
    if package.is_relative_to(root/"src"):
        raise ValueError("Run with -I and the installed candidate wheel.")
    inventory = {}
    for line in git("ls-files", "-z", "--", "src/skyfall").rstrip("\0").split("\0"):
        path = Path(line).relative_to("src/skyfall")
        if path.suffix not in {".py", ".cpp", ".h"}:
            continue
        source = root/line
        expected = digest(source)
        if not (package/path).is_file() or digest(package/path) != expected:
            raise ValueError(f"Installed wheel differs from source at {path}.")
        inventory[path.as_posix()] = expected
    if "workspace_viewer.py" not in inventory or "resources/local-terrain.cpp" not in inventory:
        raise ValueError("Incomplete candidate inventory")
    from skyfall.workspace_viewer import native_profile
    profile = native_profile(root)
    project = Path(profile["viewer_command"][1]).parent
    dll = project/"Binaries/Win64/UnrealEditor-UEReferenceApp.dll"
    if digest(dll) != profile.get("native_setup", {}).get("viewer_sha256"):
        raise ValueError("The activated DLL differs from the compiled viewer.")
    return dict(tree=git("rev-parse", "HEAD^{tree}"), source_files=len(inventory),
                viewer=profile["native_setup"]["viewer_sha256"],
                overlay=digest(project/"redpoint-viewer.json"),
                game=game_identity(cooked, project) if cooked else None)


def system_power():
    """Report power context without inferring AC from a missing laptop battery."""
    try:
        import psutil
    except ImportError:
        return {}
    try:
        sample = psutil.sensors_battery()
    except (AttributeError, OSError, NotImplementedError, psutil.Error):
        return {}
    if sample is None:
        return {}
    return dict(ac=sample.power_plugged, percent=sample.percent)


def memory():
    if os.name != "nt":
        return {}
    data = (ctypes.c_uint64*8)()
    data[0] = 64  # MEMORYSTATUSEX.dwLength, followed by the DWORD memory load.
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(data)):
        return {}
    return dict(available_bytes=data[2], commit_limit_bytes=data[3], commit_headroom_bytes=data[4])


def read_result(viewport, exit_code, expected=None):
    audit = json.loads((viewport/"workspace-audit.json").read_bytes())
    bench = json.loads((viewport/"benchmark.json").read_bytes())
    life = json.loads((viewport/"lifecycle.json").read_bytes())
    shutdown = audit["shutdown"]
    clean = (life["pid"] == audit["pid"] == bench["pid"] and life["shutdown"] == shutdown
             and shutdown.get("released") is True and shutdown.get("status") == "graceful"
             and shutdown.get("exit_code") == 0 and shutdown.get("stop_requests") == ["stop-file"]
             and shutdown.get("frames") == audit["endplay_frames"] and bool(audit["endplay_frames"]))
    intervals = []
    for item in audit["intervals"]:
        metrics = item.get("metrics", {})
        intervals.append(dict(name=item["name"], status=metrics.get("status", "missing"),
                              p95_ms=metrics.get("frame_ms", {}).get("p95"),
                              worst_ms=metrics.get("frame_ms", {}).get("max"),
                              over_100=metrics.get("hitches", {}).get("over_100_ms"),
                              stale=metrics.get("pose_age_diagnostics", {}).get("over_budget_frames")))
    passed = (exit_code == 0 and clean and audit["status"] == "passed" and not audit["failures"]
              and intervals and (expected is None or len(intervals) == expected)
              and all(x["status"] == "passed" and x["over_100"] == 0
                      and x["stale"] == 0 for x in intervals))
    return dict(status="passed" if passed else "failed", clean=clean, pid=life["pid"],
                benchmark=bench, intervals=intervals, failures=audit["failures"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", required=True)
    parser.add_argument("--checks", nargs="+", required=True, choices=(
        "terrain", "graphics", "cycles", "links", "endurance", "campaign"))
    parser.add_argument("--leg", type=int, default=600)
    parser.add_argument("--accelerated-leg", type=int,
                        help="Override only the 12x terrain leg length, for example 600 for a 60 km round trip.")
    parser.add_argument("--cooked", type=Path, help="Run workspace checks against a verified staged game.")
    args = parser.parse_args()
    if args.cooked and "campaign" in args.checks:
        parser.error("The EDF campaign uses its own editor profile. Run it separately.")
    if "terrain" not in args.checks and (args.accelerated_leg is not None or args.leg != 600):
        parser.error("Route lengths require the terrain group.")
    if len(set(args.checks)) != len(args.checks):
        parser.error("Request each group once.")
    root = Path(__file__).resolve().parents[1]
    os.environ["SKYFALL_RUNTIME_ROOT"] = str(root)
    try:
        sequence = list(cases(args.checks, args.leg, args.accelerated_leg))
        game = args.cooked.resolve(strict=True) if args.cooked else None
        build = candidate(root, game)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.error(str(exc))
    output = root/".runs"/("phase-l-"+uuid.uuid4().hex)
    output.mkdir(parents=True)
    report = dict(candidate=build, requested=[n for n,_ in sequence], checks={},
                  full_route="terrain" in args.checks and args.leg == 600 and args.accelerated_leg in (None, 600),
                  status="incomplete", release="unqualified")
    def checkpoint():
        temp = output/"pending.json"
        temp.write_text(json.dumps(report, indent=2, allow_nan=False), encoding="ascii")
        temp.replace(output/"phase-l.json")
    print(output, flush=True)
    checkpoint()
    for name, flags in sequence:
        target = output/name
        target.mkdir()
        row = report["checks"][name] = dict(status="incomplete", start_memory=memory(),
                                              start_power=system_power())
        if row["start_power"].get("ac") is False:
            print("On battery power. Repeat on AC before comparing performance.", flush=True)
        checkpoint()
        env = {k:v for k,v in os.environ.items() if not k.startswith("SKYFALL_BENCH_")}
        env["SKYFALL_RUNS"] = str(target)
        cmd = [sys.executable, "-I", "-B", "-u"]
        # The EDF checker has its own mandatory clean-source fingerprint.
        if name == "campaign":
            cmd += ["scripts/check_simulated_missions.py", "--run", "--evidence", str(target/"edf")]
        else:
            cmd += ["scripts/check_flight_workspace.py", "--installed", "--run", *flags]
            if "--sitl" in flags:
                cmd += ["--startup-report", str(target/"startup.json")]
            if game:
                cmd += ["--cooked", str(game)]
        start = time.monotonic()
        print("Running", name, flush=True)
        try:
            with (target/"check.log").open("xb") as log:
                row["exit"] = subprocess.call(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=root, env=env)
            if name == "campaign":
                result = json.loads((target/"edf"/"acceptance.json").read_bytes())
                row.update(mission=result.get("mission_status"), lifecycle=result.get("viewer_lifecycle", {}).get("status"),
                           timing=result.get("viewer_timing", {}).get("status"), integration=result.get("integration_status"))
                if result.get("sitl_startup", {}).get("passed") is False:
                    row["sitl_startup"] = result["sitl_startup"]
                    raise ValueError(result["error"])
                row["clean"] = row["lifecycle"] == "passed" and result.get("replay_ports_released") is True
                row["status"] = "passed" if not row["exit"] and result["status"] == "passed" and row["clean"] else "failed"
            else:
                if "--sitl" in flags:
                    row["sitl_startup"] = json.loads((target/"startup.json").read_bytes())
                    if row["sitl_startup"]["passed"] is not True:
                        raise ValueError("SITL startup failed before the Unreal workspace opened.")
                viewport, = target.glob("viewport-*")
                count = 2 + 2*int("--replay" in flags) + 2*int("--sitl" in flags) + int("--route-rate" in flags)
                row.update(read_result(viewport, row["exit"], count))
                if row["benchmark"].get("viewer") != ("game" if game else "editor"):
                    row["status"] = "failed"
                    row["failures"].append("The requested viewer was not recorded.")
        except (OSError, KeyError, ValueError, TypeError) as exc:
            row.update(status="incomplete", error=str(exc))
        row.update(end_memory=memory(), end_power=system_power(),
                   elapsed_s=round(time.monotonic()-start, 3))
        checkpoint()
        print(name, row["status"], flush=True)
        if row.get("sitl_startup", {}).get("passed") is False:
            print("Stopped before Unreal startup.", flush=True)
            for item in row["sitl_startup"]["checks"]:
                if item.get("error"):
                    print(item["vehicle"], item["error"], flush=True)
            break
        if not row.get("clean"):
            print("Stopped after unverified cleanup. Earlier evidence was retained.")
            break
    try:
        report["unchanged"] = candidate(root, game) == build
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        report.update(unchanged=False, verification_error=str(exc))
    if len(report["checks"]) == len(sequence):
        report["status"] = "passed" if report["unchanged"] and all(
            r["status"] == "passed" for r in report["checks"].values()) else "failed"
    checkpoint()
    return int(report["status"] != "passed")


if __name__ == "__main__":
    raise SystemExit(main())
