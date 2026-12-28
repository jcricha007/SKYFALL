"""Run one optional wave-drag package in its own Python environment over stdin/stdout."""
import hashlib
from importlib.metadata import version
import inspect
import json
from pathlib import Path
import sys

VERSIONS = {"SUAVE": "2.5.2", "AeroSandbox": "4.2.9"}


def evaluate(request):
    import numpy as np

    backend = request["backend"]
    installed = version(backend)
    if installed != VERSIONS[backend]:
        raise ValueError(f"Expected {backend} {VERSIONS[backend]}, found {installed}")
    mach = np.array(request["mach"])
    geometry = request["geometry"]
    if backend == "SUAVE":
        from SUAVE import Vehicle
        from SUAVE.Components.Wings import Main_Wing
        from SUAVE.Methods.Aerodynamics.Supersonic_Zero.Drag import wave_drag_volume_raymer

        vehicle = Vehicle()
        wing = Main_Wing()
        wing.sweeps.leading_edge = np.deg2rad(geometry["equivalent_le_sweep_deg"])
        vehicle.append_component(wing)
        vehicle.reference_area = geometry["reference_area_m2"]
        vehicle.maximum_cross_sectional_area = geometry["maximum_normal_area_m2"]
        vehicle.total_length = geometry["external_length_m"]
        method = wave_drag_volume_raymer
        coefficient = method(vehicle, mach, request["volume_factor"])
    else:
        from aerosandbox.library.aerodynamics.transonic import approximate_CD_wave

        method = approximate_CD_wave
        coefficient = method(mach, request["critical_mach"], request["anchor_cd"])
    source = Path(inspect.getfile(method)).read_bytes().replace(b"\r\n", b"\n")
    return {"backend": backend, "version": installed, "method": method.__name__,
            "method_file_sha256": hashlib.sha256(source).hexdigest(),
            "mach": mach.tolist(), "cd_volume": np.asarray(coefficient).tolist()}


if __name__ == "__main__":
    print(json.dumps(evaluate(json.load(sys.stdin)), allow_nan=False))
