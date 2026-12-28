"""Feasibility analysis: thrust available vs. drag at the target condition.

Decision rule: require T/D ≥ 1.2 at the target condition using the
CONSERVATIVE thrust (nominal cycle thrust minus a 10% uncertainty haircut).
  - dry conservative T/D ≥ 1.2          → standard exhaust
  - dry fails but AB conservative ≥ 1.2 → afterburner
  - AB fails too                        → redesign airframe (report by how
                                          many newtons drag must fall)
"""

from dataclasses import dataclass
from enum import Enum

from . import constants as c
from .atmosphere import Atmosphere, isa
from .drag import DragModel
from .engine import Engine, FlightPerformance, flight_performance


class Verdict(Enum):
    STANDARD_EXHAUST = "standard exhaust"
    AFTERBURNER = "afterburner required"
    REDESIGN = "redesign airframe"


@dataclass
class FeasibilityResult:
    engine: Engine
    atm: Atmosphere
    mach: float
    perf: FlightPerformance
    drag_model: DragModel
    q_pa: float
    f_drag_n: float
    # nominal and conservative (-10%) thrust, dry and afterburner
    f_dry_nominal_n: float
    f_dry_conservative_n: float
    f_ab_nominal_n: float
    f_ab_conservative_n: float
    td_dry_nominal: float
    td_dry_conservative: float
    td_ab_nominal: float
    td_ab_conservative: float
    margin_dry_conservative_n: float   # F_dry_cons − 1.2·F_drag
    margin_ab_conservative_n: float    # F_ab_cons − 1.2·F_drag
    verdict: Verdict
    marginal: bool                     # in the gray zone (passing but tight,
                                       # or failing dry by a whisker)
    drag_reduction_needed_n: float     # for REDESIGN: how far drag must fall


def analyze(engine: Engine, drag_model: DragModel, altitude_m: float,
            mach: float) -> FeasibilityResult:
    atm = isa(altitude_m)
    perf = flight_performance(engine, atm, mach)
    q = atm.dynamic_pressure(mach)
    f_drag = drag_model.force(atm, mach)

    haircut = 1.0 - engine.thrust_uncertainty_fraction
    f_dry = perf.thrust_dry_n
    f_ab = perf.thrust_ab_n
    f_dry_cons = f_dry * haircut
    f_ab_cons = f_ab * haircut

    td_dry_cons = f_dry_cons / f_drag
    td_ab_cons = f_ab_cons / f_drag

    required = c.TD_REQUIRED * f_drag
    if td_dry_cons >= c.TD_REQUIRED:
        verdict = Verdict.STANDARD_EXHAUST
        marginal = td_dry_cons < c.TD_COMFORTABLE
        drag_reduction = 0.0
    elif td_ab_cons >= c.TD_REQUIRED:
        verdict = Verdict.AFTERBURNER
        # gray zone note if dry only just missed the bar
        marginal = td_dry_cons >= 1.0
        drag_reduction = 0.0
    else:
        verdict = Verdict.REDESIGN
        marginal = False
        # drag must fall so that F_ab_cons / F_drag_new >= 1.2
        drag_reduction = f_drag - f_ab_cons / c.TD_REQUIRED

    return FeasibilityResult(
        engine=engine, atm=atm, mach=mach, perf=perf, drag_model=drag_model,
        q_pa=q, f_drag_n=f_drag,
        f_dry_nominal_n=f_dry, f_dry_conservative_n=f_dry_cons,
        f_ab_nominal_n=f_ab, f_ab_conservative_n=f_ab_cons,
        td_dry_nominal=f_dry / f_drag, td_dry_conservative=td_dry_cons,
        td_ab_nominal=f_ab / f_drag, td_ab_conservative=td_ab_cons,
        margin_dry_conservative_n=f_dry_cons - required,
        margin_ab_conservative_n=f_ab_cons - required,
        verdict=verdict, marginal=marginal,
        drag_reduction_needed_n=drag_reduction,
    )

