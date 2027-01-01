"""Owned bridge runner. The pinned physics implementation is loaded in this process only."""
from __future__ import annotations
import argparse
import csv
import json
import math
import signal
import socket
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from .model import load_module
from .protocol import Pose, STREAM_END, servo_packet
from .scenario import VENDOR
from .network import DatagramSender
from .snapshot import verify_snapshot


class PoseOutput:
    """Send a validated pose to independent sinks before recording or UI work."""
    def __init__(self, viewer_port):
        self.recorder = DatagramSender()
        self.viewer = DatagramSender() if viewer_port else None
        self.destination = ("127.0.0.1", viewer_port)
        self.last_t = -1
        self.last_send = None
        self.max_gap_s = 0.
        self.gap_at_t = None

    def sendto(self, packet, destination):
        pose = Pose.decode(packet)
        if pose.t < self.last_t:
            raise ValueError("Pose clock moved backwards")
        if self.viewer:
            self.viewer.sendto(packet, self.destination)
        now = time.perf_counter()
        if self.last_send is not None and now - self.last_send > self.max_gap_s:
            self.max_gap_s = now - self.last_send
            self.gap_at_t = self.last_t
        self.last_send, self.last_t = now, pose.t
        return self.recorder.sendto(packet, destination)

    def finish(self, destination, stream_id):
        if self.last_t >= 0:
            self.recorder.sendto(STREAM_END.pack(b"END1", stream_id.bytes, self.last_t), destination)

    def close(self):
        self.recorder.close()
        if self.viewer:
            self.viewer.close()


def run_worker(run_dir, port=9002, viz_port=19003, smoke=False, viewer_port=None, stream_id=None):
    verify_snapshot()
    run = Path(run_dir).resolve()
    helpers = load_module("jsb_model", VENDOR / "sim/jsb_model.py")
    helpers.ROOT = str(run)
    sys.modules["jsb_model"] = helpers
    legacy = load_module("redpoint_legacy_bridge", VENDOR / "sim/bridge.py")
    p = json.loads((run / "sim/model_resolved.json").read_text())
    scenario = json.loads((run / "scenario.json").read_text())
    args = SimpleNamespace(port=0, viz_port=viz_port, truth_log=None, max_dt=1/250)
    bridge = legacy.Bridge(p, args)
    if bridge.viz:
        destination, original = bridge.viz
        original.close()
        bridge.viz = (destination, PoseOutput(viewer_port))
    # The original constructor binds all interfaces. Replace its ephemeral socket before processing anything.
    bridge.sock.close()
    bridge.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    bridge.sock.bind(("127.0.0.1", port))
    bridge.sock.settimeout(0.2)
    stopped = False
    def stop(*_):
        nonlocal stopped
        stopped = True
    for sig in (signal.SIGINT, signal.SIGTERM): signal.signal(sig, stop)
    wall0 = time.perf_counter()
    max_servo_gap_s = 0.
    max_wait_s = 0.
    wait_start = None
    last_stop_check = wall0 - 1
    stop_file = run / "stop.request"
    last_rx = wall0
    last_frame = None
    last_rate = None
    last_reply = None
    physics_dt = None
    use_physics_adapter = any(scenario.get(key) is not None for key in ("aircraft_definition", "flight_environment", "fault_schedule"))
    status = "completed" if smoke else "stopped"
    fields = "t phase N E D roll pitch yaw vN vE vD airspeed throttle".split()
    if use_physics_adapter:
        fields += "p q r ax ay az wind_N wind_E wind_D terrain_relative_m sensor_time_s".split()
    print("BRIDGE_READY", flush=True)
    sensor_log = None
    sensor_writer = None
    try:
        if scenario.get('flight_environment') is not None:
            sensor_log = (run / 'sensor-output.csv').open('x', newline='')
            sensor_writer = csv.writer(sensor_log)
            sensor_writer.writerow('t sample_t gyro_x gyro_y gyro_z accel_x accel_y accel_z airspeed_mps'.split())
        with (run / "truth.csv").open("w", newline="") as log:
            writer = csv.writer(log)
            writer.writerow(fields)
            while not stopped:
                now = time.perf_counter()
                if now - last_stop_check >= .1:
                    last_stop_check = now
                    if stop_file.exists(): break
                if smoke:
                    if bridge.t >= min(scenario["duration_s"], 5): break
                    dt, pwm = 1/250, [1500,1500,1900,1500] + [1500]*12
                    addr = None
                else:
                    if wait_start is None:
                        wait_start = time.perf_counter()
                    try: data, addr = bridge.sock.recvfrom(512)
                    except socket.timeout:
                        if time.perf_counter() - last_rx > 30: raise TimeoutError("SITL silent for 30 seconds")
                        continue
                    try: rate, frame, pwm = servo_packet(data)
                    except ValueError: continue
                    received = time.perf_counter()
                    if last_frame is not None:
                        max_servo_gap_s = max(max_servo_gap_s, received - last_rx)
                        max_wait_s = max(max_wait_s, received - wait_start)
                    wait_start = None
                    last_rx = received
                    if frame == last_frame:
                        if last_reply: bridge.sock.sendto(last_reply, addr)
                        continue
                    delta = 1 if last_frame is None else (frame - last_frame) & 0xffffffff
                    if delta > max(1, rate // 2) or (last_rate is not None and rate != last_rate):
                        raise RuntimeError("SITL frame reset, rate change or gap >0.5 s; start a fresh run")
                    if last_frame is None:
                        wall0 = last_rx
                    dt = delta / rate
                    last_frame, last_rate = frame, rate
                if use_physics_adapter and physics_dt is None:
                    from .physics_runtime import configure_engine
                    physics_dt = configure_engine(bridge, run, scenario, 250 if smoke else rate)
                bridge.step(dt, pwm)
                environment = bridge.fdm.environment if use_physics_adapter else None
                if environment and bridge.phase == 'FLIGHT':
                    bridge.pos[0] = (bridge.fdm['position/lat-geod-deg']-bridge.home['lat'])*111319.5
                    bridge.pos[1] = (bridge.fdm['position/long-gc-deg']-bridge.home['lon'])*111319.5*math.cos(math.radians(bridge.home['lat']))
                if use_physics_adapter:
                    from .physics_runtime import send_actual_pose
                    send_actual_pose(bridge)
                else: bridge.send_viz()
                last_reply = bridge.reply()
                if environment:
                    sensed = environment.sensors.apply(json.loads(last_reply))
                    last_reply = ('\n'+json.dumps(sensed, separators=(',', ':'), allow_nan=False)+'\n').encode()
                if addr:
                    bridge.sock.sendto(last_reply, addr)
                if bridge.t - getattr(bridge, "redpoint_log_t", -1) >= 0.05 - 1e-9:
                    bridge.redpoint_log_t = bridge.t
                    row = [bridge.t, bridge.phase, *bridge.pos, bridge.phi, bridge.theta,
                           bridge.psi, *bridge.vel, bridge.airspeed, (pwm[2]-1100)/800]
                    if use_physics_adapter:
                        row += [*bridge.gyro, *bridge.accb,
                                *(environment.last_wind if environment else p['environment']['wind_mps']),
                                environment.last_ground if environment else 0.,
                                environment.sensors.sample_time if environment else bridge.t]
                    writer.writerow(row)
                    if sensor_writer:
                        sensor_writer.writerow([bridge.t, environment.sensors.sample_time, *sensed['imu']['gyro'],
                            *sensed['imu']['accel_body'], sensed['airspeed']])
                if bridge.phase == "CRASHED":
                    raise RuntimeError(f"Model crashed: {bridge.crash_reason}")
                if bridge.t >= scenario["duration_s"]:
                    status = "duration-reached"
                    break
                if not smoke:
                    delay = bridge.t/scenario["speedup"] - (time.perf_counter()-wall0)
                    if delay > 0: time.sleep(min(delay, 0.05))
    except BaseException:
        status = "failed"
        raise
    finally:
        if sensor_log: sensor_log.close()
        bridge.sock.close()
        if bridge.viz:
            destination, output = bridge.viz
            try:
                # Complete the workspace interval on the same socket as the poses.
                # Interpreter shutdown and reporting can take several hundred ms.
                if stream_id is not None and status != "failed":
                    output.finish(destination, stream_id)
            finally:
                output.close()
        if use_physics_adapter and physics_dt is not None and bridge.fdm.faults:
            bridge.fdm.faults.close()
        (run / "bridge-result.json").write_text(json.dumps({"status": status, "sim_time_s": bridge.t,
            "max_servo_gap_s": max_servo_gap_s if not smoke else None,
            "max_servo_wait_s": max_wait_s if not smoke else None,
            "max_pose_send_gap_s": bridge.viz[1].max_gap_s if bridge.viz else None,
            "gap_after_pose_t": bridge.viz[1].gap_at_t if bridge.viz else None,
            "phase": bridge.phase, "crash_reason": bridge.crash_reason,
            "physics_step_s": physics_dt, "physics_adapter": use_physics_adapter}, indent=2))
        if use_physics_adapter and physics_dt is not None and bridge.fdm.environment:
            env = bridge.fdm.environment
            (run / 'environment-result.json').write_text(json.dumps(dict(
                sensor_samples=env.sensors.samples, sample_freezes=env.sensors.freezes,
                sensor_last_sample_s=env.sensors.sample_time,
                sensor_semantics='JSON IMU and airspeed; position/attitude/velocity remain truth',
                turbulence_model=env.data['turbulence']['model'],
                terrain_contact='elevation-only; nonlevel contact stopped before impact'), indent=2))
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run")
    parser.add_argument("--port", type=int, default=9002)
    parser.add_argument("--viz-port", type=int, default=19003)
    parser.add_argument("--viewer-port", type=int)
    parser.add_argument("--stream-id", type=uuid.UUID)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    return run_worker(args.run, args.port, args.viz_port, args.smoke, args.viewer_port, args.stream_id)


if __name__ == "__main__": raise SystemExit(main())
