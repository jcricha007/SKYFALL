from copy import deepcopy
import json
import xml.etree.ElementTree as ET
import pytest

from skyfall import flight_case as fc
from skyfall.aircraft_definition import capture, envelope_violations
from skyfall.engineering_inputs import compile_inputs, validate_snapshot, fidelity_report
from skyfall.model import prepare, resolve
from skyfall.scenario import default_scenario
from test_engineering_inputs import bundle, item
from test_helix_properties import design
from test_flight_workspace import mesh


def installation(d):
    return dict(
        engine=item(propulsion={**d['propulsion'], 'spool_time_const_s': .75},
                    thrust_map=dict(airspeed_mps=[0,80], throttle=[0,1], values=[[0,45],[0,17]],
                                    source="Synthetic installed thrust fixture")),
        actuation=item(controls=deepcopy(d['controls'])),
        contacts=item(ground_contacts=deepcopy(d['ground_contacts'])),
        stability=item(aero_ref_x_m=.81, neutral_point_x_m=.92))


def test_installation_drives_jsbsim_and_survives_cad_refresh(tmp_path):
    base = default_scenario()
    d = capture(base)
    inputs = installation(d)
    inputs["actuation"]["controls"]["elevator"]["rate_deg_s"] = 65
    inputs["contacts"]["ground_contacts"]["points"][0]["pos"][2] = -.071
    inputs["cad"] = item(reference=d["reference"])
    case = compile_inputs(base, bundle(inputs))
    validate_snapshot(case)
    resolved, xml = resolve(case)
    assert resolved["controls"]["elevator"]["rate_deg_s"] == 65
    assert resolved["ground_contacts"]["points"][0]["pos"][2] == -.071
    assert resolved["reference"]["aero_ref_x_m"] == .81
    assert resolved["reference"]["neutral_point_x_m"] == .92
    run = prepare(case, tmp_path/"run")
    text = next((run/"jsbsim_root"/"aircraft").glob("*/*.xml")).read_text()
    assert "skyfall/airspeed-mps" in text
    assert ET.fromstring(text).find("flight_control/channel[@name='Throttle']") is not None
    assert any(r["capability"] == "thrust_map" for r in fidelity_report(case)["components"])
    assert envelope_violations(capture(case), alpha_deg=0, beta_deg=0, mach=.1,
                               reynolds=1e6, airspeed_mps=81)
    refreshed = compile_inputs(case, bundle(dict(cad=inputs["cad"])))
    assert capture(refreshed)["reference"]["aero_ref_x_m"] == .81
    with pytest.raises(ValueError, match="evidence alone"):
        compile_inputs(case, bundle(dict(engine=item(evidence="static test only"))))


def test_helix_workspace_maps_missing_groups_and_binds_revision(tmp_path):
    draft = fc.Draft(fc.FIXED, mesh=mesh()).with_helix(design())
    d = capture(draft.scenario)
    data = bundle(installation(d))
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="configuration_id"):
        draft.with_input(path)
    data["configuration_id"] = draft.scenario["engineering_inputs"]["bundle"]["configuration_id"]
    path.write_text(json.dumps(data))
    updated = draft.with_input(path)
    rows = {r.label:r for r in updated.rows()}
    assert all(rows[k].state == "Imported" for k in ["Controls", "Ground contact", "Thrust curve"])
    assert rows["Aerodynamics"].state == "Fallback"
    assert "engine" not in draft.scenario["engineering_inputs"]["bundle"]["inputs"]


@pytest.mark.parametrize("bad", ["rate", "spool", "spring", "grid", "partial", "datum"])
def test_reject_nonphysical_or_incomplete_installation(bad):
    s = default_scenario()
    g = installation(capture(s))
    if bad == "rate":
        g["actuation"]["controls"]["elevator"]["rate_deg_s"] = 0
    elif bad == "spool":
        g["engine"]["propulsion"]["spool_time_const_s"] = 0
    elif bad == "spring":
        g["contacts"]["ground_contacts"]["spring_n_per_m"] = -1
    elif bad == "grid":
        g["engine"]["thrust_map"]["values"][1][1] = -1
    elif bad == "partial":
        del g["engine"]["thrust_map"]
    else:
        del g["stability"]["neutral_point_x_m"]
    with pytest.raises(ValueError):
        compile_inputs(s, bundle(g))
