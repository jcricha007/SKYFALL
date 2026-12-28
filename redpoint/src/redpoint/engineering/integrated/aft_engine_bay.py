"""Explicit aft fuselage space and a reversible engine-placement proposal."""
from copy import deepcopy
import math

DEFAULT_AFT_BAY = {
    "enabled": False,
    "start_m": 1.6,
    "length_m": 0.5,
    "width_m": 0.32,
    "height_m": 0.24,
}


def bay_settings(project):
    raw = project["geometry"]["fuselage"].get("aft_bay", {})
    if not isinstance(raw, dict):
        raise ValueError("geometry.fuselage.aft_bay must be a mapping.")
    result = {**DEFAULT_AFT_BAY, **raw}
    if type(result["enabled"]) is not bool:
        raise ValueError("geometry.fuselage.aft_bay.enabled must be true or false.")
    if not result["enabled"]:
        return None
    if project["geometry"]["fuselage"].get("profile_mode") != "nose_body_tail":
        raise ValueError("Aft engine bay requires the Nose, body and tail fuselage profile.")
    for key in ("start_m", "length_m", "width_m", "height_m"):
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or value <= 0:
            raise ValueError(f"geometry.fuselage.aft_bay.{key} must be finite and positive.")
    return result


def check_engine_in_bay(project, bay=None):
    """Require the declared cylindrical keep-out, including clearance, to fit."""
    bay = bay if bay is not None else bay_settings(project)
    if bay is None:
        return
    aircraft, propulsion = project["aircraft"], project["propulsion"]
    settings = project["geometry"]["propulsion"]
    if settings["installation_mode"] != "fixed":
        raise ValueError("Aft engine bay requires fixed engine installation.")
    clearance = float(settings["installation_clearance_m"])
    radius = max(float(propulsion["diameter_mm"])/2000, float(settings["keepout_diameter_m"])/2) + clearance
    length = max(float(propulsion["length_mm"])/1000, float(settings["keepout_length_m"])) + 2*clearance
    center = float(aircraft["body_length_m"])*float(settings["engine_center_x_fraction"])
    if center-length/2 < bay["start_m"]-1e-10 or center+length/2 > bay["start_m"]+bay["length_m"]+1e-10:
        raise ValueError("Aft engine bay does not contain engine/keep-out length and clearance; resize the bay or Center engine in bay.")
    count = int(propulsion["engine_count"])
    spacing = float(settings["engine_spacing_m"]) if count == 2 else 0.
    if count == 2 and spacing < 2*radius-1e-10:
        raise ValueError("Aft engine bay: twin engine keep-outs overlap; increase engine spacing.")
    exponent = 2. if project["geometry"]["fuselage"]["base_planform"] == "circle" else 2.7
    # A bounding square contains each round keep-out. Its corners supply a
    # conservative analytic fit within either ellipse or rounded rectangle.
    y = spacing/2 + radius
    z = abs(float(settings["engine_center_z_m"])) + radius
    if (y/(bay["width_m"]/2))**exponent + (z/(bay["height_m"]/2))**exponent > 1+1e-10:
        raise ValueError("Aft engine bay width/height cannot contain the engine keep-out and clearance; enlarge the bay or reduce spacing/height.")


def center_engine_in_bay(project):
    """Return a new draft; do not resize the user's bay or engine implicitly."""
    candidate = deepcopy(project)
    bay = bay_settings(candidate)
    if bay is None:
        raise ValueError("Enable the aft engine bay first.")
    settings = candidate["geometry"]["propulsion"]
    settings["engine_center_x_fraction"] = (bay["start_m"]+bay["length_m"]/2)/float(candidate["aircraft"]["body_length_m"])
    settings["engine_center_z_m"] = 0.
    check_engine_in_bay(candidate, bay)
    return candidate
