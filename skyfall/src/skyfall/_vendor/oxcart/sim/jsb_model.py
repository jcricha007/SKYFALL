"""Shared JSBSim helpers (used by the bridge and the analysis scripts)."""
import json, os
import jsbsim

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FT, KG_PER_SLUG, LBF = 0.3048, 14.5939029, 4.4482216

def load_params(path=None):
    return json.load(open(path or os.path.join(ROOT, "sim", "model_resolved.json")))

def make_fdm(P, dt=1 / 120.0):
    f = jsbsim.FGFDMExec(os.path.join(ROOT, "jsbsim_root"))
    f.set_debug_level(0)
    f.load_model(P["name"])
    f.set_dt(dt)
    return f

def set_ic(f, P, lat, lon, alt_m, speed_mps, pitch_deg=0.0, gamma_deg=0.0, heading_deg=0.0, terrain_m=0.0):
    """Air-mass-relative initial condition: speed along flight path, heading, pitch/flight-path angle."""
    f["ic/lat-geod-deg"] = lat; f["ic/long-gc-deg"] = lon
    f["ic/terrain-elevation-ft"] = terrain_m / FT
    f["ic/h-sl-ft"] = alt_m / FT
    f["ic/vt-fps"] = speed_mps / FT
    f["ic/psi-true-deg"] = heading_deg
    f["ic/theta-deg"] = pitch_deg
    f["ic/gamma-deg"] = gamma_deg
    f["ic/phi-deg"] = 0.0
    f["ic/beta-deg"] = 0.0
    f.run_ic()
