"""The Windows primary path reuses installed assets without changing their source."""
import json
from pathlib import Path, PureWindowsPath
import shutil
import socket
import struct
import threading
from types import SimpleNamespace

import pytest

from skyfall import native, session
from skyfall.native_viewer import install_overlay
from skyfall.scenario import default_scenario, validate_scenario, VENDOR
from test_sitl_discovery import binary


def put(path, content=b"runtime fixture"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


@pytest.fixture
def installation(tmp_path):
    root = tmp_path / "SKYFALL with spaces/skyfall"
    root.mkdir(parents=True)
    sim = root.parent / "software/Simulation"
    binary(sim / "sitl")
    put(sim / "assets/edf_demo_assembly.stl", b" " * 80 + struct.pack("<I", 1) + b"\0" * 50)
    project = put(tmp_path / "external viewer/UnrealEngine/UEReferenceApp.uproject",
                  json.dumps({"EngineAssociation": "5.7"}).encode())
    put(project.parent / "Source/UEReferenceApp/UEReferenceApp.Build.cs",
        b'public class UEReferenceApp : ModuleRules { public UEReferenceApp(ReadOnlyTargetRules Target) : base(Target) { } }')
    put(project.parent / "Content/Levels/StartupLevel.umap")
    put(project.parent / "Plugins/JSBSim/Binaries/Win64/JSBSim.dll")
    put(project.parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll", b"stale build must not be reused")
    put(project.parent / "Saved/Logs/old.log")
    programs = tmp_path / "Program Files"
    engine = programs / "Epic Games/UE_5.7"
    put(engine / "Engine/Binaries/Win64/UnrealEditor.exe")
    put(engine / "Engine/Build/BatchFiles/Build.bat")
    put(programs / "Mission Planner/MissionPlanner.exe")
    env = {"OXCART_UPROJECT": str(project), "ProgramFiles": str(programs),
           "ProgramFiles(x86)": str(tmp_path / "Program Files (x86)")}
    return root, project, env


def test_standalone_runtime_and_explicit_skyfall_paths_take_priority(installation):
    root, project, env = installation
    local = root / ".runtime/native-windows"
    shutil.copytree(root.parent / "software/Simulation", local)
    env.update(SKYFALL_UPROJECT=str(project), OXCART_UPROJECT="invalid.uproject")
    paths = native.discover(root, environ=env)["paths"]
    assert Path(paths["uproject"]) == project
    assert Path(paths["sitl"]) == local / "sitl/ArduPlane.exe"
    assert Path(paths["stl"]) == local / "assets/edf_demo_assembly.stl"
    env.update(SKYFALL_SITL=str(local / "custom.exe"), SKYFALL_STL=str(local / "custom.stl"))
    paths = native.discover(root, environ=env)["paths"]
    assert paths["sitl"] == env["SKYFALL_SITL"] and paths["stl"] == env["SKYFALL_STL"]


def test_native_setup_requires_only_referenced_sitl_libraries(installation):
    root, _, env = installation
    bundle = root.parent / "software/Simulation/sitl"
    (bundle/"cygwin1.dll").unlink()
    binary(bundle, cygwin=False)
    assert native.discover(root, environ=env)["ready"]
    binary(bundle)
    (bundle/"cygwin1.dll").unlink()
    result = native.discover(root, environ=env)
    assert not result["ready"] and "cygwin1.dll" in str(result["problems"])
    (bundle/"ArduPlane.exe").write_bytes(b"MZ invalid")
    assert not native.discover(root, environ=env)["ready"]


def test_local_jsbsim_project_requires_built_plugin_and_precedes_legacy(installation):
    root, external, env = installation
    local = root / ".runtime/jsbsim/UnrealEngine"
    shutil.copytree(external.parent, local)
    result = native.discover(root, environ=env)
    assert Path(result["paths"]["uproject"]) == local / external.name
    assert not result["ready"]
    assert "JSBSimForUnreal.sln" in " ".join(result["problems"])
    plugin = local / "Plugins/JSBSimFlightDynamicsModel"
    put(plugin / "JSBSimFlightDynamicsModel.uplugin")
    for file in ("Lib/JSBSim.dll", "Lib/JSBSim.lib", "Include/FGFDMExec.h"):
        put(plugin / "Source/ThirdParty/JSBSim" / file)
    assert native.discover(root, environ=env)["ready"]
    env["SKYFALL_UPROJECT"] = str(external)
    assert native.discover(root, environ=env)["paths"]["uproject"] == str(external)


def test_detect_per_user_unreal_and_report_ambiguous_choices(installation):
    root, _, env = installation
    home = root / "user"
    env.update(USERPROFILE=str(home), ProgramFiles=str(root / "programs"))
    editor = home / "Epic Games/UE_5.9"
    put(editor / "Engine/Binaries/Win64/UnrealEditor.exe")
    put(editor / "Engine/Build/BatchFiles/Build.bat")
    assert native.discover(root, environ=env)["paths"]["unreal"] == str(editor)
    shutil.copytree(editor, home / "Epic Games/UE_5.8")
    assert native.discover(root, environ=env)["paths"]["unreal"] is None


def test_ue59_adapts_only_the_copied_jsbsim_diagnostic(installation):
    root, source, env = installation
    discovery = native.discover(root, environ=env)
    put(Path(discovery["paths"]["unreal"]) / "Engine/Build/Build.version",
        b'{"MajorVersion":5,"MinorVersion":9}')
    rel = Path("Plugins/JSBSimFlightDynamicsModel/Source/JSBSimFlightDynamicsModel/Public/FDMTypes.h")
    original = b'FString::Printf(TEXT("TurbType %d ProbabilityOfExceedence %.2f"), TurbType, TurbGain, TurbRate, x);\r\n'
    put(source.parent / rel, original)
    ini = Path("Config/DefaultEngine.ini")
    before = b"[/Script/Engine.UserInterfaceSettings]\nbAllowHighDPIInGameMode=False\n[Other]\nKey=1\n"
    put(source.parent / ini, before)
    # This fixture uses a test-runner temp folder, longer than the actual native workspace.
    from unittest.mock import patch
    with patch.object(native, "check_windows_build_path"):
        setup = native.prepare_native(root, discovery)
    project = Path(json.loads(setup.read_bytes())["project"])
    assert json.loads(project.read_bytes())["EngineAssociation"] == "5.9"
    assert json.loads(source.read_bytes())["EngineAssociation"] == "5.7"
    assert (source.parent / rel).read_bytes() == original
    from skyfall.native_viewer import adapt_ue59_copy
    adapt_ue59_copy(project.parent)
    assert (source.parent / ini).read_bytes() == before
    assert (project.parent / ini).read_text() == before.decode().replace("False", "True")
    assert (project.parent / rel).read_bytes() == original.replace(b', TurbType,', b', static_cast<int32>(TurbType),')


def test_prepared_native_copy_preserves_sources_and_requires_a_new_build(installation):
    root, source, env = installation
    before = {p: p.read_bytes() for p in source.parent.rglob("*") if p.is_file()}
    vendor_before = {p: p.read_bytes() for p in (VENDOR / "unreal/Source").iterdir()}
    result = native.discover(root, environ=env)
    assert result["ready"], result
    assert result["paths"]["mission_planner"] == str(
        Path(env["ProgramFiles"]) / "Mission Planner/MissionPlanner.exe")
    assert not (root / ".runtime").exists()  # discovery is read only
    setup = native.prepare_native(root, result)
    data = json.loads(setup.read_text())
    project = Path(data["project"])
    assert (project.parent / "Plugins/JSBSim/Binaries/Win64/JSBSim.dll").is_file()
    assert not (project.parent / "Saved").exists()
    with pytest.raises(FileNotFoundError, match="build has not produced"):
        native.activate(root, setup)
    assert not (root / ".runtime/native.json").exists()
    cpp = (project.parent / "Source/UEReferenceApp/OxcartPlane.cpp").read_text()
    assert "TickDemo(Dt)" not in cpp and "\n\tSendControls();" not in cpp
    assert "BoundToAddress(FIPv4Address(127, 0, 0, 1))" in cpp
    assert 'TEXT("OxcartCaptions")' not in cpp
    assert "FQuat::Slerp" in cpp and "BuildTerrain();" in cpp and "BuildMeshFromStl()" in cpp
    assert "bSceneReady = bFlatLocal || TileBuild.Settled" in cpp
    assert "WorkspaceWarmFrames = (bSceneReady &&" in cpp
    assert "LocalKeys[Slot].Z == Step" in cpp and "Tile->UpdateMeshSection(" in cpp
    assert 'TEXT("RedpointStatus")' in cpp and 'BoundToPort(9006)' in cpp
    assert ' * 0.01f' not in cpp  # Metre-sized engine meshes retain metre dimensions.
    assert "Session != RedpointSession" in cpp and "Sequence <= StatusSequence" in cpp
    assert "Size > 4096u" in cpp and "N < 32" in cpp
    assert "SendControls();" not in cpp and "RecvFrom" not in cpp
    assert '"Json"' in (project.parent / "Source/UEReferenceApp/UEReferenceApp.Build.cs").read_text()
    put(project.parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll", b"new build")
    scenario_path = native.activate(root, setup)
    scenario = json.loads(scenario_path.read_text())
    assert scenario["require_viewer"]
    assert scenario["viewer_status"]
    assert scenario["sitl_terrain"] is False
    assert scenario["viewer_command"][1] == str(project)
    assert scenario["viewer_command"][-1] == "-OxcartStl=" + result["paths"]["stl"]
    assert len(scenario["mission_planner_command"]) == 1
    assert {p: p.read_bytes() for p in before} == before
    assert {p: p.read_bytes() for p in vendor_before} == vendor_before


def test_sitl_terrain_setting_preserves_the_aircraft_and_route(tmp_path):
    from skyfall.model import prepare, resolve
    scenario = default_scenario()
    baseline, xml = resolve(scenario)
    assert "TERRAIN_ENABLE" not in baseline["autopilot"]["params"]
    for enabled in (False, True):
        native_scenario = dict(scenario, sitl_terrain=enabled)
        model, actual_xml = resolve(native_scenario)
        assert model["autopilot"]["params"].pop("TERRAIN_ENABLE") == int(enabled)
        assert model == baseline and actual_xml == xml
        run = prepare(native_scenario, tmp_path / str(enabled))
        assert f"TERRAIN_ENABLE {int(enabled)}" in (run / "sitl/defaults.parm").read_text().splitlines()
    with pytest.raises(ValueError, match="sitl_terrain"):
        resolve(dict(scenario, sitl_terrain="false"))


def test_refresh_reuses_inputs_preserves_flight_settings_and_activates_only_after_build(installation):
    root, _, env = installation
    setup = native.prepare_native(root, native.discover(root, environ=env))
    original = json.loads(setup.read_text())
    put(Path(original["project"]).parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll", b"first build")
    active = native.activate(root, setup)
    scenario = json.loads(active.read_text())
    scenario.update(name="My custom flight", duration_s=720,
                    overrides={"environment": {"wind_mps": [2, 0, 0]}})
    scenario["viewer_command"] += ["-ResX=1280"]
    active.write_text(json.dumps(scenario))
    before = (root / ".runtime/native.json").read_bytes()
    refreshed = native.prepare_refresh(root)
    data = json.loads(refreshed.read_text())
    assert refreshed != setup and data["paths"] == original["paths"]
    assert data["scenario"]["overrides"] == scenario["overrides"]
    assert data["scenario"]["duration_s"] == 720 and data["scenario"]["name"] == "My custom flight"
    assert data["scenario"]["viewer_command"][-1] == "-ResX=1280"
    assert data["scenario"]["viewer_command"][1] != scenario["viewer_command"][1]
    assert "native_setup" not in data["scenario"]
    with pytest.raises(FileNotFoundError): native.activate(root, refreshed)
    assert (root / ".runtime/native.json").read_bytes() == before
    assert json.loads(active.read_text()) == scenario


def test_refresh_missing_source_does_not_replace_active_configuration(installation):
    root, source, env = installation
    setup = native.prepare_native(root, native.discover(root, environ=env))
    data = json.loads(setup.read_text())
    put(Path(data["project"]).parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll")
    native.activate(root, setup)
    before = (root / ".runtime/native.json").read_bytes()
    source.unlink()
    with pytest.raises(ValueError, match="Native setup is incomplete"): native.prepare_refresh(root)
    assert (root / ".runtime/native.json").read_bytes() == before


def test_setup_reports_missing_prerequisites_without_installing(tmp_path):
    root = tmp_path / "skyfall"
    missing = tmp_path / "uninstalled"
    # An empty environ still permits the native Program Files/C:/Tools defaults.
    # Isolate every search root so installed Windows runtimes cannot satisfy this test.
    result = native.discover(root, uproject=missing / "UEReferenceApp.uproject",
        environ={"ProgramFiles": str(missing / "Program Files"),
                 "ProgramFiles(x86)": str(missing / "Program Files (x86)")})
    assert not result["ready"]
    assert {problem.split(":")[0] for problem in result["problems"]} == {"sitl", "stl", "uproject", "unreal", "mission_planner"}
    assert not root.exists()
    assert not missing.exists()


def test_native_workspace_fits_reported_windows_build_paths(installation):
    root, _, env = installation
    result = native.discover(root, environ=env)
    setup = native.prepare_native(root, result)
    project = Path(json.loads(setup.read_text())["project"])
    windows_root = PureWindowsPath(r"C:\Users\pilot\OneDrive\Desktop\OXCART\redpoint")
    windows_viewer = windows_root / project.parent.relative_to(root)
    action_dir = ("Plugins/JSBSimFlightDynamicsModel/Intermediate/Build/Win64/x64/"
                  "UnrealEditor/Development/JSBSimFlightDynamicsModelEditor")
    # Actual failing UBT actions from the user's UE 5.7 build, including its
    # longest response file. These must fit at the real checkout location.
    filenames = ["Definitions.JSBSimFlightDynamicsModelEditor.h",
                 "Module.JSBSimFlightDynamicsModelEditor.cpp.dep.json",
                 "Module.JSBSimFlightDynamicsModelEditor.cpp.obj",
                 "Module.JSBSimFlightDynamicsModelEditor.cpp.obj.rsp",
                 "Module.JSBSimFlightDynamicsModelEditor.cpp.sarif",
                 "UnrealEditor-JSBSimFlightDynamicsModelEditor.dll.rsp",
                 "UnrealEditor-JSBSimFlightDynamicsModelEditor.lib",
                 "UnrealEditor-JSBSimFlightDynamicsModelEditor.lib.rsp"]
    assert max(len(str(windows_viewer / action_dir / name)) for name in filenames) < 260
    native.check_windows_build_path(windows_viewer)
    old_viewer = windows_root / ".runtime/native-20261030T003917-095adfc9/viewer"
    with pytest.raises(ValueError, match="268 characters"):
        native.check_windows_build_path(old_viewer)
    # Reconfiguration still creates a fresh copy instead of reusing build output.
    assert native.prepare_native(root, result) != setup
    assert setup.is_file()


def test_long_windows_path_fails_before_copy_and_preserves_active_setup(installation, monkeypatch):
    root, source, env = installation
    # Include the actual plugin directory so the Windows preflight is enabled.
    (source.parent / "Plugins/JSBSimFlightDynamicsModel").mkdir()
    result = native.discover(root, environ=env)
    long_root = root / ("nested-" * 12)
    pointer = put(long_root / ".runtime/native.json", b'{"previous": true}')
    before = set(pointer.parent.iterdir())
    monkeypatch.setattr(native, "sys", SimpleNamespace(platform="win32"))
    with pytest.raises(ValueError, match="shorter SKYFALL checkout path"):
        native.prepare_native(long_root, result)
    assert set(pointer.parent.iterdir()) == before
    assert pointer.read_bytes() == b'{"previous": true}'


def test_multiple_engines_use_project_association_or_require_selection(installation):
    root, project, env = installation
    other = Path(env["ProgramFiles"]) / "Epic Games/UE_5.8/Engine/Binaries/Win64/UnrealEditor.exe"
    put(other)
    assert native.discover(root, environ=env)["paths"]["unreal"].endswith("UE_5.7")
    project.write_text('{}')
    result = native.discover(root, environ=env)
    assert result["paths"]["unreal"] is None
    assert any(p.startswith("unreal:") for p in result["problems"])


def test_linux_binary_and_lfs_pointer_are_not_native_runtime_assets(installation):
    root, _, env = installation
    sim = root.parent / "software/Simulation"
    (sim / "sitl/ArduPlane.exe").write_bytes(b"\x7fELF")
    (sim / "assets/edf_demo_assembly.stl").write_text("version https://git-lfs.github.com/spec/v1\n")
    result = native.discover(root, environ=env)
    assert not result["ready"]
    assert any("Linux/WSL" in p for p in result["problems"])
    assert any("Git LFS pointer" in p for p in result["problems"])


def test_changed_runtime_does_not_activate_configuration(installation):
    root, _, env = installation
    result = native.discover(root, environ=env)
    setup = native.prepare_native(root, result)
    project = Path(json.loads(setup.read_text())["project"])
    put(project.parent / "Binaries/Win64/UnrealEditor-UEReferenceApp.dll")
    Path(result["paths"]["sitl"]).write_bytes(b"MZ changed")
    with pytest.raises(ValueError, match="sitl changed"):
        native.activate(root, setup)
    assert not (root / ".runtime/native.json").exists()


def test_output_and_source_links_cannot_write_outside_redpoint(installation, tmp_path):
    root, source, env = installation
    with pytest.raises(ValueError, match="inside skyfall"):
        native.owned(root, tmp_path / "outside.json")
    link = source.parent / "Content/linked"
    try: link.symlink_to(tmp_path, target_is_directory=True)
    except OSError: pytest.skip("Creating symlinks requires local permission")
    with pytest.raises(ValueError, match="link/junction"):
        native.prepare_native(root, native.discover(root, environ=env))


def test_windows_viewer_observes_owned_sockets_without_competing_for_ports(monkeypatch):
    import psutil

    def listener(ip, port):
        return SimpleNamespace(laddr=SimpleNamespace(ip=ip, port=port))

    endpoints = [listener("0.0.0.0", 9003), listener("192.0.2.1", 9006)]
    child = SimpleNamespace(net_connections=lambda kind: endpoints)
    viewer = SimpleNamespace(pid=42, children=lambda recursive: [child], net_connections=lambda kind: [])
    monkeypatch.setattr(session, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(psutil, "Process", lambda pid: viewer)
    monkeypatch.setattr(session.socket, "socket", lambda *args: pytest.fail("Should not bind a viewer port"))
    assert session._viewer_ports_ready(viewer, (9003,))
    assert not session._viewer_ports_ready(viewer, (9003, 9006))
    endpoints.append(listener("127.0.0.1", 9006))
    assert session._viewer_ports_ready(viewer, (9003, 9006))


def test_windows_restricted_viewer_table_still_requires_a_bound_port(monkeypatch):
    import psutil
    def restricted(kind):
        raise RuntimeError("GetExtendedUdpTable failed")
    viewer = SimpleNamespace(pid=42, children=lambda recursive: [], net_connections=restricted)
    monkeypatch.setattr(session, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(psutil, "Process", lambda pid: viewer)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        assert session._viewer_ports_ready(viewer, (port,))
    assert not session._viewer_ports_ready(viewer, (port,))


def test_instrumented_viewer_waits_for_actor_ticks_before_sending_poses(tmp_path, monkeypatch):
    proc = SimpleNamespace(poll=lambda: None)
    stop = threading.Event()
    monkeypatch.setattr(session, "_viewer_ports_ready", lambda *_: True)
    log = tmp_path / "viewer-frames.csv"
    assert session.wait_for_viewer(proc, stop, timeout=0, frame_log=log)
    for incomplete in (b"frame,frame_s\n", b"frame,frame_s\n0,0."):
        log.write_bytes(incomplete)
        with pytest.raises(TimeoutError, match="actor frame"):
            session.wait_for_viewer(proc, stop, timeout=0, frame_log=log)
    log.write_bytes(b"frame,frame_s\n0,0.016\n")
    assert session.wait_for_viewer(proc, stop, timeout=0, frame_log=log)


def test_viewer_readiness_is_cancellable_and_requires_listener():
    running = SimpleNamespace(poll=lambda: None)
    stop = threading.Event()
    stop.set()
    assert session.wait_for_viewer(running, stop) is False
    with pytest.raises(RuntimeError, match="Unreal exited"):
        session.wait_for_viewer(SimpleNamespace(poll=lambda: 1), threading.Event())
    with pytest.raises(TimeoutError, match="did not open"):
        session.wait_for_viewer(running, threading.Event(), timeout=0)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
        listener.bind(("127.0.0.1", 9003))
        assert session.wait_for_viewer(running, threading.Event(), timeout=0)
        with pytest.raises(OSError): session.ports_available(timeout=0, viewer=True)


@pytest.mark.parametrize("field,value", [("mission_planner_command", "shell command"), ("require_viewer", "yes"), ("require_viewer", True)])
def test_invalid_native_scenario_settings_fail(field, value):
    scenario = default_scenario()
    scenario[field] = value
    with pytest.raises(ValueError): validate_scenario(scenario)


@pytest.mark.parametrize("upload_succeeds", [True, False])
def test_session_launches_gcs_only_after_upload_and_cleans_owned_processes(tmp_path, monkeypatch, upload_succeeds):
    from skyfall import mission
    scenario = default_scenario()
    scenario["sitl_executable"] = str(put(tmp_path / "installed SITL/ArduPlane.exe"))
    scenario["mission_planner_command"] = [str(put(tmp_path / "Mission Planner/MissionPlanner.exe"))]
    processes = []
    stop = threading.Event()

    class Process:
        def __init__(self, argv, cwd, stdout, **kwargs):
            self.argv, self.cwd, self.pid, self.returncode = argv, cwd, len(processes) + 100, None
            assert not kwargs.get("shell")
            processes.append(self)
            if "skyfall.worker" in argv: stdout.write("BRIDGE_READY\n"); stdout.flush()
        def poll(self): return self.returncode
        def terminate(self): self.returncode = 0
        def wait(self, **kwargs): self.returncode = 0; return 0

    def fly(model, stop_event, emit, on_uploaded, on_event):
        assert len(processes) == 2  # bridge and SITL, no GCS during upload
        if not upload_succeeds: raise RuntimeError("mission rejected")
        on_uploaded()
        return "disarmed"

    monkeypatch.setattr(session.subprocess, "Popen", Process)
    monkeypatch.setattr(session, "Recorder", lambda *_, viewer_port: SimpleNamespace(error=None, start=lambda: None, close=lambda: None))
    monkeypatch.setattr(session.socket, "create_connection", lambda *_, **__: SimpleNamespace(
        settimeout=lambda _: None, recv=lambda _: b"", shutdown=lambda _: None, close=lambda: None))
    monkeypatch.setattr(mission, "fly", fly)
    if upload_succeeds:
        session.run_session(scenario, tmp_path / "run", fly_mission=True, stop_event=stop, emit=lambda _: None)
        assert processes[-1].argv == [*scenario["mission_planner_command"], "-config",
                                      str(tmp_path / "run/mission-planner-sitl.xml")]
        assert processes[-1].cwd == str(tmp_path / "Mission Planner")
    else:
        with pytest.raises(RuntimeError, match="mission rejected"):
            session.run_session(scenario, tmp_path / "run", fly_mission=True, stop_event=stop, emit=lambda _: None)
        assert len(processes) == 2
    assert all(p.poll() is not None for p in processes)


def test_fresh_sitl_waits_for_readiness_before_upload_or_gcs(monkeypatch):
    from pymavlink import mavutil
    from skyfall import mission
    from skyfall.model import resolve
    order = []
    class Mav:
        target_system = 1
        target_component = 1
        def __init__(self): self.mav = self
        def heartbeat_send(self, *_): pass
        def request_data_stream_send(self, *_): pass
        def command_long_send(self, *args):
            assert args[2] == 400 and args[4:6] == (1, 0)  # normal arm, no force magic
            order.append("arm")
        def set_mode_apm(self, _): pass
        def close(self): order.append("closed")
        messages = iter([("HEARTBEAT", {"base_mode": 0}), ("EKF_STATUS_REPORT", {"flags": 55}),
                         ("HEARTBEAT", {"base_mode": 128}),
                         ("HEARTBEAT", {"base_mode": 128, "custom_mode": 10}),
                         ("HEARTBEAT", {"base_mode": 0})])
        def recv_match(self, **_):
            kind, fields = next(self.messages)
            if kind == "EKF_STATUS_REPORT": order.append("ready")
            return SimpleNamespace(**fields, autopilot=3, get_type=lambda: kind,
                                   get_srcSystem=lambda: 1, get_srcComponent=lambda: 1,
                                   get_fieldnames=lambda: [*fields, "autopilot"])
    monkeypatch.setattr(mavutil, "mavlink_connection", lambda *_, **__: Mav())
    monkeypatch.setattr(mission, "transfer", lambda *_, **__: order.append("upload verified"))
    model, _ = resolve(default_scenario())
    assert mission.fly(model, threading.Event(), on_uploaded=lambda: order.append("gcs ready")) == "disarmed"
    assert order == ["ready", "upload verified", "gcs ready", "arm", "closed"]


def test_autoland_marker_matches_configuration_without_changing_route():
    from skyfall.model import resolve
    from skyfall.mission import mission_items
    model, _ = resolve(default_scenario())
    ordinary = mission_items(model)
    assert [item[0] for item in ordinary] == [16, 22, 16, 16, 16, 16, 21]
    model['autopilot']['params']['RTL_AUTOLAND'] = 1
    with_rtl = mission_items(model)
    assert with_rtl[-3][0] == 189
    assert [item for item in with_rtl if item[0] != 189] == ordinary
