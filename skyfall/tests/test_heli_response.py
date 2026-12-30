import csv
from copy import deepcopy
import json
import math
import threading

import pytest

from skyfall import flight_case as fc, heli_balance as hb, heli_response as hr, rotary
from skyfall.visual_identity import sha256
from test_desktop import workbench, pump_until
from test_flight_workspace import mesh, rotor_model


def build(tmp_path, m=None):
    d = fc.Draft(fc.ROTARY, "Synthetic", mesh(), rotor=m or rotor_model())
    return fc.build(d, tmp_path/"case", rotary.ASSISTED, 2)


def test_static_moments_and_unconstrained_position():
    model = rotor_model()
    before = deepcopy(model)
    p = hb.analyze(model)["balance"]
    f = hr.HoverTrial(model, p)
    force, moment = f.loads()
    assert force == pytest.approx([0, 0, -rotary.G*f.mass])
    assert moment == pytest.approx(p["residual_frd_Nm"])
    assert f.profile == rotary.RELEASE and not f.plant
    translated = hr.HoverTrial(model, p, virtual=True)
    assert translated.loads()[1] == pytest.approx([0]*3)
    assert translated.arms["tail"]-translated.arms["main"] == pytest.approx(
        f.arms["tail"]-f.arms["main"])
    translated.angles[1] = math.radians(2.)
    for _ in range(200):
        translated.step(.005)
    assert abs(translated.position[0]) > .1
    assert translated.support.tolist() == [0, 0, 0]
    assert model == before


def test_saturation_conserves_load_magnitude_and_reports_map_endpoints():
    m = rotor_model()
    f = hr.HoverTrial(m, hb.analyze(m)["balance"], feedback=True, limit_deg=1)
    f.rates[2] = 1.
    f.velocity[2] = 5.
    f.step(.005)
    assert f.clipped == {"main", "tail", "cyclic"}
    assert math.degrees(f.tilt) == pytest.approx(1)
    assert math.hypot(*f.lift) == pytest.approx(f.main_n)
    for name, shaft in (("main", f.main), ("tail", f.tail)):
        assert f.maps[name].sample(shaft["rpm"], shaft["pitch_deg"]) == pytest.approx(
            [shaft["thrust_N"], shaft["torque_Nm"]])
    assert not f.support.any()


def test_complete_comparison_includes_stops_and_drift(tmp_path):
    c = build(tmp_path)
    before = c.verify()
    out = tmp_path/"trials"
    result = hr.run(c, out)
    assert c.verify() == before
    assert result["case_sha256"] == c.digest
    rows = {r["name"]: r for r in result["trials"]}
    assert len(rows) == 7
    assert rows["release"]["state"] == rows["input-hold"]["state"] == "stopped"
    assert rows["input-hold"]["limited_steps"]["cyclic"] > 0
    assert rows["virtual-fixed"]["state"] == "complete"
    assert not rows["virtual-fixed"]["settled"]
    assert rows["virtual-fixed"]["final"]["position_m"] > 10
    for name in ("virtual-hold", "virtual-reverse"):
        assert rows[name]["settled"]
        assert rows[name]["time_s"] == 10
        assert rows[name]["final"]["position_m"] < .01
        assert rows[name]["within_since_s"] < 5
    for r in rows.values():
        path = out/r["trace"]
        assert sha256(path) == r["trace_sha256"]
        with path.open() as file:
            trace = list(csv.DictReader(file))
        assert len(trace) == round(r["time_s"]*hr.HZ)
        assert float(trace[-1]["time_s"]) == pytest.approx(r["time_s"])
        assert all(set(row) == set(hr.COLUMNS) and None not in row.values() for row in trace)
        if r["name"] != "release":
            assert max(float(row["tilt_deg"]) for row in trace) <= 8.00001
    assert "Virtual CG settled" in hr.headline(result)
    assert "estimated-unvalidated" == json.loads((out/"trials.json").read_text())["status"]
    with pytest.raises(FileExistsError):
        hr.run(c, out)


def test_blocked_balance_retains_release_and_cancellation(tmp_path):
    c = build(tmp_path)
    invalid = hr.run(c, tmp_path/"outside", main_rpm=601)
    assert invalid["blocked"] and invalid["trials"][0]["state"] == "stopped"
    assert all(r["state"] == "blocked" for r in invalid["trials"][1:])
    event = threading.Event()
    event.set()
    cancelled = hr.run(c, tmp_path/"stop", stop=event)
    assert cancelled["cancelled"] and cancelled["trials"] == []
    assert "cancelled" in hr.headline(cancelled)
    with pytest.raises(ValueError):
        hr.run(c, tmp_path/"bad", limit_deg=float("nan"))


def test_singular_geometry_and_inadequate_control_authority(tmp_path):
    m = rotor_model()
    m["rotors"]["main"]["shaft_mm"][2] = m["cg_mm"][2]
    p = hb.analyze(m)["balance"]
    with pytest.raises(ValueError, match="moment arms"):
        hr.HoverTrial(m, p, feedback=True)
    m = rotor_model()
    point = hb.analyze(m)["balance"]
    fixed = hr.trial(m, point, hr.TRIALS[1], tmp_path, 1.)
    assert fixed["state"] == "blocked" and not fixed["settled"]
    limited = hr.trial(m, point, hr.TRIALS[5], tmp_path, 1.)
    assert limited["state"] == "stopped" and not limited["settled"]
    assert limited["limited_steps"]["cyclic"] > 0


def test_desktop_trials_keep_the_active_case(tmp_path, workbench, monkeypatch):
    desk = workbench.flight_workspace(start_viewer=False)
    desk.install(fc.Draft(fc.ROTARY, "Synthetic", mesh(), rotor=rotor_model()))
    desk.built = case = build(tmp_path)
    out = tmp_path/"results"
    monkeypatch.setattr("skyfall.flight_workspace.run_path", lambda:out)
    desk.hover_balance(trials=True)
    pump_until(workbench, lambda:not desk.working, 30)
    assert desk.study_folder == out and desk.built == case
    assert (out/"trials.json").is_file()
    assert "Virtual CG" in desk.notice.get()
    desk.close()
