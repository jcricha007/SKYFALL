"""Tool 6: quasi-one-dimensional converging-diverging nozzle design.

The version-2 model enforces the choked-flow relationship between stagnation
conditions, throat area, and mass flow. It sizes either throat area from a
requested exhaust flow or exhaust flow from a fixed throat, resolves off-design
regimes, generates dimensional contour/station data, and reports gross nozzle
thrust separately from optional engine stream thrust.

This is an ideal-gas, calorically perfect, adiabatic, quasi-1D screen. It is not
CFD, a boundary-layer solver, a combustor/turbine cycle, or an installed-engine
model.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable

from .console import print_report
from .aircraft_profile import load_tool_config
from .runtime import CONFIG_ROOT, resolve_output_path


SCHEMA_VERSION = 2
AIR_GAMMA = 1.4
AIR_GAS_CONSTANT_J_KG_K = 287.05287
STANDARD_GRAVITY_M_S2 = 9.80665

FLOW_SIZING_MODES = ("size_throat_from_mass_flow", "mass_flow_from_throat")
EXIT_MODES = ("manual_area_ratio", "matched_pressure")
CONTOURS = ("conical", "bell", "smooth", "convergent")
ATMOSPHERE_MODES = ("isa", "manual")


# ---------------------------------------------------------------------------
# Gas dynamics
# ---------------------------------------------------------------------------


def area_ratio(mach: float, gamma: float) -> float:
    """Return isentropic A/A-star for a positive Mach number."""
    if mach <= 0.0:
        raise ValueError("Mach number must be positive.")
    exponent = (gamma + 1.0) / (2.0 * (gamma - 1.0))
    bracket = (2.0 / (gamma + 1.0)) * (
        1.0 + 0.5 * (gamma - 1.0) * mach * mach
    )
    return bracket**exponent / mach


def p_ratio(mach: float, gamma: float) -> float:
    """Return isentropic static-to-total pressure ratio."""
    return (1.0 + 0.5 * (gamma - 1.0) * mach * mach) ** (
        -gamma / (gamma - 1.0)
    )


def t_ratio(mach: float, gamma: float) -> float:
    """Return isentropic static-to-total temperature ratio."""
    return 1.0 / (1.0 + 0.5 * (gamma - 1.0) * mach * mach)


def critical_pressure_ratio(gamma: float) -> float:
    """Return the static-to-total pressure ratio at a sonic station."""
    return p_ratio(1.0, gamma)


def _bisect(
    function: Callable[[float], float],
    low: float,
    high: float,
    *,
    tolerance: float = 1.0e-12,
    iterations: int = 240,
) -> float:
    f_low = function(low)
    f_high = function(high)
    if f_low == 0.0:
        return low
    if f_high == 0.0:
        return high
    if (f_low < 0.0) == (f_high < 0.0):
        raise ValueError("Root is not bracketed.")
    for _ in range(iterations):
        middle = 0.5 * (low + high)
        f_middle = function(middle)
        if abs(f_middle) <= tolerance or abs(high - low) <= tolerance:
            return middle
        if (f_low < 0.0) == (f_middle < 0.0):
            low, f_low = middle, f_middle
        else:
            high, f_high = middle, f_middle
    return 0.5 * (low + high)


def mach_from_area(area_over_star: float, supersonic: bool, gamma: float) -> float:
    """Invert the area-Mach relation on the requested branch."""
    if area_over_star < 1.0 - 1.0e-10:
        raise ValueError("A/A-star cannot be below 1.")
    if area_over_star <= 1.0 + 1.0e-9:
        return 1.0
    function = lambda mach: area_ratio(mach, gamma) - area_over_star
    if supersonic:
        return _bisect(function, 1.0 + 1.0e-9, 50.0)
    return _bisect(function, 1.0e-8, 1.0 - 1.0e-9)


def mach_from_pressure_ratio(static_over_total: float, gamma: float) -> float:
    """Invert the isentropic pressure relation."""
    if not 0.0 < static_over_total <= 1.0:
        raise ValueError("Static-to-total pressure ratio must be within (0, 1].")
    term = static_over_total ** (-(gamma - 1.0) / gamma) - 1.0
    return math.sqrt(max(0.0, 2.0 * term / (gamma - 1.0)))


def shock_downstream_mach(upstream_mach: float, gamma: float) -> float:
    """Return Mach immediately downstream of a normal shock."""
    if upstream_mach < 1.0:
        raise ValueError("Normal-shock upstream Mach must be at least one.")
    numerator = 1.0 + 0.5 * (gamma - 1.0) * upstream_mach**2
    denominator = gamma * upstream_mach**2 - 0.5 * (gamma - 1.0)
    return math.sqrt(numerator / denominator)


def shock_static_pressure_ratio(upstream_mach: float, gamma: float) -> float:
    """Return static pressure ratio across a normal shock."""
    return 1.0 + 2.0 * gamma * (upstream_mach**2 - 1.0) / (gamma + 1.0)


def shock_p0_ratio(upstream_mach: float, gamma: float) -> float:
    """Return normal-shock total-pressure ratio."""
    first = (
        (gamma + 1.0)
        * upstream_mach**2
        / (2.0 + (gamma - 1.0) * upstream_mach**2)
    ) ** (gamma / (gamma - 1.0))
    second = (
        (gamma + 1.0)
        / (2.0 * gamma * upstream_mach**2 - (gamma - 1.0))
    ) ** (1.0 / (gamma - 1.0))
    return first * second


def mass_flow_parameter(mach: float, gamma: float) -> float:
    """Return the dimensionless Mach-dependent mass-flow parameter."""
    exponent = -(gamma + 1.0) / (2.0 * (gamma - 1.0))
    return math.sqrt(gamma) * mach * (
        1.0 + 0.5 * (gamma - 1.0) * mach**2
    ) ** exponent


def mass_flow_rate(
    *,
    area_m2: float,
    mach: float,
    total_pressure_pa: float,
    total_temperature_k: float,
    gamma: float,
    gas_constant_j_kg_k: float,
    discharge_coefficient: float = 1.0,
) -> float:
    """Return quasi-1D mass flow at a station."""
    return (
        discharge_coefficient
        * area_m2
        * total_pressure_pa
        / math.sqrt(gas_constant_j_kg_k * total_temperature_k)
        * mass_flow_parameter(mach, gamma)
    )


def choked_mass_flux(
    *,
    total_pressure_pa: float,
    total_temperature_k: float,
    gamma: float,
    gas_constant_j_kg_k: float,
    discharge_coefficient: float = 1.0,
) -> float:
    """Return choked mass flow per unit throat area."""
    return mass_flow_rate(
        area_m2=1.0,
        mach=1.0,
        total_pressure_pa=total_pressure_pa,
        total_temperature_k=total_temperature_k,
        gamma=gamma,
        gas_constant_j_kg_k=gas_constant_j_kg_k,
        discharge_coefficient=discharge_coefficient,
    )


def throat_area_for_mass_flow(
    *,
    mass_flow_kg_s: float,
    total_pressure_pa: float,
    total_temperature_k: float,
    gamma: float,
    gas_constant_j_kg_k: float,
    discharge_coefficient: float = 1.0,
) -> float:
    """Size throat area for a specified choked mass flow."""
    flux = choked_mass_flux(
        total_pressure_pa=total_pressure_pa,
        total_temperature_k=total_temperature_k,
        gamma=gamma,
        gas_constant_j_kg_k=gas_constant_j_kg_k,
        discharge_coefficient=discharge_coefficient,
    )
    return mass_flow_kg_s / flux


def speed_of_sound(
    temperature_k: float,
    gamma: float,
    gas_constant_j_kg_k: float,
) -> float:
    return math.sqrt(gamma * gas_constant_j_kg_k * temperature_k)


# ---------------------------------------------------------------------------
# Atmosphere
# ---------------------------------------------------------------------------


def isa(altitude_m: float) -> tuple[float, float]:
    """Return ISA pressure [Pa] and temperature [K] from 0 to 20 km."""
    if not 0.0 <= altitude_m <= 20_000.0:
        raise ValueError("ISA altitude must be between 0 and 20,000 m.")
    sea_level_temperature = 288.15
    sea_level_pressure = 101_325.0
    lapse_rate = 0.0065
    if altitude_m <= 11_000.0:
        temperature = sea_level_temperature - lapse_rate * altitude_m
        pressure = sea_level_pressure * (
            temperature / sea_level_temperature
        ) ** (
            STANDARD_GRAVITY_M_S2
            / (AIR_GAS_CONSTANT_J_KG_K * lapse_rate)
        )
        return pressure, temperature
    temperature_11 = sea_level_temperature - lapse_rate * 11_000.0
    pressure_11 = sea_level_pressure * (
        temperature_11 / sea_level_temperature
    ) ** (
        STANDARD_GRAVITY_M_S2
        / (AIR_GAS_CONSTANT_J_KG_K * lapse_rate)
    )
    pressure = pressure_11 * math.exp(
        -STANDARD_GRAVITY_M_S2
        * (altitude_m - 11_000.0)
        / (AIR_GAS_CONSTANT_J_KG_K * temperature_11)
    )
    return pressure, temperature_11


# ---------------------------------------------------------------------------
# Dimensional geometry
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GeometryPoint:
    section: str
    x_m: float
    radius_m: float
    area_ratio: float


@dataclass(frozen=True)
class GeometrySummary:
    throat_area_m2: float
    exit_area_m2: float
    inlet_area_m2: float
    throat_diameter_m: float
    exit_diameter_m: float
    inlet_diameter_m: float
    converging_length_m: float
    diverging_length_m: float
    total_length_m: float
    contour: str


def _radius_from_area(area_m2: float) -> float:
    return math.sqrt(area_m2 / math.pi)


def _hermite(
    start: float,
    end: float,
    start_slope_scaled: float,
    end_slope_scaled: float,
    fraction: float,
) -> float:
    f2 = fraction * fraction
    f3 = f2 * fraction
    return (
        (2.0 * f3 - 3.0 * f2 + 1.0) * start
        + (f3 - 2.0 * f2 + fraction) * start_slope_scaled
        + (-2.0 * f3 + 3.0 * f2) * end
        + (f3 - f2) * end_slope_scaled
    )


def build_geometry(
    *,
    throat_area_m2: float,
    exit_area_ratio: float,
    contour: str,
    inlet_area_ratio: float = 2.5,
    converging_half_angle_deg: float = 30.0,
    diverging_half_angle_deg: float = 12.0,
    bell_length_fraction: float = 0.80,
    bell_initial_angle_deg: float = 30.0,
    bell_exit_angle_deg: float = 8.0,
    point_count: int = 121,
) -> tuple[GeometrySummary, list[GeometryPoint]]:
    """Build an axisymmetric dimensional contour."""
    if contour == "convergent":
        exit_area_ratio = 1.0
    throat_radius = _radius_from_area(throat_area_m2)
    inlet_radius = throat_radius * math.sqrt(inlet_area_ratio)
    exit_radius = throat_radius * math.sqrt(exit_area_ratio)
    converging_angle = math.radians(converging_half_angle_deg)
    converging_length = (inlet_radius - throat_radius) / math.tan(converging_angle)

    if contour == "convergent" or exit_area_ratio <= 1.0 + 1.0e-10:
        diverging_length = 0.0
    elif contour == "bell":
        reference_length = (exit_radius - throat_radius) / math.tan(math.radians(15.0))
        diverging_length = bell_length_fraction * reference_length
    else:
        diverging_length = (exit_radius - throat_radius) / math.tan(
            math.radians(diverging_half_angle_deg)
        )

    converging_points = max(12, point_count // 3)
    diverging_points = max(2, point_count - converging_points + 1)
    points: list[GeometryPoint] = []
    for index in range(converging_points):
        fraction = index / (converging_points - 1)
        x_m = -converging_length * (1.0 - fraction)
        radius = inlet_radius + fraction * (throat_radius - inlet_radius)
        section = "throat" if index == converging_points - 1 else "converging"
        points.append(
            GeometryPoint(
                section=section,
                x_m=x_m,
                radius_m=radius,
                area_ratio=(radius / throat_radius) ** 2,
            )
        )

    if diverging_length > 0.0:
        previous_radius = throat_radius
        for index in range(1, diverging_points):
            fraction = index / (diverging_points - 1)
            x_m = diverging_length * fraction
            if contour == "conical":
                radius = throat_radius + fraction * (exit_radius - throat_radius)
            elif contour == "smooth":
                eased = 0.5 * (1.0 - math.cos(math.pi * fraction))
                radius = throat_radius + eased * (exit_radius - throat_radius)
            elif contour == "bell":
                radius = _hermite(
                    throat_radius,
                    exit_radius,
                    diverging_length * math.tan(math.radians(bell_initial_angle_deg)),
                    diverging_length * math.tan(math.radians(bell_exit_angle_deg)),
                    fraction,
                )
                if radius + 1.0e-12 < previous_radius:
                    raise ValueError(
                        "Bell angles and length create a non-monotonic contour."
                    )
            else:
                raise ValueError(f"Unknown contour '{contour}'.")
            previous_radius = radius
            points.append(
                GeometryPoint(
                    section="exit" if index == diverging_points - 1 else "diverging",
                    x_m=x_m,
                    radius_m=radius,
                    area_ratio=(radius / throat_radius) ** 2,
                )
            )

    summary = GeometrySummary(
        throat_area_m2=throat_area_m2,
        exit_area_m2=throat_area_m2 * exit_area_ratio,
        inlet_area_m2=throat_area_m2 * inlet_area_ratio,
        throat_diameter_m=2.0 * throat_radius,
        exit_diameter_m=2.0 * exit_radius,
        inlet_diameter_m=2.0 * inlet_radius,
        converging_length_m=converging_length,
        diverging_length_m=diverging_length,
        total_length_m=converging_length + diverging_length,
        contour=contour,
    )
    return summary, points


# ---------------------------------------------------------------------------
# Regime and station solution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Station:
    section: str
    x_m: float
    radius_m: float
    area_ratio: float
    mach: float
    static_pressure_pa: float
    static_temperature_k: float
    total_pressure_pa: float
    velocity_m_s: float


@dataclass
class Solution:
    pbp0: float
    regime: str
    choked: bool
    shock_at: float | None
    shock_x: float | None
    m_sup: float
    m_sub: float
    p_design: float
    p_sub_exit: float
    p_shock_exit: float
    throat_mach: float
    exit_mach: float
    exit_pratio: float
    actual_mass_flow_kg_s: float
    choked_capacity_kg_s: float
    geometry: GeometrySummary
    stations: list[Station] = field(default_factory=list)
    x: list[float] = field(default_factory=list)
    mach: list[float] = field(default_factory=list)
    pp0: list[float] = field(default_factory=list)


def _shock_exit_pressure_ratio(
    shock_area_ratio: float,
    exit_area_ratio: float,
    gamma: float,
) -> float:
    upstream_mach = mach_from_area(shock_area_ratio, True, gamma)
    downstream_total_ratio = shock_p0_ratio(upstream_mach, gamma)
    downstream_star_over_throat = 1.0 / downstream_total_ratio
    exit_over_downstream_star = exit_area_ratio / downstream_star_over_throat
    exit_mach = mach_from_area(exit_over_downstream_star, False, gamma)
    return downstream_total_ratio * p_ratio(exit_mach, gamma)


def _insert_shock_geometry(
    points: list[GeometryPoint],
    shock_area_ratio: float,
) -> tuple[list[GeometryPoint], float]:
    for left, right in zip(points[:-1], points[1:]):
        if right.x_m <= 0.0:
            continue
        if left.area_ratio <= shock_area_ratio <= right.area_ratio:
            span = right.area_ratio - left.area_ratio
            fraction = 0.0 if span == 0.0 else (
                shock_area_ratio - left.area_ratio
            ) / span
            x_m = left.x_m + fraction * (right.x_m - left.x_m)
            throat_radius = left.radius_m / math.sqrt(left.area_ratio)
            radius = throat_radius * math.sqrt(shock_area_ratio)
            shock_point = GeometryPoint("shock", x_m, radius, shock_area_ratio)
            filtered = [
                point for point in points if abs(point.x_m - x_m) > 1.0e-12
            ]
            filtered.append(shock_point)
            filtered.sort(key=lambda point: point.x_m)
            return filtered, x_m
    raise ValueError("Unable to place the normal shock on the contour.")


def solve(
    gamma: float,
    ar_exit: float,
    contour: str,
    p0: float,
    pb: float,
    *,
    gas_constant_j_kg_k: float = 287.0,
    total_temperature_k: float = 1000.0,
    throat_area_m2: float = 1.0,
    discharge_coefficient: float = 1.0,
    inlet_area_ratio: float = 2.5,
    converging_half_angle_deg: float = 30.0,
    diverging_half_angle_deg: float = 12.0,
    bell_length_fraction: float = 0.80,
    bell_initial_angle_deg: float = 30.0,
    bell_exit_angle_deg: float = 8.0,
    station_count: int = 121,
) -> Solution:
    """Solve one fixed-geometry nozzle at one back pressure."""
    if contour == "convergent":
        ar_exit = 1.0
    if p0 <= pb:
        raise ValueError("Nozzle total pressure must exceed ambient pressure.")
    pbp0 = pb / p0
    m_sup = mach_from_area(ar_exit, True, gamma)
    m_sub = mach_from_area(ar_exit, False, gamma)
    p_design = p_ratio(m_sup, gamma)
    p_sub_exit = p_ratio(m_sub, gamma)
    if ar_exit <= 1.0 + 1.0e-9:
        p_shock_exit = critical_pressure_ratio(gamma)
    else:
        p_shock_exit = (
            p_ratio(shock_downstream_mach(m_sup, gamma), gamma)
            * shock_p0_ratio(m_sup, gamma)
        )

    shock_at: float | None = None
    if pbp0 > p_sub_exit + 1.0e-9:
        regime = "unchoked_subsonic"
        choked = False
    elif ar_exit <= 1.0 + 1.0e-9:
        choked = True
        if abs(pbp0 - p_design) <= 1.0e-7:
            regime = "perfectly_expanded_sonic"
        else:
            regime = "underexpanded_sonic"
    elif pbp0 > p_shock_exit + 1.0e-9:
        regime = "normal_shock_inside"
        choked = True
        shock_at = _bisect(
            lambda ratio: _shock_exit_pressure_ratio(
                ratio, ar_exit, gamma
            ) - pbp0,
            1.0 + 1.0e-8,
            ar_exit,
            tolerance=1.0e-11,
        )
    elif pbp0 > p_design + 1.0e-7:
        regime = "overexpanded_external_adjustment"
        choked = True
    elif abs(pbp0 - p_design) <= 1.0e-7:
        regime = "perfectly_expanded"
        choked = True
    else:
        regime = "underexpanded"
        choked = True

    geometry, geometry_points = build_geometry(
        throat_area_m2=throat_area_m2,
        exit_area_ratio=ar_exit,
        contour=contour,
        inlet_area_ratio=inlet_area_ratio,
        converging_half_angle_deg=converging_half_angle_deg,
        diverging_half_angle_deg=diverging_half_angle_deg,
        bell_length_fraction=bell_length_fraction,
        bell_initial_angle_deg=bell_initial_angle_deg,
        bell_exit_angle_deg=bell_exit_angle_deg,
        point_count=station_count,
    )

    shock_x: float | None = None
    if shock_at is not None:
        geometry_points, shock_x = _insert_shock_geometry(
            geometry_points, shock_at
        )

    if choked:
        upstream_star_over_throat = 1.0
    else:
        unchoked_exit_mach = mach_from_pressure_ratio(pbp0, gamma)
        upstream_star_over_throat = ar_exit / area_ratio(
            unchoked_exit_mach, gamma
        )

    downstream_total_ratio = 1.0
    downstream_star_over_throat = 1.0
    if shock_at is not None:
        shock_upstream_mach = mach_from_area(shock_at, True, gamma)
        downstream_total_ratio = shock_p0_ratio(shock_upstream_mach, gamma)
        downstream_star_over_throat = 1.0 / downstream_total_ratio

    stations: list[Station] = []

    def append_station(
        point: GeometryPoint,
        *,
        mach: float,
        total_pressure_ratio: float,
        section: str | None = None,
    ) -> None:
        static_temperature = total_temperature_k * t_ratio(mach, gamma)
        total_pressure = p0 * total_pressure_ratio
        static_pressure = total_pressure * p_ratio(mach, gamma)
        velocity = mach * speed_of_sound(
            static_temperature, gamma, gas_constant_j_kg_k
        )
        stations.append(
            Station(
                section=section or point.section,
                x_m=point.x_m,
                radius_m=point.radius_m,
                area_ratio=point.area_ratio,
                mach=mach,
                static_pressure_pa=static_pressure,
                static_temperature_k=static_temperature,
                total_pressure_pa=total_pressure,
                velocity_m_s=velocity,
            )
        )

    for point in geometry_points:
        if point.section == "shock":
            upstream_mach = mach_from_area(point.area_ratio, True, gamma)
            append_station(
                point,
                mach=upstream_mach,
                total_pressure_ratio=1.0,
                section="shock_upstream",
            )
            append_station(
                point,
                mach=shock_downstream_mach(upstream_mach, gamma),
                total_pressure_ratio=downstream_total_ratio,
                section="shock_downstream",
            )
            continue

        if not choked:
            local_over_star = point.area_ratio / upstream_star_over_throat
            local_mach = mach_from_area(local_over_star, False, gamma)
            append_station(point, mach=local_mach, total_pressure_ratio=1.0)
        elif point.x_m <= 0.0:
            local_mach = mach_from_area(point.area_ratio, False, gamma)
            append_station(point, mach=local_mach, total_pressure_ratio=1.0)
        elif shock_at is not None and point.area_ratio > shock_at:
            local_over_star = point.area_ratio / downstream_star_over_throat
            local_mach = mach_from_area(local_over_star, False, gamma)
            append_station(
                point,
                mach=local_mach,
                total_pressure_ratio=downstream_total_ratio,
            )
        else:
            local_mach = mach_from_area(point.area_ratio, True, gamma)
            append_station(point, mach=local_mach, total_pressure_ratio=1.0)

    throat_station = min(stations, key=lambda station: abs(station.x_m))
    exit_station = stations[-1]
    choked_capacity = choked_mass_flux(
        total_pressure_pa=p0,
        total_temperature_k=total_temperature_k,
        gamma=gamma,
        gas_constant_j_kg_k=gas_constant_j_kg_k,
        discharge_coefficient=discharge_coefficient,
    ) * throat_area_m2
    if choked:
        actual_mass_flow = choked_capacity
    else:
        actual_mass_flow = mass_flow_rate(
            area_m2=geometry.exit_area_m2,
            mach=exit_station.mach,
            total_pressure_pa=p0,
            total_temperature_k=total_temperature_k,
            gamma=gamma,
            gas_constant_j_kg_k=gas_constant_j_kg_k,
            discharge_coefficient=discharge_coefficient,
        )

    return Solution(
        pbp0=pbp0,
        regime=regime,
        choked=choked,
        shock_at=shock_at,
        shock_x=shock_x,
        m_sup=m_sup,
        m_sub=m_sub,
        p_design=p_design,
        p_sub_exit=p_sub_exit,
        p_shock_exit=p_shock_exit,
        throat_mach=throat_station.mach,
        exit_mach=exit_station.mach,
        exit_pratio=exit_station.static_pressure_pa / p0,
        actual_mass_flow_kg_s=actual_mass_flow,
        choked_capacity_kg_s=choked_capacity,
        geometry=geometry,
        stations=stations,
        x=[station.x_m for station in stations],
        mach=[station.mach for station in stations],
        pp0=[station.static_pressure_pa / p0 for station in stations],
    )


def matched_area_ratio(
    gamma: float,
    ambient_over_total: float,
) -> tuple[float, float] | None:
    """Return supersonic Ae/At and exit Mach for matched pressure."""
    if ambient_over_total >= critical_pressure_ratio(gamma):
        return None
    exit_mach = mach_from_pressure_ratio(ambient_over_total, gamma)
    return area_ratio(exit_mach, gamma), exit_mach


# ---------------------------------------------------------------------------
# Performance
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Performance:
    ideal_exit_velocity_m_s: float
    actual_exit_velocity_m_s: float
    exit_temperature_k: float
    exit_pressure_pa: float
    exit_area_m2: float
    momentum_thrust_n: float
    pressure_thrust_n: float
    gross_nozzle_thrust_n: float
    inlet_ram_drag_n: float | None
    net_stream_thrust_n: float | None
    flight_velocity_m_s: float
    thrust_coefficient: float
    specific_thrust_n_s_kg: float

    @property
    def Ve(self) -> float:
        return self.actual_exit_velocity_m_s

    @property
    def Te(self) -> float:
        return self.exit_temperature_k

    @property
    def pe(self) -> float:
        return self.exit_pressure_pa

    @property
    def Ae(self) -> float:
        return self.exit_area_m2

    @property
    def gross(self) -> float:
        return self.gross_nozzle_thrust_n

    @property
    def ram(self) -> float | None:
        return self.inlet_ram_drag_n

    @property
    def net(self) -> float | None:
        return self.net_stream_thrust_n

    @property
    def pressure_term(self) -> float:
        return self.pressure_thrust_n

    @property
    def V0(self) -> float:
        return self.flight_velocity_m_s


Thrust = Performance


def thrust(
    solution: Solution,
    *,
    gamma: float,
    gas_constant_j_kg_k: float,
    total_temperature_k: float,
    ambient_pressure_pa: float,
    ambient_temperature_k: float,
    flight_mach: float,
    nozzle_efficiency: float = 1.0,
    inlet_air_mass_flow_kg_s: float | None = None,
) -> Performance:
    """Calculate gross nozzle thrust and optional engine stream thrust."""
    exit_station = solution.stations[-1]
    ideal_velocity = exit_station.velocity_m_s
    actual_velocity = math.sqrt(nozzle_efficiency) * ideal_velocity
    momentum = solution.actual_mass_flow_kg_s * actual_velocity
    pressure = (
        exit_station.static_pressure_pa - ambient_pressure_pa
    ) * solution.geometry.exit_area_m2
    gross = momentum + pressure
    flight_velocity = flight_mach * speed_of_sound(
        ambient_temperature_k,
        AIR_GAMMA,
        AIR_GAS_CONSTANT_J_KG_K,
    )
    if inlet_air_mass_flow_kg_s is None:
        ram_drag = None
        net_stream = None
    else:
        ram_drag = inlet_air_mass_flow_kg_s * flight_velocity
        net_stream = gross - ram_drag
    inlet_total_pressure = solution.stations[0].total_pressure_pa
    coefficient = gross / (
        inlet_total_pressure * solution.geometry.throat_area_m2
    )
    specific = gross / max(solution.actual_mass_flow_kg_s, 1.0e-30)
    return Performance(
        ideal_exit_velocity_m_s=ideal_velocity,
        actual_exit_velocity_m_s=actual_velocity,
        exit_temperature_k=exit_station.static_temperature_k,
        exit_pressure_pa=exit_station.static_pressure_pa,
        exit_area_m2=solution.geometry.exit_area_m2,
        momentum_thrust_n=momentum,
        pressure_thrust_n=pressure,
        gross_nozzle_thrust_n=gross,
        inlet_ram_drag_n=ram_drag,
        net_stream_thrust_n=net_stream,
        flight_velocity_m_s=flight_velocity,
        thrust_coefficient=coefficient,
        specific_thrust_n_s_kg=specific,
    )


def alerts(
    solution: Solution,
    performance: Performance,
    separation_limit: float,
    ambient_pressure_pa: float,
) -> list[tuple[str, str]]:
    messages: list[tuple[str, str]] = []
    if not solution.choked:
        messages.append(
            (
                "WARN",
                "The nozzle is unchoked; the design choked mass flow is not "
                "passing at this back pressure.",
            )
        )
    if solution.regime == "normal_shock_inside":
        messages.append(
            (
                "WARN",
                "A normal shock is captured inside the diverging section; exit "
                "flow is subsonic and total pressure is lost.",
            )
        )
    pe_over_pa = performance.exit_pressure_pa / ambient_pressure_pa
    if (
        solution.regime in {
            "overexpanded_external_adjustment",
            "normal_shock_inside",
        }
        and pe_over_pa < separation_limit
    ):
        messages.append(
            (
                "WARN",
                f"Exit pressure is {pe_over_pa:.3f} times ambient, below the "
                f"entered {separation_limit:.3f} separation-screening limit.",
            )
        )
    if performance.net_stream_thrust_n is None:
        messages.append(
            (
                "INFO",
                "Net engine stream thrust is omitted because inlet-air mass "
                "flow was not supplied.",
            )
        )
    elif performance.net_stream_thrust_n <= 0.0:
        messages.append(
            (
                "DANGER",
                "The supplied inlet-air ram drag exceeds gross nozzle thrust.",
            )
        )
    return messages


# ---------------------------------------------------------------------------
# Version-2 schema and version-1 migration
# ---------------------------------------------------------------------------


CASE_DEFAULTS: dict[str, Any] = {
    "name": None,
    "flow_sizing_mode": "size_throat_from_mass_flow",
    "exhaust_mass_flow_kg_s": 0.52,
    "throat_area_m2": 0.0014,
    "discharge_coefficient": 0.98,
    "gamma": 1.33,
    "gas_constant_j_kg_k": 287.0,
    "total_pressure_pa": 220_000.0,
    "total_temperature_k": 1000.0,
    "nozzle_efficiency": 0.95,
    "exit_mode": "manual_area_ratio",
    "exit_area_ratio": 1.80,
    "contour": "conical",
    "inlet_area_ratio": 2.5,
    "converging_half_angle_deg": 30.0,
    "diverging_half_angle_deg": 12.0,
    "bell_length_fraction": 0.80,
    "bell_initial_angle_deg": 30.0,
    "bell_exit_angle_deg": 8.0,
    "atmosphere_mode": "isa",
    "altitude_m": 6000.0,
    "ambient_pressure_pa": 47_181.0,
    "ambient_temperature_k": 249.15,
    "flight_mach": 1.10,
    "inlet_air_mass_flow_kg_s": None,
    "separation_pressure_ratio_limit": 0.40,
    "station_count": 121,
}
_VALID_KEYS = set(CASE_DEFAULTS)


def _finite(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be numeric.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite.")
    return number


def validate_case(case: dict[str, Any]) -> None:
    """Reject inputs outside the model domain."""
    if not str(case.get("name") or "").strip():
        raise ValueError("Case name cannot be blank.")
    if case["flow_sizing_mode"] not in FLOW_SIZING_MODES:
        raise ValueError(f"flow_sizing_mode must be one of {FLOW_SIZING_MODES}.")
    if case["exit_mode"] not in EXIT_MODES:
        raise ValueError(f"exit_mode must be one of {EXIT_MODES}.")
    if case["contour"] not in CONTOURS:
        raise ValueError(f"contour must be one of {CONTOURS}.")
    if case["atmosphere_mode"] not in ATMOSPHERE_MODES:
        raise ValueError(f"atmosphere_mode must be one of {ATMOSPHERE_MODES}.")
    positive = (
        "exhaust_mass_flow_kg_s", "throat_area_m2", "discharge_coefficient",
        "gamma", "gas_constant_j_kg_k", "total_pressure_pa",
        "total_temperature_k", "nozzle_efficiency", "exit_area_ratio",
        "inlet_area_ratio", "converging_half_angle_deg",
        "diverging_half_angle_deg", "bell_length_fraction",
        "bell_initial_angle_deg", "bell_exit_angle_deg",
        "ambient_pressure_pa", "ambient_temperature_k",
        "separation_pressure_ratio_limit",
    )
    for key in positive:
        if _finite(case[key], key) <= 0.0:
            raise ValueError(f"{key} must be positive.")
    if float(case["gamma"]) <= 1.0:
        raise ValueError("gamma must exceed 1.")
    if float(case["exit_area_ratio"]) < 1.0:
        raise ValueError("exit_area_ratio cannot be below 1.")
    if float(case["inlet_area_ratio"]) <= 1.0:
        raise ValueError("inlet_area_ratio must exceed 1.")
    for key in ("discharge_coefficient", "nozzle_efficiency", "bell_length_fraction"):
        if float(case[key]) > 1.0:
            raise ValueError(f"{key} cannot exceed 1.")
    if float(case["separation_pressure_ratio_limit"]) > 1.0:
        raise ValueError("separation_pressure_ratio_limit cannot exceed 1.")
    altitude = _finite(case["altitude_m"], "altitude_m")
    if not 0.0 <= altitude <= 20_000.0:
        raise ValueError("altitude_m must be between 0 and 20,000.")
    if _finite(case["flight_mach"], "flight_mach") < 0.0:
        raise ValueError("flight_mach cannot be negative.")
    station_count = _finite(case["station_count"], "station_count")
    if not station_count.is_integer() or not 31 <= station_count <= 2001:
        raise ValueError("station_count must be an integer from 31 through 2001.")
    inlet_flow = case.get("inlet_air_mass_flow_kg_s")
    if inlet_flow is not None and _finite(
        inlet_flow, "inlet_air_mass_flow_kg_s"
    ) <= 0.0:
        raise ValueError("inlet_air_mass_flow_kg_s must be positive or blank.")


def _normalize_v2_case(item: dict[str, Any], index: int) -> dict[str, Any]:
    unknown = set(item) - _VALID_KEYS
    if unknown:
        raise ValueError(f"Case {index}: unknown key(s) {sorted(unknown)}.")
    case = dict(CASE_DEFAULTS)
    case.update(item)
    if case["name"] is None:
        case["name"] = f"case_{index + 1}"
    validate_case(case)
    return case


def _migrate_v1_case(
    item: dict[str, Any],
    index: int,
) -> tuple[dict[str, Any], list[str]]:
    allowed = {
        "name", "gamma", "R", "at", "ae_at", "contour", "altitude",
        "flight_mach", "p0", "t0", "mdot", "optimize", "optimize_for",
        "sep_limit",
    }
    unknown = set(item) - allowed
    if unknown:
        raise ValueError(f"Legacy case {index}: unknown key(s) {sorted(unknown)}.")
    case = dict(CASE_DEFAULTS)
    case.update(
        {
            "name": item.get("name") or f"case_{index + 1}",
            "gamma": item.get("gamma", CASE_DEFAULTS["gamma"]),
            "gas_constant_j_kg_k": item.get("R", CASE_DEFAULTS["gas_constant_j_kg_k"]),
            "throat_area_m2": item.get("at", CASE_DEFAULTS["throat_area_m2"]),
            "exit_area_ratio": item.get("ae_at", CASE_DEFAULTS["exit_area_ratio"]),
            "contour": item.get("contour", CASE_DEFAULTS["contour"]),
            "altitude_m": item.get("altitude", CASE_DEFAULTS["altitude_m"]),
            "flight_mach": item.get("flight_mach", CASE_DEFAULTS["flight_mach"]),
            "total_pressure_pa": item.get("p0", CASE_DEFAULTS["total_pressure_pa"]),
            "total_temperature_k": item.get("t0", CASE_DEFAULTS["total_temperature_k"]),
            "exhaust_mass_flow_kg_s": item.get(
                "mdot", CASE_DEFAULTS["exhaust_mass_flow_kg_s"]
            ),
            "separation_pressure_ratio_limit": item.get(
                "sep_limit", CASE_DEFAULTS["separation_pressure_ratio_limit"]
            ),
            "flow_sizing_mode": "size_throat_from_mass_flow",
        }
    )
    optimizer = item.get("optimize_for")
    if optimizer is None and item.get("optimize"):
        optimizer = "matched"
    notes = [
        f"{case['name']}: v1 throat area and mass flow were independent. "
        "V2 treats mass flow as authoritative and re-sizes the throat."
    ]
    if optimizer is not None:
        case["exit_mode"] = "matched_pressure"
        notes.append(
            f"{case['name']}: legacy optimizer '{optimizer}' became "
            "matched_pressure because the old overexpanded maximum depended "
            "on inconsistent mass flow and throat area."
        )
    else:
        case["exit_mode"] = "manual_area_ratio"
    validate_case(case)
    return case, notes


def _case_items(raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, dict) and "cases" in raw:
        items = raw["cases"]
    elif isinstance(raw, dict):
        items = [raw]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("Config must be a mapping, list, or cases mapping.")
    if not isinstance(items, list) or not items:
        raise ValueError("At least one case is required.")
    if not all(isinstance(item, dict) for item in items):
        raise ValueError("Every case must be a mapping.")
    return items


def parse_cases(
    raw: Any,
    *,
    schema_version: int = SCHEMA_VERSION,
    return_notes: bool = False,
) -> list[dict[str, Any]] | tuple[list[dict[str, Any]], list[str]]:
    items = _case_items(raw)
    cases: list[dict[str, Any]] = []
    notes: list[str] = []
    for index, item in enumerate(items):
        if schema_version == 1:
            case, case_notes = _migrate_v1_case(item, index)
            cases.append(case)
            notes.extend(case_notes)
        elif schema_version == SCHEMA_VERSION:
            cases.append(_normalize_v2_case(item, index))
        else:
            raise ValueError(f"Unsupported nozzle schema_version {schema_version}.")
    if return_notes:
        return cases, notes
    return cases


def load_config(path: Path) -> dict[str, Any]:
    data = load_tool_config(path, "nozzle")
    if not isinstance(data, dict):
        raise ValueError("Configuration root must be a mapping.")
    schema_version = int(data.get("schema_version", 1))
    outputs = data.get("outputs") or {}
    if not isinstance(outputs, dict):
        raise ValueError("outputs must be a mapping.")
    unknown_outputs = set(outputs) - {"directory", "write_plots"}
    if unknown_outputs:
        raise ValueError(f"Unknown outputs key(s): {sorted(unknown_outputs)}")
    normalized_outputs = {
        "directory": str(outputs.get("directory", "results/nozzle")),
        "write_plots": bool(outputs.get("write_plots", True)),
    }
    cases, notes = parse_cases(
        {"cases": data.get("cases")},
        schema_version=schema_version,
        return_notes=True,
    )
    normalized = {
        "schema_version": SCHEMA_VERSION,
        "outputs": normalized_outputs,
        "cases": cases,
        "migration_notes": notes,
    }
    if "aircraft_profile" in data:
        normalized["aircraft_profile"] = data["aircraft_profile"]
    return normalized


def load_cases(path: str) -> list[dict[str, Any]]:
    return load_config(Path(path))["cases"]


def _default_config_path() -> Path:
    return CONFIG_ROOT / "nozzle_baseline.yaml"


def resolve_output_directory(config: dict[str, Any], config_path: Path) -> Path:
    return resolve_output_path(config["outputs"]["directory"], config_path)


def _ambient(case: dict[str, Any]) -> tuple[float, float]:
    if case["atmosphere_mode"] == "isa":
        return isa(float(case["altitude_m"]))
    return (
        float(case["ambient_pressure_pa"]),
        float(case["ambient_temperature_k"]),
    )


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    ambient_pressure, ambient_temperature = _ambient(case)
    p0 = float(case["total_pressure_pa"])
    if p0 <= ambient_pressure:
        raise ValueError(
            f"Case '{case['name']}': total pressure must exceed ambient pressure."
        )
    gamma = float(case["gamma"])
    gas_constant = float(case["gas_constant_j_kg_k"])
    total_temperature = float(case["total_temperature_k"])
    discharge = float(case["discharge_coefficient"])
    if case["flow_sizing_mode"] == "size_throat_from_mass_flow":
        throat_area = throat_area_for_mass_flow(
            mass_flow_kg_s=float(case["exhaust_mass_flow_kg_s"]),
            total_pressure_pa=p0,
            total_temperature_k=total_temperature,
            gamma=gamma,
            gas_constant_j_kg_k=gas_constant,
            discharge_coefficient=discharge,
        )
    else:
        throat_area = float(case["throat_area_m2"])

    matched = matched_area_ratio(gamma, ambient_pressure / p0)
    if case["contour"] == "convergent":
        exit_area_ratio = 1.0
    elif case["exit_mode"] == "matched_pressure":
        if matched is None:
            raise ValueError(
                f"Case '{case['name']}': pressure ratio cannot support a "
                "supersonic matched exit."
            )
        exit_area_ratio = matched[0]
    else:
        exit_area_ratio = float(case["exit_area_ratio"])

    solution = solve(
        gamma,
        exit_area_ratio,
        str(case["contour"]),
        p0,
        ambient_pressure,
        gas_constant_j_kg_k=gas_constant,
        total_temperature_k=total_temperature,
        throat_area_m2=throat_area,
        discharge_coefficient=discharge,
        inlet_area_ratio=float(case["inlet_area_ratio"]),
        converging_half_angle_deg=float(case["converging_half_angle_deg"]),
        diverging_half_angle_deg=float(case["diverging_half_angle_deg"]),
        bell_length_fraction=float(case["bell_length_fraction"]),
        bell_initial_angle_deg=float(case["bell_initial_angle_deg"]),
        bell_exit_angle_deg=float(case["bell_exit_angle_deg"]),
        station_count=int(case["station_count"]),
    )
    performance = thrust(
        solution,
        gamma=gamma,
        gas_constant_j_kg_k=gas_constant,
        total_temperature_k=total_temperature,
        ambient_pressure_pa=ambient_pressure,
        ambient_temperature_k=ambient_temperature,
        flight_mach=float(case["flight_mach"]),
        nozzle_efficiency=float(case["nozzle_efficiency"]),
        inlet_air_mass_flow_kg_s=(
            None
            if case.get("inlet_air_mass_flow_kg_s") is None
            else float(case["inlet_air_mass_flow_kg_s"])
        ),
    )
    case_alerts = alerts(
        solution,
        performance,
        float(case["separation_pressure_ratio_limit"]),
        ambient_pressure,
    )
    return {
        "case": dict(case),
        "ambient_pressure_pa": ambient_pressure,
        "ambient_temperature_k": ambient_temperature,
        "matched": matched,
        "exit_area_ratio": exit_area_ratio,
        "sol": solution,
        "performance": performance,
        "thr": performance,
        "alerts": case_alerts,
    }


# ---------------------------------------------------------------------------
# Reports and outputs
# ---------------------------------------------------------------------------


def _format_optional(value: float | None) -> str:
    return "not calculated" if value is None else f"{value:,.3f}"


def format_case(result: dict[str, Any]) -> str:
    case = result["case"]
    solution: Solution = result["sol"]
    performance: Performance = result["performance"]
    geometry = solution.geometry
    pe_over_pa = performance.exit_pressure_pa / result["ambient_pressure_pa"]
    line = "=" * 78
    output = [
        line,
        f"CD NOZZLE DESIGN — {case['name']}",
        line,
        f"Model: quasi-1D ideal-gas flow; schema v{SCHEMA_VERSION}",
        f"Atmosphere: {case['atmosphere_mode']} | altitude {case['altitude_m']:,.0f} m | "
        f"pamb {result['ambient_pressure_pa']:,.1f} Pa | "
        f"Tamb {result['ambient_temperature_k']:.2f} K",
        f"Stagnation state: p0 {case['total_pressure_pa']:,.1f} Pa | "
        f"T0 {case['total_temperature_k']:,.2f} K | gamma {case['gamma']:.4f} | "
        f"R {case['gas_constant_j_kg_k']:.3f} J/(kg K)",
        f"Flow sizing: {case['flow_sizing_mode']} | Cd {case['discharge_coefficient']:.4f}",
        f"Exit sizing: {case['exit_mode']} | contour {case['contour']}",
        "-" * 78,
        f"Regime                         {solution.regime}",
        f"Choked                          {'yes' if solution.choked else 'no'}",
        f"Throat Mach                     {solution.throat_mach:12.5f}",
        f"Exit Mach                       {solution.exit_mach:12.5f}",
        f"Actual mass flow                {solution.actual_mass_flow_kg_s:12.5f} kg/s",
        f"Choked throat capacity          {solution.choked_capacity_kg_s:12.5f} kg/s",
        f"Throat area                     {geometry.throat_area_m2:12.7f} m^2",
        f"Throat diameter                 {geometry.throat_diameter_m * 1000:12.3f} mm",
        f"Exit area ratio Ae/At           {result['exit_area_ratio']:12.5f}",
        f"Exit diameter                   {geometry.exit_diameter_m * 1000:12.3f} mm",
        f"Converging length               {geometry.converging_length_m * 1000:12.3f} mm",
        f"Diverging length                {geometry.diverging_length_m * 1000:12.3f} mm",
        f"Total internal length           {geometry.total_length_m * 1000:12.3f} mm",
    ]
    if solution.shock_at is not None:
        output.extend(
            [
                f"Normal shock A/At               {solution.shock_at:12.5f}",
                f"Normal shock x                  {solution.shock_x * 1000:12.3f} mm",
            ]
        )
    output.extend(
        [
            "-" * 78,
            f"Exit pressure                   {performance.exit_pressure_pa:12.2f} Pa",
            f"Exit pressure / ambient         {pe_over_pa:12.5f}",
            f"Exit temperature                {performance.exit_temperature_k:12.3f} K",
            f"Ideal exit velocity             {performance.ideal_exit_velocity_m_s:12.3f} m/s",
            f"Efficiency-adjusted velocity    {performance.actual_exit_velocity_m_s:12.3f} m/s",
            f"Momentum thrust                 {performance.momentum_thrust_n:12.3f} N",
            f"Pressure thrust                 {performance.pressure_thrust_n:12.3f} N",
            f"Gross nozzle thrust             {performance.gross_nozzle_thrust_n:12.3f} N",
            f"Inlet ram drag                  {_format_optional(performance.inlet_ram_drag_n)} N",
            f"Net engine stream thrust        {_format_optional(performance.net_stream_thrust_n)} N",
            f"Flight velocity                 {performance.flight_velocity_m_s:12.3f} m/s",
            f"Gross thrust coefficient        {performance.thrust_coefficient:12.5f}",
            f"Gross specific thrust           {performance.specific_thrust_n_s_kg:12.3f} N/(kg/s)",
            "-" * 78,
        ]
    )
    output.extend(
        (f"[{level}] {message}" for level, message in result["alerts"])
        if result["alerts"]
        else ("No screening alerts.",)
    )
    output.extend(
        [
            line,
            "Gross nozzle thrust is a nozzle-plane result. Net engine stream thrust is",
            "reported only when inlet-air mass flow is supplied. Neither value includes",
            "airframe drag, installation loss, inlet spillage, or boattail drag.",
            line,
        ]
    )
    return "\n".join(output)


def format_comparison_table(results: Iterable[dict[str, Any]]) -> str:
    columns = [
        ("case", 18, lambda r: r["case"]["name"][:18]),
        ("regime", 20, lambda r: r["sol"].regime[:20]),
        ("Ae/At", 7, lambda r: f"{r['exit_area_ratio']:.3f}"),
        ("Dt mm", 8, lambda r: f"{r['sol'].geometry.throat_diameter_m * 1000:.2f}"),
        ("mdot", 8, lambda r: f"{r['sol'].actual_mass_flow_kg_s:.3f}"),
        ("Me", 7, lambda r: f"{r['sol'].exit_mach:.3f}"),
        ("pe/pa", 8, lambda r: (
            f"{r['performance'].exit_pressure_pa / r['ambient_pressure_pa']:.3f}"
        )),
        ("Fg N", 10, lambda r: f"{r['performance'].gross_nozzle_thrust_n:.2f}"),
        ("Fnet N", 10, lambda r: (
            "n/a" if r["performance"].net_stream_thrust_n is None
            else f"{r['performance'].net_stream_thrust_n:.2f}"
        )),
    ]
    header = "  ".join(name.ljust(width) for name, width, _ in columns)
    rows = [header, "-" * len(header)]
    for result in results:
        rows.append(
            "  ".join(
                str(formatter(result)).ljust(width)
                for _, width, formatter in columns
            )
        )
    return "\n".join(rows)


def build_full_report(
    results: list[dict[str, Any]],
    migration_notes: list[str] | None = None,
) -> str:
    sections = [
        "TOOL 6 — CD NOZZLE DESIGN\n"
        "QUASI-1D COMPRESSIBLE-FLOW SCREEN\n"
        "Mass flow and throat area are linked by the choked-flow equation."
    ]
    if migration_notes:
        sections.append(
            "CONFIGURATION MIGRATION NOTES\n- " + "\n- ".join(migration_notes)
        )
    sections.extend(format_case(result) for result in results)
    if len(results) > 1:
        sections.append("CASE COMPARISON\n" + format_comparison_table(results))
    sections.append(
        "MODEL BOUNDARY\n"
        "Calorically perfect ideal gas; steady adiabatic quasi-1D flow; "
        "axisymmetric geometry; a discrete normal shock when required. No "
        "boundary layer, heat transfer, chemical equilibrium, engine cycle, "
        "plume, side-load, or installed-airframe interaction solution. The "
        "separation limit is an alert threshold, not a separation model."
    )
    return "\n\n".join(sections)


def _summary_row(result: dict[str, Any]) -> dict[str, Any]:
    solution: Solution = result["sol"]
    performance: Performance = result["performance"]
    return {
        "case": result["case"]["name"],
        "regime": solution.regime,
        "choked": solution.choked,
        "altitude_m": result["case"]["altitude_m"],
        "ambient_pressure_pa": result["ambient_pressure_pa"],
        "total_pressure_pa": result["case"]["total_pressure_pa"],
        "pb_p0": solution.pbp0,
        "throat_area_m2": solution.geometry.throat_area_m2,
        "throat_diameter_mm": solution.geometry.throat_diameter_m * 1000.0,
        "exit_area_ratio": result["exit_area_ratio"],
        "exit_diameter_mm": solution.geometry.exit_diameter_m * 1000.0,
        "converging_length_mm": solution.geometry.converging_length_m * 1000.0,
        "diverging_length_mm": solution.geometry.diverging_length_m * 1000.0,
        "actual_mass_flow_kg_s": solution.actual_mass_flow_kg_s,
        "throat_mach": solution.throat_mach,
        "exit_mach": solution.exit_mach,
        "exit_pressure_pa": performance.exit_pressure_pa,
        "exit_pressure_over_ambient": (
            performance.exit_pressure_pa / result["ambient_pressure_pa"]
        ),
        "actual_exit_velocity_m_s": performance.actual_exit_velocity_m_s,
        "gross_nozzle_thrust_n": performance.gross_nozzle_thrust_n,
        "inlet_ram_drag_n": performance.inlet_ram_drag_n,
        "net_stream_thrust_n": performance.net_stream_thrust_n,
        "shock_area_ratio": solution.shock_at,
        "shock_x_mm": None if solution.shock_x is None else solution.shock_x * 1000.0,
    }


def write_summary_csv(results: list[dict[str, Any]], path: Path) -> Path:
    rows = [_summary_row(result) for result in results]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return path


def write_station_csv(results: list[dict[str, Any]], path: Path) -> Path:
    fields = [
        "case", "section", "x_m", "radius_m", "area_ratio", "mach",
        "static_pressure_pa", "static_temperature_k", "total_pressure_pa",
        "velocity_m_s",
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for result in results:
            for station in result["sol"].stations:
                row = {"case": result["case"]["name"], **asdict(station)}
                writer.writerow(row)
    return path


def write_results_json(
    config: dict[str, Any],
    results: list[dict[str, Any]],
    path: Path,
) -> Path:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "model": "quasi_1d_cd_nozzle",
        "migration_notes": config.get("migration_notes", []),
        "cases": [
            {
                "inputs": result["case"],
                "ambient_pressure_pa": result["ambient_pressure_pa"],
                "ambient_temperature_k": result["ambient_temperature_k"],
                "summary": _summary_row(result),
                "geometry": asdict(result["sol"].geometry),
                "performance": asdict(result["performance"]),
                "alerts": result["alerts"],
                "stations": [asdict(station) for station in result["sol"].stations],
            }
            for result in results
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def make_plot(result: dict[str, Any], path: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    solution: Solution = result["sol"]
    stations = solution.stations
    x_mm = [station.x_m * 1000.0 for station in stations]
    radius_mm = [station.radius_m * 1000.0 for station in stations]
    mach = [station.mach for station in stations]
    pressure_kpa = [station.static_pressure_pa / 1000.0 for station in stations]
    temperature = [station.static_temperature_k for station in stations]

    figure, axes = plt.subplots(2, 2, figsize=(10, 7), sharex=False)
    contour_axis, mach_axis, pressure_axis, temperature_axis = axes.flat
    contour_axis.plot(x_mm, radius_mm, color="#315f9b")
    contour_axis.plot(x_mm, [-radius for radius in radius_mm], color="#315f9b")
    contour_axis.fill_between(
        x_mm, radius_mm, [-radius for radius in radius_mm],
        color="#dce8f5", alpha=0.8,
    )
    contour_axis.set_ylabel("radius [mm]")
    contour_axis.set_title("Dimensional contour")
    contour_axis.set_aspect("equal", adjustable="datalim")
    mach_axis.plot(x_mm, mach, color="#1f8f5f", linewidth=2)
    mach_axis.axhline(1.0, color="#777777", linestyle="--", linewidth=0.8)
    mach_axis.set_ylabel("Mach")
    mach_axis.set_title(f"Flow: {solution.regime}")
    pressure_axis.plot(x_mm, pressure_kpa, color="#a14d36", linewidth=2)
    pressure_axis.axhline(
        result["ambient_pressure_pa"] / 1000.0,
        color="#777777", linestyle="--", linewidth=0.8, label="ambient",
    )
    pressure_axis.set_ylabel("static pressure [kPa]")
    pressure_axis.set_xlabel("axial position [mm]")
    pressure_axis.legend(loc="best")
    temperature_axis.plot(x_mm, temperature, color="#7a4da1", linewidth=2)
    temperature_axis.set_ylabel("static temperature [K]")
    temperature_axis.set_xlabel("axial position [mm]")
    if solution.shock_x is not None:
        for axis in axes.flat:
            axis.axvline(
                solution.shock_x * 1000.0,
                color="#d68b20",
                linewidth=1.1,
            )
    for axis in axes.flat:
        axis.grid(alpha=0.2)
    figure.suptitle(f"Tool 6 — {result['case']['name']}")
    figure.tight_layout()
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, dpi=150)
    plt.close(figure)
    return path


def write_outputs(
    config: dict[str, Any],
    results: list[dict[str, Any]],
    output_directory: Path,
    *,
    write_plots: bool | None = None,
) -> dict[str, Any]:
    output_directory.mkdir(parents=True, exist_ok=True)
    report = build_full_report(results, config.get("migration_notes"))
    report_path = output_directory / "cd_nozzle_report.txt"
    report_path.write_text(report + "\n", encoding="utf-8")
    summary_path = write_summary_csv(
        results, output_directory / "cd_nozzle_summary.csv"
    )
    stations_path = write_station_csv(
        results, output_directory / "cd_nozzle_stations.csv"
    )
    json_path = write_results_json(
        config, results, output_directory / "cd_nozzle_results.json"
    )
    plot_enabled = (
        bool(config["outputs"].get("write_plots", True))
        if write_plots is None
        else write_plots
    )
    plot_paths: list[Path] = []
    if plot_enabled:
        for result in results:
            safe_name = "".join(
                character if character.isalnum() or character in "-_" else "_"
                for character in str(result["case"]["name"])
            )
            plot_paths.append(
                make_plot(result, output_directory / f"cd_nozzle_{safe_name}.png")
            )
    return {
        "report": report_path,
        "summary": summary_path,
        "stations": stations_path,
        "json": json_path,
        "plots": plot_paths,
        "report_text": report,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Tool 6: mass-flow-consistent quasi-1D CD nozzle design."
    )
    parser.add_argument("--config", type=Path, default=_default_config_path())
    parser.add_argument("--no-plots", action="store_true")
    return parser


def main() -> int:
    arguments = build_parser().parse_args()
    config_path = arguments.config.resolve()
    config = load_config(config_path)
    results = [run_case(case) for case in config["cases"]]
    output_directory = resolve_output_directory(config, config_path)
    written = write_outputs(
        config,
        results,
        output_directory,
        write_plots=False if arguments.no_plots else None,
    )
    print_report(written["report_text"])
    print(f"Results: {output_directory}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

