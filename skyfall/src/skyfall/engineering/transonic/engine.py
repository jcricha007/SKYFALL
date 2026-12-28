"""Calibrated cycle model for hobby-class turbojets.

Method (see README "Physics assumptions"):

1. Calibrate from static specs: mdot_SLS = F_static / V_JET_SLS (490 m/s for
   this engine class).
2. Scale mass flow to the flight condition with corrected-flow scaling,
   mdot = mdot_SLS · δ/√θ, using ram-recovered inlet totals (recovery 0.97).
3. Compute the fully-expanded jet velocity from a fixed-parameter cycle
   (PR 4.0, η_c 0.75, 5% combustor Δp, turbine work balance, η_t 0.80,
   nozzle η 0.95, exhaust γ 1.33 / cp 1150).  Pressure thrust is folded in
   by full expansion.  The cycle jet velocity is then re-anchored to the
   static calibration:  V_jet,eff = V_JET_SLS · V_cycle(flight)/V_cycle(SLS),
   so the model reproduces the spec-sheet static thrust exactly by
   construction and the cycle supplies only the *change* with flight
   condition.
4. Net thrust F = mdot · (V_jet,eff − V).
5. Afterburner: +50% net thrust, 2.0× dry fuel flow.
6. Thrust setting: phases command a fraction of max thrust directly;
   fuel flow ∝ thrust.
"""

import math
from dataclasses import dataclass, field
from typing import Optional

from . import constants as c
from .atmosphere import Atmosphere


@dataclass
class Engine:
    """Spec-sheet inputs. Length and max RPM are recorded for traceability
    only; weight feeds the mission planner's mass model."""
    name: str
    diameter_m: float
    length_m: float
    weight_kg: float
    max_rpm: float
    static_thrust_n: float
    fuel_consumption_kg_s: float   # spec-sheet max fuel flow, sea-level static
    egt_c: Optional[float] = None  # spec-sheet EGT, °C (optional)
    installation_efficiency: float = 1.0
    thrust_uncertainty_fraction: float = 0.10

    @property
    def tit_k(self) -> float:
        """Turbine inlet temperature: EGT + 120 K if EGT given, else 1120 K."""
        if self.egt_c is not None:
            return (self.egt_c + 273.15) + c.TIT_EGT_OFFSET_K
        return c.TIT_DEFAULT_K

    @property
    def mdot_sls(self) -> float:
        """Implied sea-level-static mass flow from the calibration."""
        return self.static_thrust_n / c.V_JET_SLS


@dataclass
class CycleState:
    """Intermediate cycle quantities, kept for the audit trail in reports."""
    t_t2: float          # inlet total temperature, K
    p_t2: float          # inlet total pressure (after recovery), Pa
    t_t3: float          # compressor exit total temperature, K
    t_t4: float          # turbine inlet temperature (TIT), K
    t_t5: float          # turbine exit total temperature, K
    p_t5: float          # turbine exit total pressure, Pa
    npr: float           # nozzle pressure ratio p_t5 / p_ambient
    v_jet_cycle: float   # fully-expanded jet velocity from the cycle, m/s


@dataclass
class FlightPerformance:
    """Engine performance at one flight condition, 100% thrust."""
    engine: Engine
    atm: Atmosphere
    mach: float
    flight_speed: float          # m/s
    delta: float                 # p_t2 / p_SL
    theta: float                 # T_t2 / T_SL
    mdot: float                  # kg/s at the flight condition
    v_jet_eff: float             # calibrated effective jet velocity, m/s
    v_jet_cycle_sls: float       # cycle jet velocity at SLS (calibration anchor)
    thrust_dry_n: float          # net thrust, dry, nominal
    thrust_ab_n: float           # net thrust with afterburner, nominal
    fuel_flow_max_kg_s: float    # dry fuel flow at 100% thrust, this condition
    cycle: CycleState = field(repr=False, default=None)

    def thrust_at_fraction(self, thrust_frac: float, afterburner: bool = False) -> float:
        """Net thrust at a commanded fraction of max thrust (0..1)."""
        f = self.thrust_dry_n * thrust_frac
        if afterburner:
            f *= c.AB_THRUST_MULTIPLIER
        return f

    def fuel_flow_at_fraction(self, thrust_frac: float, afterburner: bool = False) -> float:
        """Fuel flow (kg/s) at a thrust fraction. Fuel ∝ thrust."""
        ff = self.fuel_flow_max_kg_s * thrust_frac
        if afterburner:
            ff *= c.AB_FUEL_MULTIPLIER
        return ff

    def fraction_for_thrust(self, thrust_n: float, afterburner: bool = False) -> float:
        """Thrust fraction needed for a given net thrust (inverse of above)."""
        f_max = self.thrust_dry_n * (c.AB_THRUST_MULTIPLIER if afterburner else 1.0)
        if thrust_n <= 0:
            return 0.0
        return min(1.0, thrust_n / f_max)


def _inlet_totals(atm: Atmosphere, mach: float) -> tuple[float, float]:
    """Ram-recovered inlet totals: T_t = T(1+0.2M²), p_t = p(1+0.2M²)^3.5 × 0.97."""
    ram = 1.0 + 0.5 * (c.GAMMA_AIR - 1.0) * mach * mach     # 1 + 0.2 M²
    t_t2 = atm.temperature_k * ram
    p_t2 = atm.pressure_pa * ram ** (c.GAMMA_AIR / (c.GAMMA_AIR - 1.0)) * c.INLET_RECOVERY
    return t_t2, p_t2


def _cycle(atm: Atmosphere, mach: float, tit_k: float) -> CycleState:
    """Fixed-parameter cycle: inlet → compressor → combustor → turbine → nozzle.
    Returns the fully-expanded jet velocity (pressure thrust folded in)."""
    t_t2, p_t2 = _inlet_totals(atm, mach)

    # Compressor: PR = 4.0, isentropic efficiency 0.75
    pr_exp = (c.GAMMA_AIR - 1.0) / c.GAMMA_AIR
    dt_comp = t_t2 * (c.PRESSURE_RATIO ** pr_exp - 1.0) / c.ETA_COMPRESSOR
    t_t3 = t_t2 + dt_comp
    p_t3 = p_t2 * c.PRESSURE_RATIO

    # Combustor: 5% total-pressure loss, exit at TIT
    p_t4 = p_t3 * (1.0 - c.COMBUSTOR_DP_FRAC)
    t_t4 = tit_k

    # Turbine: work balances compressor work (per unit mass, fuel mass neglected)
    dt_turb = c.CP_AIR * dt_comp / c.CP_EXHAUST
    t_t5 = t_t4 - dt_turb
    if t_t5 <= 0:
        raise ValueError("cycle failure: turbine exit temperature <= 0 K")
    g_exp = c.GAMMA_EXHAUST / (c.GAMMA_EXHAUST - 1.0)
    p_t5 = p_t4 * (1.0 - dt_turb / (c.ETA_TURBINE * t_t4)) ** g_exp

    # Nozzle: fully expanded to ambient with efficiency on kinetic energy
    npr = p_t5 / atm.pressure_pa
    if npr <= 1.0:
        raise ValueError(f"cycle failure: NPR = {npr:.3f} <= 1, no jet")
    ke = c.CP_EXHAUST * t_t5 * (1.0 - npr ** (-1.0 / g_exp))
    v_jet = math.sqrt(2.0 * c.ETA_NOZZLE * ke)

    return CycleState(t_t2, p_t2, t_t3, t_t4, t_t5, p_t5, npr, v_jet)


def flight_performance(engine: Engine, atm: Atmosphere, mach: float) -> FlightPerformance:
    """Installed net thrust and fuel flow at a flight condition, 100% thrust."""
    from .atmosphere import isa

    v = atm.flight_speed(mach)

    # Corrected-flow mass-flow scaling from ram-recovered inlet totals.
    # mdot_SLS is calibrated from the real static condition (inlet losses
    # included), so the δ/√θ ratio is normalized by its own SLS value —
    # otherwise the 0.97 recovery would be double-counted at static.
    t_t2, p_t2 = _inlet_totals(atm, mach)
    delta = p_t2 / c.P_SL
    theta = t_t2 / c.T_SL
    t_t2_sls, p_t2_sls = _inlet_totals(isa(0.0), 0.0)
    delta_sls = p_t2_sls / c.P_SL          # = INLET_RECOVERY
    theta_sls = t_t2_sls / c.T_SL          # = 1
    mdot = engine.mdot_sls * (delta / math.sqrt(theta)) / (
        delta_sls / math.sqrt(theta_sls))

    # Cycle jet velocity at the flight condition and at the SLS calibration point
    cyc = _cycle(atm, mach, engine.tit_k)
    cyc_sls = _cycle(isa(0.0), 0.0, engine.tit_k)
    v_jet_eff = c.V_JET_SLS * cyc.v_jet_cycle / cyc_sls.v_jet_cycle

    thrust_dry = mdot * (v_jet_eff - v) * engine.installation_efficiency
    thrust_ab = thrust_dry * c.AB_THRUST_MULTIPLIER

    # Spec-sheet fuel flow scaled by the mass-flow ratio at this condition
    fuel_flow_max = engine.fuel_consumption_kg_s * (mdot / engine.mdot_sls)

    return FlightPerformance(
        engine=engine, atm=atm, mach=mach, flight_speed=v,
        delta=delta, theta=theta, mdot=mdot,
        v_jet_eff=v_jet_eff, v_jet_cycle_sls=cyc_sls.v_jet_cycle,
        thrust_dry_n=thrust_dry, thrust_ab_n=thrust_ab,
        fuel_flow_max_kg_s=fuel_flow_max, cycle=cyc,
    )

