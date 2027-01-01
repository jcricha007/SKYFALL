"""Exercise local link policy and the supervisor with real TCP, MAVLink, UDP and JSBSim."""
import os
import socket
import time
from types import SimpleNamespace

import psutil
import json
from pathlib import Path
import subprocess
import sys
import threading
from xml.etree import ElementTree

import pytest

from test_desktop import workbench
from skyfall import session, world_replay
from skyfall.flight_events import inspect_flight_events
from skyfall.inspection import inspect_run
from skyfall.scenario import default_scenario
from skyfall.sitl_link import PlannerLink, connect_scenario, planner_launch


def test_connect_uses_active_installation_without_altering_native_flight(tmp_path):
    run = tmp_path / ".runtime/native"
    run.mkdir(parents=True)
    exe = run / "ArduPlane.exe"
    exe.touch()
    active = dict(default_scenario(), sitl_executable=str(exe),
                  mission_planner_command=["custom.exe", "--explicit"], viewer_command=["viewer.exe"],
                  require_viewer=True, viewer_status=True)
    path = run / "scenario.json"
    path.write_text(json.dumps(active))
    (run.parent / "native.json").write_text(json.dumps({"scenario": str(path)}))
    original = default_scenario()
    original["overrides"] = {"mass": {"mass_kg": 1.1}}
    derived = connect_scenario(original, tmp_path)
    assert derived["sitl_executable"] == str(exe)
    assert derived["mission_planner_command"] == active["mission_planner_command"]
    assert derived["overrides"] == original["overrides"]
    assert not derived["require_viewer"] and not derived["viewer_status"] and not derived["viewer_command"]
    assert json.loads(path.read_text()) == active and original["sitl_executable"] == ""
    original.update(sitl_executable=str(exe), mission_planner_command=[])
    assert connect_scenario(original, tmp_path)["mission_planner_command"] == []
    original["sitl_executable"] = str(tmp_path / "missing")
    with pytest.raises(ValueError, match="Locate ArduPlane"):
        connect_scenario(original, tmp_path)


def test_staged_launch_ignores_exchange_and_sibling_executables(tmp_path, monkeypatch):
    from skyfall.sitl_link import local_sitl_scenario
    profile = tmp_path / "skyfall"
    profile.mkdir()
    for name in ("software/Simulation/sitl", ".runtime/native-windows/sitl"):
        folder = tmp_path / name
        folder.mkdir(parents=True)
        (folder / "ArduPlane.exe").touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SKYFALL_RUNTIME_ROOT", str(profile))
    monkeypatch.delenv("SKYFALL_SITL", raising=False)
    with pytest.raises(ValueError, match="Locate ArduPlane"):
        local_sitl_scenario(default_scenario())


def test_staged_launch_uses_local_runtime_only_on_a_copy(tmp_path, monkeypatch):
    from skyfall.sitl_link import local_sitl_scenario
    from skyfall.valinor_bundle import validate
    from skyfall import aircraft_project
    runtime = tmp_path / ".runtime/active"
    runtime.mkdir(parents=True)
    exe = runtime / "ArduPlane.exe"
    exe.touch()
    scenario = default_scenario()
    original = json.dumps(scenario)
    active = dict(scenario, sitl_executable=str(exe), viewer_command=["editor", "project"],
                  viewer_status=True, require_viewer=True, mission_planner_command=[], duration_s=123)
    path = runtime / "scenario.json"
    path.write_text(json.dumps(active))
    (runtime.parent / "native.json").write_text(json.dumps({"scenario": str(path)}))
    monkeypatch.setenv("SKYFALL_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.delenv("SKYFALL_SITL", raising=False)
    launched = local_sitl_scenario(scenario)
    assert launched["viewer_command"] == active["viewer_command"]
    assert launched["sitl_executable"] == str(exe) and launched["require_viewer"]
    assert launched["duration_s"] == scenario["duration_s"]
    assert not connect_scenario(scenario)["viewer_command"]
    assert json.dumps(scenario) == original
    validate(aircraft_project.create("Portable", scenario))
    other = runtime / "another.exe"
    other.touch()
    monkeypatch.setenv("SKYFALL_SITL", str(other))
    assert local_sitl_scenario(scenario)["sitl_executable"] == str(other)
    monkeypatch.setenv("SKYFALL_RUNTIME_ROOT", "relative")
    with pytest.raises(ValueError, match="absolute"):
        local_sitl_scenario(scenario)


def test_profile_targets_only_local_sitl_and_preserves_explicit_commands(tmp_path):
    exe = tmp_path / "a path with spaces/MissionPlanner.exe"
    for custom in ([str(exe), "-config", "mine.xml"], ["my-ground-station"]):
        assert planner_launch(custom, tmp_path) == (custom, False)
    argv, automatic = planner_launch([str(exe)], tmp_path)
    assert automatic and argv[:2] == [str(exe), "-config"]
    profile = json.loads(ElementTree.parse(argv[2]).findtext("AutoConnect"))
    assert profile == [{"Label": "SKYFALL SITL", "Enabled": True, "Port": 5762, "Protocol": "Tcp",
                        "Direction": "Outbound", "Format": "MAVLink", "ConfigString": "127.0.0.1"}]


@pytest.mark.parametrize("vehicle,ending,udp_reset,planner_delay,extra_client", [
    (1, "operator", False, 0, False), (1, "duration", False, 6, False),
    (1, "duration", True, 0, False), (1, "duration", False, 0, True),
    (2, "operator", False, 0, False), (1, "probe", False, 0, False),
])
def test_real_loopback_connect_observes_both_links_and_refuses_wrong_vehicle(tmp_path, monkeypatch, vehicle, ending, udp_reset, planner_delay, extra_client):
    # Substitute the two unavailable native executables only. Both ends of every
    # transport, the worker, heartbeat decoder, process table and journal are real.
    sitl = tmp_path / "ArduPlane.exe"
    planner = tmp_path / "MissionPlanner.exe"
    sitl.write_text(r'''
import os, select, socket, struct, time, sys
from pathlib import Path
from pymavlink import mavutil
listeners = {}
for port in (5760, 5762, 5763):
    listener = socket.socket()
    listener.bind(("127.0.0.1", port))
    listener.listen(1)
    listeners[listener] = port
clients = {}
wire = mavutil.mavlink.MAVLink(None, srcSystem=1, srcComponent=1)
heartbeat = wire.heartbeat_encode(int(sys.argv[1]), 3, 0, 0, 4).pack(wire)
udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
udp.settimeout(1)
inject_reset = sys.argv[2] == "reset"
frame = 0
while True:
    for listener in select.select(list(listeners), [], [], 0)[0]:
        # A second peer must not replace and close the already-connected GCS.
        clients.setdefault(listeners[listener], []).append(listener.accept()[0])
        if listeners[listener] == 5762: Path("fixture-server-owner").write_text(str(os.getpid()))
    if frame % 5 == 0:
        for port in (5762, 5763):
            for client in list(clients.get(port, [])):
                try: client.sendall(heartbeat)
                except OSError:
                    clients[port].remove(client)
                    client.close()
    for client in list(clients.get(5763, [])):
        if select.select([client], [], [], 0)[0]:
            try: data = client.recv(2048)
            except OSError: data = b""
            if data: Path("unexpected-controller-write").write_bytes(data)
            else:
                clients[5763].remove(client)
                client.close()
    udp.sendto(struct.pack("<HHI16H", 18458, 50, frame, *([1500,1500,1100,1500] + [1500]*12)),
               ("127.0.0.1", 9002))
    try:
        udp.recv(4096)
        if inject_reset:
            # Exercise Winsock's reset path on every platform, with real sockets.
            inject_reset = False
            Path("fixture-udp-reset").touch()
            error = ConnectionResetError("simulated Winsock UDP reset")
            error.winerror = 10054
            raise error
    except socket.timeout: continue
    except ConnectionResetError as exc:
        # Winsock reports the bridge's closed UDP port after duration completion.
        # Keep this simulated SITL alive for the supervisor to stop; real bridge
        # failures are still detected by its unchanged process-exit checks.
        if getattr(exc, "winerror", None) != 10054: raise
        time.sleep(.01)
        continue
    if sys.argv[3] == "duration" and frame >= 25:
        # Hold simulation time using the real bridge's duplicate-frame protocol
        # until startup evidence is observed, then reach the finite duration.
        # This cannot manufacture ownership or a decoded GCS heartbeat.
        root = Path.cwd().parent
        if not ((root / "fixture-owned-transport").is_file()
                and (root / "fixture-received-heartbeat").is_file()):
            time.sleep(.05)
            continue
    frame += 1
    time.sleep(.005)
''')
    planner.write_text(r'''
import json, os, socket, sys, time
from pathlib import Path
from xml.etree import ElementTree
from pymavlink import mavutil
profile = Path(sys.argv[2])
entry, = json.loads(ElementTree.parse(profile).findtext("AutoConnect"))
# One case starts after the entire requested simulation duration. The fixture
# must wait for real readiness, not assume process launch means connected.
time.sleep(float(sys.argv[3]))
link = socket.create_connection((entry["ConfigString"], entry["Port"]), timeout=5)
parser = mavutil.mavlink.MAVLink(None)
while True:
    frames = parser.parse_buffer(link.recv(4096)) or []
    if any(m.get_type() == "HEARTBEAT" for m in frames):
        marker = profile.parent / "fixture-received-heartbeat"
        pending = marker.with_suffix(".tmp")
        pending.write_text(str(os.getpid()))
        pending.replace(marker)
        time.sleep(30)
''')
    popen = subprocess.Popen
    def launch(argv, **kwargs):
        if argv[0] == str(sitl):
            argv = [sys.executable, str(sitl), str(vehicle), "reset" if udp_reset else "normal", ending]
        elif argv[0] == str(planner):
            argv = [sys.executable, *argv, str(planner_delay)]
        return popen(argv, **kwargs)
    monkeypatch.setattr(session.subprocess, "Popen", launch)
    run = tmp_path / "flight"
    if ending == "probe":
        from skyfall import sitl_check
        # The fixture is Python. Exercise the passive listener, recorder
        # and shutdown without presenting this as a native runtime result.
        monkeypatch.setattr(sitl_check, "inspect_candidate", lambda _: SimpleNamespace(version="fixture"))
        result = sitl_check.check(sitl, run)
        assert result["passed"], result
        assert result["version"] == "fixture" and result["advancing_heartbeats"] >= 3
        assert result["observed_span_s"] >= 1 and not result["mission_requested"]
        assert json.loads((run / "sitl-check.json").read_bytes()) == result
        assert not (run / "session/sitl/unexpected-controller-write").exists()
        return
    config = dict(default_scenario(), sitl_executable=str(sitl), mission_planner_command=[str(planner)])
    if ending == "duration": config["duration_s"] = 5
    stop = threading.Event()
    try:
        psutil.Process(os.getpid()).net_connections(kind="tcp4")
        expected_transport = "tcp-established"
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        # Restricted PID namespaces can hide even this test's sockets. The
        # child must still receive a real heartbeat via the generated profile.
        expected_transport = "observation-unavailable"
    except RuntimeError as exc:
        if str(exc) != "GetExtendedTcpTable failed":
            raise
        expected_transport = "observation-unavailable"
    observed = threading.Event()
    extra_peers = []
    extra_heartbeat = threading.Event()
    # Bound failed readiness as well as process hangs, including deliberate
    # delayed GCS startup. The duration case must still end via the real worker.
    timeout = threading.Timer(30, stop.set)
    def message(text):
        if expected_transport in text:
            observed.set()
            (run / "fixture-owned-transport").touch()
            if extra_client and not extra_peers:
                # This peer belongs to pytest, not the owned GCS launch tree.
                # It must neither evict that GCS nor satisfy its ownership check.
                from pymavlink import mavutil
                peer = socket.create_connection(("127.0.0.1", 5762), timeout=5)
                extra_peers.append(peer)
                peer.settimeout(.2)
                parser = mavutil.mavlink.MAVLink(None)
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    try: data = peer.recv(4096)
                    except socket.timeout: continue
                    assert data, "Synthetic server closed the extra peer"
                    if any(frame.get_type() == "HEARTBEAT" for frame in parser.parse_buffer(data) or []):
                        extra_heartbeat.set()
                        break
                assert extra_heartbeat.is_set(), "Extra peer received no complete heartbeat"
        if text.startswith(("Session ended:", "Failed:")):
            # Close our extra client before stopping its server so TCP TIME_WAIT
            # stays on the ephemeral client port, not the next test's SITL port.
            for peer in extra_peers: peer.close()
    def on_pose(_):
        if ending == "operator" and observed.is_set() and (run / "fixture-received-heartbeat").is_file(): stop.set()
    timeout.start()
    try:
        if vehicle == 1:
            workspace = ending == "duration"
            finished = []
            def finish():
                finished.append(not (run / "report.json").exists())
            session.run_session(config, run, connect_only=True, stop_event=stop, on_pose=on_pose, emit=message,
                                workspace_relay=workspace, on_workspace_end=finish if workspace else None)
            assert finished == ([True] if workspace else [])
            if extra_client:
                assert len(extra_peers) == 1 and extra_heartbeat.is_set()
        else:
            with pytest.raises(RuntimeError, match="fixed-wing ArduPilot"):
                session.run_session(config, run, connect_only=True, stop_event=stop, emit=message)
    finally:
        timeout.cancel()
        for peer in extra_peers: peer.close()
    meta = json.loads((run / "run.json").read_text())
    assert meta["mode"] == "sitl-connect" and "mission" not in meta
    assert not (run / "sitl/unexpected-controller-write").exists()
    assert (run / "sitl/fixture-udp-reset").is_file() is udp_reset
    assert all(p["exit_code"] is not None for p in meta["processes"].values())
    if vehicle == 1:
        assert meta["state"] == ("duration-reached" if ending == "duration" else "stopped")
        assert meta["sitl_link"]["ready"] and meta["sitl_link"]["heartbeats"]
        transport = meta["mission_planner_link"]
        marker = run / "fixture-received-heartbeat"
        assert marker.is_file(), (
            f"Ground station received no heartbeat: {transport}. "
            f"Planner log: {(run / 'mission-planner.log').read_text(errors='replace')[-1200:]}"
        )
        assert transport["state"] == expected_transport, f"Ground station PID {marker.read_text()} decoded a heartbeat; last transport sample: {transport}"
        if expected_transport == "tcp-established":
            assert transport["planner_socket_pid"] == int(marker.read_text())
            assert transport["sitl_socket_pid"] == int((run / "sitl/fixture-server-owner").read_text())
        assert inspect_run(run)["consistent"]
        if ending == "duration":
            assert (run / "fixture-owned-transport").is_file()
            assert json.loads((run / "bridge-result.json").read_text())["status"] == "duration-reached"
            # Feed the supervisor's actual saved state and recorded JSBSim poses
            # into replay validation, without editing the source run or launching Unreal.
            viewer = tmp_path / "viewer.py"
            viewer.write_text("# Validation-only native viewer stand-in; never launched.\n")
            runtime = {"viewer_command": [sys.executable, str(viewer)]}
            recording, _, _, _ = world_replay.replay_context(run / "poses.jsonl", runtime)
            assert recording == run / "poses.jsonl"
            assert json.loads((run / "run.json").read_text()) == meta
    else:
        assert meta["state"] == "failed" and not meta["sitl_link"]["ready"]
        assert "mission-planner" not in meta["processes"]
    assert inspect_flight_events(run)["consistent"]
    session.ports_available()

def test_transport_requires_matching_owned_ends_and_tracks_disconnect(monkeypatch):
    client = ("127.0.0.1", 40001)
    server = ("127.0.0.1", 5762)
    def row(local, remote):
        return SimpleNamespace(laddr=local, raddr=remote, status=psutil.CONN_ESTABLISHED)
    table = {101: [row(client, server)], 102: [row(server, ("127.0.0.1", 40002))]}
    monkeypatch.setattr(psutil, "Process", lambda pid: SimpleNamespace(pid=pid, children=lambda recursive: [], is_running=lambda: True, net_connections=lambda kind: table[pid]))
    link = PlannerLink(SimpleNamespace(pid=101, poll=lambda: None), SimpleNamespace(pid=102, poll=lambda: None))
    assert link.change()["state"] == "waiting"
    table[102] = [row(server, client)]
    link.next_check = 0
    assert link.change()["state"] == "tcp-established"
    table[101] = []
    link.next_check = 0
    assert link.change()["state"] == "disconnected"


@pytest.mark.parametrize("client_owner,server_owner", [(101, 102), (111, 102), (101, 112), (111, 112)])
def test_transport_attributes_launcher_children_to_their_own_side(monkeypatch, client_owner, server_owner):
    # Windows venv launchers can have empty TCP tables while their child
    # interpreters hold both sockets. A different process must never satisfy
    # either side even if its peer tuple matches.
    client, server = ("127.0.0.1", 43001), ("127.0.0.1", 5762)
    rows = {pid: [] for pid in (101, 102, 111, 112, 999)}
    children = {101: [111], 102: [112]}
    class Process:
        def __init__(self, pid): self.pid = pid
        def net_connections(self, kind): return rows[self.pid]
        def children(self, recursive): return [Process(pid) for pid in children.get(self.pid, [])]
        def is_running(self): return True
    monkeypatch.setattr(psutil, "Process", Process)
    rows[client_owner] = [SimpleNamespace(laddr=client, raddr=server, status="ESTABLISHED")]
    rows[999] = [SimpleNamespace(laddr=server, raddr=client, status="ESTABLISHED")]
    link = PlannerLink(SimpleNamespace(pid=101, poll=lambda: None), SimpleNamespace(pid=102, poll=lambda: None))
    assert link.change()["state"] == "waiting"
    rows[server_owner] = rows.pop(999)
    link.next_check = 0
    observation = link.change()
    assert observation["state"] == "tcp-established"
    assert observation["planner_socket_pid"] == client_owner
    assert observation["sitl_socket_pid"] == server_owner
    rows[client_owner].clear()
    link.next_check = 0
    assert link.change()["state"] == "disconnected"


def test_desktop_connect_from_empty_default_does_not_start_a_mission(workbench, tmp_path, monkeypatch):
    from skyfall import desktop
    from test_desktop import pump_until
    exe = tmp_path / ".runtime/native-windows/sitl/ArduPlane.exe"
    exe.parent.mkdir(parents=True)
    exe.touch()
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(desktop, "connect_scenario", lambda scenario: connect_scenario(scenario, tmp_path))
    def run_session(scenario, run, **options):
        calls.append((scenario, options))
        options["on_director_event"]("sitl.ready", {"source": [1, 1]})
        options["on_director_event"]("gcs.transport", {"state": "tcp-established"})
        options["stop_event"].wait(8)
    monkeypatch.setattr(desktop, "run_session", run_session)
    workbench.connect_button.invoke()
    pump_until(workbench, lambda: "TCP connected" in workbench.gcs_status.get())
    assert "JSBSim telemetry received" in workbench.director_text.get()
    workbench.stop_button.invoke()
    pump_until(workbench, lambda: not workbench.task_active)
    assert "session ended" in workbench.gcs_status.get()
    assert len(calls) == 1
    scenario, options = calls[0]
    assert scenario["sitl_executable"] == str(exe) and not scenario["viewer_command"]
    assert options["connect_only"] and not options["fly_mission"] and not options["smoke"]
    assert workbench.scenario()["sitl_executable"] == ""
