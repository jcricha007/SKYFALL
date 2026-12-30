from copy import deepcopy
import json
import math
from pathlib import Path
import runpy

import pytest

from skyfall import aircraft_project, flight_assets, flight_case as fc
from skyfall import heli_balance as hb, heli_calibration as cal, rotary, studies
from skyfall.scenario import default_scenario
from test_desktop import workbench, pump_until
from test_flight_workspace import mesh, rotor_model
from test_heli_dynamics import plant


def test_closed_form_and_residual_with_translated_origin():
    m = rotor_model()
    m["rotors"]["main"]["shaft_mm"] = [10, 5, 125]
    m["rotors"]["tail"]["shaft_mm"] = [1010, 15, 25]
    before = deepcopy(m)
    data = hb.analyze(m, main_rpm=550, tail_rpm=570)
    assert m == before
    p = data["balance"]
    weight = m["mass_kg"]*rotary.G
    # Synthetic map has torque equal to 0.1 times thrust, 1 m shaft separation.
    expected = weight / math.sqrt(1-.1**2)
    assert p["main"]["thrust_N"] == pytest.approx(expected)
    assert p["tail"]["thrust_N"] == pytest.approx(.1*expected)
    assert p["net_force_with_weight_frd_N"] == pytest.approx([0]*3)
    assert p["residual_frd_Nm"][2] == pytest.approx(0)
    assert not p["level_equilibrium"]
    m["cg_mm"] = p["virtual_cg_structural_mm"]
    assert m["cg_mm"] == pytest.approx([10+10*expected/weight, 5+10*expected/weight, 0])
    assert hb.analyze(m)["balance"]["level_equilibrium"]
    for role in ("main", "tail"):
        grid = rotary.RotorMap.parse(m["rotors"][role]["cells"])
        s = p[role]
        assert grid.sample(s["rpm"], s["pitch_deg"]) == pytest.approx([s["thrust_N"], s["torque_Nm"]])


@pytest.mark.parametrize("case,reason", [("heavy", "lift"), ("low", "anti-torque"),
                                         ("duplicate", "increasing"), ("arm", "aft"),
                                         ("outside", "outside"), ("steep", "unique")])
def test_infeasible_is_not_trimmed(case, reason):
    m = rotor_model()
    if case == "heavy":
        m["mass_kg"] = 3
    if case == "low":
        for cell in m["rotors"]["tail"]["cells"]:
            cell["thrust_N"] /= 10
    if case == "duplicate":
        for cell in m["rotors"]["tail"]["cells"]:
            cell["thrust_N"] = 5
    if case == "arm":
        m["rotors"]["tail"]["shaft_mm"][0] = 0
    if case == "steep":
        m["rotors"]["main"]["cells"][-1]["torque_Nm"] = 50
    result = hb.analyze(m, main_rpm=601 if case == "outside" else None)
    assert result["balance"] is None and reason in result["blocked"]
    assert "release" in result and reason in hb.headline(result)


def filled(m):
    return dict(cal.worksheet(m), source="Synthetic mass study B", basis="estimated",
                mass_kg=1.2, cg_mm=[1., 1., 0.], inertia_frd_kg_m2=[[.12,0,0],[0,.14,0],[0,0,.18]])


def test_revision_and_round_trip(tmp_path):
    m = rotor_model()
    m.update(group_mass_kg={"assembly":1.15}, parked_inertia_frd_kg_m2=m["inertia_frd_kg_m2"])
    m["plant"] = plant(m)
    before = deepcopy(m)
    d = fc.Draft(fc.ROTARY, "Test", mesh(), rotor=m)
    record = filled(m)
    file = tmp_path/"update.json"
    file.write_text(json.dumps(record))
    updated = d.with_input(file)
    assert d.rotor == before
    assert not {"plant", "group_mass_kg", "parked_inertia_frd_kg_m2"} & updated.rotor.keys()
    assert updated.rotor["mass_calibration"]["original"]["group_mass_kg"] == m["group_mass_kg"]
    assert updated.selection()[1] == record["cg_mm"]
    assert len([r for r in updated.rows() if r.source == record["source"]]) == 4
    with pytest.raises(ValueError, match="original"):
        updated.with_input(file)
    c = fc.build(updated, tmp_path/"frozen", rotary.RELEASE, 2)
    doc = aircraft_project.create("Mass test", default_scenario())
    doc = flight_assets.attach(doc, tmp_path, c, updated)
    restored, _, _ = flight_assets.restore(doc, tmp_path, fc.ROTARY)
    assert restored.rotor == updated.rotor
    assert studies.run(c, tmp_path/"variations", samples=0)["results"]
    hb.run(c, tmp_path/"calibrated")
    assert not (tmp_path/"calibrated"/"mass-worksheet.json").exists()
    bad = deepcopy(updated.rotor)
    bad["cg_mm"][0] = 2
    with pytest.raises(ValueError, match="no longer matches"):
        rotary.validate(bad)
    updated.rotor["rotors"]["main"]["cells"][0]["thrust_N"] += .01
    with pytest.raises(ValueError, match="another aircraft"):
        rotary.validate(updated.rotor)


@pytest.mark.parametrize("changes", [dict(source=" "), dict(basis="guess"), dict(model_sha256="x"),
                                    dict(mass_kg=False), dict(cg_mm=[0, 1]),
                                    dict(inertia_frd_kg_m2=[[1,0,0],[0,1,0],[0,0,4]]),
                                    dict(partial=True)])
def test_malformed_mass_is_rejected(changes):
    m = rotor_model()
    with pytest.raises(ValueError):
        cal.apply(m, dict(filled(m), **changes))


def test_worksheet_does_not_guess_operating_point():
    m = rotor_model()
    m["rotors"]["tail"]["vortex_radius_m"] = .16
    template = runpy.run_path(str(Path(__file__).parents[1]/"scripts"/"export_heli_plant.py"))["template"](m)
    assert template["main"]["radius_m"] is None
    assert template["tail"]["radius_m"] == .16
    assert template["tail"]["rpm"] is template["tail"]["max_A"] is None


def test_desktop_balance_report_keeps_case(workbench, tmp_path, monkeypatch):
    desk = workbench.flight_workspace(start_viewer=False)
    desk.hover_balance()
    assert "rotary" in desk.notice.get()
    desk.install(fc.Draft(fc.ROTARY, "Desk", mesh(), rotor=rotor_model()))
    case = fc.build(desk.draft, tmp_path/"case", rotary.RELEASE, 3)
    desk.built = case
    folder = tmp_path/"result"
    monkeypatch.setattr("skyfall.flight_workspace.run_path", lambda:folder)
    desk.hover_balance()
    pump_until(workbench, lambda:not desk.working, 15)
    assert desk.built == case and desk.study_folder == folder
    assert "pitch" in desk.notice.get()
    assert json.loads((folder/"balance.json").read_text())["case_sha256"] == case.digest
    assert json.loads((folder/"mass-worksheet.json").read_text()) == cal.worksheet(desk.draft.rotor)
    with pytest.raises(FileExistsError):
        hb.run(case, folder)
    (case.directory/"aircraft.stl").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed"):
        hb.run(case, tmp_path/"bad")
    desk.close()
