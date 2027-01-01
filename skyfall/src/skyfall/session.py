"""Own only the processes, sockets and fresh run directory created for this session."""
from __future__ import annotations
from datetime import datetime, timezone
import errno
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from .model import prepare, write_json
from .telemetry import Recorder, read_poses
from .flight_events import FlightEvents
from .sitl_runtime import probe_startup, sitl_startup_error


def _sitl_workspace(run):
    """Keep high-rate simulator writes off synchronized Windows run folders."""
    destination = run / "sitl"
    temp = Path(tempfile.gettempdir()).resolve()
    # Same-volume renames preserve even large DataFlash logs without a copy.
    if temp.drive.casefold() != destination.resolve().drive.casefold():
        return destination
    return Path(tempfile.mkdtemp(prefix="redpoint-sitl-", dir=temp))


def _retain_sitl_files(workspace, run):
    destination = run / "sitl"
    if workspace == destination:
        return
    if (workspace.resolve().parent != Path(tempfile.gettempdir()).resolve()
            or not workspace.name.startswith("redpoint-sitl-")
            or destination.resolve() != run.resolve() / "sitl"):
        raise ValueError("Unexpected SITL workspace or output directory")
    for item in workspace.iterdir():
        target = destination / item.name
        if item.resolve().parent != workspace or target.exists() or target.is_symlink():
            raise ValueError(f"Cannot archive SITL output {item.name}")
        item.rename(target)
    workspace.rmdir()


def ports_available(timeout=1.0, viewer=False, viewer_status=False):
    deadline = time.monotonic() + timeout
    ports = [(socket.SOCK_DGRAM, 9002), (socket.SOCK_DGRAM, 19003),
             (socket.SOCK_STREAM, 5760), (socket.SOCK_STREAM, 5762), (socket.SOCK_STREAM, 5763)]
    if viewer: ports.append((socket.SOCK_DGRAM, 9003))
    if viewer_status: ports.append((socket.SOCK_DGRAM, 9006))
    for kind, port in ports:
        while True:
            try:
                with socket.socket(socket.AF_INET, kind) as sock:
                    sock.bind(("127.0.0.1", port))
                break
            except OSError as exc:
                in_use = exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048
                remaining = deadline - time.monotonic()
                if in_use and remaining > 0:
                    # Windows can finish releasing pending I/O after the child exits.
                    # Never enable address reuse or terminate an unrelated process.
                    time.sleep(min(.025, remaining))
                    continue
                protocol = "UDP" if kind == socket.SOCK_DGRAM else "TCP"
                raise OSError(exc.errno, f"{protocol} 127.0.0.1:{port} is unavailable: {exc}") from exc


def _viewer_ports_ready(proc, ports):
    """Observe our Windows viewer without binding its sockets during startup."""
    if sys.platform == "win32" and getattr(proc, "pid", None):
        try:
            import psutil
        except ImportError:
            pass  # Minimal installations can still use the portable check.
        else:
            try:
                viewer = psutil.Process(proc.pid)
                found = set()
                # A Windows launcher can delegate to a child process.
                for process in (viewer, *viewer.children(recursive=True)):
                    try:
                        query = getattr(process, "net_connections", None) or process.connections
                        sockets = query(kind="udp4")
                    except psutil.NoSuchProcess:
                        continue
                    found.update(s.laddr.port for s in sockets
                                 if s.laddr and s.laddr.ip in ("127.0.0.1", "0.0.0.0"))
                    if found.issuperset(ports):
                        return True
                return False
            except psutil.NoSuchProcess:
                return False  # The next poll reports the viewer exit.
            except (psutil.AccessDenied, OSError):
                pass
            except RuntimeError as exc:
                # Some Windows environments restrict access to the UDP table.
                if str(exc) != "GetExtendedUdpTable failed":
                    raise
    for port in ports:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", port))
            return False
        except OSError as exc:
            if not (exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048):
                raise
    return True


def wait_for_viewer(proc, stop_event, timeout=None, viewer_status=False, *, frame_log=None):
    """Wait for the listeners and, for instrumented viewers, the first actor ticks."""
    if timeout is None:
        try:
            timeout = int(os.environ.get("SKYFALL_VIEWER_TIMEOUT_S", "600" if frame_log else "120"))
        except ValueError:
            timeout = 0
        if not 1 <= timeout <= 1200:
            raise ValueError("SKYFALL_VIEWER_TIMEOUT_S must be a whole number from 1 to 1200")
    end = time.monotonic() + timeout
    ports_text = "9003 and 9006" if viewer_status else "9003"
    if sys.platform == 'win32' and getattr(proc, 'pid', None) and timeout > 0:
        # Leave startup clear of bind probes even when Windows denies table access.
        stop_event.wait(min(.25, timeout))
    while not stop_event.is_set():
        if proc.poll() is not None: raise RuntimeError(f"Unreal exited before readiness on UDP {ports_text}; see viewer.log and the copied project's Saved/Logs")
        if _viewer_ports_ready(proc, (9003, 9006) if viewer_status else (9003,)):
            # The native overlay writes the header before binding its ports.
            # Cold shader compilation can still stall the first frame for minutes.
            # Older, uninstrumented viewers never create a metrics file.
            if frame_log is None or not frame_log.is_file():
                return True
            try:
                with frame_log.open("rb") as stream:
                    stream.readline(512)
                    if stream.readline(512).endswith(b"\n"):
                        return True
            except PermissionError:
                pass  # A Windows writer can hold an exclusive handle during a flush.
            if time.monotonic() >= end:
                raise TimeoutError("Unreal opened its listeners but did not record an actor frame before timeout")
        elif time.monotonic() >= end:
            raise TimeoutError(f"Unreal did not open UDP {ports_text} within its startup timeout")
        stop_event.wait(.1)
    return False


def doctor(scenario):
    checks = {}
    modules = ["numpy", "PyYAML", "jsbsim", "pymavlink"]
    if scenario.get("mission_planner_command"):
        modules.append("psutil")
    for module in modules:
        try: checks[module] = importlib.metadata.version(module)
        except importlib.metadata.PackageNotFoundError: checks[module] = "MISSING"
    exe = Path(scenario.get("sitl_executable") or "__not_configured__")
    checks["ArduPlane"] = str(exe.resolve()) if exe.is_file() and (os.name == "nt" or os.access(exe, os.X_OK)) else "MISSING: set sitl_executable in scenario"
    if os.name == "nt" and exe.is_file():
        from .sitl_discovery import missing_runtime_files
        if missing := missing_runtime_files(exe):
            checks["ArduPlane"] = "MISSING beside ArduPlane: " + ", ".join(missing)
    cmd = scenario.get("viewer_command")
    checks["Unreal"] = "external viewer (optional)" if not cmd else ("configured" if Path(cmd[0]).is_file() else "MISSING viewer executable")
    from .world import validate_viewer, validate_world
    if scenario.get('require_viewer'):
        if not cmd or not Path(cmd[0]).is_file():
            checks["Unreal"] = "MISSING viewer executable"
        elif len(cmd) < 2 or not Path(cmd[1]).is_file():
            checks["Unreal"] = "MISSING viewer project"
        try:
            validate_viewer(scenario)
            if validate_world(scenario.get('world'))['mode'] != 'local':
                checks['Environment'] = 'Cesium configured; check streamed view locally'
        except (ValueError, OSError) as exc: checks['Environment'] = 'MISSING: ' + str(exc)
    cmd = scenario.get("mission_planner_command")
    checks["Mission Planner"] = "external GCS (optional)" if not cmd else ("configured" if Path(cmd[0]).is_file() else "MISSING Mission Planner executable")
    try: ports_available(viewer=bool(scenario.get("require_viewer")), viewer_status=bool(scenario.get("viewer_status"))); checks["ports"] = "available"
    except OSError as exc: checks["ports"] = f"BUSY: {exc}"
    return checks


def stop_process(proc, stop_file=None, on_action=None):
    on_action = on_action or (lambda method: None)
    if proc.poll() is not None: return
    if stop_file is not None:
        # A per-run request lets the owned Python worker close/flush resources on
        # Windows, where Popen.terminate() bypasses its finally blocks.
        try:
            on_action("stop-file")
            Path(stop_file).write_text("stop\n", encoding="ascii")
            proc.wait(timeout=5)
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    on_action("terminate")
    try: proc.terminate()
    except OSError:
        if proc.poll() is None: raise
    try: proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        on_action("kill")
        proc.kill()
        proc.wait(timeout=5)


def request_viewer_stop(proc, command, output):
    """Signal this run's viewer without waiting for teardown or blocking the bridge."""
    from .viewer_metrics import supports_shutdown
    frames = Path(output) / "viewer-frames.csv"
    request = frames.with_suffix(".csv.stop")
    receipt = frames.with_suffix(".csv.closed")
    supported = supports_shutdown(command)
    metrics = [arg for arg in command if arg.lower().split("=", 1)[0] == "-redpointmetrics"]
    if (supported and proc.poll() is None and frames.is_file() and not frames.is_symlink()
            and metrics == ["-RedpointMetrics=" + str(frames.resolve())]
            and not receipt.exists() and not receipt.is_symlink()):
        try:
            # Never overwrite an existing request, including a dangling link.
            with request.open("x", encoding="ascii") as stream:
                stream.write("stop\n")
            return supported, True
        except OSError:
            pass
    return supported, False


def stop_viewer(proc, command, output, on_action=None, *, pending=None, observe=None):
    """Reap only the owned viewer. EndPlay and process exit are separate events."""
    from .viewer_metrics import verify_shutdown
    frames = Path(output) / "viewer-frames.csv"
    supported, requested = (request_viewer_stop(proc, command, output) if pending is None else pending)
    actions = ["stop-file"] if requested else []

    def record(method):
        actions.append(method)
        if on_action:
            on_action(method)

    def wait_exit(seconds):
        if observe is None:
            return proc.wait(timeout=seconds)
        deadline = time.monotonic() + seconds
        while True:
            observe()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("viewer", seconds)
            try:
                return proc.wait(timeout=min(.05, remaining))
            except subprocess.TimeoutExpired:
                pass

    if requested:
        if pending is None and on_action:
            on_action("stop-file")
        try:
            wait_exit(12)
        except subprocess.TimeoutExpired:
            # Unreal can finish the frame log well before Windows unloads the
            # editor. Grant extra time only after checking the actual receipt.
            try:
                verify_shutdown(frames, proc.pid)
                wait_exit(18)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                pass
        except OSError:
            pass
    stop_process(proc, on_action=record)
    code = proc.poll()
    outcome = dict(supported=supported, exit_code=code, stop_requests=actions,
                   status="forced" if "terminate" in actions else "unconfirmed")
    if not actions:
        outcome["status"] = "early-exit"
    elif actions == ["stop-file"] and code == 0:
        try:
            outcome.update(frames=verify_shutdown(frames, proc.pid), status="graceful")
        except (OSError, ValueError) as exc:
            outcome["error"] = str(exc)
    return outcome


def report(run_dir):
    run = Path(run_dir)
    count, max_alt, max_speed, phases, duration = 0, None, None, set(), 0
    path = run / "poses.jsonl"
    if path.exists():
        for p in read_poses(path):
            count += 1
            max_alt = max(max_alt if max_alt is not None else -p.down, -p.down)
            max_speed = max(max_speed if max_speed is not None else p.airspeed, p.airspeed)
            phases.add(p.phase)
            duration = p.t
    result = {"schema_version": 1, "samples": count, "sim_time_s": duration,
              "max_altitude_agl_m": max_alt, "max_airspeed_mps": max_speed,
              "phases": sorted(phases), "model_status": "estimated-unvalidated"}
    write_json(run / "report.json", result)
    return result


def run_session(scenario, run_dir, smoke=False, fly_mission=False, stop_event=None, on_pose=None, emit=None,
                pilot_commands=None, on_observation=None, on_director_event=None, connect_only=False, on_viewer=None,
                on_planner=None, workspace_relay=False, on_workspace_end=None):
    from .session_contract import SessionContract
    output_existed=Path(run_dir).exists()
    contract=SessionContract('engine-smoke' if smoke else 'native',dict(scenario=scenario))
    contract.transition('running')
    def receive(pose):
        contract.sample(pose,contract.epoch)
        if on_pose:on_pose(pose)
    try:
        result=_run_session(scenario,run_dir,smoke,fly_mission,stop_event,receive,emit,
                            pilot_commands,on_observation,on_director_event,connect_only,on_viewer,on_planner,
                            workspace_relay,on_workspace_end)
        meta=json.loads((Path(run_dir)/'run.json').read_text())
        contract.transition('failed' if meta['state']=='failed' else 'stopped' if meta['state']=='stopped' else 'completed')
        return result
    except BaseException as exc:
        if contract.state=='running':contract.transition('failed',error=str(exc))
        raise
    finally:
        if not output_existed and Path(run_dir).is_dir():write_json(Path(run_dir)/'session-contract.json',contract.snapshot())


def _run_session(scenario, run_dir, smoke=False, fly_mission=False, stop_event=None, on_pose=None, emit=None,
                pilot_commands=None, on_observation=None, on_director_event=None, connect_only=False, on_viewer=None,
                on_planner=None, workspace_relay=False, on_workspace_end=None):
    if connect_only and (smoke or fly_mission):
        raise ValueError('Connect SITL runs independently of smoke and mission control')
    stop_event = stop_event or threading.Event()
    emit = emit or print
    cygwin = False
    if not smoke:
        exe = Path(scenario.get("sitl_executable") or "__not_configured__").expanduser().resolve()
        if not exe.is_file(): raise FileNotFoundError("Set sitl_executable to a local ArduPlane SITL binary")
        if os.name == "nt":
            from .sitl_discovery import runtime_dependencies
            required, missing = runtime_dependencies(exe)
            if missing:
                raise FileNotFoundError("Missing beside ArduPlane: " + ", ".join(missing))
            cygwin = "cygwin1.dll" in required
    require_viewer = bool(scenario.get("require_viewer")) and not smoke
    if not smoke:
        for field in ("viewer_command", "mission_planner_command"):
            command = scenario.get(field)
            if command and not Path(command[0]).is_file(): raise FileNotFoundError(f"{field}: executable is missing: {command[0]}")
    if require_viewer:
        from .world import validate_viewer
        validate_viewer(scenario)
    context_enabled = bool(scenario.get("viewer_status")) and require_viewer
    ports_available(viewer=require_viewer, viewer_status=context_enabled)
    if smoke:
        import copy
        scenario = copy.deepcopy(scenario)
        scenario["overrides"].setdefault("launch", {})["hold_before_launch_s"] = 0
    run = prepare(scenario, run_dir)
    meta = json.loads((run / "run.json").read_text())
    processes, logs, recorder, keeper = [], [], None, None
    keeper_thread = None
    sitl_workspace = None
    bridge = None
    mission_thread = None
    mission_result = {}
    gcs_ready = threading.Event()
    pose_seen = threading.Event()
    monitor = None
    planner_link = None
    viewer = None
    gcs_started = False
    journal = None
    viewer_context = publisher = world_status = None
    cleanup_errors = []
    primary_error = None
    initial_stop = stop_event.is_set()
    meta["state"] = "starting"
    meta["mode"] = "engine-smoke" if smoke else "sitl-mission" if fly_mission else "sitl-stack"
    if connect_only: meta["mode"] = "sitl-connect"
    flight_mode = scenario.get("flight_mode", "mission")
    if fly_mission and not smoke and flight_mode != "mission": meta["mode"] = "sitl-" + flight_mode
    def event(message):
        emit(message)
        with (run / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"utc": datetime.now(timezone.utc).isoformat(), "message": message}) + "\n")
        journal.record("session.message", {"message": message})
    def pose_received(pose):
        journal.observe_pose(pose)
        pose_seen.set()
        if on_pose: on_pose(pose)
    def observe_exit(name, proc, context):
        code = proc.poll()
        entry = meta["processes"][name]
        if code is not None and entry.get("exit_code") is None:
            entry.update(exit_code=code, exit_observed_utc=datetime.now(timezone.utc).isoformat(),
                         exit_context=context)
            journal.record("process.exited", {"name": name, "pid": proc.pid, "exit_code": code,
                "context": context, "stop_requested": bool(entry["stop_requests"])})
            write_json(run / "run.json", meta)
        return code
    def stop_requested(name, proc, method):
        meta["processes"][name]["stop_requests"].append(method)
        try: journal.record("process.stop_requested", {"name": name, "pid": proc.pid, "method": method})
        except Exception as exc: cleanup_errors.append(f"Stop event for {name}: {exc}")
    def spawn(name, command, cwd):
        if name == 'viewer' and on_viewer:
            from .viewer_dock import prepare_command
            command,window_receipt=prepare_command(command,run)
        log = (run / f"{name}.log").open("w")
        logs.append(log)
        from .world import viewer_environment
        env = viewer_environment() if name == 'viewer' else os.environ.copy()
        # Preserve source checkout invocation in worker; installed wheel needs no special path.
        env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent) + os.pathsep + env.get("PYTHONPATH", "")
        # Each side of the lockstep pair must be scheduled before the other
        # can advance. Keep rendering, GCS and unrelated processes at default.
        flags = 0
        if require_viewer and name in {"bridge", "sitl"}:
            flags = getattr(subprocess, "ABOVE_NORMAL_PRIORITY_CLASS", 0)
        proc = subprocess.Popen(command, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                                env=env, creationflags=flags)
        processes.append((name, proc))
        meta.setdefault("processes", {})[name] = {"pid": proc.pid, "argv": command,
            "log": f"{name}.log", "exit_code": None, "stop_requests": []}
        journal.record("process.started", {"name": name, "pid": proc.pid, "argv": command})
        write_json(run / "run.json", meta)
        if name == 'viewer' and on_viewer:
            meta['presentation']=on_viewer(proc,stop_event,window_receipt)
            write_json(run / "run.json", meta)
        return proc
    try:
        journal = FlightEvents(run)
        journal.record("session.started", {"mode": meta["mode"]})
        write_json(run / "run.json", meta)
        if initial_stop: return run
        if cygwin:
            meta["sitl_startup"] = startup = probe_startup(exe, "ArduPlane")
            if stop_event.is_set():
                return run
            if startup["status"] != "started":
                raise RuntimeError(startup["error"])
        # Let the native viewer finish startup before starting the physics clock
        # or mission. Its UDP listener is a readiness signal, not visual proof.
        if require_viewer:
            from .world import viewer_command, WorldStatus
            command, world_context = viewer_command(scenario, run, json.loads((run / "sim/model_resolved.json").read_text()))
            if world_context:
                meta['world'] = world_context
                world_status = WorldStatus(run, world_context)
            if context_enabled:
                from .viewer_status import ViewerStatus, StatusPublisher
                viewer_context = ViewerStatus(uuid.uuid4().hex)
                publisher = StatusPublisher(viewer_context)
                command.append(f"-RedpointSession={viewer_context.session_id}")
            viewer = spawn("viewer", command, run)
            event("Waiting for the native Unreal viewer to open UDP " + ("9003 and 9006" if context_enabled else "9003"))
            if not wait_for_viewer(viewer, stop_event, viewer_status=context_enabled,
                                   frame_log=run / "viewer-frames.csv"): return run
            event("Unreal pose listener is ready")
        # The bridge already sends a copy to Unreal. Never echo it a second time.
        command = [sys.executable, "-m", "skyfall.worker", str(run)]
        if workspace_relay and on_workspace_end is not None:
            recorder = Recorder(run, pose_received, viewer_port=None, on_stream_end=on_workspace_end)
            command.extend(["--stream-id", recorder.stream_id.hex])
        else:
            recorder = Recorder(run, pose_received, viewer_port=None)
        recorder.start()
        if not workspace_relay:
            command.extend(["--viewer-port", "9003"])
        if smoke: command += ["--smoke"]
        bridge = spawn("bridge", command, run)
        deadline = time.monotonic()+20
        while "BRIDGE_READY" not in (run / "bridge.log").read_text(errors="replace"):
            if observe_exit("bridge", bridge, "startup") is not None:
                raise RuntimeError(f"Bridge exited before readiness (code {bridge.returncode}); see bridge.log")
            if time.monotonic() > deadline: raise TimeoutError("Bridge startup timed out")
            if stop_event.wait(.05): return run
        if not smoke:
            model = json.loads((run / "sim/model_resolved.json").read_text())
            h = model["environment"]["home"]
            meta["sitl_sha256"] = hashlib.sha256(exe.read_bytes()).hexdigest()
            sitl_workspace = (_sitl_workspace(run) if os.name == "nt" and require_viewer
                              else run / "sitl")
            meta["sitl_workspace"] = str(sitl_workspace)
            sitl = spawn("sitl", [str(exe), "-w", "--model", "JSON:127.0.0.1", "--speedup", "1",
                "--defaults", str(run / "sitl/defaults.parm"), "--home",
                f"{h['lat']},{h['lon']},{h['alt_m']},{h['heading_deg']}"], sitl_workspace)
            deadline = time.monotonic()+30
            while keeper is None:
                if observe_exit("sitl", sitl, "startup") is not None:
                    raise RuntimeError(sitl_startup_error(sitl.returncode, run / "sitl.log"))
                if time.monotonic() > deadline: raise TimeoutError("SITL serial 5760 did not open")
                if stop_event.wait(.2): return run
                try: keeper = socket.create_connection(("127.0.0.1", 5760), timeout=.5)
                except OSError: pass
            keeper.settimeout(.5)
            def drain():
                while not stop_event.is_set():
                    try:
                        if not keeper.recv(8192): break
                    except socket.timeout: continue
                    except OSError: break
            keeper_thread = threading.Thread(target=drain, daemon=True)
            keeper_thread.start()
            event("SITL started. Waiting for mission upload before opening the ground station." if fly_mission
                  else "Local SITL process is ready.")
            if scenario.get("viewer_command") and viewer is None:
                viewer = spawn("viewer", scenario["viewer_command"], run)
            def observed(kind, fields):
                if viewer_context: viewer_context.observe(kind, fields)
                if on_observation: on_observation(kind, fields)
            if fly_mission:
                from .mission import fly
                director = None
                if flight_mode != "mission":
                    from .pilot import PilotDirector
                    director = PilotDirector(scenario, pilot_commands)
                def uploaded():
                    gcs_ready.set()
                    if viewer_context: viewer_context.uploaded()
                def mission():
                    try:
                        observation = {"on_observation": observed} if viewer_context or on_observation else {}
                        if director: observation["director"] = director
                        def record_event(kind, data):
                            journal.record(kind, data)
                            if on_director_event and kind.startswith("pilot."): on_director_event(kind, data)
                        result = {"status": fly(model, stop_event, event, on_uploaded=uploaded,
                                                on_event=record_event, **observation)}
                        if result["status"] == "disarmed-with-incomplete-show":
                            result["error"] = "Aircraft disarmed after autoland, but the aerobatic sequence was incomplete. Review pilot events."
                    except Exception as exc: result = {"error": str(exc)}
                    if director: result["pilot"] = director.summary
                    try: journal.record("mission.result", result)
                    except Exception as exc: result = {"error": f"Mission event recording failed: {exc}"}
                    mission_result.update(result)
                mission_thread = threading.Thread(target=mission, daemon=True)
                mission_thread.start()
            elif connect_only:
                from .sitl_link import SitlMonitor
                monitor = SitlMonitor(stop_event, journal.record, observed if viewer_context else on_observation)
                event("Waiting for ArduPlane heartbeat and JSBSim telemetry")
            else: gcs_ready.set()
        meta["state"] = "running"
        write_json(run / "run.json", meta)
        started = time.monotonic()
        while not stop_event.wait(.1):
            if publisher: publisher.send()
            if recorder.error: raise RuntimeError(f"Telemetry recorder failed: {recorder.error}")
            if world_status:
                world_observation = world_status.poll()
                if world_observation:
                    meta['world']['last_observation'] = world_observation
                    journal.record('viewer.world', world_observation)
                    if on_director_event: on_director_event('viewer.world', world_observation)
            # Observe optional viewer/GCS exits too, without making them fatal.
            exits = {name: observe_exit(name, proc, "running") for name, proc in processes}
            if require_viewer and exits.get("viewer") is not None:
                raise RuntimeError(f"Native Unreal viewer exited during the session (code {exits['viewer']}); see viewer.log and the copied project's Saved/Logs")
            if monitor:
                monitor.poll()
                if not gcs_ready.is_set():
                    if monitor.heartbeats and pose_seen.is_set():
                        gcs_ready.set()
                        event(f"SITL connected: ArduPlane {monitor.source} on TCP 5763 and JSBSim telemetry received.")
                        if on_director_event:
                            on_director_event("sitl.ready", {"source": monitor.source})
                    elif time.monotonic() - started > 30:
                        raise TimeoutError("SITL connection incomplete: waiting for ArduPlane heartbeat and JSBSim telemetry")
            if not smoke and gcs_ready.is_set() and not gcs_started and not stop_event.is_set():
                gcs_started = True
                command = scenario.get("mission_planner_command")
                if command:
                    from .sitl_link import PlannerLink, planner_launch
                    argv, automatic = planner_launch(command, run)
                    planner = spawn("mission-planner", argv, str(Path(argv[0]).parent))
                    if automatic:
                        planner_link = PlannerLink(planner, sitl)
                        if on_planner:
                            on_planner(planner)
                    event("Mission Planner auto-connect requested on TCP 127.0.0.1:5762." if automatic
                          else "Started configured ground station. Local SITL endpoint: TCP 127.0.0.1:5762.")
                else:
                    event("SITL available on TCP 127.0.0.1:5762 (external ground station optional).")
            if planner_link:
                observation = planner_link.change()
                if observation:
                    meta["mission_planner_link"] = observation
                    journal.record("gcs.transport", observation)
                    if on_director_event:
                        on_director_event("gcs.transport", observation)
                    detail = " Select TCP 127.0.0.1:5762 in Mission Planner to retry." if observation["state"] in {"disconnected", "unconfirmed"} else ""
                    event(f"Mission Planner transport: {observation['state']}.{detail}")
                    write_json(run / "run.json", meta)
            if exits.get("bridge") is not None and exits["bridge"] != 0:
                raise RuntimeError(f"Dynamics worker failed (code {exits['bridge']}); see bridge.log")
            if not smoke and exits.get("sitl") is not None:
                raise RuntimeError(f"SITL exited (code {exits['sitl']}); see sitl.log")
            if mission_result:
                if "error" in mission_result: raise RuntimeError(mission_result["error"])
                meta["mission"] = mission_result
                meta["state"] = "checks-completed" if flight_mode == "connectivity" else "mission-ended"
                break
            if exits.get("bridge") is not None:
                if monitor and not gcs_ready.is_set():
                    raise RuntimeError("Session ended before both ArduPlane heartbeat and JSBSim telemetry arrived")
                meta["state"] = "engine-smoke-completed" if smoke else "duration-reached"
                break
            if not smoke and time.monotonic()-started > scenario["duration_s"]/scenario["speedup"]+45:
                raise TimeoutError("Session wall-clock watchdog expired")
        else: meta["state"] = "stopped"
        event(f"Session ended: {meta['state']}")
        return run
    except BaseException as exc:
        if connect_only and isinstance(exc, KeyboardInterrupt):
            meta["state"] = "stopped"
            event("SITL connection stopped by operator")
            return run
        primary_error = exc
        meta["state"] = "failed"
        meta["error"] = str(exc)
        if journal:
            try: event(f"Failed: {exc}")
            except Exception as log_error: cleanup_errors.append(f"Failure event: {log_error}")
        raise
    finally:
        stop_event.set()
        # End rendering while telemetry is still flowing. Waiting for bridge
        # teardown first leaves the actor ticking on a stale final pose.
        pending_viewer = None
        for name, child in processes:
            if name == "viewer":
                try:
                    pending_viewer = request_viewer_stop(child, meta["processes"][name]["argv"], run)
                    if pending_viewer[1]:
                        stop_requested(name, child, "stop-file")
                except Exception as exc:
                    cleanup_errors.append(f"Viewer stop request: {exc}")
        if mission_thread: mission_thread.join(timeout=2)
        if monitor:
            meta["sitl_link"] = {"endpoint": "tcp:127.0.0.1:5763", "source": monitor.source,
                                 "heartbeats": monitor.heartbeats, "pose_received": pose_seen.is_set(),
                                 "ready": gcs_ready.is_set()}
            try: monitor.close()
            except OSError as exc: cleanup_errors.append(f"SITL monitor: {exc}")
        # Close our client before stopping SITL. Otherwise its server side can
        # retain port 5760 in TIME_WAIT and fail the next exclusive port probe.
        if keeper is not None:
            try: keeper.shutdown(socket.SHUT_RDWR)
            except OSError: pass  # The child may already have closed the peer.
            except Exception as exc: cleanup_errors.append(f"Keeper shutdown: {exc}")
            try: keeper.close()
            except Exception as exc: cleanup_errors.append(f"keeper: {exc}")
        if keeper_thread:
            keeper_thread.join(timeout=1)
            if keeper_thread.is_alive(): cleanup_errors.append("Keeper thread did not stop")
        # Keep the UDP peer alive until the bridge has flushed its final receipt.
        # Terminating SITL first can reset the bridge's recvfrom on Windows.
        for name, proc in sorted(reversed(processes), key=lambda item: item[0] != "bridge"):
            try: observe_exit(name, proc, "before-cleanup")
            except Exception as exc: cleanup_errors.append(f"Exit event for {name}: {exc}")
            try:
                def record_stop(method, n=name, p=proc):
                    stop_requested(n, p, method)
                if name == "viewer":
                    meta["viewer_shutdown"] = stop_viewer(proc, meta["processes"][name]["argv"], run,
                                                          record_stop, pending=pending_viewer)
                else:
                    stop_process(proc, stop_file=run / "stop.request" if proc is bridge else None,
                                 on_action=record_stop)
                code = observe_exit(name, proc, "cleanup")
                # A failure already observed in flight is the primary error.
                # Keep its finalized journal complete if cleanup itself succeeded.
                if (name == "bridge" and code != 0
                        and (primary_error is None or meta["processes"][name].get("exit_context") == "cleanup")):
                    cleanup_errors.append(f"Dynamics worker exited with code {code} during cleanup; see bridge.log")
            except Exception as exc:
                cleanup_errors.append(f"{name}: {exc}")
                try: journal.record("process.cleanup_failed", {"name": name, "pid": proc.pid, "error": str(exc)})
                except Exception: pass
        if sitl_workspace is not None and sitl_workspace != run / "sitl":
            try:
                if any(name == "sitl" and proc.poll() is None for name, proc in processes):
                    raise RuntimeError("SITL is still running")
                _retain_sitl_files(sitl_workspace, run)
            except Exception as exc:
                cleanup_errors.append(f"SITL outputs at {sitl_workspace}: {exc}")
        for name, resource in [("recorder", recorder), *[("log", log) for log in logs]]:
            if resource is not None:
                try: resource.close()
                except Exception as exc: cleanup_errors.append(f"{name}: {exc}")
        if recorder:
            if recorder.error: cleanup_errors.append(f"Recorder: {recorder.error}")
            thread = getattr(recorder, "thread", None)
            if thread and thread.is_alive(): cleanup_errors.append("Recorder thread did not stop")
        if mission_thread:
            mission_thread.join(timeout=2)
            if mission_thread.is_alive(): cleanup_errors.append("Mission thread did not stop")
            if mission_result: meta["mission"] = dict(mission_result)
        if publisher:
            try: publisher.close()
            except Exception as exc: cleanup_errors.append(f"Viewer status: {exc}")
            meta["viewer_status"] = {"schema_version": 1, "port": 9006,
                                     "sent": publisher.sent, "send_errors": publisher.errors}
        if meta["state"] in ("starting", "running"): meta["state"] = "stopped"
        meta["finished_utc"] = datetime.now(timezone.utc).isoformat()
        try:
            if (run / "poses.jsonl").is_file():
                with (run / "poses.jsonl").open("rb") as recording:
                    meta["poses_sha256"] = hashlib.file_digest(recording, "sha256").hexdigest()
            meta["report"] = report(run)
        except Exception as exc: cleanup_errors.append(f"Report: {exc}")
        if cleanup_errors:
            meta["cleanup_errors"] = cleanup_errors
            meta["state"] = "failed"
            meta.setdefault("error", "Session cleanup incomplete: " + "; ".join(cleanup_errors))
        if journal:
            try:
                journal.record("session.finished", {"state": meta["state"], "cleanup_errors": cleanup_errors})
                meta["flight_events"] = journal.close(complete=not cleanup_errors)
            except Exception as exc:
                try: meta["flight_events"] = journal.close(complete=False)
                except Exception: pass
                meta["state"] = "failed"
                meta.setdefault("error", f"Flight event finalization failed: {exc}")
                cleanup_errors.append(f"Flight events: {exc}")
        if cleanup_errors: meta["cleanup_errors"] = cleanup_errors
        write_json(run / "run.json", meta)
        if cleanup_errors and primary_error is None:
            raise RuntimeError(meta["error"])
