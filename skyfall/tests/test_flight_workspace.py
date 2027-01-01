"""Aircraft selection, model ownership, frozen cases and native workspace boundaries."""
from copy import deepcopy
import json
from io import StringIO
from pathlib import Path
import struct
import threading
from types import SimpleNamespace

import pytest

from skyfall import flight_case as fc
from skyfall import rotary
from skyfall.deployment import deploy
from skyfall.flight_cad import pin, validate_mesh
from skyfall.heli_sitl import HelicopterObserver, sensor_packet
from skyfall.telemetry import read_poses
from skyfall.workspace_viewer import request_mesh, viewer_command
from test_desktop import workbench, pump_until
from test_helix_properties import design


def mesh(x=20.):
    return b" "*80 + struct.pack("<I12fH", 1, 0,0,1, 0,0,0, x,0,0, 0,20,0, 0)


def rotor_model():
    def rotor(tail):
        cells = []
        for rpm in (400, 600):
            for pitch in (3, 6):
                thrust = rpm * pitch / (2400 if tail else 240)
                cells.append(dict(rpm=rpm, collective_deg=pitch, thrust_N=thrust, torque_Nm=thrust*.1))
        return dict(cells=cells, shaft_mm=[1000 if tail else 0,0,100],
                    axis_structural=[0,1,0] if tail else [0,0,1])
    return dict(schema="skyfall-rotary/1", stl_sha256=pin(mesh()), mass_kg=1.15,
                cg_mm=[50.,0.,0.], inertia_frd_kg_m2=[[.1,0,0],[0,.15,0],[0,0,.2]],
                map_density_kg_m3=1.225, rotors={"main":rotor(False), "tail":rotor(True)})


@pytest.mark.parametrize("bad", [b"solid test", mesh(float("nan")), mesh()+b"x", mesh(0)])
def test_bad_visual(bad):
    with pytest.raises(ValueError):
        validate_mesh(bad)


def test_missing_and_estimated_inputs_are_distinct(tmp_path):
    cad = tmp_path/"test.stl"
    cad.write_bytes(mesh())
    draft = fc.load_cad(cad, fc.FIXED)
    assert any(r.state == "Fallback" for r in draft.rows())
    with pytest.raises(ValueError, match="EDF"):
        fc.build(draft, tmp_path/"fail", fc.MISSION, 10)
    rotary_draft = fc.load_cad(cad, fc.ROTARY)
    assert any(r.state == "Missing" and r.source == "VORTEX" for r in rotary_draft.rows())
    with pytest.raises(ValueError, match="Missing"):
        fc.build(rotary_draft, tmp_path/"fail", rotary.CLIMB, 10, allow_estimates=True)
    assert not (tmp_path/"fail").exists()


def test_load_helix_and_freeze_real_model_without_executables(tmp_path):
    draft = fc.Draft(fc.FIXED, mesh=mesh()).with_helix(design())
    draft.scenario.update(viewer_command=["untrusted"], sitl_executable="untrusted",
                          mission_planner_command=["untrusted"])
    assert draft.selection()[1] == [300, 10, 20]
    built = fc.build(draft, tmp_path/"case", fc.MISSION, 60, allow_estimates=True)
    snap = built.verify()
    assert "untrusted" not in json.dumps(snap)
    assert snap["source_pins"]["HELIX"] == design()["snapshot"]
    p = json.loads((built.directory/"prepared/sim/model_resolved.json").read_bytes())
    assert p["mass"]["mass_kg"] == 3 and p["reference"]["b_m"] == 2
    with pytest.raises(ValueError, match="new HELIX"):
        draft.with_helix(dict(design(), snapshot="f"*64))
    (built.directory/"aircraft.stl").write_bytes(mesh(30))
    with pytest.raises(ValueError, match="mesh changed"):
        built.verify()
    (built.directory/"case.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="case changed"):
        built.verify()


def test_rotor_mapping_pins_and_limits(tmp_path):
    path = tmp_path/"data.rotary.json"
    (tmp_path/"data.stl").write_bytes(mesh())
    data = rotor_model()
    path.write_text(json.dumps(data))
    draft = fc.load_cad(path, fc.ROTARY)
    assert draft.selection() == (mesh(), data["cg_mm"], True)
    assert fc.build(draft,tmp_path/"case",rotary.ASSISTED,10).verify()["rotary"] == data
    (tmp_path/"data.stl").write_bytes(mesh(40.))
    with pytest.raises(ValueError, match="does not match"):
        fc.load_cad(path, fc.ROTARY)
    with pytest.raises(ValueError, match="outside"):
        rotary.RotorMap.parse(data["rotors"]["main"]["cells"]).sample(650, 6)
    with pytest.raises(ValueError, match="weight"):
        rotary.RotorFlight(dict(data,mass_kg=20.), rotary.ASSISTED)
    with pytest.raises(ValueError, match="inertia"):
        rotary.validate(dict(data,inertia_frd_kg_m2=[[1,0,0],[0,9,0],[0,0,1]]))
    data["rotors"]["main"]["cells"].pop()
    with pytest.raises(ValueError, match="map"):
        rotary.validate(data)


def test_incomplete_dragonfly_ledger_is_not_a_flight_mass(tmp_path):
    path = tmp_path/"mass.json"
    d = fc.Draft(fc.ROTARY, mesh=mesh())
    path.write_text(json.dumps(dict(format="dragonfly.mass-report/2", complete=False, known_mass_g=125)))
    with pytest.raises(ValueError, match="subtotal"):
        d.with_input(path)
    path.write_text(json.dumps(dict(format="dragonfly.mass-report/2", complete=True, assigned=2,count=2,
                                    total_mass_g=1700., cg_mm=[1,2,3])))
    result = d.with_input(path)
    assert result.rotor["mass_kg"] == pytest.approx(1.7)
    assert not d.rotor and any(row.state == "Missing" for row in result.rows())


def test_free_release_and_supported_flight_are_distinct(tmp_path):
    data = rotor_model()
    flight = rotary.RotorFlight(data, rotary.ASSISTED)
    for _ in range(200):
        flight.step(.005)
    assert flight.position.tolist() == pytest.approx([0,0,-5])
    assert flight.support[1] != 0
    observed = json.loads(sensor_packet(flight, 1.))
    assert observed["imu"]["accel_body"] == pytest.approx([0,0,-rotary.G])
    free = rotary.RotorFlight(data, rotary.RELEASE)
    free.step(.005)
    assert free.support.tolist() == [0,0,0]
    assert free.rates[1] != 0 and free.velocity[1] > 0
    directory = tmp_path/"run"
    poses = []
    rotary.simulate(data, rotary.CLIMB, 5, directory, threading.Event(), poses.append, realtime=False)
    assert len(poses) == 250 and -poses[-1].down > 6
    assert len(list(read_poses(directory/"poses.jsonl"))) == len(poses)
    stop = threading.Event()
    rotary.simulate(data, rotary.ASSISTED, 5, tmp_path/"stop", stop, lambda p:stop.set(), realtime=False)
    assert json.loads((tmp_path/"stop/run.json").read_bytes())["state"] == "stopped"


def test_fixed_trim_uses_jsbsim(tmp_path):
    pytest.importorskip("jsbsim")
    from skyfall.fixed_screen import fly
    draft = fc.Draft(fc.FIXED, mesh=mesh())
    case = fc.build(draft, tmp_path/"case", fc.TRIM, 1., allow_estimates=True).verify()
    assert case["trim"]["status"] == "converged"
    poses = []
    fly(case["scenario"], case["trim"], tmp_path/"run", threading.Event(), poses.append, realtime=False)
    assert len(poses) == 50
    assert poses[-1].north == pytest.approx(25., abs=.5)
    assert poses[-1].down == pytest.approx(-100., abs=.25)


def test_workspace_load_protocol_and_legacy_compatibility(tmp_path, monkeypatch):
    monkeypatch.setattr("skyfall.workspace_viewer.project_root", lambda:tmp_path)
    command = ["UnrealEditor", str(tmp_path/"viewer.uproject"), "-game", "-OxcartStl=old",
               "-RedpointSession=previous"]
    profile = dict(viewer_command=command)
    manifest = tmp_path/"redpoint-viewer.json"
    manifest.write_text('{"window_receipt_version":1}')
    with pytest.raises(ValueError, match="Rebuild"):
        viewer_command(profile,tmp_path,33000)
    manifest.write_text('{"workspace_version":1,"window_receipt_version":1}')
    args, receipt = viewer_command(profile,tmp_path,33000)
    assert "-SkyfallPosePort=33000" in args and "-SkyfallWorkspace" in args
    assert "-OxcartStl=old" not in args and "-RedpointSession=previous" not in args
    assert receipt == tmp_path/"viewer-window.json"
    request_mesh(tmp_path, 1, (mesh(), [1,2,3], True))
    assert (tmp_path/"viewer-frames.csv.1.stl").read_bytes() == mesh()
    path = tmp_path/"viewer-frames.csv.load"
    assert json.loads(path.read_bytes()) == dict(id=1,x=1,y=2,z=3,rotary=True,show=True)
    request_mesh(tmp_path, 2, None)
    assert json.loads(path.read_bytes()) == dict(id=2,show=False)


def test_deploy_refuses_different_display_asset(tmp_path):
    draft = fc.Draft(fc.ROTARY, mesh=mesh(), rotor=rotor_model())
    case = fc.build(draft,tmp_path/"case",rotary.CLIMB,2)
    viewer = SimpleNamespace(ready=True, selection=(mesh(40), [0,0,0], True))
    with pytest.raises(ValueError, match="another aircraft"):
        deploy(case,tmp_path/"run",viewer,threading.Event(),None,None,None)
    viewer.selection = (mesh(), [0, 0, 0], True)
    with pytest.raises(ValueError, match="another aircraft"):
        deploy(case,tmp_path/"run",viewer,threading.Event(),None,None,None)
    viewer.selection = draft.selection()
    with pytest.raises(ValueError, match="ArduHeli selection"):
        deploy(case,tmp_path/"run",viewer,threading.Event(),None,None,None,heli="unexpected.exe")
    assert not (tmp_path/"run").exists()


def test_incomplete_rotor_mapping_marks_missing_fields(tmp_path):
    data = rotor_model()
    del data["rotors"]["tail"]["axis_structural"]
    del data["inertia_frd_kg_m2"]
    cad = tmp_path/"partial.stl"
    cad.write_bytes(mesh())
    cad.with_suffix(".rotary.json").write_text(json.dumps(data))
    draft = fc.load_cad(cad, fc.ROTARY)
    missing = [r.label for r in draft.rows() if r.state == "Missing"]
    assert len(missing) == 2 and "Tail axis" in missing
    with pytest.raises(ValueError, match="Missing"):
        fc.build(draft, tmp_path/"run", rotary.CLIMB, 10)


def test_raw_solver_results_are_retained_without_substituting_flight_data(tmp_path):
    draft = fc.Draft(fc.FIXED, mesh=mesh())
    report = tmp_path/"flow.json"
    report.write_text(json.dumps(dict(protocol=1, renderer_schema="whisper-static-report-v1",
        context=dict(coefficient_units="dimensionless"),
        report=dict(integrity="passed", numerical="passed", coefficients={"lift":.3,"drag":.04}))))
    modal = Path(__file__).parent/"fixtures/producer-anvil/participation.csv"
    result = draft.with_input(report).with_input(modal)
    assert {r.source for r in result.rows() if r.state == "Reference"} == {"ANVIL", "WHISPER"}
    assert result.scenario == draft.scenario
    assert all(r.state == "Fallback" for r in result.rows() if r.label in ("Mass · kg", "Aerodynamics"))
    case = fc.build(result, tmp_path/"case", fc.CHECK, 12., allow_estimates=True)
    assert "2.5 kg" in case.verify()["evidence"]["ANVIL"]


def test_structural_revision_requires_explicit_mass_selection(tmp_path):
    draft = fc.Draft(fc.FIXED, mesh=mesh()).with_helix(design())
    data = deepcopy(draft.scenario["engineering_inputs"]["bundle"])
    mass = data["inputs"]["cad"]["mass"]
    mass["mass_kg"] = 4.
    data["inputs"] = dict(structures=dict(mass=mass, source=dict(status="calculated", reference="Ledger")))
    path = tmp_path/"ledger.json"
    path.write_text(json.dumps(data))
    with pytest.raises(fc.MassChoiceRequired):
        draft.with_input(path)
    updated = draft.with_input(path, replace_helix_mass=True)
    assert draft.scenario["aircraft_definition"]["mass"]["mass_kg"] == 3.
    assert updated.scenario["aircraft_definition"]["mass"]["mass_kg"] == 4.
    assert updated.with_helix(design()).origins["mass"] == "STRUCTURES"
    data["configuration_id"] = "earlier"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="configuration_id"):
        draft.with_input(path, replace_helix_mass=True)


def test_non_geometry_changes_invalidate_a_linked_aircraft(workbench):
    app = workbench
    desk = app.flight_workspace(start_viewer=False)
    doc = design()
    link = app.airframe_link
    link.document = doc
    desk.install(fc.Draft(fc.FIXED, mesh=mesh()).with_helix(doc), linked=desk.link_revision())
    desk.built = object()
    link.document = dict(doc, snapshot="a"*64)
    assert not desk.require_current_link()
    assert not desk.built and not desk.draft.mesh
    assert "rebuild" in desk.notice.get()
    desk.close()


def test_workspace_presets_clear_incompatible_data_and_show_gaps_first(workbench, tmp_path, monkeypatch):
    samples = tmp_path/".runtime/samples"
    samples.mkdir(parents=True)
    (samples/"Vulcan-Rev-001.step").touch()
    (samples/"DF-01-SKYFALL.zip").touch()
    monkeypatch.setattr("skyfall.sitl_link.project_root", lambda:tmp_path)
    calls = []
    def load(path, kind):
        calls.append((path.name, kind))
        return (fc.Draft(fc.FIXED, "Vulcan", mesh(), trim_speed_mps=50.) if kind == fc.FIXED else
                fc.Draft(fc.ROTARY, "DF-01", mesh(25.), rotor=rotor_model()))
    monkeypatch.setattr("skyfall.flight_workspace.load_cad", load)
    desk = workbench.flight_workspace(start_viewer=False)
    desk.auto_samples = True
    desk.sample(automatic=True)
    pump_until(workbench, lambda:not desk.working, 15)
    assert desk.draft.name == "Vulcan" and desk.rows[1].state == "Fallback"
    assert desk.make.instate(["disabled"]) and "50 m/s" in desk.hint.get()
    desk.switch(fc.ROTARY)
    pump_until(workbench, lambda:not desk.working, 15)
    assert desk.draft.name == "DF-01" and not desk.fallbacks
    assert calls == [("Vulcan-Rev-001.step", fc.FIXED), ("DF-01-SKYFALL.zip", fc.ROTARY)]
    assert desk.viewer.selection == desk.draft.selection()
    desk.close()


def test_failed_heli_start_is_recorded_without_pose_or_heartbeat(tmp_path, monkeypatch):
    from contextlib import nullcontext
    draft = fc.Draft(fc.ROTARY, mesh=mesh(), rotor=rotor_model())
    case = fc.build(draft, tmp_path/"case", rotary.CLIMB, 2, observe_heli=True)
    viewer = SimpleNamespace(ready=True, selection=draft.selection(), generation=3,
        directory=tmp_path, process=SimpleNamespace(pid=77), sender=lambda:nullcontext(None))
    def refused(observer):
        observer.folder.mkdir(parents=True)
        raise RuntimeError("ArduHeli startup failed")
    monkeypatch.setattr(HelicopterObserver, "__enter__", refused)
    run = tmp_path/"flight"
    with pytest.raises(RuntimeError, match="startup failed"):
        deploy(case, run, viewer, threading.Event(), None, None, None, heli=__file__)
    meta = json.loads((run/"run.json").read_bytes())
    assert meta["state"] == "failed" and "ArduHeli" in meta["error"]
    assert not (run/"poses.jsonl").exists()


def test_heli_observer_does_not_acknowledge_plane_heartbeat(tmp_path):
    seen = []
    observer = HelicopterObserver(__file__, threading.Event(),
        SimpleNamespace(observe=lambda k, data: seen.append(k)), [], print, tmp_path)
    observer.receipts = StringIO()
    with pytest.raises(RuntimeError, match="helicopter"):
        observer._observe("HEARTBEAT", dict(type=1, autopilot=3))
    assert not seen and not observer.heartbeats
    observer._observe("HEARTBEAT", dict(type=4, autopilot=3))
    assert seen == ["HEARTBEAT"] and observer.heartbeats == 1


def test_explicit_startup_check_uses_selected_aircraft_and_keeps_recording(workbench, tmp_path, monkeypatch):
    calls = []
    def probe(vehicle):
        calls.append(vehicle)
        if vehicle == "ArduHeli":
            return dict(status="cygwin-access-denied", error="Open SKYFALL from the Windows desktop.")
        return dict(status="started", version="4.7.4")
    monkeypatch.setattr("skyfall.sitl_runtime.check_local", probe)
    desk = workbench.flight_workspace(start_viewer=False)
    workbench.root.update()
    assert not calls
    for kind in (fc.FIXED, fc.ROTARY):
        desk.switch(kind, load_default=False)
        desk.run = tmp_path/"previous"
        desk.check_sitl.invoke()
        assert desk.check_sitl.instate(["disabled"])
        pump_until(workbench, lambda: not desk.working)
        assert desk.run == tmp_path/"previous" and not workbench.task_active
        assert ("heartbeat" if kind == fc.FIXED else "desktop") in desk.notice.get()
    assert calls == ["ArduPlane", "ArduHeli"]
    desk.close()


def test_desktop_mode_switch_invalidation_and_persistent_panes(workbench, tmp_path, monkeypatch):
    app = workbench
    desk = app.flight_workspace(start_viewer=False)
    monkeypatch.setattr("skyfall.flight_workspace.run_path", lambda:tmp_path/"frozen")
    app.root.geometry("1120x760")
    app.root.update()
    assert desk.panel.winfo_rooty() > desk.dock.winfo_rooty()
    assert all(widget.winfo_ismapped() for widget in [desk.table,desk.make,desk.fly,desk.dock])
    desk.install(fc.Draft(fc.FIXED, mesh=mesh()))
    assert desk.make.instate(["disabled"])
    desk.accept.set(True)
    desk.make.invoke()
    pump_until(app, lambda:not desk.working, 15)
    assert desk.built and desk.fly.instate(["disabled"])
    desk.duration.set("23")
    assert desk.built is None
    desk.toggle_tools()
    app.show_page("scenario")
    app.root.update()
    assert desk.dock.winfo_ismapped() and desk.panel.winfo_ismapped() and app.shell.winfo_ismapped()
    desk.toggle_tools()
    desk.switch(fc.ROTARY)
    assert not desk.draft.mesh and desk.flight.get() == rotary.ASSISTED
    assert desk.make.instate(["disabled"]) and not desk.accept.get()
    desk.install(fc.Draft(fc.ROTARY,mesh=mesh(),rotor=rotor_model()))
    assert desk.make.instate(["!disabled"])
    desk.panel.reset("ArduHeli")
    pytest.importorskip("pymavlink")
    desk.panel.observe("HEARTBEAT",dict(custom_mode=0,base_mode=0))
    desk.panel.poll(True,None)
    assert "Disarmed" in desk.panel.link.get()
    desk.panel.seen -= 10
    desk.panel.poll(True,None)
    assert "stale" in desk.panel.link.get()
    desk.close()
