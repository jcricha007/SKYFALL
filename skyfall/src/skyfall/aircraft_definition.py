"""SKYFALL-owned native aircraft inputs; SI units and explicit coordinate frames.

The body inertia matrix is about the declared CG, in forward/right/down axes.
Locations use the inherited CAD structural frame (aft/right/up). No automatic
centroid shift, frame rotation, or claim of measured accuracy is made on import.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import uuid
import xml.etree.ElementTree as ET

import numpy as np

from .scenario import number

GROUPS = ("mass", "reference", "controls", "propulsion", "aerodynamics", "ground_contacts")
NATIVE_GROUPS = ("reference", "controls", "propulsion", "ground_contacts")
MAPS = {
    "CL": ("LIFT", "alpha_deg", "aero/alpha-deg"),
    "CD": ("DRAG", "alpha_deg", "aero/alpha-deg"),
    "Cm": ("PITCH", "alpha_deg", "aero/alpha-deg"),
    "CY": ("SIDE", "beta_deg", "aero/beta-deg"),
    "Cl": ("ROLL", "beta_deg", "aero/beta-deg"),
    "Cn": ("YAW", "beta_deg", "aero/beta-deg"),
}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def vector(value, label, size=3):
    if not isinstance(value, list) or len(value) != size:
        raise ValueError(f"{label} needs {size} values")
    return [number(x, label) for x in value]


def _object(value, label, required, optional=()):
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be an object")
    missing = set(required) - value.keys()
    extra = value.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"{label}: missing {sorted(missing)}, unknown {sorted(extra)}")


def validate_grid(table, row_name, column_name, *, nonnegative=False):
    _object(table, "table", (row_name, column_name, "values", "source"))
    for name in (row_name, column_name):
        axis = table[name]
        if not isinstance(axis, list) or not 2 <= len(axis) <= 200:
            raise ValueError(f"{name}: need 2–200 coordinates")
        for x in axis: number(x, name)
        if any(b <= a for a, b in zip(axis, axis[1:])):
            raise ValueError(f"{name} must increase strictly")
    values = table["values"]
    if not isinstance(values, list) or len(values) != len(table[row_name]):
        raise ValueError("Table rows do not match coordinates")
    for row in values:
        vector(row, "table row", len(table[column_name]))
        if nonnegative and min(row) < 0: raise ValueError("Drag/thrust tables must be nonnegative")
    if not isinstance(table["source"], str) or not table["source"].strip():
        raise ValueError("Every imported table needs a source")


def validate_definition(data):
    _object(data, "aircraft", ("schema_version", "kind", "id", "revision", "name", *GROUPS,
                              "envelope", "sources"), ("coefficient_maps", "thrust_map"))
    if type(data["schema_version"]) is not int or data["schema_version"] != 1 or data["kind"] != "redpoint-aircraft":
        raise ValueError("Unsupported aircraft definition")
    for key in ("id", "name"):
        if not isinstance(data[key], str) or not data[key].strip() or len(data[key]) > 200:
            raise ValueError(f"Aircraft {key} is required (up to 200 characters)")
    if type(data["revision"]) is not int or data["revision"] < 1:
        raise ValueError("Aircraft revision must be a positive integer")
    mass = data["mass"]
    _object(mass, "mass", ("mass_kg", "cg_structural_m", "inertia_body_kgm2"))
    number(mass["mass_kg"], "mass_kg", 1e-6)
    vector(mass["cg_structural_m"], "CG")
    matrix = mass["inertia_body_kgm2"]
    if not isinstance(matrix, list) or len(matrix) != 3:
        raise ValueError("Inertia needs a 3 by 3 body-axis tensor about CG")
    for row in matrix: vector(row, "inertia row")
    j = np.array(matrix)
    if not np.allclose(j, j.T, rtol=0, atol=1e-12): raise ValueError("Inertia must be symmetric")
    eig = np.linalg.eigvalsh(j)
    if eig[0] <= 1e-12 or eig[-1] > eig[0] + eig[1] + 1e-10:
        raise ValueError("Inertia must be positive definite and satisfy the principal-moment triangle inequality")
    for group in NATIVE_GROUPS + ("aerodynamics",):
        if not isinstance(data[group], dict): raise ValueError(f"{group} must be an object")
    _object(data["aerodynamics"], "aerodynamics", ("tables", "derivatives_per_rad", "control_derivatives_per_rad"))
    _object(data["sources"], "sources", GROUPS)
    for group, source in data["sources"].items():
        _object(source, group + " source", ("status", "reference"))
        if source["status"] not in ("assumed", "calculated", "measured"):
            raise ValueError("Source status must be assumed, calculated or measured")
        if not isinstance(source["reference"], str) or not source["reference"].strip():
            raise ValueError(f"{group} needs a source reference")
    envelope = data["envelope"]
    _object(envelope, "envelope", ("alpha_deg", "beta_deg", "mach", "reynolds"))
    for name, bounds in envelope.items():
        vector(bounds, name, 2)
        if bounds[0] >= bounds[1] or (name in ("mach", "reynolds") and bounds[0] < 0):
            raise ValueError(f"Invalid {name} envelope")
    maps = data.get("coefficient_maps", {})
    if not isinstance(maps, dict) or set(maps) - MAPS.keys():
        raise ValueError("Unknown aerodynamic coefficient map")
    for coef, table in maps.items():
        _, axis, _ = MAPS[coef]
        validate_grid(table, axis, "mach", nonnegative=coef == "CD")
        for key in (axis, "mach"):
            if envelope[key][0] < table[key][0] or envelope[key][1] > table[key][-1]:
                raise ValueError(f"{coef} table does not cover the declared {key} envelope")
    for axis in ("alpha_deg", "beta_deg"):
        xs = data["aerodynamics"]["tables"].get(axis, [])
        if len(xs) < 2 or envelope[axis][0] < xs[0] or envelope[axis][1] > xs[-1]:
            raise ValueError(f"Baseline tables do not cover the declared {axis} envelope")
    if data.get("thrust_map") is not None:
        table = data["thrust_map"]
        validate_grid(table, "airspeed_mps", "throttle", nonnegative=True)
        if table["airspeed_mps"][0] < 0 or table["throttle"][0] != 0 or table["throttle"][-1] != 1:
            raise ValueError("Thrust map requires nonnegative airspeed and throttle coverage 0–1")
    # Reject non-JSON values and nonfinite numbers throughout nested native inputs.
    try: json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as exc: raise ValueError("Aircraft inputs must be finite JSON values") from exc
    return data


def capture(scenario):
    """Capture effective baseline values; all sources start explicitly provisional."""
    from .model import resolve
    p, _ = resolve(scenario)
    if scenario.get("aircraft_definition"):
        return deepcopy(scenario["aircraft_definition"])
    inertia = p["mass"].get("inertia_kgm2") or p["mass_properties"]["inertia_kgm2_about_mesh_centroid"]
    # Capture what the inherited generator actually uses (only Ixz off-diagonal).
    j = [[inertia["Ixx"], 0, inertia.get("Ixz", 0)], [0, inertia["Iyy"], 0],
         [inertia.get("Ixz", 0), 0, inertia["Izz"]]]
    data = dict(schema_version=1, kind="redpoint-aircraft", id=uuid.uuid4().hex, revision=1,
                name=p["name"], mass=dict(mass_kg=p["mass"]["mass_kg"],
                    cg_structural_m=[p["_derived"]["cg_x_m"], p["mass"]["cg_y_m"], p["mass"]["cg_z_m"]],
                    inertia_body_kgm2=j),
                aerodynamics={key: deepcopy(p[key]) for key in
                    ("tables", "derivatives_per_rad", "control_derivatives_per_rad")},
                envelope=dict(alpha_deg=[p["tables"]["alpha_deg"][0], p["tables"]["alpha_deg"][-1]],
                              beta_deg=[p["tables"]["beta_deg"][0], p["tables"]["beta_deg"][-1]],
                              mach=[0, .25], reynolds=[0, 1e7]),
                sources={key: dict(status="assumed", reference="Captured effective demonstration model; verify against aircraft data")
                         for key in GROUPS})
    data.update({key: deepcopy(p[key]) for key in NATIVE_GROUPS})
    # Existing scale controls are absorbed into the captured tables.
    for coef, scale in (("CL", p["aero"].get("CL_scale", 1)), ("CD", p["aero"].get("CD0_scale", 1))):
        data["aerodynamics"]["tables"][coef] = [x * scale for x in p["tables"][coef]]
    return validate_definition(data)


def attach(scenario, definition):
    """Freeze a self-contained definition in the scenario; remove competing overrides."""
    validate_definition(definition)
    result = deepcopy(scenario)
    result["aircraft_definition"] = deepcopy(definition)
    for group in (*NATIVE_GROUPS, "mass", "mass_properties", "aero", "tables",
                  "derivatives_per_rad", "control_derivatives_per_rad"):
        result["overrides"].pop(group, None)
    return result


def apply_definition(p, data):
    validate_definition(data)
    p = deepcopy(p)
    mass = data["mass"]
    j = mass["inertia_body_kgm2"]
    p["mass"].update(mass_kg=mass["mass_kg"], cg_x_m=mass["cg_structural_m"][0],
                     cg_y_m=mass["cg_structural_m"][1], cg_z_m=mass["cg_structural_m"][2],
                     inertia_kgm2=dict(Ixx=j[0][0], Iyy=j[1][1], Izz=j[2][2], Ixz=j[0][2]))
    def shape(original, supplied, label):
        if isinstance(original, dict):
            _object(supplied, label, original.keys() - {"_src"}, ("_src",))
            for key, value in supplied.items():
                shape(original.get(key, ""), value, label+"."+key)
        elif isinstance(original, (float, int)):
            number(supplied, label)
        elif isinstance(original, str) and not isinstance(supplied, str):
            raise ValueError(f"{label} must be text")
        elif isinstance(original, list):
            if not isinstance(supplied, list) or not supplied: raise ValueError(f"{label} needs values")
            for value in supplied: shape(original[0], value, label)
    for group in NATIVE_GROUPS:
        shape(p[group], data[group], group)
        p[group] = deepcopy(data[group])
    for group, values in data["aerodynamics"].items():
        shape(p[group], values, group)
        p[group] = deepcopy(values)
    # These inputs become rates, coefficients and division operands in the FDM.
    for name in ("aileron", "elevator", "rudder"):
        actuator = p["controls"][name]
        number(actuator["max_deg"], name + " travel", 1e-6, 90)
        number(actuator["rate_deg_s"], name + " rate", 1e-6)
    pwm = p["controls"]["servo_pwm"]
    if not 0 < pwm["min"] < pwm["center"] < pwm["max"]:
        raise ValueError("Expected increasing servo PWM limits")
    contact = p["ground_contacts"]
    number(contact["spring_n_per_m"], "contact stiffness", 1e-9)
    for field in ("damping_n_s_per_m", "dynamic_friction", "static_friction"):
        number(contact[field], field, 0)
    names = [point["name"] for point in contact["points"]]
    if any(not s.strip() for s in names) or len(names) != len(set(names)):
        raise ValueError("Contact points need unique names")
    prop = p["propulsion"]
    number(prop["spool_time_const_s"], "engine response time", 1e-9)
    number(prop["static_thrust_n"], "static thrust", 0)
    number(prop["exit_velocity_mps"], "exit speed", 1e-9)
    for field in ("installed_factor",): number(prop[field], field, 0, 1)
    curve = prop["throttle_to_thrust"]
    if (len(curve["throttle"]) != len(curve["fraction"]) or len(curve["throttle"]) < 2
            or curve["throttle"][0] != 0 or curve["throttle"][-1] != 1
            or any(b <= a for a,b in zip(curve["throttle"], curve["throttle"][1:]))
            or any(x < 0 for x in curve["fraction"])):
        raise ValueError("Invalid throttle-to-thrust curve")
    for point in p["ground_contacts"]["points"]: vector(point["pos"], "Contact position")
    vector(prop["position_m"], "Thrust position")
    p["aero"].update(CL_scale=1., CD0_scale=1.)
    return p


def grid_xml(table, row_name, col_name, row_property, col_property):
    element = ET.Element("table")
    ET.SubElement(element, "independentVar", lookup="row").text = row_property
    ET.SubElement(element, "independentVar", lookup="column").text = col_property
    rows = [" ".join(format(x, ".17g") for x in table[col_name])]
    rows += [" ".join(format(x, ".17g") for x in [v, *vals])
             for v, vals in zip(table[row_name], table["values"])]
    ET.SubElement(element, "tableData").text = "\n" + "\n".join(rows) + "\n"
    return element


def adapt_xml(xml, data):
    """Extend generated XML without altering the pinned source snapshot."""
    root = ET.fromstring(xml)
    mass = root.find("mass_balance")
    mass.set("negated_crossproduct_inertia", "true")
    j = data["mass"]["inertia_body_kgm2"]
    # JSBSim 1.3.3 ReadInertiaMatrix: [[ixx,-ixy,ixz],[-ixy,iyy,-iyz],[ixz,-iyz,izz]].
    for name, value in (("ixx", j[0][0]), ("iyy", j[1][1]), ("izz", j[2][2]),
                        ("ixy", -j[0][1]), ("ixz", j[0][2]), ("iyz", -j[1][2])):
        element = mass.find(name)
        if element is None: element = ET.SubElement(mass, name)
        # The engine's KG*M2 conversion is rounded; convert explicitly in this adapter.
        element.set("unit", "SLUG*FT2")
        element.text = format(value / 1.3558179483314004, ".17g")
    for coef, table in data.get("coefficient_maps", {}).items():
        axis, row_name, prop = MAPS[coef]
        parent = root.find(f"aerodynamics/axis[@name='{axis}']/function/product/sum")
        original = parent.find("table")
        parent.remove(original)
        parent.insert(0, grid_xml(table, row_name, "mach", prop, "velocities/mach"))
    if data.get("thrust_map"):
        function = root.find("flight_control/channel[@name='Throttle']/fcs_function/function")
        function.clear()
        product = ET.SubElement(function, "product")
        ET.SubElement(product, "value").text = str(1 / 4.4482216)
        # A dedicated SI property avoids table-axis conversions and rounding.
        prop = ET.Element("fcs_function", name="skyfall/airspeed-mps")
        f = ET.SubElement(prop, "function"); mul = ET.SubElement(f, "product")
        ET.SubElement(mul, "property").text = "velocities/vt-fps"
        ET.SubElement(mul, "value").text = "0.3048"
        channel = root.find("flight_control/channel[@name='Throttle']")
        channel.insert(1, prop)
        product.append(grid_xml(data["thrust_map"], "airspeed_mps", "throttle",
                                "skyfall/airspeed-mps", "propulsion/edf-throttle"))
    return ET.tostring(root, encoding="unicode")


def envelope_violations(data, *, alpha_deg, beta_deg, mach, reynolds, airspeed_mps):
    values = dict(alpha_deg=alpha_deg, beta_deg=beta_deg, mach=mach, reynolds=reynolds)
    issues = [f"{key}={value:.6g} outside {data['envelope'][key]}"
              for key, value in values.items()
              if not math.isfinite(value) or not data["envelope"][key][0] <= value <= data["envelope"][key][1]]
    if data.get("thrust_map"):
        xs = data["thrust_map"]["airspeed_mps"]
        if not xs[0] <= airspeed_mps <= xs[-1]: issues.append("Airspeed outside installed thrust map")
    return issues


def load_definition(path):
    if Path(path).stat().st_size > 4_000_000: raise ValueError("Aircraft definition exceeds 4 MB")
    return validate_definition(json.loads(Path(path).read_text(encoding="utf-8-sig")))
