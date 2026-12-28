"""Opt-in native integration adapter; the upstream snapshot remains immutable."""
from __future__ import annotations

import math
import struct
import jsbsim

from .aircraft_definition import envelope_violations


def check_envelope(f, definition, chord):
    if definition is None: return
    temperature = f["atmosphere/T-R"] / 1.8
    if temperature <= 0: raise RuntimeError("Invalid atmospheric temperature")
    density = f["atmosphere/rho-slugs_ft3"] * 515.3788184
    speed = f["velocities/vt-fps"] * .3048
    viscosity = 1.716e-5 * (temperature / 273.15)**1.5 * (273.15 + 110.4)/(temperature + 110.4)
    issues = envelope_violations(definition, alpha_deg=f["aero/alpha-deg"], beta_deg=f["aero/beta-deg"],
        mach=f["velocities/mach"], reynolds=density*speed*chord/viscosity, airspeed_mps=speed)
    if issues: raise RuntimeError("Aircraft model envelope exceeded: " + "; ".join(issues))


class GuardedEngine:
    def __init__(self, engine, definition, chord, environment=None, clock=lambda: 0., faults=None):
        self.engine, self.definition, self.chord = engine, definition, chord
        self.environment, self.clock = environment, clock
        self.faults = faults
        self.frame_time, self.offset = None, 0.

    def __getattr__(self, name): return getattr(self.engine, name)
    def __getitem__(self, key): return self.engine[key]
    def __setitem__(self, key, value): self.engine[key] = value

    def run(self):
        if self.environment: self.environment.before_step(self.engine, self.clock())
        check_envelope(self.engine, self.definition, self.chord)
        if self.faults:
            if self.frame_time != self.clock():
                self.frame_time, self.offset = self.clock(), 0.
            t = self.frame_time + self.offset
            self.faults.before_step(self.engine, t, self.engine.get_delta_t())
        result = self.engine.run()
        if self.faults:
            if not result: raise RuntimeError("JSBSim did not advance; fault application unconfirmed")
            self.faults.after_step(self.engine, t)
            self.offset += self.engine.get_delta_t()
        check_envelope(self.engine, self.definition, self.chord)
        return result


def configure_engine(bridge, run, scenario, frame_rate):
    """Choose an exact divisor of the servo period, always <= 4 ms.

    Called once before any time advances. Frame gaps subsequently use an integer
    number of these same substeps. Filter coefficients and integration agree.
    """
    if bridge.t != 0: raise RuntimeError("Physics clock cannot change during a flight")
    period = 1. / frame_rate
    dt = period / max(1, math.ceil(period / .004 - 1e-12))
    f = jsbsim.FGFDMExec(str(run / "jsbsim_root")); f.set_debug_level(0)
    f.set_dt(dt)
    if not f.load_model(bridge.P["name"]): raise RuntimeError("JSBSim aircraft load failed")
    bridge.a.max_dt = dt
    environment = None
    if scenario.get("flight_environment") is not None:
        from .flight_environment import EnvironmentRuntime
        environment = EnvironmentRuntime(scenario["flight_environment"], bridge.P)
        environment.configure(f)
    faults = None
    if scenario.get('fault_schedule') is not None:
        from .faults import FaultRuntime
        faults = FaultRuntime(scenario['fault_schedule'], bridge.P, run)
    bridge.fdm = GuardedEngine(f, scenario.get("aircraft_definition"), bridge.P["reference"]["cbar_m"],
                               environment, lambda: bridge.t, faults)
    return dt


def send_actual_pose(bridge):
    """Preserve the 52-byte protocol; surface slots now show actuator outputs."""
    if bridge.phase != 'FLIGHT':
        bridge.send_viz(); return
    if not bridge.viz or bridge.t-bridge.last_viz < 1/60-1e-9: return
    bridge.last_viz=bridge.t
    controls=[max(-1.,min(1.,bridge.fdm[f'fcs/{name}-pos-rad']/math.radians(bridge.P['controls'][name]['max_deg'])))
              for name in ('aileron','elevator','rudder')]
    packet=struct.pack('<12fi',bridge.t,*bridge.pos,bridge.phi,bridge.theta,bridge.psi,bridge.airspeed,
                       *controls,max(0.,min(1.,bridge.fdm['propulsion/edf-throttle'])),2)
    bridge.viz[1].sendto(packet,bridge.viz[0])
