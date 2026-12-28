"""Fuel & mission planner.

Takes an ordered list of user-defined phases (name, % thrust, duration,
optional altitude/mach) plus a computed transonic sprint phase and a hold
at the target condition.  Optimizes minimum fuel load by fixed-point
iteration: guess fuel → fly the mission (fuel mass affects sprint
acceleration) → recompute required fuel → repeat to convergence.

Sprint: integrate m·dV/dt = F_thrust(M, alt, 100%) − F_drag(M, alt) with a
fixed step (dt = 0.1 s), mass decreasing as fuel burns, afterburner lit if
the feasibility verdict selected it.  Flags a stall (net force ≤ 0) with
the stuck Mach.
"""

from dataclasses import dataclass, field
from typing import Optional

from . import constants as c
from .atmosphere import isa
from .drag import DragModel
from .engine import Engine, flight_performance
from .feasibility import FeasibilityResult, Verdict


@dataclass
class Phase:
    """A user-defined mission phase (or the sprint marker)."""
    name: str
    is_sprint: bool = False
    thrust_frac: float = 1.0         # fraction of max thrust, 0..1 (sprint: 1.0)
    duration_s: float = 0.0          # ignored for sprint (computed)
    altitude_m: Optional[float] = None  # default: mission target altitude
    mach: float = 0.0                # for fuel-flow scaling of fixed phases
    start_mach: Optional[float] = None  # sprint only; default DRAG_M_SUBSONIC_END


@dataclass
class PhaseResult:
    name: str
    thrust_frac: float
    duration_s: float
    altitude_m: float
    fuel_kg: float
    fuel_flow_kg_s: float
    afterburner: bool = False
    note: str = ""


@dataclass
class SprintResult:
    start_mach: float
    end_mach: float                 # target, or the stuck Mach if stalled
    time_s: float
    fuel_kg: float
    time_from_report_mach_s: float  # M 0.90 → target
    fuel_from_report_mach_kg: float
    stalled: bool
    stuck_mach: Optional[float]
    afterburner: bool
    # trajectory samples for the optional chart: (mach, thrust_n, drag_n)
    trajectory: list = field(repr=False, default_factory=list)


@dataclass
class MissionInputs:
    launch_speed_m_s: float
    dry_mass_kg: float               # vehicle without fuel, engine included
    target_mach: float
    target_altitude_m: float
    hold_duration_s: float
    phases: list                     # list[Phase], in order, one sprint marker


@dataclass
class MissionResult:
    inputs: MissionInputs
    fuel_kg: float                   # takeoff fuel (incl. reserve)
    gross_mass_kg: float
    reserve_kg: float
    phase_results: list              # list[PhaseResult], in mission order
    sprint: SprintResult
    hold: PhaseResult
    total_time_s: float
    converged: bool
    iterations: int


def _integrate_sprint(engine: Engine, drag_model: DragModel, altitude_m: float,
                      start_mach: float, target_mach: float, mass_at_start_kg,
                      afterburner: bool) -> SprintResult:
    """Fixed-step integration of the transonic sprint at 100% thrust.

    mass_at_start_kg is a callable fuel_burned -> current mass, so the
    caller controls the mass bookkeeping.
    """
    atm = isa(altitude_m)
    a_sound = atm.speed_of_sound_m_s
    v = start_mach * a_sound
    v_target = target_mach * a_sound

    t = 0.0
    fuel = 0.0
    t_mark = None      # time when M crosses SPRINT_REPORT_FROM_MACH
    fuel_mark = None
    trajectory = []
    stalled = False
    stuck_mach = None

    while v < v_target:
        mach = v / a_sound
        perf = flight_performance(engine, atm, mach)
        thrust = perf.thrust_at_fraction(1.0, afterburner)
        drag = drag_model.force(atm, mach)
        net = thrust - drag
        trajectory.append((mach, thrust, drag))

        if t_mark is None and mach >= c.SPRINT_REPORT_FROM_MACH:
            t_mark, fuel_mark = t, fuel

        if net <= 0.0:
            stalled = True
            stuck_mach = mach
            break

        mass = mass_at_start_kg(fuel)
        v += net / mass * c.SPRINT_DT_S
        fuel += perf.fuel_flow_at_fraction(1.0, afterburner) * c.SPRINT_DT_S
        t += c.SPRINT_DT_S

        if t > c.SPRINT_MAX_TIME_S:
            stalled = True
            stuck_mach = v / a_sound
            break

    end_mach = stuck_mach if stalled else target_mach
    if t_mark is None:
        t_mark, fuel_mark = t, fuel   # never reached M 0.90
    return SprintResult(
        start_mach=start_mach, end_mach=end_mach, time_s=t, fuel_kg=fuel,
        time_from_report_mach_s=t - t_mark,
        fuel_from_report_mach_kg=fuel - fuel_mark,
        stalled=stalled, stuck_mach=stuck_mach, afterburner=afterburner,
        trajectory=trajectory,
    )


def _fly_mission(inputs: MissionInputs, engine: Engine, drag_model: DragModel,
                 feasibility: FeasibilityResult, fuel_load_kg: float):
    """Fly the mission once with a given fuel load.  Returns
    (fuel_used_kg_excl_reserve, phase_results, sprint, hold, total_time)."""
    use_ab = feasibility.verdict == Verdict.AFTERBURNER
    burned = 0.0
    phase_results = []
    sprint_result = None
    hold_result = None
    total_time = 0.0

    for phase in inputs.phases:
        alt = phase.altitude_m if phase.altitude_m is not None else inputs.target_altitude_m
        if phase.is_sprint:
            start_mach = (phase.start_mach if phase.start_mach is not None
                          else c.DRAG_M_SUBSONIC_END)
            burned_before = burned
            mass_fn = lambda f, b=burned_before: (
                inputs.dry_mass_kg + fuel_load_kg - b - f)
            sprint_result = _integrate_sprint(
                engine, drag_model, alt, start_mach, inputs.target_mach,
                mass_fn, use_ab)
            burned += sprint_result.fuel_kg
            total_time += sprint_result.time_s
            avg_ff = (sprint_result.fuel_kg / sprint_result.time_s
                      if sprint_result.time_s > 0 else 0.0)
            phase_results.append(PhaseResult(
                name=(f"sprint M {sprint_result.start_mach:.2f}->"
                      f"{sprint_result.end_mach:.2f}"),
                thrust_frac=1.0, duration_s=sprint_result.time_s,
                altitude_m=alt, fuel_kg=sprint_result.fuel_kg,
                fuel_flow_kg_s=avg_ff, afterburner=use_ab,
                note="STALLED" if sprint_result.stalled else ""))

            # Hold at the target condition immediately after the sprint
            atm = isa(alt)
            perf = flight_performance(engine, atm, inputs.target_mach)
            f_drag = drag_model.force(atm, inputs.target_mach)
            note = ""
            if not use_ab and perf.thrust_dry_n >= f_drag:
                thrust_frac = perf.fraction_for_thrust(f_drag)
                ab_hold = False
            elif perf.thrust_ab_n >= f_drag:
                ab_hold = True
                thrust_frac = perf.fraction_for_thrust(f_drag, afterburner=True)
                if not use_ab:
                    note = "dry thrust < drag at target; hold requires AB"
            else:
                thrust_frac, ab_hold = 1.0, use_ab
                note = "thrust < drag even at 100%: cannot hold target speed"
            ff = perf.fuel_flow_at_fraction(thrust_frac, ab_hold)
            hold_fuel = ff * inputs.hold_duration_s
            hold_result = PhaseResult(
                name=f"hold M {inputs.target_mach:.2f}", thrust_frac=thrust_frac,
                duration_s=inputs.hold_duration_s, altitude_m=alt,
                fuel_kg=hold_fuel, fuel_flow_kg_s=ff, afterburner=ab_hold,
                note=note)
            phase_results.append(hold_result)
            burned += hold_fuel
            total_time += inputs.hold_duration_s
        else:
            atm = isa(alt)
            perf = flight_performance(engine, atm, phase.mach)
            ff = perf.fuel_flow_at_fraction(phase.thrust_frac)
            fuel_used = ff * phase.duration_s
            phase_results.append(PhaseResult(
                name=phase.name, thrust_frac=phase.thrust_frac,
                duration_s=phase.duration_s, altitude_m=alt,
                fuel_kg=fuel_used, fuel_flow_kg_s=ff))
            burned += fuel_used
            total_time += phase.duration_s

    return burned, phase_results, sprint_result, hold_result, total_time


def plan(inputs: MissionInputs, engine: Engine, drag_model: DragModel,
         feasibility: FeasibilityResult) -> MissionResult:
    """Fixed-point iteration on the fuel load (fuel mass affects the sprint)."""
    if not any(p.is_sprint for p in inputs.phases):
        raise ValueError("mission phases must include one sprint phase "
                         "(type: sprint)")

    fuel = 1.0   # kg, initial guess
    converged = False
    iterations = 0
    for iterations in range(1, c.FUEL_ITER_MAX + 1):
        burned, phase_results, sprint, hold, total_time = _fly_mission(
            inputs, engine, drag_model, feasibility, fuel)
        required = burned * (1.0 + c.FUEL_RESERVE_FRAC)
        if abs(required - fuel) < c.FUEL_ITER_TOL_KG:
            fuel = required
            converged = True
            break
        fuel = required

    reserve = fuel - burned
    return MissionResult(
        inputs=inputs, fuel_kg=fuel,
        gross_mass_kg=inputs.dry_mass_kg + fuel, reserve_kg=reserve,
        phase_results=phase_results, sprint=sprint, hold=hold,
        total_time_s=total_time, converged=converged, iterations=iterations,
    )

