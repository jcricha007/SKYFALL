"""Bring a chosen HELIX revision into SKYFALL without opening its external resources."""
from __future__ import annotations

from copy import deepcopy
import hashlib
from pathlib import Path
import os
import re
import sys
from tempfile import TemporaryDirectory

from . import aircraft_project as aircraft
from .airframe_link import load_pair
from .helix_properties import identity, properties
from .helix_revision import design_document, encoded, refresh_design_document
from .producer_inputs import decode, read
from .scenario import default_scenario, number
from .scenario_capsule import local
from .valinor_bundle import NATIVE

DESIGN = "helix-shared-revision"
VISUAL = ("aircraft.step", "aircraft.stl", "aircraft.visual.json")


def _producer():
    # Only local operator configuration may select the trusted producer.
    root = os.getenv("SKYFALL_HELIX_ROOT") or os.getenv("REDPOINT_HELIX_ROOT")
    if root:
        if not Path(root).is_absolute():
            raise ValueError("SKYFALL_HELIX_ROOT must be an absolute HELIX checkout path.")
        sources = local(root) / "software/prism/src"
        if not (sources / "helix/skyfall.py").is_file():
            raise ValueError("Invalid HELIX checkout.")
        if str(sources) not in sys.path:
            sys.path.insert(0, str(sources))
    try:
        from helix.skyfall import build_aircraft_geometry, load_project_document
    except ImportError as error:
        raise ValueError("Install HELIX or set SKYFALL_HELIX_ROOT to read native designs.") from error
    return build_aircraft_geometry, load_project_document


def load_design(source, *, expected=None, host_transfer=False):
    path = local(source)
    raw = read(path, 32 << 20)
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("HELIX document changed in transfer.")
    obj = decode(raw)
    if not isinstance(obj, dict):
        raise ValueError("Choose a HELIX aircraft or shared design.")
    if host_transfer and (not expected or set(obj) != {"design", "source", "mode", "files"}
                          or obj["mode"] not in ("--conditions", "--flight")):
        raise ValueError("Expected a pinned HELIX flight transfer.")
    if obj.get("format") == "prism-project":
        if len(raw) > 16 << 20 or obj.get("format_version") != 1:
            raise ValueError("Expected a v1 HELIX document up to 16 MiB.")
        build, parse = _producer()
        # Match VALINOR's HELIX exporter. Removing lineage or results changes the
        # captured snapshot even though the geometry revision stays the same.
        project = parse(obj, source_path=path, verify_external_inputs=False)
        refs = build(project).metadata["reference_quantities"]
        doc = design_document(project, refs)
    elif set(obj) == {"design", "source", "mode", "files"}:
        # A HELIX export contains the captured revision plus separate file pins.
        # Never resolve a path or choose an executable using a field from the envelope.
        if (obj["mode"] not in ("--conditions", "--flow", "--structure", "--flight") or
                not isinstance(obj["source"], str) or not re.fullmatch("[0-9a-f]{64}", obj["source"]) or
                not isinstance(obj["files"], dict) or not isinstance(obj["design"], dict)):
            raise ValueError("Invalid HELIX handoff envelope.")
        doc = refresh_design_document(obj["design"])
    else:
        doc = refresh_design_document(obj)
    properties(doc)
    return doc


def export_flight(source, destination):
    """Run in the HELIX CAD environment to prepare a single pinned visual handoff."""
    path, dest = local(source), local(destination)
    if dest.exists() or path.suffix.lower() not in (".helix", ".prism"):
        raise ValueError("Choose a native HELIX file and a new destination directory.")
    raw = read(path, 16 << 20)
    data = decode(raw)
    if not isinstance(data, dict) or data.get("format") != "prism-project":
        raise ValueError("Expected a native HELIX design.")
    source_pin = hashlib.sha256(raw).hexdigest()
    design = load_design(path, expected=source_pin)
    from prism.redpoint_geometry import export_pair
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "flight"
        stage.mkdir()
        step = stage / VISUAL[0]
        export_pair(deepcopy(design["project"]), step, lambda msg: print(msg, file=sys.stderr))
        load_pair(step, design["project"])
        pins = {name: aircraft._file_hash(stage / name) for name in VISUAL}
        packet = encoded(dict(mode="--flight", design=design, source=source_pin, files=pins))
        (stage / "design.json").write_bytes(packet)
        stage.rename(dest)
    return dict(sha256=hashlib.sha256(packet).hexdigest(), source=source_pin,
                revision=design["revision"], files=pins)


def receive_transfer(folder, expected, current, directory):
    """Accept fixed HELIX transfer filenames after the host pins design.json."""
    header = local(Path(folder) / "design.json")
    design = load_design(header, expected=expected, host_transfer=True)
    raw = read(header, 32 << 20)
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("HELIX transfer changed during review.")
    packet = decode(raw)
    visual = packet["mode"] == "--flight"
    if set(packet["files"]) != (set(VISUAL) if visual else set()):
        raise ValueError("Expected a matched STEP, STL and visual manifest for a flight transfer.")
    key = identity(design)
    updating = current["design"] != key
    if not updating and not visual and any(a["role"] == DESIGN for a in current["assets"]):
        return current, restore_link(current, directory)
    scenarios = current.get("scenarios", {"Default": current["scenario"]})
    if updating and any(s.get("engineering_inputs") or s.get("aircraft_definition") for s in scenarios.values()):
        raise ValueError("Start a new aircraft to change designs while keeping reviewed inputs on their original revision.")
    if updating and current["design"]["sha256"] and current["design"]["id"] != key["id"]:
        raise ValueError("Use a new aircraft to link a different HELIX design.")
    links = {}
    for asset in current["assets"]:
        if asset["role"] == "helix-field-links":
            data = read(local(Path(directory) / asset["path"]), 65536)
            if hashlib.sha256(data).hexdigest() != asset["sha256"]:
                raise ValueError("Saved HELIX field bindings changed.")
            links = decode(data)
    candidate = aircraft.revise(current, design=key)
    candidate["assets"] = [a for a in candidate["assets"] if a["role"] not in
                            (DESIGN, "helix-visual", "helix-field-links")]
    _attach(candidate, directory, encoded(design), "design.json", DESIGN)
    if visual:
        for name, limit in zip(VISUAL, [224 << 20, 32 << 20, 4096]):
            data = read(local(header.with_name(name)), limit)
            if hashlib.sha256(data).hexdigest() != packet["files"][name]:
                raise ValueError("HELIX visual file changed.")
            _attach(candidate, directory, data, name, "helix-visual")
    if not isinstance(links, dict):
        raise ValueError("Invalid HELIX field bindings.")
    seeded = {}
    for name, scenario in scenarios.items():
        # Do not let a new design inherit prior model tables. Only retain explicit
        # scalar flight overrides from the compatible, uncalibrated scenario.
        base = candidate.get("scenarios", {"Default": candidate["scenario"]})[name]
        for group, field in (("mass", "mass_kg"), ("propulsion", "static_thrust_n")):
            values = scenario["overrides"].get(group, {})
            if field in values:
                base["overrides"].setdefault(group, {})[field] = values[field]
        values = links.get(name, {})
        if not isinstance(values, dict):
            raise ValueError("Invalid HELIX scenario bindings.")
        seeded[name] = seed(base, design, values)
        links[name] = values
    if candidate["schema_version"] == 2:
        candidate["scenarios"] = seeded
    candidate["scenario"] = deepcopy(seeded[candidate.get("active_scenario", "Default")])
    data = encoded({name: links[name] for name in seeded})
    _attach(candidate, directory, data, "fields-" + hashlib.sha256(data).hexdigest()[:16] + ".json",
            "helix-field-links")
    aircraft.validate(candidate)
    return candidate, restore_link(candidate, directory)


def seed(scenario, doc, links=None):
    """Seed only unset launch, mass and installed thrust fields, retaining manual overrides."""
    result = deepcopy(scenario)
    project = doc["project"]
    overrides = result["overrides"]
    incoming = {}
    launch = project.get("flight_condition", {}).get("launch_speed_m_s")
    if launch is not None:
        incoming["launch"] = ("exit_speed_mps", number(launch, "launch speed", 1e-9))
    if not result.get("aircraft_definition"):
        mass = project.get("aircraft", {}).get("design_mass_kg")
        power = project.get("propulsion", {})
        if mass is not None:
            incoming["mass"] = ("mass_kg", number(mass, "mass", 1e-9))
        if power.get("static_thrust_n") is not None:
            thrust = (number(power["static_thrust_n"], "thrust", 1e-9)
                      * number(power.get("engine_count", 1), "engine count", 1)
                      * number(power.get("installed_thrust_factor", 1), "installed factor", 0))
            incoming["propulsion"] = ("static_thrust_n", thrust)
    for group, (field, value) in incoming.items():
        current = overrides.setdefault(group, {})
        stored = links.get(group) if links else None
        if field in current and (not stored or current[field] != stored):
            if links is not None:
                links.pop(group, None)
            continue
        current[field] = value
        if links is not None:
            links[group] = value
    return result


def _attach(doc, directory, data, name, role):
    pin = hashlib.sha256(data).hexdigest()
    rel = "assets/helix/" + doc["design"]["sha256"] + "/" + name
    path = aircraft._asset_destination(directory, rel)
    path.parent.mkdir(exist_ok=True, parents=True)
    if path.exists():
        if aircraft._file_hash(path) != pin:
            raise ValueError("A different HELIX revision already occupies this path.")
    else:
        with path.open("xb") as stream:
            stream.write(data)
    doc["assets"].append(dict(path=rel, sha256=pin, role=role))


def linked_project(design, directory, *, geometry=None):
    """Bind the source, leaving the existing property review step explicit."""
    design = refresh_design_document(design)
    key = identity(design)
    name = str(design["project"].get("project", {}).get("name") or "HELIX aircraft")[:200]
    doc = aircraft.create(name, seed(default_scenario(), design), design_id=key["id"],
                          design_revision=key["revision"], design_sha256=key["sha256"])
    _attach(doc, directory, encoded(design), "design.json", DESIGN)
    if geometry is not None:
        path = local(geometry)
        load_pair(path, design["project"])
        for filename, limit in zip(VISUAL, [224 << 20, 32 << 20, 4096]):
            _attach(doc, directory, read(local(path.with_name(filename)), limit), filename, "helix-visual")
        restore_link(doc, directory)
    return aircraft.validate(doc)


def restore_link(doc, directory):
    assets = doc["assets"]
    designs = [a for a in assets if a["role"] == DESIGN]
    if not designs:
        return None, None
    if len(designs) != 1:
        raise ValueError("Expected one linked HELIX revision.")
    aircraft.verify_assets(doc, directory)
    path = Path(directory) / designs[0]["path"]
    design = refresh_design_document(decode(read(path, 32 << 20)))
    if identity(design) != doc["design"]:
        # A deliberate native rebind may retain an earlier design as evidence.
        return None, None
    properties(design)
    meshes = {Path(directory) / a["path"] for a in assets if a["role"] == "helix-visual"}
    if not meshes:
        return design, None
    if meshes != {path.with_name(filename) for filename in VISUAL}:
        raise ValueError("Incomplete HELIX geometry files.")
    step = path.with_name(VISUAL[0])
    load_pair(step, design["project"])
    return design, step


def import_design(source, destination, *, expected=None, geometry=None):
    design = load_design(source, expected=expected)
    dest = local(destination)
    if dest.exists():
        raise FileExistsError("Choose a new aircraft directory.")
    with TemporaryDirectory(dir=dest.parent) as temp:
        stage = Path(temp) / "flight"
        stage.mkdir()
        doc = linked_project(design, stage, geometry=geometry)
        aircraft.save(stage / NATIVE, doc)
        stage.rename(dest)
    return dict(aircraft=str(dest / NATIVE), design=doc["design"], references=design["references"],
                geometry=geometry is not None, physical="not_assessed")
