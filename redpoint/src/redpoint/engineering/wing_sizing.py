"""Wing sizing model for Project PRISM.

The model answers two linked questions with one configuration:

1. **Lift and area** — for a given all-up weight and air density, what lift
   coefficient must the wing produce at each candidate area and airspeed, and
   what is the smallest area that stays inside the usable lift-coefficient
   limit? This is the rearranged steady-level-flight lift equation,
   ``C_L = 2 W / (rho V^2 S)``.
2. **Planform** — once an area is chosen, what trapezoidal geometry (span, root
   and tip chord, taper, leading-edge rake) realises it?

The planform holds the trapezoid area exactly and derives the root chord from
the span and tip chord, so every geometry the tool reports has the requested
area. Areas are quoted as the total (both panels); the geometry solved and drawn
is one half-wing panel of half that area.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import math
from pathlib import Path
from typing import Any

import numpy as np
import yaml

from .aircraft_profile import load_tool_config
from .console import print_report
from .runtime import CONFIG_ROOT, resolve_output_path


GRAVITY_M_S2 = 9.81

# The sweep starts at a fraction of the maximum area; area zero is a divide by
# zero in the lift equation.
AREA_SWEEP_START_FRACTION = 0.1

# Aspect-ratio bounds used to bracket the span slider and the planform checks.
MIN_PANEL_ASPECT_RATIO = 0.25
MAX_PANEL_ASPECT_RATIO = 20.0

# Where a sweep angle is measured, as a fraction of the local chord aft of the
# leading edge. Leading-edge sweep (the panel's "rake") is 0.0, quarter-chord
# sweep is the aerodynamic default, and trailing-edge sweep is 1.0. All three
# describe the same leading-edge position, so specifying any one fixes the rest.
SWEEP_REFERENCES: dict[str, float] = {
    "leading_edge": 0.0,
    "quarter_chord": 0.25,
    "trailing_edge": 1.0,
}

# The planform shapes the tool can solve. ``straight`` is a constant-chord panel
# (rectangular, or a swept parallelogram); ``delta`` is a single tapered
# trapezoid; ``double_delta`` breaks the leading edge into a steep inboard and a
# shallower outboard segment over a straight trailing edge.
PLANFORM_KINDS: tuple[str, ...] = ("straight", "delta", "double_delta")

# Which side of the area constraint the user drives. The constraint ties the
# area, span, root chord, tip chord, and sweeps together with one equation, so
# exactly one of the area and the root chord can be given and the other is
# solved. ``area`` is the original behaviour; ``root_chord`` inverts it.
PLANFORM_SIZING_MODES: tuple[str, ...] = ("area", "root_chord")


@dataclass(frozen=True)
class LiftPoint:
    """Required lift coefficient at one wing area and airspeed."""

    wing_area_m2: float
    velocity_m_s: float
    required_lift_coefficient: float


@dataclass(frozen=True)
class Planform:
    """Solved half-wing panel holding a fixed total-aircraft reference area."""

    total_area_m2: float
    panel_area_m2: float
    semi_span_m: float
    root_chord_m: float
    tip_chord_m: float
    rake_deg: float                     # leading-edge sweep of the panel
    sweep_deg: float                    # the sweep value at sweep_reference
    sweep_reference: str
    quarter_chord_sweep_deg: float
    trailing_edge_sweep_deg: float
    taper_ratio: float
    panel_aspect_ratio: float
    aspect_ratio: float
    mean_chord_m: float
    mean_aerodynamic_chord_m: float
    mac_spanwise_station_m: float
    mac_le_offset_m: float
    mac_quarter_chord_offset_m: float
    points_m: tuple[tuple[float, float], ...]
    kind: str = "straight"
    sizing_mode: str = "area"
    # Populated only for the double-delta kind; zero otherwise.
    inboard_sweep_deg: float = 0.0
    outboard_sweep_deg: float = 0.0
    break_fraction: float = 0.0
    break_station_m: float = 0.0
    break_chord_m: float = 0.0


def _finite(name: str, value: Any) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{name} must be a finite number.")
    return number


def _positive(name: str, value: Any, *, allow_zero: bool = False) -> float:
    number = _finite(name, value)
    if allow_zero and number < 0.0:
        raise ValueError(f"{name} cannot be negative.")
    if not allow_zero and number <= 0.0:
        raise ValueError(f"{name} must be greater than zero.")
    return number


def weight_n(mass_kg: float, gravity_m_s2: float = GRAVITY_M_S2) -> float:
    """Return the weight the wing has to carry in level flight."""

    return mass_kg * gravity_m_s2


def required_lift_coefficient(
    mass_kg: float,
    air_density_kg_m3: float,
    velocity_m_s: float,
    wing_area_m2: float,
) -> float:
    """Lift coefficient needed to hold level flight at one area and speed."""

    return (2.0 * weight_n(mass_kg)) / (
        air_density_kg_m3 * velocity_m_s**2 * wing_area_m2
    )


def minimum_wing_area_m2(
    mass_kg: float,
    air_density_kg_m3: float,
    velocity_m_s: float,
    maximum_lift_coefficient: float,
) -> float:
    """Smallest wing area that holds level flight without exceeding C_L,max."""

    return (2.0 * weight_n(mass_kg)) / (
        air_density_kg_m3 * velocity_m_s**2 * maximum_lift_coefficient
    )


def stall_speed_m_s(
    mass_kg: float,
    air_density_kg_m3: float,
    wing_area_m2: float,
    maximum_lift_coefficient: float,
) -> float:
    """Return the level-flight stall speed at the supplied usable lift limit."""

    mass_kg = _positive("mass_kg", mass_kg)
    air_density_kg_m3 = _positive("air_density_kg_m3", air_density_kg_m3)
    wing_area_m2 = _positive("wing_area_m2", wing_area_m2)
    maximum_lift_coefficient = _positive(
        "maximum_lift_coefficient", maximum_lift_coefficient
    )
    return math.sqrt(
        2.0
        * weight_n(mass_kg)
        / (air_density_kg_m3 * wing_area_m2 * maximum_lift_coefficient)
    )


def sweep_velocities(config: dict[str, Any]) -> np.ndarray:
    """Return the equally spaced airspeeds the sweep evaluates."""

    sweep = config["lift_sweep"]
    return np.linspace(
        float(sweep["velocity_minimum_m_s"]),
        float(sweep["velocity_maximum_m_s"]),
        int(sweep["velocity_points"]),
    )


def sweep_areas(config: dict[str, Any]) -> np.ndarray:
    """Return the candidate wing areas, from a fraction of maximum to maximum."""

    maximum = float(config["aircraft"]["maximum_wing_area_m2"])
    points = int(config["lift_sweep"]["area_points"])
    return np.linspace(maximum * AREA_SWEEP_START_FRACTION, maximum, points)


def run_lift_sweep(config: dict[str, Any]) -> list[LiftPoint]:
    """Evaluate the required lift coefficient over the area-airspeed grid."""

    mass_kg = float(config["aircraft"]["mass_kg"])
    density = float(config["lift_sweep"]["air_density_kg_m3"])
    points: list[LiftPoint] = []
    for velocity in sweep_velocities(config):
        for area in sweep_areas(config):
            points.append(
                LiftPoint(
                    wing_area_m2=float(area),
                    velocity_m_s=float(velocity),
                    required_lift_coefficient=required_lift_coefficient(
                        mass_kg, density, float(velocity), float(area)
                    ),
                )
            )
    return points


def minimum_area_summary(config: dict[str, Any]) -> list[tuple[float, float, bool]]:
    """Return (velocity, minimum area, fits within the maximum area) per speed."""

    mass_kg = float(config["aircraft"]["mass_kg"])
    density = float(config["lift_sweep"]["air_density_kg_m3"])
    cl_usable = float(config["lift_sweep"]["usable_lift_coefficient"])
    maximum_area = float(config["aircraft"]["maximum_wing_area_m2"])

    summary: list[tuple[float, float, bool]] = []
    for velocity in sweep_velocities(config):
        area = minimum_wing_area_m2(mass_kg, density, float(velocity), cl_usable)
        summary.append((float(velocity), area, area <= maximum_area))
    return summary


def span_bounds_m(total_area_m2: float) -> tuple[float, float]:
    """Return the semi-span range spanning the supported panel aspect ratios."""

    panel_area = total_area_m2 / 2.0
    lower = math.sqrt(panel_area * MIN_PANEL_ASPECT_RATIO)
    upper = math.sqrt(panel_area * MAX_PANEL_ASPECT_RATIO)
    return lower, upper


def span_bounds_from_chords_m(root_chord_m: float, tip_chord_m: float) -> tuple[float, float]:
    """Semi-span range for the same aspect-ratio window, driven by the chords.

    When the root chord is the input the area is not known in advance, so the
    span cannot be bracketed from it. Panel aspect ratio is ``b^2 / A_panel`` and
    ``A_panel = c_mean * b``, so the ratio collapses to ``b / c_mean`` and the
    same aspect-ratio window becomes a plain multiple of the mean chord. The
    bracket is exact for a trapezoid, and slightly conservative for a double
    delta, whose leading-edge cutaway leaves it a little narrower than the
    trapezoid it is drawn inside.
    """

    mean_chord = 0.5 * (
        _positive("planform.root_chord_m", root_chord_m)
        + _positive("planform.tip_chord_m", tip_chord_m, allow_zero=True)
    )
    return mean_chord * MIN_PANEL_ASPECT_RATIO, mean_chord * MAX_PANEL_ASPECT_RATIO


def _double_delta_leading_edge(
    semi_span_m: float,
    inboard_sweep_deg: float,
    outboard_sweep_deg: float,
    break_fraction: float,
) -> tuple[float, float, float, float]:
    """Return the double-delta leading edge and the area beneath it.

    Gives ``(break_station, y at the break, y at the tip, area under the two
    segments)``. Both the area solver and its root-chord inverse work from this,
    so the two can never disagree about the shape of the leading edge.
    """

    break_fraction = _finite("planform.break_fraction", break_fraction)
    if not 0.0 < break_fraction < 1.0:
        raise ValueError("planform.break_fraction must be between 0 and 1 (exclusive).")

    break_station_m = break_fraction * semi_span_m
    outboard_span = semi_span_m - break_station_m
    tan_inboard = math.tan(math.radians(_finite("planform.inboard_sweep_deg", inboard_sweep_deg)))
    tan_outboard = math.tan(math.radians(_finite("planform.outboard_sweep_deg", outboard_sweep_deg)))

    y_break_le = break_station_m * tan_inboard
    y_tip_le = y_break_le + outboard_span * tan_outboard
    # A triangle inboard of the break plus a trapezoid outboard of it.
    area_under_le = (
        tan_inboard * break_station_m**2 / 2.0
        + y_break_le * outboard_span
        + tan_outboard * outboard_span**2 / 2.0
    )
    return break_station_m, y_break_le, y_tip_le, area_under_le


def planform_area_from_root_chord(
    root_chord_m: float,
    semi_span_m: float,
    *,
    kind: str = "straight",
    tip_chord_m: float = 0.0,
    inboard_sweep_deg: float = 0.0,
    outboard_sweep_deg: float = 0.0,
    break_fraction: float = 0.5,
) -> float:
    """Total area of the wing that has this root chord — the area inverse.

    :func:`build_planform` solves the root chord from the area; this solves the
    area from the root chord. They are the two directions of one equation, so
    feeding this result back into :func:`build_planform` returns the root chord
    it was given.
    """

    root_chord_m = _positive("planform.root_chord_m", root_chord_m)
    semi_span_m = _positive("planform.semi_span_m", semi_span_m)
    if kind not in PLANFORM_KINDS:
        raise ValueError(f"planform.kind must be one of {PLANFORM_KINDS}.")

    if kind == "straight":
        # Constant chord: the tip chord is the root chord, not a free input.
        panel_area = root_chord_m * semi_span_m
    elif kind == "delta":
        tip_chord_m = _positive("planform.tip_chord_m", tip_chord_m, allow_zero=True)
        panel_area = 0.5 * (root_chord_m + tip_chord_m) * semi_span_m
    else:  # double_delta
        tip_chord_m = _positive("planform.tip_chord_m", tip_chord_m, allow_zero=True)
        _, _, y_tip_le, area_under_le = _double_delta_leading_edge(
            semi_span_m, inboard_sweep_deg, outboard_sweep_deg, break_fraction
        )
        panel_area = (
            0.5 * semi_span_m * (root_chord_m + y_tip_le + tip_chord_m) - area_under_le
        )

    if panel_area <= 0.0:
        raise ValueError(
            "This root chord leaves no wing: the leading-edge sweep consumes the "
            "whole panel. Reduce the inboard sweep or raise the root chord."
        )
    return 2.0 * panel_area


def sweep_fraction(reference: str) -> float:
    """Return the chord fraction a named sweep reference is measured at."""

    try:
        return SWEEP_REFERENCES[reference]
    except KeyError:
        raise ValueError(
            f"planform.sweep_reference must be one of {tuple(SWEEP_REFERENCES)}."
        ) from None


def sweep_deg_at(
    reference: str,
    *,
    rake_deg: float,
    root_chord_m: float,
    tip_chord_m: float,
    semi_span_m: float,
) -> float:
    """Return the sweep angle at ``reference`` for a given leading-edge rake.

    Every chord line is parallel-shifted from the leading edge by the chord
    fraction, so the sweep at fraction ``n`` is
    ``tan(Lambda_n) = tan(rake) + n * (c_tip - c_root) / b``.
    """

    fraction = sweep_fraction(reference)
    tangent = math.tan(math.radians(rake_deg)) + fraction * (
        tip_chord_m - root_chord_m
    ) / semi_span_m
    return math.degrees(math.atan(tangent))


def _rake_from_sweep(
    sweep_deg: float,
    reference: str,
    *,
    root_chord_m: float,
    tip_chord_m: float,
    semi_span_m: float,
) -> float:
    """Invert :func:`sweep_deg_at` to recover the leading-edge rake."""

    fraction = sweep_fraction(reference)
    tangent = math.tan(math.radians(sweep_deg)) - fraction * (
        tip_chord_m - root_chord_m
    ) / semi_span_m
    return math.degrees(math.atan(tangent))


def _planform_reference_geometry(
    stations_m: tuple[float, ...],
    leading_edges_m: tuple[float, ...],
    trailing_edges_m: tuple[float, ...],
) -> tuple[float, float, float, float]:
    """Return exact area-derived MAC reference geometry for a piecewise panel.

    Each interval is linear in span, so the required integrals are analytical:

    ``MAC = integral(c² dy) / panel_area``

    The MAC spanwise station is the area centroid,
    ``integral(y c dy) / panel_area``. Its chordwise placement preserves the
    area-weighted local quarter-chord position. This remains well defined for a
    cranked leading edge, where simply applying the trapezoid formula would be
    incorrect.

    Returns ``(panel_area, MAC, y_MAC, x_LE_MAC)``. Here ``y`` is spanwise and
    ``x`` is chordwise/aft, matching the planform coordinates used by this
    module even though the stored point tuples are ordered ``(span, aft)``.
    """

    if not (
        len(stations_m) == len(leading_edges_m) == len(trailing_edges_m)
        and len(stations_m) >= 2
    ):
        raise ValueError("Planform reference geometry needs matching station arrays.")

    area = 0.0
    chord_squared_integral = 0.0
    span_first_moment = 0.0
    leading_edge_chord_integral = 0.0

    for index in range(len(stations_m) - 1):
        y0 = stations_m[index]
        y1 = stations_m[index + 1]
        length = y1 - y0
        if length <= 0.0:
            raise ValueError("Planform stations must increase from root to tip.")

        le0 = leading_edges_m[index]
        le1 = leading_edges_m[index + 1]
        chord0 = trailing_edges_m[index] - le0
        chord1 = trailing_edges_m[index + 1] - le1
        if chord0 < -1e-12 or chord1 < -1e-12:
            raise ValueError("The leading edge crosses the trailing edge.")
        chord0 = max(chord0, 0.0)
        chord1 = max(chord1, 0.0)

        chord_delta = chord1 - chord0
        leading_edge_delta = le1 - le0

        area += length * (chord0 + chord1) / 2.0
        chord_squared_integral += length * (
            chord0**2 + chord0 * chord1 + chord1**2
        ) / 3.0
        span_first_moment += length * (
            y0 * (chord0 + chord_delta / 2.0)
            + length * (chord0 / 2.0 + chord_delta / 3.0)
        )
        leading_edge_chord_integral += length * (
            chord0 * le0
            + 0.5 * (chord0 * leading_edge_delta + le0 * chord_delta)
            + chord_delta * leading_edge_delta / 3.0
        )

    if area <= 0.0:
        raise ValueError("The planform must have positive area.")

    mac = chord_squared_integral / area
    mac_spanwise_station = span_first_moment / area
    quarter_chord_offset = (
        leading_edge_chord_integral + 0.25 * chord_squared_integral
    ) / area
    mac_le_offset = quarter_chord_offset - 0.25 * mac
    return area, mac, mac_spanwise_station, mac_le_offset


def build_planform(
    total_area_m2: float | None,
    semi_span_m: float,
    *,
    kind: str = "straight",
    sizing_mode: str = "area",
    root_chord_m: float = 0.0,
    tip_chord_m: float = 0.0,
    sweep_deg: float = 0.0,
    sweep_reference: str = "leading_edge",
    inboard_sweep_deg: float = 0.0,
    outboard_sweep_deg: float = 0.0,
    break_fraction: float = 0.5,
) -> Planform:
    """Solve the half-wing panel, holding either the area or the root chord.

    In the default ``area`` sizing mode the panel holds ``total_area_m2`` exactly
    and the root chord is derived: ``straight`` keeps both chords equal to
    ``A / b``, and ``delta`` takes the tip chord as given and solves
    ``c_root = 2 A / b - c_tip``. In ``root_chord`` mode the roles swap —
    ``root_chord_m`` is held and the area falls out of
    :func:`planform_area_from_root_chord`, so ``total_area_m2`` is ignored and
    may be ``None``. Either way one equation ties the two together, so the
    geometry is fully determined and the panel is solved by the same code.

    Both single-edge kinds position their leading edge with ``sweep_deg`` at
    ``sweep_reference`` (leading edge, quarter chord, or trailing edge); sweep is
    a pure chordwise shear that never changes the area, span, or chords.

    ``double_delta`` breaks the leading edge at ``break_fraction`` of the
    semi-span into a steep ``inboard_sweep_deg`` and a shallower
    ``outboard_sweep_deg`` segment over a straight trailing edge.
    """

    semi_span_m = _positive("planform.semi_span_m", semi_span_m)
    if kind not in PLANFORM_KINDS:
        raise ValueError(f"planform.kind must be one of {PLANFORM_KINDS}.")
    if sizing_mode not in PLANFORM_SIZING_MODES:
        raise ValueError(f"planform.sizing_mode must be one of {PLANFORM_SIZING_MODES}.")

    if sizing_mode == "root_chord":
        total_area_m2 = planform_area_from_root_chord(
            root_chord_m,
            semi_span_m,
            kind=kind,
            tip_chord_m=tip_chord_m,
            inboard_sweep_deg=inboard_sweep_deg,
            outboard_sweep_deg=outboard_sweep_deg,
            break_fraction=break_fraction,
        )
    elif total_area_m2 is None:
        raise ValueError("planform.total_area_m2 is required when sizing by area.")

    total_area_m2 = _positive("planform.total_area_m2", total_area_m2)
    panel_area = total_area_m2 / 2.0

    if kind == "double_delta":
        return _build_double_delta(
            total_area_m2,
            semi_span_m,
            panel_area,
            tip_chord_m=tip_chord_m,
            inboard_sweep_deg=inboard_sweep_deg,
            outboard_sweep_deg=outboard_sweep_deg,
            break_fraction=break_fraction,
            sizing_mode=sizing_mode,
        )

    sweep_deg = _finite("planform.sweep_deg", sweep_deg)
    sweep_fraction(sweep_reference)  # validates the reference name early

    if kind == "delta":
        tip_chord_m = _positive("planform.tip_chord_m", tip_chord_m, allow_zero=True)
        root_chord_m = 2.0 * panel_area / semi_span_m - tip_chord_m
        if root_chord_m < 0.0:
            raise ValueError(
                "planform.tip_chord_m is too large for this span: the root chord "
                "needed to hold the area would be negative."
            )
    else:  # straight
        root_chord_m = tip_chord_m = panel_area / semi_span_m

    rake_deg = _rake_from_sweep(
        sweep_deg,
        sweep_reference,
        root_chord_m=root_chord_m,
        tip_chord_m=tip_chord_m,
        semi_span_m=semi_span_m,
    )
    rake_rad = math.radians(rake_deg)
    leading_edge_offset_m = semi_span_m * math.tan(rake_rad)
    points = (
        (0.0, 0.0),
        (semi_span_m, leading_edge_offset_m),
        (semi_span_m, leading_edge_offset_m + tip_chord_m),
        (0.0, root_chord_m),
    )

    def _sweep(reference: str) -> float:
        return sweep_deg_at(
            reference,
            rake_deg=rake_deg,
            root_chord_m=root_chord_m,
            tip_chord_m=tip_chord_m,
            semi_span_m=semi_span_m,
        )

    taper = tip_chord_m / root_chord_m if root_chord_m > 1e-12 else math.inf
    panel_aspect_ratio = semi_span_m**2 / panel_area
    # Full-wing aspect ratio: span is 2*b, reference area is the total area.
    aspect_ratio = (2.0 * semi_span_m) ** 2 / total_area_m2
    reference_area, mac, mac_station, mac_le = _planform_reference_geometry(
        (0.0, semi_span_m),
        (0.0, leading_edge_offset_m),
        (root_chord_m, leading_edge_offset_m + tip_chord_m),
    )
    if not math.isclose(reference_area, panel_area, rel_tol=1e-12, abs_tol=1e-12):
        raise RuntimeError("Internal planform area and MAC integrations disagree.")

    return Planform(
        total_area_m2=total_area_m2,
        panel_area_m2=panel_area,
        semi_span_m=semi_span_m,
        root_chord_m=root_chord_m,
        tip_chord_m=tip_chord_m,
        rake_deg=rake_deg,
        sweep_deg=sweep_deg,
        sweep_reference=sweep_reference,
        quarter_chord_sweep_deg=_sweep("quarter_chord"),
        trailing_edge_sweep_deg=_sweep("trailing_edge"),
        taper_ratio=taper,
        panel_aspect_ratio=panel_aspect_ratio,
        aspect_ratio=aspect_ratio,
        mean_chord_m=panel_area / semi_span_m,
        mean_aerodynamic_chord_m=mac,
        mac_spanwise_station_m=mac_station,
        mac_le_offset_m=mac_le,
        mac_quarter_chord_offset_m=mac_le + 0.25 * mac,
        points_m=points,
        kind=kind,
        sizing_mode=sizing_mode,
        inboard_sweep_deg=rake_deg,
        outboard_sweep_deg=rake_deg,
    )


def _build_double_delta(
    total_area_m2: float,
    semi_span_m: float,
    panel_area: float,
    *,
    tip_chord_m: float,
    inboard_sweep_deg: float,
    outboard_sweep_deg: float,
    break_fraction: float,
    sizing_mode: str = "area",
) -> Planform:
    """Solve the double-delta pentagon that holds the requested area exactly.

    The leading edge is a two-segment polyline and the trailing edge a single
    straight line. The root chord is chosen so the area under the trailing edge
    minus the area under the leading edge equals the panel area:

        A = b (c_root + y_tip_le + c_tip) / 2  -  I_LE

    where ``I_LE`` is the area beneath the two leading-edge segments. Solving for
    the root chord gives ``c_root = 2 (A + I_LE) / b - y_tip_le - c_tip``, which
    is what :func:`planform_area_from_root_chord` inverts.
    """

    tip_chord_m = _positive("planform.tip_chord_m", tip_chord_m, allow_zero=True)
    inboard = _finite("planform.inboard_sweep_deg", inboard_sweep_deg)
    outboard = _finite("planform.outboard_sweep_deg", outboard_sweep_deg)

    b = semi_span_m
    break_station_m, y_break_le, y_tip_le, area_under_le = _double_delta_leading_edge(
        b, inboard, outboard, break_fraction
    )
    break_fraction = break_station_m / b
    root_chord_m = 2.0 * (panel_area + area_under_le) / b - y_tip_le - tip_chord_m
    if root_chord_m < 0.0:
        raise ValueError(
            "The inboard sweep and tip chord are too large for this span: the "
            "root chord needed to hold the area would be negative."
        )

    # Straight trailing edge from the root to the tip.
    y_tip_te = y_tip_le + tip_chord_m
    y_break_te = root_chord_m + (break_station_m / b) * (y_tip_te - root_chord_m)
    break_chord_m = y_break_te - y_break_le
    if break_chord_m < 0.0:
        raise ValueError(
            "The inboard leading edge crosses the trailing edge: reduce the "
            "inboard sweep or move the break outboard."
        )

    points = (
        (0.0, 0.0),
        (break_station_m, y_break_le),
        (b, y_tip_le),
        (b, y_tip_te),
        (0.0, root_chord_m),
    )
    trailing_edge_sweep_deg = math.degrees(math.atan((y_tip_te - root_chord_m) / b))
    quarter_chord_sweep_deg = math.degrees(
        math.atan((y_tip_le + 0.25 * tip_chord_m - 0.25 * root_chord_m) / b)
    )
    taper = tip_chord_m / root_chord_m if root_chord_m > 1e-12 else math.inf
    reference_area, mac, mac_station, mac_le = _planform_reference_geometry(
        (0.0, break_station_m, b),
        (0.0, y_break_le, y_tip_le),
        (root_chord_m, y_break_te, y_tip_te),
    )
    if not math.isclose(reference_area, panel_area, rel_tol=1e-12, abs_tol=1e-12):
        raise RuntimeError("Internal double-delta area and MAC integrations disagree.")

    return Planform(
        total_area_m2=total_area_m2,
        panel_area_m2=panel_area,
        semi_span_m=b,
        root_chord_m=root_chord_m,
        tip_chord_m=tip_chord_m,
        rake_deg=inboard,
        sweep_deg=inboard,
        sweep_reference="leading_edge",
        quarter_chord_sweep_deg=quarter_chord_sweep_deg,
        trailing_edge_sweep_deg=trailing_edge_sweep_deg,
        taper_ratio=taper,
        panel_aspect_ratio=b**2 / panel_area,
        aspect_ratio=(2.0 * b) ** 2 / total_area_m2,
        mean_chord_m=panel_area / b,
        mean_aerodynamic_chord_m=mac,
        mac_spanwise_station_m=mac_station,
        mac_le_offset_m=mac_le,
        mac_quarter_chord_offset_m=mac_le + 0.25 * mac,
        points_m=points,
        kind="double_delta",
        sizing_mode=sizing_mode,
        inboard_sweep_deg=inboard,
        outboard_sweep_deg=outboard,
        break_fraction=break_fraction,
        break_station_m=break_station_m,
        break_chord_m=break_chord_m,
    )


def planform_kind_from_config(planform: dict[str, Any]) -> str:
    """Resolve the planform kind, honouring the legacy ``delta_wing`` flag."""

    kind = planform.get("kind")
    if kind is None:
        return "delta" if planform.get("delta_wing", False) else "straight"
    if kind not in PLANFORM_KINDS:
        raise ValueError(f"planform.kind must be one of {PLANFORM_KINDS}.")
    return str(kind)


def planform_sizing_mode_from_config(planform: dict[str, Any]) -> str:
    """Resolve which of the area and the root chord the configuration drives."""

    mode = str(planform.get("sizing_mode", "area"))
    if mode not in PLANFORM_SIZING_MODES:
        raise ValueError(f"planform.sizing_mode must be one of {PLANFORM_SIZING_MODES}.")
    return mode


def planform_from_config(config: dict[str, Any]) -> Planform:
    """Build the planform described by the configuration's ``planform`` block.

    Under ``sizing_mode: root_chord`` the root chord is authoritative and the
    area is recomputed from it, so a hand-edited root chord always wins over a
    stale ``total_area_m2`` left in the file.
    """

    planform = config["planform"]
    # ``rake_deg`` is the legacy key for leading-edge sweep; honour it when the
    # newer sweep_deg/sweep_reference pair is absent.
    sweep_deg = float(planform.get("sweep_deg", planform.get("rake_deg", 0.0)))
    sweep_reference = str(planform.get("sweep_reference", "leading_edge"))
    sizing_mode = planform_sizing_mode_from_config(planform)
    if sizing_mode == "root_chord":
        if "root_chord_m" not in planform:
            raise ValueError(
                "planform.root_chord_m is required when sizing_mode is root_chord."
            )
        total_area_m2 = None
    else:
        if "total_area_m2" not in planform:
            raise ValueError("planform.total_area_m2 is required when sizing by area.")
        total_area_m2 = float(planform["total_area_m2"])
    return build_planform(
        total_area_m2,
        float(planform["semi_span_m"]),
        kind=planform_kind_from_config(planform),
        sizing_mode=sizing_mode,
        root_chord_m=float(planform.get("root_chord_m", 0.0)),
        tip_chord_m=float(planform.get("tip_chord_m", 0.0)),
        sweep_deg=sweep_deg,
        sweep_reference=sweep_reference,
        inboard_sweep_deg=float(planform.get("inboard_sweep_deg", 0.0)),
        outboard_sweep_deg=float(planform.get("outboard_sweep_deg", 0.0)),
        break_fraction=float(planform.get("break_fraction", 0.5)),
    )


def load_config(path: Path) -> dict[str, Any]:
    """Load and validate a wing-sizing YAML configuration."""

    config = load_tool_config(path, "wing_sizing")
    if not isinstance(config, dict):
        raise ValueError("Configuration root must be a mapping.")
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    """Validate the configuration, including the planform area constraint."""

    for section in ("aircraft", "lift_sweep", "planform", "outputs"):
        if section not in config or not isinstance(config[section], dict):
            raise ValueError(f"Missing configuration section: {section}")

    aircraft = config["aircraft"]
    _positive("aircraft.mass_kg", aircraft["mass_kg"])
    _positive("aircraft.maximum_wing_area_m2", aircraft["maximum_wing_area_m2"])

    sweep = config["lift_sweep"]
    _positive("lift_sweep.air_density_kg_m3", sweep["air_density_kg_m3"])
    minimum_velocity = _positive("lift_sweep.velocity_minimum_m_s", sweep["velocity_minimum_m_s"])
    maximum_velocity = _positive("lift_sweep.velocity_maximum_m_s", sweep["velocity_maximum_m_s"])
    if maximum_velocity < minimum_velocity:
        raise ValueError(
            "lift_sweep.velocity_maximum_m_s cannot be below lift_sweep.velocity_minimum_m_s."
        )
    if int(sweep["velocity_points"]) < 1:
        raise ValueError("lift_sweep.velocity_points must be at least 1.")
    if int(sweep["area_points"]) < 2:
        raise ValueError("lift_sweep.area_points must be at least 2.")
    _positive("lift_sweep.usable_lift_coefficient", sweep["usable_lift_coefficient"])
    lower = _positive("lift_sweep.lift_coefficient_minimum", sweep["lift_coefficient_minimum"], allow_zero=True)
    upper = _positive("lift_sweep.lift_coefficient_maximum", sweep["lift_coefficient_maximum"])
    if upper <= lower:
        raise ValueError(
            "lift_sweep.lift_coefficient_maximum must exceed lift_sweep.lift_coefficient_minimum."
        )

    # Raises if the requested geometry cannot hold the requested area.
    planform_from_config(config)

    if "directory" not in config["outputs"]:
        raise ValueError("outputs.directory is required.")


def build_report(config: dict[str, Any], planform: Planform) -> str:
    """Render the auditable text report for one configuration."""

    aircraft = config["aircraft"]
    sweep = config["lift_sweep"]
    maximum_area = float(aircraft["maximum_wing_area_m2"])
    lines: list[str] = []
    separator = "=" * 66

    lines.append(separator)
    lines.append("  WING SIZING — LIFT, AREA, AND PLANFORM")
    lines.append(separator)
    lines.append("")
    lines.append("── INPUTS ─────────────────────────────────────────────────────")
    lines.append(f"  All-up mass               : {float(aircraft['mass_kg']):.3f} kg")
    lines.append(f"  Weight                    : {weight_n(float(aircraft['mass_kg'])):.2f} N")
    lines.append(f"  Maximum wing area         : {maximum_area:.4f} m²")
    lines.append(f"  Air density               : {float(sweep['air_density_kg_m3']):.4f} kg/m³")
    lines.append(f"  Usable C_L (sizing limit) : {float(sweep['usable_lift_coefficient']):.3f}")
    lines.append("")
    lines.append("── REQUIRED C_L AT THE MAXIMUM AREA ───────────────────────────")
    mass_kg = float(aircraft["mass_kg"])
    density = float(sweep["air_density_kg_m3"])
    for velocity in sweep_velocities(config):
        coefficient = required_lift_coefficient(mass_kg, density, float(velocity), maximum_area)
        lines.append(f"  V = {float(velocity):6.2f} m/s        C_L = {coefficient:7.3f}")
    lines.append("")
    lines.append("── MINIMUM AREA AT THE USABLE C_L ─────────────────────────────")
    for velocity, area, fits in minimum_area_summary(config):
        flag = "within maximum area" if fits else "EXCEEDS maximum area"
        lines.append(f"  V = {velocity:6.2f} m/s        S = {area:.4f} m²   ({flag})")
    lines.append("")
    driven = "root chord (area solved)" if planform.sizing_mode == "root_chord" else (
        "wing area (root chord solved)"
    )
    lines.append("── PLANFORM (holds the requested area exactly) ────────────────")
    lines.append(f"  Planform kind             : {planform.kind.replace('_', ' ')}")
    lines.append(f"  Sized by                  : {driven}")
    lines.append(f"  Total area (both panels)  : {planform.total_area_m2:.4f} m²")
    lines.append(f"  Panel area (one side)     : {planform.panel_area_m2:.4f} m²")
    lines.append(f"  Semi-span (one panel)     : {planform.semi_span_m:.4f} m")
    lines.append(f"  Full span                 : {2.0 * planform.semi_span_m:.4f} m")
    lines.append(f"  Root chord                : {planform.root_chord_m:.4f} m")
    lines.append(f"  Tip chord                 : {planform.tip_chord_m:.4f} m")
    lines.append(f"  Standard mean chord (S/b) : {planform.mean_chord_m:.4f} m")
    lines.append(f"  Mean aerodynamic chord    : {planform.mean_aerodynamic_chord_m:.4f} m")
    lines.append(
        f"  MAC spanwise station      : {planform.mac_spanwise_station_m:.4f} m "
        "from centreline"
    )
    lines.append(
        f"  MAC leading-edge offset   : {planform.mac_le_offset_m:.4f} m aft of root LE"
    )
    lines.append(
        f"  MAC quarter-chord offset  : {planform.mac_quarter_chord_offset_m:.4f} m "
        "aft of root LE"
    )
    lines.append(f"  Taper ratio (Ct/Cr)       : {planform.taper_ratio:.4f}")
    if planform.kind == "double_delta":
        lines.append(
            f"  Break station             : {planform.break_station_m:.4f} m "
            f"({planform.break_fraction * 100:.0f}% of semi-span)"
        )
        lines.append(f"  Break chord               : {planform.break_chord_m:.4f} m")
        lines.append(f"  Inboard leading-edge sweep: {planform.inboard_sweep_deg:.2f} °")
        lines.append(f"  Outboard leading-edge sweep: {planform.outboard_sweep_deg:.2f} °")
        lines.append(f"  Overall quarter-chord sweep: {planform.quarter_chord_sweep_deg:.2f} °")
        lines.append(f"  Trailing-edge sweep       : {planform.trailing_edge_sweep_deg:.2f} °")
    else:
        lines.append(f"  Sweep driven at           : {planform.sweep_reference} ({planform.sweep_deg:.2f} °)")
        lines.append(f"  Leading-edge sweep        : {planform.rake_deg:.2f} °")
        lines.append(f"  Quarter-chord sweep       : {planform.quarter_chord_sweep_deg:.2f} °")
        lines.append(f"  Trailing-edge sweep       : {planform.trailing_edge_sweep_deg:.2f} °")
    lines.append(f"  Panel aspect ratio        : {planform.panel_aspect_ratio:.3f}")
    lines.append(f"  Full-wing aspect ratio    : {planform.aspect_ratio:.3f}")
    wing_loading_kg_m2 = mass_kg / planform.total_area_m2
    wing_loading_n_m2 = weight_n(mass_kg) / planform.total_area_m2
    stall_speed = stall_speed_m_s(
        mass_kg,
        density,
        planform.total_area_m2,
        float(sweep["usable_lift_coefficient"]),
    )
    lines.append(f"  Wing loading              : {wing_loading_kg_m2:.3f} kg/m²")
    lines.append(f"  Weight loading            : {wing_loading_n_m2:.2f} N/m²")
    lines.append(f"  Stall speed at usable C_L : {stall_speed:.2f} m/s")
    lines.append("")
    lines.append(separator)
    lines.append("  Level-flight lift only. No stall margin, control power, or")
    lines.append("  structural check is applied — treat the areas as screening data.")
    lines.append(separator)
    return "\n".join(lines)


def write_csv(points: list[LiftPoint], path: Path) -> None:
    """Write the lift sweep to CSV."""

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("wing_area_m2,velocity_m_s,required_lift_coefficient\n")
        for point in points:
            stream.write(
                f"{point.wing_area_m2:.6f},"
                f"{point.velocity_m_s:.6f},"
                f"{point.required_lift_coefficient:.6f}\n"
            )


def draw_lift_sweep(config: dict[str, Any], axes: Any) -> None:
    """Paint the required-C_L versus area sweep onto ``axes``.

    Backend-agnostic on purpose: the PNG writer, the interactive HTML exporter,
    and the on-screen chart tab all call this one definition.
    """

    mass_kg = float(config["aircraft"]["mass_kg"])
    maximum_area = float(config["aircraft"]["maximum_wing_area_m2"])
    sweep = config["lift_sweep"]
    density = float(sweep["air_density_kg_m3"])
    cl_lower = float(sweep["lift_coefficient_minimum"])
    cl_upper = float(sweep["lift_coefficient_maximum"])
    areas = sweep_areas(config)

    for velocity in sweep_velocities(config):
        coefficients = required_lift_coefficient(mass_kg, density, float(velocity), areas)
        line = axes.plot(areas, coefficients, linewidth=2, label=f"V = {float(velocity):.1f} m/s")
        at_maximum = float(coefficients[-1])
        if cl_lower <= at_maximum <= cl_upper:
            axes.plot(maximum_area, at_maximum, marker="o", color=line[0].get_color())
            axes.annotate(
                f"  C_L = {at_maximum:.2f}",
                (maximum_area, at_maximum),
                textcoords="offset points",
                xytext=(5, 5),
                ha="left",
            )
    axes.axhline(
        float(sweep["usable_lift_coefficient"]),
        color="#444444",
        linestyle=":",
        linewidth=1.5,
        label=f"Usable C_L = {float(sweep['usable_lift_coefficient']):.2f}",
    )
    axes.plot([], [], "ko", label=f"Maximum area ({maximum_area:g} m²)")
    axes.set_title("Wing area versus required lift coefficient")
    axes.set_xlabel("Wing area [m²]")
    axes.set_ylabel("Required lift coefficient")
    axes.set_ylim(cl_lower, cl_upper)
    axes.grid(True, linestyle="--", alpha=0.7)
    axes.legend()


def draw_planform(planform: Planform, axes: Any) -> None:
    """Paint the solved half-wing outline onto ``axes``."""

    closed = list(planform.points_m) + [planform.points_m[0]]
    # The label is not shown on the static chart (no legend is drawn); it names
    # the outline in the interactive read-out and legend.
    axes.plot(
        [x for x, _ in closed],
        [y for _, y in closed],
        color="#1f4e79",
        linewidth=2,
        label="Panel outline",
    )
    axes.fill(
        [x for x, _ in planform.points_m],
        [y for _, y in planform.points_m],
        color="#1f4e79",
        alpha=0.25,
    )
    axes.set_title(
        f"Half-wing panel — {planform.panel_area_m2:.4f} m², AR {planform.aspect_ratio:.2f}"
    )
    axes.set_xlabel("Spanwise station [m]")
    axes.set_ylabel("Chordwise station, aft positive [m]")
    axes.invert_yaxis()
    axes.set_aspect("equal", adjustable="datalim")
    axes.grid(True, linestyle="--", alpha=0.5)


def sweep_chart_subtitle(config: dict[str, Any]) -> str:
    """One line of provenance for the interactive sweep chart header."""

    aircraft = config["aircraft"]
    sweep = config["lift_sweep"]
    return (
        f"{float(aircraft['mass_kg']):g} kg · ρ = {float(sweep['air_density_kg_m3']):g} kg/m³"
        f" · maximum area {float(aircraft['maximum_wing_area_m2']):g} m²"
        f" · usable C_L = {float(sweep['usable_lift_coefficient']):g}"
    )


def planform_chart_subtitle(planform: Planform) -> str:
    """One line of provenance for the interactive planform chart header."""

    return (
        f"{planform.kind.replace('_', ' ')} · total area {planform.total_area_m2:.4f} m²"
        f" · full span {2.0 * planform.semi_span_m:.3f} m"
        f" · Cr {planform.root_chord_m:.3f} m, Ct {planform.tip_chord_m:.3f} m"
        f" · MAC {planform.mean_aerodynamic_chord_m:.3f} m"
    )


def write_plots(config: dict[str, Any], planform: Planform, output_directory: Path) -> list[Path]:
    """Write the required-C_L sweep chart and the planform outline chart."""

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    output_directory.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for name, figsize, draw in (
        ("required_cl_vs_area.png", (10, 6), lambda axes: draw_lift_sweep(config, axes)),
        ("wing_planform.png", (9, 5), lambda axes: draw_planform(planform, axes)),
    ):
        figure, axes = plt.subplots(figsize=figsize)
        draw(axes)
        figure.tight_layout()
        path = output_directory / name
        figure.savefig(path, dpi=160)
        plt.close(figure)
        written.append(path)

    return written


def write_interactive_charts(
    config: dict[str, Any], planform: Planform, output_directory: Path
) -> list[Path]:
    """Write both charts as hover-readable standalone HTML pages."""

    from .interactive_chart import render_interactive_html

    return [
        render_interactive_html(
            lambda axes: draw_lift_sweep(config, axes),
            output_directory / "required_cl_vs_area.html",
            figsize=(10, 6),
            subtitle=sweep_chart_subtitle(config),
        ),
        render_interactive_html(
            lambda axes: draw_planform(planform, axes),
            output_directory / "wing_planform.html",
            figsize=(9, 5),
            subtitle=planform_chart_subtitle(planform),
        ),
    ]


def _default_config_path() -> Path:
    return CONFIG_ROOT / "wing_sizing_baseline.yaml"


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    """Resolve the configured output directory relative to the package root."""

    return resolve_output_path(config["outputs"]["directory"], config_path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the Project PRISM wing lift, area, and planform model."
    )
    parser.add_argument("--config", type=Path, default=_default_config_path())
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    config_path = args.config.resolve()
    config = load_config(config_path)
    planform = planform_from_config(config)
    points = run_lift_sweep(config)

    output_directory = resolve_output_directory(config, config_path)
    write_csv(points, output_directory / "required_cl_vs_area.csv")
    report = build_report(config, planform)
    (output_directory / "wing_sizing_report.txt").write_text(report + "\n", encoding="utf-8")
    print_report(report)

    if not args.no_plots:
        if bool(config["outputs"].get("write_plots", True)):
            write_plots(config, planform, output_directory)
        if bool(config["outputs"].get("write_interactive_charts", True)):
            write_interactive_charts(config, planform, output_directory)
    print(f"Results: {output_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

