"""Compile optional engineering evidence before a flight, never in its tick loop.

Inputs are explicit native-model mappings, not raw CAD/CFD/FEA readers. Hashes
bind supplied JSON and effective aircraft values, not authenticity or accuracy.
"""
from copy import deepcopy
import json
from pathlib import Path

from .scenario import number
from .aircraft_definition import GROUPS, _object, attach, capture, digest, validate_definition

DOMAINS = {
    "cad": {"mass", "reference"},
    "aero": {"aerodynamics", "coefficient_maps", "envelope"},
    "structures": {"mass"},
    "actuation": {"controls"},
    "contacts": {"ground_contacts"},
    "engine": {"propulsion", "thrust_map"},
    "stability": {"aero_ref_x_m", "neutral_point_x_m"},
}
LIMITATIONS = [
    "Imported/calculated/measured labels are source declarations, not aircraft validation.",
    "Raw CAD geometry and structural results do not create aerodynamic coefficients.",
    "Structural evidence does not enable flexible-body, aeroelastic or failure dynamics.",
    "Missing capabilities retain the captured baseline, including its assumptions.",
    "Compilation is offline; live flight uses only the frozen native aircraft definition.",
]


def _text(value, label):
    if not isinstance(value, str) or not value.strip() or len(value) > 4000:
        raise ValueError(f"{label} needs nonempty text (up to 4000 characters)")


def validate_bundle(bundle):
    _object(bundle, "engineering inputs", ("schema_version", "kind", "configuration_id", "inputs"))
    if type(bundle["schema_version"]) is not int or bundle["schema_version"] != 1 or bundle["kind"] != "redpoint-engineering-inputs":
        raise ValueError("Unsupported engineering input bundle")
    _text(bundle["configuration_id"], "configuration_id")
    _object(bundle["inputs"], "inputs", (), DOMAINS)
    for domain, item in bundle["inputs"].items():
        _object(item, domain, ("source",), (*DOMAINS[domain], "evidence", "configuration_id"))
        if "configuration_id" in item and item["configuration_id"] != bundle["configuration_id"]:
            raise ValueError(f"{domain} configuration_id differs from the bundle")
        _object(item["source"], domain + " source", ("status", "reference"))
        if item["source"]["status"] not in ("assumed", "calculated", "measured"):
            raise ValueError("Source status must be assumed, calculated or measured")
        _text(item["source"]["reference"], domain + " source reference")
        if "evidence" in item: _text(item["evidence"], domain + " evidence")
        supplied = set(item) & DOMAINS[domain]
        if not supplied and "evidence" not in item:
            raise ValueError(f"{domain} needs a native mapping or evidence")
        if "coefficient_maps" in item and (not isinstance(item["coefficient_maps"], dict) or not item["coefficient_maps"]):
            raise ValueError("coefficient_maps needs at least one native coefficient table")
        if domain == "aero" and supplied and "envelope" not in item:
            raise ValueError("Mapped aerodynamic inputs require an explicit validity envelope")
        if domain in ("engine", "stability") and supplied and supplied != DOMAINS[domain]:
            raise ValueError(f"{domain} requires the complete paired inputs")
        if domain == "engine" and supplied and not isinstance(item["thrust_map"], dict):
            raise ValueError("Engine mapping needs installed thrust in N versus airspeed and throttle")
        if domain == "stability":
            for name in supplied:
                number(item[name], name)
        if domain == "aero" and supplied == {"envelope"}:
            raise ValueError("An envelope alone is not an aerodynamic mapping")
    try:
        json.dumps(bundle, allow_nan=False)
    except (ValueError, TypeError) as exc:
        raise ValueError("Engineering inputs must contain finite JSON values") from exc
    return bundle


def _compose(base, bundle):
    validate_definition(base)
    validate_bundle(bundle)
    definition = deepcopy(base)
    owners = {}
    for domain, item in bundle["inputs"].items():
        for field in sorted(set(item) & DOMAINS[domain]):
            if field in owners:
                raise ValueError(f"Conflicting {field} mappings from {owners[field]} and {domain}; select one explicitly")
            owners[field] = domain
            if domain == "stability":
                continue  # Apply datum overrides after CAD, independent of JSON key order.
            definition[field] = deepcopy(item[field])
            group = field
            if group in GROUPS:
                definition["sources"][group] = deepcopy(item["source"])
        # A replacement set of baseline tables must not leave stale Mach maps active.
        if domain == "aero" and "aerodynamics" in item and "coefficient_maps" not in item:
            definition.pop("coefficient_maps", None)
    for field in DOMAINS["stability"]:
        if field in owners:
            definition["reference"][field] = bundle["inputs"]["stability"][field]
    # Imported aero must not expand coverage of the baseline channels it retains.
    if "envelope" in owners:
        for axis, bounds in definition["envelope"].items():
            old = base["envelope"][axis]
            if bounds[0] < old[0] or bounds[1] > old[1]:
                raise ValueError(f"Imported {axis} envelope must stay within captured baseline coverage; retained derivatives are not qualified beyond it")
    definition["revision"] += 1
    validate_definition(definition)
    return definition, owners


def compile_inputs(scenario, bundle, *, design=None):
    """Return a new scenario; ambiguity or invalid mappings leave input unchanged."""
    from .model import resolve
    validate_bundle(bundle)
    if design is not None:
        _object(design,'design identity',('id','revision','sha256'))
        for key in ('id','revision'):_text(design[key],key)
        pin=design['sha256']
        if not isinstance(pin,str) or len(pin)!=64 or any(c not in '0123456789abcdef' for c in pin):
            raise ValueError('Bind a hashed design before importing project engineering inputs')
        if bundle['configuration_id']!='redpoint-design:'+digest(design):
            raise ValueError('Engineering configuration_id does not match the active design identity/revision/hash')
    validate_snapshot(scenario)
    previous = scenario.get("engineering_inputs")
    if previous is not None:
        old = previous["bundle"]
        if old["configuration_id"] != bundle["configuration_id"]:
            raise ValueError("configuration_id differs from the frozen aircraft; start from a separate baseline scenario")
        # Do not let evidence-only updates silently relabel previously mapped hardware.
        for name in ("engine", "contacts", "actuation", "stability"):
            if (name in bundle["inputs"] and DOMAINS[name].intersection(old["inputs"].get(name, {}))
                    and not DOMAINS[name].intersection(bundle["inputs"][name])):
                raise ValueError(f"Cannot replace active {name} inputs with evidence alone")
        # Preserve earlier source evidence when augmenting the same configuration.
        bundle = deepcopy(bundle)
        bundle["inputs"] = {**deepcopy(old["inputs"]), **bundle["inputs"]}
    base = capture(scenario)
    definition, _ = _compose(base, bundle)
    result = attach(scenario, definition)
    result.pop("engineering_inputs", None)
    # Full native shape, units, physical constraints and generated XML validation.
    resolve(result)
    result["engineering_inputs"] = dict(
        schema_version=1, bundle=deepcopy(bundle), baseline=base,
        bundle_sha256=digest(bundle), aircraft_sha256=digest(definition))
    return result


def validate_snapshot(scenario):
    snapshot = scenario.get("engineering_inputs")
    if snapshot is None: return
    _object(snapshot, "engineering input snapshot", ("schema_version", "bundle", "baseline", "bundle_sha256", "aircraft_sha256"))
    if type(snapshot["schema_version"]) is not int or snapshot["schema_version"] != 1:
        raise ValueError("Unsupported engineering input snapshot")
    expected, _ = _compose(snapshot["baseline"], snapshot["bundle"])
    if (digest(snapshot["bundle"]) != snapshot["bundle_sha256"] or
            digest(expected) != snapshot["aircraft_sha256"] or
            digest(scenario.get("aircraft_definition")) != snapshot["aircraft_sha256"]):
        raise ValueError("Engineering inputs differ from the frozen aircraft; recompile before flight")


def fidelity_report(scenario):
    validate_snapshot(scenario)
    snapshot = scenario.get("engineering_inputs")
    if snapshot is None:
        return dict(status="uncompiled", aircraft_accuracy="unvalidated", components=[], limitations=LIMITATIONS[:])
    bundle = snapshot["bundle"]
    definition, owners = _compose(snapshot["baseline"], bundle)
    components = []
    for group in GROUPS:
        # Tables may be imported while derivatives remain baseline: report separately below.
        owner = owners.get(group)
        components.append(dict(capability=group, mode="mapped" if owner else "baseline",
                               domain=owner, source=deepcopy(definition["sources"][group])))
    for field in ("thrust_map", "aero_ref_x_m", "neutral_point_x_m"):
        if field in owners:
            owner = owners[field]
            components.append(dict(capability=field, mode="mapped", domain=owner,
                                   source=deepcopy(bundle["inputs"][owner]["source"])))
    for coef in sorted(definition.get("coefficient_maps", {})):
        components.append(dict(capability="coefficient_map." + coef,
            mode="mapped" if "coefficient_maps" in owners else "baseline",
            domain=owners.get("coefficient_maps"),
            source=dict(reference=definition["coefficient_maps"][coef]["source"])))
    return dict(status="compiled", configuration_id=bundle["configuration_id"],
        aircraft_accuracy="unvalidated", aircraft_sha256=snapshot["aircraft_sha256"],
        bundle_sha256=snapshot["bundle_sha256"], components=components,
        evidence={k: dict(source=deepcopy(v["source"]), evidence=v.get("evidence"),
                          mapped_fields=sorted(set(v) & DOMAINS[k])) for k, v in bundle["inputs"].items()},
        envelope=deepcopy(definition["envelope"]), limitations=LIMITATIONS[:])


def load_bundle(path):
    from .producer_inputs import read, decode, load_mapping
    candidate = decode(read(path, 4_000_000))
    if isinstance(candidate, dict) and candidate.get('kind') == 'redpoint-producer-mapping':
        return load_mapping(path)
    return validate_bundle(candidate)
