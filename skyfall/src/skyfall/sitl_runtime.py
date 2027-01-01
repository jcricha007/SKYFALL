"""Explicit, local ArduPilot startup checks. Discovery never runs a binary."""
from pathlib import Path
import subprocess
import tempfile

from .sitl_discovery import inspect_candidate


def _failure(code, header, vehicle, fallback):
    header = header.lower()
    status = code & 0xffffffff
    if b"ntcreatedirectoryobject" in header and b"0xc0000022" in header:
        return "cygwin-access-denied", (
            f"Windows denied Cygwin startup for {vehicle} (0xC0000022). "
            "Start SKYFALL from your regular Windows desktop and retry with standard permissions.")
    if status == 0xc0000135:
        return "missing-dll", (f"Windows could not load a {vehicle} DLL (0xC0000135). "
                               "Use the complete matching SITL bundle.")
    if status == 0xc000007b:
        return "invalid-image", (f"Windows rejected the {vehicle} image (0xC000007B). "
                                 "Check the executable and DLL architecture.")
    if status == 0xc0000142:
        return "dll-init-failed", f"A {vehicle} DLL failed to initialize (0xC0000142). {fallback}"
    return "unexpected-exit", f"{vehicle} exited (code {code}). {fallback}"


def sitl_startup_error(code, log, vehicle="ArduPlane"):
    try:
        with log.open("rb") as stream:
            header = stream.read(16384)
    except OSError:
        header = b""
    return _failure(code, header, vehicle, f"See {log.name}.")[1]


def probe_startup(exe, vehicle):
    """Exercise the loader and SITL argument parser, without starting a flight."""
    # Run in a private working directory, never the project or a flight's
    # EEPROM directory. Neither a zero exit alone nor a DLL on disk is proof.
    with tempfile.TemporaryDirectory(prefix="skyfall-startup-") as folder:
        with tempfile.TemporaryFile(dir=folder) as log:
            try:
                proc = subprocess.run([str(exe), "--help"], cwd=folder, timeout=8,
                                      stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except subprocess.TimeoutExpired:
                return dict(status="timeout", error=f"{vehicle} startup check exceeded 8 seconds.")
            except OSError as exc:
                return dict(status="launch-failed", error=f"Cannot start {vehicle}. {exc}")
            log.seek(0)
            header = log.read(16384)
    code = proc.returncode
    result = dict(exit_code=code, exit_hex=f"0x{code & 0xffffffff:08X}")
    if code:
        kind, message = _failure(code, header, vehicle, "Check the selected SITL build.")
        result.update(status=kind, error=message)
    elif not all(arg in header for arg in (b"--model", b"--speedup")):
        result.update(status="unrecognized-help", error=f"{vehicle} did not return SITL help.")
    else:
        result.update(status="started")
    return result


def check_local(vehicle):
    """Use the same trusted local settings as deployment, never a search result."""
    from .sitl_link import find_heli, local_sitl_scenario
    result = dict(vehicle=vehicle)
    try:
        if vehicle == "ArduPlane":
            path = local_sitl_scenario({}, allow_missing=True).get("sitl_executable")
        elif vehicle == "ArduHeli":
            path = find_heli()
        else:
            raise ValueError("Expected ArduPlane or ArduHeli")
        if not path or not Path(path).is_absolute() or Path(path).as_posix().startswith("//"):
            raise ValueError(f"Configure an absolute local path for {vehicle}.")
        exe = Path(path).resolve(strict=True)
        if exe.as_posix().startswith("//"):
            raise ValueError(f"Select a local {vehicle} executable.")
        result["executable"] = str(exe)
        candidate = inspect_candidate(exe, vehicle=vehicle)
        result.update(version=candidate.version, cygwin=candidate.cygwin)
        result.update(probe_startup(exe, vehicle))
    except (KeyError, OSError, ValueError, TypeError) as exc:
        result.update(status="configuration-error", error=str(exc))
    return result


def check_runtimes(selection="both"):
    vehicles = ("ArduPlane", "ArduHeli") if selection == "both" else (selection,)
    checks = [check_local(vehicle) for vehicle in vehicles]
    return dict(scope="startup-only", passed=all(c["status"] == "started" for c in checks), checks=checks)
