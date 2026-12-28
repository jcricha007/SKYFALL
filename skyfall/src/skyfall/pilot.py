"""Bounded virtual pilot for the supervisor-owned, loopback ArduPlane SITL.

Maneuver recipes follow software/Simulation/sim/acro_show.py at ecc861c.
Unlike that prototype this module has no import-time connection, force arming,
global process killing, or unauthenticated viewer command listener.
"""
from collections import deque
import math
import time

from .flight_modes import DEFAULT_SEQUENCE, MANEUVERS, PilotCommands, flight_plan


class RedirectFlight(Exception):
    def __init__(self, destination): self.destination = destination


class PilotDirector:
    def __init__(self, scenario, commands=None, *, clock=time.monotonic):
        self.mode = scenario.get("flight_mode", "mission")
        self.commands = commands or PilotCommands()
        self.clock = clock
        self.state = {}
        self.received = {}
        self.counts = {}
        self.stick = None
        self.phase = "preparing"
        self.requested_destination = None
        self.pending = deque(scenario.get("maneuvers", DEFAULT_SEQUENCE))
        self.original = tuple(self.pending)
        self.summary = {"mode": self.mode, "maneuvers": [], "checks": []}
        self.next_heartbeat = 0.
        self.roll_sign = self.pull_sign = 1.

    def observe(self, kind, fields):
        self.received[kind] = self.clock()
        self.counts[kind] = self.counts.get(kind, 0) + 1
        self.state[kind] = dict(fields)

    def attach(self, mav, model, stop_event, emit, on_event):
        self.mav, self.model, self.stop = mav, model, stop_event
        self.emit, self.event = emit, on_event
        self.started = self.clock()

    def caption(self, phase, text):
        self.phase = phase
        self.emit(text)
        self.event("pilot.phase", {"mode": self.mode, "phase": phase, "text": text})

    def send_sticks(self):
        if self.stick is None: return
        ail, ele, rud, thr = self.stick
        axis = lambda value: round(1500 + 500 * max(-1., min(1., value)))
        self.mav.mav.rc_channels_override_send(self.mav.target_system, self.mav.target_component,
            axis(ail), axis(ele), round(1000 + 1000 * max(0., min(1., thr))), axis(rud), 0, 0, 0, 0)

    def release(self):
        self.stick = None
        self.mav.mav.rc_channels_override_send(self.mav.target_system, self.mav.target_component,
                                              0, 0, 0, 0, 0, 0, 0, 0)

    def pump(self, seconds=.05, *, redirects=True):
        if self.stop.is_set(): raise InterruptedError("Pilot cancelled")
        for command, value in self.commands.drain():
            self.event("pilot.command", {"command": command, "value": value, "phase": self.phase})
            if command == "land" and self.phase != "landing": self.requested_destination = "land"
            elif (command == "finale" and self.mode == "demo" and self.phase not in {"landing", "finale"}
                    and self.requested_destination != "land"):
                self.requested_destination = "finale"
            if command == "maneuver" and self.mode in {"acro", "demo"}:
                if len(self.pending) < 32: self.pending.appendleft(value)
                else: self.emit("Maneuver queue is full; command was not queued")
            if command == "restart_sequence" and self.mode in {"acro", "demo"}:
                self.pending = deque(self.original)
        if redirects and self.requested_destination:
            destination, self.requested_destination = self.requested_destination, None
            raise RedirectFlight(destination)
        self.send_sticks()
        if self.clock() >= self.next_heartbeat:
            self.mav.mav.heartbeat_send(6, 8, 0, 0, 0)
            self.next_heartbeat = self.clock() + .8
        for _ in range(200):
            message = self.mav.recv_match(blocking=False, timeout=.1)
            if message is None: break
            if message.get_type() == "STATUSTEXT": self.emit(str(message.text))
        if self.stop.wait(seconds): raise InterruptedError("Pilot cancelled")

    def value(self, kind, name):
        if self.clock() - self.received.get(kind, -1e9) > 2:
            raise TimeoutError(f"Pilot telemetry stale: {kind}")
        value = self.state.get(kind, {}).get(name)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"Pilot telemetry missing or invalid: {kind}.{name}")
        return value

    def altitude(self): return self.value("GLOBAL_POSITION_INT", "relative_alt") / 1000.
    def airspeed(self): return self.value("VFR_HUD", "airspeed")

    def wait_until(self, predicate, timeout, *, redirects=True):
        end = self.clock() + timeout
        while self.clock() < end:
            self.pump(redirects=redirects)
            if predicate(): return True
        return False

    def set_mode(self, name, *, redirects=True):
        modes = self.mav.mode_mapping()
        if name not in modes: raise ValueError(f"SITL does not expose {name}")
        before = self.counts.get("HEARTBEAT", 0)
        self.mav.set_mode_apm(name)
        if not self.wait_until(lambda: self.counts.get("HEARTBEAT", 0) > before
                and self.state.get("HEARTBEAT", {}).get("custom_mode") == modes[name], 8, redirects=redirects):
            raise TimeoutError(f"SITL did not confirm {name}")
        self.event("pilot.mode_confirmed", {"mode": name})

    def set_current(self, seq, *, redirects=True):
        items, _ = flight_plan(self.model, self.mode)
        if not 0 <= seq < len(items): raise ValueError("Mission item outside the uploaded plan")
        # DO_CHANGE_SPEED may execute before the next MISSION_CURRENT receipt.
        # Accept its following navigation item, but never a cached observation.
        following = seq
        while items[following][0] == 178 and following < len(items) - 1: following += 1
        before = self.counts.get("MISSION_CURRENT", 0)
        self.mav.mav.mission_set_current_send(self.mav.target_system, self.mav.target_component, seq)
        if not self.wait_until(lambda: self.counts.get("MISSION_CURRENT", 0) > before
                and seq <= self.state.get("MISSION_CURRENT", {}).get("seq", -1) <= following, 8, redirects=redirects):
            raise TimeoutError(f"SITL did not confirm mission item {seq}")

    def hold(self):
        self.release()
        self.set_mode("AUTO")
        self.set_current(self.boundaries["hold"])
        self.caption("holding", "AUTO holding orbit. Focus the pilot pad and take control, or choose Land.")

    def manual(self):
        active_before = False
        end = self.clock() + self.model["test_mission"]["timeout_s"]
        self.caption("holding", "Launch complete. AUTO is holding; take control from the pilot pad.")
        while self.clock() < end:
            axes, active = self.commands.snapshot()
            if active:
                self.stick = axes
                if not active_before:
                    self.set_mode("FBWA" if self.mode == "manual-assist" else "MANUAL")
                    self.caption("manual", "Manual control active. Release control or leave the pilot pad to return to AUTO hold.")
            elif active_before:
                self.hold()
            active_before = active
            self.pump()
            if not self.state.get("HEARTBEAT", {}).get("base_mode", 0) & 128:
                return "disarmed"
        return self.finish("land")

    def level(self, throttle=.65): self.stick = (0., 0., 0., throttle)

    def recover(self):
        self.level(.8)
        self.set_mode("FBWA")
        if not self.wait_until(lambda: abs(self.value("ATTITUDE", "roll")) < .25
                and abs(self.value("ATTITUDE", "pitch")) < .3 and self.airspeed() > 14, 15):
            raise RuntimeError("Maneuver recovery did not reach wings-level flight")

    def climb(self, altitude):
        self.caption("climb", f"Climbing to {altitude:g} m before the next maneuver")
        self.set_mode("FBWA")
        self.stick = (0., self.pull_sign * .5, 0., 1.)
        if not self.wait_until(lambda: self.altitude() >= altitude, 75):
            raise TimeoutError("Show climb did not reach its entry altitude")
        self.level()

    def calibrate(self):
        self.caption("calibrating", "Measuring pitch and roll response signs in the simulated aircraft")
        self.level(.8); self.set_mode("ACRO")
        for axis, rate in ((1, "pitchspeed"), (0, "rollspeed")):
            before = self.value("ATTITUDE", rate)
            controls = [0., 0., 0., .8]; controls[axis] = .4; self.stick = tuple(controls)
            self.wait_until(lambda: False, .5)
            response = self.value("ATTITUDE", rate) - before
            if abs(response) < .03: raise RuntimeError(f"Cannot identify {rate} response sign")
            sign = 1. if response > 0 else -1.
            if axis == 1: self.pull_sign = sign
            else: self.roll_sign = sign
            self.level(.8); self.wait_until(lambda: False, .4)
        self.event("pilot.sign_calibration", {"pull": self.pull_sign, "roll": self.roll_sign})
        self.recover()

    def build_speed(self, target):
        self.level(.65); self.set_mode("FBWA")
        stable_at = None
        end = self.clock() + 18
        while self.clock() < end:
            speed, roll = self.airspeed(), self.value("ATTITUDE", "roll")
            self.stick = (0., self.pull_sign * max(-.25, min(.25, .01 * (110 - self.altitude()))),
                          0., 1. if speed < target else .55)
            if speed >= target - 2 and abs(roll) < .2:
                stable_at = stable_at if stable_at is not None else self.clock()
                if self.clock() - stable_at >= .8: self.level(.65); return
            else: stable_at = None
            self.pump()
        raise TimeoutError("Show entry airspeed/attitude was not reached")

    def integrate(self, rate, target, timeout, sign=1.):
        turned = 0.
        previous = self.value("ATTITUDE", "time_boot_ms") / 1000.
        end = self.clock() + timeout
        while self.clock() < end:
            self.pump()
            now = self.value("ATTITUDE", "time_boot_ms") / 1000.
            dt = now - previous
            if dt < 0 or dt > .5: raise RuntimeError("SITL attitude clock reset or gap during maneuver")
            if dt: turned += math.degrees(self.value("ATTITUDE", rate)) * dt * sign
            previous = now
            if self.altitude() < 32: raise RuntimeError("Show altitude guard reached")
            if turned >= target: return turned
        raise TimeoutError(f"Maneuver rotation incomplete: {turned:.1f} / {target:g} degrees")

    def maneuver(self, name):
        if self.altitude() < (187 if name == "split_s" else 100):
            self.climb(187 if name == "split_s" else 110)
        self.build_speed(22 if name in {"split_s", "knife"} else 28 if name in {"loop", "immelmann"} else 26)
        if self.altitude() < 40 or self.airspeed() < 11:
            raise RuntimeError("Show entry altitude or speed guard reached")
        self.caption("maneuver", MANEUVERS[name])
        start_alt = self.altitude()
        self.set_mode("ACRO")
        rotations = []
        if name in {"roll_right", "roll_left", "double_roll", "barrel", "knife"}:
            direction = -1 if name == "roll_left" else 1
            target = 695 if name == "double_roll" else 75 if name == "knife" else 335
            elevator = .1 * self.pull_sign if name == "barrel" else 0.
            self.stick = (.9 * direction * self.roll_sign, elevator, 0., .9)
            rotations.append(self.integrate("rollspeed", target, 16 if name == "double_roll" else 12,
                                            sign=direction))
            if name == "knife":
                self.stick = (0., .2 * self.pull_sign, 0., 1.)
                self.wait_until(lambda: False, 1.5)
        elif name == "loop":
            self.stick = (0., .55 * self.pull_sign, 0., 1.)
            rotations.append(self.integrate("pitchspeed", 340, 12))
        elif name == "immelmann":
            self.stick = (0., .55 * self.pull_sign, 0., 1.)
            rotations.append(self.integrate("pitchspeed", 165, 8))
            self.stick = (.9 * self.roll_sign, 0., 0., 1.)
            rotations.append(self.integrate("rollspeed", 150, 5))
        elif name == "split_s":
            self.stick = (.9 * self.roll_sign, 0., 0., .4)
            rotations.append(self.integrate("rollspeed", 170, 5))
            self.stick = (0., .5 * self.pull_sign, 0., .4)
            rotations.append(self.integrate("pitchspeed", 150, 8))
        self.recover()
        result = {"maneuver": name, "status": "executed", "rotations_deg": rotations,
                  "altitude_change_m": self.altitude() - start_alt}
        self.summary["maneuvers"].append(result)
        self.event("pilot.maneuver", result)

    def finish(self, destination):
        self.release()
        self.requested_destination = None
        finale = destination == "finale" and self.mode == "demo"
        self.caption("finale" if finale else "landing",
                     "Autopilot finale: fast pass, return, circle and autoland" if finale else "Returning to AUTO approach and autoland")
        self.set_mode("AUTO", redirects=False)
        self.set_current(self.boundaries["finale" if finale else "landing"], redirects=False)
        try:
            return self.monitor()
        except RedirectFlight as redirect:
            # Land can interrupt the demo finale without restarting the session.
            return self.finish(redirect.destination)

    def monitor(self):
        end = self.clock() + self.model["test_mission"]["timeout_s"]
        last = None
        while self.clock() < end:
            self.pump()
            seq = self.state.get("MISSION_CURRENT", {}).get("seq")
            if seq != last:
                self.emit(f"Flight director: mission item {seq}")
                last = seq
            if not self.state.get("HEARTBEAT", {}).get("base_mode", 0) & 128:
                return "disarmed"
        raise TimeoutError("Flight did not disarm within the configured mission timeout")

    def run(self, mav, model, stop_event, emit, on_event):
        self.attach(mav, model, stop_event, emit, on_event)
        _, self.boundaries = flight_plan(model, self.mode)
        try:
            if self.mode == "show":
                self.caption("airshow", "EDF airshow: circles, fast pass, return and autoland")
                return self.monitor()
            self.caption("launch", "AUTO ramp launch and climb to the 110 m holding orbit")
            if not self.wait_until(lambda: self.altitude() > 98 and self.airspeed() > 12, 180):
                raise TimeoutError("Aircraft did not reach the pilot/show entry conditions")
            if self.mode.startswith("manual-"): return self.manual()
            self.calibrate()
            while self.pending:
                name = self.pending.popleft()
                try: self.maneuver(name)
                except (RuntimeError, TimeoutError) as exc:
                    result = {"maneuver": name, "status": "incomplete", "error": str(exc)}
                    self.summary["maneuvers"].append(result); self.event("pilot.maneuver", result)
                    self.emit(f"Show interrupted: {exc}. Returning to autoland.")
                    self.finish("land")
                    return "disarmed-with-incomplete-show"
            return self.finish("finale" if self.mode == "demo" else "land")
        except RedirectFlight as redirect:
            return self.finish(redirect.destination)
        finally:
            self.commands.release()
            self.release()

    def probe(self, mav, model, stop_event, emit, on_event):
        """Measured read-only GCS checks on a fresh owned stack; never arm."""
        self.attach(mav, model, stop_event, emit, on_event)
        self.caption("checking", "Measuring local SITL / ground-station connectivity")
        def check(name, passed, detail):
            result = {"name": name, "passed": bool(passed), "detail": detail}
            self.summary["checks"].append(result); self.event("connectivity.check", result)
            emit(f"{'PASS' if passed else 'FAIL'} · {name}: {detail}")
        heartbeat = self.state.get("HEARTBEAT", {})
        check("ArduPlane heartbeat", heartbeat.get("type") == 1 and heartbeat.get("autopilot") == 3, heartbeat)
        check("Disarmed ground check", not heartbeat.get("base_mode", 0) & 128, heartbeat.get("base_mode"))
        from pymavlink import mavutil
        from .mission import ObservedConnection
        for cycle in range(2):
            second = None
            try:
                connection = mavutil.mavlink_connection("tcp:127.0.0.1:5762", source_system=252, retries=1)
                second = ObservedConnection(connection, stop_event)
                hb = second.wait_heartbeat(timeout=8)
                check("GCS connection" if cycle == 0 else "GCS reconnect", hb is not None and second.source == mav.source,
                      {"port": 5762, "autopilot_source": second.source})
            finally:
                if second: second.close()
            self.pump(.2, redirects=False)
        before, start = self.counts.get("ATTITUDE", 0), self.clock()
        self.wait_until(lambda: False, 5, redirects=False)
        rate = (self.counts.get("ATTITUDE", 0) - before) / max(.001, self.clock() - start)
        check("Attitude stream", rate >= 4, {"observed_hz": rate, "minimum_hz": 4})
        check("GPS / EKF ready", self.state.get("GPS_RAW_INT", {}).get("fix_type", 0) >= 3
              and self.state.get("EKF_STATUS_REPORT", {}).get("flags", 0) & 55 == 55,
              {"gps_fix": self.state.get("GPS_RAW_INT", {}).get("fix_type"), "ekf_flags": self.state.get("EKF_STATUS_REPORT", {}).get("flags")})
        check("Flight display telemetry", all(self.clock() - self.received.get(k, -1e9) < 2
              for k in ("ATTITUDE", "GLOBAL_POSITION_INT", "VFR_HUD")), sorted(self.received))
        mav.mav.param_request_read_send(mav.target_system, mav.target_component, b"AIRSPEED_CRUISE", -1)
        parameter = None
        name = ""
        deadline = self.clock() + 5
        while self.clock() < deadline and not self.stop.is_set():
            candidate = mav.recv_match(type="PARAM_VALUE", blocking=True, timeout=.5)
            name = getattr(candidate, "param_id", "")
            if isinstance(name, bytes): name = name.decode("ascii", errors="replace").rstrip("\0")
            if name == "AIRSPEED_CRUISE": parameter = candidate; break
        expected = model["autopilot"]["params"]["AIRSPEED_CRUISE"]
        check("Generated parameter readback", parameter is not None and abs(parameter.param_value - expected) < .001,
              {"parameter": name, "expected": expected, "observed": getattr(parameter, "param_value", None)})
        if not all(item["passed"] for item in self.summary["checks"]):
            raise RuntimeError("Ground-station checks failed; inspect the recorded connectivity.check events")
        return "connectivity-passed"
