"""Export editable, deliberately incomplete engineering inputs for a fixed-wing case."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from skyfall.aircraft_definition import capture
from skyfall.flight_case import FIXED
from skyfall.producer_inputs import decode, read


def template(case):
    if case["schema"] != "skyfall-flight-case/1" or case["kind"] != FIXED:
        raise ValueError("Select a built fixed-wing case.")
    s = case["scenario"]
    d = capture(s)
    config = s.get("engineering_inputs", {}).get("bundle", {}).get("configuration_id")
    def item(**kw):
        return dict(source=dict(status="assumed", reference="Replace with revision and source"), **kw)
    return dict(schema_version=1, kind="redpoint-engineering-inputs",
                configuration_id=config or "display-mesh:" + case["mesh_sha256"],
                inputs=dict(
                    stability=item(**{k:d["reference"][k] for k in ("aero_ref_x_m", "neutral_point_x_m")}),
                    actuation=item(controls=d["controls"]), contacts=item(ground_contacts=d["ground_contacts"]),
                    engine=item(propulsion=d["propulsion"], thrust_map=deepcopy(d.get("thrust_map") or dict(
                        source="Enter installed thrust in newtons", airspeed_mps=[], throttle=[], values=[]))),
                    aero=item(aerodynamics=d["aerodynamics"], envelope=d["envelope"])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    result = template(decode(read(args.case, 32 << 20)))
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(result, target, indent=2, allow_nan=False)
