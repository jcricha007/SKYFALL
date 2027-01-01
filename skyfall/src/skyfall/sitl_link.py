"""Observe the local simulation link and configure Mission Planner's SITL endpoint."""
from copy import deepcopy
import json
import os
from pathlib import Path
import time
from xml.etree import ElementTree

from .mission import ObservedConnection
from .native import owned
from .scenario import load_scenario


def project_root():
    selected = os.environ.get("SKYFALL_RUNTIME_ROOT")
    if selected:
        root = Path(selected)
        if not root.is_absolute() or str(root).startswith("\\\\") or not root.is_dir():
            raise ValueError("SKYFALL_RUNTIME_ROOT must be an absolute local directory containing .runtime.")
        return root.resolve()
    for root in (Path.cwd(), Path.cwd() / "skyfall", Path(__file__).resolve().parents[2]):
        if (root / "pyproject.toml").is_file() and (root / "src/skyfall").is_dir():
            return root
    return Path.cwd()


def find_heli():
    path = os.getenv("SKYFALL_ARDUHELI")
    candidate = Path(path) if path else project_root()/".runtime/native-windows/heli/ArduHeli.exe"
    return candidate if candidate.is_absolute() and not candidate.as_posix().startswith("//") and candidate.is_file() else None


def local_sitl_scenario(scenario, root=None, *, allow_missing=False):
    """Resolve the run's native executables without modifying the flight scenario."""
    local_profile = root is None and bool(os.environ.get("SKYFALL_RUNTIME_ROOT"))
    root = project_root() if root is None else Path(root)
    result = deepcopy(scenario)
    saved = {}
    pointer = root / ".runtime/native.json"
    if (local_profile or not result.get("sitl_executable")) and pointer.is_file():
        data = json.loads(owned(root, pointer).read_text())
        saved = load_scenario(owned(root, data["scenario"]))
        if local_profile and not result.get("viewer_command") and saved.get("require_viewer"):
            # Runtime configuration applies to this launch copy only. Never
            # replace the document's mission, model, weather or HELIX revision.
            for key in ("viewer_command", "viewer_status", "require_viewer"):
                if key in saved:
                    result[key] = saved[key]
    if not result.get("sitl_executable"):
        candidates = [root / ".runtime/native-windows/sitl/ArduPlane.exe"]
        if not local_profile:
            candidates.append(root.parent / "software/Simulation/sitl/ArduPlane.exe")
        override = os.environ.get("SKYFALL_SITL")
        if override and (not Path(override).is_absolute() or override.startswith("\\\\")):
            raise ValueError("SKYFALL_SITL must be an absolute local executable path.")
        result["sitl_executable"] = override or saved.get("sitl_executable") or next(
            (str(path) for path in candidates if path.is_file()), "")
    if not allow_missing and (not result["sitl_executable"] or not Path(result["sitl_executable"]).expanduser().is_file()):
        raise ValueError("Choose a local ArduPlane SITL executable in Mission setup → Locate ArduPlane.")
    if "mission_planner_command" not in result:
        if "mission_planner_command" in saved:
            result["mission_planner_command"] = saved["mission_planner_command"]
        elif os.name == "nt":
            for key in ("ProgramFiles(x86)", "ProgramFiles"):
                if os.environ.get(key):
                    exe = Path(os.environ[key]) / "Mission Planner/MissionPlanner.exe"
                    if exe.is_file():
                        result["mission_planner_command"] = [str(exe)]
                        break
    return result


def connect_scenario(scenario, root=None):
    result = local_sitl_scenario(scenario, root)
    result.update(viewer_command=[], viewer_status=False, require_viewer=False, flight_mode="mission")
    result.pop("native_setup", None)
    return result


def planner_launch(command, run):
    """Unmodified custom launchers keep their own connection policy."""
    if len(command) != 1 or Path(command[0]).name.casefold() != "missionplanner.exe":
        return list(command), False
    profile = Path(run).resolve() / "mission-planner-sitl.xml"
    connection = {"Label": "SKYFALL SITL", "Enabled": True, "Protocol": "Tcp",
                  "Direction": "Outbound", "Format": "MAVLink", "ConfigString": "127.0.0.1", "Port": 5762}
    config = ElementTree.Element("Config")
    ElementTree.SubElement(config, "AutoConnect").text = json.dumps([connection])
    with profile.open("xb") as stream:
        ElementTree.ElementTree(config).write(stream, encoding="utf-8", xml_declaration=True)
    return [*command, "-config", str(profile)], True


class SitlMonitor:
    """Passive MAVLink client on the supervisor-owned SITL controller port."""
    def __init__(self, stop, journal, observe=None):
        self.stop = stop
        self.journal = journal
        self.observe = observe
        self.link = None
        self.heartbeats = 0
        self.source = None
        self.started = time.monotonic()
        self.retry_at = self.started

    def received(self, kind, fields):
        if kind == "HEARTBEAT":
            if fields.get("type") != 1 or fields.get("autopilot") != 3:
                raise RuntimeError("Expected a fixed-wing ArduPilot heartbeat on local SITL port 5763")
            self.heartbeats += 1
            self.source = self.link.source
        if self.observe:
            self.observe(kind, fields)

    def poll(self):
        from pymavlink import mavutil
        now = time.monotonic()
        if not self.heartbeats and now - self.started > 20:
            raise TimeoutError("No ArduPlane heartbeat on TCP 127.0.0.1:5763 within 20 seconds")
        if self.link is None:
            if now < self.retry_at:
                return
            try:
                connection = mavutil.mavlink_connection("tcp:127.0.0.1:5763", source_system=254, retries=0)
            except OSError:
                self.retry_at = now + .25
                return
            self.link = ObservedConnection(connection, self.stop, self.journal, on_observation=self.received)
        try:
            self.link.recv_match(type="HEARTBEAT", blocking=False, timeout=.05)
        except InterruptedError:
            if not self.stop.is_set():
                raise

    def close(self):
        if self.link:
            self.link.close()


def _owned_peer_sockets(pid, *, server):
    """Map matching peer addresses to their actual owners in this launch tree."""
    import psutil
    root = psutil.Process(pid)
    complete = True
    try:
        children = root.children(recursive=True)
    except psutil.AccessDenied:
        children = []
        complete = False

    owners = {}
    endpoint = ("127.0.0.1", 5762)
    for process in (root, *children):
        try:
            connections = process.net_connections(kind="tcp4")
            if not process.is_running():
                # The PID may have been recycled since the tree was sampled.
                if process is root:
                    complete = False
                continue
        except psutil.NoSuchProcess:
            if process is root:
                complete = False
            continue  # Short-lived helpers can exit between samples.
        except (psutil.AccessDenied, OSError):
            complete = False
            continue
        except RuntimeError as exc:
            # psutil can surface this Windows API failure as RuntimeError rather
            # than AccessDenied. Missing observation is not connection evidence.
            if str(exc) != "GetExtendedTcpTable failed":
                raise
            complete = False
            continue
        for connection in connections:
            local, remote = connection.laddr, connection.raddr
            target, peer = (local, remote) if server else (remote, local)
            if connection.status == psutil.CONN_ESTABLISHED and target == endpoint and peer:
                owners[peer] = process.pid
    return owners, complete


class PlannerLink:
    """Observe the TCP pair owned by this run without connecting to a SITL port."""
    def __init__(self, planner, sitl):
        self.planner = planner
        self.sitl = sitl
        self.start = time.monotonic()
        self.next_check = self.start
        self.state = None
        self.socket_owners = None

    def change(self):
        import psutil
        now = time.monotonic()
        if now < self.next_check:
            return None
        self.next_check = now + 1
        socket_owners = None
        if self.planner.poll() is not None or self.sitl.poll() is not None:
            state = "process-exited"
        else:
            try:
                clients, clients_complete = _owned_peer_sockets(self.planner.pid, server=False)
                servers, servers_complete = _owned_peer_sockets(self.sitl.pid, server=True)
                matches = clients.keys() & servers.keys()
                if matches:
                    peer = min(matches)
                    socket_owners = (clients[peer], servers[peer])
                    state = "tcp-established"
                elif not (clients_complete and servers_complete):
                    state = "observation-unavailable"
                elif self.state in ("tcp-established", "disconnected"):
                    state = "disconnected"
                else:
                    state = "waiting" if now - self.start < 30 else "unconfirmed"
            except (psutil.Error, OSError):
                state = "observation-unavailable"
        if state == self.state and socket_owners == self.socket_owners:
            return None
        self.state = state
        self.socket_owners = socket_owners
        planner_owner, sitl_owner = socket_owners or (None, None)
        return {"state": state, "planner_socket_pid": planner_owner, "sitl_socket_pid": sitl_owner, "endpoint": "127.0.0.1:5762", "planner_pid": self.planner.pid,
                "sitl_pid": self.sitl.pid, "seconds_since_launch": round(now - self.start, 3)}
