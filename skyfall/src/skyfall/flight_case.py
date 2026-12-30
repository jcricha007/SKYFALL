"""Resolve producer data into a reviewable draft, then freeze one deployable case."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field, asdict
from pathlib import Path

from . import heli_calibration
from . import articulation, aircraft_definition, aircraft_project, helix_exchange, helix_properties, rotary
from .heli_dynamics import FEEDBACK, GOVERNED, SCHEMA, validate_plant
from .airframe_link import load_pair
from .engineering_inputs import compile_inputs
from .flight_cad import dragonfly_cad, dragonfly_handoff, helix_cad, pin, read_mesh, validate_mesh
from .model import prepare, resolve, write_json
from .producer_inputs import (anvil_participation_evidence, decode, read, load_mapping,
                              whisper_report_evidence)
from .scenario import default_scenario, number, validate_scenario
from .visual_identity import sha256

VULCAN_STL_SHA256 = "cbe534cc38e3cea7ec0e87c07787f8f059d36151ab3d7be99dd54bef95012eb3"
FIXED = "Fixed wing"
ROTARY = "Rotary wing"
MISSION = "ArduPlane mission"
CHECK = "SITL connection"
TRIM = "JSBSim trim flight"
FREEFLIGHT = "Freeflight"
FIXED_PROFILES = (TRIM, FREEFLIGHT, MISSION, CHECK)
ROTOR_PROFILES = (rotary.ASSISTED, rotary.CLIMB, rotary.RELEASE, GOVERNED, FEEDBACK)


@dataclass(frozen=True)
class Parameter:
    label: str
    value: str
    source: str
    state: str


class MassChoiceRequired(ValueError):
    """The operator must choose which complete set to retain."""


def display(values):
    if isinstance(values, (list, tuple)):
        return ", ".join(f"{v:.5g}" for v in values)
    return f"{values:.6g}" if type(values) in (float, int) else str(values)


def no_commands(scenario):
    clean = deepcopy(scenario)
    for name in ("sitl_executable", "viewer_command", "mission_planner_command", "native_setup",
                 "viewer_status", "require_viewer"):
        clean.pop(name, None)
    clean.update(sitl_terrain=False)
    return clean


@dataclass
class Draft:
    kind: str
    name: str = ""
    mesh: bytes | None = None
    scenario: dict = field(default_factory=default_scenario)
    rotor: dict = field(default_factory=dict)
    origins: dict = field(default_factory=dict)
    pins: dict = field(default_factory=dict)
    helix: dict | None = None
    evidence: dict = field(default_factory=dict)
    trim_speed_mps: float = 25.
    parts: dict | None = None

    def __post_init__(self):
        if self.kind not in (FIXED, ROTARY):
            raise ValueError("Select fixed or rotary wing.")

    def with_helix(self, design, asset=None):
        if self.kind != FIXED:
            raise ValueError("HELIX requires Fixed wing.")
        result = deepcopy(self)
        if result.helix is not None and result.helix["snapshot"] != design["snapshot"]:
            raise ValueError("Load the new HELIX aircraft first to clear old solver inputs.")
        if asset is not None:
            result.mesh = validate_mesh(asset.binary)
            result.pins["HELIX STEP"] = asset.step_hash
        result.helix = deepcopy(design)
        result.name = design["project"].get("project", {}).get("name") or result.name or "HELIX"
        result.pins["HELIX"] = design["snapshot"]
        _, mass = helix_properties.properties(design)
        seeded = {}
        base = helix_exchange.seed(result.scenario, design, links=seeded)
        result.scenario = helix_properties.review_helix(base, design)
        result.origins["reference"] = "HELIX"
        if mass and "mass" in result.scenario["engineering_inputs"]["bundle"]["inputs"]["cad"]:
            result.origins["mass"] = "HELIX"
        elif "mass" in result.scenario["engineering_inputs"]["bundle"]["inputs"].get("structures", {}):
            result.origins.setdefault("mass", "Structures")
        elif "mass" in seeded:
            result.origins["mass_kg"] = "HELIX"
        if "propulsion" in seeded:
            result.origins["propulsion"] = "HELIX"
        return result

    def with_input(self, path, *, replace_helix_mass=False):
        path = Path(path)
        raw = read(path, 32 << 20)
        csv = path.suffix.lower() == ".csv"
        data = {} if csv else decode(raw)
        if not isinstance(data, dict):
            raise ValueError("Expected a producer JSON object.")
        result = deepcopy(self)
        if data.get("schema") == articulation.SCHEMA:
            if not self.mesh:
                raise ValueError("Load CAD before adding a visual part mapping.")
            result.parts = articulation.checked(data, self.mesh, self.kind == ROTARY)
        elif self.kind == ROTARY:
            if data.get("schema") == heli_calibration.SCHEMA:
                if not self.mesh or self.rotor.get("stl_sha256") != pin(self.mesh):
                    raise ValueError("Load the corresponding rotary CAD and model first.")
                result.rotor = heli_calibration.apply(self.rotor, data)
            elif data.get("schema") == SCHEMA:
                rotary.validate(result.rotor)
                result.rotor["plant"] = validate_plant(data, result.rotor)
            elif data.get("format") in ("dragonfly.mass-report/1", "dragonfly.mass-report/2"):
                if data.get("complete") is not True or data["assigned"] != data["count"]:
                    raise ValueError("Incomplete DRAGONFLY mass ledger. A subtotal cannot replace total mass.")
                if result.rotor.get("inertia_frd_kg_m2") is not None:
                    raise ValueError("Load a matching full DRAGONFLY model to replace its coupled mass, CG and inertia.")
                result.rotor.update(mass_kg=number(data["total_mass_g"], "Mass", .001)*.001,
                                    cg_mm=rotary.vector(data["cg_mm"], "CG").tolist())
                result.origins["mass"] = "DRAGONFLY"
            elif data.get("schema") in ("df01-skyfall/1", "skyfall-rotary/1"):
                if self.mesh is None or data["stl_sha256"] != pin(self.mesh):
                    raise ValueError("Rotary data does not match the selected CAD mesh.")
                if data["schema"] == "df01-skyfall/1":
                    data, _, _ = dragonfly_handoff(path)
                rotary.validate(data, partial=data["schema"] == "skyfall-rotary/1")
                result.rotor = data
                result.origins["mass"] = "DRAGONFLY" if data["schema"] == "df01-skyfall/1" else "Rotor model"
            else:
                raise ValueError("Choose a DRAGONFLY mass report or a matching rotary model.")
        elif csv or data.get("renderer_schema") == "whisper-static-report-v1":
            if not self.mesh:
                raise ValueError("Select the aircraft CAD before adding solver evidence.")
            # A modal participation report or one flow point cannot replace a
            # whole mass tensor or a bounded multi-point aerodynamic model.
            source, reader, domain = (("ANVIL", anvil_participation_evidence, "structures") if csv else
                                      ("WHISPER", whisper_report_evidence, "aero"))
            item = reader(path, "display-mesh:" + pin(self.mesh))["inputs"][domain]
            result.evidence[source] = item["evidence"]
        elif data.get("kind") in ("redpoint-producer-mapping", "redpoint-engineering-inputs"):
            bundle = load_mapping(path) if data["kind"] == "redpoint-producer-mapping" else data
            design = helix_properties.identity(result.helix)
            old = result.scenario.get("engineering_inputs", {}).get("bundle", {})
            cad = old.get("inputs", {}).get("cad", {})
            incoming = bundle.get("inputs", {})
            conflict = (design and "mass" in cad and "cad" not in incoming and
                        "mass" in incoming.get("structures", {}))
            if conflict:
                bundle = deepcopy(bundle)
                retained = deepcopy(cad)
                del retained["mass"]
                bundle["inputs"]["cad"] = retained
            if not design and set(incoming) & {"actuation", "engine", "contacts", "stability"}:
                if not self.mesh or bundle.get("configuration_id") != "display-mesh:" + pin(self.mesh):
                    raise ValueError("Bind installed inputs to the active display mesh or HELIX revision.")
            compiled = compile_inputs(result.scenario, bundle, design=design)
            if conflict and not replace_helix_mass:
                raise MassChoiceRequired("Replace the HELIX mass, CG and inertia with the structural mapping?")
            result.scenario = compiled
            for domain, group in incoming.items():
                for name in ("reference", "mass", "aerodynamics", "coefficient_maps", "controls",
                             "ground_contacts", "propulsion", "thrust_map", "aero_ref_x_m", "neutral_point_x_m"):
                    if name in group:
                        result.origins[name] = (data.get("producer") or (domain.upper() if domain in
                                                ("aero", "structures", "cad") else group["source"]["reference"]))
                        if group["source"]["status"] == "assumed":
                            result.origins[name] = "Assumed " + result.origins[name]
        elif data.get("kind") == "redpoint-aircraft":
            if self.scenario.get("engineering_inputs"):
                raise ValueError("Load a new CAD model before replacing a linked definition.")
            result.scenario = aircraft_definition.attach(result.scenario, data)
            result.origins = {key: "Aircraft" for key, source in data["sources"].items()
                              if source["status"] != "assumed"}
        else:
            if path.suffix.lower() in (".helix", ".prism"):
                design, asset = helix_cad(path)
                if self.mesh is not None and self.mesh != asset.binary:
                    raise ValueError("HELIX display mesh differs. Use Load CAD to start from this design.")
                return self.with_helix(design, asset)
            return self.with_helix(helix_exchange.load_design(path))
        if read(path, 32 << 20) != raw:
            raise ValueError("The input changed during import. Load the latest revision.")
        result.pins[path.name] = pin(raw)
        return result

    def rows(self):
        rows = []
        def add(label, value, source, state="Imported"):
            rows.append(Parameter(label, display(value) if value is not None else "—", source,
                                  state if value is not None else "Missing"))
        if self.parts:
            articulation.checked(self.parts, self.mesh, self.kind == ROTARY)
        add("Display mesh", f"{(len(self.mesh)-84)//50:,} faces" if self.mesh else None, "CAD", "Ready")
        if self.kind == ROTARY:
            m = self.rotor
            origin = self.origins.get("mass", "DRAGONFLY")
            generic = m.get("schema") == "skyfall-rotary/1"
            geometry = "Rotor model" if generic else "KATANA"
            maps = "Rotor model" if generic else "VORTEX"
            state = "Estimated" if m.get("status") == "estimated-unvalidated" else "Imported"
            mass_source, mass_state = origin, state
            if "mass_calibration" in m:
                rotary.validate(m)
                record = m["mass_calibration"]["record"]
                mass_source = record["source"]
                mass_state = "Unvalidated" if record["basis"] == "measured" else "Estimated"
                add("Mass basis", record["basis"], mass_source, "Unvalidated")
            add("Mass · kg", m.get("mass_kg"), mass_source, mass_state)
            add("CG · mm", m.get("cg_mm"), mass_source, mass_state)
            tensor = m.get("inertia_frd_kg_m2")
            add("Ixx, Iyy, Izz · kg m²", [tensor[i][i] for i in range(3)] if tensor else None, mass_source, mass_state)
            for role in ("main", "tail"):
                r = m.get("rotors", {}).get(role, {})
                add(role.title()+" shaft · mm", r.get("shaft_mm"), geometry)
                add(role.title()+" axis", r.get("axis_structural"), geometry)
                cells = r.get("cells")
                add(role.title()+" map", f"{len(cells)} points" if cells else None, maps, state)
                if cells:
                    grid = rotary.RotorMap.parse(cells)
                    add(role.title()+" range · rpm", [grid.rpm[0], grid.rpm[-1]], maps)
                drive = m.get("drives", {}).get(role, {})
                add(role.title()+" drive", drive.get("motor") or "Not supplied", origin,
                    "Reference" if drive.get("motor") else "Advisory")
                add(role.title()+" ESC", drive.get("esc") or "Not supplied", origin,
                    "Reference" if drive.get("esc") else "Advisory")
            add("Air density · kg/m³", m.get("map_density_kg_m3"), maps)
            plant = m.get("plant")
            if plant:
                validate_plant(plant, m)
                add("Drive limits", "Governed profiles", plant["source"], "Estimated")
                for role in ("main", "tail"):
                    add(role.title()+" axial maps", len(plant[role].get("axial", []))+1,
                        "Axial velocity" if "axial" in plant[role] else "Hover only", "Advisory")
            else:
                add("Drive limits", "Not modeled", "SKYFALL", "Advisory")
            return rows
        d = aircraft_definition.capture(self.scenario)
        mass = d["mass"]
        for key, label, value, expected in (
            ("mass_kg", "Mass · kg", mass["mass_kg"], "ANVIL / HELIX"),
            ("mass", "CG · mm", [x*1000 for x in mass["cg_structural_m"]], "ANVIL / HELIX"),
            ("mass", "Ixx, Iyy, Izz · kg m²", [mass["inertia_body_kgm2"][i][i] for i in range(3)], "ANVIL / HELIX"),
            ("reference", "Area · m²", d["reference"]["S_m2"], "HELIX"),
            ("reference", "Span · m", d["reference"]["b_m"], "HELIX"),
            ("reference", "Mean chord · m", d["reference"]["cbar_m"], "HELIX"),
            ("propulsion", "Static thrust · N", d["propulsion"]["static_thrust_n"], "HELIX"),
            ("aerodynamics", "Aerodynamics", "Coefficient tables", "WHISPER"),
            ("controls", "Controls", "Actuator model", "Aircraft"),
            ("ground_contacts", "Ground contact", "Contact model", "Aircraft")):
            source = self.origins.get(key)
            if key == "mass_kg":
                source = self.origins.get("mass", source)
            if source:
                if source.startswith("Assumed "):
                    add(label, value, source, "Fallback")
                    continue
                estimated = (source == "EDF" or (key in ("mass_kg", "mass") and
                             source in ("HELIX", "Vulcan R001") and self.helix and
                             self.helix["project"].get("mass_properties", {}).get("mode") == "estimate"))
                add(label, value, source, "Estimated" if estimated else "Imported")
            else:
                add(label, value, "EDF · need "+expected, "Fallback")
        mapped = self.scenario.get("engineering_inputs", {}).get("bundle", {}).get("inputs", {})
        if "Vulcan STEP" in self.pins or "engine" in mapped or "stability" in mapped:
            for label, field in (("Aero datum \u00b7 m", "aero_ref_x_m"),
                                 ("Neutral point \u00b7 m", "neutral_point_x_m"),
                                 ("Thrust curve", "thrust_map")):
                thrust = field == "thrust_map"
                domain = mapped.get("engine" if thrust else "stability", {})
                if field in domain:
                    source = domain["source"]
                    value = domain[field]
                    if thrust:
                        value = f"{value['airspeed_mps'][0]:g} to {value['airspeed_mps'][-1]:g} m/s"
                    add(label, value, source["reference"], "Fallback" if source["status"] == "assumed" else "Imported")
                elif thrust:
                    add(label, "EDF response", "Engine map", "Fallback")
                else:
                    add(label, d["reference"][field], "Scaled EDF", "Fallback")
        if "Vulcan STEP" in self.pins:
            add("Engine", self.helix["project"]["propulsion"]["name"], "Vulcan R001", "Reference")
        add("Trim speed · m/s", self.trim_speed_mps, "Screening", "Estimated")
        maps = d.get("coefficient_maps")
        if maps:
            add("Aero maps", ", ".join(maps), self.origins.get("coefficient_maps", "Aircraft"))
        for source in self.evidence:
            if source in ("WHISPER", "ANVIL"):
                add("Modal data" if source == "ANVIL" else "Flow point", "Review only", source, "Reference")
        return rows

    def selection(self):
        if self.mesh is None:
            return None
        if self.kind == ROTARY:
            cg = self.rotor.get("cg_mm", [0., 0., 0.])
        else:
            model, _ = resolve(self.scenario)
            cg = [v*1000 for v in [model["_derived"]["cg_x_m"], model["mass"]["cg_y_m"], model["mass"]["cg_z_m"]]]
        return self.mesh, cg, self.kind == ROTARY


def load_cad(path, kind):
    path = Path(path)
    suffix = path.suffix.lower()
    draft = Draft(kind, name=path.stem)
    if kind == FIXED and path.name in ("Vulcan-Rev-001.step", "Vulcan-Rev-001.stl") and (
            path.with_name("aircraft_export_project.json").is_file() and path.with_name("aircraft_geometry.json").is_file()):
        return vulcan_aircraft(path.parent)
    if suffix in (".zip", ".dfly") or path.name.lower() == "df01.json":
        if kind != ROTARY:
            raise ValueError("Select Rotary wing for the DRAGONFLY handoff.")
        if (suffix == ".dfly" and not path.with_suffix(".zip").is_file()
                and not (path.parent.name == "source" and (path.parent.parent/"model/df01.json").is_file())):
            draft.mesh, ledger, digest = dragonfly_cad(path)
            draft.pins["DFLY"] = digest
            if ledger.get("complete") is True and ledger["assigned"] == ledger["count"]:
                draft.rotor.update(mass_kg=number(ledger["total_mass_g"], "Mass", .001)*.001,
                                   cg_mm=rotary.vector(ledger["cg_mm"], "CG").tolist())
            return draft
        source = sha256(path) if suffix == ".zip" else None
        doc, draft.mesh, digest = dragonfly_handoff(path)
        draft.rotor = doc
        draft.parts = articulation.preset(draft.mesh, doc)
        draft.name = "DF-01" if doc["name"] == "DF01" else doc["name"]
        draft.pins = {"DRAGONFLY": digest, "DFLY": doc["source_dfly_sha256"]}
        if source:
            if sha256(path) != source:
                raise ValueError("Handoff changed during import. Reopen the selected ZIP.")
            draft.pins["DRAGONFLY ZIP"] = source
        rotary.validate(doc)
        return draft
    if suffix in (".stl", ".step", ".stp"):
        if suffix == ".stl" and kind == ROTARY and path.name.lower() == "df-01.stl" and path.with_name("df01.json").is_file():
            return load_cad(path.with_name("df01.json"), kind)
        draft.mesh = read_mesh(path)
        sidecar = path.with_suffix(".rotary.json" if kind == ROTARY else ".inputs.json")
        return draft.with_input(sidecar) if sidecar.is_file() else draft
    if kind == ROTARY:
        if suffix == ".json" and path.name.endswith(".rotary.json"):
            draft.mesh = read_mesh(path.with_name(path.name[:-len(".rotary.json")]+".stl"))
            return draft.with_input(path)
        raise ValueError("Choose a DRAGONFLY flight handoff or a rotary CAD model.")
    if path.name.endswith(".skyfall.json"):
        project = aircraft_project.load(path)
        design, step = helix_exchange.restore_link(project, path.parent)
        draft.scenario = no_commands(project["scenario"])
        draft.helix = design
        if step:
            draft.mesh = load_pair(step, design["project"]).binary
        draft.pins["Aircraft"] = sha256(path)
        if draft.scenario.get("aircraft_definition"):
            draft.origins = {k: "Aircraft" for k, v in draft.scenario["aircraft_definition"]["sources"].items()
                             if v["status"] != "assumed"}
        elif design:
            draft = draft.with_helix(design)
        return draft
    if suffix in (".helix", ".prism"):
        design, asset = helix_cad(path)
        return draft.with_helix(design, asset)
    design = helix_exchange.load_design(path)
    step = path.with_name("aircraft.step")
    asset = load_pair(step, design["project"]) if step.is_file() else None
    return draft.with_helix(design, asset)


def vulcan_aircraft(folder):
    """Pair the pinned Vulcan Rev 001 CFD exterior with its matching design and reference geometry."""
    from .helix_revision import design_document
    from .vulcan import STEP_SHA256

    folder = Path(folder)
    pins = {}
    def checked(label, filename, expected):
        raw = read(folder / filename, 64 << 20)
        if pin(raw) != expected:
            raise ValueError("Vulcan Rev 001 revision mismatch in " + filename)
        pins[label] = expected
        return raw

    checked("Vulcan STEP", "Vulcan-Rev-001.step", STEP_SHA256)
    mesh = validate_mesh(checked("Vulcan STL", "Vulcan-Rev-001.stl", VULCAN_STL_SHA256))
    project = decode(checked("Vulcan project", "aircraft_export_project.json",
        "3387761b110a4ffc7e0bb04f407e477f2de18ee179970b972739d598d1c851ac"))
    geometry = decode(checked("Vulcan geometry", "aircraft_geometry.json",
        "9be4d76fea6513f66a8e54daec62c44041517605fd51125928f58674adc4dc09"))["metadata"]
    refs = dict(area_m2=geometry["wing_reference_area_m2"], span_m=geometry["wing_span_m"],
                chord_m=geometry["wing_mac_m"])
    draft = Draft(FIXED, mesh=mesh, pins=pins)
    # Preserve the surrogate pitch table's non-dimensional datum offsets about CG.
    original = aircraft_definition.capture(draft.scenario)
    cg = project["mass_properties"]["center_of_mass_m"][0]
    scale = refs["chord_m"]/original["reference"]["cbar_m"]
    overrides = draft.scenario["overrides"]
    for key in ("aero_ref_x_m", "neutral_point_x_m"):
        offset = original["reference"][key] - original["mass"]["cg_structural_m"][0]
        overrides.setdefault("reference", {})[key] = cg + offset*scale
    overrides.setdefault("propulsion", {})["installed_factor"] = project["propulsion"]["installed_thrust_factor"]
    draft = draft.with_helix(design_document(project, refs))
    draft.name = draft.scenario["name"] = "Vulcan Rev 001"
    draft.origins.update(reference="Vulcan R001", mass="Vulcan R001", propulsion="Vulcan R001")
    draft.trim_speed_mps = number(project["flight_condition"]["launch_speed_m_s"], "Screening speed", 1)
    draft.evidence["Vulcan R001"] = (
        "Static thrust only. EDF dynamic thrust, flight controls, contacts and aerodynamic tables are provisional. "
        "Aerodynamic reference and neutral point use scaled EDF chord offsets about the Vulcan CG.")
    return draft


@dataclass(frozen=True)
class BuiltCase:
    directory: Path
    digest: str

    def verify(self):
        raw = read(self.directory / "case.json", 32 << 20)
        if pin(raw) != self.digest:
            raise ValueError("Built case changed. Rebuild before deploying.")
        data = decode(raw)
        mesh = self.directory / "aircraft.stl"
        if sha256(mesh) != data["mesh_sha256"]:
            raise ValueError("Built mesh changed. Rebuild before deploying.")
        return data


def build(draft, directory, profile, duration, *, allow_estimates=False, observe_heli=False):
    directory = Path(directory)
    rows = draft.rows()
    missing = [r.label for r in rows if r.state == "Missing"]
    if missing:
        raise ValueError("Missing " + ", ".join(missing))
    if any(r.state == "Fallback" for r in rows) and not allow_estimates:
        raise ValueError("Supply the missing inputs or explicitly accept EDF fallback values.")
    if draft.kind == FIXED:
        if observe_heli:
            raise ValueError("ArduHeli requires rotary wing.")
        if profile not in FIXED_PROFILES:
            raise ValueError("Choose a fixed-wing profile.")
        scenario = no_commands(draft.scenario)
        from .workspace_scene import geographic
        if geographic(scenario) and profile != MISSION:
            raise ValueError("Use an ArduPlane mission for geographic scenes.")
        scenario.update(duration_s=number(duration, "Duration", 1, 86400), flight_mode="mission", speedup=1.)
        validate_scenario(scenario)
        resolve(scenario)
    else:
        scenario = None
        number(duration, "Duration", .1, 300)
        if profile == FEEDBACK and not observe_heli:
            raise ValueError("ArduHeli servo feedback requires a live SITL session.")
        rotary.RotorFlight(draft.rotor, profile)
    data = dict(schema="skyfall-flight-case/1", aircraft=draft.name, kind=draft.kind,
                mesh_sha256=pin(validate_mesh(draft.mesh)), cg_mm=draft.selection()[1],
                profile=profile, duration_s=duration, trim_speed_mps=draft.trim_speed_mps,
                source_pins=draft.pins, evidence=draft.evidence, params=[asdict(row) for row in rows],
                scenario=scenario, observe_heli=observe_heli,
                rotary=draft.rotor, parts=draft.parts, estimated_unvalidated=True, accepted_fallback=allow_estimates)
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "aircraft.stl").write_bytes(draft.mesh)
    if scenario:
        prepare(scenario, directory / "prepared")
        if geographic(scenario):
            from .world import scene_document
            write_json(directory/"scene.json", scene_document(scenario, resolve(scenario)[0]))
        if profile in (TRIM, FREEFLIGHT):
            from .fixed_screen import equilibrium
            data["trim"] = equilibrium(directory/"prepared", scenario, draft.trim_speed_mps)
    write_json(directory / "case.json", data)
    return BuiltCase(directory, sha256(directory / "case.json"))
