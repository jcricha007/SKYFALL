"""Export a calibration worksheet for one complete rotary case. No hardware defaults."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"src"))
from skyfall.heli_dynamics import model_id, SCHEMA
from skyfall.producer_inputs import decode, read
from skyfall.rotary import validate


def template(model):
    validate(model)
    def drive(role):
        data = dict.fromkeys(("rpm", "pitch_deg", "radius_m", "inertia_kgm2", "efficiency",
                              "max_torque_Nm", "max_A", "governor_tau_s", "spin"))
        radius = model["rotors"][role].get("vortex_radius_m")
        if type(radius) in (int, float) and 0 < radius <= 1e6:
            data["radius_m"] = radius
        return data
    return dict(schema=SCHEMA, model_sha256=model_id(model), source="", channels=[],
                cyclic_limit_deg=None, swash_azimuth_deg=None, servo_tau_s=None, flap_tau_s=None,
                inflow_tau_s=None, main=drive("main"), tail=drive("tail"), wake_loss=None, ground_gain=None,
                drag_area_m2=None, pack=dict.fromkeys(("open_V", "resistance_ohm", "capacity_Ah",
                                                       "cutoff_V", "max_A")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    case = decode(read(args.case, 32 << 20))
    result = template(case["rotary"])
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
