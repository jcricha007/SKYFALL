"""Read-only steady-wind consistency check on a stopped JSBSim recording."""
import csv
import hashlib
import json
import math
from pathlib import Path

from .inspection import inspect_run

TOLERANCE_MPS = .01


def check_wind(run_dir):
    run = Path(run_dir).resolve()
    result = {"run": str(run), "status": "inconclusive", "tolerance_mps": TOLERANCE_MPS,
              "samples": 0, "frame": "north/east/down", "quantity": "true airspeed (m/s)"}
    try:
        before = (run / "run.json").read_bytes()
        manifest = json.loads(before)
        if not isinstance(manifest, dict) or manifest.get("state") in {"running", "starting"}:
            raise ValueError("Choose a stopped REDPOINT run")
        inspection = inspect_run(run)
        if not inspection["consistent"]:
            raise ValueError(f"Run inspection failed: {inspection['issues']}")
        model = (run / "sim/model_resolved.json").read_bytes()
        digest = hashlib.sha256(model).hexdigest()
        if digest != manifest["model_sha256"]:
            raise ValueError("Resolved model changed during inspection")
        env = json.loads(model)["environment"]
        scenario = json.loads((run / 'scenario.json').read_text())
        dynamic = scenario.get('flight_environment') is not None
        wind = env["wind_mps"]
        if (not isinstance(wind, list) or len(wind) != 3 or env.get("turbulence", 0) != 0
                or not all(type(x) in (int, float) and math.isfinite(x) for x in wind)):
            raise ValueError("Expected three steady wind components in N/E/D metres per second")
        truth = hashlib.sha256()
        maximum = norm = 0.
        samples = 0
        last_t = None
        def decoded_lines(stream):
            for line in stream:
                truth.update(line)
                yield line.decode("utf-8")
        with (run / "truth.csv").open("rb") as stream:
            reader = csv.DictReader(decoded_lines(stream))
            columns = {"t", "phase", "airspeed", "vN", "vE", "vD"}
            if dynamic: columns.update(('wind_N','wind_E','wind_D'))
            if not columns.issubset(reader.fieldnames or []):
                raise ValueError("Truth recording lacks phase, time or velocity columns")
            for row in reader:
                t = float(row["t"])
                if not math.isfinite(t) or (last_t is not None and t <= last_t):
                    raise ValueError(f"Invalid truth timestamp at line {reader.line_num}")
                last_t = t
                if row["phase"] not in {"HOLD", "RAMP", "FLIGHT", "CRASHED"}:
                    raise ValueError(f"Unknown phase at line {reader.line_num}")
                if row["phase"] != "FLIGHT":
                    continue
                airspeed = float(row["airspeed"])
                sample_wind = [float(row[key]) for key in ('wind_N','wind_E','wind_D')] if dynamic else wind
                speed = math.dist([float(row[key]) for key in ("vN", "vE", "vD")], sample_wind)
                residual = abs(speed - airspeed)
                if not math.isfinite(residual) or airspeed < 0:
                    raise ValueError(f"Invalid velocity at line {reader.line_num}")
                norm = math.hypot(norm, residual)
                maximum = max(maximum, residual)
                samples += 1
        if not samples:
            raise ValueError("No free-flight truth samples")
        if not math.isfinite(norm):
            raise ValueError("Velocity residual exceeds numeric range")
        if before != (run / "run.json").read_bytes():
            raise ValueError("Run changed during inspection")
        result.update(status="matched" if maximum <= TOLERANCE_MPS else "mismatch",
                      samples=samples, max_error_mps=maximum, rms_error_mps=norm / math.sqrt(samples),
                      wind_ned_mps=wind, model_sha256=digest, truth_sha256=truth.hexdigest())
        result['wind_basis'] = 'recorded-per-sample' if dynamic else 'resolved-steady'
    except (OSError, ValueError, TypeError, KeyError, csv.Error, OverflowError) as exc:
        result["error"] = str(exc)
    return result
