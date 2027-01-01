"""Loopback ArduHeli with passive observation or explicit simulated servo feedback.

Only local JSON dynamics and MAVLink observations. No arming, mission upload,
serial hardware or fabricated autopilot state.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import threading
import time

from .mission import ObservedConnection
from .protocol import servo_packet
from .session import ports_available, stop_process
from .sitl_runtime import probe_startup, sitl_startup_error
from .sitl_link import planner_launch
from .visual_identity import sha256


def sensor_packet(flight, timestamp):
    state = dict(timestamp=timestamp, attitude=flight.angles.tolist(),
                 velocity=flight.velocity.tolist(), position=flight.position.tolist(),
                 imu=dict(gyro=flight.rates.tolist(), accel_body=flight.specific.tolist()),
                 airspeed=math.hypot(*flight.velocity))
    return ("\n"+json.dumps(state, allow_nan=False, separators=(",", ":"))+"\n").encode()


class HelicopterObserver:
    def __init__(self, executable, stop, panel, planner, emit, output, *, feedback=False):
        self.feedback, self.outputs, self.last_heartbeat = feedback, None, None
        self.exe = Path(executable).resolve(strict=True)
        self.stop, self.panel, self.emit = stop, panel, emit
        self.planner = planner
        self.folder = Path(output) / "sitl"
        self.stack = ExitStack()
        self.frame = self.peer = self.rate = self.link = self.last = None
        self.timestamp = 0.
        self.next_observation = 0.
        self.heartbeats = 0

    def __enter__(self):
        try:
            if self.stop.is_set():
                raise InterruptedError("ArduHeli startup cancelled.")
            ports_available()
            self.folder.mkdir(parents=True, exist_ok=False)
            if os.name == "nt":
                from .sitl_discovery import runtime_dependencies
                required, missing = runtime_dependencies(self.exe)
                if missing:
                    raise FileNotFoundError("Missing beside ArduHeli: " + ", ".join(missing))
                if "cygwin1.dll" in required:
                    startup = probe_startup(self.exe, "ArduHeli")
                    (self.folder / "startup.json").write_text(json.dumps(startup), encoding="utf-8")
                    if startup["status"] != "started":
                        raise RuntimeError(startup["error"])
            if self.stop.is_set():
                raise InterruptedError("ArduHeli startup cancelled.")
            self.sock = self.stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
            self.sock.bind(("127.0.0.1", 9002))
            self.sock.settimeout(.12)
            log = self.stack.enter_context((self.folder / "heli.log").open("xb"))
            params = self.folder / "heli.parm"
            params.write_text("FRAME_CLASS 6\nTERRAIN_ENABLE 0\n", encoding="ascii")
            self.proc = subprocess.Popen([str(self.exe), "-w", "--model", "JSON:127.0.0.1",
                                          "--speedup", "1", "--defaults", str(params.resolve()),
                                          "--home", "37,-121,100,0"], cwd=self.folder, stdout=log,
                                         stderr=subprocess.STDOUT)
            self.stack.callback(stop_process, self.proc)
            self.emit("Waiting for local ArduHeli JSON and MAVLink. " +
                      ("Simulated servo feedback selected." if self.feedback else "No actuator authority."))
            deadline = time.monotonic()+30
            while not self.stop.is_set():
                if self.proc.poll() is not None:
                    raise RuntimeError(sitl_startup_error(self.proc.returncode, self.folder / "heli.log", "ArduHeli"))
                if time.monotonic() >= deadline:
                    raise RuntimeError("ArduHeli failed to open TCP 5760. See sitl/heli.log.")
                try:
                    keeper = socket.create_connection(("127.0.0.1", 5760), timeout=.25)
                    break
                except OSError:
                    self.stop.wait(.1)
            else:
                raise InterruptedError("ArduHeli startup cancelled.")
            self.stack.enter_context(keeper)
            keeper.settimeout(.25)
            def drain():
                while not self.stop.is_set():
                    try:
                        if not keeper.recv(8192):
                            return
                    except socket.timeout:
                        continue
                    except OSError:
                        return
            threading.Thread(target=drain, name="skyfall-heli-serial", daemon=True).start()
            self.receipts = self.stack.enter_context((self.folder / "observed.jsonl").open("x"))
            self.receipts.write(json.dumps(dict(executable_sha256=sha256(self.exe), authority="simulated-servos" if self.feedback else "observe-only"))+"\n")
            return self
        except BaseException:
            self.stack.close()
            raise

    def _observe(self, kind, fields):
        if kind == "HEARTBEAT":
            if fields.get("type") != 4 or fields.get("autopilot") != 3:
                raise RuntimeError("Expected a helicopter ArduPilot heartbeat on TCP 5763.")
            self.heartbeats += 1
            self.last_heartbeat = time.monotonic()
            self.receipts.write(json.dumps(dict(t=self.timestamp, heartbeat=fields))+"\n")
        self.panel.observe(kind, fields)

    def _poll(self):
        from pymavlink import mavutil
        if self.link is None:
            try:
                link = mavutil.mavlink_connection("tcp:127.0.0.1:5763", source_system=254, retries=0)
            except OSError:
                return
            self.link = ObservedConnection(link, self.stop, on_observation=self._observe)
            self.stack.callback(self.link.close)
        self.link.recv_match(type="HEARTBEAT", blocking=False, timeout=.01)

    def _exchange(self, flight):
        deadline = time.monotonic()+10
        while not self.stop.is_set():
            if self.proc.poll() is not None or time.monotonic() > deadline:
                raise TimeoutError("No local ArduHeli JSON request. See sitl/heli.log.")
            try:
                data, addr = self.sock.recvfrom(256)
            except socket.timeout:
                continue
            if addr[0] != "127.0.0.1" or self.peer and addr != self.peer:
                continue
            try:
                rate, frame, outputs = servo_packet(data)
            except ValueError:
                continue
            if frame == self.frame:
                self.sock.sendto(self.last, addr)
                continue
            if self.rate is not None and (self.rate != rate or (frame-self.frame) % 2**32 != 1):
                raise RuntimeError("ArduHeli frame discontinuity.")
            self.peer, self.rate, self.frame = addr, rate, frame
            self.outputs = outputs
            self.timestamp += 1/rate
            self.last = sensor_packet(flight, self.timestamp)
            self.sock.sendto(self.last, addr)
            return

    def commands(self, flight):
        from .heli_dynamics import pwm_inputs
        if (not self.feedback or self.outputs is None or self.last_heartbeat is None or
                time.monotonic()-self.last_heartbeat > 3 or self.proc.poll() is not None):
            raise RuntimeError("ArduHeli feedback is unavailable or stale.")
        if not 200 <= self.rate <= 2000:
            raise RuntimeError("Servo feedback requires a JSON rate of at least 200 Hz.")
        values = pwm_inputs(self.outputs, flight.plant.cfg["channels"])
        self.receipts.write(json.dumps(dict(t=flight.time, frame=self.frame, servo=values.tolist()))+"\n")
        return values

    def prime(self, flight):
        flight.specific[2] = -9.80665
        deadline = time.monotonic()+40
        while not self.heartbeats and not self.stop.is_set():
            if time.monotonic() > deadline:
                raise TimeoutError("No helicopter heartbeat on local TCP 5763.")
            self._exchange(flight)
            if self.frame is not None and self.frame % 20 == 0:
                self._poll()
        self.origin = self.timestamp
        if self.stop.is_set():
            return
        self.emit("ArduHeli connected. " + ("Applying simulated servo outputs." if self.feedback
                  else "Helicopter physics remains externally driven."))
        if self.planner:
            args, automatic = planner_launch(self.planner, self.folder)
            if automatic:
                process = subprocess.Popen(args, cwd=Path(args[0]).parent)
                self.stack.callback(stop_process, process)
                self.panel.own(process)

    def update(self, flight):
        while self.timestamp < self.origin + flight.time - 1e-8 and not self.stop.is_set():
            self._exchange(flight)
        if self.frame is not None and flight.time >= self.next_observation:
            self._poll()
            self.next_observation = flight.time + .05

    def __exit__(self, *args):
        self.stack.close()
