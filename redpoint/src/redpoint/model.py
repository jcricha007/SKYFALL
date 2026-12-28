"""Adapt the pinned upstream generator without running its filesystem-writing CLI."""
import hashlib
import importlib.util
import json
from pathlib import Path
from datetime import datetime, timezone
from . import __version__
from .scenario import VENDOR, default_scenario, merge, validate_model
from .snapshot import verify_snapshot


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def resolve(scenario):
    from .scenario import validate_scenario
    from .flight_modes import mode_parameters
    validate_scenario(scenario)
    verify_snapshot()
    gen = load_module("redpoint_generator", VENDOR / "tools/gen_jsbsim.py")
    p = merge(gen.load(str(VENDOR / "params/edf_demo.yaml")), scenario["overrides"])
    definition = scenario.get("aircraft_definition")
    if definition is not None:
        from .aircraft_definition import apply_definition, attach
        cleaned = attach(scenario, definition)
        if cleaned["overrides"] != scenario["overrides"]:
            raise ValueError("Aircraft definition owns mass, geometry, controls, propulsion and aerodynamics; remove competing scenario overrides")
        p = apply_definition(p, definition)
    mode_parameters(p, scenario.get("flight_mode", "mission"))
    # The native box mission uses home-relative waypoints on flat ground.
    # Avoid blocking lockstep on unrelated GCS terrain tile transfers. Keep
    # the autopilot default for existing scenarios without an explicit choice.
    if "sitl_terrain" in scenario:
        p["autopilot"]["params"]["TERRAIN_ENABLE"] = int(scenario["sitl_terrain"])
    # REDPOINT starts from an unscaled baseline. Dynamic scaling needs explicit validation.
    if p.get("scale"): raise ValueError("Dynamic scaling is not supported in REDPOINT 0.1")
    historical = (scenario.get("flight_environment") or {}).get("historical_weather")
    if historical is not None:
        from .historical_weather import validate_home, conditions
        validate_home(historical, p["environment"]["home"])
        p["environment"]["wind_mps"] = conditions(historical)["wind_ned_mps"]
    forecast = (scenario.get("flight_environment") or {}).get("forecast_weather")
    if forecast is not None:
        from .forecast_weather import validate_home, wind_at_altitude
        validate_home(forecast, p['environment']['home'])
        p['environment']['wind_mps'] = wind_at_altitude(forecast, p['environment']['home']['alt_m'])
    validate_model(p)
    xml, info = gen.build(p)
    if definition is not None:
        from .aircraft_definition import adapt_xml, digest
        xml = adapt_xml(xml, definition)
        info.update(aircraft_id=definition["id"], aircraft_revision=definition["revision"],
                    aircraft_sha256=digest(definition))
    if scenario.get("fault_schedule") is not None:
        from .faults import adapt_xml
        xml = adapt_xml(xml, scenario["fault_schedule"])
    p["_derived"] = info
    return p, xml


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def prepare(scenario, run_dir):
    from .visual_identity import capture
    visual_identity = capture(scenario.get('viewer_command', []))
    p, xml = resolve(scenario)
    run = Path(run_dir).resolve()
    # Exclusive directory creation prevents accidental reuse of EEPROM or overwritten evidence.
    run.mkdir(parents=True, exist_ok=False)
    model = run / "jsbsim_root/aircraft" / p["name"]
    model.mkdir(parents=True)
    for folder in ("engine", "systems"): (run / "jsbsim_root" / folder).mkdir()
    xml_path = model / f"{p['name']}.xml"
    xml_path.write_text(xml, encoding="utf-8")
    (run / "sim").mkdir()
    write_json(run / "sim/model_resolved.json", p)
    (run / "sitl").mkdir()
    params = p["autopilot"]["params"]
    (run / "sitl/defaults.parm").write_text("".join(f"{k} {v}\n" for k,v in params.items()))
    write_json(run / "scenario.json", scenario)
    if visual_identity is not None:
        write_json(run / 'visual-identity.json', visual_identity)
    if scenario.get("aircraft_definition") is not None:
        write_json(run / "aircraft-definition.json", scenario["aircraft_definition"])
    if scenario.get("flight_environment") is not None:
        write_json(run / "flight-environment.json", scenario["flight_environment"])
    if scenario.get("engineering_inputs") is not None:
        from .engineering_inputs import fidelity_report
        write_json(run / "engineering-fidelity.json", fidelity_report(scenario))
    if scenario.get("fault_schedule") is not None:
        write_json(run / "fault-requested.json", scenario["fault_schedule"])
    digest = hashlib.sha256((run / "sim/model_resolved.json").read_bytes()).hexdigest()
    limitations = list(default_scenario()["fidelity"]["limitations"])
    if scenario.get("fault_schedule") is not None:
        from .faults import LIMITATIONS
        limitations.append(LIMITATIONS)
    if scenario.get('flight_environment'):
        limitations = [x for x in limitations if x != 'Unreal terrain is visual; dynamics use flat ground.']
        limitations += ['Cesium tiles remain visual; optional supplied terrain drives elevation-only ground.',
                        'Sloped contact is unsupported and stops before impact; turbulence is synthetic.',
                        'Sensor effects target JSON IMU/airspeed; GPS fault simulation is not implemented.']
    if (scenario.get("flight_environment") or {}).get("historical_weather") is not None:
        from .historical_weather import LIMITATIONS
        limitations.append(LIMITATIONS)
    if (scenario.get('flight_environment') or {}).get('forecast_weather') is not None:
        from .forecast_weather import LIMITATIONS
        limitations.append(LIMITATIONS)
    write_json(run / "run.json", {
        "schema_version": 1, "redpoint_version": __version__, "state": "prepared",
        "created_utc": datetime.now(timezone.utc).isoformat(), "model_sha256": digest,
        # Text-mode output can translate LF to CRLF on Windows. Bind the actual
        # saved bytes, just as for the resolved model and scenario below.
        "model_xml_sha256": hashlib.sha256(xml_path.read_bytes()).hexdigest(),
        "scenario_sha256": hashlib.sha256((run / 'scenario.json').read_bytes()).hexdigest(),
        "visual_identity_sha256": hashlib.sha256((run / 'visual-identity.json').read_bytes()).hexdigest() if visual_identity is not None else None,
        "aircraft_sha256": p["_derived"].get("aircraft_sha256"),
        "model_status": "estimated-unvalidated", "limitations": limitations,
        "upstream": json.loads((VENDOR / "SNAPSHOT.json").read_text()),
    })
    return run
