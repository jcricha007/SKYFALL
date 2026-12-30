"""A complete mass set for one specific installation. SHA pins identify revisions only."""
from copy import deepcopy

from .aircraft_definition import _object
from .heli_dynamics import model_id
from . import rotary

SCHEMA = "skyfall-heli-mass/1"
MASS = ("mass_kg", "cg_mm", "inertia_frd_kg_m2")
DEPENDENT = ("group_mass_kg", "parked_inertia_frd_kg_m2", "status")


def worksheet(model):
    rotary.validate(model)
    if "mass_calibration" in model:
        raise ValueError("Use the original rotor model to export a mass worksheet.")
    return dict(schema=SCHEMA, model_sha256=model_id(model), source="", basis="",
                mass_kg=None, cg_mm=[None]*3, inertia_frd_kg_m2=[[None]*3 for _ in range(3)])


def _check(record, original):
    _object(record, "mass calibration", ("schema", "model_sha256", "source", "basis", *MASS))
    if record["schema"] != SCHEMA or record["model_sha256"] != model_id(original):
        raise ValueError("Mass calibration is for another aircraft or revision.")
    source = record["source"]
    if not isinstance(source, str) or not source.strip() or not source.isprintable() or len(source) > 240:
        raise ValueError("Supply a short source reference for all three mass properties.")
    if record["basis"] not in ("estimated", "measured"):
        raise ValueError("Declare the mass basis as estimated or measured.")
    rotary.validate({k: record[k] for k in MASS}, partial=True)


def verify(model):
    """Recompute the original revision when a calibrated case is reopened."""
    note = model["mass_calibration"]
    _object(note, "mass history", ("record", "original"))
    _object(note["original"], "original properties", MASS, DEPENDENT)
    original = {k: v for k, v in model.items() if k not in ("mass_calibration", *DEPENDENT)}
    original.update(note["original"])
    rotary.validate(original)
    _check(note["record"], original)
    if (any(model.get(k) != note["record"][k] for k in MASS)
            or "group_mass_kg" in model or "parked_inertia_frd_kg_m2" in model
            or model.get("status") != "estimated-unvalidated"):
        raise ValueError("Mass calibration no longer matches the active properties.")


def apply(model, record):
    if "mass_calibration" in model:
        raise ValueError("Reopen the original rotor model before replacing a mass calibration.")
    if not all(k in model for k in (*MASS, "rotors", "map_density_kg_m3", "stl_sha256")):
        raise ValueError("Load a complete rotary aircraft before applying a mass calibration.")
    rotary.validate(model)
    _check(record, model)
    result = deepcopy(model)
    # Rebuild plant limits against the new revision. Never imply that old group
    # totals or the original parked tensor describe the new flight properties.
    result.pop("plant", None)
    before = {k: result.pop(k) for k in (*MASS, *DEPENDENT) if k in result}
    result["mass_calibration"] = dict(record=deepcopy(record), original=before)
    result.update({k: deepcopy(record[k]) for k in MASS})
    result["status"] = "estimated-unvalidated"
    rotary.validate(result)
    return result
