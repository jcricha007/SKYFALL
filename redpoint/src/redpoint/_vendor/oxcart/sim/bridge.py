"""ArduPilot SITL (JSON backend)  <->  JSBSim bridge.

SITL sends binary servo packets to UDP :9002 (magic 18458 = 16ch, 29569 = 32ch), expects a JSON state reply
(timestamp, imu gyro/accel_body, position NED from home, attitude, velocity) for every packet (lock-step).
Phases: HOLD (aircraft sits on the launch ramp) -> RAMP (launcher accelerates it along the ramp, synthetic state so
the EKF sees a continuous trajectory) -> FLIGHT (JSBSim 6-DOF; belly contacts, crash detection) -> CRASHED.
All aircraft numbers come from sim/model_resolved.json (generated from params/edf_demo.yaml).
"""
import argparse, csv, json, math, os, socket, struct, sys, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jsb_model import load_params, make_fdm, set_ic, FT, KG_PER_SLUG, LBF

G = 9.80665
DEG_M = 111319.5  # ArduPilot LOCATION_SCALING_FACTOR (m per degree latitude)

def rot_b2n(phi, theta, psi):
    cph, sph, cth, sth, cps, sps = math.cos(phi), math.sin(phi), math.cos(theta), math.sin(theta), math.cos(psi), math.sin(psi)
    return np.array([[cth * cps, sph * sth * cps - cph * sps, cph * sth * cps + sph * sps],
                     [cth * sps, sph * sth * sps + cph * cps, cph * sth * sps - sph * cps],
                     [-sth, sph * cth, cph * cth]])

class Bridge:
    def __init__(self, P, args):
        self.P, self.a = P, args
        env, L = P["environment"], P["launch"]
        self.home = env["home"]; self.hdg = math.radians(env["home"]["heading_deg"])
        self.wind = env.get("wind_mps", [0, 0, 0])
        self.fdm = make_fdm(P); self.phase = "HOLD"; self.t = 0.0; self.last_frame = None; self.rate = None
        self.theta0 = math.radians(L["ramp_angle_deg"]); self.L = L["ramp_length_m"]; self.vexit = L["exit_speed_mps"]
        self.h0 = L["ramp_base_height_m"]; self.accel = self.vexit ** 2 / (2 * self.L)
        self.pos = np.array([0.0, 0.0, -self.h0]); self.vel = np.zeros(3)
        self.phi = 0.0; self.theta = self.theta0; self.psi = self.hdg
        self.gyro = np.zeros(3); self.accb = np.zeros(3); self.airspeed = 0.0
        self.t_throttle = None; self.t_ramp = 0.0; self.crash_reason = None
        self.ctl = P["controls"]; self.pwm = [1500] * 16
        b = P["propulsion"]["battery"]; self.bat_used_mah = 0.0; self.bat = b
        self.max_sink_touch = 0.0; self.touched = False
        self.log = None
        self.last_good = (self.pos.copy(), self.vel.copy(), self.gyro.copy(), self.accb.copy()); self.last_att = (self.phi, self.theta, self.psi)
        if args.truth_log:
            os.makedirs(os.path.dirname(args.truth_log) or ".", exist_ok=True)
            self.log = csv.writer(open(args.truth_log, "w", newline=""))
            self.log.writerow("t phase N E D roll pitch yaw vN vE vD airspeed alpha beta throttle ail ele rud p q r nz wow".split())
        self.last_log = -1.0; self.last_viz = -1.0
        self.viz = (("127.0.0.1", args.viz_port), socket.socket(socket.AF_INET, socket.SOCK_DGRAM)) if args.viz_port else None
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.sock.bind(("0.0.0.0", args.port)); self.sock.settimeout(1.0)

    # ---- helpers
    def norm_ctl(self, pwm, lo=1100, hi=1900):
        return max(-1.0, min(1.0, (pwm - 1500.0) / ((hi - lo) / 2.0)))

    def static_specific_force(self, a_ned):
        R = rot_b2n(self.phi, self.theta, self.psi)
        return R.T @ (a_ned - np.array([0, 0, G]))

    def to_flight(self):
        h = self.home
        N, E = self.pos[0], self.pos[1]
        lat = h["lat"] + N / DEG_M; lon = h["lon"] + E / (DEG_M * math.cos(math.radians(h["lat"])))
        alt = h["alt_m"] - self.pos[2]
        set_ic(self.fdm, self.P, lat, lon, alt, self.vexit, pitch_deg=math.degrees(self.theta0), gamma_deg=math.degrees(self.theta0),
               heading_deg=math.degrees(self.hdg), terrain_m=h["alt_m"])
        self.phase = "FLIGHT"; self.flight_t0 = self.t
        print(f"[bridge] t={self.t:.2f}s ramp exit at {-self.pos[2]:.2f} m AGL, {self.vexit:.1f} m/s -> FLIGHT", flush=True)

    def set_wind(self):
        w = self.wind; f = self.fdm
        f["atmosphere/wind-north-fps"] = w[0] / FT; f["atmosphere/wind-east-fps"] = w[1] / FT; f["atmosphere/wind-down-fps"] = w[2] / FT

    def launch_requested(self, thr_p):
        """SITL mode: launcher fires after the autopilot has commanded throttle for 1 s (and the hold time). Manual mode overrides."""
        if thr_p >= self.P["launch"]["trigger_throttle_pwm"]:
            self.t_throttle = self.t_throttle if self.t_throttle is not None else self.t
            return self.t - self.t_throttle >= 1.0 and self.t >= self.P["launch"]["hold_before_launch_s"]
        self.t_throttle = None
        return False

    # ---- per-frame step
    def step(self, dt, pwm):
        self.pwm = pwm
        ail, ele, thr_p, rud = pwm[0], pwm[1], pwm[2], pwm[3]
        thr = max(0.0, min(1.0, (thr_p - 1100.0) / 800.0))
        if self.phase == "HOLD" and self.launch_requested(thr_p):
            self.phase = "RAMP"; self.s = 0.0; self.vr = 0.0
            print(f"[bridge] t={self.t:.2f}s launcher fired", flush=True)
        if self.phase == "HOLD":
            self.pos[:] = [0, 0, -self.h0]; self.vel[:] = 0; self.gyro[:] = 0
            self.accb = self.static_specific_force(np.zeros(3)); self.airspeed = 0.0
        elif self.phase == "RAMP":
            self.vr += self.accel * dt; self.s += self.vr * dt
            d = np.array([math.cos(self.theta0) * math.cos(self.hdg), math.cos(self.theta0) * math.sin(self.hdg), -math.sin(self.theta0)])
            self.pos = np.array([0, 0, -self.h0]) + self.s * d; self.vel = self.vr * d
            self.accb = self.static_specific_force(self.accel * d); self.gyro[:] = 0; self.airspeed = self.vr
            if self.s >= self.L: self.to_flight()
        if self.phase in ("FLIGHT", "CRASHED"):
            if self.phase == "FLIGHT": self.fly(dt, ail, ele, rud, thr)
        self.t += dt

    def fly(self, dt, ail, ele, rud, thr):
        f = self.fdm
        f["fcs/aileron-cmd-norm"] = self.norm_ctl(ail); f["fcs/elevator-cmd-norm"] = self.norm_ctl(ele)
        f["fcs/rudder-cmd-norm"] = self.norm_ctl(rud); f["edf/throttle-cmd-norm"] = thr
        self.set_wind()
        n = max(1, int(round(dt / self.a.max_dt))); f.set_dt(dt / n)
        for _ in range(n): f.run()
        self.phi, self.theta, self.psi = f["attitude/phi-rad"], f["attitude/theta-rad"], f["attitude/psi-rad"]
        self.vel = np.array([f["velocities/v-north-fps"], f["velocities/v-east-fps"], f["velocities/v-down-fps"]]) * FT
        self.pos += self.vel * dt
        self.pos[2] = -(f["position/h-sl-meters"] - self.home["alt_m"])
        self.gyro = np.array([f["velocities/p-rad_sec"], f["velocities/q-rad_sec"], f["velocities/r-rad_sec"]])
        m = f["inertia/mass-slugs"] * KG_PER_SLUG
        F = np.array([f[f"forces/fb{c}-total-lbs"] for c in "xyz"]) * LBF  # JSBSim total excludes weight = specific force
        self.accb = F / m
        self.airspeed = f["velocities/vt-fps"] * FT
        self.nz = -self.accb[2] / G
        finite = all(math.isfinite(x) for x in (*self.pos, *self.vel, *self.gyro, *self.accb, self.phi, self.theta, self.psi, self.airspeed))
        if not finite or abs(self.airspeed) > 250 or np.abs(self.pos).max() > 1e6:
            self.pos, self.vel, self.gyro, self.accb = [x.copy() for x in self.last_good]; self.airspeed = 0.0
            self.phi, self.theta, self.psi = self.last_att
            return self.crash("numerical instability (state not finite)")
        self.last_good = (self.pos.copy(), self.vel.copy(), self.gyro.copy(), self.accb.copy()); self.last_att = (self.phi, self.theta, self.psi)
        # battery (simple, est:assumed)
        frac = f["edf/throttle-cmd-norm"]
        self.cur = self.bat.get("current_at_full_throttle_a", 60.0) * frac ** 1.5
        self.bat_used_mah += self.cur * dt / 3.6
        # crash / touchdown logic
        gf = sum(f[f"forces/fb{c}-gear-lbs"] ** 2 for c in "xyz") ** 0.5
        wow = gf > 0.05   # STRUCTURE contacts do not drive gear/wow, so use the contact force
        self.wow = wow
        if wow and not self.touched:
            self.touched = True; self.max_sink_touch = max(0.0, self.vel[2])
            print(f"[bridge] t={self.t:.2f}s touchdown: sink {self.max_sink_touch:.2f} m/s, speed {self.airspeed:.1f} m/s, "
                  f"pitch {math.degrees(self.theta):.1f} roll {math.degrees(self.phi):.1f}", flush=True)
            if self.max_sink_touch > self.P["crash"]["max_touchdown_sink_mps"]: self.crash("hard landing")
        if self.phase == "FLIGHT" and abs(self.nz) > self.P["crash"]["max_g"] and wow: self.crash(f"impact {self.nz:.1f} g")
        if wow and abs(math.degrees(self.phi)) > 100: self.crash("inverted on ground")
        if self.phase == "FLIGHT" and wow and self.airspeed < 0.5 and not getattr(self, "stopped_msg", False):
            self.stopped_msg = True; print(f"[bridge] t={self.t:.2f}s aircraft at rest on ground", flush=True)

    def crash(self, why):
        if self.phase == "CRASHED": return
        self.phase = "CRASHED"; self.crash_reason = why
        print(f"[bridge] t={self.t:.2f}s CRASH: {why}", flush=True)
        self.vel[:] = 0; self.gyro[:] = 0

    def reply(self):
        a = self.accb
        d = {"timestamp": self.t,
             "imu": {"gyro": [float(x) for x in self.gyro], "accel_body": [float(x) for x in a]},
             "position": [float(x) for x in self.pos], "attitude": [self.phi, self.theta, self.psi],
             "velocity": [float(x) for x in self.vel], "airspeed": float(self.airspeed)}
        if self.phase != "HOLD" or True:
            cells = self.bat["cells"]; soc = max(0.0, 1 - self.bat_used_mah / self.bat["capacity_mah"])
            vc = self.bat["empty_cell_v"] + (self.bat["full_cell_v"] - self.bat["empty_cell_v"]) * soc
            cur = getattr(self, "cur", 0.0)
            d["battery"] = {"voltage": cells * vc - cur * self.bat["internal_resistance_ohm"], "current": cur}
        return ("\n" + json.dumps(d, separators=(",", ":")) + "\n").encode()

    def send_viz(self):
        """Pose for the Unreal viewer at 60 Hz of sim time: 12 float32 + int32 phase (little endian)."""
        if not self.viz or self.t - self.last_viz < getattr(self, "viz_dt", 1 / 60.0) - 1e-9: return
        self.last_viz = self.t
        n = lambda p: self.norm_ctl(p)
        ph = {"HOLD": 0, "RAMP": 1, "FLIGHT": 2, "CRASHED": 3}[self.phase]
        pkt = struct.pack("<12fi", self.t, *self.pos, self.phi, self.theta, self.psi, self.airspeed,
                          n(self.pwm[0]), n(self.pwm[1]), n(self.pwm[3]), max(0.0, min(1.0, (self.pwm[2] - 1100) / 800.0)), ph)
        self.viz[1].sendto(pkt, self.viz[0])

    def write_log(self):
        if not self.log or self.t - self.last_log < 0.05: return
        self.last_log = self.t; f = self.fdm
        fl = self.phase == "FLIGHT"
        self.log.writerow([f"{self.t:.3f}", self.phase, *[f"{x:.3f}" for x in self.pos], f"{self.phi:.4f}", f"{self.theta:.4f}", f"{self.psi:.4f}",
                           *[f"{x:.3f}" for x in self.vel], f"{self.airspeed:.3f}", f"{f['aero/alpha-deg']:.2f}" if fl else 0, f"{f['aero/beta-deg']:.2f}" if fl else 0,
                           f"{(self.pwm[2]-1100)/800:.3f}", self.pwm[0], self.pwm[1], self.pwm[3], *[f"{x:.4f}" for x in self.gyro], f"{getattr(self,'nz',1.0):.2f}", int(getattr(self, "wow", False)) if fl else 1])

    def run(self):
        print(f"[bridge] listening on UDP {self.a.port}; waiting for SITL (--model JSON:127.0.0.1)", flush=True)
        n = 0; wall0 = None; tstop = self.a.duration
        while True:
            try: data, addr = self.sock.recvfrom(512)
            except socket.timeout:
                if self.last_frame is not None: print("[bridge] SITL silent for 1 s", flush=True)
                if self.a.exit_on_silence and self.last_frame is not None: break
                continue
            if len(data) < 8: continue
            magic, rate, cnt = struct.unpack_from("<HHI", data, 0)
            nch = 16 if magic == 18458 else 32 if magic == 29569 else 0
            if not nch or len(data) < 8 + 2 * nch: continue
            pwm = list(struct.unpack_from(f"<{nch}H", data, 8))
            if self.last_frame is None: dt = 1.0 / rate; wall0 = time.time()
            else:
                dt = (cnt - self.last_frame) / rate if cnt > self.last_frame else 1.0 / rate
            self.last_frame = cnt; self.rate = rate
            self.step(dt, pwm); self.write_log(); self.send_viz()
            self.sock.sendto(self.reply(), addr)
            n += 1
            if self.a.realtime and wall0 is not None:
                ahead = self.t / self.a.speedup - (time.time() - wall0)
                if ahead > 0.002: time.sleep(ahead)
            if tstop and self.t >= tstop: break
            if self.phase == "CRASHED" and self.a.exit_on_crash and self.t - getattr(self, "t_crash", self.t) > 0: break
            if n % (rate * 10) == 0:
                print(f"[bridge] t={self.t:6.1f}s {self.phase:6s} alt={-self.pos[2]:6.1f} m  V={self.airspeed:5.1f} m/s  pos N/E={self.pos[0]:7.1f}/{self.pos[1]:7.1f}", flush=True)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--params", default=None); ap.add_argument("--port", type=int, default=9002)
    ap.add_argument("--realtime", action="store_true", help="pace to wall clock (use with Mission Planner)")
    ap.add_argument("--speedup", type=float, default=1.0); ap.add_argument("--max-dt", type=float, default=1 / 250.0)
    ap.add_argument("--duration", type=float, default=0.0); ap.add_argument("--truth-log", default=None)
    ap.add_argument("--viz-port", type=int, default=9003, help="UDP port the Unreal viewer listens on (0 = off)")
    ap.add_argument("--exit-on-silence", action="store_true"); ap.add_argument("--exit-on-crash", action="store_true")
    a = ap.parse_args()
    Bridge(load_params(a.params), a).run()
