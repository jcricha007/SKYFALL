"""Optional ArduHeli SITL observer for the conventional helicopter test stand.

Only local JSON dynamics and MAVLink observations. No arming, mission upload,
servo authority, serial hardware or fabricated autopilot state.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
import math
from pathlib import Path
import socket
import subprocess
import threading
import time

from .mission import ObservedConnection
from .protocol import servo_packet
from .session import ports_available, sitl_startup_error, stop_process
from .sitl_link import planner_launch
from .visual_identity import sha256


def sensor_packet(flight, timestamp):
    state = dict(timestamp=timestamp, attitude=flight.angles.tolist(),
                 velocity=flight.velocity.tolist(), position=flight.position.tolist(),
                 imu=dict(gyro=flight.rates.tolist(), accel_body=flight.specific.tolist()),
                 airspeed=math.hypot(*flight.velocity))
    return ("\n"+json.dumps(state, allow_nan=False, separators=(",", ":"))+"\n").encode()


class HelicopterObserver:
    def __init__(self, executable, stop, panel, planner, emit, output):
        self.exe = Path(executable).resolve(strict=True)
        self.stop, self.panel, self.emit = stop, panel, emit
        self.planner = planner
        self.folder = Path(output) / "sitl"
        self.stack = ExitStack()
        self.frame = self.peer = self.rate = self.link = self.last = None
        self.timestamp = 0.
        self.heartbeats = 0

    def __enter__(self):
        try:
            ports_available()
            self.folder.mkdir(parents=True, exist_ok=False)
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
            self.emit("Waiting for local ArduHeli JSON and MAVLink. No actuator authority.")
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
            self.receipts.write(json.dumps(dict(executable_sha256=sha256(self.exe), authority="observe-only"))+"\n")
            return self
        except BaseException:
            self.stack.close()
            raise

    def _observe(self, kind, fields):
        if kind == "HEARTBEAT":
            if fields.get("type") != 4 or fields.get("autopilot") != 3:
                raise RuntimeError("Expected a helicopter ArduPilot heartbeat on TCP 5763.")
            self.heartbeats += 1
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
                rate, frame, _ = servo_packet(data)
            except ValueError:
                continue
            if frame == self.frame:
                self.sock.sendto(self.last, addr)
                continue
            if self.rate is not None and (self.rate != rate or (frame-self.frame) % 2**32 != 1):
                raise RuntimeError("ArduHeli frame discontinuity.")
            self.peer, self.rate, self.frame = addr, rate, frame
            self.timestamp += 1/rate
            self.last = sensor_packet(flight, self.timestamp)
            self.sock.sendto(self.last, addr)
            return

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
        self.emit("ArduHeli telemetry connected. Helicopter physics remains externally driven.")
        if self.planner:
            args, automatic = planner_launch(self.planner, self.folder)
            if automatic:
                process = subprocess.Popen(args, cwd=Path(args[0]).parent)
                self.stack.callback(stop_process, process)
                self.panel.own(process)

    def update(self, flight):
        while self.timestamp < self.origin + flight.time - 1e-8 and not self.stop.is_set():
            self._exchange(flight)
        if self.frame is not None and round(flight.time*200)%10 == 0:
            self._poll()

    def __exit__(self, *args):
        self.stack.close()
