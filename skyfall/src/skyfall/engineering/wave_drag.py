"""Compare conceptual volume-wave-drag models for a received aircraft snapshot."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile

from .integrated.area_rule import analyze_area_rule
from .integrated.geometry import build_aircraft_geometry
from .runtime import APP_DATA_DIRECTORY

BACKENDS = ("SUAVE", "AeroSandbox")
LIMITS = (
    "Volume wave drag only. Excludes lift-dependent wave drag, skin friction, base drag and inlet losses. "
    "Normal-cut areas use PRISM's summed component hulls; overlapping bodies can double-count area. "
    "One root-to-tip leading-edge sweep represents cranked wings. Critical Mach and volume factor "
    "are user assumptions. The two models share the Mach 1.20 anchor."
)


def capture_geometry(project, stations=41):
    model = build_aircraft_geometry(project)
    normal = analyze_area_rule(model, mach=1.0, station_count=stations).normal_distribution
    edge = next(curve for curve in model.curves if curve.name == "wing.leading_edge.right")
    root, tip = edge.points_m[0], edge.points_m[-1]
    sweep = math.degrees(math.atan2(tip[0] - root[0], tip[1] - root[1]))
    return {"aircraft": model.metadata["project_name"],
            "reference_area_m2": model.metadata["wing_exposed_area_m2"],
            "external_length_m": normal.position_m[-1] - normal.position_m[0],
            "maximum_normal_area_m2": max(normal.total_area_m2),
            "equivalent_le_sweep_deg": sweep,
            "normal_positions_m": normal.position_m, "normal_areas_m2": normal.total_area_m2,
            "project_sha256": hashlib.sha256(json.dumps(project, sort_keys=True, allow_nan=False,
                                                       separators=(",", ":")).encode()).hexdigest()}


def worker_python(backend):
    override = os.environ.get(f"SKYFALL_{backend.upper()}_PYTHON") or os.environ.get(f"REDPOINT_{backend.upper()}_PYTHON") or os.environ.get(f"PRISM_{backend.upper()}_PYTHON")
    if override:
        return Path(override)
    executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
    return APP_DATA_DIRECTORY / "wave-workers" / backend.lower() / executable


def _run_backend(backend, request):
    executable = worker_python(backend)
    if not executable.is_file():
        raise ValueError(f"{backend} worker unavailable at {executable}. "
                         "Set the optional worker environment variable "
                         f"SKYFALL_{backend.upper()}_PYTHON to its Python executable.")
    worker = Path(__file__).with_name("wave_drag_worker.py")
    proc = subprocess.run([str(executable.absolute()), "-I", str(worker)], input=json.dumps(request),
                          capture_output=True, text=True, timeout=90, check=False)
    if proc.returncode:
        raise ValueError(f"{backend} failed: {proc.stderr.strip()[-1600:]}")
    row = json.loads(proc.stdout)
    values = row["cd_volume"]
    if (row["backend"] != backend or row["mach"] != request["mach"] or
            len(values) != len(request["mach"]) or
            any(not math.isfinite(value) or value < 0 for value in values)):
        raise ValueError(f"{backend} returned an invalid volume drag result.")
    row["drag_area_m2"] = [value * request["geometry"]["reference_area_m2"] for value in values]
    return row


def compare(geometry, *, volume_factor=1.0, critical_mach=0.82, backends=BACKENDS):
    if not backends or len(set(backends)) != len(backends) or any(b not in BACKENDS for b in backends):
        raise ValueError("Select SUAVE, AeroSandbox, or both.")
    if not math.isfinite(volume_factor) or volume_factor <= 0:
        raise ValueError("Volume factor must be finite and positive.")
    if not 0 < critical_mach < 0.89:
        raise ValueError("Choose a critical Mach between 0 and 0.89 for the AeroSandbox drag-rise model.")
    if "SUAVE" in backends and not 0 <= geometry["equivalent_le_sweep_deg"] < 90:
        raise ValueError("SUAVE's Raymer method requires an aft-swept or unswept leading edge.")
    length, area, reference = (geometry[k] for k in
                               ("external_length_m", "maximum_normal_area_m2", "reference_area_m2"))
    if not all(math.isfinite(x) and x > 0 for x in (length, area, reference)):
        raise ValueError("Length, maximum section and exposed reference area must be finite and positive.")
    anchor = volume_factor * 4.5 * math.pi * (area / length) ** 2 / reference
    inputs = dict(geometry=geometry, volume_factor=volume_factor, critical_mach=critical_mach,
                  anchor_cd=anchor)
    curves = []
    for backend in backends:
        start = 120 if backend == "SUAVE" else 60
        mach = [m / 100 for m in range(start, 201)]
        curves.append(_run_backend(backend, dict(inputs, backend=backend, mach=mach)))
    return dict(schema="prism.volume-wave-study.v1", status="preliminary", limitations=LIMITS,
                **inputs, curves=curves)


def save_report(report, destination):
    destination = Path(destination)
    content = json.dumps(report, indent=2, allow_nan=False) + "\n"
    with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(destination)
    finally:
        temp.unlink(missing_ok=True)


def main():
    from .integrated.model import load_project, new_project

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, help="PRISM project (default: built-in baseline)")
    parser.add_argument("--backend", choices=(*BACKENDS, "both"), default="both")
    parser.add_argument("--volume-factor", type=float, default=1)
    parser.add_argument("--critical-mach", type=float, default=.82)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    project = load_project(args.project) if args.project else new_project()
    try:
        report = compare(capture_geometry(project), volume_factor=args.volume_factor,
                         critical_mach=args.critical_mach,
                         backends=BACKENDS if args.backend == "both" else (args.backend,))
        save_report(report, args.output)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.exit(1, f"Wave study failed: {exc}\n")
    print(f"Saved {len(report['curves'])} preliminary volume-drag curves to {args.output}")


if __name__ == "__main__":
    main()
