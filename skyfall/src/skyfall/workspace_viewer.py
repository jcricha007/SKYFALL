"""One owned Unreal process per open flight workspace. No physics authority."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import struct
import threading
import time

from .cli import run_path
from .native import owned
from .scenario import load_scenario
from .session import _viewer_ports_ready, stop_viewer
from .sitl_link import project_root
from .viewer_dock import prepare_command
from .viewer_metrics import instrument
from .world import viewer_environment


def native_profile(root=None):
    root = Path(root or project_root()).resolve()
    path = owned(root, root / ".runtime/native.json")
    if not path.is_file():
        raise ValueError("Run scripts/Configure-NativeFlight.ps1 to configure Unreal, then restart the viewer.")
    pointer = json.loads(path.read_bytes())
    return load_scenario(owned(root, pointer["scenario"]))


def launch_paths(profile, directory):
    """Experimental cooked runs only accept the staged Development game binary."""
    command = list(profile["viewer_command"])
    if len(command) < 2:
        raise ValueError("Configure the native Unreal viewer first.")
    cooked = os.environ.get("SKYFALL_BENCH_COOKED")
    if cooked:
        exe = Path(cooked).resolve(strict=True)
        if (exe.name != "UEReferenceApp.exe" or exe.parent.name != "Win64"
                or exe.parent.parent.name != "Binaries" or not exe.is_file()):
            raise ValueError("Select the staged Win64 Development binary, not its bootstrapper.")
        # Keep the same startup map. Never import a command from a flight.
        command = [str(exe), *(arg for arg in command[2:] if arg.lower() != "-game")]
    from .viewer_metrics import viewer_manifest
    capability = viewer_manifest(command)
    if not cooked:
        # Workspace rendering uses the C++ module and loopback poses only.
        # Leave the user's interactive editor and external Python untouched.
        command.extend(("-DisablePython", "-NoDDCCleanup",
                        "-ini:EditorPerProjectUserSettings:[/Script/ModelContextProtocol.ModelContextProtocolSettings]:bAutoStartServer=False"))
    if cooked:
        from .viewer_package import verify_game
        verify_game(exe)
    return command, capability


def local_cache():
    label = os.environ.get("SKYFALL_BENCH_CACHE")
    if label:
        if not label.isascii() or not label.isalnum() or len(label) > 40:
            raise ValueError("Use a short alphanumeric benchmark cache name.")
        return owned(project_root(), project_root() / ".runtime" / "BenchmarkDDC" / label)
    return owned(project_root(), project_root() / ".runtime/UnrealProbeDDC")


def viewer_command(profile, directory, port):
    command, capability = launch_paths(profile, directory)
    if json.loads(capability.read_bytes()).get("workspace_version") != 1:
        raise ValueError("Rebuild the native viewer for in-place aircraft changes.")
    # Use only the local profile. No viewer options from a CAD file or imported case.
    command = [arg for arg in command if not arg.lower().startswith(
        ("-oxcartstl=", "-oxcartscale=", "-redpoint", "-skyfall", "-resx=", "-resy="))]
    cache = local_cache()
    cache.mkdir(parents=True, exist_ok=True)
    command.extend(("-SkyfallWorkspace", f"-SkyfallPosePort={port}", "-ResX=1100",
                    "-NoZenAutoLaunch", "-ddc=(InstalledEnginePak,Local)", "-NoAnalytics",
                    f"-LocalDataCachePath={cache}", "-NoP4",
                    "-DisablePlugins=ModelContextProtocol,EditorTelemetry,UdpMessaging,TcpMessaging",
                    "-NoMessaging", "-NoTrace", "-ExecCmds=t.MaxFPS 60,Windows.CPUStatsUpdateRate 0",
                    "-d3d11", "-NoCrashDialog", f"-abslog={directory / 'unreal.log'}",
                    "-ResY=650", "-NoSplash", "-NoSound", "-NoLoadingScreen",
                    "-NoAutoSDK", "-NoXGE", "-NoUBA", "-NoShaderWorker", "-unattended", "-ini:Engine:[/Script/Engine.UserInterfaceSettings]:bAllowHighDpiWhenUnattended=True",
                    "-NoScreenMessages", "-NoLiveCoding"))
    from .profile_capture import capture
    return prepare_command(instrument(capture(command, directory), directory), directory)


def request_mesh(directory, generation, selection, parts=None):
    """Publish immutable mesh bytes before the small atomic load request."""
    base = directory / "viewer-frames.csv"
    message = dict(id=generation, show=selection is not None)
    if selection is not None:
        binary, cg, rotary = selection
        message.update(zip(("x", "y", "z"), cg, strict=True))
        message["rotary"] = rotary
        if not rotary and tuple(cg) == (900., 0., 0.):
            from .flight_case import VULCAN_STL_SHA256
            from .flight_cad import pin
            if pin(binary) == VULCAN_STL_SHA256:
                message["vulcan_fit"] = True
        with base.with_suffix(f".csv.{generation}.stl").open("xb") as stream:
            stream.write(binary)
        if parts:
            from .articulation import write_parts
            write_parts(base.with_suffix(f".csv.{generation}.stl.parts"), parts, binary, cg, rotary)
            message["articulated"] = True
    temp = base.with_suffix(".csv.tmp")
    temp.write_text(json.dumps(message, allow_nan=False), encoding="ascii")
    os.replace(temp, base.with_suffix(".csv.load"))


def frame_cursor(path):
    try:
        return path.stat().st_size
    except FileNotFoundError:
        return 0


def rendering_after(path, cursor, generation=None):
    """Do not take a read handle on the active writer's CSV on Windows."""
    if generation is None:
        # Prior workspace builds flush every 120 ticks. Ignore the header alone.
        return frame_cursor(path) > cursor + 512
    try:
        with path.with_suffix(".csv.drawn").open("rb") as stream:
            return stream.read(32) == str(generation).encode("ascii")
    except (FileNotFoundError, PermissionError):
        return False


class WorkspaceViewer:
    def __init__(self, dock):
        self.dock = dock
        self.stop = threading.Event()
        self.updates = queue.SimpleQueue()
        self.thread = None
        self._lock = threading.Lock()
        self.selection = None
        self.generation = 1
        self.ack = -1
        self.process = None
        self.port = None
        self.running = False
        self.parts = None
        self.parts_supported = False
        self.finish_supported = False
        self.pause_supported = False
        self.pause_edge = 0
        self.sequence = 0
        self.events = []

    def mark(self, event, **details):
        self.events.append(dict(event=event, monotonic_ns=time.monotonic_ns(), **details))

    def pause(self, channel, generation, last_time, held):
        if not self.ready or self.generation != generation or bool(self.pause_edge % 2) == held:
            raise RuntimeError("Invalid viewer pause transition.")
        self.pause_edge += 1
        channel.send(struct.pack("<4sIIIf", b"SFP1", generation, self.sequence+1,
                                 self.pause_edge, last_time))
        self.mark("pause" if held else "resume", generation=generation, sequence=self.sequence+1)

    def finish(self, channel, last_time):
        if not self.finish_supported:
            return None
        self.sequence += 1
        pair = self.generation, self.sequence
        self.mark("finish-request", generation=pair[0], sequence=pair[1], target_s=last_time)
        channel.send(struct.pack("<4sIIf", b"SFE1", *pair, last_time))
        path = self.directory / "viewer-frames.csv.finished"
        deadline = time.monotonic() + 2.
        while self.ready and time.monotonic() < deadline:
            try:
                values = tuple(map(int, path.read_text(encoding="ascii").split()))
                if len(values) == 4 and values[:2] == pair and 0 <= values[2] < values[3]:
                    with (self.directory / "intervals.jsonl").open("a", encoding="ascii") as out:
                        print(json.dumps(dict(generation=pair[0], sequence=pair[1],
                                              frames=values[2:], target_s=last_time,
                                              pause_edges=self.pause_edge)), file=out)
                    self.pause_edge = 0
                    self.mark("finished", generation=pair[0], sequence=pair[1])
                    return values[2:]
            except (OSError, ValueError):
                pass
            self.stop.wait(.01)
        raise RuntimeError("Unreal did not confirm the final pose. Check the recording or restart the viewer.")

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop.clear()
        self.events = []
        self.sequence = 0
        self.mark("start")
        self.shutdown = {}
        self.process = None
        self.updates = queue.SimpleQueue()
        self.ack = -1
        self.thread = threading.Thread(target=self._supervise, name="skyfall-unreal", daemon=True)
        self.thread.start()

    def select(self, selection, parts=None):
        with self._lock:
            self.parts = parts
            self.selection = selection
            self.generation += 1
            self.mark("selected", generation=self.generation, show=selection is not None)
        if self.running:
            self.updates.put("Loading aircraft…" if selection else "Clearing aircraft…")

    @property
    def ready(self):
        return (self.running and self.process is not None and self.process.poll() is None
                and self.ack == self.generation and not self.stop.is_set())

    def sender(self):
        if not self.ready:
            raise RuntimeError("Wait for Unreal to confirm the current aircraft.")
        if (self.directory/"viewer-frames.csv.capacity").exists():
            raise RuntimeError("Frame log near capacity. Restart Unreal before starting another flight.")
        channel = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        channel.connect(("127.0.0.1", self.port))
        return channel

    def _supervise(self):
        try:
            self._run()
        except Exception as exc:
            self.updates.put(f"Unreal unavailable · {exc}")
        finally:
            self.running = False
            self.ack = -1

    def _run(self):
        profile = native_profile()
        directory = run_path()
        directory = directory.with_name("viewport-" + directory.name)
        directory.mkdir(parents=True)
        self.directory = directory
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        command, receipt = viewer_command(profile, directory, self.port)
        from .viewer_metrics import viewer_manifest
        manifest = viewer_manifest(command)
        capabilities = json.loads(manifest.read_bytes())
        self.finish_supported = capabilities.get("workspace_finish") == 1
        self.pause_supported = capabilities.get("workspace_pause") == 1
        self.pause_edge = 0
        self.parts_supported = capabilities.get("workspace_parts") == 1
        drawn_supported = capabilities.get("workspace_drawn") == 1
        self.updates.put("Starting Unreal…")
        with (directory / "viewer.log").open("xb") as log:
            self.mark("engine", mode="cooked" if os.getenv("SKYFALL_BENCH_COOKED") else "editor",
                      cache=local_cache().name)
            self.process = subprocess.Popen(command, cwd=directory, env=viewer_environment(),
                                            stdout=log, stderr=subprocess.STDOUT)
            try:
                self.dock.attach(self.process, self.stop, receipt)
                self.mark("attached", pid=self.process.pid)
                deadline = time.monotonic() + 30
                while not _viewer_ports_ready(self.process, (self.port,)):
                    if self.stop.wait(.1):
                        return
                    if self.process.poll() is not None or time.monotonic() > deadline:
                        raise RuntimeError("Pose listener did not start.")
                self.mark("listener", port=self.port)
                self.running = True
                sent = -1
                reply = directory / "viewer-frames.csv.loaded"
                frames = directory / "viewer-frames.csv"
                warmup = None
                next_capacity_check = 0.
                while not self.stop.wait(.05):
                    if time.monotonic() >= next_capacity_check:
                        next_capacity_check = time.monotonic()+5.
                        if frames.with_suffix(".csv.capacity").is_file():
                            self.updates.put("Frame log near capacity. Close and reopen SKYFALL before the next flight.")
                            next_capacity_check = float("inf")
                    if self.process.poll() is not None:
                        raise RuntimeError("Viewer exited. Select Restart Unreal.")
                    if sent != self.generation:
                        with self._lock:
                            sent, selection, parts = self.generation, self.selection, self.parts
                        warmup = None
                        self.mark("load", generation=sent)
                        request_mesh(directory, sent, selection, parts if self.parts_supported else None)
                        deadline = time.monotonic() + 45
                    if self.ack == sent:
                        continue
                    if warmup is not None:
                        if rendering_after(frames, warmup, sent if drawn_supported else None):
                            if sent != self.generation:
                                continue
                            self.mark("ready", generation=sent)
                            self.ack = sent
                            self.updates.put("Unreal Engine   -   C / 1-4 Camera   F Free   H HUD")
                        elif time.monotonic() > deadline:
                            raise TimeoutError("Mesh loaded but Unreal did not start rendering regularly.")
                        continue
                    if time.monotonic() > deadline:
                        self.mark("load-timeout", generation=sent, last_ready=self.ack,
                                  pending=frames.with_suffix(".csv.load").is_file(),
                                  frame_bytes=frame_cursor(frames))
                        raise TimeoutError(f"No aircraft receipt for generation {sent} after 45 s. Check the viewer log.")
                    try:
                        response = reply.read_text(encoding="ascii").split()
                    except (FileNotFoundError, PermissionError):
                        continue
                    if len(response) != 2 or response[0] != str(sent):
                        continue
                    if response[1] != "1":
                        raise RuntimeError("Unreal rejected the display mesh.")
                    self.mark("accepted", generation=sent)
                    # This supervisor is the sole publisher. Stop the engine
                    # from parsing a consumed request every 100 ms.
                    try:
                        frames.with_suffix(".csv.load").unlink(missing_ok=True)
                    except PermissionError:
                        pass
                    # Unreal has already consumed the private copy.
                    (directory / f"viewer-frames.csv.{sent}.stl").unlink(missing_ok=True)
                    (directory / f"viewer-frames.csv.{sent}.stl.parts").unlink(missing_ok=True)
                    if self.finish_supported:
                        # The load receipt is emitted inside Tick before the first draw.
                        # Never let a cold shader stall consume the beginning of a flight.
                        warmup = frame_cursor(frames)
                        deadline = time.monotonic() + 240
                        self.updates.put("Aircraft loaded. Waiting for terrain and stable frames."
                                         if capabilities.get("workspace_scene_ready") == 1
                                         and os.getenv("SKYFALL_BENCH_FLAT") != "1"
                                         else "Aircraft loaded. Waiting for Unreal frames.")
                        continue
                    self.ack = sent
                    self.updates.put("Unreal Engine   ·   C / 1–4  Camera     H  HUD")
            finally:
                self.running = False
                self._shutdown(command, directory)

    def _shutdown(self, command, directory):
        seen = set()

        def observe():
            if "receipt" not in seen and (directory / "viewer-frames.csv.closed").is_file():
                self.mark("receipt")
                seen.add("receipt")
            if "exit" not in seen and self.process.poll() is not None:
                self.mark("exit", code=self.process.returncode)
                seen.add("exit")
            if "released" not in seen:
                try:
                    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                        probe.bind(("127.0.0.1", self.port))
                except OSError:
                    return
                seen.add("released")
                self.mark("released", port=self.port)

        self.mark("cleanup", pid=self.process.pid)
        try:
            self.shutdown = stop_viewer(self.process, command, directory, self.mark, observe=observe)
            observe()
            self.shutdown["released"] = "released" in seen
        finally:
            self.mark("reaped" if self.process.poll() is not None else "unreaped")
            (directory / "lifecycle.json").write_text(json.dumps(dict(
                pid=self.process.pid, events=self.events, shutdown=self.shutdown), indent=2),
                encoding="utf-8")

    def close(self):
        if not self.stop.is_set():
            self.mark("close", embedded=getattr(self.dock, "current", None) is not None)
        self.stop.set()
        return self.thread is None or not self.thread.is_alive()
